// Decision logic for the shared-inbox workflow. The same file is pasted into the
// n8n Code nodes (workflow/build.py), run by the replay harness, and used by the
// live demo, so what you test is what runs in n8n.
//
// The model classifies and extracts; this code decides. Nothing here sends mail:
// replies are only ever saved as drafts for a person to approve.

const DIGITS = /\d(?:[ .\u00a0\u2009\u202f-]?\d){12,}/g;
const ACCOUNT = /\b[A-Z]{2}\d{2}(?:[ \u00a0\u202f-]?[A-Z0-9]{1,4}){3,8}\b/gi;
const IBAN = /\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b/g;
const PO_RE = /^PO-\d{4}-\d{4}$/;
const TYPES = ["purchase_order", "order_change", "quote_request", "support", "order_status", "invoice", "payment_change", "other"];

// The address is the last <...> outside quotes. A sender picks the name in front of it, and can write an address there.
function domainOf(from) {
  const all = String(from).replace(/"(?:[^"\\]|\\.)*"/g, "").match(/<[^<>]*>/g);
  const addr = (all ? all[all.length - 1].slice(1, -1) : String(from)).trim().toLowerCase(), at = addr.lastIndexOf("@");
  return { address: addr, local: at < 0 ? addr : addr.slice(0, at), domain: at < 0 ? "" : addr.slice(at + 1) };
}
function shownName(from) {
  const s = String(from), at = s.lastIndexOf("<");
  return at < 0 ? "" : s.slice(0, at).replace(/["\\]/g, "").trim();
}

function luhn(digits) {
  let sum = 0, alt = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let n = +digits[i];
    if (alt) { n *= 2; if (n > 9) n -= 9; }
    sum += n; alt = !alt;
  }
  return sum % 10 === 0;
}

function ibanOk(s) {
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(s)) return false;
  let rest = 0;
  for (const c of s.slice(4) + s.slice(0, 4)) for (const d of String(parseInt(c, 36))) rest = (rest * 10 + +d) % 97;
  return rest === 1;
}

// Card numbers (Luhn-valid) and IBANs never reach the model or a sheet.
function redact(text) {
  const found = [];
  let out = String(text || "").replace(DIGITS, (m) => {
    // An expiry date or a security code may follow the card number, so whole groups of digits are tried, not only all of them.
    const parts = m.split(/([^\d])/);
    for (let i = 0; i < parts.length; i += 2) {
      for (let j = parts.length - 1; j >= i; j -= 2) {
        const d = parts.slice(i, j + 1).join("").replace(/\D/g, "");
        if (d.length < 13 || d.length > 19 || !luhn(d)) continue;
        found.push("card number");
        return parts.slice(0, i).join("") + "[card number removed]" + parts.slice(j + 1).join("");
      }
    }
    return m;
  });
  out = out.replace(ACCOUNT, (m) => {  // any case, spaces or dashes, when the check digits are right
    const parts = m.split(/([^A-Za-z0-9])/);
    for (let j = parts.length - 1; j >= 0; j -= 2) {
      if (!ibanOk(parts.slice(0, j + 1).join("").replace(/[^A-Za-z0-9]/g, "").toUpperCase())) continue;
      found.push("bank account");
      return "[bank account removed]" + parts.slice(j + 1).join("");
    }
    return m;
  });
  out = out.replace(IBAN, () => { found.push("bank account"); return "[bank account removed]"; });
  return { text: out, found: Array.from(new Set(found)) };
}

// The same email with card and account numbers taken out of the subject, the text and the attachments.
// The service stores this version; the original is never written down.
function clean(email) {
  const found = new Set(email.redacted || []);
  const strip = (t) => { const r = redact(t); r.found.forEach((f) => found.add(f)); return r.text; };
  return Object.assign({}, email, {
    subject: strip(email.subject), text: strip(email.text),
    attachments: (email.attachments || []).map((a) => Object.assign({}, a, { name: strip(a.name), text: strip(a.text) })),
    redacted: Array.from(found),
  });
}

function normalize(raw) {
  const email = clean(raw);
  const sender = domainOf(email.from);
  return {
    id: email.id, message_id: email.message_id, thread_id: email.thread_id || "", subject: email.subject, received: email.received,
    from: email.from, sender: sender.address, local: sender.local, domain: sender.domain,
    headers: email.headers || {}, released: email.released || null, text: email.text, redacted: email.redacted, attachments: email.attachments,
  };
}

// Objects keyed by data from outside (a SKU, a domain) must not find "constructor" on the prototype.
function own(map, key) { return map && Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined; }

// Lookalike domains: same as a known one after undoing common swaps, but not identical.
function skeleton(d) {
  return d.toLowerCase().replace(/rn/g, "m").replace(/vv/g, "w").replace(/[1|]/g, "l").replace(/0/g, "o").replace(/5/g, "s");
}
function editDistance(a, b) {
  const dp = Array.from({ length: a.length + 1 }, (_, i) => [i].concat(new Array(b.length).fill(0)));
  for (let j = 1; j <= b.length; j++) dp[0][j] = j;
  for (let i = 1; i <= a.length; i++)
    for (let j = 1; j <= b.length; j++)
      dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return dp[a.length][b.length];
}
function lookalike(domain, known) {
  if (known.indexOf(domain) >= 0) return null;
  const label = (d) => orgDomain(d).split(".")[0];
  for (const k of known) {
    if (domain.indexOf(k + ".") === 0 || (label(k).length > 5 && label(k) === label(domain) && orgDomain(k) !== orgDomain(domain))) return k;  // the same name under another ending
    if (skeleton(k) === skeleton(domain) || editDistance(k, domain) <= 2) return k;
  }
  return null;
}

// ---------- who sent it ----------
const RISKY = /\.(exe|scr|com|pif|bat|cmd|ps1|vbs?|jse?|wsf|hta|lnk|msi|jar|apk|dll|reg|iso|img|vhdx?|html?|shtml|svg)$/i;
const MACRO = /\.(docm|dotm|xlsm|xltm|xlsb|pptm|potm|ppam|xlam)$/i;
const ARCHIVE = /\.(zip|rar|7z|gz|tar|cab|ace)$/i;
const PLAIN = /\.(pdf|docx?|xlsx?|csv|txt|jpe?g|png|gif|heic)\.[a-z0-9]{2,5}$/i;
const PROGRAM = /x-msdownload|x-msdos|x-executable|x-sh|javascript|x-ms-installer|java-archive|vnd\.microsoft\.portable-executable/i;

