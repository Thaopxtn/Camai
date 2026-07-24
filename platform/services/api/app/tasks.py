from __future__ import annotations

from celery import Celery

from .config import settings


celery_app = Celery("camai", broker=settings.celery_broker_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    timezone="Asia/Bangkok",
)


@celery_app.task(name="camai.health")
def health_task() -> dict:
    return {"status": "ok"}
