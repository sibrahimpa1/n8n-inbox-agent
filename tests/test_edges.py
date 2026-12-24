"""Mail that doesn't look the way it should: names that hide the address, model answers in the wrong shape, products
listed twice, dates that can't be, and decisions whose reason is gone. Each test stands for a problem this code once had."""
import pytest

from harness.inbox import core, load, ts
from harness.platform.store import Conflict, Store
from harness.service import Service

from .test_page import in_page

WORLD = load("world.json")
HANA = "Hana Petrov <orders@brightsmile-dental.example>"


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env():
    c = Clock(ts("2026-11-25T09:00:00Z"))
    return c, Service(Store(clock=c))


def send(svc, mid, fields=None, kind="purchase_order", sender=HANA, reply="", **more):
    svc.adapters["claude"].answers[mid] = {"type": kind, "confidence": 0.95, "summary": "", "reply": reply, "fields": fields or {}}
    svc.receive("n8n", {"id": mid, "message_id": f"<{mid}@mail.example>", "from": sender, "subject": f"Mail {mid}", "text": f"Text of {mid}", **more})
    svc.jobs.run_due()
    return svc.s.get("mail", mid)


def lines(*pairs, **price):
    return [dict({"sku": sku, "qty": qty}, **price) for sku, qty in pairs]


def decide(fields, kind="purchase_order", sender=HANA, reply="", received="2026-11-25T09:00:00Z"):
    return core("decide", email={"id": "X", "message_id": "<x>", "from": sender, "subject": "s", "text": "t", "received": received}, world=WORLD,
                model={"type": kind, "confidence": 0.95, "summary": "", "reply": reply, "fields": fields}, orders=WORLD["orders_sheet"])["decision"]


# ---------- who wrote it ----------
@pytest.mark.parametrize("sender", ['"x <orders@brightsmile-dental.example>" <me@evil.example>', "<orders@brightsmile-dental.example> <me@evil.example>",
                                    "x <me@brightsmile-dental.example@evil.example>"])
def test_an_address_in_the_name_does_not_make_a_customer(env, sender):
    _, svc = env
    r = send(svc, "S-1", {"po_number": "PO-2026-3001", "lines": lines(("MSK-L2-50", 2))}, sender=sender)
    assert r["domain"] == "evil.example" and r["route"] == "review"
    assert not svc.s.get("orders", "PO-2026-3001")


@pytest.mark.parametrize("domain", ["brightsmile-dental.com", "brightsmile-dental.example.login.example"])
def test_a_customers_name_under_another_ending_is_a_lookalike(domain):
    msg = core("screen", email={"id": "X", "message_id": "<x>", "from": f"Hana <orders@{domain}>", "subject": "s", "text": "t"}, world=WORLD)
    assert msg["screen"]["flag"] == "lookalike"


@pytest.mark.parametrize("sender,hello", [("Petrov, Hana <orders@brightsmile-dental.example>", "Hi Hana,"), ('"Hana Petrov" <orders@brightsmile-dental.example>', "Hi Hana,"),
                                          ("orders@brightsmile-dental.example", "Hello,")])
def test_the_greeting_uses_a_first_name_or_none(sender, hello):
    assert decide({"issue": "question"}, "support", sender)["draft"]["text"].startswith(hello + " ")


# ---------- what the model is shown and what it says ----------
@pytest.mark.parametrize("text", ["4111 1111 1111 1111 12/27", "4111\u00a01111\u00a01111\u00a01111", "4111.1111.1111.1111", "4111 1111 1111 1111 123",
                                  "de89 3704 0044 0532 0130 00", "DE89-3704-0044-0532-0130-00", "at61 1904 3002 3457 3201 from bank"])
def test_card_and_account_numbers_go_however_they_are_written(text):
    out = core("clean", email={"subject": "", "text": text})["email"]
    assert "removed]" in out["text"] and "1111" not in out["text"] and "0532" not in out["text"] and "3457" not in out["text"]


def test_ordinary_numbers_stay():
    text = "PO-2026-1201, tracking 1234567890123, call 030 2291 4410"
    assert core("clean", email={"subject": "", "text": text})["email"]["text"] == text


@pytest.mark.parametrize("reply", ["Hi Hana, we'll take twenty percent off.", "Hi Hana, the next box is free of charge.", "Hi Hana, we'll refund you in full.", "Hi Hana, it will be there tomorrow.",
                                   "Hi Hana, your boxes are delivered by Friday.", "Hi Hana, see https://pay.example/now", "Hi Hana, we expect it on 28 December."])
def test_promises_in_words_never_reach_a_draft(reply):
    d = decide({"po_number": "PO-2026-3001", "requested_date": "2026-11-28", "lines": lines(("MSK-L2-50", 28))}, reply=reply)["draft"]
    assert d["by"] == "template" and d["rejected"]


@pytest.mark.parametrize("fields", [{"lines": "3 boxes of masks"}, {"lines": [None]}, {"lines": lines(("MSK-L2-50", 3)), "total": "33,60"}, {"lines": lines(("MSK-L2-50", 3)), "ship_to": {"street": 1}},
                                    {"lines": lines(("MSK-L2-50", 3), unit_price=-11.2)}])
def test_an_answer_in_the_wrong_shape_waits_for_a_person(env, fields):
    _, svc = env
    r = send(svc, "S-2", dict(fields, po_number="PO-2026-3002"))
    assert r["route"] == "review" and r["issues"]


def test_a_total_written_as_text_is_still_a_number():
    d = decide({"po_number": "PO-2026-3003", "total": "33.60", "lines": lines(("MSK-L2-50", 3))})
    assert d["route"] == "orders" and d["record"]["row"]["total"] == 33.6


