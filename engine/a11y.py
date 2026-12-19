from playwright.sync_api import Locator, Page

_A11Y_EXTRACTOR_JS = """
() => {
  // Clear stale refs from previous steps
  document.querySelectorAll('[data-perspecta-ref]').forEach(el => {
    el.removeAttribute('data-perspecta-ref');
  });

  const INTERACTIVE_TAGS = new Set([
    'a', 'button', 'input', 'select', 'textarea', 'summary', 'option'
  ]);
  const INTERACTIVE_ROLES = new Set([
    'button', 'link', 'textbox', 'checkbox', 'radio', 'combobox',
    'listbox', 'menuitem', 'menuitemcheckbox', 'menuitemradio',
    'option', 'searchbox', 'slider', 'spinbutton', 'switch', 'tab'
  ]);

  function isVisible(el) {
    if (!(el instanceof HTMLElement)) return false;
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function isInteractive(el) {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    if (tag === 'input' && (el.type || '').toLowerCase() === 'hidden') return false;
    if (INTERACTIVE_TAGS.has(tag)) return true;
    if (INTERACTIVE_ROLES.has(role)) return true;
    if (el.hasAttribute('onclick')) return true;
    const tabIndex = el.getAttribute('tabindex');
    if (tabIndex !== null && tabIndex !== '-1') return true;
    const cursor = window.getComputedStyle(el).cursor;
    if (cursor === 'pointer' && el.children.length <= 3) return true;
    return false;
  }

  function getRole(el) {
    const explicitRole = (el.getAttribute('role') || '').trim().toLowerCase();
    if (explicitRole) return explicitRole;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'summary') return 'button';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (['button', 'submit', 'reset', 'image'].includes(type)) return 'button';
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      if (type === 'search') return 'searchbox';
      if (type === 'range') return 'slider';
      return 'textbox';
    }
    return 'generic';
  }

  function getAccessibleName(el) {
    // 1. aria-label
    const ariaLabel = (el.getAttribute('aria-label') || '').trim();
    if (ariaLabel) return ariaLabel;

    // 2. aria-labelledby
    const labelledBy = (el.getAttribute('aria-labelledby') || '').trim();
    if (labelledBy) {
      const text = labelledBy
        .split(/\\s+/)
        .map(id => document.getElementById(id)?.innerText?.trim() || '')
        .filter(Boolean)
        .join(' ');
      if (text) return text;
    }

    // 3. Associated <label> for form elements
    if (el.id) {
      const label = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (label && label.innerText.trim()) return label.innerText.trim();
    }
    const parentLabel = el.closest('label');
    if (parentLabel) {
      const clone = parentLabel.cloneNode(true);
      clone.querySelectorAll('input, select, textarea').forEach(n => n.remove());
      const labelText = clone.innerText.trim();
      if (labelText) return labelText;
    }

    // 4. Image alt, title, placeholder, or button value
    if (el.tagName.toLowerCase() === 'img' && el.getAttribute('alt')) {
      return el.getAttribute('alt').trim();
    }
    const imgAlt = el.querySelector('img[alt]')?.getAttribute('alt')?.trim();
    if (imgAlt) return imgAlt;

    const title = (el.getAttribute('title') || '').trim();
    if (title) return title;

    const placeholder = (el.getAttribute('placeholder') || '').trim();
    if (placeholder) return placeholder;

    if (el.tagName.toLowerCase() === 'input' && el.value && ['button', 'submit', 'reset'].includes(el.type)) {
      return el.value.trim();
    }

    // 5. Visible inner text
    const inner = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (inner) return inner.slice(0, 120);

    return '';
  }

  // Can a keyboard / screen-reader user reach this element with Tab?
  function isKeyboardFocusable(el) {
    if (el.disabled) return false;
    const tag = el.tagName.toLowerCase();
    const tabIndex = el.getAttribute('tabindex');
    if (tabIndex !== null) return parseInt(tabIndex, 10) >= 0;
    if (tag === 'a') return el.hasAttribute('href');
    if (['button', 'select', 'textarea', 'summary'].includes(tag)) return true;
    if (tag === 'input') return (el.type || '').toLowerCase() !== 'hidden';
    if (el.isContentEditable) return true;
    return false;
  }

  function getStates(el, role) {
    const states = [];
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') states.push('disabled');
    if (role === 'checkbox' || role === 'radio' || role === 'switch') {
      const checked = el.checked || el.getAttribute('aria-checked') === 'true';
      states.push(checked ? 'checked' : 'unchecked');
    }
    const expanded = el.getAttribute('aria-expanded');
    if (expanded === 'true') states.push('expanded');
    if (expanded === 'false') states.push('collapsed');
    if (['textbox', 'searchbox', 'combobox'].includes(role) && el.value) {
      states.push(`value="${String(el.value).slice(0, 60)}"`);
    }
    if (!isKeyboardFocusable(el)) states.push('not focusable');
    return states;
  }

  const results = [];
  let counter = 1;
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ELEMENT);

  let node = walker.currentNode;
  while (node) {
    if (isVisible(node) && isInteractive(node)) {
      const ref = `e${counter++}`;
      node.setAttribute('data-perspecta-ref', ref);

      const role = getRole(node);
      const name = getAccessibleName(node);
      const states = getStates(node, role);
      if (!name) states.unshift('clickable', 'no name');
      const label = name ? ` "${name.replace(/"/g, "'")}"` : '';
      const suffix = states.length ? ` (${states.join(', ')})` : '';
      const line = `[${ref}] ${role}${label}${suffix}`;
      results.push({ ref, line, focusable: isKeyboardFocusable(node) });
    }
    node = walker.nextNode();
  }

  return results;
}
"""


def extract_a11y_tree(page: Page) -> tuple[str, dict[str, Locator]]:
    """
    Extracts a compact accessibility tree string with stable element refs (e.g. [e12])
    and returns (a11y_tree_text, ref_to_locator_map).
    """
    items: list[dict[str, str]] = page.evaluate(_A11Y_EXTRACTOR_JS)

    lines: list[str] = []
    ref_map: dict[str, Locator] = {}

    for item in items:
        ref = item["ref"]
        lines.append(item["line"])
        ref_map[ref] = page.locator(f'[data-perspecta-ref="{ref}"]')

    tree_text = "\n".join(lines) if lines else "(no interactive elements found)"
    return tree_text, ref_map


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""
            <html>
              <body>
                <h1>Demo Shop</h1>
                <button>Add to cart</button>
                <div onclick="alert('clicked')" style="width:32px;height:32px;cursor:pointer;"></div>
                <input type="text" placeholder="Search products" />
                <a href="/checkout">Checkout</a>
              </body>
            </html>
        """)
        tree, refs = extract_a11y_tree(page)
        print("=== A11Y TREE ===")
        print(tree)
        print("\n=== REF MAP ===")
        print(list(refs.keys()))
        browser.close()