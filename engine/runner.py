"""Perspecta browser engine (P2): run one persona through observe -> decide -> act.

    from engine.runner import run_persona
    result = run_persona(persona="blind", url="https://...", task="...", audit_id="...")

Called by infra/worker/tasks.py inside the worker container. Returns a shared.contracts
PersonaResult whose screenshot_url / video_url are LOCAL file paths; the worker uploads
them to object storage and swaps in the public URLs (infra owns storage).

Pass `axe_sink=[]` to also collect axe-core violations for the start page.

CLI (local smoke test):
    python -m engine.runner --url https://example.com --task "Find more information" --persona blind
"""
from __future__ import annotations

import argparse
import re
import logging
import sys
import time
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.brain import decide  # noqa: E402
from agents.diagnose import diagnose  # noqa: E402
from agents.llm import Usage, provider  # noqa: E402
from agents.personas import MAX_STEPS  # noqa: E402
from shared.contracts import Action, Failure, PersonaResult, Step  # noqa: E402

try:
    from .actions import execute_action, get_element_html
    from .axe import run_axe
    from .perception import build_observation
except ImportError:  # run as a script from /engine
    from actions import execute_action, get_element_html  # type: ignore
    from axe import run_axe  # type: ignore
    from perception import build_observation  # type: ignore

logger = logging.getLogger(__name__)

# Persona browser profiles. low_vision = real 200% zoom: half the CSS viewport, drawn at 2x.
PROFILES = {
    "blind": {"viewport": {"width": 1280, "height": 720}, "device_scale_factor": 1},
    "low_vision": {"viewport": {"width": 640, "height": 360}, "device_scale_factor": 2},
    "elderly_tamil": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 1, "has_touch": True},
}
VIDEO_SIZE = {
    "blind": {"width": 1280, "height": 720},
    "low_vision": {"width": 1280, "height": 720},
    "elderly_tamil": {"width": 390, "height": 844},
}
NAV_TIMEOUT_MS = 20000


def _blocking_element_html(persona: str, steps: list[Step], ref_map, tree: str,
                           last_target_html: str, axe_violations: list[dict]) -> str:
    """Best guess at the element that stopped the persona, for the diagnosis."""
    # 1. A label the persona quoted when giving up ("I don't understand 'Proceed to fulfilment'").
    if steps:
        last = steps[-1].action
        quoted = re.findall(r'["\u201c]([^"\u201d]{3,80})["\u201d]', f"{last.reason} {last.thought}")
        for q in quoted:
            for line in tree.splitlines():
                if f'"{q}"' in line or (q.lower() in line.lower() and '"' in line):
                    ref = line.split("]")[0].lstrip("[")
                    html = get_element_html(ref, ref_map)
                    if html:
                        return html
    if persona == "blind":
        # An unlabeled or keyboard-unreachable control is the classic blocker.
        for line in tree.splitlines():
            if "no name" in line or "not focusable" in line:
                ref = line.split("]")[0].lstrip("[")
                html = get_element_html(ref, ref_map)
                if html:
                    return html
    wanted = {"low_vision": ("color-contrast",), "elderly_tamil": ("target-size",)}.get(persona, ())
    for v in axe_violations:
        if v.get("id") in wanted and v.get("nodes"):
            return v["nodes"][0].get("html", "")
    return last_target_html


