/* The n8n canvas with what went through each node, and the library with its exports. */
(function (root) {
  "use strict";
  var D = root.MAILROOM, LIB = D.library, fmt = "n8n";
  function slug(n) { return n.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
  var APP = { webhook: "Webhook", schedule: "Schedule", gmail: "Gmail", shopify: "Shopify", rules: "Shared rules", claude: "Claude", hubspot: "HubSpot", sheets: "Google Sheets", quickbooks: "QuickBooks", slack: "Slack", branch: "Route", respond: "Respond" };
  var SHORT = { "lead-capture": "Website leads", "invoice-to-accounting": "Supplier invoices", "order-sync": "Shopify orders", "weekly-report": "Weekly report" };
  var KIND = { gmailTrigger: "Gmail trigger", googleSheets: "Google Sheets", code: "Code", if: "If", switch: "Switch", gmail: "Gmail", hubspot: "HubSpot", httpRequest: "HTTP request" };

  function canvas(sel, A) {
    var W = 128, H = 44, pos = {}, count = {}, hot = {}, runs = A.paths(), nodes = D.workflow.nodes, w = 0, h = 0, top = 1e9, edges = "", boxes = "";
    nodes.forEach(function (n) { pos[n.name] = { x: 8 + n.position[0] * 0.72, y: 26 + n.position[1] * 0.58 }; });
    Object.keys(runs).forEach(function (i) { var p = runs[i].path; p.forEach(function (n, k) { count[n] = (count[n] || 0) + 1; if (sel && k && (n === sel.name || p[k - 1] === sel.name)) hot[p[k - 1] + ">" + n] = 1; }); });
    Object.keys(D.workflow.connections).forEach(function (src) {
      D.workflow.connections[src].main.forEach(function (out) { out.forEach(function (t) {
        var a = pos[src], b = pos[t.node], x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, d = Math.max(16, Math.abs(x2 - x1) / 2), cls = "edge" + (hot[src + ">" + t.node] ? " hot" : "");
        edges += Math.abs(a.x - b.x) < 20 ? '<path class="' + cls + '" d="M' + (a.x + W / 2) + "," + (a.y + H) + " L" + (b.x + W / 2) + "," + b.y + '"/>'
          : '<path class="' + cls + '" d="M' + x1 + "," + y1 + " C" + (x1 + d) + "," + y1 + " " + (x2 - d) + "," + y2 + " " + x2 + "," + y2 + '"/>'; }); });
    });
    nodes.forEach(function (n) {
      var p = pos[n.name], a = "", b = ""; w = Math.max(w, p.x + W + 8); h = Math.max(h, p.y + H + 8); top = Math.min(top, p.y - 20);
      n.name.split(" ").forEach(function (x) { if (!b && (a + " " + x).trim().length <= 17) a = (a + " " + x).trim(); else b = (b + " " + x).trim(); });
      boxes += '<a href="#node/' + slug(n.name) + '" aria-label="' + A.esc(n.name) + ", " + A.n(count[n.name] || 0, "email") + '"><g class="nd' + (sel === n ? " sel" : "") + (count[n.name] ? "" : " idle") + '" data-at="' + p.x + '" transform="translate(' + p.x + "," + p.y + ')"><rect width="' + W + '" height="' + H + '" rx="2"/><text x="8" y="' + (b ? 18 : 27) + '">' + A.esc(a) + "</text>" + (b ? '<text x="8" y="34">' + A.esc(b) + "</text>" : "") + '<text class="cnt" x="' + (W - 2) + '" y="-5" text-anchor="end">' + (count[n.name] || 0) + "</text></g></a>";
    });
    return '<div class="scroll canvas" tabindex="0" role="region" aria-label="Workflow"><svg viewBox="0 ' + top + " " + w + " " + (h - top) + '" width="' + w + '" height="' + (h - top) + '">' + edges + boxes + "</svg></div>";
  }
  function inbox(node, A) {
    var sel = D.workflow.nodes.filter(function (n) { return slug(n.name) === node; })[0], runs = A.paths();
    var items = sel ? Object.keys(runs).filter(function (i) { return runs[i].path.indexOf(sel.name) >= 0; }) : [];
    return "<h1>Shared inbox</h1>" + canvas(sel, A) + (sel ? "<h2>" + A.esc(sel.name) + '</h2><p class="meta">' + (KIND[sel.type] || sel.type) + (sel.retry ? ", tries " + sel.retry + " times" : "") + "</p>" +
      A.table(items.map(function (i) { return { Email: { html: '<a href="#mail/' + i + '">' + A.esc(runs[i].msg.subject) + "</a>" }, From: runs[i].msg.sender, "Ended as": A.places[runs[i].route] }; })) : '<p class="hint">The numbers count the ' + Object.keys(runs).length + " sample emails that went through each step. Pick a step to see them.</p>");
  }
  function library(f, A) {
    var kids = {}, order = [], json = JSON.stringify(f[fmt], null, 1), runs = D.day.runs.filter(function (r) { return r.flow === f.id; }).length, bad = f.checks.filter(function (c) { return !c.ok; }).length;
    f.steps.forEach(function (s, i) { var p = s.after || (i ? f.steps[i - 1].id : null); (kids[p] = kids[p] || []).push(s); });
    (function walk(p, d) { (kids[p] || []).forEach(function (s) { order.push([s, d]); walk(s.id, d + (s.app === "branch" ? 1 : 0)); }); })(null, 0);
    return '<div class="caseh"><h1>' + A.esc(f.name) + '</h1><div class="acts"><label><span class="sr">Tool</span><select id="fmt" data-k="fmt">' + [["n8n", "n8n workflow"], ["make", "Make blueprint"], ["zapier", "Zapier steps"]].map(function (x) { return '<option value="' + x[0] + '"' + (fmt === x[0] ? " selected" : "") + ">" + x[1] + "</option>"; }).join("") + "</select></label>" + A.btn("Download", "wf-download", { main: 1, id: f.id }) + "</div></div>" +
      '<ol class="steps">' + order.map(function (x) { var s = x[0]; return '<li class="d' + Math.min(x[1], 3) + '"><span>' + A.esc(APP[s.app] || s.app) + "</span><b>" + A.esc(s.label) + "</b>" + (s.path ? "<small>if " + s.path.map(A.esc).join(" or ") + "</small>" : "") + "</li>"; }).join("") + "</ol>" +
      '<p class="meta">' + (bad ? '<span class="late">' + bad + " export checks fail</span>" : "Export checks pass") + (runs ? ', <a href="#runs/runs">' + A.n(runs, "sample run") + "</a>" : "") + '</p><details class="file"><summary>File</summary><pre>' + A.esc(json.length > 9000 ? json.slice(0, 9000) + "\n…" : json) + "</pre></details>";
  }
  root.Workflows = {
    slug: slug,
    page: function (arg, A) {
      var lib = arg[0] === "library", f = lib && (LIB.filter(function (x) { return x.id === arg[1]; })[0] || LIB[0]);
      return '<div class="page wide"><nav class="tabs" aria-label="Workflows"><a href="#workflow"' + (lib ? "" : ' class="on" aria-current="page"') + ">Shared inbox</a>" + LIB.map(function (x) { return '<a href="#library/' + x.id + '"' + (x === f ? ' class="on" aria-current="page"' : "") + ">" + (SHORT[x.id] || A.esc(x.name)) + "</a>"; }).join("") + "</nav>" + (lib ? library(f, A) : inbox(arg[1], A)) + "</div>";
    },
    setFormat: function (v) { fmt = v; },
    act: {
      "wf-download": function (id) {
        var f = LIB.filter(function (x) { return x.id === id; })[0], a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify(f[fmt], null, 1)], { type: "application/json" })); a.download = id + "." + fmt + ".json"; a.click();
      },
    },
  };
})(window);
