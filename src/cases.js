// One order, one story: the emails, decisions and parcels that belong to a PO, in order.
//
// An email belongs to a PO when it names it (or its tracking number), or when it answers an email that does.
// An email can belong to two orders; that never merges them. An email about a customer's order from somebody
// else's address is listed apart, so a stranger can't slip a line into the story.
(function (root) {
  "use strict";
  var PO = /\bPO-\d{4}-\d{4}\b/g;

  function parents(mail) {
    var h = {}, out = [];
    Object.keys(mail.headers || {}).forEach(function (k) { h[k.toLowerCase()] = [].concat(mail.headers[k]).join(" "); });
    ((h["in-reply-to"] || "") + " " + (h.references || "")).replace(/<[^<>\s]+>/g, function (m) { if (out.indexOf(m) < 0) out.push(m); });
    return out;
  }

  // mails: { id, message_id, from, domain, subject, text, received, headers, attachments, type, fields, route, done, held, spoof, unconfirmed }
  function buildCases(mails, orders, world) {
    var byTracking = {}, byMessage = {}, names = {}, cases = {};
    orders.forEach(function (o) { if (o.tracking) byTracking[o.tracking] = o.po; });
    var list = mails.slice().sort(function (a, b) { return a.received < b.received ? -1 : a.received > b.received ? 1 : a.id < b.id ? -1 : 1; });
    list.forEach(function (m) {
      if (!byMessage[m.message_id]) byMessage[m.message_id] = m;
      var hay = [m.subject, m.text].concat((m.attachments || []).map(function (a) { return a.name + " " + (a.text || ""); })).join(" ");
      var set = (hay.match(PO) || []).slice();
      if (m.fields && m.fields.po_number) set.push(String(m.fields.po_number));
      Object.keys(byTracking).forEach(function (t) { if (hay.indexOf(t) >= 0) set.push(byTracking[t]); });
      names[m.id] = set.filter(function (x, i) { return set.indexOf(x) === i; });
    });
    // An answer that names no order is about whatever the email it answers is about.
    function resolve(m, trail) {
      if (names[m.id].length) return { pos: names[m.id], root: m.id };
      var up = parents(m).map(function (id) { return byMessage[id]; }).filter(function (p) { return p && p !== m && trail.indexOf(p.id) < 0; });
      for (var i = up.length - 1; i >= 0; i--) {
        var r = resolve(up[i], trail.concat([m.id]));
        if (r.pos.length || i === 0) return r;
      }
      return { pos: [], root: m.id };
    }
    function get(id, po) { return cases[id] || (cases[id] = { id: id, po: po, order: null, customer: "", domain: "", mails: [], strangers: [], open: [], requests: [] }); }
    orders.forEach(function (o) { var c = get(o.po, o.po); c.order = o; c.customer = o.customer; });
    var threads = {};
    list.forEach(function (m) {
      if (m.route === "skipped" || m.route === "archived") return;
      var r = resolve(m, []), who = world.customers[m.domain] ? world.customers[m.domain].name : "";
      var carrier = world.suppliers.indexOf(m.domain) >= 0;
      if (r.pos.length) return r.pos.forEach(function (po) {
        var c = get(po, po), unsafe = m.held || m.spoof || m.unconfirmed;
        if (!c.customer && !unsafe) { c.customer = who || m.domain; c.domain = m.domain; }
        (unsafe || (c.customer !== (who || m.domain) && !carrier) ? c.strangers : c.mails).push(m.id);
        if (!m.done) c.open.push(m.id);
      });
      (threads[r.root] = threads[r.root] || []).push(m);
    });
    Object.keys(threads).forEach(function (rootId) {
      var ms = threads[rootId];
      if (ms.length < 2) return;
      var c = get("T-" + rootId, null);
      c.customer = (world.customers[ms[0].domain] || {}).name || ms[0].domain;
      ms.forEach(function (m) { c.mails.push(m.id); if (!m.done) c.open.push(m.id); });
    });
    var byId = {};
    list.forEach(function (m) { byId[m.id] = m; });
    return Object.keys(cases).map(function (k) {
      var c = cases[k], last = c.mails.concat(c.strangers).map(function (id) { return byId[id].received; }).sort().pop() || (c.order && c.order.shipped) || "";
      c.last = last;
      c.complaints = c.mails.filter(function (id) { return byId[id].type === "support" && byId[id].fields && /damaged|wrong_item/.test(byId[id].fields.issue || ""); }).length;
      c.requests = c.mails.filter(function (id) { return byId[id].type === "order_change" && !byId[id].done; });
      return c;
    }).sort(function (a, b) { return (b.open.length > 0) - (a.open.length > 0) || (a.last < b.last ? 1 : a.last > b.last ? -1 : a.id < b.id ? -1 : 1); });
  }

  var api = { buildCases: buildCases, parents: parents };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InboxCases = api;
})(this);
