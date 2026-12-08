"""LangGraph orchestration: planner -> executor (step loop) -> reviewer.

Graph topology::

    START -> plan -> execute -(more steps?)-> execute
                     execute -(done)-> review -> END

- executor runs ONE step per super-step; failed steps retry with exponential
  backoff (default 3 attempts) before the step is marked failed.
- reviewer inspects the trace: purchase totals are compared against the
  remaining budget from the query_budget step; over-budget runs are flagged
  needs_human (the R6 HITL hook-point).
- checkpointer (InMemorySaver in R5) keeps per-thread state so runs are
  resumable/inspectable — R6 swaps in a persistent saver for human approval.
"""

import asyncio
import time

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent.planner import get_planner
from app.agent.state import AgentState, RunStatus, StepResult
from app.core.logging import get_logger
from app.tools.registry import build_default_registry, execute_tool

logger = get_logger(__name__)

_MAX_ATTEMPTS = 3


async def plan_node(state: AgentState) -> dict:
    # Idempotent: a plan already in state (injected by callers or restored by
    # the checkpointer) is kept — replanning would discard injected plans.
    if state.get("plan", {}).get("steps"):
        return {}
    planner = get_planner()
    plan, extras = await planner.plan(state["query"])
    logger.info(
        "agent_planned",
        thread_id=state.get("thread_id"),
        intent=plan.intent,
        steps=len(plan.steps),
    )
    return {
        "intent": {"intent": plan.intent},
        "plan": plan.as_dict(),
        "extras": extras,
        "status": RunStatus.RUNNING,
        "trace": [],
        "step_index": 0,
    }


def _args_from_entities(state: AgentState, args: dict) -> dict:
    """Fill template args from extracted entities (budget numbers are NOT
    passed to tools — the reviewer reads them from the trace)."""
    entities = state.get("extras", {}).get("entities", {})
    return {
        "item": entities.get("item"),
        "quantity": entities.get("quantity"),
        "unit_price": entities.get("unit_price"),
        "department": entities.get("department"),
    }


async def _run_kb_search(state: AgentState, args: dict) -> dict:
    from app.rag import service as rag_service

    retrieval = await rag_service.search(args.get("query", state["query"]))
    # A refusal is a valid outcome, not a tool failure.
    return {
        "ok": True,
        "data": {
            "refused": retrieval.refused,
            "chunks": [
                {"content": c.content, "citation": c.meta.get("citation", "")}
                for c in retrieval.chunks
            ],
            "refusal_reason": retrieval.refusal_reason,
        },
    }


async def _run_budget_gate(state: AgentState) -> dict:
    """HITL budget gate: auto-approve within budget; interrupt for human
    decision when the purchase total exceeds the remaining budget."""
    from app.agent import approvals
    from app.tasks.notifications import notify_approval_created

    entities = state.get("extras", {}).get("entities", {})
    quantity = int(entities.get("quantity") or 0)
    unit_price = float(entities.get("unit_price") or 0)
    total = quantity * unit_price

    remaining = 0.0
    for entry in reversed(state.get("trace") or []):
        if entry.get("tool") == "query_budget" and entry.get("ok"):
            remaining = float(entry["data"].get("remaining", 0))
            break

    data: dict = {"total": total, "remaining": remaining, "decision": "auto"}
    if total <= remaining:
        return {"ok": True, "data": data}

    # Over budget: persist a pending approval, notify asynchronously (Celery),
    # then suspend the graph on the checkpointer until a human decides.
    from app.observability.metrics import HITL_INTERRUPTS

    HITL_INTERRUPTS.inc()
    await approvals.create_pending(
        thread_id=state["thread_id"],
        query=state["query"],
        entities=entities,
        total=total,
        remaining=remaining,
    )
    notify_approval_created.delay(state["thread_id"], total, remaining)
    decision_payload = interrupt(
        {
            "type": "budget_approval",
            "total": total,
            "remaining": remaining,
            "thread_id": state["thread_id"],
        }
    )
    data["decision"] = decision_payload.get("decision", "rejected")
    data["decided_by"] = decision_payload.get("decided_by", "")
    logger.info(
        "budget_gate_resumed",
        thread_id=state["thread_id"],
        decision=data["decision"],
    )
    return {"ok": True, "data": data}


