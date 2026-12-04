"""The run API behind the workflow library: n8n, Make and Zapier call it to validate, and it can run
a whole workflow itself when a client wants the logic outside the automation tool.

A run is a background job keyed by the trigger's idempotency key (the lead's email, the invoice
number, the Shopify order id), so a webhook delivered twice runs once. Every outside call goes
through an adapter that is idempotent on (run, step), so a retry after a timeout never creates a
second contact, bill or row. A run that keeps failing lands in the error queue, where an operator
retries or drops it. Everything is recorded in a hash-chained audit log.
"""
from __future__ import annotations

import logging

from workflow import library, rules

from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store

log = logging.getLogger("runs")

PERMISSIONS = {
    "run.start": ["Builder", "Operator", "Service"],
    "run.read": ["Builder", "Operator", "Viewer"],
    "errors.manage": ["Operator"],
    "settings.edit": ["Builder"],
    "audit.read": ["Builder", "Operator", "Viewer"],
}
USERS = {"tom": {"name": "Tom Haller", "role": "Operator"}, "mia": {"name": "Mia Kovač", "role": "Viewer"},
         "lena": {"name": "Lena Brandt", "role": "Builder"}, "n8n": {"name": "n8n (service account)", "role": "Service"},
         "make": {"name": "Make (service account)", "role": "Service"}, "zapier": {"name": "Zapier (service account)", "role": "Service"}}
DEFAULT_SETTINGS = {"sales_channel": "#sales", "ap_channel": "#ap-review", "purchasing_channel": "#purchasing", "max_attempts": 4,
                    "quickbooks_connected": True, "error_alerts": "#automation-alerts"}
ENV = {"hubspot": ["HUBSPOT_APP_TOKEN"], "sheets": ["GOOGLE_SERVICE_ACCOUNT_JSON"], "quickbooks": ["QBO_CLIENT_ID", "QBO_REFRESH_TOKEN", "QBO_REALM_ID"],
       "slack": ["SLACK_BOT_TOKEN"], "claude": ["ANTHROPIC_API_KEY"], "gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "shopify": ["SHOPIFY_STORE", "SHOPIFY_TOKEN"]}


class Idem(Mock):
    """An integration that, like HubSpot upsert or a QuickBooks RequestId, does the same thing once per key."""

    def __init__(self, name, prefix):
        super().__init__(name)
        self.prefix, self.done = prefix, {}

    def call(self, op, **kw):
        super().call(op, **kw)
        k = kw.get("key")
        if k not in self.done:
            self.done[k] = f"{self.prefix}-{100 + len(self.done) + 1}"
        return {"ref": self.done[k], "op": op}


class Service:
    def __init__(self, store=None):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.adapters = {"hubspot": Idem("HubSpot CRM", "HS"), "sheets": Idem("Google Sheets", "ROW"), "quickbooks": Idem("QuickBooks Online", "BILL"),
                         "slack": Idem("Slack", "MSG"), "claude": Mock("Claude (replayed)"), "gmail": Mock("Gmail (ap@)"), "shopify": Mock("Shopify webhooks")}
        self.seen_invoices = set()
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)

        @self.jobs.handler("flow.run")
        def run(p, job):
            return self._execute(p["run"])

    # ---------- validation (what n8n, Make and Zapier call) ----------
    def validate(self, who, flow, payload):
        self.roles.require(who, "run.start")
        seen = self.seen_invoices if flow == "invoice-to-accounting" else None
        return rules.validate(flow, payload, seen)

    # ---------- runs ----------
    def start(self, who, flow, payload, via="api"):
        self.roles.require(who, "run.start")
        if flow not in library.BY_ID:
            raise KeyError(flow)
        v = rules.validate(flow, payload, self.seen_invoices if flow == "invoice-to-accounting" else None)
        key = v["key"]
        existing = self.s.get("runs", key)
        if existing:
            self.audit.record(who, "run.duplicate", key, {"flow": flow, "via": via}, role=self.roles.user(who)["role"])
            return {"run": key, "duplicate": True, "status": existing["_status"]}
        run = {"id": key, "flow": flow, "via": via, "payload": payload, "validation": v, "steps": [], "route": v["route"]}
        self.s.put("runs", key, run, status="queued")
        if flow == "invoice-to-accounting" and v["route"] == "post":
            self.seen_invoices.add(payload.get("invoice_number"))
        self.jobs.enqueue("flow.run", {"run": key, "flow": flow}, key=f"run:{key}", max_attempts=self.s.setting("max_attempts"))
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
        self.s.put("runs", key, run, status="done" if route not in ("reject", "review", "hold", "skip") else route)
        return {"route": route, "steps": [s["step"] for s in run["steps"]]}

    def error_action(self, who, job_id, what):
        role = self.roles.user(who)["role"]
        try:
            self.roles.require(who, "errors.manage")
        except Forbidden as e:
            self.audit.record(who, "denied", f"job:{job_id}", {"action": what, "why": str(e)}, role=role)
            raise
        getattr(self.jobs, what)(job_id, who)
        return self.jobs.get(job_id)

    def update_setting(self, who, key, value):
        role = self.roles.user(who)["role"]
        if key == "quickbooks_connected":
            self.roles.require(who, "errors.manage")  # reconnecting a credential is the operator's job
        else:
            self.roles.require(who, "settings.edit")
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        self.audit.record(who, "settings.changed", key, {"old": old, "new": value}, role=role)

    def integrations(self):
        return [dict(a.status(), key=k, needs=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        runs = []
        for r in self.s.list("runs"):
            runs.append({"id": r["id"], "flow": r["flow"], "via": r["via"], "route": r["route"], "status": r["_status"],
                         "checks": r["validation"]["checks"], "data": r["validation"]["data"], "steps": r["steps"]})
        return {"runs": runs, "jobs": self.jobs.list(limit=300), "job_counts": self.jobs.counts(), "audit": self.audit.entries(limit=300),
                "audit_ok": self.audit.verify(), "integrations": self.integrations(), "roles": self.roles.matrix(), "users": self.roles.users,
                "settings": {k: self.s.setting(k) for k in DEFAULT_SETTINGS}}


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


def demo_run(path=":memory:"):
    """A morning of runs from n8n, Make and Zapier: duplicates absorbed, a HubSpot rate limit that
    recovers, an expired QuickBooks token that parks a bill in the error queue until the operator
    reconnects it, a viewer refused, and a report whose invented percentage is caught."""
    from .platform import logs
    logs.setup()
    clock = [1764057600.0]  # 2026-11-25 08:00 UTC
    svc = Service(Store(path, clock=lambda: clock[0]))
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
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
        svc.error_action("mia", svc.jobs.list("dead")[0]["id"], "retry")
    except (Forbidden, IndexError) as e:
        log.info("retry refused", extra={"ctx": {"who": "mia", "why": str(e)}})
    svc.update_setting("tom", "quickbooks_connected", True)
    for j in svc.jobs.list("dead"):
        svc.error_action("tom", j["id"], "retry")
    tick(60)
    svc.jobs.run_due()
    return svc
