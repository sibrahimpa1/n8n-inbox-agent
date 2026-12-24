"""A delivery moves to another day: every order that waits for it follows, each customer is told once, and until the
replies leave it can all be taken back."""
import pytest

from harness.inbox import core
from harness.platform.auth import Forbidden
from harness.platform.store import Conflict, Store
from harness.service import Service, demo_wednesday

from .test_page import in_page

GLOVES, DAY = "GLV-NIT-M", "2026-12-02"


@pytest.fixture(scope="module")
def wednesday():
    return demo_wednesday(apply=False)


@pytest.fixture
def svc(wednesday):
    """A copy of the sample days for each test."""
    clock = [wednesday.s.clock()]
    store = Store(clock=lambda: clock[0])
    wednesday.s.db.backup(store.db)
    svc = Service(store)
    svc.demo_clock = clock
    return svc


def move(svc, to="2026-12-09", who="mia", sku=GLOVES, day=DAY):
    return svc.move_delivery(who, sku, day, to, svc.move_preview(who, sku, day, to)["token"])


def eta(svc, po="PO-2026-1204"):
    return svc.s.get("orders", po)["later"]


def sent(svc):
    return [c for c in svc.adapters["gmail"].calls if c["op"] == "draft.send"]


def world(*orders, incoming=((10, "2026-12-02"),)):
    stock = {"MSK-L2-50": {"free": 0, "promised": 0, "incoming": [{"qty": q, "eta": d} for q, d in incoming]}}
    rows = [{"po": f"PO-2026-500{i}", "customer": f"C{i}", "status": "New", "later": later, "requested": ""} for i, later in enumerate(orders)]
    return {"stock": stock, "orders": rows, "today": "2026-11-25", "world": {"products": {"MSK-L2-50": {"name": "Masks", "price": 11.2}}}}


def shifted(w, day, to):
    return core("move_delivery", move={"sku": "MSK-L2-50", "from": day, "to": to}, **w)


# ---------- what it works out ----------
def test_an_order_moves_only_when_no_other_delivery_covers_it():
    w = world("MSK-L2-50 x6 @2026-12-02", "MSK-L2-50 x6 @2026-12-05", incoming=((10, "2026-12-02"), (10, "2026-12-05")))
    m = shifted(w, "2026-12-02", "2026-12-20")
    assert [(c["po"], c["was"], c["now"]) for c in m["changes"]] == [("PO-2026-5000", "2026-12-02", "2026-12-05"), ("PO-2026-5001", "2026-12-05", "2026-12-20")]


def test_other_products_and_finished_orders_stay():
    w = world("MSK-L2-50 x2 @2026-12-02; GLV-NIT-L x3 @2026-12-02", "MSK-L2-50 x2 @2026-12-02")
    w["orders"][1]["status"] = "Cancelled"
    m = shifted(w, "2026-12-02", "2026-12-09")
    assert m["later"] == {"PO-2026-5000": "MSK-L2-50 x2 @2026-12-09; GLV-NIT-L x3 @2026-12-02"}


def test_sooner_is_good_news_and_a_missed_day_is_marked():
    w = dict(world("MSK-L2-50 x1 @2026-12-02"), writers={"PO-2026-5000": "Hana Petrov <h@x.example>"})
    w["orders"][0]["requested"] = "2026-12-03"
    soon, late = shifted(w, "2026-12-02", "2026-11-30")["changes"][0], shifted(w, "2026-12-02", "2026-12-04")["changes"][0]
    assert "sooner" in soon["text"] and "sorry" not in soon["text"] and not soon["missed"]
    assert "We now expect it on 4 December instead of 2 December" in late["text"] and late["missed"]


@pytest.mark.parametrize("to", ["2026-12-02", "2026-11-24", "2026-02-31", "", "9 December", "2099-01-01"])
def test_a_day_that_makes_no_sense_is_refused(svc, to):
    with pytest.raises(ValueError):
        svc.move_preview("mia", GLOVES, DAY, to)


@pytest.mark.parametrize("sku,day", [("constructor", DAY), ("GLV-NIT-M", "2026-12-03"), ("nope", DAY)])
def test_an_unknown_delivery_is_not_found(svc, sku, day):
    with pytest.raises(KeyError):
        svc.move_preview("mia", sku, day, "2026-12-09")


# ---------- in the service ----------
def test_the_order_the_stock_and_the_customer_follow(svc):
    before = len(sent(svc))
    r = move(svc)
    assert r["orders"] == ["PO-2026-1204"] and r["replies"] == 1 and eta(svc).endswith("@2026-12-09")
    assert [d["eta"] for d in svc.deliveries("ana") if d["sku"] == GLOVES] == ["2026-12-09"]
    svc.jobs.run_due()
    assert len(sent(svc)) == before  # still time to take it back
    svc.demo_clock[0] += 31
    svc.jobs.run_due()
    svc.jobs.run_due()
    assert len(sent(svc)) == before + 1 and svc.s.get("moves", r["move"])["notices"]["PO-2026-1204"]["state"] == "sent"
    assert {"order.moved", "notice.sent"} <= {e["what"] for e in svc.case("mia", "PO-2026-1204")["events"]}
    assert svc.audit.verify()["ok"]


