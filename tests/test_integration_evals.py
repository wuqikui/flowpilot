"""R7 integration: run the real eval suites against live backends.

The suite executors are the same code path the CLI uses (evals.runner), so
this is the regression net for the evaluation framework itself: golden sets,
setup fixtures, metric aggregation and quality gates must all hold.

Requires MySQL/PostgreSQL/Redis (skips automatically when down).
"""

import socket

import pytest

pytestmark = pytest.mark.integration


def _deps_up(ports: tuple[int, ...]) -> bool:
    try:
        for port in ports:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        return True
    except OSError:
        return False


async def test_intent_suite_meets_threshold(tmp_path):
    if not _deps_up(()):  # intent needs no backends; guard keeps symmetry
        pytest.skip("unreachable")
    from evals.runner import run_eval

    report = await run_eval(suites=["intent"], report_dir=tmp_path)
    suite = report["suites_result"]["intent"]
    assert report["passed"], suite["threshold_failures"]
    assert suite["metrics"]["accuracy"] >= 0.9
    assert (tmp_path / "report-latest.md").exists()


async def test_rag_retrieval_suite_meets_threshold(tmp_path):
    if not _deps_up((5432,)):
        pytest.skip("postgres not running")
    from evals.runner import run_eval

    report = await run_eval(suites=["rag_retrieval"], report_dir=tmp_path)
    suite = report["suites_result"]["rag_retrieval"]
    assert report["passed"], suite["threshold_failures"] + [
        c["failures"] for c in suite["cases"] if not c["passed"]
    ]
    assert suite["metrics"]["recall_at_5"] >= 1.0
    assert suite["metrics"]["refusal_accuracy"] >= 1.0


async def test_agent_flow_suite_meets_threshold(tmp_path):
    if not _deps_up((3306, 5432, 6379)):
        pytest.skip("backends not running")

    from app.core.config import get_settings
    from app.db.mysql import reset_engine

    # Defensive reset (same discipline as the other integration modules).
    get_settings.cache_clear()
    reset_engine()

    from evals.runner import run_eval

    report = await run_eval(suites=["agent_flow"], report_dir=tmp_path)
    suite = report["suites_result"]["agent_flow"]
    assert report["passed"], suite["threshold_failures"] + [
        c["failures"] for c in suite["cases"] if not c["passed"]
    ]
    assert suite["metrics"]["pass_rate"] == 1.0
    assert suite["metrics"]["intent_accuracy"] == 1.0
    assert suite["metrics"]["plan_tool_accuracy"] == 1.0


async def test_regression_gate_blocks_metric_drop(tmp_path):
    if not _deps_up((5432,)):
        pytest.skip("postgres not running")

    import json

    from evals.runner import run_eval

    # First run writes the baseline (perfect metrics on the golden set).
    report = await run_eval(
        suites=["rag_retrieval"], report_dir=tmp_path, update_baseline=True
    )
    assert report["passed"]

    # Sabotage: baseline claims a metric above what any run can reach.
    baseline_path = tmp_path / "baseline.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    baseline["suites"]["rag_retrieval"]["metrics"]["recall_at_5"] = 1.5
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")

    report = await run_eval(suites=["rag_retrieval"], report_dir=tmp_path)
    suite = report["suites_result"]["rag_retrieval"]
    assert not report["passed"]
    assert any("regressed" in f for f in suite["regression_failures"])
