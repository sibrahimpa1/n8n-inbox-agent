"""A delivery to us that moves to another day: the orders that wait for it get their new day, and each customer a reply
about it, in one step that can be taken back while the replies wait. The arithmetic is in src/deliveries.js."""
import hashlib
import hmac
import json

from .desk import bare
from .inbox import core, iso_z
from .platform.store import Conflict


class Deliveries:
    """Mixed into Service, next to Desk."""

    def _deliveries_init(self):
        @self.jobs.handler("notice.send")
        def send(p, job):
            return self._send_notice(p["move"], p["po"])

    def deliveries(self, who):
        """Every delivery on its way, with the orders and the undecided emails that count on it."""
        self._need(who, "mail.read", "deliveries")
        out = core("deliveries", stock=self._stock(), orders=self._orders(), world=self.base_world)["deliveries"]
        for d in out:
            d["undecided"] = self._undecided(d["sku"], d["eta"])
        return out

    def _undecided(self, sku, eta):
        return [r["id"] for r in self.s.list("mail", status="review", limit=100000) if any(x["sku"] == sku and x["eta"] == eta for x in (r.get("plan") or {}).get("lines", []))]

    def _again(self, ids):
        """Emails still waiting for a decision are worked out against the new day, so nobody settles on the old one."""
        for i in ids:
            r = self.s.get("mail", i)
            if r and r["_status"] == "review" and r.get("reading"):
                d = self._decide(self._email(i), r["reading"])["decision"]
                if d.get("plan"):
                    r.update(plan=d["plan"], issues=d["issues"])
                    self._put_mail(r)

    def _moving(self, sku, day, to):
        """The move as things are this minute, and a token that names everything it rests on."""
        rows = {o["po"]: o for o in self.s.list("orders", limit=100000)}
        wrote = {r["message_id"]: r["from"] for r in self.s.list("mail", limit=100000)}
        writers = {po: wrote[o["source"]] for po, o in rows.items() if o.get("source") in wrote}
        m = core("move_delivery", move={"sku": sku, "from": day, "to": to}, stock=self._stock(), orders=[bare(o) for o in rows.values()], world=self.base_world,
                 today=iso_z(self.s.clock())[:10], writers=writers)
        if m.get("missing"):
            raise KeyError(sku)
        if m.get("bad"):
            raise ValueError(m["bad"])
        m["undecided"] = self._undecided(sku, day)
        rests = [m, self.s.get("stock", sku)["_version"], [[c["po"], rows[c["po"]]["_version"]] for c in m["changes"]]]
        return m, hashlib.sha256(json.dumps(rests, sort_keys=True).encode()).hexdigest()[:20]

    def move_preview(self, who, sku, day, to):
        self._need(who, "mail.read", f"delivery:{sku}")
        m, token = self._moving(sku, day, to)
        return dict(m, token=token)

    def move_delivery(self, who, sku, day, to, token):
        """Writes the new day to the stock and to every order that waits, and queues one reply per order."""
        self._need(who, "review.resolve", f"delivery:{sku}")
        with self.s.tx():
            m, now = self._moving(sku, day, to)
            if not hmac.compare_digest(now.encode(), str(token).encode()):
                raise Conflict("the stock or an order changed since you looked; look again")
            mid, undo = f"D-{len(self.s.list('moves', limit=100000)) + 1}", int(self.s.setting("undo_seconds"))
            was, st = {}, self.s.get("stock", sku)
            for po, later in m["later"].items():
                o = self.s.get("orders", po)
                version = self.s.put("orders", po, dict(bare(o), later=later), status=o["_status"])
                was[po] = {"later": o.get("later", ""), "version": version}
            self.s.put("stock", sku, dict(bare(st), incoming=m["incoming"]), status=st["_status"])
            self._again(m["undecided"])
            notices = {}
            for c in m["changes"]:
                self.audit.record(who, "order.moved", f"order:{c['po']}", {"product": c["name"], "qty": c["qty"], "was": c["was"], "now": c["now"], "told": bool(c["to"])}, role=self._role(who))
                if c["to"]:
                    n = notices.setdefault(c["po"], {"to": c["to"], "text": c["text"], "state": "waiting"})
                    if n["text"] != c["text"]:  # an order waiting for two deliveries of the product gets one email about both
                        n["text"] += "\n\n" + c["text"]
            for po, n in notices.items():
                n["job"] = self.jobs.enqueue("notice.send", {"move": mid, "po": po}, key=f"notice:{mid}:{po}", delay=undo)["id"]
            until = self.s.clock() + undo
            self.s.put("moves", mid, {"id": mid, "by": who, "sku": sku, "from": day, "to": to, "was": was, "undecided": m["undecided"], "incoming": [st["incoming"], m["incoming"]], "notices": notices, "undo_until": until}, status="done")
            self.audit.record(who, "delivery.moved", f"stock:{sku}", {"from": day, "to": to, "orders": len(was), "replies": len(notices)}, role=self._role(who))
        return {"move": mid, "orders": sorted(was), "replies": len(notices), "undo_until": until}

    def undo_move(self, who, mid):
        """All of it or nothing: once one reply is on its way out, the new day stands."""
        self._need(who, "review.resolve", f"move:{mid}")
        with self.s.tx():
            m = self.s.get("moves", mid)
            if m is None:
                raise KeyError(mid)
            if m["_status"] != "done" or self.s.clock() > m["undo_until"]:
                raise Conflict("this can't be taken back any more; move the delivery again")
            for n in m["notices"].values():
                if not self.jobs.cancel(n["job"], who):
                    raise Conflict("a reply is already on its way out; move the delivery again")
                n["state"] = "taken back"
            st = self.s.get("stock", m["sku"])
            if st["incoming"] != m["incoming"][1]:
                raise Conflict("the delivery was moved again after this")
            for po, w in m["was"].items():
                o = self.s.get("orders", po)
                if o is None or o["_version"] != w["version"]:
                    raise Conflict(f"{po} changed after this; move the delivery again")
                self.s.put("orders", po, dict(bare(o), later=w["later"]), status=o["_status"])
                self.audit.record(who, "order.moved_back", f"order:{po}", {}, role=self._role(who))
            self.s.put("stock", m["sku"], dict(bare(st), incoming=m["incoming"][0]), status=st["_status"])
            self._again(m["undecided"])
            self.s.put("moves", mid, bare(m), status="undone")
            self.audit.record(who, "delivery.moved_back", f"stock:{m['sku']}", {"from": m["to"], "to": m["from"]}, role=self._role(who))
        return {"move": mid}

    def _send_notice(self, mid, po):
        n = self.s.get("moves", mid)["notices"][po]
        ref = self.adapters["gmail"].call("draft.create", key=f"{mid}:{po}:notice", to=n["to"])["ref"]
        self.adapters["gmail"].call("draft.send", key=f"{mid}:{po}:send", draft=ref)
        return self._notice(mid, po, "sent")

    def _notice(self, mid, po, state):
        with self.s.tx():  # read inside: two replies of one move may finish at the same moment
            m = self.s.get("moves", mid)
            if m["notices"][po]["state"] != state:
                m["notices"][po]["state"] = state
                self.s.put("moves", mid, bare(m), status=m["_status"])
                self.audit.record("system", "notice." + state.replace(" ", "_"), f"order:{po}", {"move": mid}, role="Service")
        return {state: po}

    def _notice_dead(self, job):
        p = job["payload"]
        self._notice(p["move"], p["po"], "not sent")
        self._alert(f"notice:{p['move']}:{p['po']}:{job['id']}", self.s.setting("service_channel"), f"The new delivery day for {p['po']} could not be sent to the customer.")
