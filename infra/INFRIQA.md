# Infriqa deployment — mapping & status (Step 6)

## Export status (done)

- Public repo: https://github.com/NithinSelva-bot/perspecta (default branch `main`)
- Branches: `main`, `p1-agents`, `p2-engine`, `p3-infra`, `p4-web` — all at the
  Step 5 code state (`854cf02` lineage, incl. merge of the remote initial commit).
- `main` protected: PR required + 1 approval (admin bypass used once to
  fast-forward `p3-infra` → `main` before any collaborators existed).
- Secret scan before going public: no `.env` ever committed, no token patterns in history.

## Infriqa guest analysis (run in browser, no signup)

- Result for `NithinSelva-bot/perspecta`: **Ready · 0 warnings · 0 critical blockers**,
  Stack: PostgreSQL, 5 runtime secrets, "Autoscaled application runtime +
  Managed database provisioning".
- Caveat: the guest analyzer caches per-repo — it reported commit `9c7a955`
  (pre-merge skeleton) even after `main` moved. Re-run inside a signed-in
  Studio project to get a plan for the current code.

## Platform facts (sources: infriqa.ai pages read in-browser + a real prior
## challenge deployment's README, ToukoUrsin/infriqa-hello)

- Managed hosting builds the repo's **root Dockerfile** → Azure Container Apps;
  app URL pattern `https://<app>-<env>.infriqa.ai`; readiness via `/healthz`.
- Plans: Free $0 (1 app, scale-to-zero), Launch $6/mo (custom domain,
  7-day observability), Grow $9/mo (always-on).
- Managed Postgres is injected as `DATABASE_URL` (our `db.py` already reads it).
- Env vars and secrets are set in the console and **persist across deploys**.
- App must listen on **`$PORT`** — done in the root Dockerfile (`${PORT:-8000}`).
- Deploy API (example-derived, verify in console):
  `POST https://infriqa.ai/api/deploy-infriqa` with
  `Authorization: Bearer <signed-in account ID token>`,
  body `{projectName, environment, planId: "host_free", envVars: {...}}`,
  poll `GET /api/deploy-infriqa/status/<correlation_id>` until `COMPLETED`.
- Runtime log streaming was reported unavailable in that deployment; app-level
  `/ops` + `/metrics` filled the gap (our Steps 7–8 take the same approach).

## Proposed mapping (to confirm against the signed-in project's plan)

| Local (compose) | Infriqa Managed | Notes |
|---|---|---|
| `api` (root Dockerfile, `$PORT`, alembic upgrade on boot) | the app container | HTTP ingress, `/healthz` |
| `worker` (`python -m infra.worker.main`) | 2nd process in the app container (`RUN_WORKER_IN_APP=true`) **or** separate worker service if the plan offers one | Root Dockerfile is the Playwright image, so the in-app worker has Chromium |
| `redis` | managed Redis if injected (`REDIS_URL`?) else in-container redis-server | Queue must not be on ephemeral container fs if Postgres/Redis are external; confirm injected env names in console |
| `postgres` | Managed Postgres (`DATABASE_URL` injected) | Switch `DATABASE_URL`, `POSTGRES_PASSWORD` etc. to secrets; run alembic (entrypoint already does) |
| `minio` (local) | Infriqa blob / S3-compatible storage via `S3_*` secrets | `storage.py` already env-driven; confirm endpoint/bucket env names, set `S3_PUBLIC_READ` per production choice |
| `web` (static dashboard + demo shop) | separate static deploy (e.g. Render static site from `./web`) | set `web/config.js` API URL and add the web origin to `CORS_ORIGINS` |

## Open decisions before first deploy

1. Plan: Free (scale-to-zero cold starts; worker processing pauses while
   asleep) vs Grow always-on — check cost/credits in the signed-in console.
2. Confirmed injected env names for Redis and blob storage (if offered).
3. `LLM_MODEL` / `LLM_API_KEY` set as Infriqa secrets (never in repo).
4. Custom domain (Launch+) vs default `*.infriqa.ai` subdomain (Free).

## Operations implementation status

- Structured logs, `/readyz`, retries, queue-depth local demo scaling, metrics,
  and per-IP audit rate limiting are implemented in `main`.
- Terminal worker-retry failures can POST a provider-neutral JSON webhook when
  `OPS_ALERT_WEBHOOK_URL` is configured as a secret. No webhook destination is
  configured in this repo, so real notifications still need an operator-owned
  endpoint. Queue-age and service-health alert thresholds still depend on a
  verified platform monitor.
- The `/ops` dashboard and ten-audit demonstration ran locally. No cloud
  resources or public application URL have been provisioned.