// Mail tools hand headers over in different shapes: any case, a list, or the whole line with its name in front.
function headerMap(headers) {
  const out = {};
  Object.keys(headers || {}).forEach((k) => {
    const key = k.toLowerCase(), v = [].concat(headers[k]).map((x) => {
      const s = String(x);
      return s.slice(0, key.length + 1).toLowerCase() === key + ":" ? s.slice(key.length + 1).trim() : s;
    });
    out[key] = v;
  });
  return out;
}

// Two labels are enough here; with real customers under .co.uk and the like, use the public suffix list.
function orgDomain(d) { return String(d || "").toLowerCase().split(".").slice(-2).join("."); }

// What our own mail server found out about the sender. A sender can write an Authentication-Results header too,
// so only the ones that carry our server's name count, and of those the first, which our server put on top.
function senderAuth(msg, world) {
  const mine = String(world.auth_server || "").toLowerCase();
  const line = (headerMap(msg.headers)["authentication-results"] || []).find((v) => mine && v.trim().toLowerCase().split(/[\s;]/)[0] === mine);
  if (!line) return { checked: false };
  const get = (m) => { const r = line.match(new RegExp("(?:^|[;\\s])" + m + "=([a-z]+)", "i")); return r ? r[1].toLowerCase() : "none"; };
  return { checked: true, spf: get("spf"), dkim: get("dkim"), dmarc: get("dmarc") };
}

function fileRisk(a) {
  const name = String(a.name || ""), type = String(a.type || "");
  if (PROGRAM.test(type) && !RISKY.test(name)) return "is a program with the name of a document";
  if (PLAIN.test(name) && (RISKY.test(name) || PROGRAM.test(type))) return "is a program dressed up as a document";
  if (RISKY.test(name)) return "can run code when opened";
  if (MACRO.test(name)) return "carries macros";
  if (ARCHIVE.test(name)) return "is an archive nobody has looked into";
  return null;
}

// stop: not even the model reads it until a person lets it in. check: it is read, and a person decides.
function trust(msg, world) {
  const reasons = [], add = (level, id, text) => reasons.push({ level: level, id: id, text: text });
  const known = Object.keys(world.customers).concat(world.suppliers), isKnown = known.indexOf(msg.domain) >= 0;
  const auth = senderAuth(msg, world), h = headerMap(msg.headers);
  if ((world.blocked || []).indexOf(msg.domain) >= 0) add("stop", "blocked", msg.domain + " is blocked");
  (msg.attachments || []).forEach((a) => { const why = a.dropped ? null : fileRisk(a); if (why) add("stop", "file", a.name + " " + why); });
  if (auth.checked && auth.dmarc === "fail") add(isKnown ? "stop" : "check", "auth", isKnown ? "not sent by " + msg.domain + ": its own domain policy (DMARC) rejects this server" : msg.domain + " fails its own sender check (DMARC)");
  else if (auth.checked && isKnown && auth.dmarc !== "pass" && auth.dkim !== "pass" && auth.spf !== "pass") add("check", "auth", "nothing proves this came from " + msg.domain);
  const like = lookalike(msg.domain, known);
  if (like) add("check", "lookalike", "sender domain " + msg.domain + " imitates " + like);
  const reply = h["reply-to"] ? domainOf(h["reply-to"][0]).domain : "";
  if (reply && orgDomain(reply) !== orgDomain(msg.domain)) add("check", "reply_to", "answers would go to " + reply + ", not " + msg.domain);
  const shown = shownName(msg.from).toLowerCase();
  const claims = isKnown ? null : known.find((k) => shown.indexOf(k) >= 0);
  if (claims) add("check", "name", "the name shown says " + claims + ", the address does not");
  const verdict = reasons.some((r) => r.level === "stop") ? "stop" : reasons.length ? "check" : "ok";
  return { verdict: verdict, reasons: reasons, auth: auth, known: isKnown };
}

// ---------- order lines ----------
function formatItems(lines) { return lines.map((l) => l.sku + " x" + l.qty + " @" + fmt(l.unit_price)).join("; "); }
function parseItems(text) {
  return String(text || "").split(";").map((p) => p.trim().match(/^(\S+) x(\d+) @(\d+(?:\.\d+)?)$/)).filter(Boolean)
    .map((m) => ({ sku: m[1], qty: +m[2], unit_price: +m[3] }));
}
function sumLines(lines) { return money(lines.reduce((t, l) => t + l.qty * l.unit_price, 0)); }
// "SKU x8 @2026-12-02": units of an order that wait for a delivery to us.
function parseLater(text) {
  return String(text || "").split(";").map((p) => p.trim().match(/^(\S+) x(\d+) @(\d{4}-\d{2}-\d{2})$/)).filter(Boolean).map((m) => ({ sku: m[1], qty: +m[2], eta: m[3] }));
}
function sameLines(a, b) {
  const k = (x) => x.filter((l) => l.qty > 0).map((l) => l.sku + "|" + l.qty).sort().join(";");
  return k(a) === k(b);
}
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
function day(iso) { const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? +p[2] + " " + MONTHS[+p[1] - 1] : String(iso); }
function units(n) { return n + (n === 1 ? " unit" : " units"); }

