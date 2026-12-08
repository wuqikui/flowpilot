"""Retrieval / classification metrics — pure functions, no IO, fully unit-testable.

All ranking metrics take a ranked list of identifiers and the relevant set;
higher is better for every metric here.
"""

import math


def recall_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Fraction of relevant items present in the top-k of the ranked list."""
    if not relevant:
        return 0.0
    top = set(ranked[:k])
    return len(top & relevant) / len(relevant)


def precision_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Fraction of the top-k that is relevant."""
    if k <= 0:
        return 0.0
    top = ranked[:k]
    return len(set(top) & relevant) / len(top)


def mrr(ranked: list[str], relevant: set[str]) -> float:
    """Mean reciprocal rank of the first relevant item (1/rank, 0 if absent)."""
    for rank, item in enumerate(ranked, start=1):
        if item in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Normalized discounted cumulative gain with binary relevance."""
    if not relevant:
        return 0.0
    dcg = sum(
        1.0 / math.log2(i + 2)
        for i, item in enumerate(ranked[:k])
        if item in relevant
    )
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return dcg / ideal if ideal else 0.0


def keyword_hit_rate(text: str, keywords: list[str]) -> float:
    """Fraction of keywords present in the text — the offline proxy for answer
    relevance used by the RuleBasedJudge."""
    if not keywords:
        return 1.0
    hits = sum(1 for kw in keywords if kw in text)
    return hits / len(keywords)


def accuracy(passed: int, total: int) -> float:
    return passed / total if total else 0.0
