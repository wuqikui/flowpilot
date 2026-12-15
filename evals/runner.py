"""Eval suite runner: execute golden sets against REAL production code paths,
aggregate metrics, gate on thresholds (quality) and baseline (regression),
then emit JSON + Markdown reports.

Exit codes (CLI contract):
- 0  all gates passed
- 1  quality gate or regression gate failed
- 2  required backends (MySQL/PostgreSQL/Redis) are down

Targets are the shipping implementations (``app.rag.service.search`` and
``app.agent.graph.run_agent``) — never test doubles.
"""

import asyncio
import json
import socket
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from evals.datasets import Dataset, load_dataset
from evals.judge import Judge, get_judge

ROOT = Path(__file__).parent
DEFAULT_REPORT_DIR = ROOT / "reports"
CORPUS_PATH = ROOT / "corpus.json"

# Quality gates compare the CURRENT metrics; regression gates compare against
# the stored baseline. Both use "higher is better" for every metric.
_REGRESSION_TOLERANCE = 1e-9


class BackendsUnavailable(RuntimeError):
    pass


def backends_up(ports: tuple[int, ...]) -> bool:
    try:
        for port in ports:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        return True
    except OSError:
        return False


@dataclass
class SuiteResult:
    suite: str
    metrics: dict[str, float] = field(default_factory=dict)
    thresholds: dict[str, float] = field(default_factory=dict)
    threshold_failures: list[str] = field(default_factory=list)
    regression_failures: list[str] = field(default_factory=list)
    cases: list[dict] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.threshold_failures and not self.regression_failures


# --------------------------------------------------------------------------
# Environment setup (mirrors the integration-test fixtures)
# --------------------------------------------------------------------------


async def _reset_pg_and_ingest_corpus() -> None:
    from app.core.config import get_settings
    from app.db.postgres import get_engine, reset_engine
    from app.rag import service as rag_service

    get_settings.cache_clear()
    reset_engine()
    await rag_service.truncate_all()
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))["docs"]
    for doc in corpus:
        await rag_service.ingest_document(
            title=doc["title"],
            doc_type=doc["doc_type"],
            filename=doc["filename"],
            data=doc["content"].encode("utf-8"),
        )
    # Touch engine so the fixture-like lifecycle is explicit for callers.
    _ = get_engine()


async def _setup_rag_env() -> None:
    if not backends_up((5432,)):
        raise BackendsUnavailable("PostgreSQL (5432) is down; start with docker compose up -d")
    await _reset_pg_and_ingest_corpus()


async def _setup_agent_env() -> None:
    if not backends_up((3306, 5432, 6379)):
        raise BackendsUnavailable(
            "MySQL (3306) / PostgreSQL (5432) / Redis (6379) required; "
            "start with docker compose up -d"
        )
    from sqlalchemy import text as sql_text

    from app.core.config import get_settings
    from app.db.mysql import get_engine, reset_engine
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    await _reset_pg_and_ingest_corpus()
    async with get_engine().begin() as conn:
        await conn.execute(sql_text("TRUNCATE TABLE agent_runs"))
    await erp.wipe_all()
    await erp.seed_budgets()


# --------------------------------------------------------------------------
# Suite executors
# --------------------------------------------------------------------------


