"""Turn a failed persona run into one developer-ready finding (reason + WCAG ref + code fix).

Usage (from P2's engine, after status is "failed" or "gave_up"):
    from agents.diagnose import diagnose
    result.failure = diagnose(persona, task, result.steps, element_html=html, axe_violations=violations, usage=usage)

A rule-based diagnosis always runs first, so a useful Failure is returned even if the LLM is down.
"""
from __future__ import annotations

import json
import re
from typing import Iterable, Optional

from pydantic import ValidationError

from shared.contracts import Failure, Step

from .llm import Usage, call_llm, provider
from .personas import load_prompt

FAILURE_SCHEMA = {
    "type": "object",
    "properties": {
        "step": {"type": "integer"},
        "reason": {"type": "string"},
        "element_html": {"type": "string"},
        "wcag_ref": {"type": "string"},
        "fix_code": {"type": "string"},
    },
    "required": ["step", "reason", "wcag_ref", "fix_code"],
}

JARGON = ("fulfilment", "fulfillment", "proceed", "remit", "consignment", "initiate", "procure")
PERSONA_WORDS = {
    "blind": "A blind screen-reader user",
    "low_vision": "A low-vision user (zoomed, blurry vision)",
    "elderly_tamil": "An elderly Tamil-first user",
}


# ---------------------------------------------------------------- helpers

def _visible_text(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html or "").strip()


def _guess_label(html: str, steps: list[Step]) -> str:
    m = re.search(r'(?:aria-label|title|alt|data-label)="([^"]+)"', html or "")
    if m:
        return m.group(1)
    text = re.sub(r"\s+", " ", _visible_text(html))
    if re.search(r"[A-Za-z0-9]", text):
        return text[:40]
    for s in reversed(steps):
        blob = f"{s.action.reason} {s.action.thought}".lower()
        for label in ("add to cart", "checkout", "place order", "pay", "buy now", "submit"):
            if label in blob:
                return label.capitalize()
    return "Action"


def _failure_step(steps: list[Step]) -> int:
    return steps[-1].n if steps else 0


def _axe_ids(axe_violations: Optional[list[dict]]) -> set[str]:
    return {v.get("id", "") for v in (axe_violations or [])}


# ---------------------------------------------------------------- rule-based diagnosis