@pytest.mark.parametrize("day", ["2026-02-31", "2026-11-24", "soon"])
def test_an_impossible_delivery_date_is_asked_about_and_not_logged(day):
    d = decide({"po_number": "PO-2026-3004", "requested_date": day, "lines": lines(("MSK-L2-50", 3))})
    assert d["route"] == "review" and day in "".join(d["issues"]) and d["record"]["row"]["requested"] == ""


@pytest.mark.parametrize("kind", ["order_status", "order_change"])
def test_the_question_never_says_undefined(kind):
    q = decide({"lines": lines(("MSK-L2-50", 3))} if kind == "order_change" else {}, kind)["question"]
    assert "undefined" not in q and "null" not in q and "which order" in q


# ---------- one product on two lines ----------
def test_two_lines_of_one_product_count_together_against_stock(env):
    _, svc = env
    r = send(svc, "S-3", {"po_number": "PO-2026-3005", "lines": lines(("CMP-A2-4G", 20), ("CMP-A2-4G", 20))})  # 26 on the shelf
    assert r["route"] == "review" and "14 units" in r["issues"][0]
    s = svc.settle_preview("tom", "S-3")["settlement"]
    assert sum(x["qty"] for x in s["lines"]) == 40 and s["after"] == 1116


def test_two_lines_that_disagree_wait_for_a_person():
    d = decide({"po_number": "PO-2026-1196", "lines": lines(("MSK-L2-50", 20), ("MSK-L2-50", 5))}, "order_change")
    assert any("listed twice" in i for i in d["issues"]) and not d.get("plan")


# ---------- the reason it waited is gone ----------
def test_an_order_can_be_settled_after_its_customer_was_added(env):
    _, svc = env
    for i in ("N-1", "N-2", "N-3"):
        send(svc, i, {"po_number": "PO-2026-400" + i[-1], "lines": lines(("MSK-L2-50", 2))}, sender="Ann Weiss <ann@new-practice.example>")
    for i in ("N-1", "N-2"):
        svc.resolve("tom", i, "accepted", expect=svc.mail_version(i))
    svc.apply_suggestion("tom", "add-customer:new-practice.example")
    p = svc.settle_preview("mia", "N-3")
    assert p["settlement"]["approver"] == "agent"
    svc.settle("mia", "N-3", p["token"])
    assert svc.s.get("orders", "PO-2026-4003")["total"] == 22.4


def test_an_order_can_be_settled_after_the_stock_came_in(env):
    _, svc = env
    send(svc, "S-4", {"po_number": "PO-2026-3006", "lines": lines(("CMP-A2-4G", 30))})
    row = svc.s.get("stock", "CMP-A2-4G")
    svc.s.put("stock", "CMP-A2-4G", {"sku": "CMP-A2-4G", "free": 60, "promised": 0, "incoming": row["incoming"]}, status="ok")
    p = svc.settle_preview("tom", "S-4")
    assert p["settlement"]["late"] == [] and len(p["settlement"]["parcels"]) == 1


def test_the_page_settles_an_order_after_its_customer_was_added():
    js = """(() => { K.S.as = 'tom'; const m = K.mails().filter(m => m.domain === 'lindenhof-dental.example' && m.status === 'review')[0];
      K.addCustomer({domain: m.domain, name: 'Lindenhof Dental'}); const p = K.settling(m.id); return p && p.s.approver; })()"""
    assert in_page(js) == "agent"


# ---------- failed and misdated mail ----------
def test_a_failed_email_can_be_read_and_is_not_done_twice(env):
    c, svc = env
    svc.adapters["claude"].answers["F-1"] = {"error": "HTTP 529"}
    svc.receive("n8n", {"id": "F-1", "message_id": "<f1>", "from": HANA, "subject": "Order", "text": "Please send two boxes of masks"})
    for _ in range(6):
        svc.jobs.run_due()
        c.t += 3600
    r = svc.s.get("mail", "F-1")
    assert (r["_status"], r["text"], r["domain"]) == ("error", "Please send two boxes of masks", "brightsmile-dental.example")
    dead = svc.jobs.list("dead")[0]["id"]
    svc.resolve("tom", "F-1", "handled", "logged by hand", expect=r["_version"])
    svc.adapters["claude"].answers["F-1"] = {"type": "purchase_order", "confidence": 0.95, "summary": "", "reply": "", "fields": {"po_number": "PO-2026-3007", "lines": lines(("MSK-L2-50", 2))}}
    with pytest.raises(Conflict):
        svc.error_action("tom", dead, "retry")
    svc.jobs.run_due()
    assert svc.s.get("mail", "F-1")["_status"] == "resolved" and not svc.s.get("orders", "PO-2026-3007")


@pytest.mark.parametrize("sent", ["2099-01-01T00:00:00Z", "1970-01-01T00:00:00Z"])
def test_a_wrong_clock_cannot_push_mail_out_of_sight(env, sent):
    _, svc = env
    send(svc, "R-1", {"issue": "damaged"}, "support", received=sent)
    assert [x["left"] for x in svc.shift("mia")["items"]] == [150]
    assert svc.complaint_clusters()[0]["count"] == 1


# ---------- the page ----------
def test_a_new_rule_never_takes_the_number_of_another():
    js = """(() => { K.S.as = 'tom'; K.dropRule(K.S.rules[0].id); K.saveRule({name: 'New', when: {type: 'support'}, then: {first: true}}, 'off');
      const ids = K.S.rules.map(r => r.id); return new Set(ids).size === ids.length; })()"""
    assert in_page(js) is True


def test_undo_leaves_an_email_somebody_took_meanwhile():
    js = "(() => { K.discard('W-06'); K.take('W-12'); K.undo(); return [K.S.mail['W-06'].status, K.holder(K.S.mail['W-12'])]; })()"
    assert in_page(js) == ["awaiting", "mia"]
