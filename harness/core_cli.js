// Runs src/core.js for the service, so the run API decides with the same code n8n runs.
// stdin: {op: "clean", email} | {op: "screen", email, seen, world} | {op: "decide", email, model, orders, world} | {op: "check", text, facts}
const fs = require("fs");
const C = require("../src/core.js");
const req = JSON.parse(fs.readFileSync(0, "utf8"));
let out;
try {
  if (req.op === "clean") {
    out = { email: C.clean(req.email) };
  } else if (req.op === "screen") {
    const msg = C.normalize(req.email);
    out = { msg: msg, screen: C.prescreen(msg, req.seen || [], req.world) };
  } else if (req.op === "decide") {
    const msg = C.normalize(req.email);
    const screen = C.prescreen(msg, [], req.world);
    out = { msg: msg, decision: C.decide(msg, screen, req.model, { orders: req.orders || [] }, req.world) };
  } else if (req.op === "check") {
    out = { reason: C.checkReply(req.text, req.facts || []) };
  } else {
    out = { error: "unknown op " + req.op };
  }
} catch (e) {
  out = { error: String((e && e.stack) || e) };
}
process.stdout.write(JSON.stringify(out));
