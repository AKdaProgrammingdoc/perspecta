/* Perspecta dashboard: submit an audit, poll it every 2 s, render the report.
 * Plain JS, no build step. Every value from the API is escaped before it reaches the page
 * (it contains text written by an LLM and HTML copied from the audited site).
 */
(function () {
  "use strict";

  var PERSONAS = {
    blind: { name: "Meena", who: "Blind · NVDA screen reader", sees: "Reads only the accessibility tree" },
    low_vision: { name: "Rajan", who: "Low vision · glaucoma", sees: "200% zoom, blurred view" },
    elderly_tamil: { name: "Lakshmi", who: "68 · Tamil-first", sees: "Phone screen, plain words only" }
  };
  var STATUS = {
    success: ["ok", "Finished the task"], failed: ["bad", "Failed"], gave_up: ["bad", "Gave up"],
    running: ["run", "Running…"]
  };
  var AXE_PENALTY = { critical: 5, serious: 3, moderate: 1.5, minor: 0.5 };
  var TASK_DEFAULT = "Add the Chettinad Cotton Saree to the cart and place the order.";

  var $ = function (id) { return document.getElementById(id); };
  var reportEl = $("report"), live = $("live"), formErr = $("form-error"), runBtn = $("run");
  var pollTimer = null, lastAnnounced = "";

  // ---------------------------------------------------------------- API base
  function saved(key, val) {
    try { if (val === undefined) return localStorage.getItem(key); localStorage.setItem(key, val); } catch (e) { return null; }
  }
  var qs = new URLSearchParams(location.search);
  if (qs.get("api")) saved("perspecta_api", qs.get("api").replace(/\/+$/, ""));
  function apiBase() {
    var b = saved("perspecta_api") || window.PERSPECTA_API_BASE || "";
    if (!b) {
      var local = /^(localhost|127\.0\.0\.1)$/.test(location.hostname) || location.protocol === "file:";
      b = local ? "http://localhost:8000" : location.origin;
    }
    return b.replace(/\/+$/, "");
  }
  $("api-base").textContent = apiBase();
  $("change-api").addEventListener("click", function (e) {
    e.preventDefault();
    var v = prompt("Perspecta API URL", apiBase());
    if (v) { saved("perspecta_api", v.trim().replace(/\/+$/, "")); $("api-base").textContent = apiBase(); }
  });

  // ---------------------------------------------------------------- helpers
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function safeUrl(u) {
    if (!u) return "";
    try { var p = new URL(u, location.href); return /^(https?:|blob:)$/.test(p.protocol) ? p.href : ""; } catch (e) { return ""; }
  }
  function announce(msg) { if (msg !== lastAnnounced) { live.textContent = msg; lastAnnounced = msg; } }
  function demoUrl(fixed) { return new URL("demo-shop/index.html" + (fixed ? "?fixed=1" : ""), location.href).href; }

  function breakdown(report) {
    var fin = report.results.filter(function (r) { return r.status !== "running"; });
    var passed = fin.filter(function (r) { return r.status === "success"; }).length;
    var task = fin.length ? 75 * passed / fin.length : 0;
    var pen = (report.axe_violations || []).reduce(function (a, v) { return a + (AXE_PENALTY[v.impact] || 0.5); }, 0);
    return { task: Math.round(task * 10) / 10, rules: Math.max(0, 25 - pen), passed: passed, finished: fin.length };
  }

  // ---------------------------------------------------------------- render
  function renderFailure(f) {
    if (!f) return "";
    return '<div class="failure"><h4>Where they got stuck · step ' + esc(f.step) + '</h4>' +
      '<p>' + esc(f.reason) + '</p>' +
      (f.wcag_ref && f.wcag_ref !== "n/a" ? '<p class="wcag">WCAG ' + esc(f.wcag_ref.replace(/^WCAG\s*/i, "")) + '</p>' : "") +
      (f.fix_code ? '<div class="codehead"><span>Suggested fix</span>' +
        '<button type="button" class="btn ghost small" data-copy>Copy fix</button></div><pre>' + esc(f.fix_code) + '</pre>' : "") +
      (f.element_html ? '<details><summary>Element HTML</summary><pre>' + esc(f.element_html) + '</pre></details>' : "") +
      '</div>';
  }

  function renderSteps(steps) {
    if (!steps || !steps.length) return "";
    var items = steps.map(function (s) {
      var a = s.action || {};
      var target = a.ref ? " " + a.ref : (a.text ? ' "' + a.text + '"' : "");
      var img = safeUrl(s.screenshot_url);
      return '<li><span class="n" aria-hidden="true">' + esc(s.n) + '</span><div>' +
        '<span class="act">Step ' + esc(s.n) + ': ' + esc(a.type) + esc(target) + '</span>' +
        (a.thought ? '<p class="thought">' + (/^["“]/.test(a.thought) ? esc(a.thought) : "“" + esc(a.thought) + "”") + '</p>' : "") +
        (a.reason ? '<p class="why">' + esc(a.reason) + '</p>' : "") + '</div>' +
        (img ? '<button type="button" class="btn link" style="padding:0" data-zoom="' + esc(img) + '" aria-label="Open screenshot for step ' + esc(s.n) + '"><img src="' + esc(img) + '" alt="" loading="lazy"></button>' : "<span></span>") +
        '</li>';
    }).join("");
    return '<details' + (steps.length <= 6 ? " open" : "") + '><summary>Step-by-step (' + steps.length + (steps.length === 1 ? ' step' : ' steps') + ')</summary><ol class="steps">' + items + '</ol></details>';
  }

  function renderCard(r) {
    var p = PERSONAS[r.persona] || { name: r.persona, who: "", sees: "" };
    var st = STATUS[r.status] || ["warn", r.status];
    var video = safeUrl(r.video_url);
    return '<article class="card" aria-labelledby="h-' + esc(r.persona) + '">' +
      '<header><div class="who"><h3 id="h-' + esc(r.persona) + '">' + esc(p.name) + '</h3><small>' + esc(p.who) + ' · ' + esc(p.sees) + '</small></div>' +
      '<span class="chip ' + st[0] + '">' + (r.status === "running" ? '<span class="spinner" aria-hidden="true"></span> ' : "") + esc(st[1]) + '</span></header>' +
      '<div class="meta"><span>' + esc((r.steps || []).length) + ((r.steps || []).length === 1 ? ' step' : ' steps') + '</span><span>' + esc((r.duration_s || 0).toFixed(1)) + ' s</span>' +
      '<span>' + esc(r.tokens || 0) + ' tokens</span><span>$' + esc((r.cost_usd || 0).toFixed(4)) + '</span></div>' +
      renderFailure(r.failure) +
      (video ? '<video controls preload="metadata" src="' + esc(video) + '" aria-label="Replay of ' + esc(p.name) + '\'s attempt"></video>' : "") +
      renderSteps(r.steps) + '</article>';
  }

  function renderAxe(list) {
    if (!list || !list.length) return '<section class="axe" aria-labelledby="axe-h"><h2 id="axe-h">Automated rule checks (axe-core)</h2><p class="muted">No axe-core violations were reported on the pages the personas visited.</p></section>';
    var items = list.map(function (v) {
      var cls = v.impact === "critical" || v.impact === "serious" ? "bad" : "warn";
      var help = safeUrl(v.help_url);
      return '<li><span class="chip ' + cls + '">' + esc(v.impact || "minor") + '</span><strong>' + esc(v.help || v.id) + '</strong>' +
        '<span class="muted">' + esc((v.nodes || []).length) + ' element(s) · ' + esc(v.id) + '</span>' +
        (help ? '<a href="' + esc(help) + '" target="_blank" rel="noopener">How to fix<span class="sr-only"> ' + esc(v.id) + ' (opens in new tab)</span></a>' : "") + '</li>';
    }).join("");
    return '<section class="axe" aria-labelledby="axe-h"><h2 id="axe-h">Automated rule checks (axe-core)</h2><ul>' + items + '</ul></section>';
  }

  function render(report) {
    var b = breakdown(report);
    var done = report.status === "done";
    var pct = done ? report.score : 0;
    reportEl.hidden = false;
    reportEl.innerHTML =
      '<div class="summary"><div class="score" style="--p:' + esc(pct) + '"><div><b>' + (done ? esc(report.score) : "…") + '</b><span>/ 100</span></div></div>' +
      '<div><h2 id="report-title">' + (done ? "Audit complete" : '<span class="spinner" aria-hidden="true"></span> Audit running') + '</h2>' +
      '<p><strong>Site:</strong> ' + esc(report.url) + '</p><p><strong>Task:</strong> ' + esc(report.task) + '</p>' +
      '<div class="chips"><span class="chip dark">Task completion ' + esc(b.task) + ' / 75</span>' +
      '<span class="chip dark">Rule checks ' + esc(b.rules) + ' / 25</span>' +
      '<span class="chip dark">' + esc(b.passed) + ' of ' + esc(report.results.length) + ' personas finished</span></div></div></div>' +
      '<div class="cards">' + report.results.map(renderCard).join("") + '</div>' + renderAxe(report.axe_violations);
    announce(done ? "Audit complete. Score " + report.score + " out of 100. " + b.passed + " of " + report.results.length + " personas finished the task."
      : "Audit running. " + b.finished + " of " + report.results.length + " personas done.");
  }

  // ---------------------------------------------------------------- polling
  function poll(id) {
    clearTimeout(pollTimer);
    fetch(apiBase() + "/api/audits/" + encodeURIComponent(id))
      .then(function (r) { if (!r.ok) throw new Error(r.status === 404 ? "Audit not found." : "API error " + r.status); return r.json(); })
      .then(function (report) {
        render(report);
        if (report.status !== "done") pollTimer = setTimeout(function () { poll(id); }, 2000);
        else runBtn.disabled = false;
      })
      .catch(function (e) {
        formErr.textContent = e.message + " Retrying…";
        pollTimer = setTimeout(function () { poll(id); }, 4000);
      });
  }

  function start(id) {
    formErr.textContent = "";
    var u = new URL(location.href); u.searchParams.set("audit", id); u.searchParams.delete("api");
    history.replaceState(null, "", u.href);
    reportEl.hidden = false;
    reportEl.innerHTML = '<p><span class="spinner" aria-hidden="true"></span> Starting audit…</p>';
    poll(id);
    reportEl.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  $("audit-form").addEventListener("submit", function (e) {
    e.preventDefault();
    formErr.textContent = "";
    var url = $("url").value.trim(), task = $("task").value.trim();
    var personas = Array.prototype.slice.call(document.querySelectorAll('input[name=persona]:checked')).map(function (i) { return i.value; });
    if (!/^https?:\/\/\S+$/i.test(url)) { formErr.textContent = "Enter a full website address starting with http:// or https://"; $("url").focus(); return; }
    if (!task) { formErr.textContent = "Describe the task the personas should try."; $("task").focus(); return; }
    if (!personas.length) { formErr.textContent = "Pick at least one persona."; return; }
    runBtn.disabled = true;
    fetch(apiBase() + "/api/audits", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url, task: task, personas: personas }) })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.detail ? (typeof j.detail === "string" ? j.detail : "Invalid request.") : "API error " + r.status); return j; }); })
      .then(function (j) { start(j.audit_id); })
      .catch(function (err) {
        runBtn.disabled = false;
        formErr.textContent = "Could not start the audit: " + (err.message === "Failed to fetch" ? "the API at " + apiBase() + " is not reachable." : err.message);
      });
  });

  $("demo-buggy").addEventListener("click", function () { $("url").value = demoUrl(false); $("task").value = TASK_DEFAULT; $("run").focus(); });
  $("demo-fixed").addEventListener("click", function () { $("url").value = demoUrl(true); $("task").value = TASK_DEFAULT; $("run").focus(); });
  $("sample").addEventListener("click", function () {
    clearTimeout(pollTimer);
    fetch("sample/report.json").then(function (r) { return r.json(); }).then(function (rep) {
      // Sample assets are stored relative to /sample/.
      rep.results.forEach(function (r) {
        if (r.video_url) r.video_url = new URL(r.video_url, new URL("sample/", location.href)).href;
        (r.steps || []).forEach(function (s) { if (s.screenshot_url) s.screenshot_url = new URL(s.screenshot_url, new URL("sample/", location.href)).href; });
      });
      render(rep);
      reportEl.scrollIntoView({ behavior: "smooth", block: "start" });
    }).catch(function () { formErr.textContent = "Sample report not found."; });
  });

  // Copy-fix and screenshot zoom (event delegation).
  reportEl.addEventListener("click", function (e) {
    var copy = e.target.closest("[data-copy]");
    if (copy) {
      var text = copy.parentElement.nextElementSibling.textContent;
      (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () {
        copy.textContent = "Copied"; setTimeout(function () { copy.textContent = "Copy fix"; }, 1500);
      }, function () { copy.textContent = "Select and copy"; });
      return;
    }
    var z = e.target.closest("[data-zoom]");
    if (z) {
      var d = document.createElement("dialog");
      d.setAttribute("aria-label", "Screenshot");
      d.innerHTML = '<form method="dialog"><button class="btn ghost small">Close</button></form><img alt="Screenshot of what the persona saw at this step" src="' + esc(z.getAttribute("data-zoom")) + '">';
      document.body.appendChild(d);
      d.addEventListener("close", function () { d.remove(); z.focus(); });
      d.showModal();
    }
  });

  var initial = qs.get("audit");
  if (initial) start(initial);
})();