async def execute_node(state: AgentState) -> dict:
    plan = state["plan"]
    index = state.get("step_index", 0)
    steps = plan.get("steps", [])
    if index >= len(steps):
        return {}

    step = steps[index]
    args = dict(step.get("args", {}))
    if args.pop("__from_entities__", False):
        args = _args_from_entities(state, args)

    started = time.perf_counter()
    from app.observability import get_tracer
    from app.observability.metrics import TOOL_CALLS

    step_span = get_tracer().span(
        f"step:{step['tool']}",
        trace_id=state.get("thread_id"),
        metadata={"step_index": index, "purpose": step.get("purpose", "")},
    )
    step_span.set_input(args)
    if step["tool"] == "__kb_search__":
        attempts = 1
        result = await _run_kb_search(state, args)
    elif step["tool"] == "__check_budget__":
        attempts = 1
        result = await _run_budget_gate(state)
    elif step["tool"] == "create_purchase_order":
        gate = _latest_gate(state)
        if gate and gate.get("decision") == "rejected":
            # Human rejected: skip order creation entirely.
            attempts = 1
            result = {
                "ok": True,
                "data": {"skipped": True, "reason": "采购申请被人工否决，未创建订单"},
            }
        else:
            registry = build_default_registry()
            attempts = 0
            result: dict = {"ok": False, "error": {"type": "NotRun", "message": ""}}
            while attempts < _MAX_ATTEMPTS:
                attempts += 1
                result = await execute_tool(registry, step["tool"], args, caller="agent")
                if result.get("ok"):
                    break
                await asyncio.sleep(min(0.1 * (2 ** (attempts - 1)), 0.4))
            # Human pre-approved the amount: reflect it on the ERP order.
            if result.get("ok") and gate and gate.get("decision") == "approved":
                from app.tools import erp

                await erp.approve_order(result["data"]["order_no"], "approved")
                result["data"]["status"] = "approved"
    else:
        registry = build_default_registry()
        attempts = 0
        result: dict = {"ok": False, "error": {"type": "NotRun", "message": ""}}
        while attempts < _MAX_ATTEMPTS:
            attempts += 1
            result = await execute_tool(registry, step["tool"], args, caller="agent")
            if result.get("ok"):
                break
            await asyncio.sleep(min(0.1 * (2 ** (attempts - 1)), 0.4))

    entry = StepResult(
        tool=step["tool"],
        ok=bool(result.get("ok")),
        data=result.get("data", {}),
        error=(result.get("error") or {}).get("message"),
        attempts=attempts,
    ).as_dict()
    entry["purpose"] = step.get("purpose", "")
    entry["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    step_span.set_output(
        {"ok": entry["ok"], "attempts": attempts, "duration_ms": entry["duration_ms"]}
    )
    step_span.end()
    TOOL_CALLS.labels(tool=step["tool"], ok=str(entry["ok"]).lower()).inc()
    logger.info(
        "agent_step_done",
        thread_id=state.get("thread_id"),
        tool=step["tool"],
        ok=entry["ok"],
        attempts=attempts,
    )
    return {"trace": [entry], "step_index": index + 1}


def _latest_gate(state: AgentState) -> dict | None:
    """Data payload of the latest __check_budget__ step, if any."""
    for entry in reversed(state.get("trace") or []):
        if entry.get("tool") == "__check_budget__":
            return entry.get("data", {})
    return None


def route_after_execute(state: AgentState) -> str:
    steps = state.get("plan", {}).get("steps", [])
    if state.get("step_index", 0) < len(steps):
        return "execute"
    return "review"