async def _eval_intent(dataset: Dataset, _judge: Judge) -> SuiteResult:
    from app.chat.intent import get_intent_classifier

    classifier = get_intent_classifier()
    result = SuiteResult(suite=dataset.suite, thresholds=dict(dataset.thresholds))
    passed_count = 0
    for case in dataset.cases:
        started = time.perf_counter()
        predicted = (await classifier.classify(case["text"])).intent
        ok = predicted == case["expected"]
        passed_count += int(ok)
        result.cases.append(
            {
                "id": case["id"],
                "passed": ok,
                "score": 1.0 if ok else 0.0,
                "details": {"expected": case["expected"], "predicted": predicted},
                "failures": [] if ok else [f"intent {predicted!r} != {case['expected']!r}"],
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        )
    total = len(dataset.cases)
    result.metrics["accuracy"] = round(passed_count / total, 4) if total else 0.0
    return result


async def _eval_rag(dataset: Dataset, judge: Judge) -> SuiteResult:
    from sqlalchemy import select

    from app.db.kb_models import Document
    from app.db.postgres import get_session_factory
    from app.rag import service as rag_service
    from evals.metrics import mrr, recall_at_k

    await _setup_rag_env()
    async with get_session_factory()() as session:
        title_by_id = {
            row.id: row.title
            for row in (await session.execute(select(Document.id, Document.title))).all()
        }

    result = SuiteResult(suite=dataset.suite, thresholds=dict(dataset.thresholds))
    recalls: list[float] = []
    rr: list[float] = []
    top1_hits = 0
    refusal_hits = 0
    refusal_total = 0
    answerable_total = 0

    for case in dataset.cases:
        started = time.perf_counter()
        retrieval = await rag_service.search(case["query"])
        failures: list[str] = []

        if case.get("expect_refusal"):
            refusal_total += 1
            ok = retrieval.refused
            refusal_hits += int(ok)
            if not ok:
                failures.append("expected refusal but retrieval answered")
            judged = await asyncio.to_thread(judge.evaluate, case, {"refused": ok})
            result.cases.append(
                {
                    "id": case["id"],
                    "passed": ok and judged.passed,
                    "score": judged.score if ok else 0.0,
                    "details": {"refused": retrieval.refused},
                    "failures": failures + judged.reasons,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            )
            continue

        answerable_total += 1
        if retrieval.refused:
            failures.append(f"unexpected refusal: {retrieval.refusal_reason}")
            recalls.append(0.0)
            rr.append(0.0)
            result.cases.append(
                {
                    "id": case["id"],
                    "passed": False,
                    "score": 0.0,
                    "details": {"refused": True},
                    "failures": failures,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            )
            continue

        ranked_docs = [title_by_id.get(c.document_id, "?") for c in retrieval.chunks]
        relevant = set(case.get("relevant_docs", []))
        k = min(5, len(ranked_docs)) or 1
        recall = recall_at_k(ranked_docs, relevant, k)
        recip = mrr(ranked_docs, relevant)
        recalls.append(recall)
        rr.append(recip)

        top1 = retrieval.chunks[0]
        top1_ok = all(kw in top1.content for kw in case.get("top1_must_contain", []))
        top1_hits += int(top1_ok)
        if not top1_ok:
            failures.append(f"top-1 chunk missing {case.get('top1_must_contain')}")
        judged = await asyncio.to_thread(
            judge.evaluate, case, {"answer": top1.content, "refused": False}
        )
        ok = top1_ok and judged.passed
        result.cases.append(
            {
                "id": case["id"],
                "passed": ok,
                "score": round((recall + recip + judged.score) / 3, 4),
                "details": {"ranked_docs": ranked_docs[:5], "recall_at_5": recall, "mrr": recip},
                "failures": failures + judged.reasons,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        )

    total = len(dataset.cases)
    result.metrics["recall_at_5"] = round(sum(recalls) / len(recalls), 4) if recalls else 0.0
    result.metrics["mrr"] = round(sum(rr) / len(rr), 4) if rr else 0.0
    result.metrics["top1_hit_rate"] = (
        round(top1_hits / answerable_total, 4) if answerable_total else 1.0
    )
    result.metrics["refusal_accuracy"] = (
        round(refusal_hits / refusal_total, 4) if refusal_total else 1.0
    )
    result.metrics["case_pass_rate"] = (
        round(sum(1 for c in result.cases if c["passed"]) / total, 4) if total else 0.0
    )
    return result


async def _eval_agent(dataset: Dataset, judge: Judge) -> SuiteResult:
    from app.agent.state import RunStatus

    await _setup_agent_env()

    result = SuiteResult(suite=dataset.suite, thresholds=dict(dataset.thresholds))
    intent_total = intent_hits = 0
    tool_total = tool_hits = 0

    for case in dataset.cases:
        started = time.perf_counter()
        expect = case["expect"]
        failures: list[str] = []
        details: dict = {}
        predicted_intent = ""

        if expect.get("interrupted"):
            from langgraph.checkpoint.memory import InMemorySaver

            from app.agent.graph import build_agent_graph

            graph = build_agent_graph(InMemorySaver())
            thread_id = uuid.uuid4().hex[:8]
            state = await graph.ainvoke(
                {"query": case["query"], "thread_id": thread_id},
                config={"configurable": {"thread_id": thread_id}},
            )
            interrupts = state.get("__interrupt__") or []
            payload = interrupts[0].value if interrupts else {}
            ok = bool(interrupts) and payload.get("type") == expect.get(
                "interrupt_type", "budget_approval"
            )
            if not interrupts:
                failures.append("expected a HITL interrupt but the graph completed")
            elif payload.get("type") != expect.get("interrupt_type", "budget_approval"):
                failures.append(f"interrupt type {payload.get('type')!r} unexpected")
            details.update({"interrupted": bool(interrupts), "payload_type": payload.get("type")})
            predicted_intent = expect.get("intent", "process_action")
            intent_total += 1
            intent_hits += int(bool(interrupts))
            answer = ""
        else:
            from app.agent.graph import run_agent

            output = await run_agent(case["query"], thread_id=uuid.uuid4().hex[:8])
            predicted_intent = output.get("intent", {}).get("intent", "")
            tools = [step["tool"] for step in output.get("trace", [])]
            status = getattr(output.get("status"), "value", output.get("status"))
            answer = output.get("final_answer", "")
            details.update(
                {
                    "intent": predicted_intent,
                    "tools": tools,
                    "status": status,
                    "verdict": output.get("review", {}).get("verdict"),
                }
            )

            if expect.get("intent"):
                intent_total += 1
                ok_intent = predicted_intent == expect["intent"]
                intent_hits += int(ok_intent)
                if not ok_intent:
                    failures.append(f"intent {predicted_intent!r} != {expect['intent']!r}")
            if expect.get("tools"):
                tool_total += 1
                ok_tools = tools == expect["tools"]
                tool_hits += int(ok_tools)
                if not ok_tools:
                    failures.append(f"tool sequence {tools} != {expect['tools']}")
            if expect.get("status"):
                ok_status = status == expect["status"]
                if not ok_status:
                    failures.append(f"status {status!r} != {expect['status']!r}")
            if expect.get("verdict"):
                verdict = output.get("review", {}).get("verdict", "")
                ok_verdict = verdict == expect["verdict"]
                if not ok_verdict:
                    failures.append(f"verdict {verdict!r} != {expect['verdict']!r}")

            judged = await asyncio.to_thread(judge.evaluate, case, {"answer": answer})
            if not judged.passed:
                failures.extend(judged.reasons)
            ok = not failures
            result.cases.append(
                {
                    "id": case["id"],
                    "passed": ok,
                    "score": judged.score if ok else 0.0,
                    "details": details,
                    "failures": failures,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            )
            continue

        # interrupt branch
        result.cases.append(
            {
                "id": case["id"],
                "passed": ok,
                "score": 1.0 if ok else 0.0,
                "details": details,
                "failures": failures,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        )

    total = len(dataset.cases)
    result.metrics["pass_rate"] = (
        round(sum(1 for c in result.cases if c["passed"]) / total, 4) if total else 0.0
    )
    result.metrics["intent_accuracy"] = (
        round(intent_hits / intent_total, 4) if intent_total else 1.0
    )
    result.metrics["plan_tool_accuracy"] = (
        round(tool_hits / tool_total, 4) if tool_total else 1.0
    )
    _ = RunStatus  # imported for status literals clarity in expect blocks
    return result


_EXECUTORS = {
    "intent": _eval_intent,
    "rag_retrieval": _eval_rag,
    "agent_flow": _eval_agent,
}


# --------------------------------------------------------------------------
# Gates + reports
# --------------------------------------------------------------------------


def _apply_quality_gate(suite_result: SuiteResult) -> None:
    for metric, minimum in suite_result.thresholds.items():
        actual = suite_result.metrics.get(metric)
        if actual is None:
            suite_result.threshold_failures.append(f"metric {metric!r} missing from results")
        elif actual < minimum:
            suite_result.threshold_failures.append(
                f"{metric}={actual} < threshold {minimum}"
            )


def _apply_regression_gate(suite_result: SuiteResult, baseline: dict) -> None:
    previous = (baseline.get("suites") or {}).get(suite_result.suite, {}).get("metrics")
    if not previous:
        return
    for metric, old_value in previous.items():
        new_value = suite_result.metrics.get(metric)
        if new_value is None:
            continue
        if new_value < old_value - _REGRESSION_TOLERANCE:
            suite_result.regression_failures.append(
                f"{metric} regressed: {old_value} -> {new_value}"
            )


def render_markdown(report: dict) -> str:
    lines = [
        f"# FlowPilot 评测报告 {report['timestamp']}",
        "",
        f"- judge: `{report['judge']}`  suites: {', '.join(report['suites'])}",
        f"- 总体结果: **{'PASS' if report['passed'] else 'FAIL'}**",
        "",
        "| suite | 指标 | 值 | 阈值 | 门禁 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name in report["suites"]:
        suite = report["suites_result"][name]
        if not suite["metrics"]:
            lines.append(f"| {name} | (no metrics) | | | |")
            continue
        for metric, value in suite["metrics"].items():
            threshold = suite["thresholds"].get(metric, "")
            failures = suite["threshold_failures"] + suite["regression_failures"]
            gate = "PASS" if not failures else "FAIL"
            lines.append(f"| {name} | {metric} | {value} | {threshold} | {gate} |")
    failed_cases = [
        (name, case)
        for name in report["suites"]
        for case in report["suites_result"][name]["cases"]
        if not case["passed"]
    ]
    if failed_cases:
        lines.extend(["", "## 失败用例", ""])
        for name, case in failed_cases:
            lines.append(
                f"- **{name}/{case['id']}**: {'; '.join(case['failures']) or 'unknown'}"
            )
    return "\n".join(lines) + "\n"


async def run_eval(
    suites: list[str],
    judge_name: str = "rule",
    report_dir: Path = DEFAULT_REPORT_DIR,
    update_baseline: bool = False,
) -> dict:
    """Run the requested suites end-to-end and return the report dict."""
    import os

    if set(suites) & {"agent_flow", "rag_retrieval"} and os.getenv(
        "FLOWPILOT_ALLOW_TEST_RESET"
    ) != "1":
        raise RuntimeError(
            "RAG/Agent evaluation resets data. Use disposable databases and set "
            "FLOWPILOT_ALLOW_TEST_RESET=1."
        )
    judge = get_judge(judge_name)
    results: dict[str, SuiteResult] = {}
    for name in suites:
        dataset = load_dataset(name)
        results[name] = await _EXECUTORS[name](dataset, judge)
        _apply_quality_gate(results[name])

    baseline_path = report_dir / "baseline.json"
    baseline: dict = {}
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    for suite_result in results.values():
        _apply_regression_gate(suite_result, baseline)

    report = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "judge": judge_name,
        "suites": suites,
        "passed": all(r.passed for r in results.values()),
        "suites_result": {name: asdict(result) for name, result in results.items()},
    }

    await asyncio.to_thread(report_dir.mkdir, parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (report_dir / f"report-{stamp}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (report_dir / "report-latest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (report_dir / "report-latest.md").write_text(render_markdown(report), encoding="utf-8")
    if update_baseline:
        baseline_report = {
            "timestamp": report["timestamp"],
            "suites": {
                name: {"metrics": result.metrics} for name, result in results.items()
            },
        }
        baseline_path.write_text(
            json.dumps(baseline_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return report
