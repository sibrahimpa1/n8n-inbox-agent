/* The desk's state and what people can do to it. It starts as the service left it and applies the same rules:
   core.js decides and settles, one person has an email at a time, and every action can be taken back for a while. */
(function (root) {
  "use strict";
  var D = root.MAILROOM, C = root.InboxCore, P = root.InboxPipeline, W0 = D.world, day = D.day;
  var copy = function (x) { return JSON.parse(JSON.stringify(x)); };
  var opened = Date.now(), start = Date.parse(W0.now);
  var S = {
    as: "mia", mail: {}, orders: {}, stock: copy(day.stock), customers: copy(W0.customers), blocked: [], rules: copy(day.rules), away: [], log: [],
    settings: { confidence_threshold: day.settings.confidence_threshold, lead_approval_over: day.settings.lead_approval_over, archive_newsletters: day.settings.archive_newsletters },
    suggestion: "open", pending: null,
  };
  var emails = {};
  D.emails.forEach(function (e) { emails[e.id] = copy(e); });
  day.mail.forEach(function (m) { S.mail[m.id] = copy(m); });
  day.orders.forEach(function (o) { S.orders[o.po] = copy(o); });
  var OPEN = { awaiting: 1, review: 1, error: 1, quarantine: 1, not_sent: 1 };

  var ruleNo = S.rules.length;  // counts up: a removed rule's number is not given to another one
  function now() { return start + Date.now() - opened; }
  function mails() { return D.emails.map(function (e) { return S.mail[e.id]; }).filter(Boolean); }
  function isOpen(m) { return !!OPEN[m.status]; }
  function person(u) { return (day.users[u] || W0.users[u] || { name: u }).name; }
  function isLead() { return W0.users[S.as].role === "lead"; }
  function holder(m) { return m.claim && m.claim.until * 1000 > now() ? m.claim.by : null; }
  function orders() { return Object.keys(S.orders).map(function (k) { return S.orders[k]; }); }
  function world() { return Object.assign({}, W0, { customers: S.customers, blocked: S.blocked, rules: S.rules, settings: S.settings, stock: S.stock }); }

  function context(id, settling) {
    var requests = [], waiting = [];
    mails().forEach(function (m) {
      if (m.id === id || m.status !== "review" || emails[m.id].released) return;  // a let-in email is settled on its own
      if (m.request) requests.push(m.request);
      else if (m.type === "purchase_order" && m.record && m.record.key) waiting.push({ po: m.record.key, mail: m.id, customer: m.record.row.customer });
    });
    return { orders: orders(), requests: requests, waiting: waiting, settling: settling };
  }
  function decide(id, settling) {
    var msg = C.normalize(emails[id]), w = world();
    return { msg: msg, d: C.decide(msg, C.prescreen(msg, [], w), S.mail[id].reading || D.answers[id], context(id, settling), w) };
  }
  // The plan as things stand now, worked out for one choice.
  function settling(id, choice) {
    var x = decide(id, true);
    if (!x.d.plan) return null;
    var s = C.settle(x.d.plan, choice, x.msg, world());
    if (s.error) return null;
    if (S.mail[id].lead) { s.approver = "lead"; s.why = s.why.concat("a rule asks for the lead"); }
    var asked = mails().filter(function (m) { return m.status === "review" && m.waits_on === id; }).map(function (m) { return m.id; });
    return { plan: x.d.plan, s: s, includes: (x.d.includes || []).concat(asked) };
  }

  // ---------- the open pile ----------
  function openMail() {
    var list = mails().filter(isOpen), ids = {}, inside = {};
    list.forEach(function (m) { ids[m.id] = m; });
    list.forEach(function (m) { (m.includes || []).forEach(function (i) { inside[i] = 1; }); if (m.waits_on && ids[m.waits_on]) inside[m.id] = 1; });
    return list.filter(function (m) { return !inside[m.id]; }).map(function (m) {
      var held = m.route === "quarantine", first = (m.includes || []).filter(function (i) { return ids[i]; }).map(function (i) { return ids[i].received; }).concat(m.received).sort()[0];
      return { id: m.id, received: first, type: m.type, route: m.route, held: held, issue: ((m.record || {}).row || {}).issue, spoof: m.issues.indexOf("possible spoofed sender") >= 0,
        lead: held || ((m.draft || {}).approver || m.approver) === "lead", first: !!m.first, assign: m.assigned || m.assign, claim: holder(m), group: m.domain,
        priority: !!(S.customers[m.domain] || {}).priority };
    });
  }
  function shift(away) {
    var gone = away || S.away, items = root.InboxShift.items(openMail(), W0, now());
    var people = Object.keys(W0.users).map(function (u) { return { id: u, lead: W0.users[u].role === "lead", away: gone.indexOf(u) >= 0 }; });
    return { items: items, people: people, plan: root.InboxShift.plan(items, people, W0, now()) };
  }
  function cases() {
    return root.InboxCases.buildCases(mails().map(function (m) {
      var e = emails[m.id];
      return { id: m.id, message_id: m.message_id, from: m.from, domain: m.domain, subject: m.subject, text: m.text, received: m.received, headers: e.headers, attachments: e.attachments,
        type: m.type, fields: (m.reading || {}).fields, route: m.route, held: m.route === "quarantine", spoof: m.issues.indexOf("possible spoofed sender") >= 0, unconfirmed: !!e.released && !e.released.confirmed, done: !isOpen(m) };
    }), orders(), world());
  }

  // ---------- doing something, and taking it back ----------
  var UNDO = day.settings.undo_seconds;
  function note(action, target, detail) { S.log.unshift({ actor: S.as, action: action, target: target, detail: detail || "", at: now() / 1000, local: true }); }
  function flush() {
    if (!S.pending) return;
    S.pending.sends.forEach(function (id) { var m = S.mail[id]; if (m.draft && m.draft.state === "approved") { m.draft.state = "sent"; m.status = "sent"; note("draft.sent", "mail:" + id); } });
    S.pending.letters.forEach(function (po) { note("notice.sent", "order:" + po); });
    S.pending = null;
  }
  function act(label, fn, sends, letters) {
    flush();
    var was = copy({ mail: S.mail, orders: S.orders, stock: S.stock, customers: S.customers, blocked: S.blocked, rules: S.rules, suggestion: S.suggestion }), files = copy(emails);
    fn();
    S.pending = { label: label, sends: sends || [], letters: letters || [], until: Date.now() + UNDO * 1000, was: was, emails: files };
  }
  function undo() {
    if (!S.pending) return;
    Object.assign(S, S.pending.was);
    emails = S.pending.emails;
    note("undone", S.pending.label);
    S.pending = null;
  }
  // Taking an email can't be undone, so undoing something else must not take it back.
  function keep(fn) { fn(S.mail); if (S.pending) fn(S.pending.was.mail); }
  function left() { return S.pending ? Math.max(0, Math.ceil((S.pending.until - Date.now()) / 1000)) : 0; }

  function reply(m, text, original, approver) {
    m.draft = { to: m.sender, subject: "Re: " + m.subject, text: text, original: original, by: text === original ? "template" : "person", approver: approver, state: "approved", approved_by: S.as };
    m.status = "approved";
  }
  // Decided afresh after the lead let it in or somebody confirmed the sender.
  function again(id) {
    var d = decide(id).d, m = S.mail[id], keep = { id: 1, message_id: 1, from: 1, sender: 1, domain: 1, subject: 1, received: 1, text: 1, redacted: 1, trust: 1, claim: 1, assigned: 1 };
    Object.keys(m).forEach(function (k) { if (!keep[k]) delete m[k]; });
    Object.assign(m, d, { released: emails[id].released, reading: D.answers[id], status: d.draft ? "awaiting" : d.route });
    if (m.draft) m.draft.original = m.draft.text;
    P.remember({ orders: { push: function (r) { S.orders[r.po] = r; } }, stock: S.stock, requests: [], waiting: [] }, C.normalize(emails[id]), d);
  }
  function writers() {
    var by = {}, out = {};
    mails().forEach(function (m) { by[m.message_id] = m.from; });
    orders().forEach(function (o) { if (own(by, o.source)) out[o.po] = by[o.source]; });
    return out;
  }
  function own(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function undecided(sku, eta) { return mails().filter(function (m) { return m.status === "review" && m.plan && m.plan.lines.some(function (l) { return l.sku === sku && l.eta === eta; }); }).map(function (m) { return m.id; }); }
  function moving(sku, from, to) { return root.InboxDeliveries.move({ sku: sku, from: from, to: to }, S.stock, orders(), W0, new Date(now()).toISOString().slice(0, 10), writers()); }
  var api = {
    deliveries: function () { return root.InboxDeliveries.list(S.stock, orders(), W0).map(function (d) { d.undecided = undecided(d.sku, d.eta); return d; }); },
    moving: moving,
    moveDelivery: function (sku, from, to) {
      var m = moving(sku, from, to);
      if (m.missing || m.error) return false;
      var waiting = undecided(sku, from), told = m.changes.filter(function (c) { return c.to; }).map(function (c) { return c.po; }).filter(function (x, i, a) { return a.indexOf(x) === i; });
      act(told.length ? (told.length === 1 ? "1 reply leaves" : told.length + " replies leave") : "Delivery moved", function () {
        S.stock[sku].incoming = m.incoming;
        Object.keys(m.later).forEach(function (po) { S.orders[po].later = m.later[po]; });
        // Emails still waiting for a decision are worked out against the new day.
        waiting.forEach(function (id) { var d = decide(id).d; if (d.plan) { S.mail[id].plan = d.plan; S.mail[id].issues = d.issues; } });
        m.changes.forEach(function (c) { note("order.moved", "order:" + c.po, c.qty + " x " + c.name + ", " + C.day(c.was) + " to " + C.day(c.now)); });
        note("delivery.moved", "stock:" + sku, from + " to " + to);
      }, [], told);
      return true;
    },
    S: S, OPEN: OPEN, now: now, mails: mails, isOpen: isOpen, person: person, isLead: isLead, holder: holder, orders: orders, world: world, settling: settling, openMail: openMail,
    shift: shift, cases: cases, undo: undo, flush: flush, left: left, act: act, note: note, email: function (id) { return emails[id]; },

    settle: function (id, choice, text) {
      var p = settling(id, choice), m = S.mail[id];
      act("Reply to " + m.subject + " leaves", function () {
        Object.keys(p.s.stock).forEach(function (k) { S.stock[k].free += p.s.stock[k]; });
        Object.keys(p.s.promised).forEach(function (k) { S.stock[k].promised += p.s.promised[k]; });
        if (p.s.row) S.orders[p.plan.po] = Object.assign({}, S.orders[p.plan.po] || (m.record || {}).row || {}, p.s.row);
        m.settled = { by: S.as, choice: p.s.choice, before: p.s.before, after: p.s.after };
        m.resolved = { by: S.as, outcome: "settled" };
        reply(m, text, p.s.text, p.s.approver);
        p.includes.forEach(function (i) { S.mail[i].status = "resolved"; S.mail[i].resolved = { by: S.as, outcome: "settled", note: "with " + id }; });
        note("order.settled", "order:" + p.plan.po, p.s.before.toFixed(2) + " to " + p.s.after.toFixed(2));
      }, [id]);
    },
    ask: function (id, text) {
      var m = S.mail[id];
      act("Question on " + m.subject + " leaves", function () { m.resolved = { by: S.as, outcome: "asked" }; reply(m, text, m.question, "agent"); note("review.resolved", "mail:" + id, "asked"); }, [id]);
    },
    approve: function (ids, texts) {
      act(ids.length === 1 ? "Reply to " + S.mail[ids[0]].subject + " leaves" : ids.length + " replies leave", function () {
        ids.forEach(function (id) {
          var d = S.mail[id].draft, t = texts && texts[id];
          if (t != null && t !== d.text) { d.text = t; d.by = "person"; }
          d.state = "approved"; d.approved_by = S.as; S.mail[id].status = "approved"; note("draft.approved", "mail:" + id);
        });
      }, ids);
    },
    discard: function (id) { act("Draft discarded", function () { S.mail[id].draft.state = "discarded"; S.mail[id].status = "discarded"; note("draft.discarded", "mail:" + id); }); },
    closeError: function (id, outcome) { return C.closeError(S.mail[id], outcome, isLead()); },
    resolve: function (id, outcome, label) { if (api.closeError(id, outcome)) return; act(label, function () { S.mail[id].status = "resolved"; S.mail[id].resolved = { by: S.as, outcome: outcome }; note("review.resolved", "mail:" + id, outcome); }); },
    letIn: function (id) {
      act("Let in without its files", function () {
        var e = emails[id];
        e.attachments = e.attachments.map(function (a) { return Object.assign({}, a, { dropped: true, text: "" }); });
        e.released = { by: person(S.as) };
        again(id);
        note("quarantine.released", "mail:" + id);
      });
    },
    confirmSender: function (id, how, spokeTo) {
      var e = emails[id], to = String(spokeTo || "").split(/\s+/).filter(Boolean).join(" ").slice(0, 80);
      if (!e.released || e.released.confirmed || S.mail[id].status !== "review" || !Object.prototype.hasOwnProperty.call(C.CHANNELS, how) || !to) return false;
      act("Sender confirmed", function () {
        e.released = Object.assign({}, e.released, { confirmed: { by: person(S.as), how: how, spoke_to: to, at: new Date(now()).toISOString() } });
        again(id);
        note("sender.confirmed", "mail:" + id, C.CHANNELS[how] + ", " + to);
      });
      return true;
    },
    block: function (id) {
      var dom = S.mail[id].domain;
      act(dom + " blocked", function () { S.blocked.push(dom); S.mail[id].status = "resolved"; S.mail[id].resolved = { by: S.as, outcome: "blocked" }; note("domain.blocked", "domain:" + dom); });
    },
    take: function (id) { keep(function (mail) { mail[id].claim = { by: S.as, until: now() / 1000 + 60 * day.settings.claim_minutes }; mail[id].assigned = S.as; }); note("mail.claimed", "mail:" + id); },
    drop: function (id) { keep(function (mail) { mail[id].claim = null; }); note("mail.unclaimed", "mail:" + id); },
    hand: function (id, to) { act("Handed to " + person(to), function () { S.mail[id].claim = null; S.mail[id].assigned = to; note("mail.handed_over", "mail:" + id, to); }); },
    deal: function () {
      var who = shift().plan.who;
      act("Mail handed out", function () { Object.keys(who).forEach(function (id) { S.mail[id].assigned = who[id]; }); note("shift.dealt", "shift"); });
    },
    away: function (u, on) {
      S.away = S.away.filter(function (x) { return x !== u; }).concat(on ? [u] : []);
      if (on) keep(function (mail) { Object.keys(mail).forEach(function (id) { if (mail[id].claim && mail[id].claim.by === u) mail[id].claim = null; }); });
      note(on ? "shift.away" : "shift.back", "user:" + u);
    },
    bulk: function () {
      var ok = [], skip = [];
      mails().forEach(function (m) {
        if (m.status !== "awaiting") return;
        var h = holder(m);
        if (m.draft.approver === "lead" && !isLead()) skip.push([m, "needs the operations lead"]);
        else if (h && h !== S.as) skip.push([m, person(h) + " has it open"]);
        else if (m.flags.some(function (f) { return /imitates/.test(f); })) skip.push([m, "look-alike sender"]);
        else ok.push(m);
      });
      return { ok: ok, skip: skip };
    },
    // ---------- rules, settings, customers ----------
    clean: function (r) {
      var out = { name: String(r.name || "").trim(), when: {}, then: {} };
      Object.keys(r.when).forEach(function (k) { if (r.when[k] !== "" && r.when[k] != null) out.when[k] = r.when[k]; });
      Object.keys(r.then).forEach(function (k) { if (r.then[k]) out.then[k] = r.then[k]; });
      return out;
    },
    ruleErrors: function (r) { return C.ruleErrors(r, world()); },
    tryRule: function (r) { return C.testRule(r, mails().map(function (m) { return { msg: m, out: m }; })); },
    saveRule: function (r, state) {
      var at = S.rules.map(function (x) { return x.id; }).indexOf(r.id);
      act("Rule saved", function () {
        var x = Object.assign({}, r, { state: state, n: (r.n || 0) + 1, by: S.as });
        if (at < 0) { x.id = "R-" + ++ruleNo; S.rules.push(x); } else S.rules[at] = x;
        note("rule." + state, "rule:" + x.id, x.name);
      });
      return at < 0 ? S.rules[S.rules.length - 1].id : r.id;
    },
    dropRule: function (id) { act("Rule removed", function () { S.rules = S.rules.filter(function (r) { return r.id !== id; }); note("rule.removed", "rule:" + id); }); },
    run: function (w, answers) { return P.runInbox(D.emails, answers || D.answers, Object.assign({}, W0, w || {}), { failures: D.failures }); },
    // Which emails of the two days would have gone elsewhere.
    compare: function (a, b) {
      var x = api.run(a), y = api.run(b);
      return x.map(function (r, i) { return { id: r.id, subject: r.msg.subject, was: r.route, now: y[i].route }; }).filter(function (r) { return r.was !== r.now; });
    },
    suggestion: function () {
      var by = {};
      mails().forEach(function (m) { if (m.resolved && m.resolved.outcome === "accepted" && m.issues.indexOf("sender is not a known customer") >= 0) (by[m.domain] = by[m.domain] || []).push(m); });
      var dom = Object.keys(by).filter(function (k) { return by[k].length >= 2; })[0];
      if (!dom || S.suggestion === "dismissed") return null;
      return { domain: dom, name: dom.split(".")[0].split("-").map(function (w) { return w[0].toUpperCase() + w.slice(1); }).join(" "), evidence: by[dom], status: S.suggestion };
    },
    addCustomer: function (sg) {
      act(sg.name + " added", function () { S.customers[sg.domain] = { name: sg.name, hubspot_id: "new", terms: "Net 30" }; S.suggestion = "applied"; note("suggestion.applied", "customer:" + sg.domain); });
    },
    setSetting: function (k, v) { S.settings[k] = v; note("settings.changed", k, String(v)); },
  };
  root.Desk = api;
})(window);
