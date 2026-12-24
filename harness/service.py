"""The run API behind the workflow library and the shared inbox: n8n, Make and Zapier call it to
validate, it can run a whole workflow itself when a client wants the logic outside the automation
tool, and it keeps the inbox (mail, drafts, the review queue) that people work in.

A run is a background job keyed by the trigger's idempotency key (the lead's email, the invoice
number, the Shopify order id), so a webhook delivered twice runs once. Every outside call goes
through an adapter that is idempotent on (run, step), so a retry after a timeout never creates a
second contact, bill or row. A run that keeps failing lands in the error queue, where an operator
retries or drops it. Everything is recorded in a hash-chained audit log. The inbox side is in
harness/inbox.py.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os

from workflow import library, rules

from .deliveries import Deliveries
from .desk import Desk
from .inbox import InboxDesk
from .platform import net
from .platform.access import ApiKeys, RateLimit, WebhookLog, sign
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Conflict, Store

log = logging.getLogger("runs")

PERMISSIONS = {
    "run.start": ["Builder", "Operator", "Service"],
    "run.read": ["Builder", "Operator", "Viewer"],
    "errors.manage": ["Operator"],
    "settings.edit": ["Builder"],
    "audit.read": ["Builder", "Operator", "Viewer"],
    "mail.ingest": ["Service", "Operator"],
    "mail.read": ["Agent", "Operator", "Builder", "Viewer"],
    "draft.approve": ["Agent", "Operator"],
    "draft.approve_lead": ["Operator"],
    "review.resolve": ["Agent", "Operator"],
    "quarantine.release": ["Operator"],
    "shift.manage": ["Operator"],
    "rules.edit": ["Builder", "Operator"],
    "rules.publish": ["Operator"],
    "suggestions.apply": ["Operator"],
    "watch.run": ["Operator"],
    "export": ["Operator", "Builder"],
    "keys.manage": ["Builder"],
    "webhooks.manage": ["Builder"],
}
USERS = {"tom": {"name": "Tom Haller", "role": "Operator"}, "mia": {"name": "Mia Kovač", "role": "Agent"}, "ivo": {"name": "Ivo Marin", "role": "Agent"},
         "lena": {"name": "Lena Brandt", "role": "Builder"}, "ana": {"name": "Ana Ilić", "role": "Viewer"},
         "n8n": {"name": "n8n (service account)", "role": "Service"},
         "make": {"name": "Make (service account)", "role": "Service"}, "zapier": {"name": "Zapier (service account)", "role": "Service"}}
DEFAULT_SETTINGS = {"sales_channel": "#sales", "ap_channel": "#ap-review", "purchasing_channel": "#purchasing", "max_attempts": 4,
                    "quickbooks_connected": True, "error_alerts": "#automation-alerts",
                    "service_channel": "#customer-service", "ops_channel": "#operations",
                    "confidence_threshold": 0.75, "lead_approval_over": 500, "archive_newsletters": True,
                    "undo_seconds": 30, "claim_minutes": 30, "sla_minutes": 60, "cluster_min": 3, "cluster_hours": 24,
                    "webhook_tolerance_seconds": 300, "rate_per_minute": 120, "inbox_secret": "demo-inbox-secret"}
DEMO_SECRET = DEFAULT_SETTINGS["inbox_secret"]
LIMITS = {"max_attempts": (1, 10), "lead_approval_over": (0, 100000), "undo_seconds": (0, 300), "claim_minutes": (5, 240), "sla_minutes": (5, 1440),
          "cluster_min": (2, 10), "cluster_hours": (1, 168), "webhook_tolerance_seconds": (30, 3600), "rate_per_minute": (10, 10000)}
RANGES = {"confidence_threshold": (0.5, 0.99)}
FLAGS = ("quickbooks_connected", "archive_newsletters")
CHANNELS = ("sales_channel", "ap_channel", "purchasing_channel", "error_alerts", "service_channel", "ops_channel")
SECRETS = ("inbox_secret",)
WEBHOOK_EVENTS = {"mail.routed": "an email was routed", "review.needed": "an email waits for a person", "draft.approved": "a reply was approved",
                  "draft.sent": "a reply left Gmail", "draft.overdue": "a reply waited past the SLA", "complaints.cluster": "complaints of one kind piled up",
                  "error.parked": "a job landed in the error queue", "run.done": "a library run finished"}
ENV = {"hubspot": ["HUBSPOT_APP_TOKEN"], "sheets": ["GOOGLE_SERVICE_ACCOUNT_JSON"], "quickbooks": ["QBO_CLIENT_ID", "QBO_REFRESH_TOKEN", "QBO_REALM_ID"],
       "slack": ["SLACK_BOT_TOKEN"], "claude": ["ANTHROPIC_API_KEY"], "gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "shopify": ["SHOPIFY_STORE", "SHOPIFY_TOKEN"],
       "helpdesk": ["HELPDESK_URL", "HELPDESK_TOKEN"], "webhooks": []}


def cell(v):
    """A spreadsheet runs a cell that starts with =, +, - or @ as a formula, and subjects and names come from strangers."""
    return "'" + v if isinstance(v, str) and v.lstrip(" ")[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else v


class Idem(Mock):
    """An integration that, like HubSpot upsert or a QuickBooks RequestId, does the same thing once per key.
    What was done is kept in the database, so a job retried after a restart, or by the other process, still finds it."""

    def __init__(self, name, prefix, store):
        super().__init__(name)
        self.prefix, self.s, self.sent = prefix, store, []

    @property
    def done(self):
        return {r["key"]: r["ref"] for r in self.s.x("SELECT key, ref FROM effects WHERE app=?", (self.prefix,)).fetchall()}

    def call(self, op, **kw):
        super().call(op, **kw)
        with self.s.tx():
            k = kw.get("key")
            row = self.s.x("SELECT ref FROM effects WHERE app=? AND key=?", (self.prefix, k)).fetchone()
            if row:
                return {"ref": row["ref"], "op": op}
            n = self.s.x("SELECT COUNT(*) FROM effects WHERE app=?", (self.prefix,)).fetchone()[0]
            ref = f"{self.prefix}-{100 + n + 1}"
            self.s.x("INSERT INTO effects VALUES (?,?,?,?)", (self.prefix, k, ref, self.s.clock()))
        if kw.get("text"):
            self.sent.append({"ref": ref, "channel": kw.get("channel"), "text": kw["text"]})
        return {"ref": ref, "op": op}


class Outbound(Mock):
    """Outgoing webhooks to the team's own URLs. Mock: records each delivery; a URL can be told to fail."""

    def __init__(self, name):
        super().__init__(name)
        self.failing, self.log = {}, []

    def call(self, op, **kw):
        url = kw.get("url", "")
        entry = {"url": url, "event": kw.get("headers", {}).get("X-Mailroom-Event"), "at": kw.get("headers", {}).get("X-Mailroom-Timestamp"), "ok": True}
        self.log.append(entry)
        if self.failing.get(url):
            self.failing[url] -= 1
            super().call(op, **kw)
            entry.update(ok=False, error=f"{url} answered 503")
            raise ConnectionError(f"{url} answered 503")
        return super().call(op, **kw)


