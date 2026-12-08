"""Celery application (Redis broker/backend).

Run the worker on Windows with::

    celery -A app.tasks.celery_app worker --pool=solo --loglevel=info

Periodic escalation (celery beat, production)::

    celery -A app.tasks.celery_app beat --loglevel=info
"""

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()
# DB 1 keeps the broker/backend traffic away from the app-cache DB 0.
broker_url = settings.redis_url.replace("/0", "/1")

celery_app = Celery(
    "flowpilot",
    broker=broker_url,
    backend=broker_url,
    include=["app.tasks.notifications"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    # In tests we import-time switch to eager via conf override; workers use
    # the real broker (Windows: --pool=solo).
    task_track_started=True,
)

celery_app.conf.beat_schedule = {
    "escalate-stale-approvals-every-minute": {
        "task": "app.tasks.notifications.escalate_stale_approvals",
        # every minute in demo; production would use a saner window
        "schedule": crontab(),
    },
}
