"""Agent planning: turn a user query into a concrete tool-call plan.

R5 ships a rule-based planner driven by the R3 intent classifier plus the
entity extractor — deterministic and testable. ``Planner`` is a Protocol so
an LLM planner can replace it later without touching the graph.
"""

from typing import Protocol

from app.agent.entities import RuleBasedEntityExtractor
from app.agent.state import Plan, Step
from app.chat.intent import IntentClassifier, IntentType, RuleBasedIntentClassifier
from app.core.logging import get_logger

logger = get_logger(__name__)


class Planner(Protocol):
    async def plan(self, query: str) -> tuple[Plan, dict]: ...


class RuleBasedPlanner:
    """Intent-driven plan templates with regex entity extraction."""

    def __init__(self) -> None:
        self._classifier: IntentClassifier = RuleBasedIntentClassifier()
        self._extractor = RuleBasedEntityExtractor()

    async def plan(self, query: str) -> tuple[Plan, dict]:
        intent = await self._classifier.classify(query)

        if intent.intent == IntentType.PROCESS_ACTION and ("采购" in query or "购买" in query):
            if any(word in query for word in ("取消", "撤销", "不要", "别买", "不买", "拒绝")):
                return Plan(intent=intent.intent), {"unsupported_reason": "未发起采购申请"}
            entities = await self._extractor.extract_purchase(query)
            plan = Plan(
                intent=intent.intent,
                rationale="采购流程：查预算 → 预算门（超预算触发人工审批）→ 创建采购单 → 审查",
                steps=[
                    Step(
                        tool="query_budget",
                        args={"department": entities.department},
                        purpose="查询部门剩余预算",
                    ),
                    Step(
                        tool="__check_budget__",
                        args={},
                        purpose="预算门：预算内自动通过，超预算挂起等待人工审批",
                    ),
                    Step(
                        tool="create_purchase_order",
                        args={"__from_entities__": True},
                        purpose="创建采购申请单",
                    ),
                ],
            )
            return plan, {"entities": entities.as_dict()}

        if intent.intent == IntentType.PROCESS_ACTION:
            plan = Plan(
                intent=intent.intent,
                rationale="检测到流程操作意图，但当前仅支持采购流程",
                steps=[],
            )
            return plan, {"unsupported_reason": "当前流程操作仅支持采购申请"}

        if intent.intent == IntentType.DATA_QUERY:
            plan = Plan(
                intent=intent.intent,
                rationale="数据查询：对业务库执行只读统计",
                steps=[
                    Step(
                        tool="query_database",
                        args={
                            "sql": "SELECT department, COUNT(*) AS order_count, "
                            "SUM(total_amount) AS total FROM erp_orders GROUP BY department"
                        },
                        purpose="按部门汇总采购单",
                    ),
                ],
            )
            return plan, {}

        if intent.intent == IntentType.CHITCHAT:
            return Plan(intent=intent.intent, rationale="寒暄，无需工具", steps=[]), {}

        # kb_qa and the default path: retrieval-augmented lookup
        plan = Plan(
            intent=intent.intent,
            rationale="知识问答：混合检索知识库",
            steps=[
                Step(
                    tool="__kb_search__",
                    args={"query": query},
                    purpose="检索知识库（引用式回答）",
                ),
            ],
        )
        return plan, {}


def get_planner() -> Planner:
    return RuleBasedPlanner()
