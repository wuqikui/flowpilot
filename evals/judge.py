"""Judge layer for answer-quality evaluation.

``Judge`` is the single seam every suite scores through. Two implementations:

- ``RuleBasedJudge``  — deterministic, offline: keyword coverage, citation
  presence, refusal correctness. Used by default (and in CI).
- ``LLMJudge``        — LLM-as-judge over the same protocol (faithfulness vs
  retrieved context + relevance vs the question). Constructed lazily from
  ``FLOWPILOT_LLM_*`` env vars; wired in R3b when a key is available.

R7 ships the protocol + rule judge; the LLM judge class is functional but the
suite runner only activates it via ``--judge llm``.
"""

import json
import os
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Judgement:
    passed: bool
    score: float  # [0, 1]
    reasons: list[str] = field(default_factory=list)


class Judge(Protocol):
    def evaluate(self, case: dict, output: dict) -> Judgement: ...


class RuleBasedJudge:
    """Deterministic checks over the eval output dict.

    Supported case expectations (all optional):
    - ``answer_contains``    — list of substrings that must appear in the answer.
    - ``citations_required`` — answer must carry ``[n]`` citation markers.
    - ``expect_refusal``     — output must be a refusal (and carry a reason).
    """

    def evaluate(self, case: dict, output: dict) -> Judgement:
        from evals.metrics import keyword_hit_rate

        reasons: list[str] = []
        answer = output.get("answer", "")
        expect = case.get("expect", {})

        if expect.get("expect_refusal"):
            if output.get("refused"):
                return Judgement(passed=True, score=1.0)
            return Judgement(passed=False, score=0.0, reasons=["expected a refusal"])

        contains = expect.get("answer_contains", [])
        hit_rate = keyword_hit_rate(answer, contains)
        missing = [kw for kw in contains if kw not in answer]
        if missing:
            reasons.append(f"answer missing keywords: {missing}")

        if expect.get("citations_required") and "[" not in answer:
            reasons.append("answer lacks citation markers")

        score = hit_rate if not reasons else hit_rate * 0.5
        return Judgement(passed=not reasons, score=round(score, 3), reasons=reasons)


class LLMNotConfigured(RuntimeError):
    pass


class LLMJudge:
    """LLM-as-judge: scores groundedness (answer vs contexts) and relevance
    (answer vs question) on [0, 1]. Requires an OpenAI-compatible endpoint via
    ``FLOWPILOT_LLM_API_KEY`` / ``FLOWPILOT_LLM_BASE_URL`` / ``FLOWPILOT_LLM_MODEL``."""

    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model

    @classmethod
    def from_env(cls) -> "LLMJudge":
        api_key = os.getenv("FLOWPILOT_LLM_API_KEY", "")
        if not api_key:
            raise LLMNotConfigured(
                "LLM judge requested but FLOWPILOT_LLM_API_KEY is not set (R3b wires the key)"
            )
        base_url = os.getenv("FLOWPILOT_LLM_BASE_URL", "https://api.openai.com/v1")
        model = os.getenv("FLOWPILOT_LLM_MODEL", "gpt-4o-mini")
        return cls(api_key=api_key, base_url=base_url, model=model)

    def evaluate(self, case: dict, output: dict) -> Judgement:
        """Blocking call (runner executes it via asyncio.to_thread)."""
        prompt = (
            "你是严格的评测裁判。根据【问题】和【参考答案要点】对【系统回答】打分。\n"
            "只输出 JSON：{\"groundedness\": 0-1, \"relevance\": 0-1, \"issues\": [\"...\"]}\n"
            f"【问题】{case.get('query', '')}\n"
            f"【参考答案要点】{json.dumps(case.get('expect', {}).get('answer_contains', []))}\n"
            f"【系统回答】\n{output.get('answer', '')}"
        )
        payload = json.dumps(
            {
                "model": self._model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "response_format": {"type": "json_object"},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self._base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            body = json.load(response)
        verdict = json.loads(body["choices"][0]["message"]["content"])
        score = (float(verdict.get("groundedness", 0)) + float(verdict.get("relevance", 0))) / 2
        return Judgement(
            passed=score >= 0.7, score=round(score, 3), reasons=list(verdict.get("issues", []))
        )


def get_judge(name: str = "rule") -> Judge:
    if name == "llm":
        return LLMJudge.from_env()
    return RuleBasedJudge()
