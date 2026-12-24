// Runs the shared JavaScript for the service, so the run API decides with the same code n8n and the page run.
// stdin: {op, ...} as below, stdout: one JSON object.
const fs = require("fs");
const C = require("../src/core.js");
const Cases = require("../src/cases.js");
const Shift = require("../src/shift.js");
const Deliveries = require("../src/deliveries.js");
const req = JSON.parse(fs.readFileSync(0, "utf8"));

function decide() {
  const msg = C.normalize(req.email);
  const screen = C.prescreen(msg, [], req.world);
  const ctx = { orders: req.orders || [], requests: req.requests || [], waiting: req.waiting || [], settling: req.op === "settle" };
  return { msg: msg, decision: C.decide(msg, screen, req.model, ctx, req.world) };
}
const ops = {
  clean: () => ({ email: C.clean(req.email) }),
  screen: () => { const msg = C.normalize(req.email); return { msg: msg, screen: C.prescreen(msg, req.seen || [], req.world) }; },
  decide: decide,
  settle: () => { const out = decide(); if (out.decision.plan) out.settlement = C.settle(out.decision.plan, req.choice, out.msg, req.world); return out; },
  close: () => ({ why: C.closeError(req.mail, req.outcome, req.lead) }),
  check: () => ({ reason: C.checkReply(req.text, req.facts || []) }),
  cases: () => ({ cases: Cases.buildCases(req.mails, req.orders, req.world) }),
  shift: () => { const items = Shift.items(req.mails, req.world, req.now); return { items: items, people: req.people, plan: Shift.plan(items, req.people, req.world, req.now) }; },
  deliveries: () => ({ deliveries: Deliveries.list(req.stock, req.orders, req.world) }),
  // "error" is kept for a crash; a move that can't be made says so in "bad"
  move_delivery: () => { const m = Deliveries.move(req.move, req.stock, req.orders, req.world, req.today, req.writers); return m.error ? { bad: m.error } : m; },
  rule_errors: () => ({ errors: C.ruleErrors(req.rule, req.world) }),
  rule_test: () => C.testRule(req.rule, req.kept),
};
let out;
try {
  out = ops[req.op] ? ops[req.op]() : { error: "unknown op " + req.op };
} catch (e) {
  out = { error: String((e && e.stack) || e) };
}
process.stdout.write(JSON.stringify(out));
