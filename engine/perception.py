"""Builds what each persona perceives at one step (P2 engine).

blind          -> accessibility tree text only (no screenshot)
low_vision     -> screenshot of a page rendered at 200% zoom, Gaussian-blurred, no tree
elderly_tamil  -> normal phone-size screenshot (390x844), plus a list of tap targets under 44px

The 200% zoom is real: runner.py gives the low_vision browser a 640x360 CSS viewport at
deviceScaleFactor 2, which is exactly what browser zoom does (the page reflows to half the
width and everything is drawn twice as large). Screenshots for the two visual personas carry
small red [eN] labels ("set of marks") so the vision model can name the element it acts on.
The labels are drawn AFTER the blur so the ref stays legible while the page text does not.
"""
from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from playwright.sync_api import Locator, Page

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.contracts import Observation  # noqa: E402

try:
    from .a11y import extract_a11y_tree
except ImportError:  # run as a script from /engine
    from a11y import extract_a11y_tree  # type: ignore

LOW_VISION_BLUR = 3.5  # px radius, applied to the 2x (zoomed) screenshot

_SMALL_TAP_TARGETS_JS = """
() => {
  const MIN_SIZE = 44;
  const small = [];
  document.querySelectorAll('[data-perspecta-ref]').forEach(el => {
    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0 && (rect.width < MIN_SIZE || rect.height < MIN_SIZE)) {
      const ref = el.getAttribute('data-perspecta-ref');
      small.push(`${ref} (${Math.round(rect.width)}x${Math.round(rect.height)}px)`);
    }
  });
  return small;
}
"""

_BOXES_JS = """
() => {
  const out = [];
  document.querySelectorAll('[data-perspecta-ref]').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    if (r.bottom < 0 || r.right < 0 || r.top > window.innerHeight || r.left > window.innerWidth) return;
    out.push({ ref: el.getAttribute('data-perspecta-ref'), x: r.left, y: r.top });
  });
  return { dpr: window.devicePixelRatio || 1, boxes: out };
}
"""


def _font(px: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=px)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _draw_marks(img: Image.Image, page: Page) -> Image.Image:
    """Draw a small red [eN] tag at the top-left corner of every referenced element in view."""
    info = page.evaluate(_BOXES_JS)
    dpr = float(info.get("dpr") or 1)
    draw = ImageDraw.Draw(img)
    font = _font(int(11 * dpr))
    for b in info.get("boxes", []):
        label = f"[{b['ref']}]"
        x = max(0, int(b["x"] * dpr))
        y = max(0, int(b["y"] * dpr) - int(12 * dpr))
        tw = draw.textlength(label, font=font)
        draw.rectangle([x, y, x + tw + 4 * dpr, y + 13 * dpr], fill=(255, 255, 255))
        draw.text((x + 2 * dpr, y), label, fill=(220, 38, 38), font=font)
    return img


def _encode_png_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _screenshot(page: Page) -> Image.Image:
    return Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB")


def capture_low_vision(page: Page) -> Image.Image:
    """Zoomed (via the 2x viewport) + blurred view, with ref labels on top."""
    blurred = _screenshot(page).filter(ImageFilter.GaussianBlur(radius=LOW_VISION_BLUR))
    return _draw_marks(blurred, page)


def capture_normal(page: Page, marks: bool = True) -> Image.Image:
    img = _screenshot(page)
    return _draw_marks(img, page) if marks else img


def build_observation(
    page: Page,
    persona: str,
    step: int,
    last_action_result: str = "",
) -> tuple[Observation, dict[str, Locator], Image.Image, str]:
    """Return (Observation, ref_map, image_of_what_the_persona_saw, a11y_tree_text).

    The image is saved by the runner as that step's screenshot, so the dashboard replays
    the page the way the persona perceived it (blurred for low vision).
    """
    a11y_tree, ref_map = extract_a11y_tree(page)
    url = page.url
    page_title = page.title()

    if persona == "blind":
        obs = Observation(persona=persona, step=step, url=url, page_title=page_title,
                          a11y_tree=a11y_tree, screenshot_b64=None, last_action_result=last_action_result)
        return obs, ref_map, capture_normal(page, marks=False), a11y_tree

    if persona == "low_vision":
        img = capture_low_vision(page)
        obs = Observation(persona=persona, step=step, url=url, page_title=page_title,
                          a11y_tree=None, screenshot_b64=_encode_png_b64(img),
                          last_action_result=last_action_result)
        return obs, ref_map, img, a11y_tree

    if persona == "elderly_tamil":
        small_targets: list[str] = page.evaluate(_SMALL_TAP_TARGETS_JS)
        note = last_action_result.strip()
        if small_targets:
            warning = "small tap targets: " + ", ".join(small_targets[:10])
            note = f"{note} | {warning}" if note else warning
        img = capture_normal(page)
        obs = Observation(persona=persona, step=step, url=url, page_title=page_title,
                          a11y_tree=None, screenshot_b64=_encode_png_b64(img), last_action_result=note)
        return obs, ref_map, img, a11y_tree

    raise ValueError(f"Unsupported persona: {persona}")


# ---------------------------------------------------------------- offline mock support
_SCENE_JS = """
() => {
  function bgOf(el) {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const c = getComputedStyle(n).backgroundColor;
      if (c && c !== 'transparent' && !/rgba\\(.*,\\s*0\\)$/.test(c)) return c;
    }
    return 'rgb(255, 255, 255)';
  }
  const out = [];
  document.querySelectorAll('[data-perspecta-ref]').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    const cs = getComputedStyle(el);
    out.push({
      ref: el.getAttribute('data-perspecta-ref'),
      label: (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim().slice(0, 80),
      fg: cs.color, bg: bgOf(el), font: parseFloat(cs.fontSize) || 16,
      x: r.left, y: r.top, w: r.width, h: r.height,
    });
  });
  return out;
}
"""


def _rgb_hex(css: str) -> str:
    import re

    nums = [int(float(n)) for n in re.findall(r"[\d.]+", css)[:3]] or [0, 0, 0]
    return "#" + "".join(f"{max(0, min(255, n)):02x}" for n in nums)


def mock_scene(page: Page) -> list:
    """Element list for the offline mock model (agents/mock_llm.py) when no LLM key is set.

    Gives the rule-based stand-in what a sighted persona could read off the screenshot:
    visible label, text colour/background (for WCAG contrast) and font size. Only used in mock mode.
    """
    from agents.fakeshop import El

    els = []
    for d in page.evaluate(_SCENE_JS):
        els.append(El(ref=d["ref"], role="element", name=d["label"], label=d["label"],
                      x=int(d["x"]), y=int(d["y"]), w=int(d["w"]), h=int(d["h"]),
                      fg=_rgb_hex(d["fg"]), bg=_rgb_hex(d["bg"]), font_px=int(round(d["font"]))))
    return els
