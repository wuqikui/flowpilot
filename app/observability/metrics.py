"""Prometheus metrics: HTTP + business collectors, and the /metrics route.

Counters/Histograms are process-global and monotonic — safe to share across
tests. Route templates (not raw paths) label HTTP metrics to bound
cardinality; /metrics and probes are excluded from counting.
"""

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

HTTP_REQUESTS = Counter(
    "flowpilot_http_requests_total", "HTTP requests", ["method", "path", "status"]
)
HTTP_LATENCY = Histogram(
    "flowpilot_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
AGENT_RUNS = Counter("flowpilot_agent_runs_total", "Agent runs", ["status"])
TOOL_CALLS = Counter("flowpilot_tool_calls_total", "Tool calls", ["tool", "ok"])
HITL_INTERRUPTS = Counter("flowpilot_hitl_interrupts_total", "HITL budget interrupts")
APPROVAL_DECISIONS = Counter(
    "flowpilot_approval_decisions_total", "Human approval decisions", ["decision"]
)
CHAT_TURNS = Counter("flowpilot_chat_turns_total", "Chat turns", ["intent"])
RAG_REFUSALS = Counter("flowpilot_rag_refusals_total", "RAG refusals (out-of-domain)")

_UNCOUNTED_PATHS = {"/metrics", "/healthz", "/readyz", "/favicon.ico"}


class MetricsMiddleware:
    """Pure ASGI middleware: latency histogram + request counter per route."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in _UNCOUNTED_PATHS:
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET")
        status_holder = {"status": 500}
        import time

        started = time.perf_counter()

        async def send_wrapper(message) -> None:  # noqa: ANN001
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            # Route template wins over the raw path when routing matched.
            route = scope.get("route")
            route_path = getattr(route, "path", "<unmatched>")
            if route is not None:
                # APIRoute.path excludes the router prefix — re-add it so
                # labels match the externally visible URL template.
                from app.core.config import get_settings

                prefix = get_settings().api_prefix
                if not route_path.startswith(prefix + "/"):
                    route_path = prefix + route_path
            status = str(status_holder["status"])
            HTTP_REQUESTS.labels(method=method, path=route_path, status=status).inc()
            HTTP_LATENCY.labels(method=method, path=route_path).observe(elapsed)


async def metrics_endpoint(_: Request) -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
