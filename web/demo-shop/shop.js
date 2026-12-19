/* DemoShop: a tiny purpose-built test shop for Perspecta.
 * Default = 3 planted accessibility bugs. Add ?fixed=1 for the fixed version.
 *   blind:         "Add to cart" is an icon-only <div onclick> (no accessible name, not keyboard-focusable)
 *   low_vision:    checkout button is light-grey 11px text on white ("Proceed to fulfilment")
 *   elderly_tamil: jargon labels + 24px-tall tap targets
 */
(function () {
  var params = new URLSearchParams(location.search);
  var FIXED = params.get("fixed") === "1";
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return window["__" + k] || null; } }
  function cart() { return parseInt(store("demoshop_cart") || "0", 10) || 0; }
  function setCart(n) { store("demoshop_cart", String(n)); }
  function link(page) { return page + (FIXED ? "?fixed=1" : ""); }
  function go(page) { location.href = link(page); }
  function header() {
    return '<header class="top"><a class="logo" href="' + link("index.html") + '">DemoShop</a>' +
      '<a class="cart-link" href="' + link("cart.html") + '">Cart (' + cart() + ')</a></header>';
  }
  var CART_ICON = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#111" stroke-width="2"><path d="M3 4h2l2.4 10.2a1 1 0 0 0 1 .8h8.9a1 1 0 0 0 1-.8L20 8H6"/><circle cx="9" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/></svg>';

  var pages = {
    product: function () {
      var add = FIXED
        ? '<button type="button" class="btn primary" id="add">Add to cart</button>'
        : '<div class="bug-add" id="add" onclick="window.__add()">' + CART_ICON + '</div>';
      return header() + '<main><div class="product"><div class="photo" role="img" aria-label="Red Chettinad cotton saree with a gold border"></div>' +
        '<div><h1>Chettinad Cotton Saree</h1><p class="price">₹1,299</p>' +
        '<p class="desc">Handwoven in Karaikudi. Soft, breathable cotton with a classic gold border.</p>' +
        add + '<p class="note" id="note" role="status"></p></div></div></main>';
    },
    cart: function () {
      var n = cart();
      var btn = FIXED
        ? '<button type="button" class="btn primary" onclick="window.__go(\'checkout.html\')">Pay now · பணம் செலுத்து</button>'
        : '<button type="button" class="bug-faint" onclick="window.__go(\'checkout.html\')">Proceed to fulfilment</button>';
      var body = n
        ? '<div class="row"><span>Chettinad Cotton Saree × ' + n + '</span><span>₹' + (1299 * n).toLocaleString("en-IN") + '</span></div><p></p>' + btn
        : '<p>Your cart is empty.</p>';
      return header() + '<main><h1>Your cart</h1><div class="panel">' + body + '</div></main>';
    },
    checkout: function () {
      var btn = FIXED
        ? '<button type="button" class="btn go" onclick="window.__order()">Place order · ஆர்டர் செய்</button>'
        : '<button type="button" class="bug-small" onclick="window.__order()">Remit consignment payment</button>';
      return header() + '<main><h1>Checkout</h1><div class="panel">' +
        '<div class="row"><span>Deliver to</span><span>Madurai 625001</span></div>' +
        '<div class="row"><span>Payment</span><span>Cash on delivery</span></div>' +
        '<div class="row"><strong>Total</strong><strong>₹' + (1299 * Math.max(cart(), 1)).toLocaleString("en-IN") + '</strong></div><p></p>' +
        btn + '</div></main>';
    },
    success: function () {
      return header() + '<main><div class="panel"><h1>Order confirmed! Thank you.</h1><p>Your saree will arrive in 3–5 days.</p>' +
        '<p><a class="btn primary" href="' + link("index.html") + '">Continue shopping</a></p></div></main>';
    }
  };

  window.__go = go;
  window.__add = function () {
    setCart(cart() + 1);
    var app = document.getElementById("app");
    app.innerHTML = pages.product();
    bind();
    document.getElementById("note").textContent = "Added to cart.";
  };
  window.__order = function () { setCart(0); go("success.html"); };
  function bind() {
    var b = document.getElementById("add");
    if (FIXED && b) b.addEventListener("click", window.__add);
  }
  var page = document.body.getAttribute("data-page");
  document.getElementById("app").innerHTML = pages[page]();
  bind();
})();
