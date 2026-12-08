"""Pluggable tracing facade.

Contract every backend implements:

    tracer.trace(name, trace_id=..., metadata=...) -> Trace   # one business run
    trace.span(name, metadata=...)                  -> Span   # one step inside it
    trace/span: .set_input/.set_output/.set_metadata/.end

Rules (non-negotiable):
- Tracing must NEVER break the business flow: every backend method swallows
  its own exceptions (a dead Langfuse host degrades to a debug log, not a 500).
- Backend is chosen once via settings (``observability_provider``) and cached;
  tests call :func:`reset_tracer` to drop instances bound to other loops.
"""

import random
import threading
import uuid
from typing import Any, Protocol

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class Span(Protocol):
    def set_input(self, data: Any) -> None: ...
    def set_output(self, data: Any) -> None: ...
    def set_metadata(self, data: dict) -> None: ...
    def end(self) -> None: ...


class Trace(Protocol):
    def span(self, name: str, metadata: dict | None = None) -> Span: ...
    def set_input(self, data: Any) -> None: ...
    def set_output(self, data: Any) -> None: ...
    def set_metadata(self, data: dict) -> None: ...
    def end(self) -> None: ...


class Tracer(Protocol):
    def trace(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> Trace: ...
    def span(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> Span:
        """Standalone span attached to a trace by id (for nodes that only know
        the business run id, e.g. graph executor steps)."""
        ...
    def flush(self) -> None: ...


# ---------------------------------------------------------------------------
# Noop backend: records events in memory (bounded) — free, and doubles as the
# test double: assertions run against tracer.events.
# ---------------------------------------------------------------------------


class NoopSpan:
    def __init__(self, events: list, **info: Any) -> None:
        self._events = events
        self._info = info
        self._append({"type": "span_start", **info})

    def _append(self, event: dict) -> None:
        try:
            if len(self._events) < 10_000:
                self._events.append(event)
        except Exception:  # noqa: BLE001 - never break business flow
            pass

    def set_input(self, data: Any) -> None:
        self._append({"type": "span_input", **self._info, "input": data})

    def set_output(self, data: Any) -> None:
        self._append({"type": "span_output", **self._info, "output": data})

    def set_metadata(self, data: dict) -> None:
        self._append({"type": "span_metadata", **self._info, "metadata": data})

    def end(self) -> None:
        self._append({"type": "span_end", **self._info})


class NoopTrace:
    def __init__(
        self, events: list, trace_id: str | None, name: str, metadata: dict | None
    ) -> None:
        self._events = events
        self._info = {
            "trace_id": trace_id or uuid.uuid4().hex[:16],
            "trace_name": name,
        }
        try:
            if len(self._events) < 10_000:
                self._events.append(
                    {"type": "trace_start", **self._info, "metadata": metadata or {}}
                )
        except Exception:  # noqa: BLE001
            pass

    def span(self, name: str, metadata: dict | None = None) -> NoopSpan:
        return NoopSpan(self._events, span_name=name, span_metadata=metadata or {}, **self._info)

    def set_input(self, data: Any) -> None:
        try:
            if len(self._events) < 10_000:
                self._events.append({"type": "trace_input", **self._info, "input": data})
        except Exception:  # noqa: BLE001
            pass

    def set_output(self, data: Any) -> None:
        try:
            if len(self._events) < 10_000:
                self._events.append({"type": "trace_output", **self._info, "output": data})
        except Exception:  # noqa: BLE001
            pass

    def set_metadata(self, data: dict) -> None:
        try:
            if len(self._events) < 10_000:
                self._events.append({"type": "trace_metadata", **self._info, "metadata": data})
        except Exception:  # noqa: BLE001
            pass

    def end(self) -> None:
        try:
            if len(self._events) < 10_000:
                self._events.append({"type": "trace_end", **self._info})
        except Exception:  # noqa: BLE001
            pass


class NoopTracer:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def trace(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> NoopTrace:
        return NoopTrace(self.events, trace_id, name, metadata)

    def span(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> NoopSpan:
        info = {"span_name": name, "span_metadata": metadata or {}, "trace_id": trace_id}
        return NoopSpan(self.events, **info)

    def flush(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Langfuse backend (self-hosted server; SDK buffers and ships in background)
# ---------------------------------------------------------------------------


class LangfuseTracer:
    """Ships traces to the self-hosted Langfuse server via the official SDK.

    The client is created lazily and defensively: a missing package or an
    unreachable host must only ever cost a debug log line.
    """

    def __init__(self, public_key: str, secret_key: str, host: str) -> None:
        self._client = None
        try:
            from langfuse import Langfuse

            self._client = Langfuse(
                public_key=public_key, secret_key=secret_key, host=host
            )
            logger.info("langfuse_tracer_ready", host=host)
        except Exception as exc:  # noqa: BLE001 - degrade, never break
            logger.debug("langfuse_tracer_init_failed", error=str(exc))
            self._client = None

    def trace(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> "LfTrace":
        return LfTrace(self._client, name, trace_id, metadata)

    def span(
        self, name: str, trace_id: str | None = None, metadata: dict | None = None
    ) -> "LfSpan":
        native = None
        if self._client is not None:
            try:
                native = self._client.span(
                    trace_id=trace_id or None, name=name, metadata=metadata or {}
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_create_failed", error=str(exc))
        return LfSpan(native)

    def flush(self) -> None:
        if self._client is None:
            return
        try:
            self._client.flush()
        except Exception as exc:  # noqa: BLE001
            logger.debug("langfuse_flush_failed", error=str(exc))


class LfTrace:
    def __init__(self, client: Any, name: str, trace_id: str | None, metadata: dict | None) -> None:
        self._client = client
        self._native = None
        if client is not None:
            try:
                self._native = client.trace(id=trace_id or None, name=name, metadata=metadata or {})
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_trace_create_failed", error=str(exc))

    def span(self, name: str, metadata: dict | None = None) -> "LfSpan":
        native = None
        if self._native is not None:
            try:
                native = self._native.span(name=name, metadata=metadata or {})
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_create_failed", error=str(exc))
        return LfSpan(native)

    def set_input(self, data: Any) -> None:
        if self._native is not None:
            try:
                self._native.update(input=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_trace_update_failed", error=str(exc))

    def set_output(self, data: Any) -> None:
        if self._native is not None:
            try:
                self._native.update(output=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_trace_update_failed", error=str(exc))

    def set_metadata(self, data: dict) -> None:
        if self._native is not None:
            try:
                self._native.update(metadata=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_trace_update_failed", error=str(exc))

    def end(self) -> None:
        # Langfuse traces have no explicit end; flush happens server-side.
        return None


class LfSpan:
    def __init__(self, native: Any) -> None:
        self._native = native

    def set_input(self, data: Any) -> None:
        if self._native is not None:
            try:
                self._native.update(input=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_update_failed", error=str(exc))

    def set_output(self, data: Any) -> None:
        if self._native is not None:
            try:
                self._native.update(output=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_update_failed", error=str(exc))

    def set_metadata(self, data: dict) -> None:
        if self._native is not None:
            try:
                self._native.update(metadata=data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_update_failed", error=str(exc))

    def end(self) -> None:
        if self._native is not None:
            try:
                self._native.end()
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse_span_end_failed", error=str(exc))


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_tracer: Tracer | None = None
_tracer_lock = threading.Lock()


def _sampled_in() -> bool:
    rate = get_settings().tracing_sample_rate
    return rate >= 1.0 or random.random() < rate


def get_tracer() -> Tracer:
    """Process-wide tracer (thread-safe first creation)."""
    global _tracer
    if _tracer is None:
        with _tracer_lock:
            if _tracer is None:
                _tracer = _build_tracer()
    return _tracer


def _build_tracer() -> Tracer:
    if not _sampled_in():
        return NoopTracer()
    settings = get_settings()
    if settings.observability_provider == "langfuse":
        return LangfuseTracer(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
    return NoopTracer()


def reset_tracer() -> None:
    """Drop the cached tracer (loop/backend hygiene between tests)."""
    global _tracer
    _tracer = None
