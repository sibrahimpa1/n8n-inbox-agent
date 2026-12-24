"""Settling orders, held mail, the shift and rules: what people do with the mail that waits for them."""
import json
import threading

import pytest

from harness.inbox import core, iso_z, load, ts
from harness.platform.auth import Forbidden
from harness.platform.store import Conflict, Store
from harness.replay import replay, summary
from harness.service import Service, demo_wednesday

WORLD = load("world.json")
CUSTOMER = WORLD["customers"]["brightsmile-dental.example"]
OURS = WORLD["auth_server"]


@pytest.fixture(scope="module")
def wednesday():
    return demo_wednesday()


@pytest.fixture
def svc(wednesday):
    """The same morning for every test, each on its own copy of the database."""
    s = Store()
    wednesday.s.db.backup(s.db)
    s.clock = lambda: s.now
    s.now = wednesday.s.clock()
    out = Service(s)
    out.roles.users = dict(out.roles.users)
    return out


def mail(**kw):
    e = {"id": "T-1", "message_id": "<t1@x>", "from": "Hana Petrov <orders@brightsmile-dental.example>", "subject": "s", "received": "2026-11-25T08:00:00Z",
         "headers": {}, "text": "t", "attachments": []}
    e.update(kw)
    return e


def model(type_, **fields):
    return {"type": type_, "confidence": 0.95, "summary": "", "fields": fields, "reply": None}


def settle(order=None, choice=None, world=None, orders=None, e=None, requests=None, **fields):
    w = json.loads(json.dumps(WORLD))
    w["rules"] = []
    w["stock"]["GLV-NIT-M"] = {"free": 12, "promised": 0, "incoming": [{"qty": 20, "eta": "2026-12-02"}, {"qty": 50, "eta": "2026-12-09"}]}
    w.update(world or {})
    o = {"po": "PO-2026-1300", "customer": CUSTOMER["name"], "status": "New", "items": "GLV-NIT-M x10 @14.00", "ship_to": "14 Main Street", "requested": "", "source": "<a>"}
    o.update(order or {})
    return core("settle", email=e or mail(), model=model("order_change", po_number="PO-2026-1300", **fields), orders=[o] if orders is None else orders, world=w, choice=choice or {}, requests=requests or [])


# ---------- the arithmetic ----------
def test_more_units_keep_the_agreed_price_and_pay_todays_for_the_rest():
    s = settle(lines=[{"sku": "GLV-NIT-M", "qty": 15}])["settlement"]
    assert s["row"]["items"] == "GLV-NIT-M x10 @14.00; GLV-NIT-M x5 @14.50"
    assert (s["before"], s["after"], s["stock"], s["promised"]) == (140, 212.5, {"GLV-NIT-M": -5}, {})


def test_a_shortage_can_be_split_waited_for_or_trimmed():
    out = settle(lines=[{"sku": "GLV-NIT-M", "qty": 30}])
    assert out["decision"]["plan"]["choices"]["stock"] == ["split", "wait", "trim"]
    by = {c: settle(lines=[{"sku": "GLV-NIT-M", "qty": 30}], choice={"stock": c})["settlement"] for c in ("split", "wait", "trim")}
    assert [(p["on"], p["lines"][0]["qty"]) for p in by["split"]["parcels"]] == [(None, 22), ("2026-12-02", 8)]
    assert [(p["on"], p["lines"][0]["qty"]) for p in by["wait"]["parcels"]] == [("2026-12-02", 30)]
    assert by["trim"]["row"]["items"] == "GLV-NIT-M x10 @14.00; GLV-NIT-M x12 @14.50"
    assert (by["split"]["promised"], by["trim"]["promised"]) == ({"GLV-NIT-M": 8}, {})
    assert "2 December" in by["split"]["text"] and "left them out" in by["trim"]["text"]


def test_promised_units_push_the_next_order_to_a_later_delivery():
    stock = dict(WORLD["stock"], **{"GLV-NIT-M": {"free": 0, "promised": 15, "incoming": [{"qty": 20, "eta": "2026-12-02"}, {"qty": 50, "eta": "2026-12-09"}]}})
    s = settle(lines=[{"sku": "GLV-NIT-M", "qty": 18}], world={"stock": stock})["decision"]["plan"]["lines"][0]
    assert (s["short"], s["eta"]) == (8, "2026-12-09")


def test_an_order_that_was_waiting_only_gives_back_what_it_held():
    order = {"items": "GLV-NIT-M x20 @14.50", "later": "GLV-NIT-M x8 @2026-12-02"}
    s = settle(order=order, cancel=True)["settlement"]
    assert (s["stock"], s["promised"], s["row"]["status"]) == ({"GLV-NIT-M": 12}, {"GLV-NIT-M": -8}, "Cancelled")