def test_undecided_emails_are_worked_out_with_the_new_day(svc):
    old = svc.settle_preview("tom", "W-12")
    move(svc)
    with pytest.raises(Conflict):
        svc.settle("tom", "W-12", old["token"])
    assert "9 December" in svc.settle_preview("tom", "W-12", {"stock": "split"})["settlement"]["text"]
    assert any("9 December" in c["text"] for c in svc.s.get("mail", "W-12")["plan"]["conflicts"])


def test_undo_puts_everything_back_and_nobody_is_told(svc):
    was, stock, before = eta(svc), svc._stock()[GLOVES], len(sent(svc))
    r = move(svc)
    svc.undo_move("mia", r["move"])
    svc.demo_clock[0] += 60
    svc.jobs.run_due()
    assert eta(svc) == was and svc._stock()[GLOVES] == stock and len(sent(svc)) == before
    assert "W-12" in next(d for d in svc.deliveries("mia") if d["sku"] == GLOVES)["undecided"]
    with pytest.raises(Conflict):
        svc.undo_move("mia", r["move"])


def test_undo_is_refused_once_a_reply_left_or_something_changed(svc):
    r = move(svc)
    row = svc.s.get("orders", "PO-2026-1204")
    svc.s.put("orders", "PO-2026-1204", {k: v for k, v in row.items() if k[0] != "_"}, status="New")
    with pytest.raises(Conflict):
        svc.undo_move("mia", r["move"])
    svc.demo_clock[0] += 31
    svc.jobs.run_due()  # the refused undo cancelled nothing
    assert svc.s.get("moves", r["move"])["notices"]["PO-2026-1204"]["state"] == "sent"


def test_two_people_moving_it_at_once(svc):
    a, b = svc.move_preview("mia", GLOVES, DAY, "2026-12-09"), svc.move_preview("ivo", GLOVES, DAY, "2026-12-11")
    svc.move_delivery("mia", GLOVES, DAY, "2026-12-09", a["token"])
    with pytest.raises((Conflict, KeyError)):
        svc.move_delivery("ivo", GLOVES, DAY, "2026-12-11", b["token"])
    assert eta(svc).endswith("@2026-12-09")


def test_a_reply_that_cannot_leave_is_seen(svc):
    r = move(svc)
    svc.adapters["gmail"].fail_next(20, ConnectionError("Gmail 503"))
    for _ in range(8):
        svc.demo_clock[0] += 3600
        svc.jobs.run_due()
    assert svc.s.get("moves", r["move"])["notices"]["PO-2026-1204"]["state"] == "not sent"
    assert any("PO-2026-1204" in m["text"] and "could not be sent" in m["text"] for m in svc.adapters["slack"].sent)
    svc.adapters["gmail"]._fail.clear()
    job = next(j for j in svc.jobs.list("dead") if j["kind"] == "notice.send")
    svc.error_action("tom", job["id"], "retry")
    svc.jobs.run_due()
    assert svc.s.get("moves", r["move"])["notices"]["PO-2026-1204"]["state"] == "sent"


def test_only_people_who_answer_mail_move_a_delivery(svc):
    token = svc.move_preview("ana", GLOVES, DAY, "2026-12-09")["token"]
    for who in ("ana", "lena", "n8n"):
        with pytest.raises(Forbidden):
            svc.move_delivery(who, GLOVES, DAY, "2026-12-09", token)


def test_over_the_api(svc):
    from fastapi.testclient import TestClient

    from harness.api import make_app

    api, me = TestClient(make_app(svc)), {"X-User": "mia"}
    url = f"/api/deliveries/{GLOVES}/{DAY}/move"
    assert api.get("/api/deliveries").status_code == 401
    assert api.post(url + "/preview", json={"to": "soon"}, headers=me).status_code == 422
    assert api.post("/api/deliveries/nope/2026-12-02/move/preview", json={"to": "2026-12-09"}, headers=me).status_code == 404
    p = api.post(url + "/preview", json={"to": "2026-12-09"}, headers=me).json()
    assert api.post(url, json={"to": "2026-12-10", "token": p["token"]}, headers=me).status_code == 409
    r = api.post(url, json={"to": "2026-12-09", "token": p["token"]}, headers=me).json()
    assert api.post(f"/api/deliveries/moves/{r['move']}/undo", headers=me).status_code == 200


# ---------- on the page ----------
def test_the_page_moves_it_like_the_service(svc):
    real = svc.move_preview("mia", GLOVES, DAY, "2026-12-09")
    page = in_page(f"K.moving('{GLOVES}', '{DAY}', '2026-12-09')")
    assert page == {k: v for k, v in real.items() if k not in ("token", "undecided")}
    listed = in_page("K.deliveries()")
    assert [dict(d, undecided=sorted(d["undecided"])) for d in listed] == [dict(d, undecided=sorted(d["undecided"])) for d in svc.deliveries("mia")]
    move(svc)
    js = f"(K.moveDelivery('{GLOVES}', '{DAY}', '2026-12-09'), [K.S.orders['PO-2026-1204'].later, K.S.mail['W-12'].plan, K.S.stock['{GLOVES}'].incoming])"
    assert in_page(js) == [eta(svc), svc.s.get("mail", "W-12")["plan"], svc._stock()[GLOVES]["incoming"]]
    assert in_page(js.replace("), [", "), K.undo(), [", 1))[0].endswith("@" + DAY)
