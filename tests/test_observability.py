"""R8 observability tests: tracer facade, /metrics endpoint, and the
never-break-the-flow guarantee when the tracing backend is unreachable.

Unit section needs no backends; the integration section reuses the agent
backend fixture pattern.
"""

import socket

import pytest

# ---------------------------------------------------------------------------
# Unit: tracer facade
# ---------------------------------------------------------------------------


def test_noop_tracer_records_lifecycle():
    from app.observability.tracer import NoopTracer

    tracer = NoopTracer()
    trace = tracer.trace("agent_run", trace_id="t1", metadata={"query": "q"})
    span = trace.span("step:query_budget", metadata={"step_index": 0})
    span.set_input({"department": "技术部"})
    span.set_output({"ok": True})
    span.end()
    trace.set_output({"status": "succeeded"})
    trace.end()

    kinds = [e["type"] for e in tracer.events]
    assert kinds == [
        "trace_start",
        "span_start",
        "span_input",
        "span_output",
        "span_end",
        "trace_output",
        "trace_end",
    ]
    assert tracer.events[0]["trace_id"] == "t1"
    assert tracer.events[2]["input"] == {"department": "技术部"}


def test_get_tracer_default_noop_and_reset():
    from app.observability.tracer import NoopTracer, get_tracer, reset_tracer

    reset_tracer()
    tracer = get_tracer()
    assert isinstance(tracer, NoopTracer)
    reset_tracer()
    assert get_tracer() is not tracer  # fresh instance after reset


def test_langfuse_dead_host_never_breaks(monkeypatch):
    """Provider=langfuse against an unreachable host must silently degrade."""
    from app.core.config import get_settings
    from app.observability.tracer import LangfuseTracer, get_tracer, reset_tracer

    monkeypatch.setenv("FLOWPILOT_OBSERVABILITY_PROVIDER", "langfuse")
    monkeypatch.setenv("FLOWPILOT_LANGFUSE_HOST", "http://127.0.0.1:1")
    monkeypatch.setenv("FLOWPILOT_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("FLOWPILOT_LANGFUSE_SECRET_KEY", "sk-test")
    get_settings.cache_clear()
    reset_tracer()

    tracer = get_tracer()
    assert isinstance(tracer, LangfuseTracer)
    # Every call must be a no-op, not an exception (spans into the void).
    trace = tracer.trace("agent_run", trace_id="dead", metadata={})
    span = trace.span("step:x")
    span.set_input({"a": 1})
    span.set_output({"ok": True})
    span.end()
    trace.set_output({"status": "succeeded"})
    trace.end()
    tracer.flush()

    get_settings.cache_clear()
    reset_tracer()


# ---------------------------------------------------------------------------
# Unit: /metrics endpoint + HTTP middleware
# ---------------------------------------------------------------------------


def _counter_sample(counter, **labels) -> float:
    return counter.labels(**labels)._value.get()


def test_metrics_endpoint_exposed(client):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    assert b"flowpilot_http_requests_total" in resp.content


def test_middleware_counts_route_and_excludes_probes(client):
    from prometheus_client import generate_latest

    from app.observability.metrics import HTTP_REQUESTS

    before = _counter_sample(
        HTTP_REQUESTS, method="GET", path="/api/v1/chat/sessions", status="200"
    )
    client.get("/api/v1/chat/sessions?user_id=metrics-probe")
    after = _counter_sample(
        HTTP_REQUESTS, method="GET", path="/api/v1/chat/sessions", status="200"
    )
    assert after == before + 1

    body = generate_latest()
    assert b'path="/healthz"' not in body  # probes are excluded from counting
    assert b'path="/metrics"' not in body


# ---------------------------------------------------------------------------
# Integration: full business paths traced + counted on real backends
# ---------------------------------------------------------------------------


def _deps_up() -> bool:
    try:
        for port in (3306, 5432, 6379):
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        return True
    except OSError:
        return False


@pytest.fixture(scope="module")
async def obs_env():
    if not _deps_up():
        pytest.skip("backends not running")

    from sqlalchemy import text as sql_text

    from app.core.config import get_settings
    from app.db.mysql import get_engine, reset_engine
    from app.observability.tracer import NoopTracer, reset_tracer
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    reset_tracer()
    # Force the in-memory tracer so assertions can inspect recorded events.
    import app.observability.tracer as tracer_mod

    tracer_mod._tracer = NoopTracer()
    async with get_engine().begin() as conn:
        await conn.execute(sql_text("TRUNCATE TABLE agent_runs"))
    await erp.wipe_all()
    await erp.seed_budgets()
    yield
    reset_tracer()


@pytest.mark.integration
async def test_agent_run_traced_and_counted(obs_env):
    import uuid

    from app.agent.graph import run_agent
    from app.observability.metrics import AGENT_RUNS
    from app.observability.tracer import get_tracer

    runs_before = _counter_sample(AGENT_RUNS, status="succeeded")
    thread_id = uuid.uuid4().hex[:8]
    result = await run_agent("帮我提交一个采购申请，买2台显示器，单价1500元，技术部", thread_id)
    status_value = getattr(result["status"], "value", result["status"])
    assert status_value == "succeeded"

    runs_after = _counter_sample(AGENT_RUNS, status="succeeded")
    assert runs_after == runs_before + 1

    events = get_tracer().events
    traces = [e for e in events if e["type"] == "trace_start" and e["trace_id"] == thread_id]
    assert traces and traces[0]["trace_name"] == "agent_run"
    span_names = [
        e["span_name"]
        for e in events
        if e["type"] == "span_start" and e.get("trace_id") == thread_id
    ]
    assert span_names == [
        "step:query_budget",
        "step:__check_budget__",
        "step:create_purchase_order",
    ]
    outputs = [
        e for e in events if e["type"] == "trace_output" and e["trace_id"] == thread_id
    ]
    assert outputs and outputs[0]["output"]["verdict"] == "within_budget"


@pytest.mark.integration
async def test_hitl_interrupt_counted(obs_env):
    import uuid

    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent.graph import build_agent_graph
    from app.observability.metrics import HITL_INTERRUPTS
    from app.observability.tracer import get_tracer

    before = HITL_INTERRUPTS._value.get()
    graph = build_agent_graph(InMemorySaver())
    thread_id = uuid.uuid4().hex[:8]
    await graph.ainvoke(
        {"query": "帮我提交一个采购申请，买5台服务器，单价62000元，财务部", "thread_id": thread_id},
        config={"configurable": {"thread_id": thread_id}},
    )
    assert HITL_INTERRUPTS._value.get() == before + 1
    spans = [
        e for e in get_tracer().events
        if e["type"] == "span_start" and e.get("span_name") == "step:__check_budget__"
    ]
    assert spans