def test_no_delivery_planned_leaves_only_what_is_there():
    p = settle(lines=[{"sku": "MSK-L2-50", "qty": 900}])["decision"]["plan"]
    assert p["choices"]["stock"] == ["trim"] and "no delivery planned" in p["conflicts"][0]["text"]


def test_a_lower_price_or_a_new_address_or_an_order_in_picking_needs_the_lead():
    lines = [{"sku": "GLV-NIT-M", "qty": 12, "unit_price": 13.0}]
    assert settle(lines=lines)["settlement"]["approver"] == "agent"
    low = settle(lines=lines, choice={"price": "stated"})["settlement"]
    assert (low["approver"], low["why"], low["given_away"]) == ("lead", ["below the price list"], 3)
    assert settle(ship_to="Unit 9")["settlement"]["why"] == ["new delivery address"]
    assert settle(order={"status": "Picking"}, lines=[{"sku": "GLV-NIT-M", "qty": 9}])["settlement"]["why"] == ["already being picked"]


@pytest.mark.parametrize("status", ["Shipped", "Delivered"])
def test_an_order_that_left_is_not_changed(status):
    out = settle(order={"status": status}, lines=[{"sku": "GLV-NIT-M", "qty": 30}])
    assert out["decision"]["plan"]["choices"] == {} and out["settlement"]["row"] is None and out["settlement"]["stock"] == {}
    assert "can't change it" in out["settlement"]["text"]


def test_an_unknown_choice_is_refused():
    assert "stock is one of" in settle(lines=[{"sku": "GLV-NIT-M", "qty": 30}], choice={"stock": "free"})["settlement"]["error"]


def test_a_later_email_wins_only_where_it_speaks():
    early = {"po": "PO-2026-1300", "mail": "T-0", "at": "2026-11-25T07:00:00Z", "lines": [{"sku": "GLV-NIT-M", "qty": 30}, {"sku": "SAL-EJ-100", "qty": 5}], "ship_to": None, "requested_date": "2026-12-20", "cancel": False}
    d = settle(lines=[{"sku": "GLV-NIT-M", "qty": 12}], requests=[early])["decision"]
    assert d["includes"] == ["T-0"] and d["plan"]["requested"] == "2026-12-20"
    assert {x["sku"]: x["to"] for x in d["plan"]["lines"]} == {"GLV-NIT-M": 12, "SAL-EJ-100": 5}


def test_nobody_changes_somebody_elses_order():
    out = settle(order={"customer": "Oakridge Orthodontics"}, lines=[{"sku": "GLV-NIT-M", "qty": 12}])
    assert "belongs to another customer" in " ".join(out["decision"]["issues"]) and "settlement" not in out


# ---------- settling in the shared database ----------
def test_settle_writes_order_stock_both_emails_and_the_reply(svc):
    p = svc.settle_preview("mia", "W-12")
    assert p["includes"] == ["W-01"]
    before = svc._stock()["GLV-NIT-M"]
    svc.settle("mia", "W-12", p["token"])
    o = svc.s.get("orders", "PO-2026-1201")
    assert "GLV-NIT-M x25" in o["items"] and o["later"] == "GLV-NIT-M x15 @2026-12-02"
    assert svc._stock()["GLV-NIT-M"]["promised"] == before["promised"] + 15
    assert svc._mail("W-01")["resolved"]["outcome"] == "settled" and svc._mail("W-12")["draft"]["state"] == "approved"
    svc.s.now += 31
    svc.jobs.run_due()
    assert svc._mail("W-12")["draft"]["state"] == "sent"
    assert [c for c in svc.adapters["sheets"].calls if c.get("po") == "PO-2026-1201"]
    with pytest.raises(Conflict):
        svc.undo("mia", "W-12")


def test_undo_puts_everything_back(svc):
    pick = lambda: (json.dumps(svc._orders(), sort_keys=True), svc._stock(), svc._mail("W-01")["_status"], svc._mail("W-12")["_status"], svc._mail("W-12")["draft"])  # noqa: E731
    was = pick()
    svc.settle("mia", "W-12", svc.settle_preview("mia", "W-12")["token"])
    assert pick() != was
    svc.undo("mia", "W-12")
    assert pick() == was
    svc.settle("mia", "W-12", svc.settle_preview("mia", "W-12")["token"])  # and it can be settled again


