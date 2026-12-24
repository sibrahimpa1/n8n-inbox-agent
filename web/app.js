(function () {
  "use strict";
  var D = window.MAILROOM, K = window.Desk, S = K.S, C = window.InboxCore, W0 = D.world;
  var V = { how: "phone", spoke: {}, view: "mail", slot: "todo", id: null, pane: false, choice: {}, text: {}, bulk: false, po: null, ordersTab: "cases", rule: null, arg: null, q: "" };

  // ---------- small things ----------
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function $(s) { return document.querySelector(s); }
  function ico(n) { return '<svg class="i" viewBox="0 0 24 24" aria-hidden="true">' + window.Icons[n] + "</svg>"; }
  function eur(n) { return "EUR " + Number(n).toFixed(2); }
  function n(c, one, many) { return c + " " + (c === 1 ? one : many || one + "s"); }
  function hhmm(t) { return new Date(typeof t === "number" ? t : Date.parse(t)).toISOString().slice(11, 16); }
  function when(iso) { var today = new Date(K.now()).toISOString().slice(0, 10); return iso.slice(0, 10) === today ? hhmm(iso) : C.day(iso) + ", " + hhmm(iso); }
  function name(from) { return C.shownName(from) || C.domainOf(from).address; }
  function up(t) { return t.charAt(0).toUpperCase() + t.slice(1); }
  function say(t) { var el = $("#say"); el.textContent = t; el.className = "on"; clearTimeout(say.t); say.t = setTimeout(function () { el.className = ""; }, 3200); }
  function span(min) { var m = Math.abs(Math.round(min)); return m < 60 ? m + " min" : Math.floor(m / 60) + " h" + (m % 60 ? " " + m % 60 + " min" : ""); }
  function badge(text, tone, icon) { return '<span class="badge ' + (tone || "") + '">' + (icon ? ico(icon) : "") + esc(text) + "</span>"; }
  function due(left) { return left < 0 ? badge(span(left) + " late", "bad", "clock") : badge(span(left) + " left", left < 60 ? "warn" : ""); }
  function btn(label, act, o) {
    o = o || {};
    return '<button type="button" class="btn' + (o.main ? " primary" : "") + (o.sm ? " sm" : "") + '" data-act="' + act + '"' + (o.id != null ? ' data-id="' + esc(o.id) + '"' : "") + (o.off ? " disabled" : "") + ">" + (o.icon ? ico(o.icon) : "") + esc(label) + "</button>";
  }
  function initials(t) { return String(t).replace(/^Dr\.\s*/, "").split(/[^\p{L}\d]+/u).filter(Boolean).slice(0, 2).map(function (w) { return Array.from(w)[0] || ""; }).join("").toUpperCase(); }
  function avatar(t, cls) { return '<span class="avatar ' + (cls || "") + '" aria-hidden="true">' + esc(initials(t)) + "</span>"; }
  function chip(icon, title, tag) { return '<span class="chip"><span class="ico">' + ico(icon) + "</span><" + (tag || "h2") + ">" + esc(title) + "</" + (tag || "h2") + "></span>"; }
  function card(icon, title, inner, end) { return '<section class="card flush"><div class="card-head">' + chip(icon, title) + (end ? '<div class="end">' + end + "</div>" : "") + "</div>" + inner + "</section>"; }
  function empty(title, text, icon) { return '<div class="empty"><span class="ico">' + ico(icon || "check") + "</span><h2>" + esc(title) + "</h2>" + (text ? "<p>" + text + "</p>" : "") + "</div>"; }
  function kpi(label, value, tone, tag, o) {
    o = o || {};
    var t = o.href ? "a" : "div";
    return "<" + t + ' class="card kpi' + (o.hero ? " hero" : "") + '"' + (o.href ? ' href="' + o.href + '"' : "") + '><span class="label"><span class="dot ' + (tone || "") + '"></span>' + esc(label) + '</span><span class="row"><span class="value">' + esc(value) + "</span>" + (tag || "") + "</span></" + t + ">";
  }
  function seg(items, label) { return '<nav class="seg" aria-label="' + label + '">' + items.map(function (t) { return '<a href="' + t[1] + '"' + (t[2] ? ' aria-current="page"' : "") + ">" + esc(t[0]) + (t[3] != null ? "<em>" + t[3] + "</em>" : "") + "</a>"; }).join("") + "</nav>"; }
  function head(title, sub, end) {
    var me = W0.users[S.as];
    return '<div class="head"><div class="grow"><h1>' + esc(title) + "</h1>" + (sub ? "<p>" + sub + "</p>" : "") + "</div>" + (end || "") + '<label class="who">' + avatar(me.name) + '<span class="sr">Signed in as</span><select id="as" data-k="as">' + Object.keys(W0.users).map(function (u) {
      return '<option value="' + u + '"' + (u === S.as ? " selected" : "") + ">" + esc(W0.users[u].name) + (W0.users[u].role === "lead" ? ", lead" : "") + "</option>"; }).join("") + "</select></label></div>";
  }

  // ---------- folders and navigation ----------
  var SLOTS = [["todo", "To do", "list-todo"], ["held", "Held", "shield-alert"], ["review", "To decide", "scale"], ["drafts", "Replies", "reply"], ["orders", "Orders", "package"], ["quotes", "Quotes", "badge-euro"], ["support", "Support", "life-buoy"], ["status", "Tracking", "truck"], ["accounts", "Invoices", "receipt-text"], ["error", "Failed", "circle-x"], ["skipped", "Skipped", "archive"], ["all", "All mail", "mails"]];
  var PLACES = { orders: "Logged in Orders", quotes: "Quote in HubSpot", support: "Ticket opened", status: "Order looked up", accounts: "Sent to accounts", review: "Needs a decision", error: "Failed", done: "Nothing to do", archived: "Archived", skipped: "Skipped", quarantine: "Held" };
  function slotOf(s) { return SLOTS.filter(function (x) { return x[0] === s; })[0]; }
  function inSlot(m, s) {
    if (s === "all") return true;
    if (s === "held") return m.status === "quarantine";
    if (s === "review") return m.status === "review";
    if (s === "drafts") return m.status === "awaiting";
    if (s === "skipped") return /^(skipped|archived|done)$/.test(m.route);
    return m.route === s;
  }
  function queue() {
    var sh = K.shift().items, items = {};
    if (V.slot === "todo") return sh.map(function (x) { return { m: S.mail[x.id], x: x }; });
    sh.forEach(function (x) { items[x.id] = x; });
    return K.mails().filter(function (m) { return inSlot(m, V.slot); }).reverse().map(function (m) { return { m: m, x: items[m.id] }; }).sort(function (a, b) { return a.x && b.x ? sh.indexOf(a.x) - sh.indexOf(b.x) : (a.x ? 0 : 1) - (b.x ? 0 : 1); });
  }
  function folders() {
    var sh = K.shift(), late = {};
    sh.items.forEach(function (x) { if (x.left < 0) late[x.id] = 1; });
    return SLOTS.map(function (s) {
      var list = s[0] === "todo" ? sh.items.map(function (x) { return S.mail[x.id]; }) : K.mails().filter(function (m) { return inSlot(m, s[0]); });
      return { id: s[0], name: s[1], icon: s[2], count: list.length, late: list.filter(function (m) { return late[m.id]; }).length };
    });
  }
  function side(all) {
    var nav = [["mail", "#inbox", "Inbox", "inbox"], ["shift", "#shift", "Shift", "calendar-clock"], ["orders", "#orders", "Orders", "package"], ["rules", "#rules", "Rules", "list-filter"], ["workflows", "#workflow", "Workflows", "workflow"], ["admin", "#admin", "Admin", "settings"]];
    var holes = '<nav class="holes" aria-label="Folders">' + all.map(function (f) {
      var on = V.slot === f.id;
      return '<a href="#inbox/' + f.id + '"' + (on ? ' aria-current="page"' : "") + ' aria-label="' + f.name + " " + n(f.count, "email") + (f.late ? ", " + f.late + " late" : "") + '">' + ico(f.icon) + "<span>" + f.name + "</span>" + (f.late ? '<i class="dot bad"></i>' : "") + "<em>" + f.count + "</em></a>"; }).join("") + "</nav>";
    return '<aside class="side float"><a class="logo" href="#inbox/todo"><span class="mark">' + ico("mail") + '</span><span>Mailroom</span></a><nav class="nav" aria-label="Main">' + nav.map(function (x) {
      var on = V.view === x[0];
      return '<a href="' + x[1] + '"' + (on ? ' aria-current="page"' : "") + '><span class="ico">' + ico(x[3]) + "</span>" + x[2] + (x[0] === "mail" ? '<span class="count">' + all[0].count + "</span>" : "") + "</a>" + (x[0] === "mail" && on ? holes : ""); }).join("") + '</nav><p class="side-foot">Demo data. <a href="https://github.com/sibrahimpa1/n8n-inbox-agent">Code on GitHub</a></p></aside>';
  }

  // ---------- mail ----------
  function need(m) {
    if (m.status === "quarantine") return m.trust.reasons.some(function (r) { return r.id === "file"; }) ? "Unsafe file" : "Sender not proven";
    if (m.status === "review") {
      if (unconfirmed(m)) return "Confirm the sender";
      if (m.type === "order_change") return "Order change";
      if (risky(m)) return "Doubtful sender";
      if (m.waits_on) return "Waits for an order";
      if (m.plan) return { price: "Price differs", stock: "Not enough stock", total: "Total is wrong", customer: "New customer" }[(m.plan.conflicts[0] || {}).id] || "Order to settle";
      return m.question ? "Question to ask" : "Needs a decision";
    }
    if (m.status === "awaiting") return "Reply to approve";
    if (m.resolved) return { settled: "Settled", asked: "Question sent", handled: "Handled", accepted: "Accepted", blocked: "Kept out", not_for_us: "Not for us" }[m.resolved.outcome];
    if (m.draft) return { sent: "Reply sent", approved: "Reply leaving", discarded: "Draft discarded" }[m.draft.state] || m.draft.state;
    return PLACES[m.route];
  }
  function needBadge(m) {
    var tone = m.status === "quarantine" || m.route === "error" || (m.status === "review" && (risky(m) || unconfirmed(m))) ? "bad" : m.status === "review" ? "warn" : m.status === "awaiting" ? "accent" : (m.resolved && m.resolved.outcome !== "blocked") || (m.draft && m.draft.state !== "discarded") ? "good" : "";
    return badge(need(m), tone);
  }
  function row(q) {
    var m = q.m, x = q.x, o = K.holder(m) || (x && (m.assigned || m.assign));
    return '<li><a class="row" href="#mail/' + m.id + '" data-k="row-' + m.id + '"' + (m.id === V.id ? ' aria-current="true"' : "") + ">" + avatar(name(m.from), m.status === "quarantine" ? "bad" : "") + '<span class="txt"><span class="l1"><b>' + esc(name(m.from)) + "</b>" + (x ? due(x.left) : "<small>" + when(m.received) + "</small>") +
      '</span><span class="l2">' + esc(m.subject) + '</span><span class="l3">' + needBadge(m) + (o ? "<small>" + esc(K.person(o)) + "</small>" : "") + "</span></span></a></li>";
  }
  // When the open mail is due, counted in working time.
  function dueChart() {
    var bins = [["Late", -1e9, 0], ["1 h", 0, 60], ["2 h", 60, 120], ["3 h", 120, 180], ["4 h", 180, 240], ["Later", 240, 1e9]], items = K.shift().items;
    var c = bins.map(function (b) { return items.filter(function (x) { return x.left >= b[1] && x.left < b[2]; }).length; }), top = Math.max.apply(null, c.concat(1));
    return '<div class="card duec"><span class="label">Due in</span><svg viewBox="0 0 300 70" role="img" aria-label="' + bins.map(function (b, i) { return b[0] + " " + c[i]; }).join(", ") + '"><defs><linearGradient id="gb" x1="0" x2="0" y1="0" y2="1"><stop class="s2"/><stop offset="1" class="s1"/></linearGradient></defs>' + bins.map(function (b, i) {
      var h = Math.max(3, c[i] / top * 38), x = 5 + i * 50;
      return '<g class="col"><title>' + (i ? (i < 5 ? "Within " : "") + b[0] : "Late") + ": " + n(c[i], "email") + '</title><rect class="hit" x="' + x + '" width="40" height="70"/><rect class="' + (c[i] ? i ? "b" : "b late" : "b none") + '" x="' + (x + 6) + '" y="' + (54 - h) + '" width="28" height="' + h + '" rx="5"/><text x="' + (x + 20) + '" y="' + (49 - h) + '">' + (c[i] || "") + '</text><text class="ax" x="' + (x + 20) + '" y="68">' + b[0] + "</text></g>"; }).join("") + "</svg></div>";
  }
  function mailPage(all) {
    var list = queue(), s = slotOf(V.slot), m = V.id && own(S.mail, V.id) && S.mail[V.id], by = {}, todo = K.shift().items;
    all.forEach(function (f) { by[f.id] = f; });
    var first = todo[0] && todo[0].id;
    return '<div class="mailpage' + (V.pane ? " reading" : "") + '">' + head("Inbox") +
      '<div class="strip"><a class="card hero kpi" href="' + (first ? "#mail/" + first : "#inbox/todo") + '"><span class="label">To do</span><span class="row"><span class="value">' + by.todo.count + "</span>" + (by.todo.late ? badge(by.todo.late + " late", "", "clock") : "") + "</span></a>" +
      kpi("Held", by.held.count, "bad", by.held.late ? badge(by.held.late + " late", "bad") : "", { href: "#inbox/held" }) + kpi("Replies to approve", by.drafts.count, "good", by.drafts.late ? badge(by.drafts.late + " late", "bad") : "", { href: "#inbox/drafts" }) + dueChart() + "</div>" +
      seg(all.map(function (f) { return [f.name, "#inbox/" + f.id, f.id === V.slot, f.count]; }), "Folders") +
      '<div class="mail"><section class="queue card flush" aria-label="' + s[1] + '"><div class="card-head">' + chip(s[2], s[1]) + '<span class="end muted">' + list.length + "</span></div>" + (V.slot === "drafts" ? bulk() : "") +
      (list.length ? "<ul>" + list.map(row).join("") + "</ul>" : empty("Nothing here", V.slot === "todo" ? "Every email has been dealt with." : "")) + '</section><section class="desk card flush" aria-label="Email">' + (m ? letter(m) : V.id ? empty("No such email", '<a href="#inbox/todo">Back to the list</a>', "mail") : empty("Nothing to open", "", "mail")) + "</section></div></div>";
  }
  function bulk() {
    var p = K.bulk();
    if (!V.bulk) return p.ok.length ? '<div class="bulk">' + btn("Approve several…", "bulk", { sm: 1, icon: "list-checks" }) + "</div>" : "";
    return '<div class="bulk open" role="group" aria-label="Approve several"><h3>Approve as ' + esc(K.person(S.as)) + "</h3>" + (p.ok.length ? "<ul>" + p.ok.map(function (m) { return "<li>" + esc(m.subject) + "</li>"; }).join("") + "</ul>" : "<p>Nothing you can approve.</p>") +
      (p.skip.length ? "<h3>Left out</h3><ul>" + p.skip.map(function (x) { return "<li>" + esc(x[0].subject) + "<small>" + esc(x[1]) + "</small></li>"; }).join("") + "</ul>" : "") +
      '<div class="acts">' + btn("Approve " + p.ok.length, "bulk-go", { main: 1, off: !p.ok.length }) + btn("Cancel", "bulk-no") + "</div></div>";
  }

  function body(m) {
    var e = K.email(m.id), out = '<div class="text">' + esc(m.text) + "</div>";
    (e.attachments || []).forEach(function (a) {
      out += a.text && !a.dropped ? '<details class="file"><summary>' + ico("paperclip") + "<b>" + esc(a.name) + "</b>" + ico("chevron-right") + "</summary><pre>" + esc(a.text) + "</pre></details>" : '<p class="file' + (a.dropped || m.status === "quarantine" ? " out" : "") + '">' + ico(a.dropped || m.status === "quarantine" ? "ban" : "paperclip") + "<b>" + esc(a.name) + "</b><small>" + (a.dropped ? "kept out" : m.status === "quarantine" ? "not opened" : "no text in it") + "</small></p>";
    });
    return out;
  }
  function why(list, bad) { return list.length ? '<ul class="why' + (bad ? " bad" : "") + '">' + list.map(function (x) { return "<li>" + ico(bad ? "triangle-alert" : "circle-help") + "<span>" + esc(up(x)) + "</span></li>"; }).join("") + "</ul>" : ""; }
  function doubts(m) {
    var r = ((m.trust || {}).reasons || []).map(function (x) { return x.text; });
    return why(r, true) + why(m.flags.filter(function (f) { return r.indexOf(f) < 0; }));
  }
  // A sender who failed a check stays marked after the lead lets the email in.
  function distrust(m) { return ((m.trust || {}).reasons || []).length ? doubts({ trust: m.trust, flags: [] }) : ""; }
  function unconfirmed(m) { return m.issues.indexOf(C.NOT_CONFIRMED) >= 0; }
  function vouched(m) { var c = m.released && m.released.confirmed; return c ? '<p class="note good">' + ico("shield-check") + "<span>Sender confirmed " + esc(C.CHANNELS[c.how]) + ". " + esc(c.by) + " spoke to " + esc(c.spoke_to) + ", " + when(c.at) + ".</span></p>" : ""; }
  function letter(m) {
    var x = K.shift().items.filter(function (i) { return i.id === m.id; })[0], h = K.holder(m), mine = h === S.as, locked = !!h && !mine && K.isOpen(m);
    var po = (m.plan && m.plan.po) || (m.record && (m.record.key || m.record.row.po)) || (m.lookup && m.lookup.po) || ((m.reading || {}).fields || {}).po_number;
    var c = po && /^PO-/.test(po) && K.cases().filter(function (y) { return y.id === po; })[0];
    var top = '<header class="lh"><a class="back btn sm" href="#inbox/' + V.slot + '" aria-label="Back to the list">' + ico("arrow-left") + "</a>" + avatar(name(m.from), m.status === "quarantine" ? "bad big" : "big") + '<div class="grow"><h2 tabindex="-1" id="subject">' + esc(m.subject) + "</h2><p>" + esc(name(m.from)) + ", " + esc(m.sender || "") + '</p><div class="tags">' + badge(when(m.received)) + (x ? due(x.left) : "") + (c ? '<a class="badge accent" href="#orders/' + po + '">' + ico("package") + n(c.mails.length + c.strangers.length, "email") + " on " + po + "</a>" : "") + "</div></div>" +
      (K.isOpen(m) ? '<div class="hand">' + (mine ? btn("Put back", "drop", { id: m.id, sm: 1 }) : locked ? "" : btn("Take it", "take", { id: m.id, sm: 1, icon: "hand" })) +
        '<label><span class="sr">Hand to</span><select class="field sm" data-hand="' + m.id + '" data-k="hand"' + (locked && !K.isLead() ? " disabled" : "") + '><option value="">Hand to…</option>' + Object.keys(W0.users).filter(function (u) { return u !== S.as; }).map(function (u) { return '<option value="' + u + '">' + esc(K.person(u)) + "</option>"; }).join("") + "</select></label></div>" : "") + "</header>";
    if (h && K.isOpen(m)) top += '<div class="lock">' + ico("lock") + "<span>" + (mine ? "You have" : esc(K.person(h)) + " has") + " this until " + hhmm(m.claim.until * 1000) + "</span>" + (locked && K.isLead() ? btn("Take over", "take", { id: m.id, sm: 1 }) : "") + "</div>";
    return '<article class="sheet">' + top + '<div class="cols"><div class="lc">' + body(m) + read(m) + "</div>" + todo(m, locked) + "</div></article>";
  }

  // What is left to do with it, one main action.
  function act(icon, title, inner, acts, end) { return '<section class="do"><div class="in"><div class="dh">' + chip(icon, title) + (end || "") + "</div>" + inner + "</div>" + (acts ? '<div class="acts">' + acts + "</div>" : "") + "</section>"; }
  var LEAD = function () { return badge("Needs the lead", "warn", "user-round-check"); };
  function todo(m, locked) {
    if (m.status === "quarantine") {
      var known = W0.customers[m.domain] || W0.suppliers.indexOf(m.domain) >= 0;
      return act("shield-alert", "Held, not read by the model", doubts(m) + (K.isLead() ? "" : '<p class="hint">Only the operations lead can let it in' + (known ? "." : " or block the domain.") + "</p>"),
        btn("Keep it out", "keep-out", { main: 1, id: m.id, off: locked, icon: "ban" }) + btn("Let in without files", "let-in", { id: m.id, off: locked || !K.isLead(), icon: "log-in" }) + (known ? "" : btn("Block " + m.domain, "block", { id: m.id, off: locked || !K.isLead() })));
    }
    if (m.status === "awaiting") return replyBox(m, locked);
    if (m.status === "review") {
      var w = m.waits_on && S.mail[m.waits_on];
      if (w && K.isOpen(w)) return act("timer", "Waits for a decision on the order", '<p>The reply to <a href="#mail/' + w.id + '">' + esc(w.subject) + "</a> answers this one too.</p>");
      var later = K.mails().filter(function (y) { return y.status === "review" && (y.includes || []).indexOf(m.id) >= 0; })[0];
      if (later) return act("layers", "Part of a later request", '<p>Settled together with <a href="#mail/' + later.id + '">' + esc(later.subject) + "</a> from " + when(later.received) + ".</p>");
      var p = m.plan && K.settling(m.id, V.choice[m.id]);
      return unconfirmed(m) ? confirmBox(m, locked) : p ? settleBox(m, p, locked) : m.question ? questionBox(m, locked) : reviewBox(m, locked);
    }
    var done = doubts(m);
    if (m.resolved) done += '<p class="note">' + avatar(K.person(m.resolved.by), "sm") + "<span>" + esc(K.person(m.resolved.by)) + (m.resolved.note ? ": " + esc(m.resolved.note.replace(/^with (\S+)$/, function (_, i) { return "with " + ((S.mail[i] || {}).subject || i); })) : "") + "</span></p>";
    if (m.settled) done += '<div class="amount"><small>Order value</small><b>' + eur(m.settled.after) + "</b>" + (m.settled.before ? "<s>" + eur(m.settled.before) + "</s>" : "") + "</div>";
    if (m.draft) done += '<div class="sent"><small>Reply</small>' + esc(m.draft.text) + "</div>";
    return act(m.route === "error" ? "circle-x" : m.route === "skipped" || m.route === "archived" ? "archive" : "check", need(m), done);
  }
  function editor(m, text) { return '<label class="reply"><span>Reply to ' + esc(name(m.from)) + '</span><textarea class="field" data-text="' + m.id + '" data-k="text-' + m.id + '" rows="' + Math.min(10, Math.max(3, Math.ceil(text.length / 52) + 1)) + '">' + esc(text) + "</textarea></label>"; }
  function typed(m, base) { return V.text[m.id] != null ? V.text[m.id] : base; }
  function facts(m) { return m.status === "awaiting" ? m.draft.original : m.plan ? K.settling(m.id, V.choice[m.id]).s.text : m.question; }
  function problem(m) {
    var t = V.text[m.id], f = facts(m);
    return t == null || t.trim() === f ? null : !t.trim() ? "is empty" : C.checkReply(t, [f]);
  }
  function warn(why) { return '<p class="warn" role="alert" id="warn"' + (why ? "" : " hidden") + ">" + (why ? "This text " + esc(why) + "." : "") + "</p>"; }
  function toLead(m, locked) { return btn("Hand to " + K.person("tom"), "to-lead", { main: 1, id: m.id, off: locked || m.assigned === "tom", icon: "user-round-check" }); }

  function named(t) { t = t.replace(/\b[A-Z0-9]+(?:-[A-Z0-9]+)+\b/g, function (k) { return product(k); }); return up(t); }
  function settleBox(m, p, locked) {
    var s = p.s, plan = p.plan, choice = V.choice[m.id] || {}, lead = s.approver === "lead" && !K.isLead(), bad = problem(m);
    var title = { cancel: "Cancel " + plan.po, change: plan.locked ? plan.po + " can't be changed" : "Change " + plan.po, order: "Order " + plan.po }[plan.kind], isNew = plan.kind === "order";
    var priced = plan.lines.some(function (l) { return l.stated != null && l.stated !== l.list; });
    var out = distrust(m) + vouched(m) + why(plan.conflicts.map(function (c) { return named(c.text); }), true);
    if (plan.lines.length) out += '<div class="scroll" tabindex="0" role="region" aria-label="Order lines"><table class="lines"><thead><tr><th scope="col">Product</th>' + (isNew ? "" : '<th scope="col" class="r">Now</th>') + '<th scope="col" class="r">Asked</th><th scope="col" class="r">List</th>' + (priced ? '<th scope="col" class="r">In email</th>' : "") + "</tr></thead><tbody>" + plan.lines.map(function (l) {
      return "<tr><td><b>" + esc(l.name) + "</b>" + (l.free == null ? "" : '<span class="sub' + (l.short && !plan.locked ? " late" : "") + '">' + l.free + " in stock</span>") + "</td>" + (isNew ? "" : '<td class="r">' + l.from + "</td>") + '<td class="r' + (l.from !== l.to ? " strong" : "") + '">' + l.to + '</td><td class="r">' + l.list.toFixed(2) + "</td>" +
        (priced ? '<td class="r' + (l.stated != null && l.stated !== l.list ? " late" : "") + '">' + (l.stated == null ? "" : l.stated.toFixed(2)) + "</td>" : "") + "</tr>"; }).join("") + "</tbody></table></div>";
    var WORDS = { stock: { split: "Send what we have, the rest later", wait: "Wait and send it all together", trim: "Leave out what is missing" }, price: { list: "Our list price", stated: "The price in the email" } }, HEAD = { stock: "Missing stock", price: "Price" };
    Object.keys(plan.choices).forEach(function (k) {
      out += '<fieldset class="opts"><legend>' + HEAD[k] + "</legend>" + plan.choices[k].map(function (o) {
        var c = Object.assign({}, choice); c[k] = o;
        var r = K.settling(m.id, c).s, extra = [];
        if (k === "stock") extra.push(r.late.length ? "last parcel " + C.day(r.late[r.late.length - 1]) + ", after the date asked" : r.parcels.length > 1 ? n(r.parcels.length, "parcel") : r.parcels[0] && r.parcels[0].on ? "ships " + C.day(r.parcels[0].on) : "ships now");
        else if (r.given_away) extra.push(eur(r.given_away) + " below list");
        if (r.approver === "lead") extra.push("needs the lead");
        return '<label class="opt"><input type="radio" name="' + k + '" value="' + o + '" data-choice="' + m.id + '" data-k="' + k + "-" + o + '"' + (s.choice[k] === o ? " checked" : "") + (locked ? " disabled" : "") + "><span>" + WORDS[k][o] + (extra.length ? "<small>" + up(extra.join(", ")) + "</small>" : "") + "</span><b>" + eur(r.after) + "</b></label>";
      }).join("") + "</fieldset>";
    });
    if (!plan.locked) out += '<div class="amount"><small>Order value</small><b>' + eur(s.after) + "</b>" + (!isNew && s.before !== s.after ? "<s>" + eur(s.before) + "</s>" : "") + (s.why.length ? "<small>" + esc(up(s.why.join(", "))) + "</small>" : "") + "</div>";
    if (p.includes.length) out += '<p class="note">' + ico("layers") + "<span>Also answers " + p.includes.map(function (i) { return '<a href="#mail/' + i + '">' + esc(S.mail[i].subject) + "</a>"; }).join(" and ") + ".</span></p>";
    return act(plan.kind === "cancel" ? "ban" : "package", title, out + editor(m, typed(m, s.text)) + warn(bad), (lead ? toLead(m, locked) : btn(plan.locked ? "Send reply" : "Settle and send", "settle", { main: 1, id: m.id, off: locked || bad, icon: "send" })) + other(m, locked), s.why.length ? LEAD() : "");
  }
  function confirmBox(m, locked) {
    var bad = m.question && problem(m), to = V.spoke[m.id] || "";
    return act("phone", "Confirm the sender first", distrust(m) + "<p>" + (m.type === "payment_change" ? "No bank detail" : m.type === "invoice" ? "No bill" : "No order") + ' changes until somebody has spoken to them. Use a number you already have, not one from this email.</p><div class="confirm"><label>How<select class="field" data-k="how" id="how"' + (locked ? " disabled" : "") + ">" + opt("phone", "By phone", V.how) + opt("in_person", "In person", V.how) + '</select></label><label>Who you spoke to<input class="field" data-spoke="' + m.id + '" data-k="spoke" maxlength="80" autocomplete="off" value="' + esc(to) + '"' + (locked ? " disabled" : "") + '></label></div>' +
      (m.question ? editor(m, typed(m, m.question)) + warn(bad) + btn("Send reply and close", "ask", { id: m.id, off: locked || bad }) : ""), btn("Sender confirmed", "confirm", { main: 1, id: m.id, off: locked || !to.trim(), icon: "shield-check" }) + other(m, locked));
  }
  function questionBox(m, locked) {
    var bad = problem(m);
    return act("circle-help", "Something is missing", distrust(m) + issues(m) + editor(m, typed(m, m.question)) + warn(bad), btn("Send question", "ask", { main: 1, id: m.id, off: locked || bad, icon: "send" }) + other(m, locked));
  }
  function issues(m) { return why(m.issues.filter(function (i) { return i !== "asks to change an order"; }), true); }
  function risky(m) { return m.issues.some(function (i) { return /spoofed|payment details/.test(i); }); }
  function other(m, locked) {
    return '<label class="other"><span class="sr">Close another way</span><select class="field" data-close="' + m.id + '" data-k="close"' + (locked ? " disabled" : "") + '><option value="">Close another way…</option>' + (K.closeError(m.id, "handled") ? "" : '<option value="handled">I dealt with it myself</option>') + (risky(m) || K.closeError(m.id, "accepted") ? "" : '<option value="accepted">Accept as it is</option>') + '<option value="not_for_us">Not for us</option>' + (risky(m) ? "" : '<option value="blocked">Phishing</option>') + "</select></label>";
  }
  function reviewBox(m, locked) {
    var r = risky(m);
    return act(r ? "shield-alert" : "scale", r ? "Don't trust this one yet" : "Needs a decision", vouched(m) + (r ? doubts(m) + '<p class="note">' + ico("phone") + "<span>Check by phone, on a number you already have.</span></p>" : issues(m)), btn(r ? "It's phishing" : "I dealt with it", r ? "phish" : "handled", { main: 1, id: m.id, off: locked, icon: r ? "ban" : "check" }) + other(m, locked));
  }
  function replyBox(m, locked) {
    var d = m.draft, lead = d.approver === "lead" && !K.isLead(), bad = problem(m), rec = m.record && m.record.row;
    var what = !rec ? null : m.route === "quotes" ? ["Quote", eur(rec.amount)] : m.route === "orders" ? ["Order, all in stock", eur(rec.total)] : m.route === "support" ? ["Ticket opened", up(rec.priority) + " priority"] : null;
    return act("reply", "Reply to approve", doubts(m) + (what ? '<div class="amount"><small>' + what[0] + "</small><b>" + esc(what[1]) + "</b></div>" : "") + editor(m, typed(m, d.text)) + warn(bad), (lead ? toLead(m, locked) : btn("Approve and send", "approve", { main: 1, id: m.id, off: locked || bad, icon: "send" })) + btn("Discard", "discard", { id: m.id, off: locked || lead }), d.approver === "lead" ? LEAD() : "");
  }
  function read(m) {
    var r = m.reading, f = (r && r.fields) || {}, run = paths()[m.id];
    var words = { po_number: "PO", ship_to: "Deliver to", requested_date: "Wanted by", total: "Total", issue: "Problem", urgency: "Urgency", invoice_number: "Invoice", amount: "Amount", due: "Due", customer_ask: "Asks for" };
    var known = Object.keys(words).filter(function (k) { return f[k] != null; }).map(function (k) { return "<div><dt>" + words[k] + "</dt><dd>" + esc(String(f[k]).replace(/_/g, " ")) + "</dd></div>"; }).join("");
    return '<details class="how"><summary>' + ico("bot") + "<b>How it was read</b>" + (r ? badge(Math.round(r.confidence * 100) + "% sure", r.confidence >= S.settings.confidence_threshold ? "good" : "warn") : "") + ico("chevron-right") + "</summary>" + (r ? '<dl class="sum"><div><dt>Read as</dt><dd>' + esc(up(String(r.type).replace(/_/g, " "))) + "</dd></div><div><dt>Summary</dt><dd>" + esc(r.summary) + "</dd></div>" + known + "</dl>" : "<p>The model never saw this email.</p>") +
      (m.draft && m.draft.rejected ? "<p>The first draft was replaced: it " + esc(m.draft.rejected) + ".</p>" : "") +
      (run ? '<p class="path">' + run.path.map(function (x) { return '<a class="badge" href="#node/' + window.Workflows.slug(x) + '">' + esc(x) + "</a>"; }).join("") + "</p>" : "") + "</details>";
  }
  var pathCache;
  function paths() { if (!pathCache) { pathCache = {}; K.run().forEach(function (r) { pathCache[r.id] = r; }); } return pathCache; }

  // ---------- orders ----------
  function ordersPage() {
    var tabs = [["cases", "By order"], ["deliveries", "Deliveries"], ["Orders", "Orders sheet"], ["HubSpot deals", "Quotes"], ["Helpdesk tickets", "Tickets"], ["AP inbox", "Invoices"], ["Review", "Review sheet"]], open = K.cases().filter(function (c) { return c.open.length; }).length;
    return head("Orders", n(K.orders().length, "order") + " logged, " + open + " with open mail") + seg(tabs.map(function (t) { return [t[1], t[0] === "cases" ? "#orders" : t[0] === "deliveries" ? "#deliveries" : "#sheets/" + encodeURIComponent(t[0]), V.ordersTab === t[0]]; }), "Orders") + (V.ordersTab === "cases" ? casesView() : V.ordersTab === "deliveries" ? deliveriesView() : sheet(V.ordersTab));
  }
  var STATE = { New: "accent", Picking: "warn", Shipped: "good", Delivered: "good", Cancelled: "bad" };
  function state(s) { return { html: badge(s, STATE[s]), text: s }; }
  function sheet(tab) {
    var of = function (r) { return K.mails().filter(function (m) { return m.route === r; }); };
    var subject = function (m, sub) { return { html: '<a class="two" href="#mail/' + m.id + '"><b>' + esc(m.subject) + '</b><span class="sub">' + esc(sub) + "</span></a>" }; };
    var rows = {
      "Orders": K.orders().map(function (o) { return { PO: { html: '<a class="two" href="#orders/' + encodeURIComponent(o.po) + '"><b>' + esc(o.po) + '</b><span class="sub">' + esc(o.customer) + "</span></a>" }, Status: state(o.status), Items: { html: goods(o.items) }, "Waiting for stock": { html: o.later ? C.parseLater(o.later).map(function (x) { return x.qty + " on " + C.day(x.eta); }).join(", ") : "" }, "Deliver to": o.ship_to || "", Total: o.total }; }),
      "HubSpot deals": of("quotes").map(function (m) { var r = m.record.row; return { Quote: subject(m, r.name), Stage: { html: badge(r.stage, "accent") }, Company: r.company, Amount: r.amount }; }),
      "Helpdesk tickets": of("support").map(function (m) { var r = m.record.row; return { Ticket: subject(m, r.requester), PO: r.po, Problem: up(String(r.issue).replace(/_/g, " ")), Priority: { html: badge(up(r.priority), r.priority === "high" ? "bad" : "") } }; }),
      "AP inbox": of("accounts").map(function (m) { var r = m.record.row; return { Invoice: subject(m, r.invoice), Supplier: r.supplier, Due: r.due ? C.day(r.due) : "", Amount: r.amount }; }),
      "Review": of("review").map(function (m) { return { Email: subject(m, m.sender), Why: up(m.issues.join("; ")), State: { html: needBadge(m) } }; }),
    }[tab] || [];
    var t = { "Orders": ["package", "Orders sheet"], "HubSpot deals": ["badge-euro", "Quotes in HubSpot"], "Helpdesk tickets": ["life-buoy", "Tickets"], "AP inbox": ["receipt-text", "Supplier invoices"], "Review": ["scale", "Review sheet"] }[tab] || ["table-2", tab];
    return card(t[0], t[1], table(rows), '<span class="muted">' + rows.length + "</span>");
  }
  function product(k) { return own(W0.products, k) ? W0.products[k].name : k; }
  function goods(items) { return C.parseItems(items).map(function (l) { return '<span class="sub">' + l.qty + " × " + esc(product(l.sku)) + "</span>"; }).join(""); }
  function table(rows) {
    if (!rows.length) return empty("No rows yet", "", "table-2");
    var cols = Object.keys(rows[0]), right = {};
    cols.forEach(function (c) { right[c] = typeof rows[0][c] === "number" || (rows[0][c] && rows[0][c].num); });
    return '<div class="scroll" tabindex="0" role="region" aria-label="' + cols[0] + ' table"><table><thead><tr>' + cols.map(function (c) { return '<th scope="col"' + (right[c] ? ' class="r"' : "") + ">" + c + "</th>"; }).join("") + "</tr></thead><tbody>" + rows.map(function (r) {
      return "<tr>" + cols.map(function (c) { var v = r[c]; return typeof v === "number" ? '<td class="r">' + (/Total|Amount/.test(c) ? v.toFixed(2) : v) + "</td>" : v && v.num ? '<td class="r">' + v.num + "</td>" : "<td>" + (v && v.html != null ? v.html : esc(v)) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table></div>";
  }
  function caseName(c) { return c.po || (S.mail[c.mails[0]] || {}).subject; }
  function casesView() {
    var all = K.cases(), words = V.q.toLowerCase().split(/\s+/).filter(Boolean);
    var list = all.filter(function (c) { var hay = (caseName(c) + " " + c.customer).toLowerCase(); return words.every(function (w) { return hay.indexOf(w) >= 0; }); });
    var cur = all.filter(function (c) { return c.id === (V.po || (all[0] || {}).id); })[0];
    return '<div class="split' + (V.po ? " reading" : "") + '"><section class="olist card flush" aria-label="Orders"><div class="card-head"><label class="search"><span class="sr">Find an order</span>' + ico("search") + '<input class="field" id="q" data-k="q" type="search" placeholder="Find a PO or customer" value="' + esc(V.q) + '"></label></div>' + (list.length ? "<ul>" + list.map(function (c) {
      return '<li><a class="row" href="#orders/' + encodeURIComponent(c.id) + '" data-k="case-' + esc(c.id) + '"' + (cur === c ? ' aria-current="true"' : "") + '><span class="tile">' + ico(c.po ? "package" : "mail") + '</span><span class="txt"><span class="l1"><b>' + esc(caseName(c)) + "</b>" + (c.order ? badge(c.order.status, STATE[c.order.status]) : badge(c.po ? "Not logged" : "No order yet")) + '</span><span class="l2">' + esc(c.customer || "Unknown customer") + '</span><span class="l3"><small>' + n(c.mails.length + c.strangers.length, "email") + "</small>" + (c.open.length ? "<small class=\"strong\">" + c.open.length + " open</small>" : "") + "</span></span></a></li>"; }).join("") + "</ul>" : empty("No match", "", "search")) + '</section><div class="stack">' + (cur ? caseView(cur) : '<section class="card">' + empty("No such order", '<a href="#orders">Back to orders</a>', "package") + "</section>") + "</div></div>";
  }
  // ---------- deliveries: what waits for each, and what happens when one moves ----------
  function plus(iso, days) { return new Date(Date.parse(iso) + days * 864e5).toISOString().slice(0, 10); }
  function deliveriesView() {
    var all = K.deliveries(), cur = all.filter(function (d) { return d.id === V.arg; })[0] || (V.arg ? null : all.filter(function (d) { return d.promised; })[0] || all[0]);
    return '<div class="split' + (V.arg ? " reading" : "") + '"><section class="olist card flush" aria-label="Deliveries"><div class="card-head">' + chip("truck", "On the way") + '<div class="end muted">' + all.length + "</div></div>" + (all.length ? "<ul>" + all.map(function (d) {
      return '<li><a class="row" href="#deliveries/' + encodeURIComponent(d.id) + '" data-k="del-' + esc(d.id) + '"' + (cur && cur.id === d.id ? ' aria-current="true"' : "") + '><span class="tile">' + ico("truck") + '</span><span class="txt"><span class="l1"><b>' + esc(d.name) + "</b>" + badge(C.day(d.eta)) + '</span><span class="l2">' + C.units(d.qty) + '</span><span class="l3"><small>' + (d.promised ? d.promised + " promised" : "None promised") + "</small>" + (d.undecided.length ? '<small class="strong">' + d.undecided.length + " to decide</small>" : "") + "</span></span></a></li>"; }).join("") + "</ul>" : empty("Nothing on the way", "", "truck")) + '</section><div class="stack">' + (cur ? deliveryView(cur) : '<section class="card">' + empty("No such delivery", '<a href="#deliveries">Back to deliveries</a>', "truck") + "</section>") + "</div></div>";
  }
  function deliveryView(d) {
    var to = V.eta && V.eta.id === d.id ? V.eta.to : d.eta, m = to !== d.eta ? K.moving(d.sku, d.eta, to) : null, ok = m && !m.error, told = ok ? m.changes.filter(function (c) { return c.to; }).length : 0;
    var quick = [[2, "2 days later"], [7, "1 week later"], [14, "2 weeks later"]].map(function (q) { var day = plus(d.eta, q[0]); return '<button type="button" class="btn sm' + (day === to ? " on" : "") + '" data-act="eta" data-id="' + esc(d.id) + '" data-to="' + day + '" aria-pressed="' + (day === to) + '" data-k="eta-' + q[0] + '">' + q[1] + "</button>"; }).join("");
    var out = '<section class="card case"><div class="caseh"><a class="back btn sm" href="#deliveries" aria-label="Back to deliveries">' + ico("arrow-left") + '</a><div class="grow"><h2>' + esc(d.name) + "</h2><p>" + C.units(d.qty) + " on " + C.day(d.eta) + '</p></div></div><div class="cover"><div class="fillbar" role="img" aria-label="' + d.promised + " of " + C.units(d.qty) + ' promised to orders"><i data-w="' + (d.qty ? Math.min(1, d.promised / d.qty) : 0) + '"></i></div><p><span><i class="dot"></i>' + d.promised + ' promised</span><span class="muted">' + Math.max(0, d.qty - d.promised) + ' free</span></p></div><div class="when"><label><b>Arrives on</b><input class="field" type="date" id="eta" data-k="eta" data-eta="' + esc(d.id) + '" value="' + esc(to) + '"></label><div class="quick">' + quick + "</div></div>" + (m && m.error ? '<p class="note bad" role="alert">' + ico("triangle-alert") + "<span>" + esc(up(m.error)) + ".</span></p>" : "") + "</section>";
    var rows = ok ? m.changes : d.waiting.map(function (w) { return { po: w.po, customer: w.customer, qty: w.qty, was: d.eta, requested: w.requested }; });
    var kept = ok ? d.waiting.filter(function (w) { return !m.changes.some(function (c) { return c.po === w.po; }); }) : [];
    out += card("package", ok ? "Who has to know" : "Orders that wait for it", rows.length || kept.length ? '<ul class="affected">' + rows.map(function (c) {
      return '<li><div class="ah"><a href="#orders/' + encodeURIComponent(c.po) + '"><b>' + esc(c.po) + "</b></a><small>" + esc(c.customer) + ", " + C.units(c.qty) + '</small></div><p class="hop"><span class="badge">' + C.day(c.was) + "</span>" + (c.now ? ico("arrow-right") + badge(C.day(c.now), c.now > c.was ? "warn" : "good") : "") + (c.now && c.requested ? badge(c.missed ? "Wanted by " + C.day(c.requested) : "Still in time", c.missed ? "bad" : "good") : "") + "</p>" + (c.now ? c.text ? '<div class="well reply"><small>To ' + esc(c.to) + "</small><p>" + esc(c.text) + "</p></div>" : '<p class="note">' + ico("phone") + "<span>No email on this order. Call them.</span></p>" : "") + "</li>"; }).join("") +
      kept.map(function (w) { return '<li><div class="ah"><a href="#orders/' + encodeURIComponent(w.po) + '"><b>' + esc(w.po) + "</b></a><small>" + esc(w.customer) + ", " + C.units(w.qty) + '</small></div><p class="hop">' + badge("Same day, from another delivery", "good") + "</p></li>"; }).join("") + "</ul>" : empty(ok ? "Nobody has to know" : "No order waits for it", "", "check"), rows.length ? '<span class="muted">' + rows.length + "</span>" : "");
    if (d.undecided.length) out += card("scale", "Still to decide", '<ul class="affected">' + d.undecided.map(function (id) { return '<li class="slim"><a href="#mail/' + id + '"><b>' + esc(S.mail[id].subject) + '</b></a><small class="grow">' + when(S.mail[id].received) + "</small>" + needBadge(S.mail[id]) + "</li>"; }).join("") + "</ul>", '<span class="muted">' + d.undecided.length + "</span>");
    if (ok) out += '<div class="movebar card">' + '<div class="grow"><b>' + C.day(d.eta) + " to " + C.day(to) + "</b><small>" + n(m.changes.length, "order") + ", " + n(told, "reply", "replies") + "</small></div>" + btn("Cancel", "eta", { id: d.id }) + btn(told ? "Move it and send " + n(told, "reply", "replies") : "Move it", "move", { main: 1, id: d.id, icon: told ? "send" : "check" }) + "</div>";
    return out;
  }
  var STEPS = [["New", "package"], ["Picking", "store"], ["Shipped", "truck"], ["Delivered", "check"]];
  function caseView(c) {
    var ev = c.mails.concat(c.strangers).map(function (id) { var m = S.mail[id]; return { at: Date.parse(m.received), m: m, apart: c.strangers.indexOf(id) >= 0 }; });
    if (c.order && c.order.shipped) ev.push({ at: Date.parse(c.order.shipped + "T16:00:00Z"), i: "truck", t: "Shipped with " + c.order.carrier, d: "Tracking " + c.order.tracking });
    S.log.concat(D.day.audit).forEach(function (a) { if (a.target === "order:" + c.po && a.action === "order.moved") ev.push({ at: a.at * 1000, i: "truck", t: "Delivery day moved by " + K.person(a.actor), d: a.detail }); if (a.target === "order:" + c.po && a.action === "order.settled") ev.push({ at: a.at * 1000, i: "check", t: "Settled by " + K.person(a.actor), d: a.local ? a.detail : eur(a.detail.before) + " to " + eur(a.detail.after) }); });
    ev.sort(function (a, b) { return a.at - b.at; });
    var o = c.order, lines = o ? C.parseItems(o.items) : [], late = o ? C.parseLater(o.later) : [], next = c.open.filter(function (i) { return c.strangers.indexOf(i) < 0; }).pop(), at = o ? STEPS.map(function (s) { return s[0]; }).indexOf(o.status) : -1;
    var facts = o ? [["map-pin", "Deliver to", o.ship_to], ["calendar-days", "Wanted by", o.requested && C.day(o.requested)], ["truck", "Tracking", o.tracking]].filter(function (f) { return f[2]; }) : [];
    return '<section class="card case"><div class="caseh"><a class="back btn sm" href="#orders" aria-label="Back to orders">' + ico("arrow-left") + '</a><div class="grow"><h2>' + esc(caseName(c)) + "</h2><p>" + esc(c.customer || "Unknown customer") + "</p></div>" + (c.complaints > 1 ? badge(c.complaints + " complaints", "bad", "triangle-alert") : "") + (next ? '<a class="btn primary" href="#mail/' + next + '">Open the request' + ico("arrow-right") + "</a>" : "") + "</div>" +
      (at >= 0 ? '<ol class="track">' + STEPS.map(function (s, i) { return '<li class="' + (i <= at ? "done" : "") + '"' + (i === at ? ' aria-current="step"' : "") + '><span class="ico">' + ico(s[1]) + "</span>" + s[0] + "</li>"; }).join("") + "</ol>" : o ? badge(o.status, STATE[o.status]) : "") +
      (facts.length ? '<div class="facts">' + facts.map(function (f) { return '<div class="well">' + ico(f[0]) + "<span><small>" + f[1] + "</small><b>" + esc(f[2]) + "</b></span></div>"; }).join("") + "</div>" : "") + "</section>" +
      (lines.length ? card("list-checks", "Products", table(lines.map(function (l) { var w = late.filter(function (x) { return x.sku === l.sku; })[0]; return { Product: { html: "<b>" + esc(product(l.sku)) + "</b>" }, Stock: { html: o.status === "Shipped" || o.status === "Delivered" ? badge("Shipped", "good") : w ? badge(w.qty + " to come, " + C.day(w.eta), "warn") : badge("Set aside", "accent") }, Quantity: l.qty, "Unit price": { num: l.unit_price.toFixed(2) } }; })), '<span class="total">' + eur(o.total) + "</span>") : "") +
      card("message-square", "What happened", '<ol class="line">' + ev.map(function (e) {
        var iso = new Date(e.at).toISOString(), time = "<time>" + C.day(iso) + ", " + hhmm(iso) + "</time>";
        if (!e.m) return '<li><span class="ico">' + ico(e.i) + "</span><div><b>" + esc(e.t) + "</b><p>" + esc(e.d || "") + "</p></div>" + time + "</li>";
        return '<li><span class="ico' + (e.apart ? " bad" : "") + '">' + ico(e.apart ? "shield-alert" : "mail") + '</span><div><a href="#mail/' + e.m.id + '"><b>' + esc(e.m.subject) + "</b></a><p>" + esc(name(e.m.from)) + ": " + esc(e.m.summary || e.m.flags[0] || "") + "</p>" + (e.apart ? badge("Kept apart: " + (e.m.route === "quarantine" || risky(e.m) ? "sender not proven" : e.m.released && !e.m.released.confirmed ? "sender not confirmed" : "from another customer"), "bad") : needBadge(e.m)) + "</div>" + time + "</li>";
      }).join("") + "</ol>");
  }

  // ---------- shift ----------
  // How many emails are still open if this split is worked through.
  function burn(p, now) {
    var ends = p.items.map(function (x) { return p.plan.end[x.id]; }).filter(Boolean).sort(function (a, b) { return a.end - b.end; });
    if (!ends.length) return empty("Nothing to work through");
    var total = p.items.length, last = Math.max(ends[ends.length - 1].end, now + 3600000), W = window.innerWidth < 760 ? 330 : 640, H = 190, X = function (t) { return 34 + (t - now) / (last - now) * (W - 50); }, Y = function (c) { return 16 + (1 - c / total) * (H - 46); };
    var d = "M" + X(now) + " " + Y(total), pts = "", c = total;
    ends.forEach(function (e, i) {
      c--;
      var x = X(e.end), y = Y(c), tip = hhmm(e.end) + ", " + c + " open" + (e.late ? ", late" : ""), tw = tip.length * 6.6 + 18, tx = Math.min(W - tw - 2, Math.max(2, x - tw / 2)), from = i ? (X(ends[i - 1].end) + x) / 2 : 34, to = i < ends.length - 1 ? (x + X(ends[i + 1].end)) / 2 : W;
      d += " L" + x.toFixed(1) + " " + y.toFixed(1);
      pts += '<g class="pt"><rect class="hit" x="' + from + '" y="0" width="' + Math.max(1, to - from) + '" height="' + H + '"/><circle class="' + (e.late ? "late" : "") + '" cx="' + x + '" cy="' + y + '" r="4"/><g class="tip"><rect x="' + tx + '" y="' + Math.max(0, y - 38) + '" width="' + tw + '" height="26" rx="8"/><text x="' + (tx + tw / 2) + '" y="' + (Math.max(0, y - 38) + 17) + '">' + tip + "</text></g></g>";
    });
    var ticks = ""; for (var t = Math.ceil(now / 900000) * 900000, step = 900000 * Math.ceil((last - now) / 900000 / (W < 400 ? 3 : 6)); t <= last; t += step) ticks += '<text class="ax" x="' + X(t) + '" y="' + (H - 6) + '">' + hhmm(t) + "</text>";
    var rows = [total, Math.round(total / 2), 0].map(function (v) { return '<path class="gl" d="M34 ' + Y(v) + "H" + (W - 8) + '"/><text class="ax l" x="24" y="' + (Y(v) + 4) + '">' + v + "</text>"; }).join("");
    return '<svg class="area" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Open emails from ' + total + " now to " + c + " at " + hhmm(ends[ends.length - 1].end) + '"><defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop class="s1" stop-opacity=".3"/><stop offset="1" class="s2" stop-opacity="0"/></linearGradient></defs>' + rows + ticks + '<path fill="url(#ga)" d="' + d + " V" + Y(0) + " H" + X(now) + 'Z"/><path class="ln" d="' + d + '"/>' + pts + "</svg>";
  }
  function shiftPage() {
    var p = K.shift(), now = K.now(), item = {}, ends = [now + 3600000], ticks = "", work = 0, users = Object.keys(W0.users), here = users.filter(function (u) { return S.away.indexOf(u) < 0; }).length;
    p.items.forEach(function (x) { item[x.id] = x; work += x.effort; if (p.plan.end[x.id]) ends.push(p.plan.end[x.id].end); });
    var last = Math.max.apply(null, ends), wide = last - now, step = 900000 * Math.ceil(wide / 900000 / 5);
    for (var t = Math.ceil(now / 900000) * 900000; t < now + wide * 0.96; t += step) ticks += '<span data-x="' + (t - now) / wide + '">' + hhmm(t) + "</span>";
    var dealt = p.items.every(function (x) { return !p.plan.who[x.id] || S.mail[x.id].assigned === p.plan.who[x.id]; }), today = new Date(now).toISOString().slice(0, 10), pastDue = p.items.filter(function (x) { return x.left < 0; }).length;
    var out = head("Shift", n(p.items.length, "open email") + " between " + n(here, "person", "people")) +
      '<div class="grid g4">' + kpi("Open", p.items.length, "", pastDue ? badge(pastDue + " late now", "bad") : badge("None late", "good")) + kpi("Late with this split", p.plan.late, "bad", p.plan.nobody.length ? badge(p.plan.nobody.length + " with nobody", "bad") : "") + kpi("Work left", span(work), "warn", "") + kpi("On shift", here + " of " + users.length, "good", here < users.length ? badge(users.length - here + " away") : "") + "</div>";
    out += '<div class="grid g-side even"><section class="card"><div class="card-head">' + chip("activity", "Open mail with this split") + "</div>" + burn(p, now) + '</section><section class="card hero"><span class="badge">' + (dealt ? "Handed out" : "Ready to hand out") + "</span><h2>" + n(Object.keys(p.plan.who).length, "email") + ", " + n(here, "person", "people") + '</h2><p class="huge">' + (p.items.length && Object.keys(p.plan.end).length ? hhmm(Math.max.apply(null, Object.keys(p.plan.end).map(function (k) { return p.plan.end[k].end; }))) : hhmm(now)) + "<small>all answered</small></p>" + btn(dealt ? "Handed out" : "Hand out this split", "deal", { off: !K.isLead() || dealt, icon: dealt ? "check" : "users-round" }) + (K.isLead() ? "" : "<p>Only the operations lead hands out the mail.</p>") + "</section></div>";
    out += '<section class="card flush"><div class="card-head">' + chip("users-round", "Who takes what") + '</div><div class="lanes"><div class="ticks" aria-hidden="true">' + ticks + "</div>" + users.map(function (u) {
      var gone = S.away.indexOf(u) >= 0, pile = p.plan.piles[u] || [], without = gone ? null : K.shift(S.away.concat(u)).plan.late;
      return '<section class="lane" aria-label="' + esc(K.person(u)) + '"><div class="ln">' + avatar(K.person(u)) + "<div><h3>" + esc(K.person(u)) + "</h3><p>" + (gone ? "Away" : n(pile.length, "email") + ", " + span(pile.reduce(function (s, x) { return s + item[x.id].effort; }, 0))) + "</p>" + (without != null && without > p.plan.late ? "<p>" + without + " late if away</p>" : "") + '<label class="switch"><input type="checkbox" role="switch" data-away="' + u + '" data-k="away-' + u + '"' + (gone ? " checked" : "") + (K.isLead() || u === S.as ? "" : " disabled") + '><i></i>Away</label></div></div><ol class="bars">' + pile.map(function (x) {
        var m = S.mail[x.id];
        return '<li class="' + (x.late ? "over" : "") + '" data-x="' + (x.start - now) / wide + '" data-w="' + (x.end - x.start) / wide + '"><a href="#mail/' + x.id + '" title="' + esc(m.subject) + '"><b>' + esc(m.subject) + "</b><span>" + hhmm(x.start) + (x.late ? " late" : "") + "</span></a></li>"; }).join("") + "</ol></section>";
    }).join("") + "</div></section>";
    if (p.plan.nobody.length) out += '<p class="note bad">' + ico("triangle-alert") + "<span>Nobody here can take " + p.plan.nobody.map(function (i) { return '<a href="#mail/' + i + '">' + esc(S.mail[i].subject) + "</a>"; }).join(", ") + ".</span></p>";
    return out + card("clock", "By due time", table(p.items.map(function (x) {
      var m = S.mail[x.id], d = new Date(x.due).toISOString(), to = p.plan.who[x.id];
      return { Email: { html: '<a class="two" href="#mail/' + x.id + '"><b>' + esc(m.subject) + '</b><span class="sub">' + esc(name(m.from)) + "</span></a>" }, Due: { html: "<b>" + hhmm(x.due) + "</b>" + (d.slice(0, 10) === today ? "" : '<span class="sub">' + C.day(d) + "</span>") }, "Time left": { html: due(x.left) }, Needs: { html: needBadge(m) }, "Goes to": { html: to ? '<span class="per">' + avatar(K.person(to), "sm") + esc(K.person(to)) + "</span>" : badge("Nobody", "bad") }, "Has it open": K.holder(m) ? K.person(K.holder(m)) : "" };
    })));
  }

  // ---------- rules ----------
  var KINDS = { purchase_order: "New order", order_change: "Order change", quote_request: "Quote request", support: "Complaint or question", order_status: "Where is my order", invoice: "Supplier invoice" };
  function ruleParts(r) {
    var w = r.when, t = r.then, a = [], b = [];
    if (w.type) a.push(KINDS[w.type] || w.type);
    if (w.customer) a.push("From " + (own(S.customers, w.customer) ? S.customers[w.customer].name : w.customer));
    if (w.domain) a.push("From " + w.domain);
    if (w.over != null) a.push("Over EUR " + w.over);
    if (w.sku) a.push(product(w.sku));
    if (w.words) a.push("Says " + w.words.split(",").map(function (x) { return "“" + x.trim() + "”"; }).join(" or "));
    if (t.hold) b.push("Wait for a person");
    if (t.lead) b.push("The lead approves");
    if (t.assign) b.push("Give to " + K.person(t.assign));
    if (t.first) b.push("Put first");
    return [a, b];
  }
  function flow(r) { var p = ruleParts(r), tags = function (l, tone) { return l.map(function (x) { return '<span class="tag ' + tone + '">' + esc(x) + "</span>"; }).join(""); }; return '<div class="flow"><div><small>When</small>' + tags(p[0], "") + '</div><span class="to" aria-hidden="true">' + ico("arrow-right") + "</span><div><small>Then</small>" + tags(p[1], "accent") + "</div></div>"; }
  function rulesPage() {
    var sg = K.suggestion(), cur = V.rule, live = S.rules.filter(function (r) { return r.state === "live"; }).length;
    return head("Rules", live + " live", cur ? "" : btn("New rule", "rule-new", { main: 1, icon: "plus" })) + '<div class="rules' + (cur ? " editing" : "") + '"><div class="stack">' + (sg && sg.status !== "applied" ? suggest(sg) : "") + (S.rules.length ? '<ul class="rlist">' + S.rules.map(function (r) {
      var hits = K.tryRule(r).rows.length;
      return '<li class="card' + (cur && cur.id === r.id ? " on" : "") + '"><div class="rh"><h2>' + esc(r.name) + "</h2>" + badge({ live: "Live", trial: "On trial", off: "Off" }[r.state], { live: "good", trial: "warn" }[r.state]) + "</div>" + flow(r) + '<div class="rf"><small>' + (hits ? "Matched " + n(hits, "email") : "No match yet") + "</small>" + btn("Edit", "rule-edit", { id: r.id, sm: 1, icon: "pencil" }) + "</div></li>"; }).join("") + "</ul>" : '<section class="card">' + empty("No rules yet", "", "list-filter") + "</section>") + "</div>" + (cur ? ruleForm(cur) : "") + "</div>";
  }
  function suggest(sg) {
    var extra = {}; extra[sg.domain] = { name: sg.name, hubspot_id: "new", terms: "Net 30" };
    var a = K.run(), b = K.run({ customers: Object.assign({}, W0.customers, extra) });
    var rows = a.map(function (r, i) { return [r, b[i]]; }).filter(function (x) { return x[0].msg.domain === sg.domain; });
    return '<section class="card flush sugg" id="sugg"><div class="card-head">' + avatar(sg.name, "big") + '<div class="grow"><h2>Add ' + esc(sg.name) + " as a customer?</h2><p>" + esc(K.person(sg.evidence[0].resolved.by)) + " accepted " + n(sg.evidence.length, "order") + " from " + esc(sg.domain) + '</p></div><div class="acts">' + btn("Not now", "customer-no", { off: !K.isLead() }) + btn("Add customer", "customer-add", { main: 1, off: !K.isLead(), icon: "plus" }) + '</div></div><ul class="moves">' + rows.map(function (x) {
      return '<li><a href="#mail/' + x[0].id + '">' + esc(x[0].msg.subject) + "</a><span>" + badge(PLACES[x[0].route], "warn") + ico("arrow-right") + badge(PLACES[x[1].route], "good") + "</span></li>"; }).join("") + "</ul>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead adds customers.</p>') + "</section>";
  }
  function opt(v, label, cur) { return '<option value="' + esc(v) + '"' + (String(cur == null ? "" : cur) === String(v) ? " selected" : "") + ">" + esc(label) + "</option>"; }
  function tried(r) {
    var c = K.clean(r), errors = K.ruleErrors(c), t = errors.length ? null : K.tryRule(c);
    return { ok: !!t, html: t ? "<h3>" + (t.rows.length ? "Matches " + t.rows.length + " of " + n(t.seen, "email") + ", changes " + t.changed : "Matches none of " + n(t.seen, "email")) + '</h3><div class="meter"><i data-w="' + t.rows.length / Math.max(1, t.seen) + '"></i></div><ul>' + t.rows.map(function (x) { return '<li><a href="#mail/' + x.id + '">' + esc(x.subject) + "</a><small>" + esc(up(x.did.join(", ") || "no change")) + "</small></li>"; }).join("") + "</ul>" : '<p class="hint">Still needs ' + esc(errors.join(", ")) + ".</p>" };
  }
  function ruleForm(r) {
    var t = tried(r), live = r.state === "live", may = K.isLead() || !live;
    var pick = function (label, k, opts) { return "<label>" + label + '<select class="field" data-when="' + k + '" data-k="w-' + k + '">' + opt("", "Any", r.when[k]) + opts.map(function (o) { return opt(o[0], o[1], r.when[k]); }).join("") + "</select></label>"; };
    var tick = function (label, k) { return '<label class="switch"><input type="checkbox" role="switch" data-then="' + k + '" data-k="t-' + k + '"' + (r.then[k] ? " checked" : "") + "><i></i>" + label + "</label>"; };
    return '<form class="card rform"><div class="dh">' + chip("list-filter", r.id ? "Edit rule" : "New rule") + '<button type="button" class="btn sm icon" data-act="rule-no" aria-label="Close">' + ico("x") + '</button></div><label>Name<input class="field" data-rname data-k="rname" maxlength="80" value="' + esc(r.name) + '"></label><fieldset><legend>When the email is</legend>' + pick("Kind", "type", Object.keys(KINDS).map(function (k) { return [k, KINDS[k]]; })) + pick("Customer", "customer", Object.keys(S.customers).map(function (k) { return [k, S.customers[k].name]; })) +
      pick("Product", "sku", Object.keys(W0.products).map(function (k) { return [k, W0.products[k].name]; })) + '<label>Worth over, EUR<input class="field" type="number" min="0" data-when="over" data-k="w-over" value="' + (r.when.over == null ? "" : r.when.over) + '"></label><label class="full">Says one of these, separated by commas<input class="field" data-when="words" data-k="w-words" maxlength="200" value="' + esc(r.when.words || "") + '"></label></fieldset><fieldset><legend>Then</legend>' +
      tick("Wait for a person", "hold") + tick("The lead approves the reply", "lead") + tick("Put it first", "first") + '<label>Give it to<select class="field" data-then="assign" data-k="t-assign">' + opt("", "Nobody in particular", r.then.assign) + Object.keys(W0.users).map(function (u) { return opt(u, K.person(u), r.then.assign); }).join("") + "</select></label></fieldset>" +
      '<div class="tried well" id="tried" aria-live="polite">' + t.html + "</div>" +
      '<div class="acts" id="racts">' + btn(live ? "Save" : "Save and go live", "rule-live", { main: 1, off: !t.ok || !K.isLead() }) + (live ? "" : btn("Save as trial", "rule-trial", { off: !t.ok })) + (r.id && r.state !== "off" ? btn("Switch off", "rule-off", { off: !may }) : "") + (r.id ? btn("Remove", "rule-drop", { off: !may }) : "") + "</div>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead takes a rule live.</p>') + "</form>";
  }

  // ---------- addresses ----------
  function mostUrgent() { var q = queue()[0]; return q ? q.m.id : null; }
  function own(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function route() {
    var raw = location.hash.replace(/^#/, ""), at = raw.split("?"), q = at[1] || "", p = at[0].split("/").map(function (x) { try { return decodeURIComponent(x); } catch (e) { return x; } }), arg = p.slice(1).join("/") || null;
    var as = (q.match(/(?:^|&)as=(\w+)/) || [])[1], acc = (q.match(/(?:^|&)accept=([\w,-]+)/) || [])[1];
    if (as && own(W0.users, as)) S.as = as;
    V.bulk = false; V.pane = false;
    var slot = function (s) { V.view = "mail"; V.slot = s; V.id = mostUrgent(); }, admin = function (t) { V.view = "admin"; V.arg = t; };
    var go = {
      "": function () { slot("todo"); },
      inbox: function () { slot(SLOTS.some(function (s) { return s[0] === arg; }) ? arg : "todo"); },
      mail: function () {
        V.view = "mail"; V.id = arg; V.pane = true;
        var m = own(S.mail, arg || "") ? S.mail[arg] : (V.id = arg || "none", null);
        if (m && !queue().some(function (x) { return x.m.id === arg; })) V.slot = K.isOpen(m) ? (m.status === "review" ? "review" : "todo") : "all";
      },
      approvals: function () { slot("drafts"); V.bulk = /bulk=1/.test(q); },
      review: function () {
        if (!acc) return slot("review");
        acc.split(",").forEach(function (id) { var m = own(S.mail, id) && S.mail[id]; if (m && m.status === "review" && !risky(m)) K.resolve(id, "accepted", "Accepted"); });
        V.view = "rules"; V.rule = null;
      },
      orders: function () { V.view = "orders"; V.ordersTab = "cases"; V.po = arg; V.arg = null; },
      sheets: function () { V.view = "orders"; V.ordersTab = arg || "Orders"; V.arg = null; },
      deliveries: function () { V.view = "orders"; V.ordersTab = "deliveries"; V.arg = arg; V.eta = null; },
      shift: function () { V.view = "shift"; }, rules: function () { V.view = "rules"; V.rule = null; },
      workflow: function () { V.view = "workflows"; V.arg = ["inbox", null]; }, node: function () { V.view = "workflows"; V.arg = ["inbox", arg]; }, library: function () { V.view = "workflows"; V.arg = ["library", arg]; },
      admin: function () { admin(arg || "settings"); }, settings: function () { admin("settings"); }, errors: function () { admin("errors"); }, evals: function () { admin("checks"); }, ops: function () { admin("alerts"); },
      runs: function () { admin({ errors: "errors", integrations: "connections", audit: "audit", roles: "people", settings: "settings", logs: "logs" }[arg] || "runs"); },
    };
    (own(go, p[0]) ? go[p[0]] : go[""])();
  }

  // ---------- drawing ----------
  var kit = { esc: esc, n: n, up: up, table: table, card: card, chip: chip, kpi: kpi, seg: seg, head: head, badge: badge, avatar: avatar, ico: ico, btn: btn, empty: empty, when: when, places: PLACES, paths: paths, render: function () { render(); } };
  function undoBar() { return S.pending ? '<div class="toast" role="region" aria-label="Undo"><span>' + esc(S.pending.label) + (S.pending.sends.length || S.pending.letters.length ? " in <b data-left>" + K.left() + "</b> s" : "") + '</span><button type="button" class="btn" data-act="undo" data-k="undo">' + ico("undo-2") + "Undo</button></div>" : ""; }
  function key() { return V.view + V.id + V.po + V.arg; }
  function render() {
    var a = document.activeElement, k = a && a.dataset && a.dataset.k, sel = k && a.type !== "number" && a.selectionStart != null ? [a.selectionStart, a.selectionEnd] : null;
    var keep = {}; [".queue ul", ".desk", ".lc", ".do", ".side", ".olist ul"].forEach(function (s) { var el = $(s); if (el) keep[s] = el.scrollTop; });
    var open = Array.prototype.map.call(document.querySelectorAll("details[open]"), function (d) { return d.className; }), all = folders(), same = render.key === key();
    var page = { mail: mailPage, orders: ordersPage, shift: shiftPage, rules: rulesPage, workflows: function () { return window.Workflows.page(V.arg, kit); }, admin: function () { return window.Admin.page(V.arg, kit); } }[V.view](all);
    $("#app").innerHTML = '<a class="skip" href="#main">Skip to content</a><div class="app">' + side(all) + '<main class="main' + (V.view === "mail" ? " fit" : "") + (same || !render.key ? "" : " enter") + '" id="main" tabindex="-1">' + page + '<p class="demo">Demo data. <a href="https://github.com/sibrahimpa1/n8n-inbox-agent">Code on GitHub</a></p></main></div>' + undoBar();
    document.title = (V.view === "mail" && V.id && own(S.mail, V.id) ? S.mail[V.id].subject + " · " : "") + "Mailroom";
    measure();
    var nd = $(".nd.sel"), cv = $(".canvas"); if (nd) cv.scrollLeft = Number(nd.dataset.at) - cv.clientWidth / 2;
    if (same) open.forEach(function (c) { var d = document.querySelector("details." + c); if (d) d.open = true; });
    Object.keys(keep).forEach(function (s) { var el = $(s); if (el && (same || s === ".queue ul" || s === ".side" || s === ".olist ul")) el.scrollTop = keep[s]; });
    Array.prototype.forEach.call(document.querySelectorAll(".seg"), function (g) { var c = g.querySelector("[aria-current]"); if (c) g.scrollLeft = c.offsetLeft - (g.clientWidth - c.offsetWidth) / 2; });
    if (k) { var el = document.querySelector('[data-k="' + k + '"]'); if (el) { el.focus({ preventScroll: true }); if (sel && el.setSelectionRange) try { el.setSelectionRange(sel[0], sel[1]); } catch (e) { /* not a text field */ } } }
    render.key = key();
  }
  function measure() { Array.prototype.forEach.call(document.querySelectorAll("[data-x],[data-w]"), function (el) { el.style.setProperty("--x", el.dataset.x || 0); if (el.dataset.w) el.style.setProperty("--w", el.dataset.w); }); }
  function reveal() { window.scrollTo(0, 0); var s = $("#subject"); if (s) s.focus({ preventScroll: true }); }
  // After an email is dealt with, the next most urgent one comes up.
  function next() {
    V.id = mostUrgent(); V.pane = !!V.id;
    history.replaceState(null, "", V.id ? "#mail/" + V.id : "#inbox/" + V.slot);
    render(); reveal();
  }
  function edit(rule) { V.rule = rule; render(); var f = document.querySelector("[data-rname]"); if (f) { f.focus(); f.closest("form").scrollIntoView({ block: "nearest" }); } }
  function save(state) { var c = K.clean(V.rule); c.id = V.rule.id; c.n = V.rule.n; K.saveRule(c, state); V.rule = null; render(); }

  var ACT = {
    undo: function () { var id = S.pending.sends[0] || S.pending.id; K.undo(); if (V.ordersTab === "deliveries" && V.view === "orders") { V.arg = V.eta = null; history.replaceState(null, "", "#deliveries"); } if (id && V.view === "mail") { V.id = id; V.pane = true; history.replaceState(null, "", "#mail/" + id); } say("Taken back"); render(); },
    take: function (id) { K.take(id); render(); }, drop: function (id) { K.drop(id); render(); },
    "to-lead": function (id) { K.hand(id, "tom"); say("Handed to " + K.person("tom")); render(); },
    settle: function (id) { K.settle(id, V.choice[id], typed(S.mail[id], facts(S.mail[id])).trim()); delete V.text[id]; next(); },
    confirm: function (id) { if (K.confirmSender(id, V.how, V.spoke[id])) { delete V.spoke[id]; delete V.text[id]; render(); reveal(); } },
    ask: function (id) { K.ask(id, typed(S.mail[id], facts(S.mail[id])).trim()); delete V.text[id]; next(); },
    approve: function (id) { K.approve([id], V.text); delete V.text[id]; next(); },
    discard: function (id) { K.discard(id); next(); },
    "keep-out": function (id) { K.resolve(id, "blocked", "Kept out"); next(); }, phish: function (id) { K.resolve(id, "blocked", "Marked as phishing"); next(); }, handled: function (id) { K.resolve(id, "handled", "Closed"); next(); },
    "let-in": function (id) { K.letIn(id); render(); reveal(); }, block: function (id) { K.block(id); next(); },
    bulk: function () { V.bulk = true; render(); }, "bulk-no": function () { V.bulk = false; render(); },
    "bulk-go": function () { K.approve(K.bulk().ok.map(function (m) { return m.id; }), {}); V.bulk = false; next(); },
    deal: function () { K.deal(); render(); },
    eta: function (id, kit, t) { V.eta = t.dataset.to ? { id: id, to: t.dataset.to } : null; render(); },
    move: function (id) { var p = id.split("@"), to = V.eta && V.eta.to; if (!to || !K.moveDelivery(p[0], p[1], to)) return; V.eta = null; V.arg = p[0] + "@" + to; history.replaceState(null, "", "#deliveries/" + encodeURIComponent(V.arg)); render(); window.scrollTo(0, 0); },
    "rule-new": function () { edit({ name: "", when: {}, then: {} }); }, "rule-edit": function (id) { edit(JSON.parse(JSON.stringify(S.rules.filter(function (r) { return r.id === id; })[0]))); },
    "rule-no": function () { V.rule = null; render(); }, "rule-drop": function () { K.dropRule(V.rule.id); V.rule = null; render(); },
    "rule-live": function () { save("live"); }, "rule-trial": function () { save("trial"); }, "rule-off": function () { save("off"); },
    "customer-add": function () { K.addCustomer(K.suggestion()); render(); }, "customer-no": function () { K.act("Suggestion dismissed", function () { S.suggestion = "dismissed"; }); render(); },
  };

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest("[data-act]");
    if (!t || t.disabled) return;
    var f = ACT[t.dataset.act] || window.Admin.act[t.dataset.act] || window.Workflows.act[t.dataset.act];
    if (f) { ev.preventDefault(); f(t.dataset.id, kit, t); }
  });
  document.addEventListener("change", function (ev) {
    var t = ev.target, d = t.dataset || {};
    if (t.id === "as") { S.as = t.value; render(); return; }
    if (d.eta) { V.eta = t.value ? { id: d.eta, to: t.value } : null; render(); return; }
    if (t.id === "how") { V.how = t.value; return; }
    if (d.hand && t.value) { K.hand(d.hand, t.value); render(); return; }
    if (d.close && t.value) { K.resolve(d.close, t.value, "Closed"); next(); return; }
    if (d.choice) { var c = V.choice[d.choice] = Object.assign({}, V.choice[d.choice]); c[t.name] = t.value; delete V.text[d.choice]; render(); return; }
    if (d.away) { K.away(d.away, t.checked); render(); return; }
    if (d.then) { V.rule.then[d.then] = t.type === "checkbox" ? t.checked : t.value; render(); return; }
    if (d.when && t.tagName === "SELECT") { V.rule.when[d.when] = t.value; render(); return; }
    if (window.Admin.change(t)) render();
  });
  document.addEventListener("input", function (ev) {
    var t = ev.target, d = t.dataset || {}, typing = "rname" in d || (d.when && t.tagName === "INPUT");
    if (d.text) {  // keep typing smooth: only the warning and the button follow
      V.text[d.text] = t.value;
      var m = S.mail[d.text], why = problem(m), w = $("#warn"), b = document.querySelector(".do .btn.primary"), h = K.holder(m);
      w.hidden = !why; w.textContent = why ? "This text " + why + "." : "";
      if (b && b.dataset.act !== "to-lead" && b.dataset.act !== "confirm") b.disabled = !!why || !!(h && h !== S.as);
    }
    if (d.text && unconfirmed(S.mail[d.text])) document.querySelector('.do [data-act="ask"]').disabled = !!problem(S.mail[d.text]);
    if (d.spoke) { V.spoke[d.spoke] = t.value; document.querySelector('.do [data-act="confirm"]').disabled = !t.value.trim(); }
    if (t.id === "q") { V.q = t.value; render(); }
    if ("rname" in d) V.rule.name = t.value; else if (typing) V.rule.when[d.when] = d.when === "over" && t.value !== "" ? Number(t.value) : t.value;
    if (typing) {
      var r = tried(V.rule); $("#tried").innerHTML = r.html; measure();
      Array.prototype.forEach.call(document.querySelectorAll('[data-act="rule-live"],[data-act="rule-trial"]'), function (x) { x.disabled = !r.ok || (x.dataset.act === "rule-live" && !K.isLead()); });
    }
  });
  document.addEventListener("submit", function (ev) { ev.preventDefault(); });
  document.addEventListener("keydown", function (ev) {
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (ev.key === "u" && S.pending) { ACT.undo(); return; }
    if (V.view !== "mail" || (ev.key !== "j" && ev.key !== "k")) return;
    var ids = queue().map(function (x) { return x.m.id; }), i = ids.indexOf(V.id) + (ev.key === "j" ? 1 : -1);
    if (ids[i]) location.hash = "#mail/" + ids[i];
  });
  setInterval(function () {
    if (!S.pending) return;
    if (K.left() <= 0) { K.flush(); render(); return; }
    var el = document.querySelector("[data-left]"); if (el) el.textContent = K.left();
  }, 500);
  window.addEventListener("hashchange", function () {
    if (location.hash === "#main") { $("#main").focus(); return; }
    route(); render(); window.scrollTo(0, 0);
  });
  window.addEventListener("resize", function () { var small = window.innerWidth < 760; if (render.small !== small) { render.small = small; render(); } });
  render.small = window.innerWidth < 760;
  route();
  render();
})();
