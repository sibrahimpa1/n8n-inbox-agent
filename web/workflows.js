/* The n8n canvas with what went through each node, and the library with its exports. */
(function (root) {
  "use strict";
  var D = root.MAILROOM, LIB = D.library, fmt = "n8n";
  function slug(n) { return n.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
  var APP = { webhook: "Webhook", schedule: "Schedule", gmail: "Gmail", shopify: "Shopify", rules: "Shared rules", claude: "Claude", hubspot: "HubSpot", sheets: "Google Sheets", quickbooks: "QuickBooks", slack: "Slack", branch: "Route", respond: "Respond" };
  var SHORT = { "lead-capture": "Website leads", "invoice-to-accounting": "Supplier invoices", "order-sync": "Shopify orders", "weekly-report": "Weekly report" };
  var KIND = { gmailTrigger: "Gmail trigger", googleSheets: "Google Sheets", code: "Code", if: "If", switch: "Switch", gmail: "Gmail", hubspot: "HubSpot", httpRequest: "HTTP request" };

  var ICON = { gmailTrigger: "mail", googleSheets: "table-2", code: "code", if: "git-branch", switch: "git-branch", gmail: "mail", hubspot: "users-round", httpRequest: "webhook" };
  var APPICON = { webhook: "webhook", schedule: "clock", gmail: "mail", shopify: "shopping-cart", rules: "scale", claude: "bot", hubspot: "users-round", sheets: "table-2", quickbooks: "receipt-text", slack: "message-square", branch: "git-branch", respond: "reply" };
  function nodeIcon(x) { return /^Claude/.test(x.name) ? "bot" : /^Helpdesk/.test(x.name) ? "life-buoy" : ICON[x.type] || "code"; }

  function canvas(sel, A) {
    var T = 52, pos = {}, count = {}, hot = {}, runs = A.paths(), nodes = D.workflow.nodes, w = 0, h = 0, top = 1e9, edges = "", boxes = "";
    nodes.forEach(function (n) { pos[n.name] = { x: 26 + n.position[0] * 0.446, y: 26 + n.position[1] * 0.6 }; });
    Object.keys(runs).forEach(function (i) { var p = runs[i].path; p.forEach(function (n, k) { count[n] = (count[n] || 0) + 1; if (sel && k && (n === sel.name || p[k - 1] === sel.name)) hot[p[k - 1] + ">" + n] = 1; }); });
    Object.keys(D.workflow.connections).forEach(function (src) {
      D.workflow.connections[src].main.forEach(function (out) { out.forEach(function (t) {
        var a = pos[src], b = pos[t.node], x1 = a.x + T, y1 = a.y + T / 2, x2 = b.x, y2 = b.y + T / 2, d = Math.max(16, Math.abs(x2 - x1) / 2), cls = "edge" + (hot[src + ">" + t.node] ? " hot" : "");
        if (/^Error/.test(t.node) && src !== "Route") { x2 = b.x + T; edges += '<path class="' + cls + ' err" d="M' + (a.x + T) + "," + (a.y + T / 2 + 8) + " C" + (a.x + T + 52) + "," + (a.y + T) + " " + (x2 + 52) + "," + y2 + " " + x2 + "," + y2 + '"/>'; return; }
        edges += Math.abs(a.x - b.x) < 20 ? '<path class="' + cls + '" d="M' + (a.x + T / 2) + "," + (a.y + T + 32) + " L" + (b.x + T / 2) + "," + b.y + '"/>'
          : '<path class="' + cls + '" d="M' + x1 + "," + y1 + " C" + (x1 + d) + "," + y1 + " " + (x2 - d) + "," + y2 + " " + x2 + "," + y2 + '"/>'; }); });
    });
    nodes.forEach(function (n) {
      var p = pos[n.name], a = "", b = "", c = count[n.name] || 0, cw = String(c).length * 7 + 12; w = Math.max(w, p.x + T + 26); h = Math.max(h, p.y + T + 38); top = Math.min(top, p.y - 14);
      n.name.split(" ").forEach(function (x) { if (!b && (a + " " + x).trim().length <= 13) a = (a + " " + x).trim(); else b = (b + " " + x).trim(); });
      boxes += '<a href="#node/' + slug(n.name) + '" aria-label="' + A.esc(n.name) + " " + A.n(c, "email") + '"><g class="nd' + (sel === n ? " sel" : "") + (c ? "" : " idle") + '" data-at="' + p.x + '" transform="translate(' + p.x + "," + p.y + ')"><rect class="t" width="' + T + '" height="' + T + '" rx="16"/><svg class="i" x="15" y="15" width="22" height="22" viewBox="0 0 24 24">' + root.Icons[nodeIcon(n)] + '</svg><text x="26" y="' + (T + 15) + '">' + A.esc(a) + "</text>" + (b ? '<text x="26" y="' + (T + 29) + '">' + A.esc(b) + "</text>" : "") + '<rect class="pill" x="' + (T + 6 - cw) + '" y="-9" width="' + cw + '" height="20" rx="10"/><text class="cnt" x="' + (T + 6 - cw / 2) + '" y="5">' + c + "</text></g></a>";
    });
    return '<div class="scroll canvas" tabindex="0" role="region" aria-label="Workflow"><svg viewBox="0 ' + top + " " + w + " " + (h - top) + '"><defs><linearGradient id="gn" x1="0" x2="1" y1="0" y2="1"><stop class="s1"/><stop offset="1" class="s2"/></linearGradient></defs>' + edges + boxes + "</svg></div>";
  }
  function inbox(node, A) {
    var sel = D.workflow.nodes.filter(function (n) { return slug(n.name) === node; })[0], runs = A.paths();
    var items = sel ? Object.keys(runs).filter(function (i) { return runs[i].path.indexOf(sel.name) >= 0; }) : [];
    return A.card("workflow", "Shared inbox", canvas(sel, A), A.badge(Object.keys(runs).length + " sample emails")) + (sel ? '<div id="step">' + A.card(nodeIcon(sel), sel.name,
      A.table(items.map(function (i) { var r = runs[i]; return { Email: { html: '<a class="two" href="#mail/' + i + '"><b>' + A.esc(r.msg.subject) + '</b><span class="sub">' + A.esc(r.msg.sender) + "</span></a>" }, "Ended as": { html: A.badge(A.places[r.route], { review: "warn", quarantine: "bad", error: "bad", orders: "good", quotes: "good", support: "good", status: "good", accounts: "good" }[r.route]) } }; })),
      A.badge((KIND[sel.type] || sel.type) + (sel.retry ? ", tries " + sel.retry + " times" : ""))) + "</div>" : "");
  }
  function library(f, A) {
    var kids = {}, order = [], json = JSON.stringify(f[fmt], null, 1), runs = D.day.runs.filter(function (r) { return r.flow === f.id; }).length, bad = f.checks.filter(function (c) { return !c.ok; }).length;
    f.steps.forEach(function (s, i) { var p = s.after || (i ? f.steps[i - 1].id : null); (kids[p] = kids[p] || []).push(s); });
    (function walk(p, d) { (kids[p] || []).forEach(function (s) { order.push([s, d]); walk(s.id, d + (s.app === "branch" ? 1 : 0)); }); })(null, 0);
    return '<div class="grid g-side"><section class="card">' + '<div class="card-head">' + A.chip("workflow", f.name) + '</div><ol class="steps">' + order.map(function (x) { var s = x[0]; return '<li class="d' + Math.min(x[1], 3) + '"><span class="tile">' + A.ico(APPICON[s.app] || "code") + "</span><div><b>" + A.esc(s.label) + "</b><small>" + A.esc(APP[s.app] || s.app) + "</small></div>" + (s.path ? A.badge("If " + s.path.join(" or ").replace(/_/g, " ")) : "") + "</li>"; }).join("") + '</ol></section><div class="stack"><section class="card hero"><span class="badge">' + (bad ? bad + " export checks fail" : "Export checks pass") + "</span><h2>" + A.esc({ n8n: "n8n workflow", make: "Make blueprint", zapier: "Zapier steps" }[fmt]) + '</h2><div class="seg" role="group" aria-label="Tool">' + [["n8n", "n8n"], ["make", "Make"], ["zapier", "Zapier"]].map(function (x) { return '<button type="button" data-act="fmt" data-id="' + x[0] + '" data-k="fmt-' + x[0] + '" aria-pressed="' + (fmt === x[0]) + '">' + x[1] + "</button>"; }).join("") + "</div>" + A.btn("Download", "wf-download", { id: f.id, icon: "download" }) + "</section>" +
      (runs ? '<a class="card link" href="#admin/runs"><span class="tile">' + A.ico("activity") + "</span><b>" + A.n(runs, "sample run") + "</b>" + A.ico("chevron-right") + "</a>" : "") + '<details class="card file code"><summary>' + A.ico("code") + "<b>File</b>" + A.ico("chevron-right") + "</summary><pre>" + A.esc(json.length > 9000 ? json.slice(0, 9000) + "\n…" : json) + "</pre></details></div></div>";
  }
  root.Workflows = {
    slug: slug,
    page: function (arg, A) {
      var lib = arg[0] === "library", f = lib && (LIB.filter(function (x) { return x.id === arg[1]; })[0] || LIB[0]);
      return A.head("Workflows") + A.seg([["Shared inbox", "#workflow", !lib]].concat(LIB.map(function (x) { return [SHORT[x.id] || x.name, "#library/" + x.id, x === f]; })), "Workflows") + (lib ? library(f, A) : inbox(arg[1], A));
    },
    act: {
      fmt: function (v, A) { fmt = v; A.render(); },
      "wf-download": function (id) {
        var f = LIB.filter(function (x) { return x.id === id; })[0], a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify(f[fmt], null, 1)], { type: "application/json" })); a.download = id + "." + fmt + ".json"; a.click();
      },
    },
  };
})(window);