async def review_node(state: AgentState) -> dict:
    trace = state.get("trace", [])
    extras = state.get("extras", {})
    entities = extras.get("entities", {})
    failed = [entry for entry in trace if not entry.get("ok")]

    review: dict = {"failed_steps": [f["tool"] for f in failed]}

    if failed:
        status = RunStatus.FAILED
        first_error = failed[0].get("error") or "unknown error"
        attempts = failed[0].get("attempts", 1)
        answer = (
            f"任务执行失败：{failed[0]['tool']} 步骤出错（{first_error}），已重试 {attempts} 次。"
        )
        review["verdict"] = "failed"
    elif entities and "item" in entities:
        # purchase flow: interpret the budget gate decision
        gate = _latest_gate(state)
        decision = (gate or {}).get("decision", "auto")
        total = float((gate or {}).get("total", 0))
        remaining = float((gate or {}).get("remaining", 0))
        review["total_amount"] = total
        review["budget_remaining"] = remaining

        if decision == "rejected":
            status = RunStatus.SUCCEEDED
            review["verdict"] = "human_rejected"
            answer = "采购申请已被人工否决，未创建订单。"
        else:
            order_entry = next(
                (e for e in reversed(trace) if e["tool"] == "create_purchase_order"), None
            )
            order_no = (order_entry or {}).get("data", {}).get("order_no", "")
            if decision == "approved":
                status = RunStatus.SUCCEEDED
                review["verdict"] = "human_approved"
                answer = (
                    f"采购单 {order_no} 已在人工批准后创建（金额 {total:.0f} 元，"
                    f"超出部门剩余预算 {remaining:.0f} 元），状态直接置为已批准。"
                )
            else:
                status = RunStatus.SUCCEEDED
                review["verdict"] = "within_budget"
                answer = (
                    f"采购单 {order_no} 已创建并提交审批：{entities.get('item')} × "
                    f"{entities.get('quantity')}，总金额 {total:.0f} 元，"
                    f"部门剩余预算 {remaining:.0f} 元。"
                )
    else:
        # kb_qa / data_query / chitchat answers from the last step
        status = RunStatus.SUCCEEDED
        review["verdict"] = "completed"
        kb_entry = next((e for e in reversed(trace) if e["tool"] == "__kb_search__"), None)
        if kb_entry:
            data = kb_entry.get("data", {})
            if data.get("refused") and not data.get("chunks"):
                answer = f"抱歉，{data.get('refusal_reason') or '知识库中未找到相关内容'}。"
            else:
                lines = [
                    f"{c['citation']}\n{c['content']}"
                    for c in data.get("chunks", [])[:3]
                    if c["content"]
                ]
                answer = "\n\n".join(lines) if lines else "知识库中未找到相关内容。"
        else:
            sql_entry = next((e for e in reversed(trace) if e["tool"] == "query_database"), None)
            if sql_entry:
                rows = sql_entry["data"].get("rows", [])
                answer = f"查询完成，共 {len(rows)} 行：{rows[:5]}"
            else:
                answer = "你好！我是 FlowPilot 智能体，可以帮你查制度、查数据、提交采购申请。"

    return {"review": review, "status": status, "final_answer": answer}


def build_agent_graph(checkpointer: InMemorySaver | None = None):
    graph = StateGraph(AgentState)
    graph.add_node("plan", plan_node)
    graph.add_node("execute", execute_node)
    graph.add_node("review", review_node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "execute")
    graph.add_conditional_edges(
        "execute", route_after_execute, {"execute": "execute", "review": "review"}
    )
    graph.add_edge("review", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


async def run_agent(query: str, thread_id: str) -> dict:
    started = time.perf_counter()
    from app.observability import get_tracer
    from app.observability.metrics import AGENT_RUNS

    run_trace = get_tracer().trace("agent_run", trace_id=thread_id, metadata={"query": query})
    app = _get_compiled()
    final_state = await app.ainvoke(
        {"query": query, "thread_id": thread_id},
        config={"configurable": {"thread_id": thread_id}},
    )
    duration = (time.perf_counter() - started) * 1000
    # A suspended run (budget interrupt) is not "running": it waits for a
    # human. needs_human keeps the audit/status enums closed and matches the
    # approval-center semantics.
    if final_state.get("__interrupt__"):
        status = "needs_human"
    else:
        status = final_state.get("status", RunStatus.FAILED)
    result = {
        "thread_id": thread_id,
        "query": query,
        "intent": final_state.get("intent", {}),
        "plan": final_state.get("plan", {}),
        "trace": final_state.get("trace", []),
        "review": final_state.get("review", {}),
        "status": status,
        "final_answer": final_state.get("final_answer", ""),
        "duration_ms": round(duration, 1),
    }
    run_trace.set_output(
        {
            "status": getattr(result["status"], "value", result["status"]),
            "verdict": result["review"].get("verdict"),
            "final_answer": result["final_answer"],
        }
    )
    run_trace.end()
    status_value = getattr(result["status"], "value", result["status"])
    AGENT_RUNS.labels(status=str(status_value)).inc()
    # Every run is audited here so no caller can forget (observability).
    from app.agent import runs as agent_runs

    await agent_runs.record_run(result)
    return result


_compiled = None


def _get_compiled():
    global _compiled
    if _compiled is None:
        _compiled = build_agent_graph()
    return _compiled
