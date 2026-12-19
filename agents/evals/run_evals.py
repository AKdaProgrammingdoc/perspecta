"""Measure how often the brain picks the right action on 10 scripted page states.

    python -m agents.evals.run_evals            # uses the real LLM if configured, else the mock
    python -m agents.evals.run_evals --json out.json

Quote the printed accuracy in the pitch ("persona agents chose the expected action in X/10 cases").
Add more cases to cases.json as you test real sites.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from shared.contracts import Action

from .. import mock_llm
from ..brain import decide
from ..fakeshop import FakeShop
from ..llm import Usage, provider

CASES = Path(__file__).with_name("cases.json")
TASK = "Add the Chettinad Cotton Saree to the cart and place the order."


def run(cases_path: Path = CASES) -> dict:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    rows, usage = [], Usage()
    for c in cases:
        shop = FakeShop(fixed=c["fixed"], url=c["url"], cart_n=c["cart_n"])
        history = [Action.model_validate(h) for h in c.get("history", [])]
        obs = shop.observe(c["persona"], step=len(history), last_result=c.get("last_action_result", ""))
        mock_llm.set_scene(shop.elements())
        action = decide(obs, TASK, history, usage=usage)
        exp = c["expect"]
        ok = action.type in exp["types"] and (exp.get("ref") is None or action.ref == exp["ref"])
        rows.append({"id": c["id"], "persona": c["persona"], "ok": ok,
                     "expected": f"{'/'.join(exp['types'])} {exp.get('ref') or ''}".strip(),
                     "got": f"{action.type} {action.ref or ''}".strip(), "reason": action.reason})
    passed = sum(r["ok"] for r in rows)
    return {"provider": provider(), "passed": passed, "total": len(rows),
            "accuracy": round(passed / len(rows), 3) if rows else 0.0,
            "tokens": usage.tokens, "cost_usd": round(usage.cost_usd, 4), "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path, help="save results to this file")
    args = ap.parse_args()
    res = run()
    print(f"Provider: {res['provider']}\n")
    print(f"{'case':24s} {'expected':16s} {'got':16s} ok")
    for r in res["rows"]:
        print(f"{r['id']:24s} {r['expected']:16s} {r['got']:16s} {'✔' if r['ok'] else '✘'}")
    print(f"\nAccuracy: {res['passed']}/{res['total']} ({res['accuracy']:.0%})"
          f" · tokens {res['tokens']} · cost ${res['cost_usd']}")
    if args.json:
        args.json.write_text(json.dumps(res, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
