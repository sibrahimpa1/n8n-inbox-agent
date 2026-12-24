"""What people do with the mail that waits for them: settle an order against stock and price, answer with a question,
let a held email in or keep it out, share the shift, and write rules.

The arithmetic is in src/core.js, src/cases.js and src/shift.js, the files the page runs too. This module adds what a
shared database needs: who may, who has it, is it still what you saw, and can it be taken back."""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from .inbox import core, iso_z
from .platform.store import Conflict

CHANNELS = ("phone", "in_person")  # outside email: an answer to the email proves nothing about who wrote it
DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def bare(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


class Desk:
    """Mixed into Service, next to InboxDesk."""

    def _desk_init(self):
        w = self.base_world
        for sku, x in w["stock"].items():
            if self.s.get("stock", sku) is None:
                self.s.put("stock", sku, dict(x, sku=sku, promised=0), status="ok")
        if self.s.setting("rules_seeded") is None:
            for r in w["rules"]:
                self.s.put("rules", r["id"], dict(r, n=1, by="setup"), status=r["state"])
            self.s.set_setting("rules_seeded", True)

    # ---------- what decisions are made against ----------
    def _stock(self, mid=None):
        """Free stock; what this email itself reserved in an earlier, interrupted attempt counts as free."""
        out = {r["sku"]: {k: r[k] for k in ("free", "promised", "incoming")} for r in self.s.list("stock", limit=100000)}
        mine = self.s.get("reservations", mid) if mid else None
        for sku, qty in (mine or {}).get("items", {}).items():
            out[sku]["free"] += qty
        return out

    def _move_stock(self, stock, promised, sign=1):
        for sku in set(stock) | set(promised):
            r = self.s.get("stock", sku)
            if r is None:
                continue
            free = r["free"] + sign * stock.get(sku, 0)
            if free < 0:
                raise Conflict(f"{sku} was taken by another order meanwhile; look again")
            self.s.put("stock", sku, dict(bare(r), free=free, promised=max(0, r["promised"] + sign * promised.get(sku, 0))), status="ok")

    def _reserve(self, mid, items):
        """Takes an order's units off the shelf, once per email. False when somebody else got there first."""
        want = {}
        for x in items or []:
            want[x["sku"]] = want.get(x["sku"], 0) + x["qty"]
        with self.s.tx():
            if self.s.get("reservations", mid):
                return True
            try:
                self._move_stock({k: -v for k, v in want.items()}, {})
            except Conflict:
                return False
            self.s.put("reservations", mid, {"mail": mid, "items": want}, status="held")
        return True

    def _context(self, mid=None):
        requests, waiting = [], []
        for r in self.s.list("mail", status="review", limit=100000):
            if r["id"] == mid or r.get("resolved") or self._email(r["id"]).get("released"):
                continue  # a let-in email is settled on its own, never as part of another one
            if r.get("request"):
                requests.append(r["request"])
            elif r["type"] == "purchase_order" and (r.get("record") or {}).get("key"):
                waiting.append({"po": r["record"]["key"], "mail": r["id"], "customer": r["record"]["row"]["customer"]})
        return {"orders": self._orders(), "requests": requests, "waiting": waiting}

    def _decide(self, e, model):
        return core("decide", email=e, model=model, world=dict(self._world(), stock=self._stock(e["id"])), **self._context(e["id"]))

    def _email(self, mid):
        return bare(self.s.get("emails", mid))

    # ---------- who has it ----------
    def _holder(self, mid):
        c = self.s.get("claims", mid)
        return c if c and c["_status"] == "held" and c["until"] > self.s.clock() else None

    def _free(self, who, mid):
        c = self._holder(mid)
        if c and c["by"] != who:
            raise Conflict(f"{self.roles.user(c['by'])['name']} has {mid} until {iso_z(c['until'])[11:16]} UTC")

    def claim(self, who, mid, take_over=False):
        self._need(who, "draft.approve", f"mail:{mid}")
        self._mail(mid)
        with self.s.tx():
            c = self._holder(mid)
            if c and c["by"] != who:
                if not take_over:
                    self._free(who, mid)
                if not self.roles.can(who, "shift.manage"):
                    self._deny(who, "shift.manage", f"mail:{mid}", "only the operations lead takes an email from somebody")
            until = self.s.clock() + 60 * int(self.s.setting("claim_minutes"))
            self.s.put("claims", mid, {"mail": mid, "by": who, "until": until}, status="held")
            if not c or c["by"] != who:
                self.audit.record(who, "mail.claimed", f"mail:{mid}", {"from": c["by"]} if c else {}, role=self._role(who))
        return {"mail": mid, "by": who, "until": until}

    def unclaim(self, who, mid):
        self._need(who, "draft.approve", f"mail:{mid}")
        with self.s.tx():
            self._free(who, mid)
            c = self._holder(mid)
            if c:
                self.s.put("claims", mid, bare(c), status="free")
                self.audit.record(who, "mail.unclaimed", f"mail:{mid}", {}, role=self._role(who))
        return {"mail": mid}

    def hand_over(self, who, mid, to):
        """Give an open email to somebody: yours to give, or the lead's to deal out."""
        self._need(who, "draft.approve", f"mail:{mid}")
        if not self.roles.can(to, "draft.approve"):
            raise ValueError("hand it to somebody who can answer mail")
        with self.s.tx():
            r = self._mail(mid)
            if not self.roles.can(who, "shift.manage"):
                self._free(who, mid)
            c = self._holder(mid)
            if c:
                self.s.put("claims", mid, bare(c), status="free")
            self.s.put("assigned", mid, {"mail": mid, "to": to, "by": who}, status="set")
            self.audit.record(who, "mail.handed_over", f"mail:{mid}", {"to": to}, role=self._role(who))
        return {"mail": r["id"], "to": to}

    # ---------- the shift ----------
    def _open_mail(self):
        out = []
        assigned = {a["mail"]: a["to"] for a in self.s.list("assigned", limit=100000)}
        mail = [r for r in self.s.list("mail", limit=100000) if r["_status"] in ("awaiting", "review", "error", "quarantine", "not_sent")]
        ids = {r["id"]: r for r in mail}
        # Settled together with another email: one piece of work, due when the first of them is.
        inside = {m for r in mail for m in r.get("includes") or []} | {r["id"] for r in mail if r.get("waits_on") in ids}
        for r in mail:
            if r["id"] in inside:
                continue
            d, c = r.get("draft") or {}, self._holder(r["id"])
            out.append({"id": r["id"], "received": min([r["received"]] + [ids[m]["received"] for m in r.get("includes") or [] if m in ids]), "type": r["type"], "route": r["route"], "held": r["route"] == "quarantine",
                        "issue": ((r.get("record") or {}).get("row") or {}).get("issue"), "spoof": "possible spoofed sender" in r["issues"],
                        "lead": r["route"] == "quarantine" or (d.get("approver") or r.get("approver")) == "lead", "first": bool(r.get("first")),
                        "assign": assigned.get(r["id"]) or r.get("assign"), "claim": c["by"] if c else None, "group": r["domain"],
                        "priority": bool((self.s.get("customers", r["domain"]) or {}).get("priority"))})
        return out

    def _people(self, away=None):
        gone = set((self.s.get("state", "away") or {}).get("who", [])) if away is None else set(away)
        return [{"id": u, "lead": x["role"] == "Operator", "away": u in gone} for u, x in self.roles.users.items() if x["role"] in ("Agent", "Operator")]

    def shift(self, who, away=None):
        """Every open email with its due time and the fairest split among the people who are in. away: try it without them."""
        self._need(who, "mail.read", "shift")
        for u in away or []:
            if u not in self.roles.users:
                raise ValueError(f"unknown person {u}")
        now = self.s.clock() * 1000
        out = core("shift", mails=self._open_mail(), people=self._people(away), world=self.base_world, now=now)
        fixed = [[x["id"], x["due"], x["assign"], x["lead"]] for x in out["items"]]
        out["token"] = hashlib.sha256(json.dumps([fixed, out["people"]]).encode()).hexdigest()[:16]
        return out

    def set_away(self, who, person, away):
        if who != person:
            self._need(who, "shift.manage", f"user:{person}")
        self._need(who, "draft.approve", f"user:{person}")
        if not self.roles.can(person, "draft.approve"):
            raise ValueError("only people who answer mail are on the shift")
        with self.s.tx():
            now = set((self.s.get("state", "away") or {}).get("who", []))
            now = now | {person} if away else now - {person}
            self.s.put("state", "away", {"who": sorted(now)}, status="ok")
            if away:  # what they had open goes back to the pile
                for c in self.s.list("claims", status="held", limit=100000):
                    if c["by"] == person:
                        self.s.put("claims", c["mail"], bare(c), status="free")
            self.audit.record(who, "shift.away" if away else "shift.back", f"user:{person}", {}, role=self._role(who))
        return {"away": sorted(now)}

    def deal_out(self, who, token):
        """The lead hands out the split as shown. Refused when mail came in or somebody left since."""
        self._need(who, "shift.manage", "shift")
        with self.s.tx():
            p = self.shift(who)
            if not hmac.compare_digest(p["token"].encode(), str(token).encode()):
                raise Conflict("the shift changed since you looked; look again")
            for mid, to in p["plan"]["who"].items():
                self.s.put("assigned", mid, {"mail": mid, "to": to, "by": who}, status="set")
            self.audit.record(who, "shift.dealt", "shift", {"mail": len(p["plan"]["who"]), "late": p["plan"]["late"]}, role=self._role(who))
        return {"assigned": p["plan"]["who"], "late": p["plan"]["late"]}

    # ---------- orders: one case per PO ----------
    def cases(self, who):
        self._need(who, "mail.read", "cases")
        mails = []
        for r in self.s.list("mail", limit=100000):
            e = self._email(r["id"])
            mails.append({"id": r["id"], "message_id": r["message_id"], "from": r["from"], "domain": r["domain"], "subject": r["subject"], "text": r["text"],
                          "received": r["received"], "headers": e["headers"], "attachments": e["attachments"], "type": r["type"],
                          "fields": (r.get("reading") or {}).get("fields"), "route": r["route"], "held": r["route"] == "quarantine",
                          "spoof": "possible spoofed sender" in r["issues"], "unconfirmed": bool(e.get("released")) and not e["released"].get("confirmed"), "done": r["_status"] not in ("awaiting", "review", "error", "quarantine", "not_sent")})
        return core("cases", mails=mails, orders=self._orders(), world=self._world())["cases"]

    def case(self, who, cid):
        c = next((x for x in self.cases(who) if x["id"] == cid), None)
        if c is None:
            raise KeyError(cid)
        rows = [self._public(self._mail(m)) for m in c["mails"] + c["strangers"]]
        events = [{"at": r["received"], "what": "mail", "mail": r["id"], "subject": r["subject"], "from": r["from"], "summary": r["summary"], "apart": r["id"] in c["strangers"]} for r in rows]
        for e in self.audit.entries(target=f"order:{c['po']}", limit=1000):
            events.append({"at": iso_z(e["at"]), "what": e["action"], "by": e["actor"], "detail": e["detail"]})
        return dict(c, events=sorted(events, key=lambda x: x["at"]))

    # ---------- settle ----------
    def _settling(self, who, mid, choice):
        """The plan as things are this minute, worked out for one choice, and a token that names everything it rests on."""
        r = self._mail(mid)
        # Questions that only waited for this decision are answered by the same reply.
        asked = [x["id"] for x in self.s.list("mail", status="review", limit=100000) if x.get("waits_on") == mid and not x.get("resolved")]
        if r["route"] != "review" or r.get("resolved") or not r.get("plan"):
            raise Conflict(f"{mid} has nothing to settle")
        out = core("settle", email=self._email(mid), model=r["reading"], choice=choice or {}, world=dict(self._world(), stock=self._stock()), **self._context(mid))
        d, s = out["decision"], out.get("settlement")
        d["includes"] = (d.get("includes") or []) + asked
        if not s:
            raise Conflict(f"{mid} can't be settled any more: " + "; ".join(d["issues"]))
        if s.get("error"):
            raise ValueError(s["error"])
        if r.get("lead"):
            s["approver"], s["why"] = "lead", s["why"] + ["a rule asks for the lead"]
        order = self.s.get("orders", d["plan"]["po"])
        rests = [r["_version"], order and order["_version"], s, [[m, self._mail(m)["_version"]] for m in d["includes"]]]
        token = hashlib.sha256(json.dumps(rests, sort_keys=True).encode()).hexdigest()[:20]
        return r, d, s, order, token

    def settle_preview(self, who, mid, choice=None):
        self._need(who, "mail.read", f"mail:{mid}")
        r, d, s, order, token = self._settling(who, mid, choice)
        return {"mail": mid, "plan": d["plan"], "settlement": s, "includes": d["includes"], "token": token, "version": r["_version"]}

    def settle(self, who, mid, token, choice=None, reply=None):
        """Writes the order, moves the stock, closes the emails it answers and queues the reply, all or nothing."""
        self._need(who, "review.resolve", f"mail:{mid}")
        self._free(who, mid)
        with self.s.tx():
            r, d, s, order, now = self._settling(who, mid, choice)
            if not hmac.compare_digest(now.encode(), str(token).encode()):
                raise Conflict("the order, the stock or the email changed since you looked; look again")
            text, facts, po = s["text"], [s["text"]], d["plan"]["po"]
            if reply and reply.strip() != text:
                why = core("check", text=reply, facts=facts)["reason"]
                if why:
                    raise ValueError(f"the reply {why}")
                text = reply.strip()
            if s["approver"] == "lead" and not self.roles.can(who, "draft.approve_lead"):
                self._deny(who, "draft.approve_lead", f"mail:{mid}", "this order waits for the operations lead: " + ", ".join(s["why"]))
            for m in d["includes"]:
                self._free(who, m)
            self._move_stock(s["stock"], s["promised"])
            if s["row"]:
                old = bare(order) if order else dict((r.get("record") or {}).get("row") or {}, source=r["message_id"])
                self.s.put("orders", po, dict(old, **s["row"]), status=s["row"]["status"])
            back = {"po": po, "order": bare(order) if order else None, "status": order["_status"] if order else None, "wrote": bool(s["row"]),
                    "version": self.s.get("orders", po)["_version"] if s["row"] else None, "stock": s["stock"], "promised": s["promised"], "includes": d["includes"]}
            r["settled"] = {"by": who, "choice": s["choice"], "before": s["before"], "after": s["after"], "undo": back}
            r["draft"] = {"to": r["sender"], "subject": "Re: " + r["subject"], "text": text, "original": s["text"], "facts": facts, "by": "template" if text == s["text"] else "person",
                          "rejected": None, "approver": s["approver"], "state": "awaiting approval", "created_at": self.s.clock(), "warning": None}
            self.audit.record(who, "order.settled", f"order:{po}", {"mail": mid, "choice": s["choice"], "before": s["before"], "after": s["after"], "approver": s["approver"], "why": s["why"]}, role=self._role(who))
            for m in d["includes"]:
                x = self._mail(m)
                x["resolved"] = {"by": who, "outcome": "settled", "note": f"with {mid}", "at": self.s.clock()}
                self._put_mail(x, status="resolved")
                self.audit.record(who, "review.resolved", f"mail:{m}", {"outcome": "settled", "with": mid}, role=self._role(who))
            return dict(self._answer(who, r, "settled"), po=po, settlement=s)

    def _answer(self, who, r, outcome):
        """Closes a review with a reply that leaves after the undo window."""
        r["resolved"] = {"by": who, "outcome": outcome, "note": "", "at": self.s.clock()}
        self._put_mail(r, status="awaiting")
        return self.approve(who, r["id"], expect=self.mail_version(r["id"]))

    def ask(self, who, mid, reply=None, expect=None):
        """Answers with a question when only the customer knows what is missing."""
        self._need(who, "review.resolve", f"mail:{mid}")
        self._free(who, mid)
        with self.s.tx():
            r = self._expect_mail(mid, expect)
            if r["route"] != "review" or r.get("resolved") or not r.get("question"):
                raise Conflict(f"{mid} has no question to ask")
            text = (reply or "").strip() or r["question"]
            why = core("check", text=text, facts=[r["question"]])["reason"] if text != r["question"] else None
            if why:
                raise ValueError(f"the reply {why}")
            r["draft"] = {"to": r["sender"], "subject": "Re: " + r["subject"], "text": text, "original": r["question"], "facts": [r["question"]],
                          "by": "template" if text == r["question"] else "person", "rejected": None, "approver": "agent", "state": "awaiting approval",
                          "created_at": self.s.clock(), "warning": None}
            return self._answer(who, r, "asked")

    def _reopen(self, who, r):
        """Undo of an answer that closed a review: the order, the stock and the emails go back to what they were."""
        s = r.get("settled")
        if s:
            u = s["undo"]
            if u["wrote"]:
                cur = self.s.get("orders", u["po"])
                if cur["_version"] != u["version"]:
                    raise Conflict(f"{u['po']} changed after this; change it again instead of undoing")
                if u["order"]:
                    self.s.put("orders", u["po"], u["order"], status=u["status"])
                else:
                    self.s.delete("orders", u["po"])
            self._move_stock(u["stock"], u["promised"], sign=-1)
            for m in u["includes"]:
                x = self._mail(m)
                x["resolved"] = None
                self._put_mail(x, status="review")
            self.audit.record(who, "order.restored", f"order:{u['po']}", {"mail": r["id"]}, role=self._role(who))
        r.update(resolved=None, settled=None, draft=None)

    # ---------- held mail ----------
    def let_in(self, who, mid, expect=None):
        """The lead lets a held email in. Files that can run code stay out."""
        self._need(who, "quarantine.release", f"mail:{mid}")
        self._free(who, mid)
        with self.s.tx():
            r = self._expect_mail(mid, expect)
            if r["_status"] != "quarantine":
                raise Conflict(f"{mid} is not held")
            if any(x["id"] == "blocked" for x in (r.get("trust") or {}).get("reasons", [])) and self.s.get("blocked", r["domain"]) and self.s.get("blocked", r["domain"])["_status"] == "on":
                raise Conflict(f"{r['domain']} is blocked; unblock it first")
            e = self._email(mid)
            e["attachments"] = [dict(a, dropped=True, text="") for a in e["attachments"]]
            e["released"] = {"by": self.roles.user(who)["name"], "at": iso_z(self.s.clock())}
            self.s.put("emails", mid, e, status="received")
            self._put_mail(r, status="retrying")
            self.jobs.enqueue("mail.process", {"mail": mid}, key=f"mail:released:{mid}:{r['_version']}", max_attempts=self.s.setting("max_attempts"))
            self.audit.record(who, "quarantine.released", f"mail:{mid}", {"why_held": r["flags"], "files_kept_out": [a["name"] for a in e["attachments"]]}, role=self._role(who))
        return {"mail": mid}

    def confirm_sender(self, who, mid, how, spoke_to, expect=None):
        """Somebody spoke to the sender of a let-in email outside email. Who, how and when stay with the email and in the audit log."""
        self._need(who, "review.resolve", f"mail:{mid}")
        self._free(who, mid)
        if how not in CHANNELS:
            raise ValueError(f"how is one of {list(CHANNELS)}: a reply to the email doesn't count")
        spoke_to = " ".join(str(spoke_to or "").split())[:80]
        if not spoke_to:
            raise ValueError("say who you spoke to")
        with self.s.tx():
            r, e = self._expect_mail(mid, expect), self._email(mid)
            if r["_status"] != "review" or not e.get("released"):
                raise Conflict(f"{mid} is not a let-in email waiting for a decision")
            if e["released"].get("confirmed"):
                raise Conflict(f"the sender of {mid} is already confirmed")
            seen = {"by": self.roles.user(who)["name"], "how": how, "spoke_to": spoke_to, "at": iso_z(self.s.clock())}
            e["released"] = dict(e["released"], confirmed=seen)
            self.s.put("emails", mid, e, status="received")
            self._put_mail(r, status="retrying")
            self.jobs.enqueue("mail.process", {"mail": mid}, key=f"mail:confirmed:{mid}:{r['_version']}", max_attempts=self.s.setting("max_attempts"))
            self.audit.record(who, "sender.confirmed", f"mail:{mid}", {"how": how, "spoke_to": spoke_to}, role=self._role(who))
        return {"mail": mid, "confirmed": seen}

    def block_domain(self, who, domain):
        self._need(who, "quarantine.release", f"domain:{domain}")
        domain = str(domain or "").lower().strip()
        if not DOMAIN.match(domain):
            raise ValueError("a domain looks like example.com")
        w = self._world()
        if domain in w["customers"] or domain in w["suppliers"]:
            raise ValueError(f"{domain} is a customer or supplier: blocking it would stop their real mail, not the forgery")
        with self.s.tx():
            self.s.put("blocked", domain, {"domain": domain, "by": who}, status="on")
            self.audit.record(who, "domain.blocked", f"domain:{domain}", {}, role=self._role(who))
        return {"blocked": domain}

    def unblock_domain(self, who, domain):
        self._need(who, "quarantine.release", f"domain:{domain}")
        with self.s.tx():
            b = self.s.get("blocked", domain)
            if b is None or b["_status"] != "on":
                raise KeyError(domain)
            self.s.put("blocked", domain, bare(b), status="off")
            self.audit.record(who, "domain.unblocked", f"domain:{domain}", {}, role=self._role(who))
        return {"unblocked": domain}

    # ---------- rules ----------
    def rules(self):
        return [dict(bare(r), state=r["_status"], version=r["_version"]) for r in self.s.list("rules", limit=1000) if r["_status"] != "removed"]

    def _rule(self, rule):
        """The rule as given, with nothing else in it; raises when it says something a rule can't say."""
        if not isinstance(rule, dict) or not isinstance(rule.get("when", {}), dict) or not isinstance(rule.get("then", {}), dict):
            raise ValueError("a rule is {name, when, then}")
        clean = {"name": str(rule.get("name") or "").strip(), "when": {k: v for k, v in rule.get("when", {}).items() if v not in ("", None)},
                 "then": {k: v for k, v in rule.get("then", {}).items() if v}}
        errors = core("rule_errors", rule=clean, world=self._world())["errors"]
        if errors:
            raise ValueError("a rule needs " + ", ".join(errors))
        return clean

    def rule_test(self, who, rule):
        """Runs a rule over all mail so far, against what was decided then. Writes nothing."""
        self._need(who, "mail.read", "rules")
        kept = []
        for r in self.s.list("mail", limit=100000):
            out = {k: r.get(k) for k in ("route", "type", "items", "amount", "issues", "assign", "first")}
            kept.append({"msg": {k: r[k] for k in ("id", "domain", "subject", "text")}, "out": dict(out, draft={"approver": r["draft"]["approver"]} if r.get("draft") else None)})
        return core("rule_test", rule=self._rule(rule), kept=kept)

    def save_rule(self, who, rule, rid=None, expect=None):
        self._need(who, "rules.edit", f"rule:{rid or 'new'}")
        clean = self._rule(rule)
        with self.s.tx():
            old = self.s.get("rules", rid) if rid else None
            if rid and (old is None or old["_status"] == "removed"):
                raise KeyError(rid)
            if old and expect is not None and int(expect) != old["_version"]:
                raise Conflict(f"rule {rid} changed since you opened it")
            if old and old["_status"] == "live" and not self.roles.can(who, "rules.publish"):
                self._deny(who, "rules.publish", f"rule:{rid}", "a live rule is changed by the operations lead")
            rid = rid or f"R-{len(self.s.list('rules', limit=100000)) + 1}"
            n = (old["n"] if old else 0) + 1
            state = old["_status"] if old else "off"
            self.s.put("rules", rid, dict(clean, id=rid, n=n, by=who), status=state)
            self.s.put("rule_versions", f"{rid}:{n}", dict(clean, id=rid, n=n, by=who, at=self.s.clock()), status="kept")
            self.audit.record(who, "rule.saved", f"rule:{rid}", dict(clean, n=n), role=self._role(who))
        return {"id": rid, "n": n, "state": state}

    def rule_state(self, who, rid, state):
        """off, trial (noted on new mail, changes nothing), live, removed."""
        if state not in ("off", "trial", "live", "removed"):
            raise ValueError("a rule is off, trial or live")
        self._need(who, "rules.publish" if state == "live" else "rules.edit", f"rule:{rid}")
        with self.s.tx():
            r = self.s.get("rules", rid)
            if r is None or r["_status"] == "removed":
                raise KeyError(rid)
            if r["_status"] == "live" and state != "live" and not self.roles.can(who, "rules.publish"):
                self._deny(who, "rules.publish", f"rule:{rid}", "a live rule is switched off by the operations lead")
            self.s.put("rules", rid, bare(r), status=state)
            self.audit.record(who, "rule." + state, f"rule:{rid}", {"from": r["_status"]}, role=self._role(who))
        return {"id": rid, "state": state}

    def rule_versions(self, who, rid):
        self._need(who, "mail.read", f"rule:{rid}")
        return [bare(v) for v in self.s.list("rule_versions", limit=100000) if v["id"] == rid]
