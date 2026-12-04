/* The workflow library and the run API, in the demo.
   #library/<flow>   each workflow as steps, its n8n, Make and Zapier exports and the checks they pass
   #runs/<tab>       a recorded morning of the run API: runs from all three tools, the error queue,
                     integrations, audit log, roles, settings and logs
   The data is built from workflow/library.py and a real run of harness/service.py. */
(function (root) {
  "use strict";
  function make(D, A) {
    var LIB = D.library, SV = D.runs, esc = A.esc;
    var KEY = "mailroom-runs-v1", L = (function () { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } })();
    L.jobs = L.jobs || {}; L.audit = L.audit || []; L.settings = L.settings || {};
    function save() { try { localStorage.setItem(KEY, JSON.stringify(L)); } catch (e) { } }
    var ROLE = { lead: "Operator", agent: "Viewer" };
    function role() { return ROLE[A.user().role] || "Viewer"; }
    function can(perm) { return (SV.perms[perm] || []).indexOf(role()) >= 0; }
    var APP = { webhook: "Webhook", schedule: "Schedule", gmail: "Gmail", shopify: "Shopify", rules: "Run API rules", claude: "Claude", hubspot: "HubSpot",
      sheets: "Google Sheets", quickbooks: "QuickBooks", slack: "Slack", branch: "Route", respond: "Respond" };
    var EXT = { claude: 1, hubspot: 1, sheets: 1, quickbooks: 1, slack: 1, rules: 1 };
    var TOOL = { n8n: "#ea4b71", make: "#6d00cc", zapier: "#ff4f00", api: "#0f5257" };

    function steps(f) {
      var kids = {}, order = [];
      f.steps.forEach(function (s, i) { var p = s.after || (i ? f.steps[i - 1].id : null); (kids[p] = kids[p] || []).push(s); });
      function walk(id, depth) { (kids[id] || []).forEach(function (s) { order.push([s, depth]); walk(s.id, depth + (s.app === "branch" ? 1 : 0)); }); }
      walk(null, 0);
      return order.map(function (x) {
        var s = x[0];
        return '<div class="lstep" style="margin-left:' + x[1] * 28 + 'px"><span class="lapp a-' + s.app + '">' + esc(APP[s.app]) + '</span><b>' + esc(s.label) + '</b><code>' + esc(s.op) + "</code>" +
          (s.path ? '<span class="lpath">when ' + s.path.map(esc).join(" or ") + "</span>" : "") + (s.paths ? '<span class="lpath">' + s.paths.map(esc).join(" · ") + "</span>" : "") +
          (EXT[s.app] ? '<span class="lretry">retries 3× · errors → queue</span>' : "") + "</div>";
      }).join("");
    }

    function library(arg) {
      var cur = LIB.filter(function (f) { return f.id === arg; })[0] || LIB[0], fmt = L.fmt || "n8n";
      var cats = {};
      LIB.forEach(function (f) { (cats[f.category] = cats[f.category] || []).push(f); });
      var side = '<a class="lrow" href="#workflow"><b>Shared inbox agent</b><span>Operations · the main workflow in this demo</span></a>' +
        Object.keys(cats).map(function (c) { return "<h4>" + esc(c) + "</h4>" + cats[c].map(function (f) { return '<a class="lrow ' + (f === cur ? "on" : "") + '" href="#library/' + f.id + '"><b>' + esc(f.name) + "</b><span>" + f.steps.length + " steps · n8n, Make, Zapier</span></a>"; }).join(""); }).join("");
      var runs = SV.runs.filter(function (r) { return r.flow === cur.id; });
      var json = JSON.stringify(cur[fmt], null, 1);
      return '<div class="libwrap"><aside class="libside"><h3>Workflow library</h3><p class="small mute">Written once as a spec, exported to each tool. The deciding steps call one set of rules through the run API.</p>' + side + "</aside>" +
        '<section class="page libmain"><span class="tag t-done">' + esc(cur.category) + "</span><h2>" + esc(cur.name) + '</h2><p class="lede">' + esc(cur.summary) + "</p>" +
        '<div class="libcols"><div><h3 class="sh">Steps</h3>' + steps(cur) +
        '<h3 class="sh">Checks on every export</h3>' + cur.checks.map(function (c) { return '<div class="lcheck ' + (c.ok ? "ok" : "bad") + '"><b>' + (c.ok ? "✓" : "✗") + " " + esc(c.id.replace(/_/g, " ")) + "</b> " + esc(c.detail) + "</div>"; }).join("") +
        '<h3 class="sh">This morning\'s runs</h3>' + (runs.map(function (r) { return '<a class="lrun" href="#runs/runs"><span class="via" style="background:' + TOOL[r.via] + '">' + esc(r.via) + "</span> <code>" + esc(r.id) + "</code> → <b>" + esc(r.route) + "</b></a>"; }).join("") || '<p class="small mute">None.</p>') +
        '</div><div><div class="fmt">' + ["n8n", "make", "zapier"].map(function (k) { return '<button class="btn ' + (fmt === k ? "go" : "") + '" data-fmt="' + k + '">' + { n8n: "n8n workflow", make: "Make blueprint", zapier: "Zapier steps" }[k] + "</button>"; }).join("") +
        '<button class="btn" data-dl="' + cur.id + '">Download</button></div><p class="small mute">' + { n8n: "Import in n8n: Workflows → Import from file. Credentials are referenced by name; set RUN_API_URL in the environment.", make: "Import in Make: Scenarios → Import blueprint. Each outside module has a Break error handler that retries 3 times.", zapier: "Zapier has no import format: build these steps; the Webhooks by Zapier step calls the same rules." }[fmt] +
        '</p><pre class="json">' + esc(json.length > 9000 ? json.slice(0, 9000) + "\n…" : json) + "</pre></div></div></section></div>";
    }

    function runs(arg) {
      var sub = arg || "runs", tabs = [["runs", "Runs"], ["errors", "Error queue"], ["integrations", "Integrations"], ["audit", "Audit log"], ["roles", "Roles"], ["settings", "Settings"], ["logs", "Logs"]];
      var jobs = SV.jobs.map(function (j) { return Object.assign({}, j, { status: L.jobs[j.id] || j.status }); });
      var dup = SV.audit.filter(function (e) { return e.action === "run.duplicate"; }).length, rec = jobs.filter(function (j) { return j.attempts > 1; }).length + SV.audit.filter(function (e) { return e.action === "job.retry"; }).length;
      var figs = '<div class="figs"><div><b>' + SV.runs.length + "</b>runs from n8n, Make and Zapier</div><div><b>" + dup + "</b>duplicate webhooks absorbed</div><div><b>" + rec + '</b>recovered: a rate limit, an expired token</div><div><b class="okc">' + (SV.audit_ok.ok ? "Intact" : "Broken") + "</b>audit chain, verified</div></div>";
      var b = "";
      if (sub === "runs") {
        b = '<p class="lede">Each run is keyed by what the trigger is about: the lead\'s email, the invoice number, the Shopify order id. A webhook delivered twice runs once, and every outside call is idempotent on the run and step, so a retry never creates a second contact, bill or row.</p><table class="t"><thead><tr><th>Via</th><th>Run</th><th>Workflow</th><th>Route</th><th>Status</th><th>What the rules found</th><th>Steps done</th></tr></thead><tbody>' +
          SV.runs.map(function (r) { var bad = r.checks.filter(function (c) { return !c.ok; }); return '<tr><td><span class="via" style="background:' + TOOL[r.via] + '">' + esc(r.via) + "</span></td><td><code>" + esc(r.id) + "</code></td><td>" + esc(r.flow) + "</td><td><b>" + esc(r.route) + '</b></td><td><span class="tag ' + (r.status === "done" ? "t-draft" : r.status === "reject" || r.status === "hold" ? "t-error" : "t-review") + '">' + esc(r.status) + '</span></td><td class="small">' + (bad.length ? bad.map(function (c) { return esc(c.detail); }).join("<br>") : '<span class="mute">all checks pass</span>') + (r.data.score_reasons ? '<br><span class="mute">score ' + r.data.score + (r.data.score_reasons.length ? ": " + r.data.score_reasons.map(esc).join(", ") : " (free email, outside target markets)") + "</span>" : "") + '</td><td class="small">' + r.steps.map(function (s) { return esc(s.step) + (s.ref ? " <code>" + esc(s.ref) + "</code>" : ""); }).join("<br>") + "</td></tr>"; }).join("") + "</tbody></table>";
      } else if (sub === "errors") {
        var hist = SV.audit.filter(function (e) { return /job\.(retry|drop)|run\.failed|job\.dead/.test(e.action) || e.action === "denied"; });
        var dead = jobs.filter(function (j) { return j.status === "dead"; });
        b = '<p class="lede">A run that fails four times, or hits an error retrying can\'t fix, lands here instead of disappearing. This morning QuickBooks refused two bills with an expired token. Mia (viewer) couldn\'t retry them; Tom reconnected QuickBooks and retried, and both bills were created once.</p>' +
          (dead.length ? dead.map(function (j) { return '<div class="sec box"><b>Job ' + j.id + " · " + esc(j.payload.run) + "</b><p>" + esc(j.last_error) + "</p>" + (can("errors.manage") ? '<button class="btn go" data-jact="retry:' + j.id + '">Retry</button> <button class="btn" data-jact="drop:' + j.id + '">Drop</button>' : '<span class="small mute">Only the operator retries or drops.</span>') + "</div>"; }).join("") : '<div class="sec box"><b>The queue is empty.</b> Everything that failed this morning was recovered.</div>') +
          '<h3 class="sh">What happened</h3><table class="t"><thead><tr><th>Who</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead><tbody>' + L.audit.concat(hist).map(function (e) { return "<tr><td>" + esc((SV.users[e.actor] || { name: e.actor }).name) + "</td><td><code>" + esc(e.action) + "</code></td><td><code>" + esc(e.target) + '</code></td><td class="small">' + esc(typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail)) + "</td></tr>"; }).join("") + "</tbody></table>";
      } else if (sub === "integrations") {
        b = '<p class="lede">Each integration sits behind an adapter: mocks that record every call in the demo, the live client when its credentials are in the environment and <code>PRODUCT_LIVE=1</code>.</p><div class="cards">' + SV.integrations.map(function (a) { return '<div class="sec box"><b>' + esc(a.name) + '</b> <span class="tag t-done">mock</span><p class="small">' + a.calls + ' calls this morning</p><p class="small mute">Live needs: ' + a.needs.map(function (n) { return "<code>" + esc(n) + "</code>"; }).join(" ") + "</p></div>"; }).join("") + "</div>";
      } else if (sub === "audit") {
        b = '<p class="lede">Append-only; each entry holds the hash of the one before, so editing history breaks the chain. ' + (SV.audit_ok.ok ? "<b>Verified intact.</b> " : "") + "Tamper drill on a copy: editing entry " + SV.tamper.edited + " is caught at entry " + SV.tamper.broken_at + '.</p><table class="t"><thead><tr><th>#</th><th>Who</th><th>Role</th><th>Action</th><th>Target</th><th>Detail</th><th>Hash</th></tr></thead><tbody>' +
          L.audit.concat(SV.audit).slice(0, 150).map(function (e) { return "<tr><td>" + (e.local ? "now" : e.seq) + "</td><td>" + esc((SV.users[e.actor] || { name: e.actor }).name) + '</td><td class="small">' + esc(e.role || "") + "</td><td><code>" + esc(e.action) + "</code></td><td><code>" + esc(e.target) + '</code></td><td class="small">' + esc(typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail || {}).slice(0, 90)) + '</td><td><code class="mute">' + (e.hash ? e.hash.slice(0, 10) : "local") + "</code></td></tr>"; }).join("") + "</tbody></table>";
      } else if (sub === "roles") {
        var m = SV.roles;
        b = '<p class="lede">The automation tools call the API as service accounts that may only start runs. People get roles; the API checks them on every request.</p><table class="t"><thead><tr><th>Action</th>' + m.roles.map(function (r) { return "<th>" + esc(r) + "</th>"; }).join("") + "</tr></thead><tbody>" + Object.keys(m.actions).map(function (a) { return "<tr><td><code>" + esc(a) + "</code></td>" + m.actions[a].map(function (x) { return "<td>" + (x ? "✓" : '<span class="mute">–</span>') + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table>" +
          '<h3 class="sh">Accounts</h3><p class="small">' + Object.keys(SV.users).map(function (k) { return esc(SV.users[k].name) + " · " + esc(SV.users[k].role); }).join("<br>") + "</p>";
      } else if (sub === "settings") {
        var st = Object.assign({}, SV.settings, L.settings), ed = role() === "Operator";
        b = '<p class="lede">Stored in the database and audited on change. In the demo the operations lead edits them; in the service, channels belong to the builder and credentials to the operator.</p>' +
          ["sales_channel", "ap_channel", "purchasing_channel", "error_alerts"].map(function (k) { return '<div class="setrow"><b>' + esc(k.replace(/_/g, " ")) + '</b><input data-rset="' + k + '" value="' + esc(st[k]) + '" ' + (ed ? "" : "disabled") + "></div>"; }).join("") +
          '<div class="setrow"><b>max attempts before the error queue</b><input type="number" data-rset="max_attempts" value="' + st.max_attempts + '" ' + (ed ? "" : "disabled") + "></div>";
      } else {
        b = '<p class="lede">Structured logs, one JSON object per line.</p><pre class="json">' + SV.logs.map(function (l) { return esc(JSON.stringify(l)); }).join("\n") + "</pre>";
      }
      return '<div class="page">' + '<h2>Run API</h2><p class="lede">n8n, Make and Zapier call it to validate, or hand it the whole run. A recorded morning of the real service.</p>' + figs + '<div class="rtabs">' + tabs.map(function (t) { return '<a href="#runs/' + t[0] + '" class="' + (sub === t[0] ? "on" : "") + '">' + t[1] + "</a>"; }).join("") + "</div>" + b + "</div>";
    }

    document.addEventListener("click", function (e) {
      var t = e.target.closest && e.target.closest("[data-fmt],[data-dl],[data-jact]");
      if (!t) return;
      if (t.dataset.fmt) { L.fmt = t.dataset.fmt; save(); A.render(); }
      if (t.dataset.dl) {
        var f = LIB.filter(function (x) { return x.id === t.dataset.dl; })[0], fmt = L.fmt || "n8n";
        var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(f[fmt], null, 1)], { type: "application/json" }));
        a.download = f.id + "." + fmt + ".json"; a.click();
      }
      if (t.dataset.jact) { var p = t.dataset.jact.split(":"); L.jobs[p[1]] = p[0] === "retry" ? "done" : "dropped"; L.audit.unshift({ actor: A.user().key, role: role(), action: "job." + p[0], target: "job:" + p[1], detail: "", local: true }); save(); A.toast(p[0] === "retry" ? "Retried." : "Dropped."); A.render(); }
    });
    document.addEventListener("change", function (e) {
      var t = e.target; if (!t.dataset || !t.dataset.rset) return;
      var v = t.type === "number" ? +t.value : t.value;
      L.audit.unshift({ actor: A.user().key, role: role(), action: "settings.changed", target: t.dataset.rset, detail: JSON.stringify(SV.settings[t.dataset.rset]) + " → " + JSON.stringify(v), local: true });
      L.settings[t.dataset.rset] = v; save(); A.toast("Saved and audited."); A.render();
    });
    return { library: library, runs: runs };
  }
  root.MailroomLibrary = { make: make };
})(this);
