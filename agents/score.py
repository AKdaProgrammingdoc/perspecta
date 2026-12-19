"""Perspecta score (0-100). Simple enough to put on one slide.

    Score = Task score (75) + Rules score (25)

    Task score  (75 pts): can real users finish the task?
        75 points split equally across the personas tested.
        A persona that reaches "success" earns its share; "failed" / "gave_up" earns 0.

    Rules score (25 pts): automated axe-core checks.
        Start at 25 and subtract per violation type found:
        critical -5, serious -3, moderate -1.5, minor -0.5 (never below 0).

Task completion carries 3x the weight because a site can pass most rule checks and still
be impossible to use, which is exactly what Perspecta's agents catch.
"""
from __future__ import annotations

from typing import Iterable

from shared.contracts import PersonaResult

TASK_POINTS = 75.0
RULE_POINTS = 25.0
AXE_PENALTY = {"critical": 5.0, "serious": 3.0, "moderate": 1.5, "minor": 0.5}


def score_breakdown(results: Iterable[PersonaResult], axe_violations: Iterable[dict] | None) -> dict:
    results = list(results)
    violations = list(axe_violations or [])

    if results:
        share = TASK_POINTS / len(results)
        passed = [r.persona for r in results if r.status == "success"]
        task = share * len(passed)
    else:
        share, passed, task = 0.0, [], TASK_POINTS  # no personas run: don't penalise

    penalty = 0.0
    counts: dict[str, int] = {}
    for v in violations:
        impact = (v.get("impact") or "minor").lower()
        counts[impact] = counts.get(impact, 0) + 1
        penalty += AXE_PENALTY.get(impact, 0.5)
    rules = max(0.0, RULE_POINTS - penalty)

    total = int(round(task + rules))
    return {
        "score": max(0, min(100, total)),
        "task_score": round(task, 1),
        "rules_score": round(rules, 1),
        "personas_passed": passed,
        "personas_total": len(results),
        "axe_counts": counts,
        "formula": "75 x (personas passed / personas tested) + max(0, 25 - axe penalties)",
    }


def score(results: Iterable[PersonaResult], axe_violations: Iterable[dict] | None = None) -> int:
    return score_breakdown(results, axe_violations)["score"]
