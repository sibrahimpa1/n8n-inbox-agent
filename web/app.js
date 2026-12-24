(function () {
  "use strict";
  var D = window.MAILROOM, K = window.Desk, S = K.S, C = window.InboxCore, W0 = D.world;
  var V = { how: "phone", spoke: {}, view: "mail", slot: "todo", id: null, pane: false, choice: {}, text: {}, bulk: false, po: null, ordersTab: "cases", rule: null, arg: null, q: "" };

  // ---------- small things ----------
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function $(s) { return document.querySelector(s); }
  function eur(n) { return "EUR " + Number(n).toFixed(2); }
  function n(c, one, many) { return c + " " + (c === 1 ? one : many || one + "s"); }
  function hhmm(t) { return new Date(typeof t === "number" ? t : Date.parse(t)).toISOString().slice(11, 16); }
  function when(iso) { var today = new Date(K.now()).toISOString().slice(0, 10); return iso.slice(0, 10) === today ? hhmm(iso) : C.day(iso) + ", " + hhmm(iso); }
  function name(from) { return String(from).split("<")[0].trim() || from; }
  function say(t) { var el = $("#say"); el.textContent = t; el.className = "on"; clearTimeout(say.t); say.t = setTimeout(function () { el.className = ""; }, 3200); }
  function span(min) { var m = Math.abs(Math.round(min)); return m < 60 ? m + " min" : Math.floor(m / 60) + " h" + (m % 60 ? " " + m % 60 + " min" : ""); }
  function due(left) { return left < 0 ? '<span class="late">' + span(left) + " late</span>" : "<span>" + span(left) + " left</span>"; }
  function btn(label, act, o) {
    o = o || {};
    return '<button type="button" class="btn' + (o.main ? " main" : "") + '" data-act="' + act + '"' + (o.id != null ? ' data-id="' + esc(o.id) + '"' : "") + (o.off ? " disabled" : "") + ">" + esc(label) + "</button>";
  }
  function empty(title, text) { return '<div class="empty"><h2>' + esc(title) + "</h2>" + (text ? "<p>" + text + "</p>" : "") + "</div>"; }

  // ---------- the rack ----------
  var SLOTS = [["todo", "To do"], ["held", "Held"], ["review", "To decide"], ["drafts", "Replies"], ["orders", "Orders"], ["quotes", "Quotes"], ["support", "Support"], ["status", "Tracking"], ["accounts", "Invoices"], ["error", "Failed"], ["skipped", "Skipped"], ["all", "All mail"]];
  var PLACES = { orders: "Logged in Orders", quotes: "Quote in HubSpot", support: "Ticket opened", status: "Order looked up", accounts: "Sent to accounts", review: "Needs a decision", error: "Failed", done: "Nothing to do", archived: "Archived", skipped: "Skipped", quarantine: "Held" };
  function slotName(s) { return SLOTS.filter(function (x) { return x[0] === s; })[0][1]; }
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
  function rack() {
    var sh = K.shift(), late = {};
    sh.items.forEach(function (x) { if (x.left < 0) late[x.id] = 1; });
    var holes = SLOTS.map(function (s) {
      var list = s[0] === "todo" ? sh.items.map(function (x) { return S.mail[x.id]; }) : K.mails().filter(function (m) { return inSlot(m, s[0]); });
      var red = list.filter(function (m) { return late[m.id]; }).length, on = V.view === "mail" && V.slot === s[0], slivers = "";
      for (var i = 0; i < Math.min(list.length, 9); i++) slivers += '<i class="' + (i < red ? "r" : "") + '"></i>';
      return '<a class="hole' + (on ? " on" : "") + '" href="#inbox/' + s[0] + '"' + (on ? ' aria-current="page"' : "") + ' aria-label="' + s[1] + ", " + n(list.length, "email") + (red ? ", " + red + " late" : "") + '"><span class="in" aria-hidden="true">' + slivers + '</span><span class="lab"><b>' + s[1] + "</b><em>" + list.length + "</em></span></a>";
    }).join("");
    var nav = [["mail", "#inbox", "Mail"], ["orders", "#orders", "Orders"], ["shift", "#shift", "Shift"], ["rules", "#rules", "Rules"], ["workflows", "#workflow", "Workflows"], ["admin", "#admin", "Admin"]];
    return '<header class="wall"><div class="top"><a class="brand" href="#inbox/todo">Mailroom</a><label class="who"><span class="sr">Signed in as</span><select id="as" data-k="as">' + Object.keys(W0.users).map(function (u) {
      return '<option value="' + u + '"' + (u === S.as ? " selected" : "") + ">" + esc(W0.users[u].name) + (W0.users[u].role === "lead" ? ", lead" : "") + "</option>"; }).join("") + "</select></label></div>" +
      '<nav class="holes" aria-label="Mail slots">' + holes + "</nav>" +
      '<nav class="nav" aria-label="Main">' + nav.map(function (x) { return '<a href="' + x[1] + '"' + (V.view === x[0] ? ' class="on" aria-current="page"' : "") + ">" + x[2] + "</a>"; }).join("") + "</nav>" +
      '<p class="demo">Demo data. <a href="https://github.com/sibrahimpa1/n8n-inbox-agent">Code on GitHub</a></p></header>';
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
  function row(q) {
    var m = q.m, x = q.x, o = K.holder(m) || (x && (m.assigned || m.assign));
    return '<li><a class="row' + (m.id === V.id ? " on" : "") + '" href="#mail/' + m.id + '" data-k="row-' + m.id + '"' + (m.id === V.id ? ' aria-current="true"' : "") + '><span class="l1"><b>' + esc(name(m.from)) + "</b>" + (x ? due(x.left) : "<span>" + when(m.received) + "</span>") +
      '</span><span class="l2">' + esc(m.subject) + '</span><span class="l3"><span>' + esc(need(m)) + "</span>" + (o ? "<span>" + esc(K.person(o)) + "</span>" : "") + "</span></a></li>";
  }
  function mailPage() {
    var list = queue(), title = slotName(V.slot), m = V.id && own(S.mail, V.id) && S.mail[V.id];
    var pick = '<label class="pick"><span class="sr">Slot</span><select id="slot" data-k="slot">' + SLOTS.map(function (s) { return '<option value="' + s[0] + '"' + (s[0] === V.slot ? " selected" : "") + ">" + s[1] + "</option>"; }).join("") + "</select></label>";
    return '<div class="mail' + (V.pane ? " reading" : "") + '"><section class="queue" aria-label="' + title + '"><div class="qh"><h2>' + title + "</h2>" + pick + "<span>" + n(list.length, "email") + "</span></div>" + (V.slot === "drafts" ? bulk() : "") +
      (list.length ? "<ul>" + list.map(row).join("") + "</ul>" : empty("Nothing here", V.slot === "todo" ? "Every email has been dealt with." : "")) + '</section><section class="desk" aria-label="Email">' + (m ? letter(m) : V.id ? empty("No such email", '<a href="#inbox/todo">Back to the list</a>') : empty("Nothing to open")) + "</section></div>";
  }
  function bulk() {
    var p = K.bulk();
    if (!V.bulk) return p.ok.length ? '<div class="bulk">' + btn("Approve several…", "bulk") + "</div>" : "";
    return '<div class="bulk open" role="group" aria-label="Approve several"><h3>Approve as ' + esc(K.person(S.as)) + "</h3>" + (p.ok.length ? "<ul>" + p.ok.map(function (m) { return "<li>" + esc(m.subject) + "</li>"; }).join("") + "</ul>" : "<p>Nothing you can approve.</p>") +
      (p.skip.length ? "<h3>Left out</h3><ul>" + p.skip.map(function (x) { return "<li>" + esc(x[0].subject) + "<small>" + esc(x[1]) + "</small></li>"; }).join("") + "</ul>" : "") +
      '<div class="acts">' + btn("Approve " + p.ok.length, "bulk-go", { main: 1, off: !p.ok.length }) + btn("Cancel", "bulk-no") + "</div></div>";
  }

  function body(m) {
    var e = K.email(m.id), out = '<div class="letter"><div class="text">' + esc(m.text) + "</div>";
    (e.attachments || []).forEach(function (a) {
      out += a.text && !a.dropped ? '<details class="file"><summary>' + esc(a.name) + "</summary><pre>" + esc(a.text) + "</pre></details>" : '<p class="file"><b>' + esc(a.name) + "</b> <span>" + (a.dropped ? "kept out" : m.status === "quarantine" ? "not opened" : "no text in it") + "</span></p>";
    });
    return out + "</div>";
  }
  function doubts(m) {
    var r = ((m.trust || {}).reasons || []).map(function (x) { return x.text; }), more = m.flags.filter(function (f) { return r.indexOf(f) < 0; });
    var li = function (x) { return "<li>" + esc(x.charAt(0).toUpperCase() + x.slice(1)) + "</li>"; };
    return (r.length ? '<ul class="why bad">' + r.map(li).join("") + "</ul>" : "") + (more.length ? '<ul class="why">' + more.map(li).join("") + "</ul>" : "");
  }
  // A sender who failed a check stays marked after the lead lets the email in.
  function distrust(m) { return ((m.trust || {}).reasons || []).length ? doubts({ trust: m.trust, flags: [] }) : ""; }
  function unconfirmed(m) { return m.issues.indexOf(C.NOT_CONFIRMED) >= 0; }
  function vouched(m) { var c = m.released && m.released.confirmed; return c ? '<p class="hint">Sender confirmed ' + esc(C.CHANNELS[c.how]) + ". " + esc(c.by) + " spoke to " + esc(c.spoke_to) + ", " + when(c.at) + ".</p>" : ""; }
  function letter(m) {
    var x = K.shift().items.filter(function (i) { return i.id === m.id; })[0], h = K.holder(m), mine = h === S.as, locked = !!h && !mine && K.isOpen(m);
    var po = (m.plan && m.plan.po) || (m.record && (m.record.key || m.record.row.po)) || (m.lookup && m.lookup.po) || ((m.reading || {}).fields || {}).po_number;
    var c = po && /^PO-/.test(po) && K.cases().filter(function (y) { return y.id === po; })[0];
    var top = '<a class="back" href="#inbox/' + V.slot + '">Back to the list</a><div class="lh"><div><h1 tabindex="-1" id="subject">' + esc(m.subject) + '</h1><p class="meta">' + esc(name(m.from)) + ", " + esc(m.sender || "") + '</p><p class="meta">' + when(m.received) + (x ? " · " + due(x.left) : "") + (c ? ' · <a href="#orders/' + po + '">' + n(c.mails.length + c.strangers.length, "email") + " on " + po + "</a>" : "") + "</p></div>" +
      (K.isOpen(m) ? '<div class="hand">' + (mine ? btn("Put back", "drop", { id: m.id }) : locked ? "" : btn("Take it", "take", { id: m.id })) +
        '<label><span class="sr">Hand to</span><select data-hand="' + m.id + '" data-k="hand"' + (locked && !K.isLead() ? " disabled" : "") + '><option value="">Hand to…</option>' + Object.keys(W0.users).filter(function (u) { return u !== S.as; }).map(function (u) { return '<option value="' + u + '">' + esc(K.person(u)) + "</option>"; }).join("") + "</select></label></div>" : "") + "</div>";
    if (h && K.isOpen(m)) top += '<div class="lock"><span>' + (mine ? "You have" : esc(K.person(h)) + " has") + " this until " + hhmm(m.claim.until * 1000) + "</span>" + (locked && K.isLead() ? btn("Take over", "take", { id: m.id }) : "") + "</div>";
    return '<article class="sheet">' + top + body(m) + todo(m, locked) + read(m) + "</article>";
  }

  // What is left to do with it, one main action.
  function todo(m, locked) {
    if (m.status === "quarantine") {
      var known = W0.customers[m.domain] || W0.suppliers.indexOf(m.domain) >= 0;
      return '<section class="do"><h2>Held, not read by the model</h2>' + doubts(m) + '<div class="acts">' + btn("Keep it out", "keep-out", { main: 1, id: m.id, off: locked }) + btn("Let in without files", "let-in", { id: m.id, off: locked || !K.isLead() }) +
        (known ? "" : btn("Block " + m.domain, "block", { id: m.id, off: locked || !K.isLead() })) + "</div>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead can let it in' + (known ? "." : " or block the domain.") + "</p>") + "</section>";
    }
    if (m.status === "awaiting") return replyBox(m, locked);
    if (m.status === "review") {
      var w = m.waits_on && S.mail[m.waits_on];
      if (w && K.isOpen(w)) return '<section class="do"><h2>Waits for a decision on the order</h2><p>The reply to <a href="#mail/' + w.id + '">' + esc(w.subject) + "</a> answers this one too.</p></section>";
      var later = K.mails().filter(function (y) { return y.status === "review" && (y.includes || []).indexOf(m.id) >= 0; })[0];
      if (later) return '<section class="do"><h2>Part of a later request</h2><p>Settled together with <a href="#mail/' + later.id + '">' + esc(later.subject) + "</a> from " + when(later.received) + ".</p></section>";
      var p = m.plan && K.settling(m.id, V.choice[m.id]);
      return unconfirmed(m) ? confirmBox(m, locked) : p ? settleBox(m, p, locked) : m.question ? questionBox(m, locked) : reviewBox(m, locked);
    }
    var done = '<section class="do"><h2>' + esc(need(m)) + "</h2>" + doubts(m);
    if (m.resolved) done += "<p>" + esc(K.person(m.resolved.by)) + (m.resolved.note ? ": " + esc(m.resolved.note.replace(/^with (\S+)$/, function (_, i) { return "with " + ((S.mail[i] || {}).subject || i); })) : "") + "</p>";
    if (m.settled) done += "<p>" + eur(m.settled.before) + " to " + eur(m.settled.after) + "</p>";
    if (m.draft) done += '<div class="sent">' + esc(m.draft.text) + "</div>";
    return done + "</section>";
  }
  function editor(m, text) { return '<label class="reply"><span>Reply to ' + esc(name(m.from)) + '</span><textarea data-text="' + m.id + '" data-k="text-' + m.id + '" rows="' + Math.min(10, Math.max(3, Math.ceil(text.length / 74) + 1)) + '">' + esc(text) + "</textarea></label>"; }
  function typed(m, base) { return V.text[m.id] != null ? V.text[m.id] : base; }
  function facts(m) { return m.status === "awaiting" ? m.draft.original : m.plan ? K.settling(m.id, V.choice[m.id]).s.text : m.question; }
  function problem(m) {
    var t = V.text[m.id], f = facts(m);
    return t == null || t.trim() === f ? null : !t.trim() ? "is empty" : C.checkReply(t, [f]);
  }
  function warn(why) { return '<p class="warn" role="alert" id="warn"' + (why ? "" : " hidden") + ">" + (why ? "This text " + esc(why) + "." : "") + "</p>"; }
  function toLead(m, locked) { return btn("Hand to " + K.person("tom"), "to-lead", { main: 1, id: m.id, off: locked || m.assigned === "tom" }); }

  function named(t) { t = t.replace(/\b[A-Z0-9]+(?:-[A-Z0-9]+)+\b/g, function (k) { return own(W0.products, k) ? W0.products[k].name : k; }); return t.charAt(0).toUpperCase() + t.slice(1); }
  function settleBox(m, p, locked) {
    var s = p.s, plan = p.plan, choice = V.choice[m.id] || {}, lead = s.approver === "lead" && !K.isLead(), bad = problem(m);
    var title = { cancel: "Cancel " + plan.po, change: plan.locked ? plan.po + " can't be changed" : "Change " + plan.po, order: "Order " + plan.po }[plan.kind], isNew = plan.kind === "order";
    var priced = plan.lines.some(function (l) { return l.stated != null && l.stated !== l.list; });
    var out = '<section class="do"><h2>' + title + "</h2>" + distrust(m) + vouched(m) + (plan.conflicts.length ? '<ul class="why bad">' + plan.conflicts.map(function (c) { return "<li>" + esc(named(c.text)) + "</li>"; }).join("") + "</ul>" : "");
    if (plan.lines.length) out += '<div class="scroll" tabindex="0" role="region" aria-label="Order lines"><table class="lines"><thead><tr><th scope="col">Product</th>' + (isNew ? "" : '<th scope="col" class="num">Now</th>') + '<th scope="col" class="num">Asked</th><th scope="col" class="num">In stock</th><th scope="col" class="num">List price</th>' + (priced ? '<th scope="col" class="num">In email</th>' : "") + "</tr></thead><tbody>" + plan.lines.map(function (l) {
      return "<tr><td>" + esc(l.name) + "</td>" + (isNew ? "" : '<td class="num">' + l.from + "</td>") + '<td class="num' + (l.from !== l.to ? " strong" : "") + '">' + l.to + '</td><td class="num' + (l.short && !plan.locked ? " late" : "") + '">' + (l.free == null ? "" : l.free) + '</td><td class="num">' + l.list.toFixed(2) + "</td>" +
        (priced ? '<td class="num' + (l.stated != null && l.stated !== l.list ? " late" : "") + '">' + (l.stated == null ? "" : l.stated.toFixed(2)) + "</td>" : "") + "</tr>"; }).join("") + "</tbody></table></div>";
    var WORDS = { stock: { split: "Send what we have, the rest later", wait: "Wait and send it all together", trim: "Leave out what is missing" }, price: { list: "Our list price", stated: "The price in the email" } }, HEAD = { stock: "Missing stock", price: "Price" };
    Object.keys(plan.choices).forEach(function (k) {
      out += '<fieldset class="opts"><legend>' + HEAD[k] + "</legend>" + plan.choices[k].map(function (o) {
        var c = Object.assign({}, choice); c[k] = o;
        var r = K.settling(m.id, c).s, extra = [eur(r.after)];
        if (k === "stock") extra.push(r.late.length ? "last parcel " + C.day(r.late[r.late.length - 1]) + ", after the date asked" : r.parcels.length > 1 ? n(r.parcels.length, "parcel") : r.parcels[0] && r.parcels[0].on ? "ships " + C.day(r.parcels[0].on) : "ships now");
        else if (r.given_away) extra.push(eur(r.given_away) + " below list");
        if (r.approver === "lead") extra.push("needs the lead");
        return '<label class="opt' + (s.choice[k] === o ? " on" : "") + '"><input type="radio" name="' + k + '" value="' + o + '" data-choice="' + m.id + '" data-k="' + k + "-" + o + '"' + (s.choice[k] === o ? " checked" : "") + (locked ? " disabled" : "") + "><span>" + WORDS[k][o] + "</span><small>" + extra.join(", ") + "</small></label>";
      }).join("") + "</fieldset>";
    });
    if (!plan.locked) out += '<dl class="sum"><div><dt>Order value</dt><dd>' + (isNew ? eur(s.after) : eur(s.before) + " to <b>" + eur(s.after) + "</b>") + "</dd></div>" + (s.why.length ? "<div><dt>Needs the lead</dt><dd>" + esc(s.why.join(", ")) + "</dd></div>" : "") + "</dl>";
    if (p.includes.length) out += '<p class="hint">Also answers ' + p.includes.map(function (i) { return '<a href="#mail/' + i + '">' + esc(S.mail[i].subject) + "</a>"; }).join(" and ") + ".</p>";
    return out + editor(m, typed(m, s.text)) + warn(bad) + '<div class="acts">' + (lead ? toLead(m, locked) : btn(plan.locked ? "Send reply" : "Settle and send", "settle", { main: 1, id: m.id, off: locked || bad })) + other(m, locked) + "</div></section>";
  }
  function confirmBox(m, locked) {
    var bad = m.question && problem(m), to = V.spoke[m.id] || "";
    return '<section class="do"><h2>Confirm the sender first</h2>' + distrust(m) + '<p>' + (m.type === "payment_change" ? "No bank detail" : m.type === "invoice" ? "No bill" : "No order") + ' changes until somebody has spoken to them. Use a number you already have, not one from this email.</p><div class="confirm"><label>How<select data-k="how" id="how"' + (locked ? " disabled" : "") + ">" + opt("phone", "By phone", V.how) + opt("in_person", "In person", V.how) + '</select></label><label>Who you spoke to<input data-spoke="' + m.id + '" data-k="spoke" maxlength="80" autocomplete="off" value="' + esc(to) + '"' + (locked ? " disabled" : "") + '></label></div><div class="acts">' + btn("Sender confirmed", "confirm", { main: 1, id: m.id, off: locked || !to.trim() }) + other(m, locked) + "</div>" +
      (m.question ? editor(m, typed(m, m.question)) + warn(bad) + '<div class="acts">' + btn("Send reply and close", "ask", { id: m.id, off: locked || bad }) + "</div>" : "") + "</section>";
  }
  function questionBox(m, locked) {
    var bad = problem(m);
    return '<section class="do"><h2>Something is missing</h2>' + distrust(m) + issues(m) + editor(m, typed(m, m.question)) + warn(bad) + '<div class="acts">' + btn("Send question", "ask", { main: 1, id: m.id, off: locked || bad }) + other(m, locked) + "</div></section>";
  }
  function issues(m) { return '<ul class="why bad">' + m.issues.filter(function (i) { return i !== "asks to change an order"; }).map(function (i) { return "<li>" + esc(i.charAt(0).toUpperCase() + i.slice(1)) + "</li>"; }).join("") + "</ul>"; }
  function risky(m) { return m.issues.some(function (i) { return /spoofed|payment details/.test(i); }); }
  function other(m, locked) {
    return '<label class="other"><span class="sr">Close another way</span><select data-close="' + m.id + '" data-k="close"' + (locked ? " disabled" : "") + '><option value="">Close another way…</option>' + (K.closeError(m.id, "handled") ? "" : '<option value="handled">I dealt with it myself</option>') + (risky(m) || K.closeError(m.id, "accepted") ? "" : '<option value="accepted">Accept as it is</option>') + '<option value="not_for_us">Not for us</option>' + (risky(m) ? "" : '<option value="blocked">Phishing</option>') + "</select></label>";
  }
  function reviewBox(m, locked) {
    var r = risky(m);
    return '<section class="do"><h2>' + (r ? "Don't trust this one yet" : "Needs a decision") + "</h2>" + vouched(m) + (r ? doubts(m) + '<p class="hint">Check by phone, on a number you already have.</p>' : issues(m)) + '<div class="acts">' + btn(r ? "It's phishing" : "I dealt with it", r ? "phish" : "handled", { main: 1, id: m.id, off: locked }) + other(m, locked) + "</div></section>";
  }
  function replyBox(m, locked) {
    var d = m.draft, lead = d.approver === "lead" && !K.isLead(), bad = problem(m), rec = m.record && m.record.row;
    var what = !rec ? "" : m.route === "quotes" ? "Quote for " + eur(rec.amount) : m.route === "orders" ? "Order for " + eur(rec.total) + ", all in stock" : m.route === "support" ? "Ticket opened, " + rec.priority + " priority" : "";
    return '<section class="do"><h2>Reply to approve</h2>' + doubts(m) + (what ? '<p class="hint">' + esc(what) + "</p>" : "") + editor(m, typed(m, d.text)) + warn(bad) + '<div class="acts">' + (lead ? toLead(m, locked) : btn("Approve and send", "approve", { main: 1, id: m.id, off: locked || bad })) + btn("Discard", "discard", { id: m.id, off: locked || lead }) + "</div></section>";
  }
  function read(m) {
    var r = m.reading, f = (r && r.fields) || {}, run = paths()[m.id];
    var words = { po_number: "PO", ship_to: "Deliver to", requested_date: "Wanted by", total: "Total", issue: "Problem", urgency: "Urgency", invoice_number: "Invoice", amount: "Amount", due: "Due", customer_ask: "Asks for" };
    var known = Object.keys(words).filter(function (k) { return f[k] != null; }).map(function (k) { return "<div><dt>" + words[k] + "</dt><dd>" + esc(String(f[k]).replace(/_/g, " ")) + "</dd></div>"; }).join("");
    return '<details class="how"><summary>How it was read</summary>' + (r ? '<dl class="sum"><div><dt>Read as</dt><dd>' + esc(String(r.type).replace(/_/g, " ")) + ", " + Math.round(r.confidence * 100) + "% sure</dd></div><div><dt>Summary</dt><dd>" + esc(r.summary) + "</dd></div>" + known + "</dl>" : "<p>The model never saw this email.</p>") +
      (m.draft && m.draft.rejected ? "<p>The first draft was replaced: it " + esc(m.draft.rejected) + ".</p>" : "") +
      (run ? '<p class="path">' + run.path.map(function (x) { return '<a href="#node/' + window.Workflows.slug(x) + '">' + esc(x) + "</a>"; }).join(' <span aria-hidden="true">›</span> ') + "</p>" : "") + "</details>";
  }
  var pathCache;
  function paths() { if (!pathCache) { pathCache = {}; K.run().forEach(function (r) { pathCache[r.id] = r; }); } return pathCache; }

  // ---------- orders ----------
  function ordersPage() {
    var tabs = [["cases", "By order"], ["Orders", "Orders sheet"], ["HubSpot deals", "Quotes"], ["Helpdesk tickets", "Tickets"], ["AP inbox", "Invoices"], ["Review", "Review sheet"]];
    return '<div class="page wide"><nav class="tabs" aria-label="Orders">' + tabs.map(function (t) { return '<a href="' + (t[0] === "cases" ? "#orders" : "#sheets/" + encodeURIComponent(t[0])) + '"' + (V.ordersTab === t[0] ? ' class="on" aria-current="page"' : "") + ">" + t[1] + "</a>"; }).join("") + "</nav>" + (V.ordersTab === "cases" ? casesView() : sheet(V.ordersTab)) + "</div>";
  }
  function sheet(tab) {
    var of = function (r) { return K.mails().filter(function (m) { return m.route === r; }); };
    var rows = {
      "Orders": K.orders().map(function (o) { return { PO: o.po, Customer: o.customer, Status: o.status, Total: o.total, Items: o.items, "Waiting for stock": o.later || "", "Deliver to": o.ship_to || "" }; }),
      "HubSpot deals": of("quotes").map(function (m) { var r = m.record.row; return { Name: r.name, Amount: r.amount, Stage: r.stage, Company: r.company }; }),
      "Helpdesk tickets": of("support").map(function (m) { var r = m.record.row; return { Subject: r.subject, From: r.requester, PO: r.po, Problem: String(r.issue).replace(/_/g, " "), Priority: r.priority }; }),
      "AP inbox": of("accounts").map(function (m) { var r = m.record.row; return { Invoice: r.invoice, Supplier: r.supplier, Amount: r.amount, Due: r.due }; }),
      "Review": of("review").map(function (m) { return { Subject: m.subject, From: m.sender, Why: m.issues.join("; "), State: need(m) }; }),
    }[tab] || [];
    return "<h1>" + ({ "Orders": "Orders sheet", "HubSpot deals": "Quotes in HubSpot", "AP inbox": "Supplier invoices", "Review": "Review sheet" }[tab] || esc(tab)) + "</h1>" + table(rows);
  }
  function table(rows) {
    if (!rows.length) return empty("No rows yet");
    var cols = Object.keys(rows[0]);
    return '<div class="scroll" tabindex="0" role="region" aria-label="Table"><table><thead><tr>' + cols.map(function (c) { return '<th scope="col"' + (typeof rows[0][c] === "number" || (rows[0][c] && rows[0][c].num) ? ' class="num"' : "") + ">" + c + "</th>"; }).join("") + "</tr></thead><tbody>" + rows.map(function (r) {
      return "<tr>" + cols.map(function (c) { var v = r[c]; return typeof v === "number" ? '<td class="num">' + (/Total|Amount/.test(c) ? v.toFixed(2) : v) + "</td>" : v && v.num ? '<td class="num">' + v.num + "</td>" : "<td>" + (v && v.html ? v.html : esc(v)) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table></div>";
  }
  function caseName(c) { return c.po || (S.mail[c.mails[0]] || {}).subject; }
  function casesView() {
    var all = K.cases(), words = V.q.toLowerCase().split(/\s+/).filter(Boolean);
    var list = all.filter(function (c) { var hay = (caseName(c) + " " + c.customer).toLowerCase(); return words.every(function (w) { return hay.indexOf(w) >= 0; }); });
    var cur = all.filter(function (c) { return c.id === (V.po || (all[0] || {}).id); })[0];
    return '<div class="split' + (V.po ? " reading" : "") + '"><section class="side" aria-label="Orders"><label class="find"><span class="sr">Find an order</span><input id="q" data-k="q" type="search" placeholder="Find a PO or customer" value="' + esc(V.q) + '"></label><ul>' + list.map(function (c) {
      return '<li><a class="row' + (cur === c ? " on" : "") + '" href="#orders/' + encodeURIComponent(c.id) + '" data-k="case-' + c.id + '"><span class="l1"><b>' + esc(caseName(c)) + "</b><span>" + (c.order ? esc(c.order.status) : c.po ? "Not logged" : "No order yet") + '</span></span><span class="l2">' + esc(c.customer || "Unknown customer") + '</span><span class="l3"><span>' + n(c.mails.length + c.strangers.length, "email") + "</span>" + (c.open.length ? '<span class="strong">' + c.open.length + " open</span>" : "") + "</span></a></li>"; }).join("") + "</ul>" + (list.length ? "" : empty("No match")) + '</section><section class="main1">' + (cur ? caseView(cur) : empty("No such order")) + "</section></div>";
  }
  function caseView(c) {
    var ev = c.mails.concat(c.strangers).map(function (id) { var m = S.mail[id]; return { at: Date.parse(m.received), m: m, apart: c.strangers.indexOf(id) >= 0 }; });
    if (c.order && c.order.shipped) ev.push({ at: Date.parse(c.order.shipped + "T16:00:00Z"), t: "Shipped with " + c.order.carrier, d: "Tracking " + c.order.tracking });
    S.log.concat(D.day.audit).forEach(function (a) { if (a.target === "order:" + c.po && a.action === "order.settled") ev.push({ at: a.at * 1000, t: "Settled by " + K.person(a.actor), d: a.local ? a.detail : eur(a.detail.before) + " to " + eur(a.detail.after) }); });
    ev.sort(function (a, b) { return a.at - b.at; });
    var o = c.order, lines = o ? C.parseItems(o.items) : [], late = o ? C.parseLater(o.later) : [], next = c.open.filter(function (i) { return c.strangers.indexOf(i) < 0; }).pop();
    return '<a class="back" href="#orders">Back to orders</a><div class="caseh"><div><h1>' + esc(caseName(c)) + '</h1><p class="meta">' + esc(c.customer || "Unknown customer") + (o ? ", " + esc(o.status.toLowerCase()) + (o.ship_to ? ", " + esc(o.ship_to) : "") + (o.requested ? ", wanted by " + C.day(o.requested) : "") : "") + "</p>" +
      (c.complaints > 1 ? '<p class="late">' + c.complaints + " complaints about this order</p>" : "") + "</div>" + (next ? '<a class="btn main" href="#mail/' + next + '">Open the request</a>' : "") + "</div>" +
      (lines.length ? table(lines.map(function (l) { var w = late.filter(function (x) { return x.sku === l.sku; })[0]; return { Product: (W0.products[l.sku] || { name: l.sku }).name, Quantity: l.qty, "Unit price": { num: l.unit_price.toFixed(2) }, Stock: o.status === "Shipped" || o.status === "Delivered" ? "Shipped" : w ? w.qty + " to come, " + C.day(w.eta) : "Set aside" }; })) + '<p class="total">Total ' + eur(o.total) + "</p>" : "") +
      '<h2>What happened</h2><ol class="line">' + ev.map(function (e) {
        var iso = new Date(e.at).toISOString(), time = "<time>" + C.day(iso) + ", " + hhmm(iso) + "</time>";
        if (!e.m) return "<li>" + time + "<div><b>" + esc(e.t) + "</b><p>" + esc(e.d || "") + "</p></div></li>";
        return "<li>" + time + '<div><a href="#mail/' + e.m.id + '">' + esc(e.m.subject) + "</a><p>" + esc(name(e.m.from)) + ": " + esc(e.m.summary || e.m.flags[0] || "") + '</p><p class="' + (K.isOpen(e.m) ? "strong" : "meta") + '">' + (e.apart ? "Kept apart: " + (e.m.route === "quarantine" || risky(e.m) ? "sender not proven" : e.m.released && !e.m.released.confirmed ? "sender not confirmed" : "from another customer") : esc(need(e.m))) + "</p></div></li>";
      }).join("") + "</ol>";
  }

  // ---------- shift ----------
  function shiftPage() {
    var p = K.shift(), now = K.now(), item = {}, ends = [now + 3600000], ticks = "";
    p.items.forEach(function (x) { item[x.id] = x; if (p.plan.end[x.id]) ends.push(p.plan.end[x.id].end); });
    var wide = Math.max.apply(null, ends) - now, step = 900000 * Math.ceil(wide / 900000 / 5);
    for (var t = Math.ceil(now / 900000) * 900000; t < now + wide * 0.96; t += step) ticks += '<span data-x="' + (t - now) / wide + '">' + hhmm(t) + "</span>";
    var dealt = p.items.every(function (x) { return !p.plan.who[x.id] || S.mail[x.id].assigned === p.plan.who[x.id]; }), today = new Date(now).toISOString().slice(0, 10);
    var out = '<div class="page wide"><div class="caseh"><div><h1>Shift</h1><p class="meta">' + n(p.items.length, "open email") + ", " + (p.plan.late ? '<span class="late">' + p.plan.late + " will be late</span>" : "none will be late") + " with this split</p></div>" + btn(dealt ? "Handed out" : "Hand out this split", "deal", { main: 1, off: !K.isLead() || dealt }) + "</div>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead hands out the mail.</p>');
    out += '<div class="lanes"><div class="ticks" aria-hidden="true">' + ticks + "</div>" + Object.keys(W0.users).map(function (u) {
      var gone = S.away.indexOf(u) >= 0, pile = p.plan.piles[u] || [], first = esc(K.person(u).split(" ")[0]), without = gone ? null : K.shift(S.away.concat(u)).plan.late;
      return '<section class="lane" aria-label="' + esc(K.person(u)) + '"><div class="ln"><h2>' + esc(K.person(u)) + "</h2><p>" + (gone ? "Away" : n(pile.length, "email") + ", " + span(pile.reduce(function (s, x) { return s + item[x.id].effort; }, 0))) + '</p><label class="tick"><input type="checkbox" data-away="' + u + '" data-k="away-' + u + '"' + (gone ? " checked" : "") + (K.isLead() || u === S.as ? "" : " disabled") + "> Away</label>" + (without != null && without > p.plan.late ? '<p class="meta">Without ' + first + ": " + without + " late</p>" : "") + '</div><ol class="bar">' + pile.map(function (x) {
        var m = S.mail[x.id];
        return '<li class="' + (x.late ? "over" : "") + '" data-x="' + (x.start - now) / wide + '" data-w="' + (x.end - x.start) / wide + '"><a href="#mail/' + x.id + '" title="' + esc(m.subject) + '"><b>' + esc(m.subject) + "</b><span>" + hhmm(x.start) + (x.late ? " late" : "") + "</span></a></li>"; }).join("") + "</ol></section>";
    }).join("") + "</div>";
    if (p.plan.nobody.length) out += '<p class="late">Nobody here can take ' + p.plan.nobody.map(function (i) { return '<a href="#mail/' + i + '">' + esc(S.mail[i].subject) + "</a>"; }).join(", ") + ".</p>";
    return out + "<h2>By due time</h2>" + table(p.items.map(function (x) {
      var m = S.mail[x.id], d = new Date(x.due).toISOString();
      return { Due: (d.slice(0, 10) === today ? "" : C.day(d) + ", ") + hhmm(x.due), "Time left": { html: due(x.left) }, Email: { html: '<a href="#mail/' + x.id + '">' + esc(m.subject) + "</a>" }, Needs: need(m), "Goes to": p.plan.who[x.id] ? K.person(p.plan.who[x.id]) : "Nobody", "Has it open": K.holder(m) ? K.person(K.holder(m)) : "" };
    })) + "</div>";
  }

  // ---------- rules ----------
  var KINDS = { purchase_order: "New order", order_change: "Order change", quote_request: "Quote request", support: "Complaint or question", order_status: "Where is my order", invoice: "Supplier invoice" };
  function ruleText(r) {
    var w = r.when, t = r.then, a = [], b = [];
    if (w.type) a.push(KINDS[w.type].toLowerCase());
    if (w.customer) a.push("from " + (S.customers[w.customer] || { name: w.customer }).name);
    if (w.domain) a.push("from " + w.domain);
    if (w.over != null) a.push("over EUR " + w.over);
    if (w.sku) a.push("with " + W0.products[w.sku].name);
    if (w.words) a.push("saying " + w.words.split(",").map(function (x) { return "“" + x.trim() + "”"; }).join(" or "));
    if (t.hold) b.push("wait for a person");
    if (t.lead) b.push("the lead approves");
    if (t.assign) b.push("give to " + K.person(t.assign));
    if (t.first) b.push("put first");
    var s = a.join(", ");
    return s.charAt(0).toUpperCase() + s.slice(1) + ": " + b.join(", ");
  }
  function rulesPage() {
    var sg = K.suggestion(), cur = V.rule;
    return '<div class="page wide">' + (sg && sg.status !== "applied" ? suggest(sg) : "") + '<div class="caseh"><h1>Rules</h1>' + (cur ? "" : btn("New rule", "rule-new", { main: 1 })) + '</div><div class="rules' + (cur ? " editing" : "") + '"><ul class="rlist">' + S.rules.map(function (r) {
      return '<li class="' + (cur && cur.id === r.id ? "on" : "") + '"><div><h2>' + esc(r.name) + "</h2><p>" + esc(ruleText(r)) + '</p><p class="meta">' + { live: "Live", trial: "On trial, changes nothing yet", off: "Off" }[r.state] + ", matches " + n(K.tryRule(r).rows.length, "email") + " so far</p></div>" + btn("Edit", "rule-edit", { id: r.id }) + "</li>"; }).join("") + "</ul>" + (cur ? ruleForm(cur) : "") + "</div></div>";
  }
  function suggest(sg) {
    var extra = {}; extra[sg.domain] = { name: sg.name, hubspot_id: "new", terms: "Net 30" };
    var a = K.run(), b = K.run({ customers: Object.assign({}, W0.customers, extra) });
    var rows = a.map(function (r, i) { return [r, b[i]]; }).filter(function (x) { return x[0].msg.domain === sg.domain; });
    return '<section class="sugg" id="sugg"><h2>Add ' + esc(sg.name) + " as a customer?</h2><p>" + esc(K.person(sg.evidence[0].resolved.by)) + " accepted " + n(sg.evidence.length, "order") + " from " + esc(sg.domain) + ".</p>" + table(rows.map(function (x) {
      return { Email: { html: '<a href="#mail/' + x[0].id + '">' + esc(x[0].msg.subject) + "</a>" }, Now: PLACES[x[0].route], "With the customer added": PLACES[x[1].route] }; })) +
      '<div class="acts">' + btn("Add customer", "customer-add", { off: !K.isLead() }) + btn("Not now", "customer-no", { off: !K.isLead() }) + "</div>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead adds customers.</p>') + "</section>";
  }
  function opt(v, label, cur) { return '<option value="' + esc(v) + '"' + (String(cur == null ? "" : cur) === String(v) ? " selected" : "") + ">" + esc(label) + "</option>"; }
  function tried(r) {
    var c = K.clean(r), errors = K.ruleErrors(c), t = errors.length ? null : K.tryRule(c);
    return { ok: !!t, html: t ? "<h3>" + (t.rows.length ? "Matches " + t.rows.length + " of " + n(t.seen, "email") + ", changes " + t.changed : "Matches none of " + n(t.seen, "email")) + "</h3><ul>" + t.rows.map(function (x) { return '<li><a href="#mail/' + x.id + '">' + esc(x.subject) + "</a><small>" + esc(x.did.join(", ") || "no change") + "</small></li>"; }).join("") + "</ul>" : '<p class="hint">Still needs ' + esc(errors.join(", ")) + ".</p>" };
  }
  function ruleForm(r) {
    var t = tried(r), live = r.state === "live", may = K.isLead() || !live;
    var pick = function (label, k, opts) { return "<label>" + label + '<select data-when="' + k + '" data-k="w-' + k + '">' + opt("", "Any", r.when[k]) + opts.map(function (o) { return opt(o[0], o[1], r.when[k]); }).join("") + "</select></label>"; };
    var tick = function (label, k) { return '<label class="tick"><input type="checkbox" data-then="' + k + '" data-k="t-' + k + '"' + (r.then[k] ? " checked" : "") + "> " + label + "</label>"; };
    return '<form class="rform"><label>Name<input data-rname data-k="rname" maxlength="80" value="' + esc(r.name) + '"></label><fieldset><legend>When the email is</legend>' + pick("Kind", "type", Object.keys(KINDS).map(function (k) { return [k, KINDS[k]]; })) + pick("Customer", "customer", Object.keys(S.customers).map(function (k) { return [k, S.customers[k].name]; })) +
      pick("Product", "sku", Object.keys(W0.products).map(function (k) { return [k, W0.products[k].name]; })) + '<label>Worth over, EUR<input type="number" min="0" data-when="over" data-k="w-over" value="' + (r.when.over == null ? "" : r.when.over) + '"></label><label class="full">Says one of these, separated by commas<input data-when="words" data-k="w-words" maxlength="200" value="' + esc(r.when.words || "") + '"></label></fieldset><fieldset><legend>Then</legend>' +
      tick("Wait for a person", "hold") + tick("The lead approves the reply", "lead") + tick("Put it first", "first") + '<label>Give it to<select data-then="assign" data-k="t-assign">' + opt("", "Nobody in particular", r.then.assign) + Object.keys(W0.users).map(function (u) { return opt(u, K.person(u), r.then.assign); }).join("") + "</select></label></fieldset>" +
      '<div class="tried" id="tried" aria-live="polite">' + t.html + "</div>" +
      '<div class="acts" id="racts">' + btn(live ? "Save" : "Save and go live", "rule-live", { main: 1, off: !t.ok || !K.isLead() }) + (live ? "" : btn("Save as trial", "rule-trial", { off: !t.ok })) + (r.id && r.state !== "off" ? btn("Switch off", "rule-off", { off: !may }) : "") + (r.id ? btn("Remove", "rule-drop", { off: !may }) : "") + btn("Cancel", "rule-no") + "</div>" + (K.isLead() ? "" : '<p class="hint">Only the operations lead takes a rule live.</p>') + "</form>";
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
      "": function () { slot("todo"); V.pane = true; },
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
      orders: function () { V.view = "orders"; V.ordersTab = "cases"; V.po = arg; },
      sheets: function () { V.view = "orders"; V.ordersTab = arg || "Orders"; },
      shift: function () { V.view = "shift"; }, rules: function () { V.view = "rules"; V.rule = null; },
      workflow: function () { V.view = "workflows"; V.arg = ["inbox", null]; }, node: function () { V.view = "workflows"; V.arg = ["inbox", arg]; }, library: function () { V.view = "workflows"; V.arg = ["library", arg]; },
      admin: function () { admin(arg || "settings"); }, settings: function () { admin("settings"); }, errors: function () { admin("errors"); }, evals: function () { admin("checks"); }, ops: function () { admin("alerts"); },
      runs: function () { admin({ errors: "errors", integrations: "connections", audit: "audit", roles: "people", settings: "settings", logs: "logs" }[arg] || "runs"); },
    };
    (own(go, p[0]) ? go[p[0]] : go[""])();
  }

  // ---------- drawing ----------
  var kit = { esc: esc, n: n, table: table, btn: btn, empty: empty, when: when, places: PLACES, paths: paths, render: function () { render(); } };
  function undoBar() { return S.pending ? '<div class="undo" role="region" aria-label="Undo"><span>' + esc(S.pending.label) + (S.pending.sends.length ? " in <b data-left>" + K.left() + "</b> s" : "") + '</span><button type="button" class="btn" data-act="undo" data-k="undo">Undo</button></div>' : ""; }
  function key() { return V.view + V.id + V.po + V.arg; }
  function render() {
    var a = document.activeElement, k = a && a.dataset && a.dataset.k, sel = k && a.type !== "number" && a.selectionStart != null ? [a.selectionStart, a.selectionEnd] : null;
    var keep = {}; [".queue", ".desk", ".side", ".page"].forEach(function (s) { var el = $(s); if (el) keep[s] = el.scrollTop; });
    var open = Array.prototype.map.call(document.querySelectorAll("details[open]"), function (d) { return d.className; }), same = render.key === key();
    var page = { mail: mailPage, orders: ordersPage, shift: shiftPage, rules: rulesPage, workflows: function () { return window.Workflows.page(V.arg, kit); }, admin: function () { return window.Admin.page(V.arg, kit); } }[V.view]();
    $("#app").innerHTML = '<a class="skip" href="#main">Skip to content</a>' + rack() + '<main class="room" id="main" tabindex="-1">' + page + "</main>" + undoBar();
    document.title = (V.view === "mail" && V.id && own(S.mail, V.id) ? S.mail[V.id].subject + " · " : "") + "Mailroom";
    Array.prototype.forEach.call(document.querySelectorAll("[data-x]"), function (el) { el.style.setProperty("--x", el.dataset.x); if (el.dataset.w) el.style.setProperty("--w", el.dataset.w); });
    var nd = $(".nd.sel"), cv = $(".canvas"); if (nd) cv.scrollLeft = Number(nd.dataset.at) - cv.clientWidth / 2;
    if (same) open.forEach(function (c) { var d = document.querySelector("details." + c); if (d) d.open = true; });
    Object.keys(keep).forEach(function (s) { var el = $(s); if (el && (same || s === ".queue" || s === ".side")) el.scrollTop = keep[s]; });
    if (k) { var el = document.querySelector('[data-k="' + k + '"]'); if (el) { el.focus({ preventScroll: true }); if (sel && el.setSelectionRange) try { el.setSelectionRange(sel[0], sel[1]); } catch (e) { /* not a text field */ } } }
    render.key = key();
  }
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
    undo: function () { var id = S.pending.sends[0] || S.pending.id; K.undo(); if (id && V.view === "mail") { V.id = id; V.pane = true; history.replaceState(null, "", "#mail/" + id); } say("Taken back"); render(); },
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
    "rule-new": function () { edit({ name: "", when: {}, then: {} }); }, "rule-edit": function (id) { edit(JSON.parse(JSON.stringify(S.rules.filter(function (r) { return r.id === id; })[0]))); },
    "rule-no": function () { V.rule = null; render(); }, "rule-drop": function () { K.dropRule(V.rule.id); V.rule = null; render(); },
    "rule-live": function () { save("live"); }, "rule-trial": function () { save("trial"); }, "rule-off": function () { save("off"); },
    "customer-add": function () { K.addCustomer(K.suggestion()); render(); }, "customer-no": function () { K.act("Suggestion dismissed", function () { S.suggestion = "dismissed"; }); render(); },
  };

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest("[data-act]");
    if (!t || t.disabled) return;
    var f = ACT[t.dataset.act] || window.Admin.act[t.dataset.act] || window.Workflows.act[t.dataset.act];
    if (f) { ev.preventDefault(); f(t.dataset.id, kit); }
  });
  document.addEventListener("change", function (ev) {
    var t = ev.target, d = t.dataset || {};
    if (t.id === "as") { S.as = t.value; render(); return; }
    if (t.id === "how") { V.how = t.value; return; }
    if (t.id === "slot") { location.hash = "#inbox/" + t.value; return; }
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
      var m = S.mail[d.text], why = problem(m), w = $("#warn"), b = document.querySelector(".do .btn.main"), h = K.holder(m);
      w.hidden = !why; w.textContent = why ? "This text " + why + "." : "";
      if (b && b.dataset.act !== "to-lead" && b.dataset.act !== "confirm") b.disabled = !!why || !!(h && h !== S.as);
    }
    if (d.text && unconfirmed(S.mail[d.text])) document.querySelector('.do [data-act="ask"]').disabled = !!problem(S.mail[d.text]);
    if (d.spoke) { V.spoke[d.spoke] = t.value; document.querySelector('.do [data-act="confirm"]').disabled = !t.value.trim(); }
    if (t.id === "q") { V.q = t.value; render(); }
    if ("rname" in d) V.rule.name = t.value; else if (typing) V.rule.when[d.when] = d.when === "over" && t.value !== "" ? Number(t.value) : t.value;
    if (typing) {
      var r = tried(V.rule); $("#tried").innerHTML = r.html;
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
  route();
  render();
})();