def test_undo_of_a_new_order_removes_its_row(svc):
    svc.settle("mia", "E-02", svc.settle_preview("mia", "E-02")["token"])
    assert svc.s.get("orders", "PO-2026-1202")["customer"] == "Oakridge Orthodontics"
    assert svc._mail("W-09")["resolved"]["note"] == "with E-02"  # it only asked what became of that order
    svc.undo("mia", "E-02")
    assert svc.s.get("orders", "PO-2026-1202") is None and svc._mail("W-09")["_status"] == "review"


def test_a_token_is_worth_nothing_once_the_order_or_the_stock_moved(svc):
    token = svc.settle_preview("mia", "W-12")["token"]
    svc._move_stock({"SAL-EJ-100": -1}, {})  # not part of what this order needs
    svc._move_stock({}, {"GLV-NIT-M": 190})
    with pytest.raises(Conflict, match="look again"):
        svc.settle("mia", "W-12", token)
    with pytest.raises(Conflict):
        svc.settle("mia", "W-12", "")


def test_only_the_lead_settles_what_needs_the_lead(svc):
    token = svc.settle_preview("mia", "W-03")["token"]
    with pytest.raises(Forbidden, match="new delivery address"):
        svc.settle("mia", "W-03", token)
    assert svc.s.get("orders", "PO-2026-1205")["ship_to"] != "5 Mill Street"
    svc.settle("tom", "W-03", svc.settle_preview("tom", "W-03")["token"])
    assert svc.s.get("orders", "PO-2026-1205")["ship_to"] == "5 Mill Street"


def test_an_edited_settlement_reply_is_checked(svc):
    p = svc.settle_preview("mia", "W-12")
    for bad in ("We'll give you a 10% discount.", "Your new total is EUR 99.00."):
        with pytest.raises(ValueError):
            svc.settle("mia", "W-12", p["token"], reply=bad)
    svc.settle("mia", "W-12", p["token"], reply=p["settlement"]["text"] + " Thank you, Mia")
    assert svc._mail("W-12")["draft"]["by"] == "person"


def test_a_question_closes_the_review_and_undo_reopens_it(svc):
    svc.ask("mia", "W-07", expect=svc.mail_version("W-07"))
    assert svc._mail("W-07")["resolved"]["outcome"] == "asked"
    svc.undo("mia", "W-07")
    m = svc._mail("W-07")
    assert (m["_status"], m["resolved"], m["draft"]) == ("review", None, None)


def test_two_orders_cannot_take_the_same_last_units(svc):
    assert svc._reserve("X-1", [{"sku": "IMP-ALG-500", "qty": svc._stock()["IMP-ALG-500"]["free"]}])
    assert svc._reserve("X-1", [{"sku": "IMP-ALG-500", "qty": 18}])  # the same email again: once
    assert not svc._reserve("X-2", [{"sku": "IMP-ALG-500", "qty": 1}])
    assert svc._stock()["IMP-ALG-500"]["free"] == 0
    assert svc._stock("X-1")["IMP-ALG-500"]["free"] > 0  # a retry of the first one still sees its own units


# ---------- cases ----------
def test_a_case_follows_replies_and_tracking_numbers_and_keeps_forgeries_apart(svc):
    by = {c["id"]: c for c in svc.cases("mia")}
    assert by["PO-2026-1201"]["mails"] == ["E-01", "E-04", "W-01", "W-12"] and by["PO-2026-1201"]["strangers"] == ["W-04"]
    assert "W-08" in by["PO-2026-1190"]["mails"]  # only a tracking number in it
    assert by["T-E-07"]["mails"] == ["E-07", "W-07"]
    svc.settle("mia", "W-12", svc.settle_preview("mia", "W-12")["token"])
    c = svc.case("mia", "PO-2026-1201")
    assert "order.settled" in [e["what"] for e in c["events"]] and c["open"] == ["W-04"]


def test_threads_that_point_at_each_other_end(tmp_path):
    a = {"id": "a", "message_id": "<a>", "from": "x", "domain": "d.example", "subject": "s", "text": "", "received": "2026-11-25T08:00:00Z", "headers": {"In-Reply-To": "<b>"}, "attachments": [], "route": "support", "done": False}
    b = dict(a, id="b", message_id="<b>", headers={"References": "<a>"})
    assert core("cases", mails=[a, b], orders=[], world=WORLD)["cases"] is not None


# ---------- who sent it ----------
def trust(**kw):
    out = core("screen", email=mail(**kw), seen=[], world=WORLD)["screen"]
    return out["action"], [r["id"] for r in out["trust"]["reasons"]]


def auth(server=OURS, spf="pass", dkim="pass", dmarc="pass"):
    return f"{server}; spf={spf} smtp.mailfrom=x; dkim={dkim} header.d=x; dmarc={dmarc} header.from=x"


