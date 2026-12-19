"""An offline stand-in for P4's demo shop and P2's engine, so P1 can be tested with no browser.

It has the same 3 planted bugs as the real demo shop (switch them off with fixed=True):
  - blind:         "Add to cart" is a clickable <div> with no accessible name, not keyboard-focusable
  - low_vision:    the checkout button is light-grey 11px text on white
  - elderly_tamil: jargon labels ("Proceed to fulfilment") and 24px tap targets

It produces real Observations: an accessibility tree in the agreed text format for the
blind persona, and rendered PNG screenshots (blurred + zoomed for low vision) for the others.
"""
from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from shared.contracts import Action, Observation

PRODUCT = "/product/1"
CART = "/cart"
CHECKOUT = "/checkout"
SUCCESS = "/success"
BASE = "https://demo-shop.perspecta.dev"


@dataclass
class El:
    ref: str
    role: str  # button | link | heading | text | generic
    name: str  # accessible name (what a screen reader announces)
    label: str  # visible text (what sighted users see)
    x: int
    y: int
    w: int
    h: int
    intent: Optional[str] = None  # add | goto_cart | goto_checkout | place_order | home
    fg: str = "#111111"
    bg: Optional[str] = None
    font_px: int = 16
    focusable: bool = True
    html: str = ""

    @property
    def interactive(self) -> bool:
        return self.intent is not None

    def tree_line(self) -> str:
        """Same text format as engine/a11y.py: [e5] button "Add to cart" / [e5] generic (clickable, no name)."""
        states = []
        if not self.name:
            states += ["clickable", "no name"] if self.interactive else ["no name"]
        if self.interactive and not self.focusable:
            states.append("not focusable")
        label = f' "{self.name}"' if self.name else ""
        tail = f" ({', '.join(states)})" if states else ""
        return f"[{self.ref}] {self.role}{label}{tail}"


# ---------------------------------------------------------------- colour maths (WCAG)

def _lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg: str, bg: str) -> float:
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


# ---------------------------------------------------------------- pages

def page(url: str, cart_n: int, fixed: bool) -> tuple[str, list[El]]:
    header = [
        El("e1", "link", "DemoShop home", "DemoShop", 16, 12, 120, 44, intent="home", fg="#1a56db", font_px=18),
        El("e2", "link", f"Cart ({cart_n})", f"Cart ({cart_n})", 270, 12, 104, 44, intent="goto_cart",
           fg="#1a56db", font_px=18),
    ]
    if url == PRODUCT:
        if fixed:
            add = El("e5", "button", "Add to cart", "Add to cart", 16, 190, 358, 52, intent="add",
                     fg="#ffffff", bg="#1a56db", font_px=18,
                     html='<button type="button" class="add-btn">Add to cart</button>')
        else:
            add = El("e5", "generic", "", "+ Add", 16, 190, 90, 24, intent="add", fg="#111111",
                     bg="#f59e0b", font_px=16, focusable=False,
                     html='<div class="add-btn" onclick="addToCart(1)"><svg class="icon-cart">…</svg></div>')
        return "Chettinad Cotton Saree – DemoShop", header + [
            El("e3", "heading", "Chettinad Cotton Saree", "Chettinad Cotton Saree", 16, 80, 358, 34, font_px=24),
            El("e4", "text", "Price: ₹1,299", "Price: Rs 1,299", 16, 130, 200, 26, font_px=18),
            add,
        ]
    if url == CART:
        if fixed:
            btn = El("e4", "button", "Pay now (பணம் செலுத்து)", "Pay now", 16, 200, 358, 52,
                     intent="goto_checkout", fg="#ffffff", bg="#1a56db", font_px=18,
                     html='<button class="checkout-btn">Pay now · பணம் செலுத்து</button>')
        else:
            btn = El("e4", "button", "Proceed to fulfilment", "Proceed to fulfilment", 16, 200, 150, 24,
                     intent="goto_checkout", fg="#c8c8c8", bg="#ffffff", font_px=11,
                     html='<button class="checkout-btn">Proceed to fulfilment</button>')
        items = f"Chettinad Cotton Saree x {cart_n}" if cart_n else "Your cart is empty"
        return "Your cart – DemoShop", header + [
            El("e3", "heading", "Your cart", "Your cart", 16, 80, 358, 34, font_px=24),
            El("e6", "text", items, items, 16, 130, 358, 26, font_px=18),
            btn,
        ]
    if url == CHECKOUT:
        if fixed:
            btn = El("e3", "button", "Place order (ஆர்டர் செய்)", "Place order", 16, 200, 358, 52,
                     intent="place_order", fg="#ffffff", bg="#15803d", font_px=18,
                     html='<button class="order-btn">Place order · ஆர்டர் செய்</button>')
        else:
            btn = El("e3", "button", "Remit consignment payment", "Remit consignment payment", 16, 200, 190, 24,
                     intent="place_order", fg="#111111", bg="#e5e7eb", font_px=12,
                     html='<button class="order-btn">Remit consignment payment</button>')
        return "Checkout – DemoShop", header[:1] + [
            El("e2", "text", "Deliver to: Madurai 625001", "Deliver to: Madurai 625001", 16, 80, 358, 26, font_px=18),
            El("e4", "text", "Total: ₹1,299", "Total: Rs 1,299", 16, 130, 358, 26, font_px=18),
            btn,
        ]
    if url == SUCCESS:
        return "Order confirmed – DemoShop", header[:1] + [
            El("e2", "heading", "Order confirmed! Thank you.", "Order confirmed! Thank you.", 16, 80, 358, 34,
               font_px=24),
        ]
    return "Page not found", header[:1] + [El("e2", "heading", "404", "404", 16, 80, 200, 34, font_px=24)]


