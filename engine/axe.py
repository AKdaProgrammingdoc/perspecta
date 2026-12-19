import urllib.request
from pathlib import Path
from playwright.sync_api import Page

AXE_CDN_URL = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"
VENDOR_PATH = Path(__file__).resolve().parent / "vendor" / "axe.min.js"  # axe-core 4.10.2, MPL-2.0
CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "axe.min.js"


def _get_axe_source() -> str:
    """Downloads and caches axe.min.js locally so subsequent audits are fast and offline-safe."""
    if VENDOR_PATH.exists():
        return VENDOR_PATH.read_text(encoding="utf-8")
    if CACHE_PATH.exists():
        return CACHE_PATH.read_text(encoding="utf-8")

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(AXE_CDN_URL, timeout=15) as resp:
        source = resp.read().decode("utf-8")
    CACHE_PATH.write_text(source, encoding="utf-8")
    return source


def run_axe(page: Page) -> list[dict]:
    """
    Injects axe-core into the given Playwright Page, executes axe.run(),
    and returns a normalized list of violation dicts for AuditReport.axe_violations.
    """
    axe_source = _get_axe_source()
    page.add_script_tag(content=axe_source)

    raw_violations: list[dict] = page.evaluate(
        """
        async () => {
          const results = await window.axe.run(document, {
            runOnly: {
              type: 'tag',
              values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice']
            }
          });
          return results.violations.map(v => ({
            id: v.id,
            impact: v.impact || 'minor',
            description: v.description,
            help: v.help,
            help_url: v.helpUrl,
            tags: v.tags,
            nodes: v.nodes.slice(0, 10).map(n => ({
              html: (n.html || '').slice(0, 300),
              target: n.target,
              failure_summary: n.failureSummary || ''
            }))
          }));
        }
        """
    )
    return raw_violations


def audit_url_with_axe(url: str) -> list[dict]:
    """Convenience helper to launch headless Chromium, load a URL, and return axe violations."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url, wait_until="domcontentloaded", timeout=15000)
        page.wait_for_timeout(500)
        violations = run_axe(page)
        browser.close()
    return violations
