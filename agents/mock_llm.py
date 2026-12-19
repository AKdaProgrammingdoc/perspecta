"""Deterministic offline stand-in for a real LLM (used when no LLM_API_KEY is set, and in tests).

It reasons from the same inputs the real model gets, with simple rules per persona:
  - blind reads the accessibility tree text only
  - low_vision / elderly_tamil can't parse PNGs here, so they read a "scene" (the element
    list behind the screenshot) registered by the mock runner / eval script via set_scene().
    Readability is computed honestly: WCAG contrast + font size for low vision, jargon and
    tap-target misses for the elderly persona.

It is a test double, not the product: real runs use a vision LLM through agents/llm.py.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from shared.contracts import Action, Observation

from .fakeshop import El, contrast

# Matches engine/a11y.py lines: [e5] button "Add to cart" (disabled)  |  [e7] generic (clickable, no name)
TREE_RE = re.compile(r'\[(e\d+)\]\s+([\w-]+)(?:\s+"([^"]*)")?(?:\s+\(([^)]*)\))?')
INTERACTIVE_ROLES = {"button", "link", "textbox", "checkbox", "combobox"}
GOAL_WORDS = {
    "add": ("add to cart", "add to bag", "add"),
    "goto_cart": ("cart",),
    "goto_checkout": ("checkout", "pay", "proceed", "buy"),
    "place_order": ("place order", "order", "pay", "remit", "confirm"),
}
JARGON = ("fulfilment", "fulfillment", "proceed", "remit", "consignment", "initiate", "procure")

_scene: Optional[list[El]] = None


def set_scene(elements: Optional[list[El]]) -> None:
    global _scene
    _scene = elements


def _out(type_: str, ref=None, text=None, thought="", reason="") -> str:
    return json.dumps({"type": type_, "ref": ref, "text": text, "thought": thought, "reason": reason})


def _goal(url: str, cart_n: int) -> str:
    if "/cart" in url:
        return "goto_checkout"
    if "/checkout" in url:
        return "place_order"
    return "add" if cart_n == 0 else "goto_cart"


def _cart_count(text: str) -> int:
    m = re.search(r"Cart \((\d+)\)", text)
    return int(m.group(1)) if m else 0


def _confusions(history: list[Action]) -> int:
    return sum(1 for a in history if a.reason.lower().startswith("confused:"))


# ---------------------------------------------------------------- blind (tree only)

def _blind(obs: Observation, history: list[Action]) -> str:
    tree = obs.a11y_tree or ""
    items = [
        {"ref": m[0], "role": m[1], "name": m[2], "states": (m[3] or "").lower()}
        for m in TREE_RE.findall(tree)
    ]
    goal = _goal(obs.url, _cart_count(tree))
    interactive = [i for i in items if i["role"] in INTERACTIVE_ROLES or "clickable" in i["states"]]
    words = GOAL_WORDS[goal]

    def matches(i):
        name = i["name"].lower()
        if not name or "not focusable" in i["states"]:
            return False
        if goal == "goto_cart" and i["role"] != "link":
            return False
        if goal == "add" and name.startswith("cart"):
            return False
        return any(w in name for w in words)

    hit = next((i for i in interactive if matches(i)), None)
    if hit:
        return _out("click", hit["ref"], thought=f'NVDA says "{hit["name"]}, {hit["role"]}". That\'s the one.',
                    reason=f'Activating "{hit["name"]}" to move the task forward.')

    tried = {a.ref for a in history if a.type == "click"}
    unnamed = [i for i in interactive if not i["name"]]
    reachable = [i for i in unnamed if "not focusable" not in i["states"] and i["ref"] not in tried]
    if reachable:
        i = reachable[0]
        return _out("click", i["ref"], thought="Only an unlabeled button here. I'll try it once.",
                    reason="Guessing an unlabeled control because nothing else fits.")
    if unnamed:
        return _out("give_up", thought="NVDA only says 'clickable' with no label, and Tab never reaches it.",
                    reason=("I can't find an 'Add to cart' button. The screen reader only finds an unlabeled "
                            "clickable item that I can't reach or activate with the keyboard."
                            if goal == "add" else
                            "The control I need has no label and can't be reached with the keyboard."))
    return _out("give_up", thought="There is nothing here for the next step.",
                reason=f"No control for the next step ({goal.replace('_', ' ')}) is announced by the screen reader.")


# ---------------------------------------------------------------- visual personas (scene)

def _find_target(scene: list[El], goal: str) -> Optional[El]:
    """Element for the next step: by intent (fake shop) or by visible label (real pages)."""
    hit = next((e for e in scene if e.intent == goal), None)
    if hit:
        return hit
    words = GOAL_WORDS[goal]
    for e in scene:
        lab = e.label.lower()
        if not lab or e.intent == "decor":
            continue
        if goal == "goto_cart" and not lab.startswith("cart"):
            continue
        if goal == "add" and lab.startswith("cart"):
            continue
        if any(w in lab for w in words):
            return e
    if goal == "add":  # sighted users recognise an icon-only cart button
        return next((e for e in scene if not e.label and e.bg), None)
    return None


def _visual(obs: Observation, history: list[Action]) -> str:
    if not _scene:
        return _out("give_up", thought="(mock) I have no scene to look at.",
                    reason="Mock mode needs a scene for screenshot personas; use a real vision LLM.")
    if "confirmed" in obs.page_title.lower():
        return _out("done", thought="Order confirmed. Done!", reason="The confirmation page is shown.")
    cart_link = next((e for e in _scene if e.intent == "goto_cart" or e.label.lower().startswith("cart (")), None)
    goal = _goal(obs.url, _cart_count(cart_link.label) if cart_link else 0)
    target = _find_target(_scene, goal)
    if target is None:
        return _out("give_up", thought="I don't see what to do next.", reason="No button for the next step is visible.")

    if obs.persona == "low_vision":
        readable = target.font_px >= 14 and contrast(target.fg, target.bg or "#ffffff") >= 4.5
        if readable:
            name = f'"{target.label}"' if target.label else "the big cart icon button"
            return _out("click", target.ref, thought=f"I can make out {name} clearly.",
                        reason=f"Clicking {name}.")
        if not any(a.type == "scroll" for a in history):
            return _out("scroll", text="down", thought="There's a faint grey shape... I can't read it.",
                        reason="Can't read the only button-like shape; scrolling to look for something clearer.")
        return _out("give_up", thought="Still just a faint grey smudge. I can't read it.",
                    reason="I can see a faint grey bar where a button might be, but its text is too small "
                           "and too light for me to read.")

    # elderly_tamil
    conf = _confusions(history)
    if "tap missed" in obs.last_action_result.lower():
        if conf + 1 >= 2:
            return _out("give_up", thought="Aiyo, nothing works. I'll ask my grandson.",
                        reason="confused: the buttons are too small to tap and I got confused twice.")
        return _out("click", target.ref, thought="Enna idhu? Nothing happened. The button is so small.",
                    reason="confused: my tap didn't work because the button is tiny; trying again.")
    jargon = next((j for j in JARGON if j in target.label.lower()), None)
    if jargon:
        if conf + 1 >= 2:
            return _out("give_up", thought=f'"{target.label}"? Puriyala. I won\'t press a money button I don\'t understand.',
                        reason=f'confused: I don\'t understand "{target.label}", so I won\'t risk pressing it. '
                               f"I'll ask my grandson for help.")
        return _out("scroll", text="down", thought=f'"{target.label}"... enna artham?',
                    reason=f'confused: I don\'t understand "{target.label}"; looking for a clearer button.')
    name = f'"{target.label}"' if target.label else "the cart picture button"
    return _out("click", target.ref, thought=f"{name}, that I understand.",
                reason=f"Tapping {name}.")


# ---------------------------------------------------------------- entry point

def default_handler(system: str, messages: list[dict], images: list[str], ctx: dict) -> str:
    if ctx.get("kind") != "decide":
        return "{}"
    obs: Observation = ctx["observation"]
    history: list[Action] = ctx.get("history", [])
    if "confirmed" in obs.page_title.lower():
        return _out("done", thought="The order is confirmed.", reason="Confirmation page reached.")
    if obs.persona == "blind":
        return _blind(obs, history)
    return _visual(obs, history)
