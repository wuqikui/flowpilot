"""Health check helpers probing each backend component with strict timeouts."""

import asyncio
import time
from dataclasses import dataclass

from app.core.logging import get_logger
from app.db import mysql, postgres
from app.db import redis as redis_db

logger = get_logger(__name__)

CHECK_TIMEOUT_SECONDS = 3.0


@dataclass
class ComponentStatus:
    name: str
    ok: bool
    latency_ms: float | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        result = {"ok": self.ok}
        if self.latency_ms is not None:
            result["latency_ms"] = round(self.latency_ms, 1)
        if self.error is not None:
            result["error"] = self.error
        return result


async def _check(name: str, probe) -> ComponentStatus:  # noqa: ANN001 - internal
    start = time.perf_counter()
    try:
        await asyncio.wait_for(probe(), timeout=CHECK_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - any failure means not ready
        logger.warning("health_check_failed", component=name, error=str(exc))
        return ComponentStatus(name=name, ok=False, error=type(exc).__name__)
    latency = (time.perf_counter() - start) * 1000
    return ComponentStatus(name=name, ok=True, latency_ms=latency)


async def check_mysql() -> ComponentStatus:
    async def probe() -> None:
        engine = mysql.get_engine()
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")

    return await _check("mysql", probe)


async def check_postgres() -> ComponentStatus:
    async def probe() -> None:
        engine = postgres.get_engine()
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")

    return await _check("postgres", probe)


async def check_redis() -> ComponentStatus:
    async def probe() -> None:
        await redis_db.get_redis().ping()

    return await _check("redis", probe)


async def check_all() -> list[ComponentStatus]:
    """Probe all components concurrently; never raises."""
    results = await asyncio.gather(
        check_mysql(), check_postgres(), check_redis(), return_exceptions=True
    )
    fixed: list[ComponentStatus] = []
    for name, res in zip(("mysql", "postgres", "redis"), results, strict=True):
        if isinstance(res, ComponentStatus):
            fixed.append(res)
        else:  # unexpected exception escaped the guard
            fixed.append(ComponentStatus(name=name, ok=False, error=type(res).__name__))
    return fixed