def test_a_customers_domain_that_fails_dmarc_is_held_and_never_read(svc):
    assert trust(headers={"Authentication-Results": auth(dmarc="fail")}) == ("quarantine", ["auth"])
    assert svc._mail("W-04")["route"] == "quarantine" and svc._mail("W-04").get("reading") is None


def test_a_result_the_sender_wrote_itself_does_not_count():
    forged = [auth("mx.evil.example"), auth(dmarc="fail")]
    assert trust(headers={"authentication-results": forged})[0] == "quarantine"
    assert trust(headers={"Authentication-Results": [auth(dmarc="fail"), auth()]})[0] == "quarantine"  # ours is on top
    assert trust(headers={"Authentication-Results": auth(OURS + ".evil.example", dmarc="fail")}) == ("continue", [])


def test_unproven_and_misleading_senders_go_to_a_person():
    assert trust(headers={"Authentication-Results": auth(spf="none", dkim="none", dmarc="none")}) == ("continue", ["auth"])
    assert trust(headers={"Reply-To": "Hana <hana@mailbox.example>"}) == ("continue", ["reply_to"])
    assert trust(headers={"Reply-To": "hana@office.brightsmile-dental.example"}) == ("continue", [])
    assert trust(**{"from": '"orders@brightsmile-dental.example" <x@mailbox.example>'}) == ("continue", ["name"])


@pytest.mark.parametrize("name,type_,held", [
    ("order.pdf", "application/pdf", False), ("order.pdf.exe", "", True), ("order.pdf", "application/x-msdownload", True), ("sheet.xlsm", "", True),
    ("scan.zip", "application/zip", True), ("page.html", "text/html", True), ("order.v2.pdf", "application/pdf", False), ("order.xlsx", "", False)])
def test_files_are_judged_by_name_and_type(name, type_, held):
    assert (trust(attachments=[{"name": name, "type": type_, "text": ""}])[0] == "quarantine") == held


def test_the_workflow_quarantines_before_the_model():
    r = replay(emails=load("wednesday.json")["emails"], answers=load("wednesday.json")["answers"])
    s = summary(r)
    assert [m for m, _ in s["quarantined"]] == ["W-04", "W-05", "W-10"]
    read = {i for _, i, _ in r.world.calls}
    assert not read & {e["message_id"] for e in load("wednesday.json")["emails"] if e["id"] in ("W-04", "W-05", "W-10")}
    assert len(r.world.sheets["Quarantine"]) == 3


def test_a_pdf_without_text_goes_to_a_person():
    m = model("purchase_order", po_number="PO-2026-1301", lines=[{"sku": "GLV-NIT-L", "qty": 1, "unit_price": 14.5}])
    e = mail(attachments=[{"name": "scan.pdf", "type": "application/pdf", "text": " "}])
    d = core("decide", email=e, model=m, orders=[], world=WORLD)["decision"]
    assert d["route"] == "review" and "scan.pdf could not be read" in d["issues"] and "send it again" in d["question"]


def test_only_the_lead_lets_held_mail_in_and_its_files_stay_out(svc):
    with pytest.raises(Forbidden):
        svc.let_in("mia", "W-10")
    svc.let_in("tom", "W-10")
    svc.jobs.run_due()
    m = svc._mail("W-10")
    assert m["route"] == "review" and "let in by Tom Haller" in m["flags"] and svc.s.get("orders", "PO-2026-1213") is None
    assert all(a["dropped"] for a in svc.s.get("emails", "W-10")["attachments"])


def let_in(svc, mid):
    svc.let_in("tom", mid)
    svc.jobs.run_due()
    return svc._mail(mid)


def confirm(svc, mid, who="mia", how="phone", spoke_to="Hana Petrov"):
    out = svc.confirm_sender(who, mid, how, spoke_to)
    svc.jobs.run_due()
    return out


def test_a_let_in_forgery_never_joins_the_genuine_change(svc):
    genuine = svc.settle_preview("tom", "W-12")
    r = let_in(svc, "W-04")
    assert r["route"] == "review" and "sender not confirmed outside email" in r["issues"]
    assert not r.get("plan") and not r.get("request") and not r.get("includes") and not r.get("record")
    with pytest.raises(Conflict, match="nothing to settle"):
        svc.settle_preview("tom", "W-04")
    with pytest.raises(ValueError, match="confirm the sender"):
        svc.resolve("tom", "W-04", "accepted")
    case = svc.case("mia", "PO-2026-1201")
    assert "W-04" in case["strangers"] and "W-04" not in case["mails"]

    after = svc.settle_preview("tom", "W-12")
    assert after["settlement"] == genuine["settlement"] and after["includes"] == genuine["includes"] == ["W-01"]
    svc.settle("tom", "W-12", after["token"])
    assert svc.s.get("orders", "PO-2026-1201")["ship_to"] == "14 Main Street"
    assert svc._mail("W-04")["_status"] == "review"  # still waits on its own


