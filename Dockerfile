# Perspecta image, shared by `api` and `worker` (compose overrides `command` for worker).
# Build context is the repo root so infra/ can import shared/, agents/ and engine/.
#
# Base = official Playwright image (Chromium preinstalled), because the worker drives a real
# browser. Tag matches engine/requirements.txt (playwright==1.50.0).
#
# Single-container hosting (Infriqa Free: one app built from this root Dockerfile):
#   set RUN_WORKER_IN_APP=true to also start the RQ worker inside the app container.
FROM mcr.microsoft.com/playwright/python:v1.50.0-noble

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY infra/requirements.txt /app/infra/requirements.txt
COPY engine/requirements.txt /app/engine/requirements.txt
COPY agents/requirements.txt /app/agents/requirements.txt
RUN pip install --no-cache-dir --break-system-packages \
      -r infra/requirements.txt -r engine/requirements.txt -r agents/requirements.txt \
 || pip install --no-cache-dir \
      -r infra/requirements.txt -r engine/requirements.txt -r agents/requirements.txt

COPY infra /app/infra
COPY shared /app/shared
COPY agents /app/agents
COPY engine /app/engine

EXPOSE 8000

# Migrations run on api startup. Port comes from $PORT (Infriqa/ACA/Render inject it).
CMD ["sh", "-c", "alembic -c infra/alembic.ini upgrade head && if [ \"${RUN_WORKER_IN_APP:-false}\" = \"true\" ]; then python -m infra.worker.main & fi; exec uvicorn infra.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
