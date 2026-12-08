"""Unit tests: rule-based query rewriting."""

from app.chat.rewriter import RuleBasedQueryRewriter
from app.chat.session import HistoryMessage


async def test_pronoun_resolved_from_history():
    # History contains ONLY prior turns — the current query is not part of it
    # (production passes prior_history, excluding the just-appended message).
    history = [
        HistoryMessage(role="user", content="公司的差旅报销制度是什么"),
        HistoryMessage(role="assistant", content="报销制度如下……"),
    ]
    result = await RuleBasedQueryRewriter().rewrite("它的上限金额是多少", history)
    assert result.resolved_subject == "报销制度"
    assert "它的" not in result.rewritten
    assert "报销制度" in result.rewritten
    assert result.changed


async def test_synonym_normalized():
    result = await RuleBasedQueryRewriter().rewrite("公司的报销标准是什么", history=[])
    assert "报销制度" in result.rewritten
    assert result.changed


async def test_clean_query_untouched():
    original = "采购管理制度里对紧急采购的要求是什么"
    result = await RuleBasedQueryRewriter().rewrite(original, history=[])
    assert result.rewritten == original
    assert not result.changed


async def test_pronoun_without_history_stays():
    original = "这个怎么办理"
    result = await RuleBasedQueryRewriter().rewrite(original, history=[])
    assert result.rewritten == original
