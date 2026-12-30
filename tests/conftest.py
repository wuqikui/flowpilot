# 统一异步事件循环和模拟任务队列。集成测试可能重置数据，必须先明确启用。
"""Shared pytest fixtures."""

import os

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def pytest_collection_modifyitems(items):
    if os.getenv("FLOWPILOT_ALLOW_TEST_RESET") != "1":
        for item in items:
            if item.get_closest_marker("integration"):
                item.add_marker(pytest.mark.skip(reason="requires disposable test databases"))


@pytest.fixture(scope="session")
def client() -> TestClient:
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session", autouse=True)
async def _fresh_loop_bound_globals():
    """Run ALL async tests on one shared (session) event loop and drop any
    global clients created on foreign loops before the session starts.

    Production runs on a single loop; mirroring that here means the global
    engines/Redis client are created once and reused across tests instead of
    being rebuilt per test (which hammered the Docker port proxy with
    short-lived connections and caused 3s connect timeouts).
    """
    from app.db import mysql, postgres
    from app.db import redis as redis_db

    mysql.reset_engine()
    postgres.reset_engine()
    redis_db.reset_redis()
    yield


@pytest.fixture(autouse=True)
def _discard_stale_globals(monkeypatch, tmp_path):
    """Before each test, drop global references created on other loops.

    No network IO: graceful close of a client bound to a dead loop raises
    ("Future attached to a different loop"). Same-loop objects (the common case
    now that async tests share the session loop) are simply kept — reset here
    only discards references; recreation is cheap.
    """
    from app.core.config import get_settings
    from app.db import mysql, postgres
    from app.db import redis as redis_db

    # Tests never run real Celery workers: tasks execute eagerly/synchronously.
    from app.tasks.celery_app import celery_app

    # Keep the suite hermetic: local .env may enable Langfuse tracing, tests
    # pin the in-memory tracer (opt back in per-test with explicit env).
    monkeypatch.setenv("FLOWPILOT_OBSERVABILITY_PROVIDER", "noop")
    monkeypatch.setenv("FLOWPILOT_CHECKPOINT_PATH", str(tmp_path / "graph.sqlite"))

    celery_app.conf.task_always_eager = True
    celery_app.conf.broker_url = "memory://"

    mysql.reset_engine()
    postgres.reset_engine()
    redis_db.reset_redis()
    from app.observability.tracer import reset_tracer

    reset_tracer()
    get_settings.cache_clear()
    yield


@pytest.fixture
def offline_backends(monkeypatch):
    """Point every backend at an unreachable local port.

    Makes the "degraded" readiness behaviour hermetic: independent of whether
    real services happen to be running on the default ports. The autouse
    fixture above has already disposed engines, so new connections pick up
    these URLs.
    """
    from app.core.config import get_settings

    get_settings.cache_clear()
    dead = "127.0.0.1"  # nothing listens on port 1
    monkeypatch.setenv("FLOWPILOT_MYSQL_URL", f"mysql+aiomysql://t:t@{dead}:1/t")
    monkeypatch.setenv("FLOWPILOT_POSTGRES_URL", f"postgresql+asyncpg://t:t@{dead}:1/t")
    monkeypatch.setenv("FLOWPILOT_REDIS_URL", f"redis://{dead}:1/0")
    yield
    get_settings.cache_clear()
