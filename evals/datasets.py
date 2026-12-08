"""Dataset loading + schema validation for the eval suites.

A dataset file is JSON::

    {
      "suite": "rag_retrieval",
      "description": "...",
      "thresholds": {"recall_at_5": 0.9},        # quality gates (higher=better)
      "cases": [ {...case schema per suite...} ]
    }

Validation is strict: a malformed golden set must fail loudly *before* any
evaluation runs (bad datasets poison metrics silently otherwise).
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

DATASET_DIR = Path(__file__).parent
SUITES = ("intent", "rag_retrieval", "agent_flow")


class DatasetError(ValueError):
    pass


@dataclass
class Dataset:
    suite: str
    description: str
    thresholds: dict[str, float]
    cases: list[dict]
    path: Path


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetError(message)


def validate_case(suite: str, case: dict) -> None:
    _require(isinstance(case, dict), f"case must be an object: {case!r}")
    _require(bool(case.get("id")), f"case missing id: {case!r}")
    if suite == "intent":
        _require(bool(case.get("text")), f"intent case {case.get('id')} missing text")
        _require(bool(case.get("expected")), f"intent case {case.get('id')} missing expected")
    elif suite == "rag_retrieval":
        _require(bool(case.get("query")), f"rag case {case.get('id')} missing query")
        has_refusal = case.get("expect_refusal") is True
        _require(
            has_refusal or case.get("relevant_docs"),
            f"rag case {case.get('id')} needs relevant_docs or expect_refusal",
        )
    elif suite == "agent_flow":
        _require(bool(case.get("query")), f"agent case {case.get('id')} missing query")
        _require(
            isinstance(case.get("expect"), dict) and case["expect"],
            f"agent case {case.get('id')} missing expect object",
        )
    else:
        raise DatasetError(f"unknown suite {suite!r}")


def load_dataset(name: str) -> Dataset:
    path = DATASET_DIR / f"{name}.json"
    if not path.exists():
        raise DatasetError(f"dataset not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _require(data.get("suite") == name, f"{path}: suite field must be {name!r}")
    cases = data.get("cases")
    _require(isinstance(cases, list) and cases, f"{path}: cases must be a non-empty list")
    for case in cases:
        validate_case(name, case)
    return Dataset(
        suite=name,
        description=data.get("description", ""),
        thresholds=data.get("thresholds", {}),
        cases=cases,
        path=path,
    )


def load_all() -> dict[str, Dataset]:
    return {name: load_dataset(name) for name in SUITES}


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    score: float
    details: dict = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
