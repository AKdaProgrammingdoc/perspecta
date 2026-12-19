"""Perspecta API (Step 3).

POST /api/audits        validate AuditRequest, create audit + one
                        persona_results row per persona, enqueue one RQ
                        job per persona (parallel) on queue "perspecta".
GET  /api/audits/{id}   assemble AuditReport from the rows.
GET  /healthz           liveness (used by the compose healthcheck).
CORS                    origins from CORS_ORIGINS env (comma-separated).

Score (agents/score.py): 75 x (finished personas that succeeded / finished
personas) + max(0, 25 - axe penalties). 0 while no persona has finished.
"""

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import timezone
from pathlib import Path
from urllib.parse import urlparse

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from redis.exceptions import RedisError
from rq import Queue, Retry
from sqlalchemy.orm import Session
from sqlalchemy import text
from starlette.responses import HTMLResponse

from infra.app import storage
from infra.app.db import engine, get_db, init_db
from infra.app.models import AuditRow, PersonaResultRow
from infra.app.observability import configure_logging
from infra.app.ops import snapshot as ops_snapshot
from infra.worker.tasks import mark_job_failed

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
from shared.contracts import AuditReport, AuditRequest, PersonaResult

QUEUE_NAME = "perspecta"
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
TERMINAL_STATUSES = {"success", "failed", "gave_up"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Best effort (Step 4): a missing/unreachable bucket must not stop the
    # API booting; uploads re-check via storage.ensure_bucket() anyway.
    try:
        storage.ensure_bucket()
    except Exception:  # noqa: BLE001 - logged, startup continues
        logger.warning("object storage bucket check failed at startup", exc_info=True)
    yield


app = FastAPI(title="Perspecta API", version="0.2.0", lifespan=lifespan)

_cors_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    allow_credentials=False,
)


def _queue() -> Queue:
    return Queue(QUEUE_NAME, connection=redis.Redis.from_url(REDIS_URL))


def _derive_status(rows: list[PersonaResultRow]) -> str:
    if rows and all(r.status in TERMINAL_STATUSES for r in rows):
        return "done"
    if any(r.status == "running" for r in rows):
        return "running"
    return "queued"


def _compute_score(rows: list[PersonaResultRow], axe_violations: list | None = None) -> int:
    from agents.score import score

    finished = [r for r in rows if r.status in TERMINAL_STATUSES]
    if not finished:
        return 0
    results = [PersonaResult(audit_id=r.audit_id, persona=r.persona, status=r.status) for r in finished]
    return score(results, axe_violations or [])


def _client_ip(request: Request) -> str:
    # Only trust forwarding headers when the app is behind a trusted ingress.
    if os.environ.get("TRUST_PROXY_HEADERS", "false").lower() in {"1", "true", "yes"}:
        cloudflare_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cloudflare_ip:
            return cloudflare_ip[:64]
        # Trusted ingress should append the observed client address on the
        # right, after any untrusted client-supplied values.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if forwarded:
            return forwarded[:64]
    return request.client.host if request.client else "unknown"


def _enforce_audit_rate_limit(request: Request) -> None:
    limit = int(os.environ.get("AUDIT_RATE_LIMIT_PER_MINUTE", "10"))
    if limit <= 0:
        return
    minute = int(time.time() // 60)
    key = f"rate:audit:{_client_ip(request)}:{minute}"
    connection = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        count = connection.incr(key)
        if count == 1:
            connection.expire(key, 70)
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="rate-limit service unavailable") from exc
    if count > limit:
        raise HTTPException(status_code=429, detail="audit rate limit exceeded; retry next minute")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "perspecta-api"}


@app.get("/readyz")
def readyz() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2).ping()
    except Exception as exc:  # noqa: BLE001
        logger.warning("readiness check failed", extra={"error_type": type(exc).__name__})
        raise HTTPException(status_code=503, detail="database or queue unavailable") from exc
    return {"status": "ready", "service": "perspecta-api"}


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "perspecta-api", "docs": "/docs"}


@app.get("/ops", response_class=HTMLResponse)
def ops_dashboard() -> str:
    return (Path(__file__).with_name("ops_dashboard.html")).read_text(encoding="utf-8")


@app.get("/ops/metrics")
def ops_metrics(x_ops_token: str | None = Header(default=None)) -> dict:
    expected_token = os.environ.get("OPS_DASHBOARD_TOKEN", "")
    if os.environ.get("ENVIRONMENT", "local").lower() == "production" and not expected_token:
        raise HTTPException(status_code=503, detail="operations dashboard token is not configured")
    if expected_token and x_ops_token != expected_token:
        raise HTTPException(status_code=401, detail="invalid operations dashboard token")
    try:
        return ops_snapshot()
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="queue metrics unavailable") from exc


@app.post("/api/audits", status_code=201)
def create_audit(payload: AuditRequest, request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    _enforce_audit_rate_limit(request)
    parsed = urlparse(payload.url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=422, detail="url must be an http(s) URL")
    if not payload.personas:
        raise HTTPException(status_code=422, detail="personas must not be empty")
    if len(set(payload.personas)) != len(payload.personas):
        raise HTTPException(status_code=422, detail="personas must not contain duplicates")

    audit_id = str(uuid.uuid4())
    db.add(
        AuditRow(
            audit_id=audit_id,
            url=payload.url,
            task=payload.task,
            status="queued",
            axe_violations=[],
        )
    )
    db.add_all(
        PersonaResultRow(audit_id=audit_id, persona=persona, status="running")
        for persona in payload.personas
    )
    db.commit()

    logger.info(
        "audit accepted",
        extra={
            "event": "audit_accepted",
            "audit_id": audit_id,
            "persona_count": len(payload.personas),
        },
    )

    try:
        queue = _queue()
        for persona in payload.personas:
            queue.enqueue(
                "infra.worker.tasks.run_persona_job",
                audit_id,
                persona,
                job_timeout=600,
                result_ttl=86400,
                retry=Retry(max=3, interval=[30, 120, 300]),
                on_failure=mark_job_failed,
            )
    except RedisError as exc:
        logger.exception(
            "audit queue unavailable",
            extra={"event": "audit_enqueue_failed", "audit_id": audit_id},
        )
        raise HTTPException(
            status_code=503, detail=f"queue unavailable (audit {audit_id} remains queued)"
        ) from exc

    logger.info(
        "audit jobs enqueued",
        extra={"event": "audit_jobs_enqueued", "audit_id": audit_id, "job_count": len(payload.personas)},
    )

    return {"audit_id": audit_id}


@app.get("/api/audits/{audit_id}", response_model=AuditReport)
def get_audit(audit_id: str, db: Session = Depends(get_db)) -> AuditReport:
    audit = db.get(AuditRow, audit_id)
    if audit is None:
        raise HTTPException(status_code=404, detail="audit not found")

    rows = list(audit.results)
    created_at = audit.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)

    return AuditReport(
        audit_id=audit.audit_id,
        url=audit.url,
        task=audit.task,
        created_at=created_at,
        status=_derive_status(rows),
        results=[
            PersonaResult(
                audit_id=row.audit_id,
                persona=row.persona,
                status=row.status,
                steps=row.steps or [],
                failure=row.failure,
                video_url=row.video_url,
                duration_s=row.duration_s,
                tokens=row.tokens,
                cost_usd=row.cost_usd,
            )
            for row in rows
        ],
        axe_violations=audit.axe_violations or [],
        score=_compute_score(rows, audit.axe_violations),
    )
