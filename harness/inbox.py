"""The shared inbox as a service: the same decisions the n8n workflow makes, stored and worked on
through the run API.

An email arrives through a signed webhook (a Gmail push relayed by n8n, or any tool's HTTP step) or
POST /api/inbox/messages. A background job keyed by its Message-ID screens it, asks the model, and
decides with src/core.js, run under node: the very file pasted into the n8n Code nodes. Side effects
go through adapters that are idempotent on the message, so a retried job never adds a second row,
deal or ticket. Replies are saved as Gmail drafts. A person approves; approving queues the send
behind an undo window, so a click can be taken back.

Two things learn and watch on top of that:
- sender suggestions: when people keep accepting purchase orders from a domain the workflow
  doesn't know, it suggests adding the customer, shows what would have happened to past mail,
  and adds it only when the operations lead applies it;
- watches: drafts waiting past the SLA and complaints that cluster (same problem, often the same
  carrier) post one Slack alert and one outgoing webhook each.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .platform.adapters import Mock
from .platform.jobs import Permanent
from .platform.store import Conflict

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "harness" / "core_cli.js"
OUTCOMES = {"handled": "Handled by a person", "accepted": "Accepted as it is", "blocked": "Blocked as phishing or fraud", "not_for_us": "Not for us"}
SECURITY = ("possible spoofed sender", "asks to change payment details")
COMPLAINTS = {"damaged": "damaged-goods", "wrong_item": "wrong-item", "delivery_exception": "delivery-problem"}
# E-24's model call fails until the API is back; this is the sample answer for the retry.
RETRY_E24 = {"type": "purchase_order", "confidence": 0.95, "summary": "One more order with large gloves and alginate.",
             "reply": "Hi Amira, thank you for PO-2026-1206 (2 lines, EUR 211.50). It's logged and we'll confirm dispatch.",
             "fields": {"po_number": "PO-2026-1206", "ship_to": None, "requested_date": None, "total": 211.50,
                        "lines": [{"sku": "GLV-NIT-L", "qty": 12, "unit_price": 14.50}, {"sku": "IMP-ALG-500", "qty": 2, "unit_price": 18.75}]}}


def load(name):
    return json.loads((ROOT / "data" / name).read_text())


def core(op, **kw):
    """One call into src/core.js."""
    p = subprocess.run(["node", str(CLI)], input=json.dumps(dict(kw, op=op)), capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "node failed")
    out = json.loads(p.stdout)
    if "error" in out:
        raise RuntimeError(out["error"])
    return out


def ts(iso):
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def iso_z(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def as_utc(when):
    """Mail tools send 2026-11-24T07:42:00.000Z or an offset; everything here is kept as UTC to the second."""
    d = datetime.fromisoformat(re.sub(r"\.\d+", "", when.strip()).replace("Z", "+00:00"))
    return iso_z((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())


class Sample(Mock):
    """Stands in for the model offline: each sample email has an answer written by hand in data/, not returned by a
    model. An answer with an error stands for an API that is down."""

    def __init__(self, answers):
        super().__init__("Language model (sample answers)")
        self.answers = answers

    def call(self, op, **kw):
        super().call(op, **kw)
        if "email" not in kw:  # a library run's step: the sample answer is in the run's payload
            return {"ok": True, "op": op}
        r = self.answers.get(kw.get("email"))
        if r is None:
            raise Permanent("no sample answer for this email (offline demo)")
        if r.get("error"):
            raise ConnectionError(r["error"])
        return copy.deepcopy(r)


MAIL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_TEXT, MAX_FILES = 200_000, 20


def check_email(email):
    """The shape of an incoming email, before anything is stored. Raises ValueError."""
    if not isinstance(email, dict):
        raise ValueError("email is a JSON object")
    for k in ("message_id", "from", "subject"):
        if not isinstance(email.get(k), str) or not email[k].strip():
            raise ValueError(f"email needs {k}")
        if len(email[k]) > 2000:
            raise ValueError(f"{k} is too long")
    if email.get("id") is not None and not (isinstance(email["id"], str) and MAIL_ID.match(email["id"])):
        raise ValueError("id is 1 to 64 letters, digits, dots, dashes or underscores")
    if not isinstance(email.get("text") or "", str) or len(email.get("text") or "") > MAX_TEXT:
        raise ValueError(f"text is a string of at most {MAX_TEXT} characters")
    if not isinstance(email.get("headers") or {}, dict):
        raise ValueError("headers is an object")
    files = email.get("attachments") or []
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise ValueError(f"attachments is a list of at most {MAX_FILES}")
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("name") or "", str) or not isinstance(f.get("text") or "", str) or len(f.get("text") or "") > MAX_TEXT:
            raise ValueError("an attachment has a name and its text")
    if email.get("received"):
        try:
            as_utc(email["received"])
        except (AttributeError, OverflowError, TypeError, ValueError):
            raise ValueError("received looks like 2026-11-24T07:42:00Z")


def _guess_name(domain):
    return " ".join(w.capitalize() for w in domain.split(".")[0].split("-"))


class InboxDesk:
    """Mixed into Service: needs self.s, self.audit, self.jobs, self.roles, self.adapters, self.emit, self._need, self._role."""

    def _inbox_init(self):
        w = load("world.json")
        self.base_world = w
        if not self.s.list("customers", limit=1):
            for domain, c in w["customers"].items():
                self.s.put("customers", domain, dict(c, domain=domain, added_by="setup"), status="active")
        if not self.s.list("orders", limit=1):
            for row in w["orders_sheet"]:
                self.s.put("orders", row["po"], row, status=row["status"])
        rec = dict(load("model_replies.json"))
        rec.update(load("afternoon.json")["answers"])
        rec.update(load("wednesday.json")["answers"])
        self.adapters.setdefault("claude", None)
        self.adapters["claude"] = Sample(rec)

        @self.jobs.handler("mail.process")
        def process(p, job):
            return self._process(p["mail"])

        @self.jobs.handler("draft.send")
        def send(p, job):
            return self._send(p["mail"], p["n"])

        @self.jobs.handler("watch.sla")
        def sla(p, job):
            return self._sla_watch()

        @self.jobs.handler("watch.clusters")
        def clusters(p, job):
            return self._cluster_watch()

    # ---------- the world core.js decides against ----------
    def _world(self, extra_customer=None):
        w = copy.deepcopy(self.base_world)
        w["customers"] = {c["domain"]: {k: c[k] for k in ("name", "hubspot_id", "terms", "priority") if k in c} for c in self.s.list("customers", status="active", limit=10000)}
        if extra_customer:
            w["customers"][extra_customer["domain"]] = {"name": extra_customer["name"], "hubspot_id": "new", "terms": "Net 30"}
        w["settings"].update({k: self.s.setting(k) for k in ("confidence_threshold", "lead_approval_over", "archive_newsletters")})
        w["blocked"] = [b["domain"] for b in self.s.list("blocked", status="on", limit=100000)]
        w["rules"] = self.rules()
        return w

    def _orders(self):
        return [{k: v for k, v in o.items() if not k.startswith("_")} for o in self.s.list("orders", limit=100000)]

    # ---------- intake ----------
    def receive(self, who, email, via="api"):
        self._need(who, "mail.ingest", "inbox")
        check_email(email)
        mid = email.get("id") or "M-" + hashlib.sha256(email["message_id"].encode()).hexdigest()[:20].upper()
        email = dict(email, id=mid, received=as_utc(email["received"]) if email.get("received") else iso_z(self.s.clock()),
                     headers=email.get("headers") or {}, text=email.get("text") or "",
                     attachments=[{k: v for k, v in a.items() if k != "dropped"} for a in email.get("attachments") or []])
        if not 946684800 <= ts(email["received"]) <= self.s.clock() + 300:  # the Date header is the sender's: 2099 would sort a complaint to the end of the pile for good
            email["received"] = iso_z(self.s.clock())
        email.pop("released", None)  # only the lead lets mail in, never the mail itself
        email = core("clean", email=email)["email"]  # card and account numbers go before the database sees the text
        with self.s.tx():  # stored, queued and audited together, so a crash can't leave mail nobody will read
            if self.s.get("emails", mid):
                self.audit.record(who, "mail.duplicate", f"mail:{mid}", {"via": via}, role=self._role(who))
                return {"mail": mid, "duplicate": True}
            self.s.put("emails", mid, email, status="received")
            self.jobs.enqueue("mail.process", {"mail": mid}, key=f"mail:{email['message_id']}:{mid}", max_attempts=self.s.setting("max_attempts"))
            self.audit.record(who, "mail.received", f"mail:{mid}", {"via": via, "subject": email["subject"]}, role=self._role(who))
        return {"mail": mid, "duplicate": False}

    def inbox_webhook(self, headers, body: bytes):
        """Signed delivery from n8n or a Gmail push relay: HMAC over '<timestamp>.<body>', within the age window, once per event."""
        from .platform.access import event_id, sign

        h = {k.lower(): v for k, v in headers.items()}
        try:
            age = abs(self.s.clock() - int(h.get("x-mailroom-timestamp", "0")))
        except ValueError:
            age = float("inf")
        if age > int(self.s.setting("webhook_tolerance_seconds")):
            self.hooks.log("inbox", None, "rejected", "timestamp outside the window")
            self.audit.record("n8n", "webhook.rejected", "source:inbox", {"why": "stale timestamp"}, role="Service")
            raise PermissionError("stale timestamp")
        want = sign(self.s.setting("inbox_secret"), h.get("x-mailroom-timestamp", ""), body)
        if not hmac.compare_digest(want.encode(), h.get("x-mailroom-signature", "").encode()):
            self.hooks.log("inbox", None, "rejected", "bad signature")
            self.audit.record("n8n", "webhook.rejected", "source:inbox", {"why": "bad signature"}, role="Service")
            raise PermissionError("bad signature")
        data = json.loads(body)
        if not isinstance(data, dict) or "email" not in data:
            raise ValueError("the body is {\"email\": {...}}")
        with self.s.tx():  # an event counts as handled only if its email was stored, so a failed call can be sent again
            if not self.hooks.once("inbox", event_id("inbox", headers, body)):
                self.audit.record("n8n", "webhook.duplicate", "source:inbox", {"handled": "once"}, role="Service")
                return {"duplicate": True}
            return self.receive("n8n", data["email"], via="webhook")

    # ---------- processing ----------
    def _process(self, mid):
        done = self.s.get("mail", mid)
        if done is not None and done["_status"] not in ("error", "retrying"):
            return {"route": done["route"], "already": True}  # the job ran twice: what people did since then stays
        e = {k: v for k, v in self.s.get("emails", mid).items() if not k.startswith("_")}
        world = self._world()
        seen = [r["id"] for r in self.s.list("seen", limit=100000) if r.get("mail") != mid]
        screen = core("screen", email=e, seen=seen, world=world)["screen"]
        with self.s.tx():
            if not self.s.get("seen", e["message_id"]):
                self.s.put("seen", e["message_id"], {"id": e["message_id"], "mail": mid}, status="seen")
        if screen["action"] != "continue":
            m = core("screen", email=e, seen=[], world=world)["msg"]
            if screen["action"] == "quarantine":  # the model never reads it; nothing leaves but a line in the sheet
                self.adapters["sheets"].call("row.append", key=f"{mid}:quarantine", sheet="Quarantine")
                self.audit.record("system", "quarantine.held", f"mail:{mid}", {"why": screen["reason"]}, role="Service")
                return self._save_mail(e, m, {"route": "quarantine", "issues": [], "flags": [x["text"] for x in screen["trust"]["reasons"]], "draft": None, "trust": screen["trust"]})
            route = "archived" if screen["action"] == "archive" else "skipped"
            return self._save_mail(e, m, {"route": route, "issues": [], "flags": [screen["reason"]], "draft": None})
        model = self.adapters["claude"].call("messages", key=f"{mid}:read", email=mid)
        for _ in range(5):
            out = self._decide(e, model)
            d, m = out["decision"], out["msg"]
            if d["route"] != "orders" or d.get("duplicate") or self._reserve(mid, d.get("items")):
                break  # otherwise another order took the last units while this one was being read: decide again
        else:
            raise ConnectionError("stock keeps changing")
        d["reading"], d["trust"] = model, screen.get("trust")
        self._effects(mid, e, d)
        return self._save_mail(e, m, d)

    def _effects(self, mid, e, d):
        key, a = f"{mid}", self.adapters
        if d["route"] == "orders":
            a["sheets"].call("row.upsert", key=f"{key}:orders", sheet="Orders", po=d["record"]["key"])
        elif d["route"] == "quotes":
            d["record"]["ref"] = a["hubspot"].call("deal.create", key=f"{key}:deal", amount=d["record"]["row"]["amount"])["ref"]
        elif d["route"] == "support":
            d["record"]["ref"] = a["helpdesk"].call("ticket.create", key=f"{key}:ticket", priority=d["record"]["row"]["priority"])["ref"]
        elif d["route"] == "accounts":
            a["sheets"].call("row.append", key=f"{key}:ap", sheet="AP inbox")
        elif d["route"] == "review":
            a["sheets"].call("row.append", key=f"{key}:review", sheet="Review")
        if d.get("draft"):
            d["draft"]["ref"] = a["gmail"].call("draft.create", key=f"{key}:draft", to=d["draft"]["to"])["ref"]

    def _save_mail(self, e, m, d):
        now = self.s.clock()
        rec = {"id": e["id"], "message_id": e["message_id"], "from": e["from"], "sender": m.get("sender"), "domain": m.get("domain"),
               "subject": e["subject"], "received": e["received"], "text": m.get("text", ""), "redacted": m.get("redacted", []),
               "type": d.get("type"), "confidence": d.get("confidence"), "summary": d.get("summary"), "route": d["route"],
               "issues": d.get("issues", []), "flags": d.get("flags", []), "record": d.get("record"), "lookup": d.get("lookup"),
               **{k: d.get(k) for k in ("reading", "trust", "plan", "request", "includes", "question", "waits_on", "items", "amount", "assign", "first", "lead", "approver", "rules", "trial")},
               "released": e.get("released"), "duplicate": bool(d.get("duplicate")), "processed_at": now, "resolved": None, "approvals": 0}
        if d.get("draft"):
            rec["draft"] = dict(d["draft"], created_at=now, facts=[d["draft"]["text"]], original=d["draft"]["text"], warning=None)
        else:
            rec["draft"] = None
        status = "awaiting" if rec["draft"] else rec["route"]
        with self.s.tx():  # the order row lands with the decision: a retry after a crash must not find its own order and call it a resend
            if rec["route"] == "orders" and not rec["duplicate"]:
                row = d["record"]["row"]
                self.s.put("orders", d["record"]["key"], row, status=row["status"])
            self.s.put("mail", e["id"], rec, status=status)
            self.emit("mail.routed", {"mail": e["id"], "route": rec["route"], "subject": e["subject"]}, e["id"])
            if rec["route"] == "review":
                self.emit("review.needed", {"mail": e["id"], "issues": rec["issues"]}, e["id"])
        return {"route": rec["route"], "draft": bool(rec["draft"])}

    def _on_dead(self, job, error):
        if job["kind"] == "mail.process":
            mid = job["payload"]["mail"]
            e = self.s.get("emails", mid)
            e = {k: v for k, v in e.items() if not k.startswith("_")}
            try:
                m = core("screen", email=e, seen=[], world=self._world())["msg"]  # who wrote and what, so a person can answer it by hand
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                m = {"text": e["text"]}
            self._save_mail(e, m, {"route": "error", "issues": [error], "flags": [], "draft": None})
            self.emit("error.parked", {"mail": mid, "job": job["id"], "error": error}, f"{mid}:{job['id']}")
        if job["kind"] == "notice.send":
            self._notice_dead(job)
        if job["kind"] == "draft.send":  # an approved reply that never left must not look sent, or stay "approved" in silence
            with self.s.tx():
                r = self.s.get("mail", job["payload"]["mail"])
                if r and r["draft"]["state"] == "approved" and r["approvals"] == job["payload"]["n"]:
                    r["draft"].update(state="not sent", error=error)
                    self._put_mail(r, status="not_sent")
                    self.emit("error.parked", {"mail": r["id"], "job": job["id"], "error": error}, f"{r['id']}:{job['id']}")
                    self._alert(f"notsent:{r['id']}:{job['id']}", self.s.setting("service_channel"), f"Reply to “{r['subject']}” was approved but could not be sent.")

    def _send_retried(self, mid, who, what):
        """The operator retries or gives up on a reply that could not be sent."""
        r = self._mail(mid)
        if r["draft"]["state"] != "not sent":
            return
        r["draft"].update({"state": "approved", "error": None} if what == "retry" else {"state": "awaiting approval", "send_job": None})
        self._put_mail(r, status="approved" if what == "retry" else "awaiting")

    # ---------- reading ----------
    def _mail(self, mid):
        r = self.s.get("mail", mid)
        if r is None:
            raise KeyError(mid)
        return r

    def mail_version(self, mid):
        return self._mail(mid)["_version"]

    def list_mail(self, who, route=None, state=None, q=None, limit=25, offset=0):
        self._need(who, "mail.read", "mail")
        words = [w for w in (q or "").lower().split() if w]

        def where(r):
            if route and r["route"] != route:
                return False
            if state and (r.get("draft") or {}).get("state") != state:
                return False
            hay = " ".join(str(x) for x in (r["subject"], r["from"], r.get("summary") or "", " ".join(r["issues"]),
                                             (r.get("record") or {}).get("key") or "", r["route"])).lower()
            return all(w in hay for w in words)

        p = self.s.page("mail", where=where, limit=max(1, min(int(limit), 100)), offset=max(0, int(offset)), newest_first=False)
        p["items"] = [self._public(r) for r in p["items"]]
        return p

    def _public(self, r):
        d = {k: v for k, v in r.items() if not k.startswith("_")}
        d["version"], d["status"] = r["_version"], r["_status"]
        if d.get("draft"):
            d["draft"] = {k: v for k, v in d["draft"].items() if k != "facts"}
        if d.get("settled"):
            d["settled"] = {k: v for k, v in d["settled"].items() if k != "undo"}
        c = self._holder(r["id"])
        d["claim"] = {"by": c["by"], "until": c["until"]} if c else None
        return d

    def mail_detail(self, who, mid):
        self._need(who, "mail.read", f"mail:{mid}")
        r = self._public(self._mail(mid))
        r["audit"] = self.audit.entries(target=f"mail:{mid}", limit=50)
        return r

    # ---------- drafts ----------
    def _expect_mail(self, mid, expect):
        r = self._mail(mid)
        if expect is not None and int(expect) != r["_version"]:
            raise Conflict(f"mail {mid} changed (version {r['_version']}, you had {expect}); reload it")
        return r

    def _put_mail(self, r, status=None):
        data = {k: v for k, v in r.items() if not k.startswith("_")}
        return self.s.put("mail", r["id"], data, status=status or r["_status"], expect_version=r["_version"])

    def _may_approve(self, who, r):
        self._need(who, "draft.approve", f"mail:{r['id']}")
        if r["draft"]["approver"] == "lead" and not self.roles.can(who, "draft.approve_lead"):
            self._deny(who, "draft.approve_lead", f"mail:{r['id']}", "this reply waits for the operations lead")

    def edit_draft(self, who, mid, text, expect=None):
        r = self._expect_mail(mid, expect)
        if not r.get("draft") or r["draft"]["state"] != "awaiting approval":
            raise Conflict("only a draft waiting for approval can be edited")
        self._may_approve(who, r)
        self._free(who, mid)
        why = core("check", text=text, facts=r["draft"]["facts"])["reason"]
        if why and any(w in why for w in ("discount", "guarantee", "delivery")):
            self.audit.record(who, "draft.edit_refused", f"mail:{mid}", {"why": why}, role=self._role(who))
            raise ValueError(f"the edit {why}; the workflow never lets a reply do that")
        r["draft"].update(text=text, by="person", edited_by=who, warning=why)
        if why and r["draft"]["approver"] != "lead":
            r["draft"]["approver"] = "lead"  # a number that isn't in the order data needs a second pair of eyes
        with self.s.tx():
            v = self._put_mail(r)
            self.audit.record(who, "draft.edited", f"mail:{mid}", {"warning": why, "approver": r["draft"]["approver"]}, role=self._role(who))
        return {"version": v, "warning": why, "approver": r["draft"]["approver"]}

    def approve(self, who, mid, expect=None, batch=None):
        r = self._expect_mail(mid, expect)
        if not r.get("draft") or r["draft"]["state"] != "awaiting approval":
            raise Conflict(f"{mid} has no draft waiting for approval")
        self._may_approve(who, r)
        self._free(who, mid)
        r["approvals"] += 1
        undo = int(self.s.setting("undo_seconds"))
        with self.s.tx():  # two people approving at once: one version wins, and only one send is queued
            job = self.jobs.enqueue("draft.send", {"mail": mid, "n": r["approvals"]}, key=f"send:{mid}:{r['approvals']}", delay=undo)
            r["draft"].update(state="approved", approved_by=who, approved_at=self.s.clock(), send_job=job["id"], undo_until=self.s.clock() + undo, batch=batch)
            v = self._put_mail(r, status="approved")
            self.audit.record(who, "draft.approved", f"mail:{mid}", {"approver": r["draft"]["approver"], "undo_seconds": undo, "batch": batch}, role=self._role(who))
            self.emit("draft.approved", {"mail": mid, "by": who}, f"{mid}:{r['approvals']}")
        return {"mail": mid, "version": v, "undo_until": r["draft"]["undo_until"]}

    def undo(self, who, mid):
        r = self._mail(mid)
        d = r.get("draft") or {}
        if d.get("state") == "sent":
            raise Conflict(f"{mid} was already sent")
        if d.get("state") != "approved":
            raise Conflict(f"{mid} is not waiting to be sent")
        self._need(who, "draft.approve", f"mail:{mid}")
        with self.s.tx():
            if not self.jobs.cancel(d["send_job"], who):
                raise Conflict(f"{mid} is already on its way out")
            d.update(state="awaiting approval", undone_by=who, send_job=None, undo_until=None)
            closed = (r.get("resolved") or {}).get("outcome") in ("settled", "asked")
            if closed:  # the reply had closed a review: that opens again too
                self._reopen(who, r)
            v = self._put_mail(r, status="review" if closed else "awaiting")
            self.audit.record(who, "draft.undone", f"mail:{mid}", {}, role=self._role(who))
        return {"mail": mid, "version": v}

    def discard(self, who, mid, expect=None):
        r = self._expect_mail(mid, expect)
        if not r.get("draft") or r["draft"]["state"] != "awaiting approval":
            raise Conflict(f"{mid} has no draft waiting for approval")
        self._may_approve(who, r)
        self._free(who, mid)
        r["draft"]["state"] = "discarded"
        with self.s.tx():
            v = self._put_mail(r, status="discarded")
            self.audit.record(who, "draft.discarded", f"mail:{mid}", {}, role=self._role(who))
        return {"mail": mid, "version": v}

    def _send(self, mid, n):
        r = self._mail(mid)
        if r["draft"]["state"] != "approved" or r["approvals"] != n:
            raise Permanent("approval was undone")
        if r.get("settled"):  # the sheet follows once the undo window is over
            self.adapters["sheets"].call("row.upsert", key=f"{mid}:settled:{n}", sheet="Orders", po=r["settled"]["undo"]["po"])
        ref = self.adapters["gmail"].call("draft.send", key=f"{mid}:send:{n}", draft=r["draft"].get("ref"))["ref"]
        r["draft"].update(state="sent", sent_at=self.s.clock(), sent_ref=ref)
        with self.s.tx():
            self._put_mail(r, status="sent")
            self.audit.record("system", "draft.sent", f"mail:{mid}", {"approved_by": r["draft"]["approved_by"]}, role="Service")
            self.emit("draft.sent", {"mail": mid, "to": r["draft"]["to"]}, f"{mid}:{n}")
        return {"sent": mid}

    # ---------- bulk approve with preview and undo ----------
    def bulk_preview(self, who, ids=None):
        self._need(who, "draft.approve", "drafts")
        lead = self.roles.can(who, "draft.approve_lead")
        rows = [r for r in self.s.list("mail", status="awaiting", limit=100000) if ids is None or r["id"] in ids]
        ok, skip = [], []
        for r in rows:
            d = r["draft"]
            if d["approver"] == "lead" and not lead:
                skip.append({"id": r["id"], "why": "waits for the operations lead"})
            elif self._holder(r["id"]) and self._holder(r["id"])["by"] != who:
                skip.append({"id": r["id"], "why": self.roles.user(self._holder(r["id"])["by"])["name"] + " has it open"})
            elif d.get("warning"):
                skip.append({"id": r["id"], "why": "edited text " + d["warning"] + "; approve it on its own"})
            elif any("imitates" in f for f in r["flags"]):
                skip.append({"id": r["id"], "why": "sender flagged as a lookalike"})
            else:
                ok.append({"id": r["id"], "subject": r["subject"], "to": d["to"], "by": d["by"], "version": r["_version"]})
        token = hashlib.sha256(json.dumps([[o["id"], o["version"]] for o in ok]).encode()).hexdigest()[:16]
        return {"approve": ok, "skip": skip, "token": token}

    def bulk_approve(self, who, token, ids=None):
        with self.s.tx():  # the whole batch or none of it
            p = self.bulk_preview(who, ids)
            if not hmac.compare_digest(p["token"].encode(), str(token).encode()):
                raise Conflict("the drafts changed since the preview; preview again")
            n = len(self.s.list("batches", limit=100000)) + 1
            bid = f"B-{n}"
            done = [self.approve(who, o["id"], expect=o["version"], batch=bid)["mail"] for o in p["approve"]]
            self.s.put("batches", bid, {"id": bid, "by": who, "mail": done, "skipped": p["skip"], "at": self.s.clock()}, status="approved")
            self.audit.record(who, "drafts.bulk_approved", f"batch:{bid}", {"mail": done, "skipped": len(p["skip"])}, role=self._role(who))
        return {"batch": bid, "approved": done, "skipped": p["skip"], "undo_until": self.s.clock() + int(self.s.setting("undo_seconds"))}

    def undo_batch(self, who, bid):
        self._need(who, "draft.approve", f"batch:{bid}")
        b = self.s.get("batches", bid)
        if b is None:
            raise KeyError(bid)
        undone, sent = [], []
        for mid in b["mail"]:
            try:
                self.undo(who, mid)
                undone.append(mid)
            except Conflict:
                sent.append(mid)
        self.s.put("batches", bid, {k: v for k, v in b.items() if not k.startswith("_")}, status="undone" if undone else b["_status"])
        self.audit.record(who, "drafts.bulk_undone", f"batch:{bid}", {"undone": undone, "already_sent": sent}, role=self._role(who))
        return {"batch": bid, "undone": undone, "already_sent": sent}

    # ---------- the review queue ----------
    def resolve(self, who, mid, outcome, note="", expect=None):
        r = self._expect_mail(mid, expect)
        self._need(who, "review.resolve", f"mail:{mid}")
        self._free(who, mid)
        if r["route"] not in ("review", "error", "quarantine") or r.get("resolved"):
            raise Conflict(f"{mid} is not waiting in the review queue")
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome is one of {list(OUTCOMES)}")
        if r["route"] == "quarantine" and outcome not in ("blocked", "not_for_us"):
            raise ValueError("a held email is kept out here; to work on it, let it in first")
        if outcome == "accepted" and any(i.startswith(SECURITY) for i in r["issues"]):
            raise ValueError("a possible spoof or a payment-detail change can't be accepted; block it or handle it by phone")
        why = core("close", mail={"type": r["type"], "released": r.get("released")}, outcome=outcome, lead=self.roles.can(who, "draft.approve_lead"))["why"]
        if why and why["need"] == "lead":
            self._deny(who, "draft.approve_lead", f"mail:{mid}", why["text"])
        if why:
            raise ValueError(why["text"])
        note = str(note or "")[:1000]
        r["resolved"] = {"by": who, "outcome": outcome, "note": note, "at": self.s.clock()}
        with self.s.tx():
            v = self._put_mail(r, status="resolved")
            if r["route"] == "error":  # done by hand: trying the parked job again would log the order and answer a second time
                for j in self.jobs.list("dead", limit=100000):
                    if j["kind"] == "mail.process" and j["payload"]["mail"] == mid:
                        self.jobs.drop(j["id"], who)
            self.audit.record(who, "review.resolved", f"mail:{mid}", {"outcome": outcome, "note": note}, role=self._role(who))
        return {"mail": mid, "version": v, "suggestions": [s["id"] for s in self.suggestions(who) if s["status"] == "open"]}

    # ---------- suggestions learned from reviewers ----------
    def suggestions(self, who):
        self._need(who, "mail.read", "suggestions")
        known = {c["domain"] for c in self.s.list("customers", limit=10000)}
        by = {}
        for r in self.s.list("mail", status="resolved", limit=100000):
            if r["resolved"]["outcome"] == "accepted" and "sender is not a known customer" in r["issues"] and r["domain"] not in known:
                by.setdefault(r["domain"], []).append(r)
        out = []
        for domain, rows in sorted(by.items()):
            if len(rows) < 2:
                continue
            sid = f"add-customer:{domain}"
            st = self.s.get("suggestions", sid)
            out.append({"id": sid, "kind": "add_customer", "domain": domain, "name": _guess_name(domain),
                        "why": f"{len(rows)} purchase orders from {domain} were accepted by a person",
                        "evidence": [{"mail": r["id"], "subject": r["subject"], "by": r["resolved"]["by"]} for r in rows],
                        "status": st["_status"] if st else "open"})
        for st in self.s.list("suggestions", limit=10000):
            if st["_status"] != "open" and st["id"] not in {o["id"] for o in out}:
                out.append({k: v for k, v in st.items() if not k.startswith("_")} | {"status": st["_status"]})
        return out

    def _suggestion(self, who, sid):
        s = next((x for x in self.suggestions(who) if x["id"] == sid), None)
        if s is None:
            raise KeyError(sid)
        return s

    def what_if(self, who, sid, name=None):
        """Re-decide past mail from the domain as if it were a known customer. Nothing is written."""
        s = self._suggestion(who, sid)
        cust = {"domain": s["domain"], "name": name or s["name"]}
        before, after = self._world(), self._world(extra_customer=cust)
        changes = []
        for r in self.s.list("mail", limit=100000):
            if r["domain"] != s["domain"] or r["route"] in ("skipped", "archived", "error"):
                continue
            e = {k: v for k, v in self.s.get("emails", r["id"]).items() if not k.startswith("_")}
            model = r.get("reading")
            b = core("decide", email=e, model=model, orders=[], world=before)["decision"]
            a = core("decide", email=e, model=model, orders=[], world=after)["decision"]
            changes.append({"mail": r["id"], "subject": r["subject"], "before": b["route"], "after": a["route"],
                            "draft": bool(a.get("draft")), "approver": (a.get("draft") or {}).get("approver")})
        return {"suggestion": sid, "customer": cust, "changes": changes, "would_change": sum(c["before"] != c["after"] for c in changes)}

    def apply_suggestion(self, who, sid, name=None):
        self._need(who, "suggestions.apply", f"suggestion:{sid}")
        s = self._suggestion(who, sid)
        if s["status"] != "open":
            raise Conflict(f"{sid} is already {s['status']}")
        wi = self.what_if(who, sid, name)
        self.s.put("customers", s["domain"], {"domain": s["domain"], "name": wi["customer"]["name"], "hubspot_id": "new", "terms": "Net 30", "added_by": who, "from": sid}, status="active")
        self.s.put("suggestions", sid, dict(s, applied_by=who, at=self.s.clock(), what_if=wi["changes"]), status="applied")
        self.audit.record(who, "suggestion.applied", f"suggestion:{sid}", {"customer": wi["customer"], "would_change": wi["would_change"]}, role=self._role(who))
        return {"applied": sid, "customer": wi["customer"], "what_if": wi}

    def dismiss_suggestion(self, who, sid):
        self._need(who, "suggestions.apply", f"suggestion:{sid}")
        s = self._suggestion(who, sid)
        self.s.put("suggestions", sid, dict(s, dismissed_by=who), status="dismissed")
        self.audit.record(who, "suggestion.dismissed", f"suggestion:{sid}", {}, role=self._role(who))

    # ---------- watches ----------
    def _watch_state(self):
        return self.s.get("state", "watch") or {"alerted": [], "clusters": []}

    def _alert(self, key, channel, text):
        self.jobs.enqueue("slack.alert", {"key": key, "channel": channel, "text": text}, key=f"slack:{key}")

    def _sla_watch(self):
        st, now, limit = self._watch_state(), self.s.clock(), int(self.s.setting("sla_minutes")) * 60
        new = []
        for r in self.s.list("mail", status="awaiting", limit=100000):
            d = r["draft"]
            if now - d["created_at"] > limit and r["id"] not in st["alerted"]:
                mins = int((now - d["created_at"]) // 60)
                to = "@tom" if d["approver"] == "lead" else self.s.setting("service_channel")
                self._alert(f"sla:{r['id']}", to, f"Reply to “{r['subject']}” has waited {mins} min for approval ({'operations lead' if d['approver'] == 'lead' else 'any agent'}).")
                self.emit("draft.overdue", {"mail": r["id"], "minutes": mins, "approver": d["approver"]}, r["id"])
                st["alerted"].append(r["id"])
                new.append(r["id"])
        self.s.put("state", "watch", {k: v for k, v in st.items() if not k.startswith("_")}, status="ok")
        return {"overdue": new}

    def complaint_clusters(self, now=None):
        """Complaints of one kind received inside the window, with the carrier of each order."""
        now = now if now is not None else self.s.clock()
        hours = int(self.s.setting("cluster_hours"))
        orders = {o["po"]: o for o in self._orders()}
        groups = {}
        for r in self.s.list("mail", limit=100000):
            issue = ((r.get("record") or {}).get("row") or {}).get("issue")
            if r["route"] != "support" or issue not in COMPLAINTS or not 0 <= now - ts(r["received"]) <= hours * 3600:
                continue
            po = r["record"]["row"].get("po")
            groups.setdefault(issue, []).append({"mail": r["id"], "subject": r["subject"], "po": po, "carrier": (orders.get(po) or {}).get("carrier")})
        out = []
        for issue, rows in sorted(groups.items()):
            carriers = {}
            for x in rows:
                if x["carrier"]:
                    carriers[x["carrier"]] = carriers.get(x["carrier"], 0) + 1
            top = max(carriers.items(), key=lambda kv: (kv[1], kv[0])) if carriers else None
            out.append({"issue": issue, "label": COMPLAINTS[issue], "count": len(rows), "mail": rows, "carrier": top[0] if top else None,
                        "carrier_count": top[1] if top else 0, "hours": hours})
        return out

    def _cluster_watch(self):
        st, need = self._watch_state(), int(self.s.setting("cluster_min"))
        day = datetime.fromtimestamp(self.s.clock(), timezone.utc).strftime("%Y-%m-%d")
        new = []
        for c in self.complaint_clusters():
            key = f"{c['issue']}:{day}"
            if c["count"] < need or key in st["clusters"]:
                continue
            carrier = f"; {c['carrier_count']} of them shipped with {c['carrier']}" if c["carrier"] else ""
            pos = ", ".join(sorted({m["po"] for m in c["mail"] if m["po"]}))
            self._alert(f"cluster:{key}", self.s.setting("ops_channel"), f"{c['count']} {c['label']} complaints in {c['hours']} h{carrier}. Orders: {pos}.")
            self.emit("complaints.cluster", {"issue": c["issue"], "count": c["count"], "carrier": c["carrier"], "mail": [m["mail"] for m in c["mail"]]}, key)
            st["clusters"].append(key)
            st.setdefault("cluster_detail", []).append(dict(c, key=key, at=self.s.clock()))
            new.append(key)
        self.s.put("state", "watch", {k: v for k, v in st.items() if not k.startswith("_")}, status="ok")
        return {"clusters": new}

    def run_watches(self, who):
        self._need(who, "watch.run", "watches")
        return {"sla": self._sla_watch(), "clusters": self._cluster_watch()}

    def schedule(self):
        """The worker's tick: the SLA watch every 15 minutes and the complaint watch every hour (each idempotent per slot)."""
        now = datetime.fromtimestamp(self.s.clock(), timezone.utc)
        q = now - timedelta(minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond)
        self.jobs.enqueue("watch.sla", {}, key=f"sla:{q.strftime('%Y-%m-%dT%H:%M')}")
        self.jobs.enqueue("watch.clusters", {}, key=f"clusters:{now.strftime('%Y-%m-%dT%H')}")

