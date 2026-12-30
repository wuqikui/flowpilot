# 状态图每轮只执行一个步骤。审批恢复会重放当前节点，写入和通知必须避免重复。
"""LangGraph orchestration: planner -> executor (step loop) -> reviewer.

Graph topology::

    START -> plan -> execute -(more steps?)-> execute
                     execute -(done)-> review -> END

Failed steps stop execution. Only read operations are retried. Budget approvals
resume from durable SQLite checkpoints in the application.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent.planner import get_planner
from app.agent.state import AgentState, RunStatus, StepResult
from app.core.logging import get_logger
from app.tools.erp import purchase_total
from app.tools.registry import build_default_registry, execute_tool

logger = get_logger(__name__)

_MAX_ATTEMPTS = 3


async def plan_node(state: AgentState) -> dict:
    # 恢复断点时保留原计划和已完成步骤，重新规划可能重复执行已经生效的操作。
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
    if entities := extras.get("entities"):
        try:
            purchase_total(**{k: v for k, v in entities.items() if k != "missing"})
        except ValueError as exc:
            extras["unsupported_reason"] = str(exc)
            plan.steps.clear()
    return {
        "intent": {"intent": plan.intent},
        "plan": plan.as_dict(),
        "extras": extras,
        "status": RunStatus.RUNNING,
        "trace": [],
        "step_index": 0,
    }


def _args_from_entities(state: AgentState) -> dict:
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
    # 缺乏证据时主动拒答是一种正常返回，不能当作工具故障反复检索。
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
    from app.tasks.notifications import enqueue_notification, notify_approval_created

    entities = state.get("extras", {}).get("entities", {})
    amount = purchase_total(**_args_from_entities(state))
    total = float(amount)
    budget = next(
        (e for e in reversed(state.get("trace", [])) if e["tool"] == "query_budget" and e["ok"]),
        None,
    )
    if budget is None or "remaining" not in budget["data"]:
        return {"ok": False, "error": {"message": "未获得部门预算"}}
    remaining = budget["data"]["remaining"]
    data: dict = {"total": total, "remaining": remaining, "decision": "auto"}
    if amount <= Decimal(str(remaining)):
        return {"ok": True, "data": data}

    # 先持久化审批请求再通知审批人，最后挂起图。审批人依据的是申请时的金额快照。
    from app.observability.metrics import HITL_INTERRUPTS

    created = await approvals.create_pending(
        thread_id=state["thread_id"],
        query=state["query"],
        entities=entities,
        total=total,
        remaining=remaining,
    )
    # 恢复时会重新进入预算检查，只有首次插入审批请求时才发送待办通知。
    if created:
        HITL_INTERRUPTS.inc()
        await enqueue_notification(notify_approval_created, state["thread_id"], total, remaining)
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
        args = _args_from_entities(state)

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
    else:
        write = step["tool"] == "create_purchase_order"
        decision = (_latest_gate(state) or {}).get("decision") if write else None
        attempts = 1
        if write and decision == "rejected":
            result = {"ok": True, "data": {"skipped": True, "reason": "采购申请被人工否决"}}
        elif write and decision not in {"auto", "approved"}:
            result = {"ok": False, "error": {"message": "缺少有效的预算审批结果"}}
        else:
            registry = build_default_registry(preapproved=decision == "approved")
            # Retrying a write after an uncertain commit can duplicate an order.
            # 建单超时可能发生在数据库提交之后，自动重试会产生第二张订单。
            limit = 1 if write else _MAX_ATTEMPTS
            for attempts in range(1, limit + 1):
                result = await execute_tool(registry, step["tool"], args, caller="agent")
                if result.get("ok"):
                    break
                if attempts < limit:
                    await asyncio.sleep(0.1 * 2 ** (attempts - 1))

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
    if state.get("trace") and not state["trace"][-1]["ok"]:
        return "review"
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

    if reason := extras.get("unsupported_reason"):
        status = RunStatus.FAILED
        review["verdict"] = "invalid_request"
        answer = reason
    elif failed:
        status = RunStatus.FAILED
        first_error = failed[0].get("error") or "unknown error"
        attempts = failed[0].get("attempts", 1)
        answer = (
            f"任务执行失败：{failed[0]['tool']} 步骤出错（{first_error}），共尝试 {attempts} 次。"
        )
        review["verdict"] = "failed"
    elif entities and "item" in entities:
        # 人工否决说明流程已结束，但没有创建订单，必须与技术失败分开显示。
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
                    f"采购单 {order_no} 已在人工批准后创建（金额 {total:.2f} 元，"
                    f"超出部门剩余预算 {remaining:.2f} 元），状态直接置为已批准。"
                )
            else:
                status = RunStatus.SUCCEEDED
                review["verdict"] = "within_budget"
                answer = (
                    f"采购单 {order_no} 已创建并提交审批：{entities.get('item')} × "
                    f"{entities.get('quantity')}，总金额 {total:.2f} 元，"
                    f"部门剩余预算 {remaining:.2f} 元。"
                )
    else:
        # 各类查询按工具返回值组织答案，知识库引用保留在原文旁。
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


def build_agent_graph(checkpointer: BaseCheckpointSaver | None = None):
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
    from app.agent import runs

    # 先在数据库占用唯一编号，再启动图，避免重复请求并发进入工具层。
    await runs.start_run(thread_id, query)
    try:
        result = await _invoke(query, thread_id)
    except Exception:
        await runs.record_run({"thread_id": thread_id, "status": RunStatus.FAILED})
        raise
    await runs.record_run(result)
    return result


async def _invoke(query: str, thread_id: str) -> dict:
    started = time.perf_counter()
    from app.observability import get_tracer
    from app.observability.metrics import AGENT_RUNS

    run_trace = get_tracer().trace("agent_run", trace_id=thread_id, metadata={"query": query})
    async with open_graph() as app:
        final_state = await app.ainvoke(
            {"query": query, "thread_id": thread_id},
            config={"configurable": {"thread_id": thread_id}},
        )
        if not final_state.get("__interrupt__"):
            await app.checkpointer.adelete_thread(thread_id)
    duration = (time.perf_counter() - started) * 1000
    # 图挂起后不会继续消耗执行步骤，将状态改为等待审批供前端筛选。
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
    return result


def _checkpoint_path() -> Path:
    from app.core.config import get_settings

    path = Path(get_settings().checkpoint_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@asynccontextmanager
async def open_graph():
    """连接按调用释放。重启时通过相同文件和线程编号恢复未完成的审批。"""
    path = await asyncio.to_thread(_checkpoint_path)
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        yield build_agent_graph(saver)
