# /infra — P3 (API, queue, deploy, ops)

Owned by P3. FastAPI (`POST /api/audits`, `GET /api/audits/{id}`, `/healthz`),
Redis + RQ worker (one job per persona), Postgres, object storage,
Docker Compose locally, Infriqa deployment + observability in production.

Branch: `p3-infra`. PR into `main` only — never push directly to `main`.
Built step by step: repo skeleton → compose → API → DB/storage → worker → Infriqa deploy → ops.

## Local dev (Step 2 — `../docker-compose.yml`)

```powershell
docker compose up --build
```

| Service | URL / port | Notes |
|---|---|---|
| `api` | http://localhost:8000 (`/healthz`, `/docs`) | FastAPI, root `Dockerfile` (`$PORT`, default 8000) |
| `worker` | — | Bare RQ worker on queue `perspecta` until Step 5 |
| `redis` | localhost:6379 | Queue broker, AOF persistence |
| `postgres` | localhost:5433 (host) → 5432 (container) | Data in named volume `pgdata`; host port 5433 avoids clashing with a host PostgreSQL on 5432 |
| `web` | http://localhost:3000 | Dashboard; demo shop at http://localhost:3000/demo-shop/ |

Stop with `docker compose down`; wipe data with `docker compose down -v`.

## API (Step 3 — `infra/app/main.py`)

| Endpoint | Behaviour |
|---|---|
| `POST /api/audits` (201) | Validates `AuditRequest` (personas are the 3 contract literals, non-empty, no duplicates, http(s) URL). Creates the `audits` row + one `persona_results` row per persona, then enqueues **one RQ job per persona** on queue `perspecta` so personas run in parallel. Returns `{audit_id}`. `503` if Redis is unreachable (rows stay `queued`). |
| `GET /api/audits/{id}` | Assembles `AuditReport` from the rows (`404` if unknown). Status/score are derived from persona rows: `done` when all are terminal, else `running`/`queued`; score v1 = % of finished personas with `success`. |
| `GET /healthz` | Liveness, used by the compose healthcheck. |
| CORS | Origins from `CORS_ORIGINS` env (default `http://localhost:3000`). |

Models live in `infra/app/models.py`, engine/session in `infra/app/db.py`
(tables auto-created on startup — Alembic arrives in Step 4). The worker job
`infra.worker.tasks.run_persona_job` calls the persona engine and writes
full results (Step 5, below).

Smoke test (stack up):

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/api/audits -H "Content-Type: application/json" `
  -d '{"url":"https://example.com","task":"add a product to cart","personas":["blind","low_vision","elderly_tamil"]}'
curl.exe -s http://127.0.0.1:8000/api/audits/<audit_id-from-above>
docker compose logs worker --tail 20
```

## Schema & object storage (Step 4)

**Alembic** lives in `infra/migrations/` (`infra/alembic.ini`), URL from
`DATABASE_URL`, metadata from `infra/app/models.py`. The api container runs
`alembic upgrade head` before uvicorn (see `infra/Dockerfile`), so deploys
migrate themselves. `0001_initial` creates `audits` + `persona_results`
and is tolerant of tables pre-created by the Step 3 `create_all` safety net
(local dev only — future migrations use plain DDL). Useful commands:

```powershell
docker compose exec api alembic -c infra/alembic.ini current
docker compose exec api alembic -c infra/alembic.ini upgrade head
docker compose exec api alembic -c infra/alembic.ini downgrade base   # destroys tables!
```

**Object storage** — screenshots/videos are files in S3-compatible storage,
never blobs in Postgres; rows store URLs (`video_url`, `steps[].screenshot_url`).
`infra/app/storage.py` wraps boto3 (`upload_bytes`, `object_url`, key helpers
`audits/{audit_id}/{persona}/steps/step-{n}.png` and `.../video.webm`).
Locally that's the `minio` compose service on **http://localhost:9000**
(community `11notes/minio` image — upstream MinIO removed its public
registry images in Sept 2026; production uses Infriqa storage instead)
(console :9001, bucket `perspecta-artifacts`, auto-created on first use);
inside containers the endpoint is `http://minio:9000` while
`S3_PUBLIC_BASE_URL` keeps browser-facing URLs on `localhost:9000`.
In production the same `S3_*` env vars point at Infriqa managed storage
(see Step 6) — no code change. Locally `S3_PUBLIC_READ=true` makes objects
publicly readable so the browser can render screenshot/video URLs directly;
set it `false` in production and `object_url()` falls back to presigned URLs
when `S3_PUBLIC_BASE_URL` is unset.

## Worker (Step 5 — `infra/worker/`)