def run_persona(
    persona: str,
    url: str,
    task: str,
    audit_id: str,
    artifacts_root: Path | None = None,
    slow_mo_ms: int = 0,
    slow_3g: bool = False,
    axe_sink: list | None = None,
) -> PersonaResult:
    if persona not in PROFILES:
        raise ValueError(f"unknown persona: {persona!r}")
    started = time.perf_counter()

    base_dir = artifacts_root or (Path(__file__).resolve().parent / "artifacts")
    run_dir = base_dir / audit_id / persona
    shots_dir = run_dir / "screenshots"
    video_dir = run_dir / "video"
    shots_dir.mkdir(parents=True, exist_ok=True)
    video_dir.mkdir(parents=True, exist_ok=True)

    usage = Usage()
    mock_mode = provider() == "mock"  # no LLM key: rule-based offline personas
    steps: list[Step] = []
    status = "failed"
    failure: Failure | None = None
    video_path: str | None = None
    axe_violations: list[dict] = []
    last_result = ""
    last_target_html = ""
    tree = ""
    ref_map: dict = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, slow_mo=slow_mo_ms,
                                    args=["--disable-dev-shm-usage", "--no-sandbox"])
        context = browser.new_context(
            **PROFILES[persona],
            record_video_dir=str(video_dir),
            record_video_size=VIDEO_SIZE[persona],
            locale="en-IN",
        )
        page = context.new_page()
        if slow_3g:
            cdp = context.new_cdp_session(page)
            cdp.send("Network.emulateNetworkConditions",
                     {"offline": False, "latency": 400, "downloadThroughput": 50 * 1024, "uploadThroughput": 20 * 1024})

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            page.wait_for_timeout(600)
        except Exception as exc:  # site down / DNS / timeout: report it, don't crash the job
            failure = Failure(step=0, reason=f"The page could not be loaded: {str(exc).splitlines()[0][:200]}",
                              element_html="", wcag_ref="n/a", fix_code="")
            context.close()
            browser.close()
            return PersonaResult(audit_id=audit_id, persona=persona, status="failed", steps=[],
                                 failure=failure, video_url=None,
                                 duration_s=round(time.perf_counter() - started, 3), tokens=0, cost_usd=0.0)

        axe_seen_urls: set[str] = set()

        def scan_axe() -> None:
            """Run axe-core once per distinct page the persona reaches (merged, de-duplicated)."""
            page_url = page.url.split("#")[0]
            if axe_sink is None or page_url in axe_seen_urls:
                return
            axe_seen_urls.add(page_url)
            try:
                for v in run_axe(page):
                    for n in v.get("nodes", []):
                        n["page"] = page_url
                    axe_violations.append(v)
            except Exception:
                logger.warning("axe-core run failed for %s", page_url, exc_info=True)

        scan_axe()

        # MAX_STEPS actions; one extra turn lets the brain report the step limit as give_up.
        for step_num in range(1, MAX_STEPS + 2):
            try:
                obs, ref_map, seen, tree = build_observation(page, persona, step_num, last_result)
            except Exception as exc:
                last_result = f"page could not be read: {str(exc).splitlines()[0][:120]}"
                page.wait_for_timeout(800)
                continue

            if mock_mode and persona != "blind":
                from agents import mock_llm
                from engine.perception import mock_scene
                mock_llm.set_scene(mock_scene(page))

            shot = shots_dir / f"step_{step_num:02d}.png"
            seen.save(shot, format="PNG")

            action = decide(obs, task, steps, usage=usage)
            steps.append(Step(n=step_num, action=action, screenshot_url=str(shot.resolve())))

            if action.type == "done":
                status = "success"
                break
            if action.type == "give_up":
                status = "gave_up"
                break

            if action.ref:
                html = get_element_html(action.ref, ref_map)
                if html:
                    last_target_html = html
            last_result = execute_action(page, action, ref_map, persona=persona)
            try:
                page.wait_for_timeout(400)
                scan_axe()
            except Exception:
                pass

        if status != "success" and steps:
            element_html = _blocking_element_html(persona, steps, ref_map, tree, last_target_html, axe_violations)
            failure = diagnose(persona, task, steps, element_html=element_html,
                               axe_violations=axe_violations, usage=usage)

        if axe_sink is not None:
            axe_sink.extend(axe_violations)

        raw_video = page.video
        context.close()  # finalises the video file
        browser.close()
        if raw_video is not None:
            try:
                vp = Path(raw_video.path())
                if vp.exists():
                    video_path = str(vp.resolve())
            except Exception:
                webms = list(video_dir.glob("*.webm"))
                video_path = str(webms[0].resolve()) if webms else None

    return PersonaResult(
        audit_id=audit_id,
        persona=persona,
        status=status,  # type: ignore[arg-type]
        steps=steps,
        failure=failure,
        video_url=video_path,
        duration_s=round(time.perf_counter() - started, 3),
        tokens=usage.tokens,
        cost_usd=round(usage.cost_usd, 6),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Perspecta persona browser runner")
    parser.add_argument("--url", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--persona", required=True, choices=list(PROFILES))
    parser.add_argument("--audit-id", default=None)
    parser.add_argument("--slow-3g", action="store_true")
    args = parser.parse_args()

    audit_id = args.audit_id or f"local_{uuid.uuid4().hex[:8]}"
    axe: list = []
    result = run_persona(persona=args.persona, url=args.url, task=args.task, audit_id=audit_id,
                         slow_3g=args.slow_3g, axe_sink=axe)
    out = Path(__file__).resolve().parent / "artifacts" / audit_id / args.persona / "result.json"
    out.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    print(result.model_dump_json(indent=2))
    print(f"\naxe violations: {len(axe)}  ·  saved {out}")


if __name__ == "__main__":
    main()
