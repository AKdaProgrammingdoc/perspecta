# /web — P4 (dashboard + demo shop)

Static files, no build step (served by nginx in compose, or any static host such as Render).

| Path | What |
|---|---|
| `index.html`, `app.js`, `styles.css` | Dashboard: submit `POST /api/audits`, poll `GET /api/audits/{id}` every 2 s, show score, persona cards (failure, WCAG, copyable fix, replay video, step screenshots) and axe-core results. Shareable link: `/?audit=<id>`. |
| `config.js` | `window.PERSPECTA_API_BASE` — empty = `http://localhost:8000` on localhost, otherwise set your API URL. Per-browser override: `/?api=https://…` |
| `demo-shop/` | Purpose-built test shop with 3 planted bugs; `?fixed=1` = fixed version. |
| `sample/` | A real recorded run (report + screenshots + videos) for "View a sample report". Regenerate with `python -m infra.ops.make_sample_report`. |

Demo shop bugs (default) vs fixed (`?fixed=1`):

| Persona | Bug | Fix |
|---|---|---|
| blind | "Add to cart" is an icon-only `<div onclick>`: no accessible name, not keyboard-focusable | `<button>Add to cart</button>` |
| low_vision | checkout button is light-grey 11px text on white | 18px white on blue |
| elderly_tamil | jargon ("Proceed to fulfilment", "Remit consignment payment") and 24px buttons | "Pay now · பணம் செலுத்து", "Place order · ஆர்டர் செய்", 52px buttons |

When the API runs elsewhere, add the dashboard's origin to the API's `CORS_ORIGINS`.
