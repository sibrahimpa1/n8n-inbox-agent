/* What the operations lead or the builder looks at now and then. */
(function (root) {
  "use strict";
  var D = root.MAILROOM, SV = D.day, K = root.Desk, S = K.S, jobs = {}, diff = null;
  var TABS = [["settings", "Settings"], ["errors", "Error queue"], ["runs", "Runs"], ["alerts", "Alerts"], ["audit", "Audit log"], ["people", "People and keys"], ["connections", "Connections"], ["checks", "Checks"], ["logs", "Logs"]];
  function csv(rows) {
    if (!rows.length) return "";
    var k = Object.keys(rows[0]);
    return [k.join(",")].concat(rows.map(function (r) { return k.map(function (c) { var v = String(r[c] == null ? "" : r[c]); if (/^\s*[=+\-@]/.test(v)) v = "'" + v; return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(","); })).join("\n");
  }
  function who(u) { return u === "system" ? "Mailroom" : K.person(u); }
  function show(d) { return typeof d === "string" ? d : Object.keys(d || {}).filter(function (k) { return d[k] != null && d[k] !== "" && !(typeof d[k] === "object" && !Object.keys(d[k]).length); }).map(function (k) { return k.replace(/_/g, " ") + " " + (typeof d[k] === "object" ? JSON.stringify(d[k]).replace(/[{}"[\]]/g, "") : d[k]); }).join(", "); }
  function audit() { return S.log.concat(SV.audit); }
  function at(e) { return new Date(e.at * 1000).toISOString(); }

  function two(id, subject, sub, A) { return { html: '<a class="two" href="#mail/' + id + '"><b>' + A.esc(subject) + "</b>" + (sub ? '<span class="sub">' + A.esc(sub) + "</span>" : "") + "</a>" }; }
  function person(u, A) { return { html: '<span class="per">' + (u === "system" ? '<span class="tile sm">' + A.ico("bot") + "</span>" : A.avatar(who(u), "sm")) + A.esc(who(u)) + "</span>" }; }

  var V = {
    settings: function (A) {
      var s = S.settings, off = K.isLead() ? "" : " disabled";
      return '<div class="grid g2">' + A.card("scale", "Decisions", '<div class="form"><label><span>Ask a person when the model is less sure than</span><span class="unit"><input class="field" type="number" min="50" max="99" data-set="confidence_threshold" data-k="s1" value="' + Math.round(s.confidence_threshold * 100) + '"' + off + "> %</span></label>" +
        '<label><span>The lead approves above</span><span class="unit"><input class="field" type="number" min="0" step="50" data-set="lead_approval_over" data-k="s2" value="' + s.lead_approval_over + '"' + off + "> EUR</span></label>" +
        '<label class="switch"><input type="checkbox" role="switch" data-set="archive_newsletters" data-k="s3"' + (s.archive_newsletters ? " checked" : "") + off + "><i></i>Archive newsletters</label>" + (off ? '<p class="hint">Only the operations lead changes these.</p>' : "") + "</div>" +
        '<div aria-live="polite">' + (diff ? '<p class="note' + (diff.length ? "" : " good") + ' mx">' + A.ico(diff.length ? "triangle-alert" : "check") + "<span>" + (diff.length ? A.n(diff.length, "sample email") + " would have gone elsewhere" : "No sample email would have gone elsewhere") + "</span></p>" + (diff.length ? A.table(diff.map(function (x) { return { Email: two(x.id, x.subject, "", A), Before: { html: A.badge(A.places[x.was]) }, After: { html: A.badge(A.places[x.now], "accent") } }; })) : "") : "") + "</div>") +
        A.card("settings", "Service", '<dl class="kv">' + Object.keys(SV.settings).filter(function (k) { return !(k in s); }).map(function (k) { var l = SV.limits[k]; return "<div><dt>" + A.esc(A.up(k.replace(/_/g, " "))) + (l ? "<small>" + l[0] + " to " + l[1] + "</small>" : "") + "</dt><dd>" + A.esc(SV.settings[k] === true ? "Yes" : SV.settings[k] === false ? "No" : SV.settings[k]) + "</dd></div>"; }).join("") + "</dl>") + "</div>";
    },
    errors: function (A) {
      var dead = SV.jobs.filter(function (j) { return j.status === "dead" && !jobs[j.id]; }), past = audit().filter(function (e) { return /^job\.(retry|drop|dead)$/.test(e.action); });
      return A.card("circle-x", "Error queue", dead.length ? '<div class="list">' + dead.map(function (j) { return "<div><b>" + A.esc(j.last_error) + "</b>" + A.btn("Retry", "job-retry", { id: j.id, off: !K.isLead(), sm: 1, main: 1 }) + A.btn("Drop", "job-drop", { id: j.id, off: !K.isLead(), sm: 1 }) + "</div>"; }).join("") + "</div>" : A.empty("Empty", "Every step that failed went through on a later try."), '<span class="muted">' + dead.length + "</span>") +
        A.card("clock", "Before", A.table(past.map(function (e) { return { What: { html: A.badge({ "job.retry": "Tried again", "job.drop": "Dropped", "job.dead": "Gave up" }[e.action], { "job.retry": "good", "job.dead": "bad" }[e.action]) }, Detail: show(e.detail) || e.target, Who: person(e.actor, A), When: A.when(at(e)) }; })));
    },
    runs: function (A) {
      return A.card("activity", "Runs", A.table(SV.runs.map(function (r) {
        var bad = r.checks.filter(function (c) { return !c.ok; }).map(function (c) { return c.detail; });
        return { Run: { html: "<b>" + A.esc(r.id.split(":").slice(1).join(":") || r.id) + '</b><span class="sub">' + A.esc((D.library.filter(function (f) { return f.id === r.flow; })[0] || { name: r.flow }).name) + "</span>" }, From: r.via, Result: { html: A.badge(A.up(r.route.replace(/_/g, " ")), bad.length ? "warn" : "good") }, "What the rules found": bad.join("; ") || "All fine", Steps: { html: '<span class="sub">' + A.esc(r.steps.map(function (s) { return s.step; }).join(", ")) + "</span>" } }; })), '<span class="muted">' + SV.runs.length + "</span>");
    },
    alerts: function (A) {
      var c = SV.cluster_alerts[0];
      return (c ? A.card("triangle-alert", A.up(c.label.replace("-", " ")) + " complaints", A.table(c.mail.map(function (m) { return { Email: two(m.mail, m.subject, "", A), Order: m.po, Carrier: m.carrier }; })), A.badge(c.count + " in " + c.hours + " hours" + (c.carrier ? ", " + c.carrier_count + " with " + c.carrier : ""), "bad")) : "") +
        A.card("bell", "Slack", '<ul class="feed">' + SV.slack.map(function (m) { return "<li>" + A.badge(m.channel, "accent") + "<p>" + A.esc(m.text) + "</p></li>"; }).join("") + "</ul>");
    },
    audit: function (A) {
      return A.card("scroll-text", "Audit log", A.table(audit().slice(0, 150).map(function (e) { return { Action: { html: "<b>" + A.esc(A.up(e.action.replace(/[._]/g, " "))) + '</b><span class="sub">' + A.esc(String(e.target || "").replace(/^\w+:/, "")) + "</span>" }, Who: person(e.actor, A), Detail: { html: '<span class="wide">' + A.esc(show(e.detail).slice(0, 140)) + "</span>" }, When: { html: '<span class="nowrap">' + A.when(at(e)) + "</span>" } }; })),
        (SV.audit_ok.ok ? A.badge("Chain verified", "good", "shield-check") : A.badge("Broken at entry " + SV.audit_ok.broken_at, "bad")) + ["mail", "replies", "audit"].map(function (w) { return A.btn(A.up(w), "csv", { id: w, sm: 1, icon: "download" }); }).join(""));
    },
    people: function (A) {
      var m = SV.roles;
      return '<div class="grid g2">' + A.card("users-round", "People", '<div class="list">' + Object.keys(SV.users).map(function (u) { return "<div>" + A.avatar(SV.users[u].name) + "<b>" + A.esc(SV.users[u].name) + "</b>" + A.badge(SV.users[u].role, SV.users[u].role === "Operator" ? "accent" : "") + "</div>"; }).join("") + "</div>") + A.card("key-round", "API keys", A.table(SV.keys.map(function (k) { return { Key: { html: "<b>" + A.esc(k.prefix) + '…</b><span class="sub">' + A.esc(k.label) + "</span>" }, "Acts as": who(k.user_id) }; }))) + "</div>" +
        A.card("lock", "What each role may do", A.table(Object.keys(m.actions).map(function (a) { var r = { Action: { html: "<b>" + A.esc(A.up(a.replace(/[._]/g, " "))) + "</b>" } }; m.roles.forEach(function (x, i) { r[x] = { html: m.actions[a][i] ? '<span class="yes">' + A.ico("check") + '<span class="sr">Yes</span></span>' : "" }; }); return r; })));
    },
    connections: function (A) {
      var ok = function (t, good) { return { html: A.badge(t, good ? "good" : "warn") }; };
      return A.card("plug", "Connections", A.table(SV.integrations.map(function (a) { return { Name: { html: "<b>" + A.esc(a.name) + "</b>" }, Mode: { html: A.badge("Stand-in") }, "Needs to go live": a.needs.join(", "), Calls: a.calls }; }))) + '<div class="grid g2">' + A.card("send", "Outgoing webhooks", A.table(SV.deliveries.map(function (d) { return { Event: { html: "<b>" + A.esc(d.event) + '</b><span class="sub">' + A.esc(d.url) + "</span>" }, Result: ok(d.ok ? "Delivered, signed" : A.up(d.error + ", tried again"), d.ok) }; }))) +
        A.card("webhook", "Incoming webhooks", A.table(SV.webhook_log.map(function (w) { return { Event: { html: "<b>" + A.esc(w.event_id || "None") + "</b>" + (w.reason || w.outcome === "duplicate" ? '<span class="sub">' + A.esc(A.up(w.reason || "sent twice, handled once")) + "</span>" : "") }, Outcome: ok(A.up(w.outcome), w.outcome === "accepted") }; }))) + "</div>";
    },
    checks: function (A) {
      var e = D.evals, s = e.service, r = 52, len = 2 * Math.PI * r, share = e.passed / e.total;
      return '<div class="grid checks"><section class="card ring"><svg viewBox="0 0 130 130" role="img" aria-label="' + e.passed + " of " + e.total + '"><defs><linearGradient id="gr"><stop class="s1"/><stop offset="1" class="s2"/></linearGradient></defs><circle class="bg" cx="65" cy="65" r="' + r + '"/><circle class="fg" cx="65" cy="65" r="' + r + '" stroke-dasharray="' + share * len + " " + len + '" transform="rotate(-90 65 65)"/><text x="65" y="72">' + e.passed + " / " + e.total + '</text></svg><p>Emails that went where they should</p></section><div class="grid g3">' +
        [["Same in service and n8n", s.parity_passed + " / " + s.parity_total, 1], ["Unsafe drafts replaced", e.drafts_rejected.length, 1], ["Sent without approval", e.sent + s.sent_without_approval], ["Replies sent twice", s.sent_twice], ["Card or bank numbers at the model", e.secrets_reaching_model], ["Spoofs or bank changes accepted", s.unsafe_accepted]].map(function (x) { return A.kpi(x[0], x[1], x[2] || !x[1] ? "good" : "bad"); }).join("") + "</div></div>" +
        '<p class="hint">The answers are sample text, so this checks the code around the model, not a model.</p><div id="service-eval">' + A.card("list-checks", "Email by email", A.table(e.cases.map(function (c) { return { Email: two(c.id, c.subject, c.why, A), Expected: A.places[c.want], Got: A.places[c.got], Result: { html: c.pass ? A.badge("Pass", "good", "check") : A.badge("Fail", "bad", "x") } }; }))) + "</div>";
    },
    logs: function (A) { return A.card("code", "Logs", '<pre class="logs" tabindex="0">' + SV.logs.map(function (l) { return A.esc(JSON.stringify(l)); }).join("\n") + "</pre>"); },
  };
  function save(name, text) { var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" })); a.download = name; a.click(); }
  root.Admin = {
    page: function (arg, A) {
      var tab = Object.prototype.hasOwnProperty.call(V, arg) ? arg : "settings";
      return A.head(TABS.filter(function (t) { return t[0] === tab; })[0][1]) + A.seg(TABS.map(function (t) { return [t[1], "#admin/" + t[0], t[0] === tab]; }), "Admin") + V[tab](A);
    },
    act: {
      "job-retry": function (id, A) { jobs[id] = 1; K.note("job.retry", "job:" + id); A.render(); }, "job-drop": function (id, A) { jobs[id] = 1; K.note("job.drop", "job:" + id); A.render(); },
      csv: function (what) {
        save(what + ".csv", csv(what === "audit" ? audit().map(function (e) { return { at: at(e), actor: e.actor, action: e.action, target: e.target, detail: show(e.detail) }; })
          : K.mails().filter(function (m) { return what === "mail" || m.draft; }).map(function (m) { return what === "mail" ? { mail: m.id, received: m.received, from: m.from, subject: m.subject, route: m.route, status: m.status, issues: m.issues.join("; ") } : { mail: m.id, to: m.draft.to, state: m.draft.state, written_by: m.draft.by, approver: m.draft.approver }; })));
      },
    },
    change: function (t) {
      var k = t.dataset && t.dataset.set;
      if (!k || !K.isLead()) return false;
      var v = t.type === "checkbox" ? t.checked : Number(t.value), before = Object.assign({}, S.settings);
      if (k === "confidence_threshold") v = Math.min(99, Math.max(50, v || 50)) / 100;
      if (k === "lead_approval_over") v = Math.min(100000, Math.max(0, v || 0));
      K.setSetting(k, v);
      diff = K.compare({ settings: before }, { settings: Object.assign({}, S.settings) });
      return true;
    },
  };
})(window);
