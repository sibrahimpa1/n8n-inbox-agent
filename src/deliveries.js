// A delivery to us moves to another day: which orders wait for it, what they get when, and what each customer is told.
// Pure, so the preview and the change that is written are the same calculation, in the service and on the page.
(function (root) {
  "use strict";
  var C = typeof module !== "undefined" && module.exports ? require("./core.js") : root.InboxCore;
  var CLOSED = { Shipped: 1, Delivered: 1, Cancelled: 1 };

  function name(world, sku) { return Object.prototype.hasOwnProperty.call(world.products, sku) ? world.products[sku].name : sku; }
  function byDay(a, b) { return a.eta < b.eta ? -1 : a.eta > b.eta ? 1 : 0; }
  function waits(orders, sku) {
    var out = [];
    orders.forEach(function (o) { if (!CLOSED[o.status]) C.parseLater(o.later).forEach(function (l) { if (l.sku === sku) out.push({ o: o, qty: l.qty, eta: l.eta }); }); });
    return out;
  }
  // Every delivery on its way, with the orders that wait for it.
  function list(stock, orders, world) {
    var out = [];
    Object.keys(stock).forEach(function (sku) {
      (stock[sku].incoming || []).forEach(function (x) {
        var w = waits(orders, sku).filter(function (l) { return l.eta === x.eta; });
        var same = out.filter(function (d) { return d.sku === sku && d.eta === x.eta; })[0];
        if (same) { same.qty += x.qty; return; }
        out.push({ id: sku + "@" + x.eta, sku: sku, name: name(world, sku), qty: x.qty, eta: x.eta, promised: w.reduce(function (t, l) { return t + l.qty; }, 0),
          waiting: w.map(function (l) { return { po: l.o.po, customer: l.o.customer, qty: l.qty, requested: l.o.requested || "" }; }) });
      });
    });
    return out.sort(function (a, b) { return byDay(a, b) || (a.id < b.id ? -1 : 1); });
  }

  function text(c, from) {
    var one = c.qty === 1, late = c.now > c.was;
    return C.greeting({ from: from || "" }) + " the " + c.qty + " x " + c.name + " still to come for " + c.po + (late ? " will take longer than we told you" : " will be here sooner than we told you") + ". We now expect " + (one ? "it" : "them") + " on " + C.day(c.now) + " instead of " + C.day(c.was) + "." +
      (late ? " We're sorry about the wait. If that is too late, reply to this email and we'll change or cancel " + (one ? "it" : "them") + "." : "");
  }

  // req: { sku, from, to }. writers: { po: the From line of the email that placed the order }.
  // Orders keep their place: whoever was promised the earlier delivery is served first, from whatever now comes first.
  function move(req, stock, orders, world, today, writers) {
    var st = Object.prototype.hasOwnProperty.call(stock, req.sku) ? stock[req.sku] : null, on = st ? (st.incoming || []).filter(function (x) { return x.eta === req.from; }) : [];
    if (!on.length) return { missing: true };
    if (!C.realDate(req.to)) return { error: "the new day looks like 2026-12-09" };
    if (req.to === req.from) return { error: "that is the day it is planned for" };
    if (req.to < today) return { error: "the new day has passed" };
    if (Date.parse(req.to) - Date.parse(today) > 366 * 864e5) return { error: "the new day is more than a year away" };
    var incoming = st.incoming.map(function (x) { return x.eta === req.from ? Object.assign({}, x, { eta: req.to }) : x; }).sort(byDay);
    var left = incoming.map(function (x) { return { eta: x.eta, qty: x.qty }; }), last = left[left.length - 1].eta, later = {}, changes = [];
    waits(orders, req.sku).sort(byDay).forEach(function (l) {
      var need = l.qty, now = "";
      left.forEach(function (x) { if (!need) return; var n = Math.min(need, x.qty); if (n) { x.qty -= n; need -= n; now = x.eta; } });
      if (need) now = last;
      var old = later[l.o.po] || C.parseLater(l.o.later);
      later[l.o.po] = old.map(function (x) { return x.sku === req.sku && x.eta === l.eta && !x.moved ? { sku: x.sku, qty: x.qty, eta: now, moved: true } : x; });
      if (now === l.eta) return;
      var c = { po: l.o.po, customer: l.o.customer, sku: req.sku, name: name(world, req.sku), qty: l.qty, was: l.eta, now: now, requested: l.o.requested || "" }, who = (writers || {})[l.o.po];
      c.missed = !!c.requested && now > c.requested;
      c.to = who ? C.domainOf(who).address : null;
      c.text = who ? text(c, who) : null;
      changes.push(c);
    });
    var rows = {};
    changes.forEach(function (c) { rows[c.po] = later[c.po].map(function (x) { return x.sku + " x" + x.qty + " @" + x.eta; }).join("; "); });
    return { sku: req.sku, name: name(world, req.sku), from: req.from, to: req.to, qty: on.reduce(function (t, x) { return t + x.qty; }, 0), incoming: incoming, changes: changes, later: rows };
  }

  var api = { list: list, move: move };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InboxDeliveries = api;
})(this);
