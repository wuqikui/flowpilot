"""Unit tests for the R7 eval framework — no backends required."""

import json

import pytest

from evals.datasets import DatasetError, load_all, load_dataset, validate_case
from evals.judge import LLMJudge, LLMNotConfigured, RuleBasedJudge, get_judge
from evals.metrics import (
    accuracy,
    keyword_hit_rate,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)
from evals.runner import render_markdown

# ---------------------------- metrics ----------------------------


def test_recall_at_k():
    ranked = ["a", "b", "c", "d"]
    assert recall_at_k(ranked, {"a", "c"}, 2) == 0.5
    assert recall_at_k(ranked, {"a", "c"}, 4) == 1.0
    assert recall_at_k(ranked, set(), 3) == 0.0


def test_precision_at_k():
    ranked = ["a", "x", "c"]
    assert precision_at_k(ranked, {"a", "c"}, 3) == pytest.approx(2 / 3)
    assert precision_at_k(ranked, {"a"}, 1) == 1.0


def test_mrr():
    assert mrr(["x", "y", "a"], {"a"}) == pytest.approx(1 / 3)
    assert mrr(["a"], {"a"}) == 1.0
    assert mrr(["x"], {"a"}) == 0.0


def test_ndcg_at_k():
    # single relevant at rank 1 == perfect
    assert ndcg_at_k(["a", "x", "y"], {"a"}, 3) == pytest.approx(1.0)
    # single relevant at rank 2 -> 1/log2(3)
    assert ndcg_at_k(["x", "a", "y"], {"a"}, 3) == pytest.approx(1.0 / __import__("math").log2(3))


def test_keyword_hit_rate_and_accuracy():
    assert keyword_hit_rate("包含 A 和 B", ["A", "B"]) == 1.0
    assert keyword_hit_rate("只有 A", ["A", "B"]) == 0.5
    assert keyword_hit_rate("无", []) == 1.0
    assert accuracy(3, 4) == 0.75
    assert accuracy(0, 0) == 0.0


# ---------------------------- judge ----------------------------


def test_rule_judge_answer_contains():
    judge = RuleBasedJudge()
    verdict = judge.evaluate(
        {"query": "q", "expect": {"answer_contains": ["财务负责人", "总监"]}},
        {"answer": "需要总监与财务负责人审批 [1]"},
    )
    assert verdict.passed and verdict.score == 1.0


def test_rule_judge_missing_keywords_and_citations():
    judge = RuleBasedJudge()
    verdict = judge.evaluate(
        {"query": "q", "expect": {"answer_contains": ["年假"], "citations_required": True}},
        {"answer": "不知道"},
    )
    assert not verdict.passed
    assert any("keywords" in r for r in verdict.reasons)
    assert any("citation" in r for r in verdict.reasons)


def test_rule_judge_refusal_path():
    judge = RuleBasedJudge()
    assert judge.evaluate(
        {"id": "x", "expect": {"expect_refusal": True}}, {"refused": True}
    ).passed
    assert not judge.evaluate(
        {"id": "x", "expect": {"expect_refusal": True}}, {"refused": False}
    ).passed


def test_get_judge_factory():
    assert isinstance(get_judge("rule"), RuleBasedJudge)
    with pytest.raises(LLMNotConfigured, match="FLOWPILOT_LLM_API_KEY"):
        get_judge("llm")


def test_llm_judge_from_env(monkeypatch):
    monkeypatch.setenv("FLOWPILOT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("FLOWPILOT_LLM_BASE_URL", "http://127.0.0.1:1/v1/")
    judge = LLMJudge.from_env()
    assert judge._base_url == "http://127.0.0.1:1/v1"


# ---------------------------- datasets ----------------------------


def test_bundled_datasets_are_valid():
    all_datasets = load_all()
    assert set(all_datasets) == {"intent", "rag_retrieval", "agent_flow"}
    for dataset in all_datasets.values():
        assert dataset.cases
        assert dataset.thresholds, f"{dataset.suite} must define quality gates"


def test_validate_case_rejects_bad_schemas():
    with pytest.raises(DatasetError):
        validate_case("intent", {"id": "x", "text": "no expected"})
    with pytest.raises(DatasetError):
        validate_case("rag_retrieval", {"id": "x", "query": "q"})
    with pytest.raises(DatasetError):
        validate_case("agent_flow", {"id": "x", "query": "q"})
    with pytest.raises(DatasetError):
        validate_case("unknown_suite", {"id": "x"})


def test_load_dataset_unknown_name():
    with pytest.raises(DatasetError, match="not found"):
        load_dataset("nope")


def test_corpus_json_loads():
    corpus = json.loads(
        (load_dataset("rag_retrieval").path.parent / "corpus.json").read_text(encoding="utf-8")
    )
    titles = {doc["title"] for doc in corpus["docs"]}
    # every retrieval case references a corpus doc
    for case in load_dataset("rag_retrieval").cases:
        for title in case.get("relevant_docs", []):
            assert title in titles, f"{case['id']} references unknown doc {title!r}"


# ---------------------------- report rendering ----------------------------


def test_render_markdown_contains_metrics_and_failures():
    report = {
        "timestamp": "2026-12-08 12:00:00",
        "judge": "rule",
        "suites": ["intent"],
        "passed": False,
        "suites_result": {
            "intent": {
                "metrics": {"accuracy": 0.9},
                "thresholds": {"accuracy": 1.0},
                "threshold_failures": ["accuracy=0.9 < threshold 1.0"],
                "regression_failures": [],
                "cases": [
                    {
                        "id": "it-001",
                        "passed": False,
                        "score": 0.0,
                        "failures": ["intent 'kb_qa' != 'data_query'"],
                    }
                ],
            }
        },
    }
    markdown = render_markdown(report)
    assert "accuracy" in markdown
    assert "FAIL" in markdown
    assert "it-001" in markdown
