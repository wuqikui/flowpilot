"""Unit tests: entity extraction and planner templates."""

from app.agent.entities import RuleBasedEntityExtractor
from app.agent.planner import RuleBasedPlanner
from app.chat.intent import IntentType


async def test_extract_purchase_entities():
    extractor = RuleBasedEntityExtractor()
    query = "帮我提交一个采购申请，买2台服务器，单价62000元，技术部"
    entities = await extractor.extract_purchase(query)
    assert entities.quantity == 2
    assert entities.unit_price == 62000.0
    assert entities.department == "技术部"
    assert entities.item == "服务器"
    assert entities.missing() == []


async def test_extract_partial_entities():
    extractor = RuleBasedEntityExtractor()
    entities = await extractor.extract_purchase("买一台打印机")
    assert entities.quantity == 1
    assert entities.item == "打印机"
    assert set(entities.missing()) == {"unit_price", "department"}


async def test_planner_purchase_flow():
    planner = RuleBasedPlanner()
    plan, extras = await planner.plan("帮我提交一个采购申请，买2台服务器，单价62000元，技术部")
    assert plan.intent == IntentType.PROCESS_ACTION
    assert [s.tool for s in plan.steps] == [
        "query_budget",
        "__check_budget__",
        "create_purchase_order",
    ]
    assert extras["entities"]["quantity"] == 2


async def test_planner_kb_qa_flow():
    planner = RuleBasedPlanner()
    plan, extras = await planner.plan("采购金额超过5万元需要谁审批")
    assert plan.intent == IntentType.KB_QA
    assert plan.steps[0].tool == "__kb_search__"
    assert extras == {}


async def test_planner_data_query_flow():
    planner = RuleBasedPlanner()
    plan, _ = await planner.plan("统计一下各部门的采购单总数")
    assert plan.intent == IntentType.DATA_QUERY
    assert plan.steps[0].tool == "query_database"
