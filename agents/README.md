# Perspecta · P1 Agent Brain (`/agents`)

The AI side of Perspecta: persona behaviour, the decision at each step, failure diagnosis
with a WCAG reference and code fix, and the 0–100 score. Runs fully offline with a mock
model, or with Claude / OpenAI / Gemini through one wrapper.

## Quick start

```bash
pip install -r agents/requirements.txt
python -m pytest agents/tests -q              # 29 tests, offline
python -m agents.mock_runner                  # 3 personas on the BUGGY demo shop -> all fail on their bug
python -m agents.mock_runner --fixed          # same on the FIXED shop -> 100/100
python -m agents.evals.run_evals              # accuracy on 10 scripted cases
```

Run commands from the repo root (the folder that contains `agents/` and `shared/`).

### Use a real model

Copy `agents/.env.example` values into your environment (or `.env`), e.g.

```bash
# macOS / Linux
export LLM_MODEL=<your vision model id>   # a claude-..., gpt-... or gemini-... model
export LLM_API_KEY=<your key>
export LLM_PRICE_IN=3 LLM_PRICE_OUT=15    # USD per 1M tokens, for cost tracking
```

```powershell
# Windows PowerShell
$env:LLM_MODEL="<your vision model id>"; $env:LLM_API_KEY="<your key>"
```

The provider is inferred from the model name (`claude*` → Anthropic, `gemini*` → Gemini,
anything else → OpenAI-compatible; set `LLM_BASE_URL` for other OpenAI-compatible hosts).
With no key set, everything uses the offline mock.

## Files

| File | What it does |
| --- | --- |
| `shared/contracts.py` | Pydantic models every teammate imports. Don't change without telling the team. |
| `agents/llm.py` | `call_llm()` — text + image input, JSON output, 3 retries, token + cost tracking (`Usage`). |
| `agents/prompts/*.txt` | Persona prompts (Meena – blind, Rajan – low vision, Lakshmi – elderly Tamil) + diagnosis prompt. Tune here, no code changes. |
| `agents/personas.py` | Persona registry; what each persona may perceive. |
| `agents/brain.py` | `decide(observation, task, history, usage)` → `Action`. Validates, re-asks once on bad JSON, loop guard, 20-step limit, never raises. |
| `agents/diagnose.py` | `diagnose(...)` → `Failure` (reason, WCAG ref, BEFORE/AFTER fix). Rule-based first, LLM refines; falls back if the LLM fails. |
| `agents/score.py` | `score()` / `score_breakdown()`; formula below. |
| `agents/fakeshop.py` | Offline demo shop + engine with the same 3 planted bugs as P4's shop; renders real screenshots. |
| `agents/mock_llm.py` | Deterministic offline persona simulator (test double, not the product). |
| `agents/mock_runner.py` | Full loop end to end; reference implementation for P2's `runner.py`. |
| `agents/evals/` | 10-case eval set + accuracy script. |
| `agents/tests/` | pytest suite. |

## Integration (done in Step 9)

`engine/runner.py` calls `decide()` and `diagnose()` exactly as below. The text below is kept
as the reference for anyone changing either side.

## Integration notes for P2 (engine)

```python
from agents import decide, diagnose, Usage

usage = Usage()
for step in range(MAX_STEPS + 1):
    obs = build_observation(page, persona, step, last_result)   # your perception.py
    action = decide(obs, task, result.steps, usage=usage)
    result.steps.append(Step(n=step + 1, action=action, screenshot_url=...))
    if action.type in ("done", "give_up"): break
    last_result = execute(action)                                 # your actions.py
if result.status != "success":
    result.failure = diagnose(persona, task, result.steps,
                              element_html=html_of_blocking_element, axe_violations=axe, usage=usage)
result.tokens, result.cost_usd = usage.tokens, usage.cost_usd
```

Please match these, they are what the prompts expect:

1. **Accessibility tree format** (blind): one line per element, `[e12] button "Add to cart"`,
   states in brackets: `[e7] generic (clickable, no name, not focusable)`.
   `no name` = no accessible name; `not focusable` = Tab can't reach it.
2. **Screenshot markers** (low_vision, elderly_tamil): draw a small red `[eN]` label next to each
   interactive element (set-of-marks) so the model can name a ref. For low vision, draw the
   markers *after* the blur so they stay legible. See `fakeshop.render()` for a reference.
3. **Tap targets** (elderly_tamil): append `small tap targets: e5 (90x24px), …` (under 44px) to
   `last_action_result`.
4. **element_html for diagnose**: the outerHTML of the element the persona needed last
   (`ref` of the last click attempt, or the best match for the next step).
5. `done` is only trusted if the page really shows success; P2/P3 can double-check the URL/title.

## Score formula (for the slide)

```
Score = 75 × (personas that finished ÷ personas tested)  +  max(0, 25 − axe penalties)
axe penalties per violation: critical 5 · serious 3 · moderate 1.5 · minor 0.5
```

Task completion carries 3× the weight of rule checks because a site can pass many automated
checks and still be impossible to use — which is exactly what Perspecta's agents catch.

## Results on the offline demo shop (mock model)

| Persona | Buggy shop | Blocked by | Fixed shop |
| --- | --- | --- | --- |
| Blind (Meena) | gave up at step 1 | unlabeled, non-focusable "Add to cart" div — WCAG 4.1.2 | success |
| Low vision (Rajan) | gave up at step 4 | light-grey 11px "Proceed to fulfilment" — WCAG 1.4.3 | success |
| Elderly Tamil (Lakshmi) | gave up at step 4 | tiny tap target + jargon label — WCAG 3.1.5 / 2.4.6 | success |

Score: buggy 14/100 → fixed 100/100. Eval: 10/10 with the mock; re-run with your real model
and quote that number in the pitch.