class LiveOutbound(Outbound):
    """The real sender (PRODUCT_LIVE=1): only to public https addresses, no redirects, ten seconds."""

    def call(self, op, **kw):
        self.calls.append({"op": op, "url": kw["url"]})
        try:
            return dict(net.post(kw["url"], kw["body"].encode(), kw["headers"]), op=op)
        except net.Refused as e:
            raise Permanent(str(e))

    def status(self):
        return {"name": self.name, "mode": "live", "configured": True, "calls": len(self.calls)}


class Service(InboxDesk, Desk, Deliveries):
    def __init__(self, store=None, token=None, allow_user_header=True):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        out = LiveOutbound if os.environ.get("PRODUCT_LIVE") == "1" else Outbound
        self.adapters = {"hubspot": Idem("HubSpot CRM", "HS", self.s), "sheets": Idem("Google Sheets", "ROW", self.s), "quickbooks": Idem("QuickBooks Online", "BILL", self.s),
                         "slack": Idem("Slack", "MSG", self.s), "claude": Mock("Language model (sample answers)"), "gmail": Idem("Gmail (orders@)", "GM", self.s),
                         "shopify": Mock("Shopify webhooks"), "helpdesk": Idem("Helpdesk", "TCK", self.s), "webhooks": out("Outgoing webhooks")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.keys = ApiKeys(self.s, self.roles, token=token)
        self.hooks = WebhookLog(self.s)
        self.limits = RateLimit(self.s.clock, per_minute=self.s.setting("rate_per_minute"))
        self.allow_user_header = allow_user_header
        self.jobs.on_dead = self._on_dead
        self._inbox_init()
        self._desk_init()
        self._deliveries_init()

        @self.jobs.handler("flow.run")
        def run(p, job):
            return self._execute(p["run"])

        @self.jobs.handler("slack.alert")
        def slack(p, job):
            return {"ts": self.adapters["slack"].call("chat.postMessage", key=p["key"], channel=p["channel"], text=p["text"])["ref"]}

        @self.jobs.handler("tool.error")
        def tool_error(p, job):
            raise Permanent(f"this step runs in {p['via']}; retry it there, then drop it here")

        @self.jobs.handler("webhook.deliver")
        def deliver(p, job):
            sub = self.s.x("SELECT * FROM subscriptions WHERE id=?", (p["sub"],)).fetchone()
            if sub is None or sub["disabled_at"]:
                raise Permanent("subscription removed")
            body = json.dumps({"id": p["id"], "event": p["event"], "data": p["data"]}, sort_keys=True).encode()
            t = str(int(self.s.clock()))
            return self.adapters["webhooks"].call("post", url=sub["url"], body=body.decode(), headers={
                "X-Mailroom-Event": p["event"], "X-Mailroom-Timestamp": t, "X-Mailroom-Signature": sign(sub["secret"], t, body)})

    # ---------- roles ----------
    def _role(self, who):
        return self.roles.user(who)["role"]

    def _deny(self, who, perm, target, why):
        self.audit.record(who, "denied", target, {"action": perm, "why": why}, role=self._role(who))
        raise Forbidden(why)

    def _need(self, who, perm, target, why=None):
        if not self.roles.can(who, perm):
            u = self.roles.user(who)
            self._deny(who, perm, target, why or f"{u['name']} ({u['role']}) can't {perm}; allowed: {', '.join(PERMISSIONS.get(perm, [])) or 'nobody'}")

    # ---------- validation (what n8n, Make and Zapier call) ----------
    def _invoice_id(self, payload):
        return f"{str(payload.get('sender_domain') or '').lower()}:{payload.get('invoice_number')}"

    def _old_invoice(self, payload):
        """Rows written before numbers were kept per vendor."""
        r = self.s.get("invoices", str(payload.get("invoice_number")))
        return r is not None and r.get("run") == "invoice:" + self._invoice_id(payload)

    def _check(self, flow, payload):
        """The shared rules. Two vendors may use the same invoice number, so a number counts as seen per vendor;
        it is kept in the database, so a resent invoice after a restart is still a duplicate."""
        if flow not in library.BY_ID:
            raise KeyError(flow)
        if not isinstance(payload, dict):
            raise ValueError("the payload is a JSON object")
        seen = None
        if flow == "invoice-to-accounting" and (self.s.get("invoices", self._invoice_id(payload)) or self._old_invoice(payload)):
            seen = {payload.get("invoice_number")}
        try:
            return rules.validate(flow, payload, seen)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"the payload doesn't fit {flow}: {type(e).__name__} {e}")

    def validate(self, who, flow, payload):
        self.roles.require(who, "run.start")
        return self._check(flow, payload)

    def report_error(self, who, flow, node, error, item=None):
        """The error branch of an exported workflow: a step that failed for good inside n8n, Make or Zapier."""
        self.roles.require(who, "run.start")
        if flow not in library.BY_ID:
            raise KeyError(flow)
        node, error = str(node or "unknown step")[:200], str(error or "no message")[:1000]
        raw = json.dumps([flow, node, error, item], sort_keys=True, default=str)
        key = "tool:" + hashlib.sha256(raw.encode()).hexdigest()[:32]
        with self.s.tx():
            job = self.jobs.park("tool.error", {"flow": flow, "node": node, "via": who}, error, key)
            if not job["duplicate"]:
                self.audit.record(who, "tool.error", f"job:{job['id']}", {"flow": flow, "node": node}, role=self._role(who))
                self._alert(key, self.s.setting("error_alerts"), f"{flow}: “{node}” failed in {who}.")
        return {"job": job["id"], "duplicate": job["duplicate"]}

    # ---------- runs ----------
    def start(self, who, flow, payload, via="api"):
        self.roles.require(who, "run.start")
        with self.s.tx():  # the run, its invoice number and its job are written together or not at all
            v = self._check(flow, payload)
            key = v["key"]
            existing = self.s.get("runs", key)
            if existing and existing["_status"] != "dropped":
                self.audit.record(who, "run.duplicate", key, {"flow": flow, "via": via}, role=self.roles.user(who)["role"])
                return {"run": key, "duplicate": True, "status": existing["_status"]}
            again = existing["_version"] if existing else 0
            run = {"id": key, "flow": flow, "via": via, "payload": payload, "validation": v, "steps": [], "route": v["route"]}
            self.s.put("runs", key, run, status="queued")
            if flow == "invoice-to-accounting" and v["route"] == "post":
                self.s.put("invoices", self._invoice_id(payload), {"id": payload.get("invoice_number"), "run": key}, status="posted")
            self.jobs.enqueue("flow.run", {"run": key, "flow": flow}, key=f"run:{key}" + (f":{again}" if again else ""), max_attempts=self.s.setting("max_attempts"))
            self.audit.record(who, "run.started", key, {"flow": flow, "route": v["route"], "via": via}, role=self.roles.user(who)["role"])
        return {"run": key, "duplicate": False, "route": v["route"]}

    def _call(self, run, step, app, op, **kw):
        if app == "quickbooks" and not self.s.setting("quickbooks_connected"):
            raise Permanent("QuickBooks: refresh token expired; reconnect the QuickBooks credential")
        r = self.adapters[app].call(op, key=f"{run['id']}:{step}", **kw)
        if not any(s["step"] == step for s in run["steps"]):
            run["steps"].append({"step": step, "app": app, "op": op, "ref": r.get("ref")})
        return r

    def _execute(self, key):
        row = self.s.get("runs", key)
        run = {k: v for k, v in row.items() if not k.startswith("_")}
        flow, route, d = run["flow"], run["route"], run["validation"]["data"]
        try:
            if flow == "lead-capture" and route != "reject":
                self._call(run, "upsert", "hubspot", "contact.upsert", email=d["email"])
                if route == "sales_alert":
                    self._call(run, "alert", "slack", "message.post", channel=self.s.setting("sales_channel"), text=f"Hot lead {d['name']} ({d['score']})")
                else:
                    self._call(run, "nurture", "hubspot", "list.add", email=d["email"])
            elif flow == "invoice-to-accounting":
                self._call(run, "read", "claude", "messages")
                if route == "post":
                    self._call(run, "bill", "quickbooks", "bill.create", vendor=d["qbo_vendor"], total=d["total"])
                elif route in ("review", "hold"):
                    self._call(run, "review", "sheets", "row.append", sheet="AP review")
                    self._call(run, "warn", "slack", "message.post", channel=self.s.setting("ap_channel"))
            elif flow == "order-sync":
                if route in ("sync", "sync_and_alert"):
                    self._call(run, "row", "sheets", "row.upsert", sheet="Orders", order=d["order"])
                    if route == "sync_and_alert":
                        self._call(run, "stock", "slack", "message.post", channel=self.s.setting("purchasing_channel"))
                else:
                    self._call(run, "hold", "slack", "message.post", channel=self.s.setting("purchasing_channel"))
            elif flow == "weekly-report":
                self._call(run, "write", "claude", "messages")
                self._call(run, "post", "slack", "message.post", channel="#management")
        finally:
            self.s.put("runs", key, run, status="running")
        status = "done" if route not in ("reject", "review", "hold", "skip") else route
        self.s.put("runs", key, run, status=status)
        self.emit("run.done", {"run": key, "flow": flow, "route": route}, key)
        return {"route": route, "steps": [s["step"] for s in run["steps"]]}

    def list_runs(self, who, flow=None, status=None, q=None, limit=25, offset=0):
        self.roles.require(who, "run.read")
        words = [w for w in (q or "").lower().split() if w]

        def where(r):
            if flow and r["flow"] != flow:
                return False
            return all(w in (r["id"] + " " + r["flow"] + " " + r["route"] + " " + r["via"]).lower() for w in words)

        p = self.s.page("runs", status=status, where=where, limit=max(1, min(int(limit), 100)), offset=max(0, int(offset)), newest_first=False)
        p["items"] = [self._run_row(r) for r in p["items"]]
        return p

    def _run_row(self, r):
        return {"id": r["id"], "flow": r["flow"], "via": r["via"], "route": r["route"], "status": r["_status"],
                "checks": r["validation"]["checks"], "data": r["validation"]["data"], "steps": r["steps"]}

    def error_action(self, who, job_id, what):
        self._need(who, "errors.manage", f"job:{job_id}")
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        with self.s.tx():
            if not getattr(self.jobs, what)(job_id, who):
                raise Conflict(f"job {job_id} is not in the error queue")
            p = job["payload"]
            if job["kind"] == "mail.process":
                r = self.s.get("mail", p["mail"])
                if r is not None and what == "retry" and r.get("resolved"):
                    raise Conflict(f"{p['mail']} was dealt with by hand; drop the job instead")
                if r is not None and what == "retry":
                    self.s.put("mail", p["mail"], dict({k: v for k, v in r.items() if not k.startswith("_")}, route="retrying"), status="retrying")
            if job["kind"] == "draft.send":
                self._send_retried(p["mail"], who, what)
            if job["kind"] == "flow.run" and what == "drop":
                self._run_dropped(p["run"])
        return self.jobs.get(job_id)

    def _run_dropped(self, key):
        """A dropped run gives its invoice number back, or the resent invoice would be skipped as already posted."""
        row = self.s.get("runs", key)
        if row is None:
            return
        self.s.put("runs", key, {k: v for k, v in row.items() if not k.startswith("_")}, status="dropped")
        if row["flow"] == "invoice-to-accounting":
            self.s.x("DELETE FROM records WHERE collection='invoices' AND id=?", (self._invoice_id(row["payload"]),))

    def update_setting(self, who, key, value):
        role = self.roles.user(who)["role"]
        if key == "quickbooks_connected":
            self._need(who, "errors.manage", key)  # reconnecting a credential is the operator's job
        else:
            self._need(who, "settings.edit", key)
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        if key in LIMITS:
            lo, hi = LIMITS[key]
            if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
                raise ValueError(f"{key} must be a whole number from {lo} to {hi}")
        if key in RANGES:
            lo, hi = RANGES[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
                raise ValueError(f"{key} must be a number from {lo} to {hi}")
        if key in FLAGS and not isinstance(value, bool):
            raise ValueError(f"{key} is true or false")
        if key in CHANNELS and not (isinstance(value, str) and value[:1] in "#@" and 1 < len(value) <= 80):
            raise ValueError(f"{key} is a Slack channel (#name) or person (@name)")
        if key in SECRETS and not (isinstance(value, str) and len(value) >= 16):
            raise ValueError(f"{key} needs at least 16 characters")
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        hide = key in SECRETS
        if key == "rate_per_minute":
            self.limits = RateLimit(self.s.clock, per_minute=value)
        self.audit.record(who, "settings.changed", key, {"old": "(hidden)" if hide else old, "new": "(hidden)" if hide else value}, role=role)
        return {key: "(hidden)" if hide else value}

    def settings(self):
        return {k: ("(set)" if k in SECRETS else self.s.setting(k)) for k in DEFAULT_SETTINGS}

    # ---------- outgoing webhooks, keys, exports ----------
    def subscribe(self, who, url, events):
        self._need(who, "webhooks.manage", "webhooks")
        net.check_url(url)
        if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
            raise ValueError("events is a list of names")
        bad = [e for e in events if e not in WEBHOOK_EVENTS]
        if bad or not events:
            raise ValueError(f"unknown events {bad}; choose from {list(WEBHOOK_EVENTS)}")
        secret = "whsec_" + self.keys.token(18)
        cur = self.s.x("INSERT INTO subscriptions (url, events, secret, created_by, created_at) VALUES (?,?,?,?,?)",
                       (url, json.dumps(sorted(events)), secret, who, self.s.clock()))
        self.audit.record(who, "webhook.subscribed", f"subscription:{cur.lastrowid}", {"url": url, "events": sorted(events)}, role=self._role(who))
        return {"id": cur.lastrowid, "url": url, "events": sorted(events), "secret": secret}

    def unsubscribe(self, who, sub_id):
        self._need(who, "webhooks.manage", "webhooks")
        if self.s.x("UPDATE subscriptions SET disabled_at=? WHERE id=? AND disabled_at IS NULL", (self.s.clock(), sub_id)).rowcount != 1:
            raise KeyError(sub_id)
        self.audit.record(who, "webhook.unsubscribed", f"subscription:{sub_id}", {}, role=self._role(who))

    def subscriptions(self):
        return [dict(r, events=json.loads(r["events"]), secret=r["secret"][:9] + "…") for r in self.s.x("SELECT * FROM subscriptions ORDER BY id")]

    def emit(self, event, data, key):
        for sub in self.s.x("SELECT id, events FROM subscriptions WHERE disabled_at IS NULL").fetchall():
            if event in json.loads(sub["events"]):
                eid = f"{event}:{key}"
                self.jobs.enqueue("webhook.deliver", {"sub": sub["id"], "event": event, "id": eid, "data": data},
                                  key=f"wh:{sub['id']}:{eid}", max_attempts=5)

    def create_key(self, who, user, label):
        self._need(who, "keys.manage", "keys")
        k = self.keys.create(user, label, who)
        self.audit.record(who, "key.created", f"key:{k['id']}", {"user": user, "label": label}, role=self._role(who))
        return k

    def revoke_key(self, who, key_id):
        self._need(who, "keys.manage", "keys")
        if not self.keys.revoke(key_id):
            raise KeyError(key_id)
        self.audit.record(who, "key.revoked", f"key:{key_id}", {}, role=self._role(who))

    def export_csv(self, who, what):
        self._need(who, "export", f"export:{what}")
        if what == "mail":
            rows = [{"mail": r["id"], "received": r["received"], "from": r["from"], "subject": r["subject"], "route": r["route"], "status": r["_status"],
                     "issues": "; ".join(r["issues"]), "flags": "; ".join(r["flags"]), "resolved": (r.get("resolved") or {}).get("outcome", "")}
                    for r in self.s.list("mail", limit=1000000)]
        elif what == "drafts":
            rows = [{"mail": r["id"], "to": r["draft"]["to"], "state": r["draft"]["state"], "written_by": r["draft"]["by"],
                     "model_draft_rejected": r["draft"].get("rejected") or "", "approver": r["draft"]["approver"],
                     "approved_by": r["draft"].get("approved_by") or ""} for r in self.s.list("mail", limit=1000000) if r.get("draft")]
        elif what == "runs":
            rows = [{"run": r["id"], "flow": r["flow"], "via": r["via"], "route": r["route"], "status": r["_status"],
                     "steps": " > ".join(s["step"] for s in r["steps"])} for r in self.s.list("runs", limit=1000000)]
        elif what == "errors":
            rows = [{"job": j["id"], "kind": j["kind"], "status": j["status"], "attempts": j["attempts"], "error": j["last_error"] or ""}
                    for j in self.jobs.list("dead", limit=100000)]
        elif what == "audit":
            rows = [{k: e[k] for k in ("seq", "actor", "role", "action", "target")} for e in self.audit.entries(limit=1000000)]
        else:
            raise KeyError(what)
        self.audit.record(who, "export", f"export:{what}", {"rows": len(rows)}, role=self._role(who))
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows({k: cell(v) for k, v in r.items()} for r in rows)
        return buf.getvalue()

    def integrations(self):
        return [dict(a.status(), key=k, needs=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        mail = [self._public(r) for r in self.s.list("mail", limit=100000)]
        return {"runs": [self._run_row(r) for r in self.s.list("runs")], "jobs": self.jobs.list(limit=400), "job_counts": self.jobs.counts(),
                "audit": self.audit.entries(limit=400), "audit_ok": self.audit.verify(), "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": self.roles.users, "settings": self.settings(), "limits": {**LIMITS, **RANGES},
                "mail": mail, "suggestions": self.suggestions("tom"), "clusters": self.complaint_clusters(), "orders": self._orders(), "stock": self._stock(), "rules": self.rules(),
                "batches": [{k: v for k, v in b.items() if not k.startswith("_")} | {"status": b["_status"]} for b in self.s.list("batches")],
                "customers": [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.s.list("customers")],
                "slack": self.adapters["slack"].sent, "deliveries": self.adapters["webhooks"].log, "webhook_log": self.hooks.recent(60),
                "subscriptions": self.subscriptions(), "keys": self.keys.list(), "schema_version": self.s.schema_version(),
                "event_types": WEBHOOK_EVENTS, "cluster_alerts": (self.s.get("state", "watch") or {}).get("cluster_detail", [])}


EVENTS = [
    ("n8n", "lead-capture", {"email": "Dr.Weber@Praxis-Weber.example ", "name": "anna  weber", "company": "Praxis Weber", "country": "de", "phone": "030 2291 4410", "role": "Practice owner", "seats": 6, "consent": True}),
    ("n8n", "lead-capture", {"email": "dr.weber@praxis-weber.example", "name": "Anna Weber", "company": "Praxis Weber", "country": "DE", "role": "Practice owner", "seats": 6, "consent": True}),
    ("make", "lead-capture", {"email": "j.smith@gmail.com", "name": "John Smith", "country": "US", "seats": 1, "consent": True}),
    ("zapier", "lead-capture", {"email": "test@mailinator.com", "name": "Test", "country": "DE", "consent": True}),
    ("n8n", "lead-capture", {"email": "office@zahnarzt-linz.example", "name": "Petra Gruber", "company": "Zahnarzt Linz", "country": "AT", "role": "Office manager", "seats": 4, "consent": False}),
    ("n8n", "invoice-to-accounting", {"sender_domain": "medline-wholesale.example", "invoice_number": "MW-88120", "date": "2026-11-20", "due": "2026-12-20", "total": 1290.0, "iban_last4": "4410",
                                      "lines": [{"qty": 60, "unit_price": 14.5}, {"qty": 40, "unit_price": 10.5}]}),
    ("n8n", "invoice-to-accounting", {"sender_domain": "polar-logistics.example", "invoice_number": "PL-2026-311", "date": "2026-11-21", "due": "2026-12-05", "total": 486.0, "iban_last4": "9921",
                                      "lines": [{"qty": 6, "unit_price": 81.0}]}),
    ("make", "invoice-to-accounting", {"sender_domain": "brightpack.example", "invoice_number": "BP-5530", "date": "2026-11-22", "due": "2026-12-22", "total": 742.0, "iban_last4": "0932",
                                       "lines": [{"qty": 20, "unit_price": 35.6}]}),
    ("n8n", "invoice-to-accounting", {"sender_domain": "brightpack.example", "invoice_number": "BP-5531", "date": "2026-11-23", "due": "2026-12-23", "total": 356.0, "iban_last4": "0932",
                                      "lines": [{"qty": 10, "unit_price": 35.6}]}),
    ("n8n", "order-sync", {"id": 5512001, "name": "#1041", "email": "orders@brightsmile-dental.example", "total_price": 290.0, "currency": "EUR", "financial_status": "paid",
                           "line_items": [{"sku": "GLV-NIT-M", "quantity": 20}]}),
    ("n8n", "order-sync", {"id": 5512001, "name": "#1041", "email": "orders@brightsmile-dental.example", "total_price": 290.0, "currency": "EUR", "financial_status": "paid",
                           "line_items": [{"sku": "GLV-NIT-M", "quantity": 20}]}),
    ("make", "order-sync", {"id": 5512002, "name": "#1042", "email": "info@lakeside-clinic.example", "total_price": 113.3, "currency": "EUR", "financial_status": "paid",
                            "line_items": [{"sku": "IMP-ALG-500", "quantity": 6}, {"sku": "GLV-NIT-L", "quantity": 2}]}),
    ("zapier", "order-sync", {"id": 5512003, "name": "#1043", "email": "buy@oakridge-ortho.example", "total_price": 64.0, "currency": "EUR", "financial_status": "pending",
                              "line_items": [{"sku": "BRK-CER-10", "quantity": 2}]}),
    ("n8n", "weekly-report", {"week": "2026-W47", "new_leads": 9, "open_tickets": 4, "orders": [{"total": 290.0}, {"total": 113.3}, {"total": 842.5}, {"total": 405.0}],
                              "summary": "Revenue was 1,650.80 from 4 orders, an average of 412.70. There were 9 new leads, up 30% on last week."}),
]


def signed(svc, email, at=None, secret=None, event=None):
    """What n8n sends: the email as JSON, signed with the shared secret."""
    body = json.dumps({"email": email}, sort_keys=True).encode()
    t = str(int(at if at is not None else svc.s.clock()))
    h = {"X-Mailroom-Timestamp": t, "X-Mailroom-Signature": sign(secret or svc.s.setting("inbox_secret"), t, body)}
    if event:
        h["X-N8n-Execution-Id"] = event
    return h, body


def _inbox_day(svc, clock, set_clock, tick, apply=True):
    """Tuesday 24 November at orders@: the morning's mail and an afternoon with a new practice and more damaged boxes."""
    from .inbox import RETRY_E24, load, ts

    morning, afternoon = load("emails.json"), load("afternoon.json")["emails"]
    mail = sorted(morning + afternoon, key=lambda e: (e["received"], e["id"]))
    svc.subscribe("lena", "https://ops.northvale.example/hooks/mailroom", ["review.needed", "error.parked", "complaints.cluster", "draft.overdue"])
    svc.adapters["webhooks"].failing["https://ops.northvale.example/hooks/mailroom"] = 1
    svc.create_key("lena", "n8n", "n8n inbox workflow")
    svc.adapters["claude"].answers["E-24"] = {"error": "HTTP 529 overloaded_error from api.anthropic.com"}
    actions = [
        ("2026-11-24T09:30:00Z", "bulk"), ("2026-11-24T09:30:20Z", "undo"), ("2026-11-24T09:40:00Z", "edit"),
        ("2026-11-24T10:05:00Z", "lead"), ("2026-11-24T12:15:00Z", "api_back"), ("2026-11-24T11:30:00Z", "review"),
        ("2026-11-24T13:00:00Z", "bulk"), ("2026-11-24T14:30:00Z", "accept"), ("2026-11-24T14:35:00Z", "apply"),
    ]
    events = [(ts(e["received"]) + 60, "mail", e) for e in mail] + [(ts(at), "act", a) for at, a in actions]
    events += [(ts("2026-11-24T08:00:00Z") + h * 3600, "tick", None) for h in range(11)]
    sig = 0

    def advance(t):  # the worker between events: due jobs run as time passes
        while clock[0] < t:
            set_clock(min(t, clock[0] + 60))
            svc.jobs.run_due()

    for at, kind, x in sorted(events, key=lambda v: (v[0], v[1])):
        advance(at)
        if kind == "mail":
            if x["id"] == "E-20":
                svc.adapters["sheets"].fail_next(1, ConnectionError("Google Sheets 429: quota exceeded"))
            sig += 1
            h, body = signed(svc, x, event=f"exec-{sig}")
            svc.inbox_webhook(h, body)
            if x["id"] == "E-01":  # n8n retried its HTTP step after a timeout: same execution, handled once
                svc.inbox_webhook(h, body)
            if x["id"] == "E-03":  # a forged call and a replayed old one never reach the inbox
                for bad in (signed(svc, x, secret="not-the-secret-at-all", event="forged-1"), signed(svc, x, at=at - 3600, event="old-1")):
                    try:
                        svc.inbox_webhook(*bad)
                    except PermissionError as e:
                        log.info("webhook refused", extra={"ctx": {"why": str(e)}})
        elif kind == "tick":
            svc.schedule()
        elif x == "bulk":
            p = svc.bulk_preview("mia")
            svc.bulk_approve("mia", p["token"])
        elif x == "undo":  # Mia spots the apology for the wrong items should name the PO and takes it back
            svc.undo("mia", "E-09")
        elif x == "edit":
            r = svc.mail_detail("mia", "E-09")
            try:
                svc.edit_draft("mia", "E-09", r["draft"]["text"] + " The right items will arrive tomorrow.", expect=r["version"])
            except ValueError as e:
                log.info("edit refused", extra={"ctx": {"why": str(e)}})
            r = svc.mail_detail("mia", "E-09")
            svc.edit_draft("mia", "E-09", r["draft"]["text"].replace("shortly.", "shortly with a replacement for PO-2026-1190."), expect=r["version"])
            svc.approve("mia", "E-09", expect=svc.mail_version("E-09"))
        elif x == "lead":
            for r in svc.list_mail("tom", state="awaiting approval", limit=100)["items"]:
                if r["draft"]["approver"] == "lead":
                    svc.approve("tom", r["id"], expect=r["version"])
        elif x == "api_back":
            svc.adapters["claude"].answers["E-24"] = RETRY_E24
            for j in svc.jobs.list("dead"):
                try:
                    svc.error_action("mia", j["id"], "retry")
                except Forbidden as e:
                    log.info("retry refused", extra={"ctx": {"who": "mia", "why": str(e)}})
                svc.error_action("tom", j["id"], "retry")
        elif x == "review":
            for mid, out, note in (("E-03", "blocked", "Lookalike of brightsmile-dental; reported to IT."), ("E-21", "blocked", "Called Medline on the number we have: they sent nothing."),
                                   ("E-12", "handled", "PO-2026-1099 is a typo for PO-2026-1199; answered by phone.")):
                svc.resolve("tom", mid, out, note, expect=svc.mail_version(mid))
        elif x == "accept":
            for mid in ("A-01", "A-02"):
                svc.resolve("tom", mid, "accepted", "New practice, signed up by phone on Friday.", expect=svc.mail_version(mid))
        elif x == "apply" and apply:
            svc.apply_suggestion("tom", "add-customer:lindenhof-dental.example", name="Lindenhof Dental")
        for _ in range(3):
            svc.jobs.run_due()
    for h in (16.5, 17.5):  # the late afternoon: the last PO waits too long, and the boxes keep coming back damaged
        advance(ts("2026-11-24T00:00:00Z") + h * 3600)
        svc.schedule()
        for _ in range(3):
            svc.jobs.run_due()
            tick(120)


def demo_run(path=":memory:", apply=True):
    """Tuesday's mail through the inbox service, then a morning of library runs from n8n, Make and
    Zapier: duplicates absorbed, a HubSpot rate limit that recovers, an expired QuickBooks token that
    parks a bill in the error queue until the operator reconnects it, a viewer refused, and a report
    whose invented percentage is caught."""
    import random

    from .platform import logs
    logs.setup()
    clock = [1795507200.0]  # 2026-11-24 08:00 UTC
    rnd = random.Random(11)
    token = lambda n: "".join(rnd.choice("abcdefghijkmnopqrstuvwxyz23456789") for _ in range(n))  # noqa: E731
    svc = Service(Store(path, clock=lambda: clock[0]), token=token)
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
    _inbox_day(svc, clock, lambda t: clock.__setitem__(0, max(clock[0], t)), tick, apply)

    clock[0] = 1795593600.0  # 2026-11-25 08:00 UTC
    svc.adapters["hubspot"].fail_next(2, ConnectionError("HubSpot 429: too many requests"))
    svc.s.set_setting("quickbooks_connected", False)
    for who, flow, payload in EVENTS:
        svc.start(who, flow, payload, via=who)
        tick(30)
        svc.jobs.run_due()
    for _ in range(4):
        tick(130)
        svc.jobs.run_due()
    try:
        svc.error_action("ana", svc.jobs.list("dead")[0]["id"], "retry")
    except (Forbidden, IndexError) as e:
        log.info("retry refused", extra={"ctx": {"who": "ana", "why": str(e)}})
    svc.update_setting("tom", "quickbooks_connected", True)
    for j in svc.jobs.list("dead"):
        if j["kind"] == "flow.run":
            svc.error_action("tom", j["id"], "retry")
    tick(60)
    svc.jobs.run_due()
    return svc


def demo_wednesday(svc=None, apply=True):
    """Wednesday morning on top of the day before: order changes, senders that don't add up and files nobody should open.
    Everything still waits for a person when it ends, at 10:15."""
    from .inbox import load, ts

    svc = svc or demo_run(apply=apply)
    clock = [svc.s.clock()]
    svc.s.clock = svc.limits.clock = lambda: clock[0]
    # The first half hour goes to what Tuesday left: replies, questions and one short order. Oakridge's price stays open.
    p = svc.bulk_preview("mia")
    svc.bulk_approve("mia", p["token"])
    for r in svc.list_mail("tom", state="awaiting approval", limit=100)["items"]:
        svc.approve("tom", r["id"], expect=r["version"])
    svc.settle("tom", "E-18", svc.settle_preview("tom", "E-18")["token"])
    for mid in ("E-16", "E-17"):
        svc.ask("ivo", mid, expect=svc.mail_version(mid))
    clock[0] += 120
    svc.jobs.run_due()
    for n, e in enumerate(load("wednesday.json")["emails"]):
        clock[0] = max(clock[0], ts(e["received"]) + 60)
        svc.inbox_webhook(*signed(svc, e, event=f"wed-{n}"))
        svc.jobs.run_due()
    clock[0] = max(clock[0], ts(svc.base_world["now"]))
    svc.claim("ivo", "W-02")
    svc.schedule()
    svc.jobs.run_due()
    svc.demo_clock = clock
    return svc
