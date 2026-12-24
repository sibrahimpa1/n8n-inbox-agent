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
  function mail(id, subject, A) { return { html: '<a href="#mail/' + id + '">' + A.esc(subject) + "</a>" }; }

  var V = {
    settings: function (A) {
      var s = S.settings, off = K.isLead() ? "" : " disabled";
      return "<h1>Settings</h1>" + (off ? '<p class="hint">Only the operations lead changes these.</p>' : "") + '<div class="form"><label>Ask a person when the model is less sure than<span class="unit"><input type="number" min="50" max="99" data-set="confidence_threshold" data-k="s1" value="' + Math.round(s.confidence_threshold * 100) + '"' + off + "> %</span></label>" +
        '<label>The lead approves above<span class="unit"><input type="number" min="0" step="50" data-set="lead_approval_over" data-k="s2" value="' + s.lead_approval_over + '"' + off + "> EUR</span></label>" +
        '<label class="tick"><input type="checkbox" data-set="archive_newsletters" data-k="s3"' + (s.archive_newsletters ? " checked" : "") + off + "> Archive newsletters</label></div>" +
        '<div aria-live="polite">' + (diff ? "<h2>" + (diff.length ? A.n(diff.length, "sample email") + " would have gone elsewhere" : "No sample email would have gone elsewhere") + "</h2>" + (diff.length ? A.table(diff.map(function (x) { return { Email: mail(x.id, x.subject, A), Before: A.places[x.was], After: A.places[x.now] }; })) : "") : "") + "</div>" +
        "<h2>Service</h2>" + A.table(Object.keys(SV.settings).filter(function (k) { return !(k in s); }).map(function (k) { var l = SV.limits[k]; return { Setting: k.replace(/_/g, " "), Value: String(SV.settings[k]), Allowed: l ? l[0] + " to " + l[1] : "" }; }));
    },
    errors: function (A) {
      var dead = SV.jobs.filter(function (j) { return j.status === "dead" && !jobs[j.id]; }), past = audit().filter(function (e) { return /^job\.(retry|drop|dead)$/.test(e.action); });
      return "<h1>Error queue</h1>" + (dead.length ? dead.map(function (j) { return '<div class="item"><b>' + A.esc(j.last_error) + "</b>" + A.btn("Retry", "job-retry", { id: j.id, off: !K.isLead() }) + A.btn("Drop", "job-drop", { id: j.id, off: !K.isLead() }) + "</div>"; }).join("") : "<p>Empty. Every step that failed went through on a later try.</p>") +
        "<h2>Before</h2>" + A.table(past.map(function (e) { return { When: A.when(at(e)), Who: who(e.actor), What: { "job.retry": "Tried again", "job.drop": "Dropped", "job.dead": "Gave up" }[e.action], Detail: show(e.detail) || e.target }; }));
    },
    runs: function (A) {
      return "<h1>Runs</h1>" + A.table(SV.runs.map(function (r) {
        var bad = r.checks.filter(function (c) { return !c.ok; }).map(function (c) { return c.detail; });
        return { From: r.via, Workflow: (D.library.filter(function (f) { return f.id === r.flow; })[0] || { name: r.flow }).name, Run: r.id.split(":").slice(1).join(":") || r.id, Result: r.route.replace(/_/g, " "), "What the rules found": bad.join("; ") || "All fine", Steps: r.steps.map(function (s) { return s.step; }).join(", ") }; }));
    },
    alerts: function (A) {
      var c = SV.cluster_alerts[0];
      return "<h1>Alerts</h1>" + (c ? "<h2>" + c.count + " " + A.esc(c.label.replace("-", " ")) + " complaints in " + c.hours + " hours" + (c.carrier ? ", " + c.carrier_count + " with " + A.esc(c.carrier) : "") + "</h2>" + A.table(c.mail.map(function (m) { return { Email: mail(m.mail, m.subject, A), Order: m.po, Carrier: m.carrier }; })) : "") +
        "<h2>Slack</h2>" + A.table(SV.slack.map(function (m) { return { Channel: m.channel, Message: m.text }; }));
    },
    audit: function (A) {
      return '<div class="caseh"><div><h1>Audit log</h1><p class="meta">' + (SV.audit_ok.ok ? "Chain verified, no entry was changed afterwards" : '<span class="late">Broken at entry ' + SV.audit_ok.broken_at + "</span>") + '</p></div><div class="acts">' + ["mail", "replies", "audit"].map(function (w) { return A.btn("Export " + w, "csv", { id: w }); }).join("") + "</div></div>" +
        A.table(audit().slice(0, 150).map(function (e) { return { When: A.when(at(e)), Who: who(e.actor), Action: e.action.replace(/[._]/g, " "), On: String(e.target || "").replace(/^\w+:/, ""), Detail: show(e.detail).slice(0, 140) }; }));
    },
    people: function (A) {
      var m = SV.roles;
      return "<h1>People and keys</h1>" + A.table(Object.keys(SV.users).map(function (u) { return { Name: SV.users[u].name, Role: SV.users[u].role }; })) + "<h2>API keys</h2>" + A.table(SV.keys.map(function (k) { return { Key: k.prefix + "…", "Acts as": who(k.user_id), Label: k.label }; })) +
        "<h2>What each role may do</h2>" + A.table(Object.keys(m.actions).map(function (a) { var r = { Action: a.replace(/[._]/g, " ") }; m.roles.forEach(function (x, i) { r[x] = m.actions[a][i] ? "Yes" : ""; }); return r; }));
    },
    connections: function (A) {
      return "<h1>Connections</h1>" + A.table(SV.integrations.map(function (a) { return { Name: a.name, Mode: "Stand-in, nothing leaves", Calls: a.calls, "Needs to go live": a.needs.join(", ") }; })) + "<h2>Outgoing webhooks</h2>" + A.table(SV.deliveries.map(function (d) { return { Event: d.event, To: d.url, Result: d.ok ? "Delivered, signed" : d.error + ", tried again" }; })) +
        "<h2>Incoming webhooks</h2>" + A.table(SV.webhook_log.map(function (w) { return { Event: w.event_id || "None", Outcome: w.outcome, Why: w.reason || (w.outcome === "duplicate" ? "sent twice, handled once" : "") }; }));
    },
    checks: function (A) {
      var e = D.evals, s = e.service;
      return '<h1>Checks</h1><p class="meta">The answers are sample text, so this checks the workflow and the code around the model, not a model.</p>' +
        A.table([["Emails that went where they should", e.passed + " of " + e.total], ["Service and n8n workflow agree", s.parity_passed + " of " + s.parity_total], ["Unsafe drafts replaced", e.drafts_rejected.length], ["Sent without approval", e.sent + s.sent_without_approval], ["Replies sent twice", s.sent_twice], ["Orders confirmed twice", e.double_confirmations], ["Card or bank numbers that reached the model", e.secrets_reaching_model], ["Spoofs or bank changes accepted", s.unsafe_accepted]].map(function (x) { return { Check: x[0], Result: String(x[1]) }; })) +
        '<h2 id="service-eval">Email by email</h2>' + A.table(e.cases.map(function (c) { return { Email: mail(c.id, c.subject, A), Expected: A.places[c.want], Got: A.places[c.got], Tests: c.why, Result: c.pass ? "Pass" : { html: '<span class="late">Fail</span>' } }; }));
    },
    logs: function (A) { return '<h1>Logs</h1><pre class="logs" tabindex="0">' + SV.logs.map(function (l) { return A.esc(JSON.stringify(l)); }).join("\n") + "</pre>"; },
  };
  function save(name, text) { var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" })); a.download = name; a.click(); }
  root.Admin = {
    page: function (arg, A) {
      var tab = Object.prototype.hasOwnProperty.call(V, arg) ? arg : "settings";
      return '<div class="page wide"><nav class="tabs" aria-label="Admin">' + TABS.map(function (t) { return '<a href="#admin/' + t[0] + '"' + (t[0] === tab ? ' class="on" aria-current="page"' : "") + ">" + t[1] + "</a>"; }).join("") + "</nav>" + V[tab](A) + "</div>";
    },
    act: {
      "job-retry": function (id, A) { jobs[id] = 1; K.note("job.retry", "job:" + id); A.render(); }, "job-drop": function (id, A) { jobs[id] = 1; K.note("job.drop", "job:" + id); A.render(); },
      csv: function (what) {
        save(what + ".csv", csv(what === "audit" ? audit().map(function (e) { return { at: at(e), actor: e.actor, action: e.action, target: e.target, detail: show(e.detail) }; })
          : K.mails().filter(function (m) { return what === "mail" || m.draft; }).map(function (m) { return what === "mail" ? { mail: m.id, received: m.received, from: m.from, subject: m.subject, route: m.route, status: m.status, issues: m.issues.join("; ") } : { mail: m.id, to: m.draft.to, state: m.draft.state, written_by: m.draft.by, approver: m.draft.approver }; })));
      },
    },
    change: function (t) {
      if (t.id === "fmt") { root.Workflows.setFormat(t.value); return true; }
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
