# 结合关键词与疑问语气区分咨询和办理。未命中时先尝试知识检索，由证据门槛决定是否拒答。
"""Intent classification for incoming user messages.

R3a ships a transparent rule-based classifier: scored keyword lexicons per
intent, no LLM required, fully testable. ``IntentClassifier`` is a Protocol so
an LLM-powered classifier can drop in later without touching callers.
"""

import re
from dataclasses import dataclass, field
from typing import Protocol

from app.core.logging import get_logger

logger = get_logger(__name__)


class IntentType:
    KB_QA = "kb_qa"  # 知识问答（制度/手册/表格）
    DATA_QUERY = "data_query"  # 经营数据查询（未来走 Text2SQL）
    PROCESS_ACTION = "process_action"  # 流程操作（未来走工作流/工具）
    CHITCHAT = "chitchat"  # 寒暄/无关


@dataclass
class IntentResult:
    intent: str
    confidence: float  # normalized score in [0, 1]
    matched: dict = field(default_factory=dict)  # intent -> matched keywords

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "confidence": round(self.confidence, 3),
            "matched": self.matched,
        }


# Keyword lexicons (extendable via settings later if needed).
_LEXICONS: dict[str, list[str]] = {
    IntentType.DATA_QUERY: [
        "统计", "报表", "多少条", "数据", "汇总", "环比", "同比", "趋势",
        "平均值", "总数", "占比", "排名", "上个月", "本月", "本季度",
    ],
    IntentType.PROCESS_ACTION: [
        "提交", "申请", "审批", "报销", "请假", "采购", "下单", "创建",
        "发起", "取消", "预约", "安排会议", "帮我", "给我办",
    ],
    IntentType.KB_QA: [
        "是什么", "什么是", "怎么", "如何", "规定", "制度", "政策", "流程",
        "标准", "上限", "下限", "条件", "要求", "需要什么", "在哪", "手册",
        "说明", "多少天", "多少钱", "能否", "可以吗",
    ],
}

_CHITCHAT_PATTERNS = [
    r"^(你好|您好|hi|hello|嗨|在吗|在么)",
    r"^(谢谢|感谢|辛苦)",
    r"^(你是谁|你叫什么|你会什么)",
    r"^(哈哈|呵呵|ok|好的?|嗯+)$",
]


# Question markers: a question word almost always means 「查询」而非「执行操作」，
# e.g. 需要谁审批 is a question about the process, not a process request.
_QUESTION_MARKERS = re.compile(r"谁|什么|多少|哪里|哪儿|怎么|如何|为什么|几时|何时|吗[?？]?|[?？]")

# Explicit action verbs signal an operation request even inside a question.
_STRONG_ACTION_WORDS = ("提交", "申请", "发起", "创建", "下单", "预约", "取消", "安排")


class IntentClassifier(Protocol):
    async def classify(self, text: str) -> IntentResult: ...


class RuleBasedIntentClassifier:
    """Score each lexicon; longest keyword matches weigh more. Question
    markers boost KB_QA so questions about processes outrank process verbs
    that merely appear inside them."""

    async def classify(self, text: str) -> IntentResult:
        lowered = text.lower().strip()
        scores: dict[str, float] = {}
        matched: dict[str, list[str]] = {}

        for intent, keywords in _LEXICONS.items():
            score = 0.0
            hits: list[str] = []
            for keyword in keywords:
                kw = keyword.strip().lower()
                if kw and kw in lowered:
                    score += 1.0 + 0.1 * len(kw)
                    hits.append(kw)
            if score:
                scores[intent] = score
                matched[intent] = hits

        has_question = bool(_QUESTION_MARKERS.search(lowered))
        has_action = any(word in lowered for word in _STRONG_ACTION_WORDS)
        if has_question:
            if has_action:
                # 提交申请+问句("怎么提交申请") still leans query, but keeps the
                # action score competitive.
                scores[IntentType.KB_QA] = scores.get(IntentType.KB_QA, 0.0) + 2.0
                matched.setdefault(IntentType.KB_QA, []).append("question-marker")
            else:
                # Pure question about something (需要谁审批): KB_QA wins outright.
                boost = (max(scores.values()) if scores else 0.0) + 2.0
                scores[IntentType.KB_QA] = scores.get(IntentType.KB_QA, 0.0) + boost
                matched.setdefault(IntentType.KB_QA, []).append("question-marker")

        # 只有业务意图都没有得分时才识别寒暄，避免一句“你好”遮盖后面的请求。
        if not scores:
            for pattern in _CHITCHAT_PATTERNS:
                if re.search(pattern, lowered):
                    return IntentResult(
                        intent=IntentType.CHITCHAT,
                        confidence=0.6,
                        matched={"chitchat": [pattern]},
                    )

        if not scores:
            # Default to KB QA: unknown questions still deserve a retrieval try.
            return IntentResult(intent=IntentType.KB_QA, confidence=0.3, matched={})

        best = max(scores, key=scores.get)  # type: ignore[arg-type]
        total = sum(scores.values())
        confidence = scores[best] / total
        logger.debug("intent_classified", intent=best, confidence=round(confidence, 3))
        return IntentResult(intent=best, confidence=confidence, matched=matched)


def get_intent_classifier() -> IntentClassifier:
    """Factory: swap in an LLM classifier here once available (R3b+)."""
    return RuleBasedIntentClassifier()