# ---------------------------------------------------------------- rendering

def _font(px: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=px)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


def render(elements: list[El], scale: float = 1.0, blur: float = 0.0, markers: bool = True) -> str:
    """Render the page to a base64 PNG, as P2's engine would screenshot it."""
    W, H = int(390 * scale), int(520 * scale)
    img = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(img)
    for e in elements:
        box = [e.x * scale, e.y * scale, (e.x + e.w) * scale, (e.y + e.h) * scale]
        if e.bg:
            d.rounded_rectangle(box, radius=6 * scale, fill=e.bg, outline="#d1d5db")
        f = _font(int(e.font_px * scale))
        ty = box[1] + max(0, (box[3] - box[1] - e.font_px * scale) / 2)
        d.text((box[0] + 8 * scale, ty), e.label, fill=e.fg, font=f)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    if markers:  # the engine's set-of-marks overlay, drawn after blur so it stays legible
        d = ImageDraw.Draw(img)
        mf = _font(int(11 * max(1.0, scale * 0.8)))
        for e in elements:
            if e.interactive:
                d.text((e.x * scale, e.y * scale - 13 * max(1.0, scale * 0.8)), f"[{e.ref}]", fill="#dc2626", font=mf)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- the simulated site + engine

@dataclass
class FakeShop:
    fixed: bool = False
    url: str = PRODUCT
    cart_n: int = 0
    tried_small: set = field(default_factory=set)

    def elements(self) -> list[El]:
        return page(self.url, self.cart_n, self.fixed)[1]

    def title(self) -> str:
        return page(self.url, self.cart_n, self.fixed)[0]

    def element(self, ref: Optional[str]) -> Optional[El]:
        return next((e for e in self.elements() if e.ref == ref), None)

    def goal_element(self) -> Optional[El]:
        """The control needed for the next step of the checkout task (used to pick element_html)."""
        want = {PRODUCT: "add" if self.cart_n == 0 else "goto_cart", CART: "goto_checkout",
                CHECKOUT: "place_order"}.get(self.url)
        return next((e for e in self.elements() if e.intent == want), None)

    def a11y_tree(self) -> str:
        return "\n".join(e.tree_line() for e in self.elements())

    def small_targets(self) -> list[El]:
        return [e for e in self.elements() if e.interactive and (e.h < 44 or e.w < 44)]

    def observe(self, persona: str, step: int, last_result: str = "") -> Observation:
        els = self.elements()
        obs = Observation(persona=persona, step=step, url=BASE + self.url, page_title=self.title(),
                          last_action_result=last_result)
        if persona == "blind":
            obs.a11y_tree = self.a11y_tree()
        elif persona == "low_vision":
            obs.screenshot_b64 = render(els, scale=1.6, blur=2.4)
        else:
            obs.screenshot_b64 = render(els)
            small = self.small_targets()
            if small:
                note = "small tap targets: " + ", ".join(f"{e.ref} ({e.w}x{e.h}px)" for e in small)
                obs.last_action_result = f"{last_result} | {note}" if last_result else note
        return obs

    def act(self, action: Action, persona: str) -> str:
        if action.type == "click":
            e = self.element(action.ref)
            if e is None:
                return f"Element {action.ref} not found on this page."
            if not e.interactive:
                return "Nothing happened: that is not a control."
            if persona == "blind" and not e.focusable:
                return "Nothing happened: this element can't be reached or activated with the keyboard / screen reader."
            key = (self.url, e.ref)
            if persona == "elderly_tamil" and (e.h < 44 or e.w < 44) and key not in self.tried_small:
                self.tried_small.add(key)
                return "Tap missed: nothing happened (the target is very small)."
            return self._activate(e)
        if action.type == "scroll":
            return f"Scrolled {action.text or 'down'}; nothing new appeared."
        if action.type == "press":
            return f"Pressed {action.text}."
        if action.type == "type":
            return "There is no text field here."
        if action.type == "navigate":
            path = (action.text or "").replace(BASE, "")
            if path in (PRODUCT, CART):
                self.url = path
                return f"Opened {path}."
            return "Page not found."
        return ""

    def _activate(self, e: El) -> str:
        if e.intent == "add":
            self.cart_n += 1
            return f"Added to cart. The cart link now says Cart ({self.cart_n})."
        if e.intent == "goto_cart":
            self.url = CART
            return "Opened the cart page."
        if e.intent == "goto_checkout":
            if self.cart_n == 0:
                return "Your cart is empty."
            self.url = CHECKOUT
            return "Opened the checkout page."
        if e.intent == "place_order":
            self.url = SUCCESS
            return "Order placed. Confirmation page shown."
        if e.intent == "home":
            self.url = PRODUCT
            return "Opened the home page."
        return "Nothing happened."

    def is_success(self) -> bool:
        return self.url == SUCCESS

    def fake_axe(self) -> list[dict]:
        if self.fixed:
            return []
        return [
            {"id": "button-name", "impact": "critical", "help": "Buttons must have discernible text",
             "nodes": [{"html": '<div class="add-btn" onclick="addToCart(1)">'}]},
            {"id": "color-contrast", "impact": "serious",
             "help": "Elements must meet minimum color contrast ratio thresholds",
             "nodes": [{"html": '<button class="checkout-btn">Proceed to fulfilment</button>'}]},
            {"id": "target-size", "impact": "serious", "help": "Touch targets must have sufficient size and space",
             "nodes": [{"html": '<button class="order-btn">Remit consignment payment</button>'}]},
        ]