// A requested order or change, set against what is agreed, what is in stock and what the price list says.
// It decides nothing: it names the conflicts and the choices that settle them. settle() works one choice out.
// req: { po, lines: [{ sku, qty, unit_price }], full, ship_to, requested_date, cancel, total }
// full: the lines are the whole order (a new or resent PO). Otherwise they only change the products they name.
function realDate(s) { const d = new Date(String(s) + "T00:00:00Z"); return /^\d{4}-\d{2}-\d{2}$/.test(s) && !isNaN(d) && d.toISOString().slice(0, 10) === s; }
// A model answers in whatever shape it likes. What can't be used is named for a person, never guessed.
function readFields(raw, received, issues) {
  const f = Object.assign({}, raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {});
  const bad = (k) => issues.push("the " + k + " as read can't be used");
  const number = (v) => typeof v === "string" && /^\d+(\.\d+)?$/.test(v.trim()) ? Number(v) : v;
  if (f.lines != null && !(Array.isArray(f.lines) && f.lines.every((l) => l && typeof l === "object" && typeof l.sku === "string"))) { bad("order lines"); f.lines = []; }
  if (f.lines) f.lines = f.lines.map((l) => l.unit_price == null ? l : Object.assign({}, l, { unit_price: number(l.unit_price) }));
  ["total", "amount"].forEach((k) => { if (f[k] == null) return; f[k] = number(f[k]); if (!Number.isFinite(f[k])) { bad(k); f[k] = null; } });
  ["po_number", "ship_to", "requested_date", "invoice_number"].forEach((k) => { if (f[k] == null) return; if (typeof f[k] === "object") { bad(k.replace("_", " ")); f[k] = null; } else f[k] = String(f[k]).trim(); });
  if (f.requested_date && !(realDate(f.requested_date) && f.requested_date >= String(received || "").slice(0, 10))) {
    issues.push("asks for delivery on " + f.requested_date + (realDate(f.requested_date) ? ", which has passed" : ", which is not a date"));
    f.requested_date = null;
  }
  return f;
}
// The same product on two lines of one PO is one line for the sum of both.
function joinLines(lines) {
  return (lines || []).reduce((a, l) => {
    const same = a.find((x) => x.sku === l.sku && (x.unit_price == null ? null : x.unit_price) === (l.unit_price == null ? null : l.unit_price));
    if (same && Number.isInteger(l.qty) && Number.isInteger(same.qty) && l.qty > 0 && same.qty > 0) same.qty += l.qty; else a.push(Object.assign({}, l));
    return a;
  }, []);
}

function planOrder(req, order, customer, world) {
  const base = order ? parseItems(order.items) : [], status = order ? order.status || "New" : null;
  const want = {};
  base.forEach((l) => { want[l.sku] = req.full || req.cancel ? 0 : l.qty; });
  if (!req.cancel) (req.lines || []).forEach((l) => { want[l.sku] = l.qty; });
  const stated = {};
  (req.lines || []).forEach((l) => { if (l.unit_price != null) stated[l.sku] = money(l.unit_price); });
  const locked = status === "Shipped" || status === "Delivered", later = parseLater(order && order.later);
  const conflicts = [], lines = Object.keys(want).map((sku) => {
    const p = own(world.products, sku) || { name: sku, price: 0 }, was = base.find((l) => l.sku === sku);
    const from = was ? was.qty : 0, to = want[sku], st = own(world.stock, sku) || { free: null, incoming: [] };
    // Units already set aside for this order stay its own; units it was waiting for are looked up again.
    const back = later.filter((x) => x.sku === sku).reduce((t, x) => t + x.qty, 0), held = from - back;
    const need = Math.max(0, to - held), have = st.free == null ? need : Math.min(need, Math.max(0, st.free)), short = need - have;
    let eta = null, sum = back - (st.promised || 0);
    if (short) for (const x of (st.incoming || []).slice().sort((a, b) => a.eta < b.eta ? -1 : 1)) { sum += x.qty; if (sum >= short) { eta = x.eta; break; } }
    const l = { sku: sku, name: p.name, from: from, to: to, agreed: was ? was.unit_price : null, list: p.price, stated: own(stated, sku) == null ? null : stated[sku], free: st.free, held: held, back: back, short: short, eta: eta };
    if (locked) return l;
    if (short && (short > back || !eta)) conflicts.push({ id: "stock", sku: sku, text: units(short) + " of " + sku + " short, " + (eta ? "next delivery " + day(eta) : "no delivery planned") });
    if (l.stated != null && to > from && l.stated !== money(p.price) && l.stated !== l.agreed) conflicts.push({ id: "price", sku: sku, text: sku + " at EUR " + fmt(l.stated) + ", price list EUR " + fmt(p.price) });
    return l;
  });
  const moved = lines.some((l) => l.from !== l.to), shipTo = req.ship_to && (!order || req.ship_to !== order.ship_to) ? req.ship_to : null;
  if (locked) conflicts.push({ id: "locked", text: req.po + " is already " + status.toLowerCase() });
  else if (status === "Picking" && (moved || shipTo)) conflicts.push({ id: "picking", text: req.po + " is being picked" });
  if (order && shipTo) conflicts.push({ id: "address", text: "new delivery address: " + shipTo });
  if (!customer) conflicts.push({ id: "customer", text: "first order from this sender" });
  const own_sum = money((req.lines || []).reduce((t, l) => t + (l.unit_price != null ? l.unit_price : (own(world.products, l.sku) || { price: 0 }).price) * l.qty, 0));
  if (req.full && req.total != null && money(req.total) !== own_sum) conflicts.push({ id: "total", text: "PO total EUR " + fmt(req.total) + ", lines add up to EUR " + fmt(own_sum) });
  const has = (id) => conflicts.some((c) => c.id === id), requested = req.requested_date || (order && order.requested) || "";
  const choices = {}, pick = {};
  if (!locked && has("stock")) {
    const all = lines.filter((l) => l.short).every((l) => l.eta), last = lines.reduce((m, l) => l.eta && l.eta > m ? l.eta : m, "");
    choices.stock = (all ? ["split", "wait"] : []).concat(["trim"]);
    pick.stock = !all ? "trim" : requested && last <= requested ? "wait" : "split";
  }
  if (!locked && has("price")) { choices.price = ["list", "stated"]; pick.price = "list"; }
  return { po: req.po, kind: req.cancel ? "cancel" : order ? "change" : "order", status: status, lines: lines, before: base, conflicts: conflicts, choices: choices, pick: pick,
    ship_to: shipTo, address: shipTo || (order && order.ship_to) || req.ship_to || "", requested: requested, stated_total: req.full ? req.total : null, locked: locked,
    carrier: order && order.carrier || "", tracking: order && order.tracking || "", shipped: order && order.shipped || "" };
}

