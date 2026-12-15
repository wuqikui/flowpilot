"""Entity extraction from natural-language queries (rule-based, no LLM).

Extracts purchase parameters (item/quantity/unit_price/department) from
queries like 「帮我提交一个采购申请，买2台服务器，单价62000元，技术部」.
An LLM-based extractor can implement the same Protocol later (R3b) — until
then the rule version keeps the agent loop fully testable offline.
"""

import re
from dataclasses import dataclass
from typing import Protocol

_KNOWN_DEPARTMENTS = ("技术部", "市场部", "行政部", "财务部", "人事部", "运营部")

_PRICE = re.compile(
    r"(?:单价|价格)\s*(?:是|为)?\s*"
    r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]{1,2})?\s*(万)?\s*"
    r"(?=元|块|[,，。；;\s](?![0-9])|$)"
)
# One combined match anchored on the purchase verb: 「买2台服务器」. Quantities
# NOT preceded by 买/购买 (e.g. 提交一个采购申请) must not count.
_BUY = re.compile(
    r"(?:买|购买)\s*(?:([0-9一二两三四五六七八九十]+)\s*(台|个|件|套|把|张|支|盒|箱))?"
    r"\s*([\u4e00-\u9fa5A-Za-z0-9]+)"
)

_CN_NUM = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _parse_quantity(raw: str) -> int | None:
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    return _CN_NUM.get(raw)


@dataclass
class PurchaseEntities:
    item: str | None = None
    quantity: int | None = None
    unit_price: float | None = None
    department: str | None = None

    def missing(self) -> list[str]:
        required = {
            "item": self.item,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "department": self.department,
        }
        return [name for name, value in required.items() if value is None]

    def as_dict(self) -> dict:
        return {
            "item": self.item,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "department": self.department,
            "missing": self.missing(),
        }


class EntityExtractor(Protocol):
    async def extract_purchase(self, query: str) -> PurchaseEntities: ...


class RuleBasedEntityExtractor:
    async def extract_purchase(self, query: str) -> PurchaseEntities:
        entities = PurchaseEntities()

        if match := _BUY.search(query):
            if match.group(1):
                entities.quantity = _parse_quantity(match.group(1))
            item = match.group(3)
            # cut at department names if captured greedily
            for dept in _KNOWN_DEPARTMENTS:
                item = item.replace(dept, "")
            entities.item = item.strip() or None

        prices = list(_PRICE.finditer(query))
        if len(prices) == 1 and query.count("买") == 1:
            whole, fraction, wan = prices[0].groups()
            # Scale in integer cents to avoid binary rounding in the budget check.
            cents = int(whole.replace(",", "")) * 100 + int((fraction or ".0")[1:].ljust(2, "0"))
            if cents < 10**12:
                entities.unit_price = cents * 100 if wan else cents / 100

        departments = [dept for dept in _KNOWN_DEPARTMENTS if dept in query]
        if len(departments) == 1:
            entities.department = departments[0]

        return entities


def get_entity_extractor() -> EntityExtractor:
    return RuleBasedEntityExtractor()
