# Perspecta

**Build Beyond Perspective — see your site through their eyes.**

Perspecta runs AI persona agents that try to complete a real task on a website
(for example: "add a product to cart and checkout") the way a blind, low-vision,
or elderly user would. It then reports exactly where they got stuck, with a
replay video and a code fix.

Lighthouse/axe only test code rules; they cannot tell you "a blind user could
not finish checkout". Perspecta runs axe for rule checks **and** uses agents for
task-level failures. It complements axe — it does not replace it.

## How it works

1. You submit a URL + task + personas.
2. One agent runs **per persona, in parallel** (queue job per persona).
3. Each agent gets only what that persona can perceive (see Personas) and
   tries to finish the task in at most 20 steps.
4. You get a score (0–100), axe violations, per-persona steps with screenshots,
   a failure (where + why + WCAG ref + fix code) if they got stuck, and a
   replay video.

## Personas (MVP — only these 3)

| Persona | Gets | Never gets |
|---|---|---|
| `blind` | Accessibility tree as text only | Screenshots |
| `low_vision` | Screenshot at 200% zoom with Gaussian blur only | Accessibility tree |
| `elderly_tamil` | Normal screenshot; low English literacy, prefers Tamil, confused by jargon/tiny buttons, gives up after 2 confusing steps | — |

## Monorepo structure

```
/agents            P1 — brain: prompts, llm.py wrapper, persona logic
/engine            P2 — browser: Playwright run_persona(), screenshots, video
/infra             P3 — API, queue, DB, deploy, ops  (FastAPI + Redis/RQ + Postgres)
/web               P4 — dashboard + demo shop (static HTML/JS, no build step)
/shared/contracts.py  Pydantic models shared by everyone — DO NOT CHANGE
                      without telling the whole team first
```

Each person works **only in their own folder**, uses mocks for teammates'
parts until integration (Day 7), and merges via pull request.

## Branch rules

- `main` is protected. **Never push directly to `main`.**
- One branch per person, created from `main`:
  - P1: `p1-agents`
  - P2: `p2-engine`
  - P3: `p3-infra`
  - P4: `p4-web`
- All changes land by **pull request into `main`**.
- Keep PRs small and green. If you must change `shared/contracts.py`, stop
  and tell the team first — everyone imports it.

## Setup (Day 1)

You need: Windows + VS Code, Git, GitHub CLI (`gh`), Python 3.11,
Node.js 20 LTS, Docker Desktop.

1. Install the tools (see the mentor's Step 1 commands), open a **new**
   PowerShell so PATH updates, and verify:

   ```powershell
   git --version
   gh --version
   python --version   # must show 3.11.x
   node --version     # must show v20.x
   docker --version
   docker compose version
   ```

2. Copy the example env file and fill in real values locally (never commit `.env`):

   ```powershell
   Copy-Item .env.example .env
   ```

3. Start everything:

   ```powershell
   docker compose up --build
   ```

   - Dashboard: http://localhost:3000 → click **Use demo shop (buggy)** → **Run audit**
   - Demo shop: http://localhost:3000/demo-shop/ (`?fixed=1` for the fixed version)
   - API docs: http://localhost:8000/docs · Ops dashboard: http://localhost:8000/ops

   Without `LLM_API_KEY` the personas run in offline rule-based mode (good for demos and
   tests). Put a vision-capable `LLM_MODEL` + `LLM_API_KEY` in `.env` for real AI personas.

## Tests (no Docker needed)

```bash
pip install -r infra/requirements.txt -r engine/requirements.txt -r agents/requirements.txt fakeredis pytest
python -m playwright install chromium
python -m pytest agents/tests infra/tests -q
```

`infra/tests/test_pipeline_e2e.py` runs the whole pipeline (API → queue → worker → real
Chromium → brain → storage → report) against the demo shop with SQLite + fakeredis.

## Status (Step 9: integration)

| Part | State |
|---|---|
| `/agents` | Brain, 3 personas, diagnosis (WCAG + code fix), score, mock model, evals, 29 tests |
| `/engine` | Playwright runner wired to the brain; real 200% zoom; `[eN]` screenshot marks; keyboard-reachability; axe-core on every page |
| `/infra` | API, queue, worker uploads screenshots/videos, merges axe results, score = 75 × task + 25 rules |
| `/web` | Dashboard + demo shop + sample report |

## Shared contracts

The single source of truth is `shared/contracts.py`: `Observation`, `Action`,
`AuditRequest`, `Step`, `Failure`, `PersonaResult`, `AuditReport`.

API contract:

- `POST /api/audits` → `{ "audit_id": "..." }`
- `GET /api/audits/{id}` → `AuditReport` (frontend polls every 2 s)
- Health check: `GET /healthz`
- Rules: max 20 steps per persona, LLM temperature 0.
- LLM access only through `agents/llm.py`, using env vars
  `LLM_MODEL` and `LLM_API_KEY`.

## Hackathons

- **Parallax Hackathon 2026** — Round 1: short PPT. Final: 5-minute pitch
  video with a working prototype.
- **Infriqa Design.Build.Operate Challenge** — designed, built, deployed to
  the cloud and operated in production. Deadline **Dec 20, 2026, 11:59 PM IST**.

## Milestones (14 days, team of 4)

| Days | Goal |
|---|---|
| 1–2 | Setup + mocks |
| 3–6 | Build your own part |
| 7 | First end-to-end run |
| 8–10 | Integrate + test on 10 real Indian websites |
| 11–12 | Polish |
| 13 | Video |
| 14 | Submit |
