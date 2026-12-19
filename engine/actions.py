import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import Locator, Page, TimeoutError as PlaywrightTimeoutError

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.contracts import Action


def _format_url_change(old_url: str, new_url: str, default_msg: str) -> str:
    if new_url != old_url:
        parsed = urlparse(new_url)
        route = parsed.path or "/"
        if parsed.query:
            route = f"{route}?{parsed.query}"
        return f"page changed to {route}"
    return default_msg


def get_element_html(ref: str | None, ref_map: dict[str, Locator]) -> str:
    """Safely extracts the outerHTML (truncated) of a referenced element for failure diagnostics."""
    if not ref or ref not in ref_map:
        return ""
    try:
        html = ref_map[ref].first.evaluate("el => el.outerHTML")
        html = re.sub(r'\sdata-perspecta-ref="e\d+"', "", str(html))
        return html[:500]
    except Exception:
        return ""


_FOCUSABLE_JS = """
el => {
  if (el.disabled) return false;
  const tag = el.tagName.toLowerCase();
  const ti = el.getAttribute('tabindex');
  if (ti !== null) return parseInt(ti, 10) >= 0;
  if (tag === 'a') return el.hasAttribute('href');
  if (['button', 'select', 'textarea', 'summary'].includes(tag)) return true;
  if (tag === 'input') return (el.type || '').toLowerCase() !== 'hidden';
  return el.isContentEditable;
}
"""

NOT_REACHABLE = (
    "Nothing happened: this element can't be reached or activated with the keyboard / screen reader."
)


def _keyboard_reachable(locator: Locator) -> bool:
    try:
        return bool(locator.evaluate(_FOCUSABLE_JS))
    except Exception:
        return True


def execute_action(
    page: Page,
    action: Action,
    ref_map: dict[str, Locator],
    timeout_ms: int = 5000,
    persona: str | None = None,
) -> str:
    """
    Executes a single Action on the page using ref_map and returns a concise status string.

    A blind persona works by keyboard + screen reader, so it cannot activate an element that
    Tab never reaches (e.g. a <div onclick> with no tabindex); that returns NOT_REACHABLE.
    """
    old_url = page.url

    try:
        if action.type == "done":
            return "task completed"

        if action.type == "give_up":
            return f"gave up: {action.reason or 'stuck'}"

        if action.type == "navigate":
            if not action.text:
                return "navigate failed: missing url"
            page.goto(action.text, wait_until="domcontentloaded", timeout=timeout_ms * 2)
            return _format_url_change(old_url, page.url, f"navigated to {action.text}")

        if action.type == "scroll":
            direction = (action.text or "down").strip().lower()
            delta_y = -600 if direction == "up" else 600
            page.mouse.wheel(0, delta_y)
            page.wait_for_timeout(400)
            return f"scrolled {direction}"

        if action.type == "press":
            key = action.text or "Enter"
            if action.ref and action.ref in ref_map:
                ref_map[action.ref].first.press(key, timeout=timeout_ms)
            else:
                page.keyboard.press(key)
            page.wait_for_timeout(300)
            return _format_url_change(old_url, page.url, f"pressed {key}")

        if action.type == "click":
            if not action.ref or action.ref not in ref_map:
                return "element not found"
            locator = ref_map[action.ref].first
            if persona == "blind" and not _keyboard_reachable(locator):
                return NOT_REACHABLE
            locator.scroll_into_view_if_needed(timeout=timeout_ms)
            locator.click(timeout=timeout_ms)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=2000)
            except PlaywrightTimeoutError:
                pass
            return _format_url_change(old_url, page.url, "clicked")

        if action.type == "type":
            if not action.ref or action.ref not in ref_map:
                return "element not found"
            locator = ref_map[action.ref].first
            if persona == "blind" and not _keyboard_reachable(locator):
                return NOT_REACHABLE
            locator.scroll_into_view_if_needed(timeout=timeout_ms)
            locator.fill(action.text or "", timeout=timeout_ms)
            return _format_url_change(old_url, page.url, f"typed '{action.text or ''}'")

        return f"unknown action type: {action.type}"

    except PlaywrightTimeoutError:
        return f"action '{action.type}' timed out"
    except Exception as exc:
        err_msg = str(exc).splitlines()[0][:120]
        return f"action '{action.type}' failed: {err_msg}"
