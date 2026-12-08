"""Observability facade: tracing (Langfuse) + Prometheus metrics (R8).

Public surface (used across the codebase):

- ``get_tracer()`` — pluggable tracer (``noop`` records in memory,
  ``langfuse`` ships spans to the self-hosted Langfuse server).
- ``app.observability.metrics`` — process-global Prometheus collectors.
"""

from app.observability.tracer import get_tracer, reset_tracer

__all__ = ["get_tracer", "reset_tracer"]