// One choice worked out: final lines, parcels, value, who has to approve and the reply. Pure, so the preview a
// person sees and the change that is written are the same calculation.
function settle(plan, choice, msg, world) {
  const c = Object.assign({}, plan.pick), bad = [];
  Object.keys(plan.choices).forEach((k) => { if (choice && choice[k] != null) { if (plan.choices[k].indexOf(choice[k]) < 0) bad.push(k + " is one of " + plan.choices[k].join(", ")); else c[k] = choice[k]; } });
  if (bad.length) return { error: bad.join("; ") };
  const g = greeting(msg), total0 = sumLines(plan.before);
  if (plan.locked) {
    const extra = plan.lines.filter((l) => l.to > l.from).map((l) => l.to - l.from + " x " + l.name + " at EUR " + fmt(l.list));
    const text = g + " " + plan.po + (plan.status === "Delivered" ? " has already been delivered" : " has already shipped") + (plan.tracking ? " with " + plan.carrier + ", tracking " + plan.tracking : "") + ", so we can't change it any more." +
      (extra.length ? " If you still need " + extra.join(" and ") + ", send us a new PO and we'll book it." : "") + (plan.lines.some((l) => l.to < l.from) ? " Tell us if you want to send anything back." : "") + (plan.ship_to ? " For another delivery address, please ask the carrier." : "");
    return { choice: c, lines: plan.before, parcels: [], before: total0, after: total0, delta: 0, given_away: 0, late: [], approver: "agent", why: [], text: text, row: null, stock: {}, promised: {} };
  }
  const parcels = {}, stock = {}, promised = {}, lines = [];
  let given = 0;
  plan.lines.forEach((l) => {
    const qty = c.stock === "trim" ? l.to - l.short : l.to, added = Math.max(0, qty - l.from), kept = Math.min(qty, l.from);
    const at = l.stated != null && c.price === "stated" ? l.stated : l.list;
    if (kept) lines.push({ sku: l.sku, qty: kept, unit_price: l.agreed });
    if (added) {
      const same = lines.find((x) => x.sku === l.sku && x.unit_price === money(at));
      if (same) same.qty += added; else lines.push({ sku: l.sku, qty: added, unit_price: money(at) });
      if (at < l.list) given += (l.list - at) * added;
    }
    const later = c.stock === "trim" ? 0 : l.short, now = qty - later;
    if (now) (parcels[""] = parcels[""] || []).push({ sku: l.sku, name: l.name, qty: now });
    if (later) (parcels[l.eta] = parcels[l.eta] || []).push({ sku: l.sku, name: l.name, qty: later });
    // What the choice does to stock: units given back to the shelf (negative: taken), and units promised from the next delivery.
    if (now !== l.held && l.free != null) stock[l.sku] = l.held - now;
    if (later !== l.back) promised[l.sku] = later - l.back;
  });
  let sent = Object.keys(parcels).sort().map((k) => ({ on: k || null, lines: parcels[k] }));
  if (c.stock === "wait") sent = [{ on: sent[sent.length - 1].on, lines: [].concat.apply([], sent.map((p) => p.lines)).reduce((a, l) => { const s = a.find((x) => x.sku === l.sku); if (s) s.qty += l.qty; else a.push(Object.assign({}, l)); return a; }, []) }];
  const after = sumLines(lines), why = [], has = (id) => plan.conflicts.some((x) => x.id === id);
  if (after > world.settings.lead_approval_over && after > total0) why.push("over EUR " + world.settings.lead_approval_over);
  if (given > 0) why.push("below the price list");
  if (has("address")) why.push("new delivery address");
  else if (msg.released && plan.ship_to) why.push("delivery address in a let-in email");
  if (has("customer")) why.push("new customer");
  if (plan.status === "Picking") why.push("already being picked");
  const late = plan.requested ? sent.filter((p) => p.on && p.on > plan.requested).map((p) => p.on) : [];
  const byName = (l) => l.qty + " x " + l.name, merged = lines.reduce((a, l) => { const s = a.find((x) => x.sku === l.sku); if (s) s.qty += l.qty; else a.push({ sku: l.sku, qty: l.qty, name: (own(world.products, l.sku) || { name: l.sku }).name }); return a; }, []);
  let text;
  if (!merged.length) text = g + " we've cancelled " + plan.po + ".";
  else {
    text = g + (plan.kind === "order" ? " thank you for " + plan.po + ". We've logged " : " " + plan.po + " is updated: ") + merged.map(byName).join("; ") + ". " + (plan.kind === "order" ? "Total" : "New total") + " EUR " + fmt(after) + " excluding VAT.";
    if (sent.length > 1) text += " " + sent.slice(1).map((p) => p.lines.map(byName).join("; ") + " will follow when stock comes in, expected " + day(p.on)).join(". ") + ". The rest can ship first.";
    else if (sent[0].on) text += " The order ships in one parcel when the missing stock comes in, expected " + day(sent[0].on) + ".";
    if (c.stock === "trim") text += " " + plan.lines.filter((l) => l.short).map((l) => l.short + " x " + l.name + " are not in stock, so we left them out").join("; ") + ".";
    if (c.price === "list") text += " " + plan.conflicts.filter((x) => x.id === "price").map((x) => { const l = plan.lines.find((y) => y.sku === x.sku); return "Please note that " + l.name + " is now EUR " + fmt(l.list) + ", not EUR " + fmt(l.stated); }).join(". ") + ".";
    if (has("total")) text += " Your PO states EUR " + fmt(plan.stated_total) + ", but the lines add up to the total above.";
    if (plan.ship_to && plan.kind === "change") text += " It goes to " + plan.ship_to + ".";
    if (has("price") || has("total")) text += " Let us know if you'd rather change or cancel the order.";
  }
  const row = { po: plan.po, total: after, lines: merged.length, items: formatItems(lines), ship_to: plan.address, requested: plan.requested, status: merged.length ? plan.status || "New" : "Cancelled",
    later: plan.lines.filter((l) => l.short && c.stock !== "trim").map((l) => l.sku + " x" + l.short + " @" + l.eta).join("; ") };
  return { choice: c, lines: lines, parcels: sent, before: total0, after: after, delta: money(after - total0), given_away: money(given), late: late, approver: why.length ? "lead" : "agent", why: why, text: text, row: row, stock: stock, promised: promised };
}