def test_a_confirmed_sender_is_a_change_of_its_own_and_an_address_needs_the_lead(svc):
    let_in(svc, "W-04")
    genuine = svc.settle_preview("tom", "W-12")
    seen = confirm(svc, "W-04", spoke_to="  Hana   Petrov ")["confirmed"]
    assert seen == {"by": "Mia Kova\u010d", "how": "phone", "spoke_to": "Hana Petrov", "at": iso_z(svc.s.clock())}
    entry = svc.audit.entries(target="mail:W-04", limit=50)
    assert [(e["actor"], e["detail"]) for e in entry if e["action"] == "sender.confirmed"] == [("mia", {"how": "phone", "spoke_to": "Hana Petrov"})]

    own = svc.settle_preview("tom", "W-04")
    assert own["includes"] == [] and all(x["from"] == x["to"] for x in own["plan"]["lines"])  # only the address, none of W-01's gloves
    assert own["settlement"]["row"]["ship_to"] == "Unit 9 Dock Road" and own["settlement"]["approver"] == "lead"
    still = svc.settle_preview("tom", "W-12")
    assert still["settlement"] == genuine["settlement"] and still["includes"] == ["W-01"] and still["plan"]["ship_to"] is None
    with pytest.raises(Forbidden):
        svc.settle("mia", "W-04", own["token"])
    svc.settle("tom", "W-04", own["token"])
    assert svc.s.get("orders", "PO-2026-1201")["ship_to"] == "Unit 9 Dock Road"
    assert svc._mail("W-01")["_status"] == svc._mail("W-12")["_status"] == "review"
    with pytest.raises(Conflict):
        svc.settle("tom", "W-12", still["token"])  # the order moved: look again


def test_confirming_needs_another_channel_a_name_and_a_let_in_email(svc):
    with pytest.raises(Conflict):
        confirm(svc, "W-04")  # still held
    with pytest.raises(Conflict):
        confirm(svc, "W-12")  # never held
    let_in(svc, "W-04")
    for how, spoke_to in (("email", "Hana"), (None, "Hana"), ("phone", "  "), ("phone", None)):
        with pytest.raises(ValueError):
            svc.confirm_sender("mia", "W-04", how, spoke_to)
    assert "confirmed" not in svc.s.get("emails", "W-04")["released"]
    with pytest.raises(Forbidden):
        svc.confirm_sender("n8n", "W-04", "phone", "Hana")
    confirm(svc, "W-04")
    with pytest.raises(Conflict, match="already"):
        svc.confirm_sender("mia", "W-04", "in_person", "Somebody else")


def test_an_unconfirmed_email_can_be_answered_without_touching_the_order(svc):
    before = svc.s.get("orders", "PO-2026-1201")
    r = let_in(svc, "W-04")
    svc.ask("mia", "W-04")
    svc.s.now += 60
    svc.jobs.run_due()
    r = svc._mail("W-04")
    assert r["_status"] == "sent" and "haven't acted on it" in r["draft"]["text"] and r["draft"]["to"] == "orders@brightsmile-dental.example"
    assert svc.s.get("orders", "PO-2026-1201") == before


def test_a_bank_change_from_a_let_in_email_needs_confirmation_and_the_lead(svc):
    svc.adapters["claude"].answers["T-7"] = model("payment_change")
    svc.receive("tom", mail(id="T-7", message_id="<t7>", **{"from": "ar@medline-wholesale.example"}, attachments=[{"name": "bank.zip", "type": "", "text": ""}]))
    svc.jobs.run_due()
    let_in(svc, "T-7")
    with pytest.raises(ValueError, match="confirm the sender"):
        svc.resolve("tom", "T-7", "handled")
    confirm(svc, "T-7", how="in_person", spoke_to="Jo Lind")
    with pytest.raises(Forbidden):
        svc.resolve("mia", "T-7", "handled")
    with pytest.raises(ValueError):
        svc.resolve("tom", "T-7", "accepted")
    svc.resolve("tom", "T-7", "handled")


