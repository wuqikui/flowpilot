"""Integration tests: require docker compose services (MySQL/PostgreSQL/Redis).

Auto-skipped when the three ports are not reachable locally.
"""

import socket

import pytest

pytestmark = pytest.mark.integration


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def _backends_available() -> bool:
    return all(_port_open("localhost", p) for p in (3306, 5432, 6379))


@pytest.fixture(scope="module")
def require_backends():
    if not _backends_available():
        pytest.skip("backends not running (start with: docker compose up -d)")


def test_readyz_ok_when_backends_up(client, require_backends):
    resp = client.get("/readyz")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    for name, comp in body["components"].items():
        assert comp["ok"] is True, f"{name} not ready: {comp}"
        assert "latency_ms" in comp


def test_readyz_latency_bounded(client, require_backends):
    resp = client.get("/readyz")
    assert resp.status_code == 200
    for comp in resp.json()["components"].values():
        assert comp["latency_ms"] < 3000
