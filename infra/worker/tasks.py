"""RQ job entry points shared by api (enqueue) and worker (execute).

Step 5: `run_persona_job` loads the audit, calls the persona engine, and
writes the full PersonaResult (steps/failure/video_url/duration/tokens/
cost) back to Postgres, then updates the audit status. The engine is
loaded through a seam: P2's `engine.runner.run_persona` when it exists,
otherwise the deterministic fake in infra.worker.fake_engine.
"""

import logging
import time
from datetime import datetime, timezone

from infra.app.alerts import notify_worker_failure
from infra.app.db import SessionLocal
from infra.app.models import AuditRow, PersonaResultRow

logger = logging.getLogger(__name__)
TERMINAL_STATUSES = {"success", "failed", "gave_up"}


def _load_run_persona():
    try:
        from engine.runner import run_persona

        return run_persona, "engine.runner.run_persona"
    except ImportError:
        from infra.worker.fake_engine import run_persona

        return run_persona, "infra.worker.fake_engine.run_persona (fake)"


def _refresh_audit_status(db, audit: AuditRow) -> None:
    rows = db.query(PersonaResultRow).filter_by(audit_id=audit.audit_id).all()
    if rows and all(r.status in TERMINAL_STATUSES for r in rows):
        audit.status = "done"
        audit.completed_at = datetime.now(timezone.utc)
    elif any(r.status == "running" for r in rows):
        audit.status = "running"
        audit.completed_at = None


def mark_job_failed(job, connection, exc_type, exc_value, traceback) -> None:
    """Persist terminal failure; RQ can invoke this callback for each attempt."""
    retries_left = int(getattr(job, "retries_left", 0) or 0)
    if retries_left > 0:
        logger.warning(
            "worker job scheduled for retry",
            extra={
                "event": "worker_job_retry_scheduled",
                "audit_id": (job.args or [None])[0],
                "persona": (job.args or [None, None])[1],
                "retries_left": retries_left,
            },
        )
        return
    args = job.args or []
    if len(args) < 2:
        logger.error("failed RQ job has unexpected arguments", extra={"event": "rq_failure_callback_error"})
        return
    audit_id, persona = args[0], args[1]
    with SessionLocal() as db:
        audit = db.get(AuditRow, audit_id)
        row = db.query(PersonaResultRow).filter_by(audit_id=audit_id, persona=persona).one_or_none()
        if audit is None or row is None:
            logger.error(
                "final RQ failure has no matching database row",
                extra={"event": "rq_failure_callback_error", "audit_id": audit_id, "persona": persona},
            )
            return
        row.status = "failed"
        row.failure = {
            "step": len(row.steps or []),
            "reason": f"job retries exhausted: {exc_type}",
            "element_html": "",
            "wcag_ref": "unknown",
            "fix_code": "",
        }
        _refresh_audit_status(db, audit)
        db.commit()
    logger.error(
        "worker job retries exhausted; alert",
        extra={"event": "worker_job_retries_exhausted", "audit_id": audit_id, "persona": persona},
    )
    notify_worker_failure(
        audit_id=audit_id,
        persona=persona,
        failure_class=getattr(exc_type, "__name__", str(exc_type)),
        retries_exhausted=True,
    )


def run_persona_job(audit_id: str, persona: str) -> dict:
    started = time.perf_counter()
    with SessionLocal() as db:
        audit = db.get(AuditRow, audit_id)
        row = (
            db.query(PersonaResultRow)
            .filter_by(audit_id=audit_id, persona=persona)
            .one_or_none()
        )
        if audit is None or row is None:
            logger.warning("run_persona_job: no audit/persona row for %s/%s", audit_id, persona)
            return {"audit_id": audit_id, "persona": persona, "status": "missing_row"}

        row.status = "running"
        audit.status = "running"
        audit.completed_at = None
        db.commit()

        try:
            run_persona, source = _load_run_persona()
            logger.info("run_persona_job audit=%s persona=%s engine=%s", audit_id, persona, source)
            result = run_persona(
                persona=persona, url=audit.url, task=audit.task, audit_id=audit_id
            )
        except Exception as exc:
            elapsed = time.perf_counter() - started
            # Stay non-terminal while RQ retries. mark_job_failed writes the
            # terminal failure only after the configured attempts are spent.
            row.status = "running"
            row.failure = {
                "step": len(row.steps or []),
                "reason": f"engine error: {exc.__class__.__name__}",
                "element_html": "",
                "wcag_ref": "unknown",
                "fix_code": "",
            }
            row.duration_s = elapsed
            audit.status = "running"
            db.commit()
            logger.exception(
                "worker job failed",
                extra={"event": "worker_job_failed", "audit_id": audit_id, "persona": persona},
            )
            raise

        row.status = result.status
        row.steps = [s.model_dump(mode="json") for s in result.steps]
        row.failure = result.failure.model_dump(mode="json") if result.failure else None
        row.video_url = result.video_url
        row.duration_s = result.duration_s or (time.perf_counter() - started)
        row.tokens = result.tokens
        row.cost_usd = result.cost_usd
        _refresh_audit_status(db, audit)
        db.commit()

        logger.info(
            "worker job completed",
            extra={
                "event": "worker_job_completed",
                "audit_id": audit_id,
                "persona": persona,
                "status": result.status,
                "duration_s": round(row.duration_s, 3),
                "tokens": result.tokens,
                "cost_usd": result.cost_usd,
            },
        )
        return {
            "audit_id": audit_id,
            "persona": persona,
            "status": result.status,
            "duration_s": row.duration_s,
            "tokens": result.tokens,
            "cost_usd": result.cost_usd,
        }
