// The shift: when each open email is due, in working hours, and who should take which one so that as few as
// possible are late. Used by the service and the page; nothing here changes an email.
(function (root) {
  "use strict";
  var MIN = 60000;

  function open(world, t) {
    var d = new Date(t), iso = d.toISOString().slice(0, 10), s = world.shift;
    if (s.days.indexOf(d.getUTCDay()) < 0 || (s.holidays || []).indexOf(iso) >= 0) return null;
    var day = Date.parse(iso + "T00:00:00Z");
    return [day + s.hours[0] * 60 * MIN, day + s.hours[1] * 60 * MIN];
  }
  // t plus n working minutes. Time outside opening hours does not count.
  function addWork(world, t, minutes) {
    var left = minutes * MIN;
    for (var i = 0; i < 400; i++) {
      var h = open(world, t);
      if (h && t < h[1]) {
        t = Math.max(t, h[0]);
        if (t + left <= h[1]) return t + left;
        left -= h[1] - t;
      }
      t = Date.parse(new Date(t).toISOString().slice(0, 10) + "T00:00:00Z") + 24 * 60 * MIN;
    }
    throw new Error("the shift has no working days");
  }
  function workBetween(world, a, b) {
    if (b < a) return -workBetween(world, b, a);
    var sum = 0, t = a;
    for (var i = 0; i < 400 && t < b; i++) {
      var h = open(world, t);
      if (h) sum += Math.max(0, Math.min(b, h[1]) - Math.max(t, h[0]));
      t = Date.parse(new Date(t).toISOString().slice(0, 10) + "T00:00:00Z") + 24 * 60 * MIN;
    }
    return Math.round(sum / MIN);
  }

  // m: { id, received, type, issue, route, held, lead, first, assign, group, priority, claim }
  function kind(m) {
    if (m.held || m.spoof) return "security";
    if (m.route === "error") return "error";
    if (m.type === "support") return /damaged|wrong_item/.test(m.issue || "") ? "complaint" : "question";
    return { purchase_order: "order", order_change: "change", quote_request: "quote", order_status: "question", payment_change: "security", invoice: "question" }[m.type] || "question";
  }
  function items(mails, world, now) {
    return mails.map(function (m) {
      var k = kind(m), t = world.shift.targets[k] * (m.priority || m.first ? 0.5 : 1);
      var due = addWork(world, Date.parse(m.received), t);
      return { id: m.id, kind: k, due: due, effort: world.shift.effort[k], lead: !!m.lead, assign: m.claim || m.assign || null, group: m.group || m.id, left: workBetween(world, now, due), first: !!m.first };
    }).sort(function (a, b) { return a.due - b.due || (a.id < b.id ? -1 : 1); });
  }

  // Everyone works through their own pile in order of due time.
  function timeline(world, now, piles) {
    var out = {}, late = 0, over = 0;
    Object.keys(piles).forEach(function (p) {
      var t = now;
      out[p] = piles[p].slice().sort(function (a, b) { return a.due - b.due || (a.id < b.id ? -1 : 1); }).map(function (x) {
        var start = addWork(world, t, 0), end = addWork(world, t, x.effort);
        t = end;
        if (end > x.due) { late++; over += workBetween(world, x.due, end); }
        return { id: x.id, start: start, end: end, late: end > x.due };
      });
    });
    return { piles: out, late: late, over: over };
  }
  function splits(piles) {  // orders or customers handled by more than one person
    var who = {}, n = 0;
    Object.keys(piles).forEach(function (p) { piles[p].forEach(function (x) { (who[x.group] = who[x.group] || {})[p] = 1; }); });
    Object.keys(who).forEach(function (g) { n += Object.keys(who[g]).length - 1; });
    return n;
  }
  function better(a, b) { return a.late !== b.late ? a.late < b.late : a.over !== b.over ? a.over < b.over : a.splits !== b.splits ? a.splits < b.splits : a.spread < b.spread; }

  // people: [{ id, lead, away }]. Deals the mail out by due time to whoever can be done first, then keeps moving
  // single emails or trading two (a good split, not always the very best one) while that makes fewer late, less late, or keeps one customer with one person.
  function plan(list, people, world, now) {
    var here = people.filter(function (p) { return !p.away; }), piles = {}, nobody = [];
    here.forEach(function (p) { piles[p.id] = []; });
    function may(p, x) { return (!x.lead || p.lead) && (!x.assign || x.assign === p.id || !here.some(function (q) { return q.id === x.assign; })); }
    function load(p) { return piles[p.id].reduce(function (t, y) { return t + y.effort; }, 0); }
    function score() {
      var s = timeline(world, now, piles), l = here.map(load);
      s.splits = splits(piles);
      s.spread = l.length ? Math.max.apply(null, l) - Math.min.apply(null, l) : 0;
      return s;
    }
    list.forEach(function (x) {
      var can = here.filter(function (p) { return may(p, x); });
      if (!can.length) return nobody.push(x.id);
      can.sort(function (a, b) { return load(a) - load(b) || (a.lead === b.lead ? 0 : a.lead ? 1 : -1) || (a.id < b.id ? -1 : 1); });
      piles[can[0].id].push(x);
    });
    function trade(a, b, x, y) {
      piles[a.id].splice(piles[a.id].indexOf(x), 1, y);
      piles[b.id].splice(piles[b.id].indexOf(y), 1, x);
    }
    var best = score();
    for (var round = 0, moved = true; moved && round < (list.length > 80 ? 2 : 12); round++) {
      moved = false;
      list.forEach(function (x, i) {
        var from = here.filter(function (p) { return piles[p.id].indexOf(x) >= 0; })[0];
        if (!from) return;
        here.forEach(function (to) {
          if (to === from || !may(to, x)) return;
          piles[from.id].splice(piles[from.id].indexOf(x), 1); piles[to.id].push(x);
          var s = score();
          if (better(s, best)) { best = s; from = to; moved = true; }
          else { piles[to.id].pop(); piles[from.id].push(x); }
        });
        if (list.length <= 80) list.slice(i + 1).forEach(function (y) {  // or two people trade one email each; too many pairs to try on a long list
          var to = here.filter(function (p) { return piles[p.id].indexOf(y) >= 0; })[0];
          if (!to || to === from || !may(to, x) || !may(from, y)) return;
          trade(from, to, x, y);
          var s = score();
          if (better(s, best)) { best = s; from = to; moved = true; }
          else trade(from, to, y, x);
        });
      });
    }
    var who = {}, end = {};
    Object.keys(best.piles).forEach(function (p) { best.piles[p].forEach(function (x) { who[x.id] = p; end[x.id] = x; }); });
    return { piles: best.piles, late: best.late + nobody.length, over: best.over, who: who, end: end, nobody: nobody, splits: best.splits };
  }

  var api = { addWork: addWork, workBetween: workBetween, kind: kind, items: items, plan: plan };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InboxShift = api;
})(this);