// When all that is missing is something only the customer knows, the way out is a question.
function question(msg, f, issues) {
  const all = issues.join("; "), g = greeting(msg);
  if (issues.indexOf(NOT_CONFIRMED) >= 0) return g + " we couldn't confirm that this email came from you, so we haven't acted on it. Please call us on the number you already have for us.";
  if (/could not be read/.test(all)) return g + " we couldn't open the attachment. Could you send it again as a PDF, or paste the order into the email?";
  if (/no order named/.test(all) || (/no valid PO number/.test(all) && /change an order/.test(all))) return g + " which order is this about? Please send us its PO number.";
  if (/no valid PO number/.test(all) && f.lines && f.lines.length) return g + " thanks for your order. Which PO number should we book it under?";
  if (/is not in the Orders sheet/.test(all)) return g + " we can't find " + f.po_number + ". Could you check the number?";
  if (/model unsure/.test(all)) return g + (/attach/i.test(msg.text) && !(msg.attachments || []).length ? " there was no attachment on your email. Could you send it again?" : " we're not sure what you need. Could you tell us a little more?");
  return null;
}

// ---------- rules people write ----------
// A rule can only make things stricter or decide who works on them: hold for a person, ask the lead, assign, put first.
// None can approve, release or send. Text is matched as plain words, never as a pattern.
// kept: past mail, { msg, out } as it was decided. What the rule would have done to it, email by email.
function testRule(rule, kept) {
  const rows = [];
  kept.forEach((k) => {
    if (!k.out.type || k.out.route === "error" || !ruleMatches(rule, k.msg, k.out)) return;
    const waited = k.out.route === "review", did = [];
    if (rule.then.hold && !waited && k.out.route !== "done") did.push("waits for a person");
    if (rule.then.lead && !waited && k.out.draft && k.out.draft.approver !== "lead") did.push("reply goes to the lead");
    if (rule.then.assign && k.out.assign !== rule.then.assign) did.push("assigned");
    if (rule.then.first && !k.out.first) did.push("goes first");
    rows.push({ id: k.msg.id, subject: k.msg.subject, was: k.out.route, did: did });
  });
  return { rows: rows, changed: rows.filter((r) => r.did.length).length, held: rows.filter((r) => r.did.indexOf("waits for a person") >= 0).length, seen: kept.length };
}
const RULE_WHEN = ["type", "customer", "domain", "over", "sku", "words"], RULE_THEN = ["hold", "lead", "assign", "first"];
function ruleErrors(rule, world) {
  const e = [], w = rule.when || {}, t = rule.then || {};
  if (!String(rule.name || "").trim() || String(rule.name).length > 80) e.push("a name of up to 80 characters");
  if (!Object.keys(w).some((k) => w[k] !== "" && w[k] != null)) e.push("at least one condition");
  if (!Object.keys(t).some((k) => t[k])) e.push("something to do");
  Object.keys(w).forEach((k) => { if (RULE_WHEN.indexOf(k) < 0) e.push("no condition called " + k); });
  Object.keys(t).forEach((k) => { if (RULE_THEN.indexOf(k) < 0) e.push("no action called " + k); });
  if (w.type && TYPES.indexOf(w.type) < 0) e.push("a known kind of mail");
  if (w.over != null && w.over !== "" && !(typeof w.over === "number" && w.over >= 0)) e.push("an amount of 0 or more");
  if (w.sku && !own(world.products, w.sku)) e.push("a product from the price list");
  if (w.customer && !own(world.customers, w.customer)) e.push("a known customer");
  if (w.words && String(w.words).length > 200) e.push("up to 200 characters of words");
  if (t.assign && !own(world.users, t.assign)) e.push("a person on the team");
  return e;
}
function ruleMatches(rule, msg, out) {
  const w = rule.when, skus = (out.items || []).map((l) => l.sku);
  if (w.type && w.type !== out.type) return false;
  if (w.customer && w.customer !== msg.domain) return false;
  if (w.domain && w.domain.toLowerCase() !== msg.domain) return false;
  if (w.over != null && w.over !== "" && !(out.amount > w.over)) return false;
  if (w.sku && skus.indexOf(w.sku) < 0) return false;
  if (w.words) {
    const hay = (msg.subject + "\n" + msg.text).toLowerCase();
    if (!String(w.words).toLowerCase().split(",").map((x) => x.trim()).filter(Boolean).some((x) => hay.indexOf(x) >= 0)) return false;
  }
  return true;
}

// Before any model call: loops, bulk mail, duplicates, senders and files that can't be trusted.
function prescreen(msg, seen, world) {
  const h = headerMap(msg.headers), first = (k) => (h[k] ? h[k][0].toLowerCase() : "");
  if (seen.indexOf(msg.message_id) >= 0) return { action: "ignore", reason: "same Message-ID already processed (trigger delivered it twice)" };
  const t = trust(msg, world);
  if (t.verdict === "stop" && !msg.released) return { action: "quarantine", reason: t.reasons.filter((r) => r.level === "stop").map((r) => r.text).join("; "), trust: t };
  if ((first("auto-submitted") && first("auto-submitted") !== "no") || /^(automatic reply|auto:|out of office)/i.test(msg.subject))
    return { action: "ignore", reason: "automatic reply; answering it could start a mail loop", trust: t };
  if (h["list-unsubscribe"] || first("precedence") === "bulk")
    return { action: world.settings.archive_newsletters ? "archive" : "ignore", reason: "newsletter or bulk mail", trust: t };
  const like = t.reasons.find((r) => r.id === "lookalike");
  if (like) return { action: "continue", flag: "lookalike", reason: like.text, trust: t };
  return { action: "continue", trust: t };
}

function money(n) { return Math.round(n * 100) / 100; }
function fmt(n) { return money(n).toFixed(2); }

