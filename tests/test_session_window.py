"""Unit tests: history windowing."""

from app.chat.session import HistoryMessage, build_history_window


def _history(n: int, content: str = "x" * 100) -> list[HistoryMessage]:
    return [HistoryMessage(role="user", content=content) for _ in range(n)]


def test_window_respects_budget():
    window = build_history_window(_history(10), max_chars=350)
    assert len(window) == 3  # 100 chars each, 350 budget -> 3 whole messages
    assert all("content" in m and m["role"] == "user" for m in window)


def test_window_keeps_most_recent():
    history = [HistoryMessage(role="user", content=f"msg{i}") for i in range(5)]
    window = build_history_window(history, max_chars=20)
    assert window[-1]["content"] == "msg4"


def test_window_always_keeps_one():
    window = build_history_window([HistoryMessage(role="user", content="x" * 500)], max_chars=10)
    assert len(window) == 1
