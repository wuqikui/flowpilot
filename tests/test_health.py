"""Unit tests for liveness/readiness endpoints (no backends required)."""


def test_healthz_ok(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"].count(".") == 2


def test_readyz_reports_all_components(client, offline_backends):
    """With backends unreachable, readiness must answer 503 fast and list components."""
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    for name in ("mysql", "postgres", "redis"):
        assert name in body["components"]
        assert body["components"][name]["ok"] is False
        assert body["components"][name]["error"]
