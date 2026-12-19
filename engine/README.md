# /engine — P2 (browser)

Playwright engine. `engine.runner.run_persona()` is called by the worker (`infra/worker/tasks.py`).

```python
from engine.runner import run_persona
axe = []
result = run_persona(persona="blind", url="https://…", task="…", audit_id="…", axe_sink=axe)
```

Loop per persona (max 20 actions): `perception.build_observation()` → `agents.brain.decide()` →
`actions.execute_action()`. On failure, `agents.diagnose.diagnose()` writes the finding.
Screenshot / video paths in the returned `PersonaResult` are local files; the worker uploads
them to object storage. axe-core (vendored in `vendor/axe.min.js`, MPL-2.0) runs on every
distinct page the persona reaches.

| Persona | Browser profile | Perceives |
|---|---|---|
| `blind` | 1280×720 | accessibility tree text only (`a11y.py`); can't activate elements Tab can't reach |
| `low_vision` | 640×360 CSS at 2× = real 200% zoom | blurred screenshot + red `[eN]` labels |
| `elderly_tamil` | 390×844 phone, touch | screenshot + `[eN]` labels + list of tap targets < 44px |

Accessibility tree format (the persona prompts depend on it):

```
[e3] button "Add to cart"
[e5] generic (clickable, no name, not focusable)
[e8] textbox "Search" (value="saree")
```

Local smoke test (no API/worker needed):

```bash
pip install -r engine/requirements.txt -r agents/requirements.txt
python -m playwright install chromium
python -m http.server 8765 --directory web          # serves the demo shop
python -m engine.runner --url http://localhost:8765/demo-shop/index.html \
  --task "Add the Chettinad Cotton Saree to the cart and place the order." --persona blind
```

Without `LLM_API_KEY` the brain uses the offline rule-based personas (`agents/mock_llm.py`), so the
whole loop runs without a key; set `LLM_MODEL` + `LLM_API_KEY` for real AI personas.
