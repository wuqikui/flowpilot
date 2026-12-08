"""Unit tests: rule-based intent classification."""

import pytest

from app.chat.intent import IntentType, RuleBasedIntentClassifier


@pytest.fixture(scope="module")
def classifier() -> RuleBasedIntentClassifier:
    return RuleBasedIntentClassifier()


async def test_kb_qa_hits_policy_question(classifier):
    result = await classifier.classify("采购金额超过5万元需要谁审批")
    assert result.intent == IntentType.KB_QA


async def test_data_query_hits_stats_question(classifier):
    result = await classifier.classify("统计一下上个月的报销单总数")
    assert result.intent == IntentType.DATA_QUERY


async def test_process_action_hits_operation(classifier):
    result = await classifier.classify("帮我提交一个服务器采购申请")
    assert result.intent == IntentType.PROCESS_ACTION


async def test_chitchat_when_no_keywords(classifier):
    result = await classifier.classify("你好")
    assert result.intent == IntentType.CHITCHAT


async def test_unknown_defaults_to_kb_qa(classifier):
    result = await classifier.classify("量子纠缠在通信中的应用")
    assert result.intent == IntentType.KB_QA
    assert 0.0 <= result.confidence <= 1.0
