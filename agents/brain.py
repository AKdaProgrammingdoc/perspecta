"""The decision loop's brain: Observation -> Action, in character.

Usage (from P2's engine):
    from agents.brain import decide
    from agents.llm import Usage
    usage = Usage()
    action = decide(observation, task, history, usage=usage)
    # after the run: result.tokens = usage.tokens; result.cost_usd = usage.cost_usd
"""
from __future__ import annotations

import json
from typing import Iterable, Optional, Union

from pydantic import ValidationError

from shared.contracts import Action, Observation, Step

from .llm import Usage, call_llm
from .personas import MAX_STEPS, get_persona, system_prompt

ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"enum": ["click", "type", "press", "scroll", "navigate", "done", "give_up"]},
        "ref": {"type": ["string", "null"]},
        "text": {"type": ["string", "null"]},
        "thought": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["type", "thought", "reason"],
}

HISTORY_WINDOW = 8  # last N steps shown to the model
LOOP_LIMIT = 3  # same action this many times in a row -> give up

HistoryItem = Union[Step, Action, dict]


def _as_actions(history: Optional[Iterable[HistoryItem]]) -> list[Action]:
    out: list[Action] = []
    for h in history or []:
        if isinstance(h, Step):
            out.append(h.action)
        elif isinstance(h, Action):
            out.append(h)
        elif isinstance(h, dict):
            out.append(Action.model_validate(h.get("action", h)))
    return out


def _filter_observation(obs: Observation) -> Observation:
    """Enforce what each persona may perceive, even if the engine sends more."""
    p = get_persona(obs.persona)
    return obs.model_copy(
        update={
            "a11y_tree": obs.a11y_tree if p.gets_a11y_tree else None,
            "screenshot_b64": obs.screenshot_b64 if p.gets_screenshot else None,
        }
    )


def _history_text(actions: list[Action]) -> str:
    if not actions:
        return "(no steps yet)"
    start = max(0, len(actions) - HISTORY_WINDOW)
    lines = []
    for i, a in enumerate(actions[start:], start=start + 1):
        target = f" {a.ref}" if a.ref else ""
        text = f' "{a.text}"' if a.text else ""
        lines.append(f"{i}. {a.type}{target}{text} — {a.reason}")
    return "\n".join(lines)


def _sig(a: Action) -> tuple:
    """Identity used by the loop guard."""
    return (a.type, a.ref, (a.text or "").strip().lower())


def build_user_message(obs: Observation, task: str, actions: list[Action]) -> str:
    parts = [
        f"TASK: {task}",
        f"STEP: {len(actions) + 1} of max {MAX_STEPS}",
        f"YOUR STEPS SO FAR:\n{_history_text(actions)}",
        f"URL: {obs.url}",
        f"PAGE TITLE: {obs.page_title or '(none)'}",
        f"RESULT OF YOUR LAST ACTION: {obs.last_action_result or '(none)'}",
    ]
    if obs.a11y_tree is not None:
        parts.append("ACCESSIBILITY TREE (what your screen reader exposes):\n" + obs.a11y_tree)
    if obs.screenshot_b64 is not None:
        parts.append("SCREENSHOT: attached. It shows the page exactly as you perceive it.")
    parts.append("What do you do next? Reply with one JSON action.")
    return "\n\n".join(parts)


def _give_up(reason: str, thought: str = "") -> Action:
    return Action(type="give_up", thought=thought or reason, reason=reason)


def _is_loop(new: Action, previous: list[Action]) -> bool:
    if new.type in ("done", "give_up"):
        return False
    tail = previous[-(LOOP_LIMIT - 1) :]
    return len(tail) == LOOP_LIMIT - 1 and all(_sig(a) == _sig(new) for a in tail)


def decide(
    observation: Observation,
    task: str,
    history: Optional[Iterable[HistoryItem]] = None,
    usage: Optional[Usage] = None,
) -> Action:
    """Return the persona's next Action. Never raises for model errors: returns give_up instead."""
    actions = _as_actions(history)
    obs = _filter_observation(observation)

    # Count steps from the history so it works whether the engine numbers steps from 0 or 1.
    if len(actions) >= MAX_STEPS:
        return _give_up(f"Reached the {MAX_STEPS}-step limit without finishing the task.")

    system = system_prompt(obs.persona)
    messages = [{"role": "user", "content": build_user_message(obs, task, actions)}]
    images = [obs.screenshot_b64] if obs.screenshot_b64 else []
    ctx = {"kind": "decide", "observation": obs, "task": task, "history": actions}

    action: Optional[Action] = None
    last_error = ""
    for attempt in range(2):  # first try + one re-ask
        try:
            resp = call_llm(
                system, messages, images=images, json_schema=ACTION_SCHEMA, usage=usage, mock_context=ctx
            )
            data = dict(resp.data or {})
            data.setdefault("thought", "")
            data.setdefault("reason", "")
            candidate = Action.model_validate(data)
            if candidate.type in ("click", "type") and not candidate.ref:
                raise ValueError(f"'{candidate.type}' needs a ref")
            action = candidate
            break
        except (ValueError, ValidationError, json.JSONDecodeError) as e:
            last_error = str(e)[:300]
            if attempt == 0:
                # Re-ask in the same user turn (keeps strict user/assistant alternation for all providers).
                messages = [
                    {
                        "role": "user",
                        "content": messages[0]["content"]
                        + f"\n\nNOTE: your previous reply was invalid ({last_error}). "
                        "Reply with ONLY one valid JSON action object.",
                    }
                ]
                ctx = {**ctx, "retry": True}
        except Exception as e:  # network / provider failure
            return _give_up(f"Agent error: {str(e)[:200]}", thought="(the AI service failed)")

    if action is None:
        return _give_up(f"Agent produced invalid output twice: {last_error}")

    if _is_loop(action, actions):
        return _give_up(
            f"Stuck in a loop: repeated '{action.type} {action.ref or action.text or ''}'".strip()
            + f" {LOOP_LIMIT} times with no progress.",
            thought=action.thought,
        )
    return action