def test_a_let_in_order_waits_for_confirmation_and_its_address_for_the_lead(svc):
    def order(i, **fields):
        svc.adapters["claude"].answers[i] = model("purchase_order", po_number=f"PO-2026-15{i[2:]}", lines=[{"sku": "SAL-EJ-100", "qty": 1, "unit_price": 6.4}], **fields)
        svc.receive("tom", mail(id=i, message_id=f"<{i}>", attachments=[{"name": "order.zip", "type": "", "text": ""}]))
        svc.jobs.run_due()
        assert let_in(svc, i)["route"] == "review" and svc.s.get("orders", f"PO-2026-15{i[2:]}") is None
        confirm(svc, i)
        return svc._mail(i)
    assert order("T-21")["route"] == "orders" and svc.s.get("orders", "PO-2026-1521")
    r = order("T-22", ship_to="Unit 9 Dock Road")
    assert r["route"] == "review" and r["approver"] == "lead" and svc.s.get("orders", "PO-2026-1522") is None
    assert svc.settle_preview("tom", "T-22")["settlement"]["why"] == ["delivery address in a let-in email"]


def test_a_genuine_question_never_waits_on_a_let_in_order(svc):
    svc.adapters["claude"].answers.update({"T-31": model("purchase_order", po_number="PO-2026-1531", lines=[{"sku": "SAL-EJ-100", "qty": 1}]), "T-32": model("order_status", po_number="PO-2026-1531")})
    svc.receive("tom", mail(id="T-31", message_id="<t31>", attachments=[{"name": "order.zip", "type": "", "text": ""}]))
    svc.jobs.run_due()
    let_in(svc, "T-31")
    svc.receive("tom", mail(id="T-32", message_id="<t32>", received="2026-11-25T09:00:00Z"))
    svc.jobs.run_due()
    assert svc._mail("T-32")["route"] == "review" and not svc._mail("T-32").get("waits_on")


def test_mail_cannot_let_itself_in(svc):
    svc.receive("n8n", mail(id="T-41", message_id="<t41>", released={"by": "Tom Haller", "confirmed": {"by": "Tom Haller", "how": "phone", "spoke_to": "x", "at": "2026-11-25T08:00:00Z"}},
                            attachments=[{"name": "order.exe", "type": "", "text": "", "dropped": True}]))
    svc.jobs.run_due()
    e = svc.s.get("emails", "T-41")
    assert svc._mail("T-41")["route"] == "quarantine" and "released" not in e and "dropped" not in e["attachments"][0]


def test_held_mail_is_kept_out_or_let_in_but_not_accepted(svc):
    for outcome in ("accepted", "handled"):
        with pytest.raises(ValueError):
            svc.resolve("tom", "W-05", outcome)
    svc.resolve("mia", "W-05", "blocked")
    with pytest.raises(Conflict):
        svc.let_in("tom", "W-05")


def test_blocking_a_domain_and_taking_it_back(svc):
    with pytest.raises(ValueError, match="real mail"):
        svc.block_domain("tom", "brightsmile-dental.example")  # the forgery used a customer's name
    with pytest.raises(Forbidden):
        svc.block_domain("mia", "medline-billing.example")
    svc.block_domain("tom", "medline-billing.example")
    e = mail(id="T-9", message_id="<t9>", **{"from": "x@medline-billing.example"})
    svc.receive("tom", e)
    svc.jobs.run_due()
    assert svc._mail("T-9")["route"] == "quarantine"
    with pytest.raises(Conflict, match="unblock"):
        svc.let_in("tom", "T-9")
    svc.unblock_domain("tom", "medline-billing.example")
    svc.let_in("tom", "T-9")


def test_a_payment_change_is_never_accepted_even_from_a_known_supplier(svc):
    svc.adapters["claude"].answers["T-8"] = model("payment_change")
    svc.receive("tom", mail(id="T-8", message_id="<t8>", **{"from": "ar@medline-wholesale.example"}))
    svc.jobs.run_due()
    assert svc._mail("T-8")["route"] == "review"
    with pytest.raises(ValueError, match="payment"):
        svc.resolve("tom", "T-8", "accepted")


# ---------- the shift ----------
def shift(mails, people=("a", "b"), lead="l", now="2026-11-25T08:00:00Z", world=None):
    w = json.loads(json.dumps(WORLD))
    w["shift"].update(world or {})
    who = [{"id": p, "lead": p == lead, "away": False} for p in people]
    return core("shift", mails=mails, people=who, world=w, now=ts(now) * 1000)


def item(i, received="2026-11-25T07:30:00Z", **kw):
    return dict({"id": i, "received": received, "type": "purchase_order", "route": "review", "group": i}, **kw)