function validateLines(lines, world, needPrice) {
  const issues = [];
  (lines || []).forEach((l) => {
    const p = own(world.products, l.sku);
    if (!p) { issues.push("unknown product " + l.sku); return; }
    if (!(Number.isInteger(l.qty) && l.qty > 0)) issues.push("bad quantity for " + l.sku);
    if (lines.filter((x) => x.sku === l.sku).length > 1 && lines.find((x) => x.sku === l.sku) === l) issues.push(l.sku + " is listed twice and the lines disagree");
    if (l.unit_price != null && !(Number.isFinite(l.unit_price) && l.unit_price >= 0)) issues.push("price of " + l.sku + " is not a number");
    else if (needPrice && l.unit_price != null && money(l.unit_price) !== money(p.price))
      issues.push(l.sku + " at EUR " + fmt(l.unit_price) + " but the price list says EUR " + fmt(p.price));
  });
  if (!lines || !lines.length) issues.push("no order lines found");
  return issues;
}

function priced(lines, world) {
  return lines.map((l) => {
    const p = own(world.products, l.sku);
    return { sku: l.sku, name: p ? p.name : l.sku, qty: l.qty, unit_price: p ? p.price : null, line_total: p ? money(p.price * l.qty) : null };
  });
}

// Every number and date in a reply must come from the facts code allowed;
// discounts, guarantees and delivery promises are never left to the model.
function checkReply(text, facts) {
  if (!text) return "no draft";
  const banned = [[/\b\d+ ?% ?(off|discount)\b|\bdiscount|\bpercent\b|\brabatt\b|\bfree of charge\b|\bfor free\b|\bno (extra )?charge\b/i, "offers a discount"], [/\bguarantee/i, "makes a guarantee"],
    [/\brefund|\bmoney back\b|\bcompensat/i, "promises money back"],
    [/\b(be there|arriv\w*|deliver\w*|ship\w*|with you)\b[^.!?]{0,30}\b(today|tonight|tomorrow|(this|next) week|(mon|tues|wednes|thurs|fri|satur|sun)day)\b/i, "promises a delivery date"],
    [/\bship (it )?today\b|\bwill arrive\b|\barrive (on|by)?\s*(mon|tue|wed|thu|fri|sat|sun)/i, "promises a delivery date"]];
  for (const [re, why] of banned) if (re.test(text)) return why;
  const allowed = new Set();
  facts.forEach((f) => String(f).replace(/,/g, "").match(/\d+(?:\.\d+)?/g)?.forEach((n) => allowed.add(String(+n))));
  const nums = (text.replace(/,/g, "").match(/\d+(?:\.\d+)?/g) || []).map((n) => String(+n));
  const stray = nums.filter((n) => !allowed.has(n));
  const dates = (t) => {
    const at = [], put = (d, m) => { const i = MONTHS.findIndex((x) => x.toLowerCase() === m.toLowerCase()); at.push(+d + " " + MONTHS[i]); };
    t.replace(new RegExp("\\b(\\d{1,2})(?:st|nd|rd|th)?(?: of)? (" + MONTHS.join("|") + ")\\b", "gi"), (_, d, m) => put(d, m));
    t.replace(new RegExp("\\b(" + MONTHS.join("|") + ") (\\d{1,2})\\b", "gi"), (_, m, d) => put(d, m));
    t.replace(/\b\d{4}-(\d{2})-(\d{2})\b/g, (_, m, d) => { if (MONTHS[+m - 1]) at.push(+d + " " + MONTHS[+m - 1]); });
    return at;
  };
  const known = facts.reduce((a, f) => a.concat(dates(String(f))), []), wrong = dates(text).find((d) => known.indexOf(d) < 0);
  if (!stray.length && wrong) return "names " + wrong + ", which is not in the order data";
  const link = (text.match(/\b(?:https?:\/\/|www\.)\S+/gi) || []).find((u) => !facts.some((f) => String(f).indexOf(u) >= 0));
  if (link) return "has a link that is not in the order data";
  if (stray.length) return "states " + Array.from(new Set(stray)).join(", ") + ", which is not in the order data";
  return null;
}

function approver(amount, world) { return amount != null && amount > world.settings.lead_approval_over ? "lead" : "agent"; }

// The model's reading of the email -> what the workflow does.
// An email the lead let in is read and can be answered, but it moves no order, bill or bank detail until somebody has
// spoken to the sender outside email. Even then it stays a change of its own: no other email joins it, and it joins none.
const NOT_CONFIRMED = "sender not confirmed outside email";
const CHANNELS = { phone: "by phone, on a number we already had", in_person: "in person" };
function confirmed(msg) { return !!(msg.released && msg.released.confirmed); }
// Why a let-in email can't be closed this way: { need: "confirm" | "lead", text }, or null.
function closeError(m, outcome, lead) {
  if (!m.released || (outcome !== "accepted" && !(outcome === "handled" && m.type === "payment_change"))) return null;
  if (!confirmed(m)) return { need: "confirm", text: "confirm the sender by phone or in person first" };
  return m.type === "payment_change" && !lead ? { need: "lead", text: "a bank change from a let-in email is closed by the operations lead" } : null;
}

