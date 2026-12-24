// The whole workflow run as one function, for the live demo. It calls the same
// core.js functions the n8n Code nodes call, in the same order; tests/test_parity.py
// checks it against a replay of workflow/inbox-agent.json.
(function (root) {
  "use strict";
  var C = typeof module !== "undefined" && module.exports ? require("./core.js") : root.InboxCore;

  var ROUTE_NODE = { orders: "Orders sheet: upsert", quotes: "HubSpot: create deal", support: "Helpdesk: create ticket",
    accounts: "AP inbox: append", review: "Review queue: append", error: "Error queue: append" };

  // What a decision leaves behind for the next ones: the order, the stock it takes, a change or an order nobody settled yet.
  function remember(state, msg, d) {
    if (d.route === "orders" && !d.duplicate) {
      state.orders.push(Object.assign({}, d.record.row));
      (d.items || []).forEach(function (l) { if (state.stock[l.sku]) state.stock[l.sku].free -= l.qty; });  // enough was free, or it would not be here
    }
    if (d.request) state.requests.push(d.request);
    if (!d.apart && d.route === "review" && d.type === "purchase_order" && d.record && d.record.key) state.waiting.push({ po: d.record.key, mail: msg.id, customer: d.record.row.customer });
  }

  function runInbox(emails, answers, world, opts) {
    opts = opts || {};
    var failures = opts.failures || {};
    var seen = [], out = [];
    var state = { orders: JSON.parse(JSON.stringify(world.orders_sheet)), stock: JSON.parse(JSON.stringify(world.stock)), requests: [], waiting: [] };
    emails.forEach(function (e) {
      var msg = C.normalize(e);
      var screen = C.prescreen(msg, seen, world);
      seen.push(msg.message_id);
      var path = ["Gmail Trigger", "Read Orders sheet", "Read Stock sheet", "Normalize", "Pre-screen", "Needs the model?"];
      if (screen.action !== "continue") {
        var held = screen.action === "quarantine";
        path.push("Quarantined?", held ? "Quarantine: append" : "Archive or skip");
        out.push({ id: e.id, msg: msg, screen: screen, route: held ? "quarantine" : screen.action === "archive" ? "archived" : "skipped", path: path, issues: [], flags: [screen.reason], draft: null });
        return;
      }
      var rec = answers[e.id];
      var attempts = { "Claude: read email": rec && !rec.error ? 1 : 3 };
      var model = rec ? rec : { error: "model reply was not valid JSON" };
      path.push("Claude: read email", "Decide", "Route");
      var d = C.decide(msg, screen, model, state, Object.assign({}, world, { stock: state.stock }));
      remember(state, msg, d);
      var node = ROUTE_NODE[d.route];
      if (node) path.push(node);
      var fail = failures[node + "|" + msg.message_id] || 0;
      if (fail) attempts[node] = Math.min(fail + 1, 3);
      if (fail >= 3) { d.issues.push(node + ": HTTP 429"); d.route = "error"; d.draft = null; path.push("Error queue: append"); }
      if (d.draft && ["orders", "quotes", "support", "status"].indexOf(d.route) >= 0) path.push("Has a draft?", "Gmail: save draft");
      else if (["orders", "quotes", "support", "status"].indexOf(d.route) >= 0) path.push("Has a draft?");
      out.push(Object.assign({ msg: msg, screen: screen, path: path, attempts: attempts }, d));
    });
    out.state = state;
    return out;
  }

  var api = { runInbox: runInbox, remember: remember, ROUTE_NODE: ROUTE_NODE };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InboxPipeline = api;
})(this);
