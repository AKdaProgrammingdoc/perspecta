"""Database- and RQ-backed operational summary for the demo dashboard."""

import os
from datetime import datetime, timedelta, timezone

import redis
from rq import Queue, Worker
from rq.registry import FailedJobRegistry, StartedJobRegistry
from sqlalchemy.orm import Session

from infra.app.db import engine
from infra.app.models import AuditRow, PersonaResultRow

QUEUE_NAME = "perspecta"
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")


def _percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    values.sort()
    index = max(0, int(0.95 * len(values) + 0.999999) - 1)
    return round(values[index], 3)


def snapshot() -> dict:
    now = datetime.now(timezone.utc)
    hour_ago = now - timedelta(hours=1)
    redis_conn = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    queue = Queue(QUEUE_NAME, connection=redis_conn)
    with Session(engine) as db:
        audits_last_hour = db.query(AuditRow).filter(AuditRow.created_at >= hour_ago).count()
        audit_rows = (
            db.query(AuditRow.audit_id, AuditRow.status, AuditRow.created_at, AuditRow.completed_at)
            .filter(AuditRow.created_at >= hour_ago)
            .all()
        )
        audit_ids = [row.audit_id for row in audit_rows]
        persona_rows = (
            db.query(PersonaResultRow)
            .filter(PersonaResultRow.audit_id.in_(audit_ids))
            .all()
            if audit_ids
            else []
        )

    terminal = [row for row in persona_rows if row.status in {"success", "failed", "gave_up"}]
    succeeded = sum(1 for row in terminal if row.status == "success")
    audit_durations = [
        (row.completed_at - row.created_at).total_seconds()
        for row in audit_rows
        if row.status == "done" and row.completed_at is not None
    ]

    started = StartedJobRegistry(QUEUE_NAME, connection=redis_conn)
    failed = FailedJobRegistry(QUEUE_NAME, connection=redis_conn)
    workers = Worker.all(connection=redis_conn, queue=queue)
    return {
        "generated_at": now.isoformat(),
        "queue_depth": queue.count,
        "worker_count": len(workers),
        "active_jobs": len(started.get_job_ids()),
        "failed_jobs": len(failed.get_job_ids()),
        "audits_last_hour": audits_last_hour,
        "p95_audit_duration_s": _percentile95(audit_durations),
        "persona_success_rate": round(succeeded / len(terminal), 4) if terminal else None,
        "llm_tokens_last_hour": sum(int(row.tokens or 0) for row in persona_rows),
        "llm_cost_usd_last_hour": round(sum(float(row.cost_usd or 0.0) for row in persona_rows), 6),
        "terminal_persona_jobs_last_hour": len(terminal),
    }