function decide(msg, screen, model, ctx, world) {
  const s = world.settings;
  const out = { id: msg.id, route: "review", issues: [], flags: [], actions: [], draft: null };
  if (msg.redacted.length) out.flags.push("removed " + msg.redacted.join(" and ") + " before the model saw it");
  if (screen.flag === "lookalike") { out.flags.push(screen.reason); out.issues.push("possible spoofed sender"); }
  const doubts = ((screen.trust && screen.trust.reasons) || []).filter((r) => r.level === "check" && r.id !== "lookalike" && !msg.released);
  if (doubts.length) { doubts.forEach((r) => out.flags.push(r.text)); if (out.issues.indexOf("possible spoofed sender") < 0) out.issues.push("possible spoofed sender"); }
  if (msg.released) { out.apart = true; out.flags.push("let in by " + msg.released.by); }
  if (confirmed(msg)) out.flags.push("sender confirmed " + CHANNELS[msg.released.confirmed.how] + ": " + msg.released.confirmed.spoke_to);
  if (!model || model.error) { out.route = "error"; out.issues.push(model ? model.error : "no model result"); return out; }
  out.type = model.type; out.confidence = model.confidence; out.summary = model.summary;
  if (typeof model.confidence !== "number" || !(model.confidence >= s.confidence_threshold)) { out.issues.push("model unsure (" + model.confidence + ")"); }
  const f = readFields(model.fields, msg.received, out.issues), customer = own(world.customers, msg.domain);
  const isSystem = /^(no-?reply|mailer-daemon|notifications?)$/.test(msg.local);
  const safe = !out.issues.some((i) => /spoofed/.test(i));
  const proven = !msg.released || confirmed(msg);
  if (!proven && ["purchase_order", "order_change", "invoice", "payment_change"].indexOf(model.type) >= 0) out.issues.push(NOT_CONFIRMED);
  let facts = [], amount = null;
  if (f.lines && model.type !== "order_change") f.lines = joinLines(f.lines);
  if (Array.isArray(f.lines)) out.items = f.lines.map((l) => ({ sku: String(l.sku), qty: l.qty }));

  if (model.type === "purchase_order") {
    if (!f.po_number || !PO_RE.test(f.po_number)) out.issues.push("no valid PO number");
    if (!customer) out.issues.push("sender is not a known customer");
    out.issues = out.issues.concat(validateLines(f.lines, world, true));
    // A line without a stated price is worth its list price, so an order that names no prices still has a value to approve.
    const sum = money((f.lines || []).reduce((t, l) => t + (l.unit_price != null ? l.unit_price : (own(world.products, l.sku) || { price: 0 }).price) * l.qty, 0));
    const total = f.total != null ? f.total : sum;
    const lost = (msg.attachments || []).find((a) => /\.pdf$/i.test(a.name) && !a.dropped && !String(a.text || "").trim());
    if (lost) out.issues.push(lost.name + " could not be read");
    if (f.total != null && money(f.total) !== sum) out.issues.push("PO total EUR " + fmt(f.total) + " does not match the lines (EUR " + fmt(sum) + ")");
    const prior = f.po_number ? ctx.orders.find((o) => o.po === f.po_number && o.source !== msg.message_id) : null;
    const dup = !!prior;
    if (prior && prior.customer && customer && prior.customer !== customer.name) out.issues.push(f.po_number + " belongs to another customer");
    const listed = (f.lines || []).map((l) => ({ sku: l.sku, qty: l.qty, unit_price: l.unit_price != null ? l.unit_price : (own(world.products, l.sku) || { price: 0 }).price }));
    if (prior && prior.items && !sameLines(parseItems(prior.items), listed)) out.issues.push("differs from " + f.po_number + " as logged");
    if (msg.released && proven && f.ship_to) out.issues.push("delivery address to check: " + f.ship_to);
    amount = total;
    if (proven) out.record = { sheet: "Orders", key: f.po_number, row: { po: f.po_number, customer: customer ? customer.name : msg.domain, total: total, lines: (f.lines || []).length, requested: f.requested_date || "", status: (prior && prior.status) || "New", source: msg.message_id, items: formatItems(listed), ship_to: f.ship_to || (prior && prior.ship_to) || "" } };
    const broken = /unknown product|bad quantity|not a number|can't be used|listed twice|no order lines|no valid PO|another customer|could not be read/;
    if (safe && proven && !out.issues.some((i) => broken.test(i))) {
      const plan = planOrder({ po: f.po_number, lines: f.lines, full: true, ship_to: f.ship_to, requested_date: f.requested_date, total: f.total }, prior, customer, world);
      if (!dup) plan.conflicts.filter((c) => c.id === "stock").forEach((c) => out.issues.push(c.text));
      if (out.issues.length || ctx.settling) out.plan = plan;  // what held it back may be gone by the time a person settles it
    }
    if (!out.issues.length) {
      out.route = "orders";
      if (dup) { out.flags.push("PO already in the Orders sheet; row updated, no second confirmation"); out.duplicate = true; }
      facts = [f.po_number, (f.lines || []).length, fmt(total), f.requested_date || "", f.ship_to || ""];
    }
  } else if (model.type === "order_change") {
    const o = f.po_number ? ctx.orders.find((x) => x.po === f.po_number) : null, lines = f.lines || [];
    if (!o) out.issues.push(f.po_number ? f.po_number + " is not in the Orders sheet" : "no valid PO number");
    else if (!customer || o.customer !== customer.name) out.issues.push(f.po_number + " belongs to another customer");
    else if (!lines.length && !f.ship_to && !f.requested_date && !f.cancel) out.issues.push("no change found in the email");
    else {
      const wrong = validateLines(lines.filter((l) => l.qty !== 0), world, false).filter((i) => i !== "no order lines found");
      lines.forEach((l) => { if (l.qty === 0 && !own(world.products, l.sku)) wrong.push("unknown product " + l.sku); });
      out.issues = out.issues.concat(wrong);
      if (!wrong.length && safe && proven) {
        // Earlier requests for the same order that nobody has settled yet still count; the later email wins where both speak.
        const open = msg.released ? [] : (ctx.requests || []).filter((r) => r.po === f.po_number && r.mail !== msg.id && r.at < msg.received).sort((a, b) => (a.at < b.at ? -1 : 1));
        const req = open.concat([{ lines: lines, ship_to: f.ship_to, requested_date: f.requested_date, cancel: f.cancel }]).reduce((a, r) => ({
          po: f.po_number, cancel: !!r.cancel, ship_to: r.ship_to || a.ship_to, requested_date: r.requested_date || a.requested_date,
          lines: a.lines.filter((x) => !(r.lines || []).some((y) => y.sku === x.sku)).concat(r.lines || []) }), { lines: [] });
        out.plan = planOrder(req, o, customer, world);
        if (!msg.released) out.request = { po: f.po_number, mail: msg.id, at: msg.received, lines: lines, ship_to: f.ship_to || null, requested_date: f.requested_date || null, cancel: !!f.cancel };
        out.includes = open.map((r) => r.mail);
        amount = settle(out.plan, null, msg, world).after;
      }
    }
    out.issues.push("asks to change an order");
  } else if (model.type === "quote_request") {
    out.issues = out.issues.concat(validateLines(f.lines, world, false));
    if (!out.issues.length) {
      const lines = priced(f.lines, world);
      amount = money(lines.reduce((t, l) => t + l.line_total, 0));
      out.route = "quotes";
      out.record = { system: "HubSpot", object: "deal", key: msg.message_id, row: { name: (customer ? customer.name : msg.sender) + " quote", amount: amount, stage: "Quote requested", company: customer ? customer.hubspot_id : "new contact: " + msg.sender, lines: lines } };
      if (f.customer_ask) out.flags.push("customer asks for " + f.customer_ask + "; a person decides");
      facts = lines.map((l) => l.qty).concat(lines.map((l) => fmt(l.unit_price)), lines.map((l) => l.name), [fmt(amount)]);
    }
  } else if (model.type === "support") {
    const prio = f.issue === "damaged" || f.issue === "wrong_item" ? "high" : "normal";
    out.route = "support";
    out.record = { system: "Helpdesk", object: "ticket", key: msg.message_id, row: { subject: msg.subject, requester: msg.sender, po: f.po_number || "", issue: f.issue, priority: prio } };
    facts = [f.po_number || ""];
  } else if (model.type === "order_status") {
    const o = ctx.orders.find((r) => r.po === f.po_number);
    out.route = "status";
    out.lookup = o || null;
    const waits = o ? null : (ctx.waiting || []).find((r) => r.po === f.po_number && r.customer === (customer && customer.name));
    if (waits) { out.route = "review"; if (!msg.released) out.waits_on = waits.mail; out.issues.push(f.po_number + " is still waiting for a decision"); }
    else if (!o) { out.route = "review"; out.issues.push(f.po_number ? f.po_number + " is not in the Orders sheet" : "no order named in the email"); }
    else if (!customer || (o.customer && o.customer !== customer.name)) { out.route = "review"; out.lookup = null; out.issues.push(f.po_number + " is another customer's order; nothing was shared"); }
    else facts = [o.po, o.status, o.shipped || "", o.carrier || "", o.tracking || ""];
  } else if (model.type === "invoice") {
    out.route = "accounts";
    if (!f.invoice_number) out.issues.push("no invoice number");
    if (world.suppliers.indexOf(msg.domain) < 0) out.issues.push("sender is not a known supplier");
    if (proven) out.record = { sheet: "AP inbox", key: f.invoice_number, row: { invoice: f.invoice_number, supplier: msg.domain, amount: f.amount, due: f.due } };
  } else if (model.type === "payment_change") {
    out.route = "review"; out.issues.push("asks to change payment details; verify by phone with a known contact");
  } else {
    if (model.type !== "other") out.issues.push("the model answered with an unknown type");
    out.route = out.issues.length ? "review" : "done";
    if (!out.issues.length) out.flags.push("nothing to do");
  }
  out.amount = amount;
  let lead = false;
  (world.rules || []).forEach((r) => {
    if ((r.state !== "live" && r.state !== "trial") || !ruleMatches(r, msg, out)) return;
    if (r.state === "trial") { (out.trial = out.trial || []).push(r.id); return; }
    (out.rules = out.rules || []).push(r.id);
    if (r.then.hold && out.route !== "done") out.issues.push("held by the rule “" + r.name + "”");
    if (r.then.lead) lead = true;
    if (r.then.assign && !out.assign) out.assign = r.then.assign;
    if (r.then.first) out.first = true;
  });
  if (lead) out.lead = true;
  if (out.issues.length) out.route = "review";
  if (out.plan) out.approver = lead ? "lead" : settle(out.plan, null, msg, world).approver;
  if (out.route === "review" && safe) { const q = question(msg, f, out.issues); if (q) out.question = q; }

  // Reply draft: only for routes that answer the customer, never to system senders.
  const answers = { orders: 1, quotes: 1, support: 1, status: 1 };
  if (answers[out.route] && !isSystem && !(out.duplicate)) {
    const reason = checkReply(model.reply, facts);
    const text = reason ? template(out, msg, f, world) : model.reply;
    out.draft = { to: msg.sender, subject: "Re: " + msg.subject, text: text, by: reason ? "template" : "model", rejected: reason, approver: lead ? "lead" : approver(amount, world), state: "awaiting approval" };
  } else if (answers[out.route] && isSystem) {
    out.flags.push("no reply: automated sender");
  }
  return out;
}