def test_due_times_count_working_hours_only():
    due = lambda received, **w: iso_z(shift([item("x", received)], world=w)["items"][0]["due"] / 1000)  # noqa: E731
    assert due("2026-11-25T08:00:00Z") == "2026-11-25T12:00:00Z"
    assert due("2026-11-25T16:00:00Z") == "2026-11-26T10:00:00Z"
    assert due("2026-11-27T16:30:00Z") == "2026-11-30T10:30:00Z"  # Friday evening to Monday
    assert due("2026-11-25T16:00:00Z", holidays=["2026-11-26"]) == "2026-11-27T10:00:00Z"


def test_the_split_respects_who_may_and_who_has_it():
    p = shift([item("lead", lead=True), item("mine", claim="a"), item("free")], people=("a", "b", "l"))["plan"]
    assert (p["who"]["lead"], p["who"]["mine"]) == ("l", "a")
    assert shift([item("lead", lead=True)])["plan"]["nobody"] == ["lead"]


def test_the_split_is_as_good_as_trying_every_one():
    """Every way to deal six emails to two people, worked out by hand, against the plan."""
    import itertools

    ms = [item(f"m{n}", f"2026-11-25T07:{n * 5:02d}:00Z", type=t, issue="damaged") for n, t in enumerate(["support", "order_change", "purchase_order", "support", "quote_request", "order_change"])]
    w = {"targets": {"security": 9, "complaint": 40, "error": 9, "change": 42, "order": 47, "question": 45, "quote": 55}}
    out = shift(ms, world=w)
    best = 99
    for deal in itertools.product((0, 1), repeat=6):
        late, at = 0, [ts("2026-11-25T08:00:00Z")] * 2
        for who, x in zip(deal, out["items"]):  # items come in order of due time
            at[who] += x["effort"] * 60
            late += at[who] * 1000 > x["due"]
        best = min(best, late)
    assert out["plan"]["late"] == best


def test_somebody_away_shows_in_the_forecast_and_gives_back_their_mail(svc):
    svc.claim("ivo", "W-02")
    assert all(to != "ivo" for to in svc.shift("mia", ["ivo"])["plan"]["who"].values())
    svc.set_away("ivo", "ivo", True)
    assert svc._holder("W-02") is None and "ivo" not in svc.shift("mia")["plan"]["who"].values()
    with pytest.raises(Forbidden):
        svc.set_away("mia", "ivo", False)


def test_one_person_has_an_email_at_a_time(svc):
    svc.claim("ivo", "W-06")
    v = svc.mail_version("W-06")
    for act in (lambda: svc.claim("mia", "W-06"), lambda: svc.approve("mia", "W-06", expect=v), lambda: svc.edit_draft("mia", "W-06", "Hi", expect=v),
                lambda: svc.discard("mia", "W-06", expect=v), lambda: svc.unclaim("mia", "W-06"), lambda: svc.hand_over("mia", "W-06", "mia")):
        with pytest.raises(Conflict, match="Ivo Marin has W-06"):
            act()
    assert [x["why"] for x in svc.bulk_preview("mia")["skip"] if x["id"] == "W-06"] == ["Ivo Marin has it open"]
    with pytest.raises(Forbidden):
        svc.claim("mia", "W-06", take_over=True)
    svc.claim("tom", "W-06", take_over=True)
    svc.s.now += 31 * 60  # nobody keeps an email by going to lunch
    svc.approve("mia", "W-06", expect=v)


def test_a_claim_race_has_one_winner(tmp_path, svc):
    path = str(tmp_path / "race.db")
    disk = Store(path)
    svc.s.db.backup(disk.db)
    won, lost = [], []

    def go(who):
        try:
            won.append(Service(Store(path, clock=lambda: svc.s.now)).claim(who, "W-06"))
        except Conflict:
            lost.append(who)

    ts_ = [threading.Thread(target=go, args=(w,)) for w in ("mia", "ivo", "tom")]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert len(won) == 1 and len(lost) == 2


def test_dealing_out_needs_the_lead_and_the_shift_as_seen(svc):
    p = svc.shift("tom")
    with pytest.raises(Forbidden):
        svc.deal_out("mia", p["token"])
    out = svc.deal_out("tom", p["token"])
    assert out["assigned"] == p["plan"]["who"]
    svc.set_away("tom", "mia", True)
    with pytest.raises(Conflict):
        svc.deal_out("tom", p["token"])


# ---------- rules ----------
HOLD = {"name": "Big orders wait", "when": {"type": "purchase_order", "over": 200}, "then": {"hold": True}}


def test_a_rule_is_tried_on_past_mail_without_changing_it(svc):
    was = svc.s.x("SELECT COUNT(*), MAX(updated_at) FROM records").fetchone()[:]
    r = svc.rule_test("lena", HOLD)
    assert {x["id"] for x in r["rows"] if x["did"]} == {"E-01", "E-04", "E-24"} and r["held"] == 3
    assert svc.s.x("SELECT COUNT(*), MAX(updated_at) FROM records").fetchone()[:] == was


