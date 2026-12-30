# 根据近期主题补齐指代，再替换同义词。原始提问仍保留在会话中供用户回看。
"""Conversation-aware query rewriting (rule-based, no LLM).

Two passes:
1. Pronoun/coreference resolution: 它/它们/这个/那个/该 -> nearest noun phrase
   extracted from the previous user message (rule: last 2-6 char Chinese noun
   before the sentence end, falling back to the session topic keywords).
2. Synonym normalization via a small configurable lexicon, so retrieval gets
   canonical vocabulary (报销->差旅报销 stays, but 报销标准->报销制度 etc.).

An LLM-based rewriter can implement the same Protocol later (R3b).
"""

import re
from dataclasses import dataclass
from typing import Protocol

import jieba

from app.chat.session import HistoryMessage
from app.core.logging import get_logger

logger = get_logger(__name__)

_PRONOUNS = ("它们", "他们", "这个", "那个", "这些", "那些", "它", "他", "她", "该")

# synonym map applied to both history subject extraction and current query
_SYNONYMS: dict[str, str] = {
    "报销标准": "报销制度",
    "报销规定": "报销制度",
    "请假规定": "考勤与休假制度",
    "休假规定": "考勤与休假制度",
    "年假制度": "年假规定",
    "采购规定": "采购管理制度",
    "采购政策": "采购管理制度",
}

_TAIL_QUESTION = re.compile(r"(是什么|有哪些|有什么|怎么样|如何|多少|几多|呢|吗|[?？])+$")

_jieba_initialized = False


class QueryRewriter(Protocol):
    async def rewrite(self, query: str, history: list[HistoryMessage]) -> "RewriteResult": ...


@dataclass
class RewriteResult:
    original: str
    rewritten: str
    resolved_subject: str | None = None  # noun substituted for a pronoun
    changed: bool = False

    def as_dict(self) -> dict:
        return {
            "original": self.original,
            "rewritten": self.rewritten,
            "resolved_subject": self.resolved_subject,
            "changed": self.changed,
        }


def _ensure_jieba() -> None:
    global _jieba_initialized
    if not _jieba_initialized:
        jieba.initialize()
        _jieba_initialized = True


def _extract_last_subject(history: list[HistoryMessage]) -> str | None:
    """Topic of the most recent user message: last salient jieba word(s).

    「公司的年假规定是什么」 -> strip question tail -> 「公司的年假规定」
    -> jieba tail words 「年假」「规定」 -> subject 「年假规定」.
    """
    _ensure_jieba()
    for message in reversed(history):
        if message.role != "user":
            continue
        core = _TAIL_QUESTION.sub("", message.content.strip())
        if not core:
            continue
        # 默认词典可能将“年假”拆成两个单字。仅在主题提取中保留假期名称，
        # 避免修改 Jieba 全局词典影响知识库索引。
        leave = re.search(r"(年假|病假|事假|婚假|产假|陪产假)(规定|制度|政策)?$", core)
        if leave:
            return leave.group()
        words = [w for w in jieba.cut(core) if len(w.strip()) >= 2]
        if not words:
            continue
        last = words[-1]
        if len(last) == 2 and len(words) >= 2 and len(words[-2]) >= 2:
            return words[-2] + last
        return last
    return None


def _apply_synonyms(text: str) -> str:
    for source, target in _SYNONYMS.items():
        if source in text:
            text = text.replace(source, target)
    return text


class RuleBasedQueryRewriter:
    async def rewrite(self, query: str, history: list[HistoryMessage]) -> RewriteResult:
        rewritten = query.strip()
        subject: str | None = None

        # 第一步从最近的有效主题解析代词，避免无上下文时臆造主语。
        if any(p in rewritten for p in _PRONOUNS):
            subject = _extract_last_subject(history)
            if subject:
                for pronoun in _PRONOUNS:
                    rewritten = rewritten.replace(pronoun, subject)
                logger.debug("pronoun_resolved", subject=subject, query=rewritten)

        # 第二步归一化同义词，使相同业务概念能命中同一份制度。
        rewritten = _apply_synonyms(rewritten)

        changed = rewritten != query.strip()
        return RewriteResult(
            original=query, rewritten=rewritten, resolved_subject=subject, changed=changed
        )


def get_query_rewriter() -> QueryRewriter:
    return RuleBasedQueryRewriter()