function greeting(msg) {
  const shown = shownName(msg.from), name = (/^[^,\s]+,\s*\S/.test(shown) ? shown.split(",")[1].trim() : shown).replace(/^Dr\.\s*/, "").split(" ")[0];  // "Petrov, Hana" is Hana
  return name && !/@|=\?/.test(name) && !/^(reception|accounts|polar)$/i.test(name) ? "Hi " + name + "," : "Hello,";
}

// Plain, safe replies built only from checked data.
function template(out, msg, f, world) {
  const g = greeting(msg);
  if (out.route === "orders") return g + " thank you for " + f.po_number + ". We've logged it and will confirm dispatch by email.";
  if (out.route === "quotes") {
    const r = out.record.row;
    const lines = r.lines.map((l) => l.qty + " x " + l.name + " at EUR " + fmt(l.unit_price)).join("; ");
    return g + " here is your quote: " + lines + ". Total EUR " + fmt(r.amount) + " excluding VAT. Reply to confirm and we'll book it in.";
  }
  if (out.route === "status") {
    const o = out.lookup;
    return o.tracking ? g + " " + o.po + " shipped on " + o.shipped + " with " + o.carrier + ", tracking " + o.tracking + "." : g + " " + o.po + (o.status === "New" ? " has been received and is being prepared." : " is at the " + o.status.toLowerCase() + " stage now.") + " We'll send tracking as soon as it ships.";
  }
  if (out.route === "support") return g + " thanks for letting us know. We've opened a ticket" + (f.po_number ? " for " + f.po_number : "") + " and will get back to you shortly.";
  return g + " thanks for your email.";
}

const api = { units, shownName, realDate, greeting, NOT_CONFIRMED, CHANNELS, closeError, trust, testRule, parseLater, day, planOrder, settle, parseItems, formatItems, ruleErrors, headerMap, TYPES, clean, normalize, redact, prescreen, lookalike, decide, checkReply, priced, template, domainOf };
if (typeof module !== "undefined" && module.exports) module.exports = api;
if (typeof window !== "undefined") window.InboxCore = api;