`python -m infra.worker.main` runs an RQ worker on queue `perspecta`
(one job per persona, from Step 3). `tasks.run_persona_job(audit_id, persona)`
loads the audit row, calls the engine, and writes the returned
`PersonaResult` into `persona_results` (+ audit status → `done` when all
personas are terminal). Engine failures are recorded as a `failed` result
with the exception in `failure.reason` and re-raised so RQ's failed-job
registry/alerting sees them too.

**Engine interface expected from P2 (`/engine`):**

```python
from engine.runner import run_persona
result = run_persona(persona: str, url: str, task: str, audit_id: str) -> PersonaResult
```

Integrated (Step 9): `tasks._load_run_persona()` imports the real
`engine.runner.run_persona` (Playwright + agents). `USE_FAKE_ENGINE=true` forces
the deterministic `infra/worker/fake_engine.py` (no browser), which is also used
automatically if Playwright is not installed. The worker then uploads the engine's
local screenshots/video to object storage, merges axe-core violations onto the
audit (row-locked, de-duplicated by rule) and applies `URL_REWRITES` so audits of
`http://localhost:3000/...` reach the `web` container.

## Operations and zero-cost demo (Steps 7–8)

The API and worker emit structured JSON logs. Each worker completion logs
`audit_id`, persona, terminal status, duration, token count and reported model
cost; worker exceptions are logged as `worker_job_failed` and remain visible
in RQ's failed-job registry. When `OPS_ALERT_WEBHOOK_URL` is configured as a
platform secret using an HTTPS endpoint, exhausted worker retries also POST a compact JSON alert
containing the event, audit ID, persona, exception class and timestamp. The
delivery timeout is controlled by `OPS_ALERT_TIMEOUT_S`; delivery errors are
logged and never mask the job failure. Without a webhook URL, failures remain
visible in structured logs, RQ's failed-job registry and `/ops`, but no
external notification is sent. API liveness is `/healthz`; `/readyz` checks
Postgres and Redis. The built-in operations page is `/ops`; its JSON endpoint
`/ops/metrics` reports queue depth, registered workers, active and failed jobs,
audits in the last hour, p95 completed-audit duration, persona success rate,
LLM tokens and cost.

### Local 10-audit worker scaling demo

```powershell
docker compose up --build -d
Start-Process powershell -ArgumentList '-NoExit','-Command','python -m infra.worker.autoscale_local'
python -m infra.ops.fire_demo_audits --count 10
```

Open <http://localhost:8000/ops> and watch queue depth and worker replicas.
The local autoscaler watches Redis and scales Compose workers between one and
three (`MAX_WORKERS`), targeting two outstanding/active jobs per worker. Adjust
the cap to fit the laptop. Stop the autoscaler with Ctrl+C, then stop the stack
with `docker compose down`.

This free demo deliberately keeps the browser worker on the laptop; it does
not provide independent cloud worker scaling. For a public demo, the API and
static frontend can use free web/static tiers, with Supabase Free Postgres,
Upstash Redis Free, and Cloudflare R2 within quotas. Run the worker locally
against those hosted services during the demo. Set `OPS_DASHBOARD_TOKEN` on
the API before exposing `/ops` publicly. Set `TRUST_PROXY_HEADERS=true` only
when a trusted ingress strips client-supplied forwarding headers. Use
`AUDIT_RATE_LIMIT_PER_MINUTE` to adjust the Redis-backed per-IP POST limit.

The root `render.yaml` describes a free Render API and static-site blueprint.
At account setup, connect the public GitHub repository and supply the external
service URLs and credentials through Render's environment-variable form. Use
Supabase's Postgres connection string, Upstash's TLS Redis URL, and a
Cloudflare R2 S3 endpoint (`S3_REGION=auto`) with a bucket created in advance.
Create `DATABASE_URL`, `REDIS_URL`, `CORS_ORIGINS`, `OPS_DASHBOARD_TOKEN`,
`S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY`
as hosted environment variables; keep their values out of Git. Set the same
database, Redis, and S3 credentials in your local ignored `.env` to run the
worker with `docker-compose.worker-demo.yml`.

The Render free API may sleep when idle. Supabase Free allows 500 MB per
database and pauses projects after a week of inactivity; Upstash Redis Free
allows 250 MB, 10 GB monthly bandwidth, and 500,000 commands; R2 includes
10 GB-month storage, 1 million Class A and 10 million Class B operations,
and free egress. Stay within those limits and use the mock engine for the
zero-model-cost demonstration. Real LLM calls can cost money even when the
hosting tier is free. Do not enable paid upgrades or provide a payment card
for this zero-cost route.

Free tiers have limits and may pause, expire, restart without persistence, or
change. They are demo infrastructure, not a production SLO. The local queue
autoscaler is for demonstration; hosted queue-depth autoscaling must use a
platform feature that is verified to exist. The webhook covers exhausted
worker retries; queue-age alerts still require a provider monitor. Never
expose a public Redis/Postgres port or put provider secrets in Git.
