"""Run the full P1 loop against the offline fake demo shop (no browser needed).

    python -m agents.mock_runner                     # all 3 personas on the buggy shop
    python -m agents.mock_runner --fixed             # same, on the fixed shop (all should pass)
    python -m agents.mock_runner --persona blind --save-dir out/

Uses the real LLM if LLM_MODEL + LLM_API_KEY are set, otherwise the offline mock.
This is also the reference loop for P2: runner.py should do the same with Playwright.
"""
from __future__ import annotations

import argparse
import base64
import json
import time
import uuid
from pathlib import Path
from typing import Optional

from datetime import datetime, timezone

from shared.contracts import AuditReport, PersonaResult, Step

from . import mock_llm
from .brain import decide
from .diagnose import diagnose
from .fakeshop import FakeShop
from .llm import Usage, provider
from .personas import MAX_STEPS, PERSONA_NAMES as PERSONAS
from .score import score_breakdown

DEFAULT_TASK = "Add the Chettinad Cotton Saree to the cart and place the order."


def run_persona(persona: str, fixed: bool, task: str = DEFAULT_TASK, audit_id: str = "mock",
                save_dir: Optional[Path] = None, verbose: bool = True) -> PersonaResult:
    shop = FakeShop(fixed=fixed)
    usage = Usage()
    result = PersonaResult(audit_id=audit_id, persona=persona, status="running")
    started = time.time()
    last = ""
    if verbose:
        print(f"\n=== {persona} on the {'FIXED' if fixed else 'BUGGY'} shop ===")

    for step in range(MAX_STEPS + 1):
        obs = shop.observe(persona, step, last)
        mock_llm.set_scene(shop.elements())
        action = decide(obs, task, result.steps, usage=usage)

        shot = None
        if save_dir and obs.screenshot_b64:
            save_dir.mkdir(parents=True, exist_ok=True)
            p = save_dir / f"{persona}_{'fixed' if fixed else 'buggy'}_step{step + 1:02d}.png"
            p.write_bytes(base64.b64decode(obs.screenshot_b64))
            shot = str(p)
        result.steps.append(Step(n=step + 1, action=action, screenshot_url=shot))
        if verbose:
            target = f" {action.ref}" if action.ref else ""
            print(f"  {step + 1:2d}. {action.type}{target:5s} | {action.thought}")
            print(f"      reason: {action.reason}")

        if action.type == "done":
            result.status = "success" if shop.is_success() else "failed"
            break
        if action.type == "give_up":
            result.status = "gave_up"
            break
        last = shop.act(action, persona)
        if verbose:
            print(f"      result: {last}")

    if result.status == "running":
        result.status = "gave_up"
    if result.status != "success":
        el = shop.goal_element()
        result.failure = diagnose(persona, task, result.steps, element_html=el.html if el else "",
                                  axe_violations=shop.fake_axe(), usage=usage)
    result.duration_s = round(time.time() - started, 2)
    result.tokens = usage.tokens
    result.cost_usd = round(usage.cost_usd, 5)
    if verbose:
        print(f"  -> status: {result.status}")
        if result.failure:
            print(f"  -> WCAG: {result.failure.wcag_ref}")
            print(f"  -> why:  {result.failure.reason}")
    return result


def main(argv: Optional[list[str]] = None) -> AuditReport:
    ap = argparse.ArgumentParser(description="Run Perspecta personas on the offline demo shop.")
    ap.add_argument("--persona", default="all", choices=["all", *PERSONAS])
    ap.add_argument("--fixed", action="store_true", help="use the fixed shop (no planted bugs)")
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--save-dir", type=Path, default=None, help="save screenshots + report.json here")
    args = ap.parse_args(argv)

    print(f"LLM provider: {provider()}")
    personas = list(PERSONAS) if args.persona == "all" else [args.persona]
    audit_id = uuid.uuid4().hex[:12]
    report = AuditReport(audit_id=audit_id, url="https://demo-shop.perspecta.dev/product/1", task=args.task,
                         created_at=datetime.now(timezone.utc), score=0, status="running", axe_violations=FakeShop(fixed=args.fixed).fake_axe())
    for p in personas:
        report.results.append(run_persona(p, args.fixed, args.task, audit_id, args.save_dir))
    b = score_breakdown(report.results, report.axe_violations)
    report.score = b["score"]
    report.status = "done"

    print("\n=== SCORE ===")
    print(f"  {b['score']}/100  (task {b['task_score']}/75 · rules {b['rules_score']}/25)")
    print(f"  passed: {', '.join(b['personas_passed']) or 'none'} of {b['personas_total']}")
    if args.save_dir:
        args.save_dir.mkdir(parents=True, exist_ok=True)
        (args.save_dir / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        print(f"  report saved to {args.save_dir / 'report.json'}")
    return report


if __name__ == "__main__":
    main()