def test_a_rule_goes_from_trial_to_live_and_back(svc):
    rid = svc.save_rule("lena", HOLD)["id"]
    svc.adapters["claude"].answers.update({f"T-{n}": model("purchase_order", po_number=f"PO-2026-140{n}", lines=[{"sku": "SAL-EJ-100", "qty": 40, "unit_price": 6.4}]) for n in (2, 3, 4)})

    def arrive(n):
        svc.receive("tom", mail(id=f"T-{n}", message_id=f"<r{n}>"))
        svc.jobs.run_due()
        return svc._mail(f"T-{n}")

    svc._move_stock({"SAL-EJ-100": 200}, {})
    svc.rule_state("lena", rid, "trial")
    m = arrive(2)
    assert m["route"] == "orders" and m["trial"] == [rid]
    with pytest.raises(Forbidden):
        svc.rule_state("lena", rid, "live")
    svc.rule_state("tom", rid, "live")
    m = arrive(3)
    assert m["route"] == "review" and any("Big orders wait" in i for i in m["issues"])
    with pytest.raises(Forbidden):
        svc.save_rule("lena", HOLD, rid)
    svc.rule_state("tom", rid, "off")
    assert arrive(4)["route"] == "orders"


@pytest.mark.parametrize("rule", [
    {"name": "x", "when": {}, "then": {"hold": True}}, {"name": "x", "when": {"type": "support"}, "then": {}}, {"name": "", "when": {"type": "support"}, "then": {"hold": True}},
    {"name": "x", "when": {"type": "support"}, "then": {"approve": True}}, {"name": "x", "when": {"regex": ".*"}, "then": {"hold": True}},
    {"name": "x", "when": {"over": "100"}, "then": {"hold": True}}, {"name": "x", "when": {"sku": "constructor"}, "then": {"hold": True}}, []])
def test_a_rule_can_only_say_what_rules_can_say(svc, rule):
    with pytest.raises(ValueError):
        svc.save_rule("tom", rule)


def test_words_in_a_rule_are_words_not_a_pattern(svc):
    r = svc.rule_test("mia", {"name": "x", "when": {"words": ".*"}, "then": {"hold": True}})
    assert r["rows"] == []


def test_a_rule_keeps_its_versions(svc):
    rid = svc.save_rule("tom", HOLD)["id"]
    svc.save_rule("tom", dict(HOLD, when={"over": 300}), rid, expect=1)
    with pytest.raises(Conflict):
        svc.save_rule("tom", HOLD, rid, expect=1)
    assert [v["n"] for v in svc.rule_versions("mia", rid)] == [1, 2]


# ---------- the API ----------
def test_api(svc):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from harness.api import make_app

    c = TestClient(make_app(svc))
    as_ = lambda u: {"X-User": u}  # noqa: E731
    p = c.post("/api/inbox/W-12/settle/preview", json={"choice": {"stock": "trim"}}, headers=as_("mia")).json()
    assert c.post("/api/inbox/W-12/settle", json={"token": "x"}, headers=as_("mia")).status_code == 409
    assert c.post("/api/inbox/W-12/settle", json={"token": p["token"], "choice": "trim"}, headers=as_("mia")).status_code == 422
    assert c.post("/api/inbox/W-12/settle", json={"token": p["token"], "choice": {"stock": "trim"}}, headers=as_("ana")).status_code == 403
    assert c.post("/api/inbox/W-12/settle", json={"token": p["token"], "choice": {"stock": "trim"}}, headers=as_("mia")).status_code == 200
    assert c.post("/api/inbox/W-05/let-in", headers=as_("tom")).status_code == 428
    assert c.post("/api/inbox/W-06/claim", headers=as_("ivo")).status_code == 200
    assert c.post("/api/inbox/W-06/claim", headers=as_("mia")).status_code == 409
    assert c.get("/api/cases/PO-2026-1201", headers=as_("ana")).json()["po"] == "PO-2026-1201"
    assert c.get("/api/shift/without/mia", headers=as_("tom")).status_code == 200
    assert c.get("/api/shift/without/nobody", headers=as_("tom")).status_code == 422
    r = c.post("/api/rules", json=HOLD, headers=as_("tom"))
    assert r.status_code == 200 and c.put("/api/rules/" + r.json()["id"], json=HOLD, headers=as_("tom")).status_code == 428
    assert c.post("/api/domains/oakridge-ortho.example/block", headers=as_("tom")).status_code == 422
