"""Fake `run_persona` used until P2's real engine lands (Step 5).

Expected real-engine interface (P2, /engine):
    engine.runner.run_persona(persona: str, url: str, task: str, audit_id: str)
        -> shared.contracts.PersonaResult

This fake implements exactly that signature and returns deterministic mock
PersonaResults so the whole pipeline (queue -> worker -> Postgres ->
S3 URLs -> API) runs end to end before integration. It sleeps
FAKE_RUN_SLEEP_S seconds (default 2), uploads a placeholder screenshot per
step plus a placeholder video to object storage (same keys the real engine
will use), and exercises all three terminal statuses:
  blind         -> success
  low_vision    -> failed   (low-contrast checkout button at 200% zoom+blur)
  elderly_tamil -> gave_up  (tiny jargon buttons, confused after 2 steps)
"""

import base64
import os
import time

from infra.app import storage
from shared.contracts import Action, Failure, PersonaResult, Step

_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
def _shot(audit_id: str, persona: str, n: int) -> str:
    key = storage.step_screenshot_key(audit_id, persona, n)
    return storage.upload_bytes(key, _PNG_1X1, "image/png")


def _step(n: int, action: Action, shot_url: str) -> Step:
    return Step(n=n, action=action, screenshot_url=shot_url)


def run_persona(persona: str, url: str, task: str, audit_id: str) -> PersonaResult:
    started = time.perf_counter()
    time.sleep(float(os.environ.get("FAKE_RUN_SLEEP_S", "2")))

    video_url = storage.upload_bytes(
        storage.video_key(audit_id, persona),
        b"Perspecta fake replay video (mock; real recording comes from the P2 engine).",
        "video/webm",
    )

    if persona == "blind":
        steps = [
            _step(1, Action(type="navigate", text=url,
                            thought="Open the page and read the accessibility tree landmarks.",
                            reason="new page"), _shot(audit_id, persona, 1)),
            _step(2, Action(type="type", ref="e12", text="running shoes",
                            thought="Search box is the third edit field in the tree.",
                            reason=f"task: {task}"), _shot(audit_id, persona, 2)),
            _step(3, Action(type="click", ref="e27",
                            thought="Link 'Running Shoes' leads to a results list.",
                            reason="first result matches the task"), _shot(audit_id, persona, 3)),
            _step(4, Action(type="done",
                            thought="Added a product to cart and reached checkout confirmation.",
                            reason="task complete"), _shot(audit_id, persona, 4)),
        ]
        return PersonaResult(
            audit_id=audit_id, persona=persona, status="success", steps=steps,
            failure=None, video_url=video_url,
            duration_s=time.perf_counter() - started, tokens=0, cost_usd=0.0,
        )

    if persona == "low_vision":
        steps = [
            _step(1, Action(type="navigate", text=url,
                            thought="Zoomed view is blurry; large heading is readable.",
                            reason="new page"), _shot(audit_id, persona, 1)),
            _step(2, Action(type="click", ref="e9",
                            thought="The pale button at the bottom should be checkout.",
                            reason="guessing from position, text is washed out"), _shot(audit_id, persona, 2)),
        ]
        return PersonaResult(
            audit_id=audit_id, persona=persona, status="failed", steps=steps,
            failure=Failure(
                step=2,
                reason="Checkout button text is low-contrast light grey on white; at 200% zoom with blur it cannot be read, so the persona cannot confirm this is the checkout button.",
                element_html='<button class="checkout-btn" style="color:#c8c8c8;background:#ffffff">Checkout</button>',
                wcag_ref="WCAG 1.4.3 Contrast (Minimum)",
                fix_code='<button class="checkout-btn" style="color:#111111;background:#ffd814">Checkout</button>  <!-- contrast ratio >= 4.5:1 -->',
            ),
            video_url=video_url,
            duration_s=time.perf_counter() - started, tokens=0, cost_usd=0.0,
        )

    if persona == "elderly_tamil":
        steps = [
            _step(1, Action(type="navigate", text=url,
                            thought="முகப்பு பக்கம் திறந்தது. பெரிய தலைப்பு புரிகிறது.",
                            reason="new page"), _shot(audit_id, persona, 1)),
            _step(2, Action(type="click", ref="e4",
                            thought="'Buy Now' என்ற பொத்தான் சிறியதாக இருக்கிறது, சந்தேகமாக உள்ளது.",
                            reason="tiny button, unsure what it does"), _shot(audit_id, persona, 2)),
            _step(3, Action(type="give_up",
                            thought="இரண்டு முறை குழப்பம். Checkout என்றால் என்னவென்று தெரியவில்லை, விட்டுவிடுகிறேன்.",
                            reason="confused by jargon twice; giving up"), _shot(audit_id, persona, 3)),
        ]
        return PersonaResult(
            audit_id=audit_id, persona=persona, status="gave_up", steps=steps,
            failure=Failure(
                step=3,
                reason="Primary actions are tiny text buttons full of jargon ('Checkout', 'Buy Now'); after 2 confusing steps the persona gave up instead of risking a wrong tap.",
                element_html='<a class="cta" href="/checkout" style="font-size:11px">Checkout</a>',
                wcag_ref="WCAG 2.5.8 Target Size (Minimum)",
                fix_code='<a class="cta" href="/checkout" style="font-size:18px;min-height:48px;padding:12px 20px">பணம் செலுத்து (Checkout)</a>  <!-- >=48px target, plain language -->',
            ),
            video_url=video_url,
            duration_s=time.perf_counter() - started, tokens=0, cost_usd=0.0,
        )

    raise ValueError(f"unknown persona: {persona!r}")