def heuristic_diagnose(
    persona: str,
    task: str,
    steps: list[Step],
    element_html: str = "",
    axe_violations: Optional[list[dict]] = None,
) -> Failure:
    step = _failure_step(steps)
    who = PERSONA_WORDS.get(persona, "A user")
    html = element_html or ""
    low = html.lower()
    log = " ".join(f"{s.action.reason} {s.action.thought}" for s in steps).lower()
    axe = _axe_ids(axe_violations)
    label = _guess_label(html, steps)

    # 1. Non-semantic clickable / unnamed control (blind, keyboard)
    unnamed = html and not re.search(r'aria-label="[^"]+"', low) and not _visible_text(html)
    non_semantic = re.match(r"\s*<(div|span|a)(\s|>)", low) is not None and "onclick" in low
    if persona == "blind" and (non_semantic or unnamed or "button-name" in axe or "not focusable" in log):
        fixed_label = label if label and label != "Action" else "Add to cart"
        return Failure(
            step=step,
            reason=(
                f"{who} could not find or activate the \"{fixed_label}\" control: it is a clickable "
                f"<div> with no accessible name and it cannot be reached with the keyboard, so the "
                f"screen reader never announces it and the task cannot be completed."
            ),
            element_html=html,
            wcag_ref="4.1.2 Name, Role, Value (Level A)",
            fix_code=(
                f"BEFORE:\n{html or '<div class=\"add-btn\" onclick=\"addToCart()\"><svg>…</svg></div>'}\n"
                f"AFTER:\n<button type=\"button\" class=\"add-btn\" onclick=\"addToCart()\" "
                f"aria-label=\"{fixed_label}\"><svg aria-hidden=\"true\">…</svg> {fixed_label}</button>"
            ),
        )

    # 2. Low contrast / tiny text (low vision)
    if persona == "low_vision":
        return Failure(
            step=step,
            reason=(
                f"{who} could not read the \"{label}\" button: its text is too small and too light "
                f"against the background, so at 200% zoom it is an unreadable smudge."
            ),
            element_html=html,
            wcag_ref="1.4.3 Contrast (Minimum) (Level AA)",
            fix_code=(
                f"BEFORE:\n.checkout-btn {{ color: #c8c8c8; background: #ffffff; font-size: 11px; }}\n"
                f"AFTER:\n.checkout-btn {{ color: #ffffff; background: #1a56db; font-size: 16px; "
                f"font-weight: 600; padding: 12px 20px; }}  /* contrast 6.8:1 */"
            ),
        )

    # 3. Jargon / tiny tap targets (elderly)
    if persona == "elderly_tamil":
        found = next((j for j in JARGON if j in low or j in log), None)
        if found:
            return Failure(
                step=step,
                reason=(
                    f"{who} did not understand the button label \"{label}\" (the word \"{found}\" is "
                    f"jargon) and would not risk pressing an unclear payment button, so she gave up."
                ),
                element_html=html,
                wcag_ref="3.1.5 Reading Level (Level AAA) · 2.4.6 Headings and Labels (Level AA)",
                fix_code=(
                    f"BEFORE:\n{html or '<button class=\"cta\">Proceed to fulfilment</button>'}\n"
                    f"AFTER:\n<button class=\"cta\" style=\"min-height:48px;font-size:18px\">"
                    f"Pay now · பணம் செலுத்து</button>"
                ),
            )
        return Failure(
            step=step,
            reason=f"{who} kept missing the \"{label}\" button because the tap target is too small.",
            element_html=html,
            wcag_ref="2.5.8 Target Size (Minimum) (Level AA)",
            fix_code=(
                f"BEFORE:\n{html or '<button class=\"cta\" style=\"height:24px\">…</button>'}\n"
                f"AFTER:\n.cta {{ min-width: 48px; min-height: 48px; }}"
            ),
        )

    return Failure(
        step=step,
        reason=f"{who} could not complete the task: {steps[-1].action.reason if steps else 'unknown blocker'}",
        element_html=html,
        wcag_ref="2.4.6 Headings and Labels (Level AA)",
        fix_code="BEFORE:\n(unknown)\nAFTER:\nGive the control a clear visible label and an accessible name.",
    )


# ---------------------------------------------------------------- public API

def diagnose(
    persona: str,
    task: str,
    steps: Iterable[Step],
    element_html: str = "",
    axe_violations: Optional[list[dict]] = None,
    usage: Optional[Usage] = None,
) -> Failure:
    steps = list(steps)
    fallback = heuristic_diagnose(persona, task, steps, element_html, axe_violations)
    if provider() == "mock":
        return fallback

    log = "\n".join(
        f"{s.n}. {s.action.type} {s.action.ref or ''} {s.action.text or ''} | thought: {s.action.thought} "
        f"| reason: {s.action.reason}"
        for s in steps[-10:]
    )
    axe_short = [
        {"id": v.get("id"), "impact": v.get("impact"), "help": v.get("help")} for v in (axe_violations or [])[:10]
    ]
    user = (
        f"PERSONA: {persona} ({PERSONA_WORDS.get(persona, '')})\nTASK: {task}\n\nSTEP LOG:\n{log}\n\n"
        f"ELEMENT HTML:\n{element_html or '(unknown)'}\n\nAXE VIOLATIONS:\n{json.dumps(axe_short)}\n\n"
        f"A rule-based checker suggested: {fallback.wcag_ref}. Use it if it fits."
    )
    try:
        resp = call_llm(
            load_prompt("diagnose.txt"),
            [{"role": "user", "content": user}],
            json_schema=FAILURE_SCHEMA,
            max_tokens=800,
            usage=usage,
        )
        data = dict(resp.data or {})
        data.setdefault("element_html", element_html)
        if not data.get("element_html"):
            data["element_html"] = element_html
        failure = Failure.model_validate(data)
        if "BEFORE" not in failure.fix_code.upper():
            failure.fix_code = fallback.fix_code
        return failure
    except (ValueError, ValidationError, Exception):
        return fallback
