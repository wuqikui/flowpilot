"""Health and readiness API routes."""

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from app import __version__
from app.db.health import ComponentStatus, check_all

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    version: str


class ReadinessResponse(BaseModel):
    status: str
    components: dict[str, dict]


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Liveness probe: the process is up. Never touches backends."""
    return HealthResponse(status="ok", version=__version__)


@router.get("/readyz", response_model=ReadinessResponse)
async def readyz(response: Response) -> ReadinessResponse:
    """Readiness probe: all backend components reachable."""
    components: list[ComponentStatus] = await check_all()
    ok = all(c.ok for c in components)
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ok" if ok else "degraded",
        components={c.name: c.as_dict() for c in components},
    )
