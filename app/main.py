"""FlowPilot application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.routes import agent, chat, erp, health, kb, tools
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.db import mysql, postgres
from app.db import redis as redis_db

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(get_settings().log_level, json_output=get_settings().env == "prod")
    logger.info("startup", version=__version__, env=get_settings().env)
    yield
    # Shutdown path must never raise (loop-bound clients in tests, half-open
    # sockets in prod): log and continue.
    for closer in (mysql.close_engine, postgres.close_engine, redis_db.close_redis):
        try:
            await closer()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "shutdown_close_failed",
                closer=getattr(closer, "__name__", str(closer)),
                error=str(exc),
            )
    try:
        import asyncio

        from app.observability.tracer import get_tracer

        await asyncio.to_thread(get_tracer().flush)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tracer_flush_failed", error=str(exc))
    logger.info("shutdown_complete")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="FlowPilot",
        description="Enterprise multi-agent process automation and knowledge platform",
        version=__version__,
        lifespan=lifespan,
    )
    if settings.metrics_enabled:
        from app.observability.metrics import MetricsMiddleware, metrics_endpoint

        app.add_middleware(MetricsMiddleware)
        app.add_route("/metrics", metrics_endpoint, methods=["GET"])

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(health.router)  # probes stay at root for infra conventions
    app.include_router(kb.router, prefix=settings.api_prefix)
    app.include_router(chat.router, prefix=settings.api_prefix)
    app.include_router(erp.router, prefix=settings.api_prefix)
    app.include_router(tools.router, prefix=settings.api_prefix)
    app.include_router(agent.router, prefix=settings.api_prefix)
    return app


app = create_app()
