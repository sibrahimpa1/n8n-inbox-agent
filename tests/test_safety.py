"""Security and reliability: crashes in the middle of work, two processes on one database, hostile input,
webhook targets, access to other customers' orders. Each test stands for a problem this code once had."""
import json
import socket
import sqlite3
import subprocess
import sys
import threading

import pytest

from harness.inbox import core, load, ts
from harness.platform import net
from harness.platform.audit import Audit
from harness.platform.jobs import Jobs
from harness.platform.store import Conflict, Store
from harness.replay import DEFAULT_FAILURES, ROOT, replay, summary
from harness.service import DEMO_SECRET, EVENTS, Service, cell, signed

MAIL = {e["id"]: e for e in load("emails.json") + load("afternoon.json")["emails"]}
MODEL = load("model_replies.json")
WORLD = load("world.json")


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env():
    c = Clock(ts("2026-11-24T08:00:00Z"))
    return c, Service(Store(clock=c))


def feed(c, svc, *ids):
    for i in ids:
        c.t = max(c.t, ts(MAIL[i]["received"]) + 60)
        svc.receive("n8n", MAIL[i])
        svc.jobs.run_due()


def decide(mid, model=None, orders=None, **email):
    return core("decide", email=dict(MAIL[mid], **email), model=model or MODEL[mid], orders=WORLD["orders_sheet"] if orders is None else orders, world=WORLD)["decision"]


# ---------- jobs: crashes and two workers ----------
def test_a_job_whose_worker_died_runs_again_after_the_lease():
    c = Clock(1000.0)
    s = Store(clock=c)
    j = Jobs(s, Audit(s), lease=60)
    ran = []

    @j.handler("work")
    def work(p, job):
        ran.append(job["attempts"])
        if len(ran) == 1:
            raise KeyboardInterrupt  # the process is killed: nothing after this line happens

    j.enqueue("work", {})
    with pytest.raises(KeyboardInterrupt):
        j.run_due()
    assert j.list()[0]["status"] == "running" and j.run_due() == []  # still leased
    c.t += 61
    assert j.run_due()[0]["status"] == "done" and ran == [1, 2]


def test_a_job_that_keeps_killing_its_worker_is_parked():
    c = Clock(1000.0)
    s = Store(clock=c)
    j = Jobs(s, Audit(s), lease=60)
    parked = []
    j.on_dead = lambda job, error: parked.append(job["id"])

    @j.handler("poison")
    def poison(p, job):
        raise KeyboardInterrupt

    j.enqueue("poison", {}, max_attempts=2)
    for _ in range(2):
        with pytest.raises(KeyboardInterrupt):
            j.run_due()
        c.t += 61
    assert j.run_due()[0]["status"] == "dead" and parked == [1]


def test_a_slow_worker_cannot_overwrite_the_one_that_took_over():
    c = Clock(1000.0)
    s = Store(clock=c)
    j = Jobs(s, lease=60)

    @j.handler("slow")
    def slow(p, job):
        if job["attempts"] == 1:
            c.t += 61  # the lease runs out while this one is still working
            assert j.run_due()[0]["status"] == "done"
            raise ConnectionError("too late")
        return {"by": "second"}

    j.enqueue("slow", {})
    j.run_due()
    assert j.get(1)["status"] == "done" and j.get(1)["result"] == {"by": "second"}


def test_two_processes_never_run_the_same_job_or_fork_the_audit_chain(tmp_path):
    p = str(tmp_path / "shared.db")
    a = Store(p)
    jobs = Jobs(a, Audit(a))
    for i in range(40):
        jobs.enqueue("n", {"i": i}, key=f"n:{i}")
    ran = []

    def worker():
        s = Store(p)  # its own connection, like the worker container next to the API
        j, log = Jobs(s, Audit(s)), Audit(s)

        @j.handler("n")
        def n(pl, job):
            ran.append(pl["i"])
            log.record("w", "ran", f"n:{pl['i']}")

        while j.run_due(limit=5):
            pass

    ts_ = [threading.Thread(target=worker) for _ in range(3)]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert sorted(ran) == list(range(40))
    assert Audit(a).verify()["ok"] and len(Audit(a).entries()) == 40


def test_two_processes_can_create_the_database_together(tmp_path):
    p = str(tmp_path / "new.db")
    code = "from harness.platform.store import Store; import sys; Store(sys.argv[1])"
    procs = [subprocess.Popen([sys.executable, "-c", code, p], cwd=ROOT, stderr=subprocess.PIPE) for _ in range(12)]
    assert [(x.communicate()[1], x.returncode) for x in procs] == [(b"", 0)] * 12


def test_a_transaction_keeps_all_or_nothing(tmp_path):
    s = Store(str(tmp_path / "x.db"))
    with pytest.raises(Conflict):
        with s.tx():
            s.put("a", "1", {})
            s.put("a", "1", {}, expect_version=9)
    assert s.get("a", "1") is None


def test_only_parked_jobs_can_be_retried_or_dropped(env):
    c, svc = env
    feed(c, svc, "E-01")
    done = next(j for j in svc.jobs.list() if j["kind"] == "mail.process")["id"]
    for what in ("retry", "drop"):
        with pytest.raises(Conflict):
            svc.error_action("tom", done, what)
    assert svc.mail_detail("tom", "E-01")["route"] == "orders"  # it used to be left in "retrying" for good


# ---------- mail: nothing lost, nothing done twice ----------
def test_a_crash_after_the_outside_calls_still_ends_with_a_draft(env, monkeypatch):
    c, svc = env
    save = svc._save_mail
    monkeypatch.setattr(svc, "_save_mail", lambda *a: (_ for _ in ()).throw(ConnectionError("killed here")))
    feed(c, svc, "E-01")
    monkeypatch.setattr(svc, "_save_mail", save)
    c.t += 600
    svc.jobs.run_due()
    r = svc.mail_detail("tom", "E-01")
    assert r["route"] == "orders" and r["draft"] and not r["duplicate"]
    assert len(svc.adapters["sheets"].done) == 1 and len(svc.adapters["gmail"].done) == 1


def test_a_job_that_runs_twice_leaves_peoples_work_alone(env):
    c, svc = env
    feed(c, svc, "E-01")
    svc.approve("mia", "E-01", expect=svc.mail_version("E-01"))
    svc._process("E-01")
    assert svc.mail_detail("mia", "E-01")["draft"]["state"] == "approved"


def test_outside_effects_are_remembered_across_restarts(tmp_path):
    p = str(tmp_path / "e.db")
    ref = Service(Store(p)).adapters["quickbooks"].call("bill.create", key="r:bill")["ref"]
    again = Service(Store(p)).adapters["quickbooks"]
    assert again.call("bill.create", key="r:bill")["ref"] == ref and again.call("bill.create", key="r2:bill")["ref"] != ref


def test_a_webhook_that_failed_can_be_sent_again(env, monkeypatch):
    c, svc = env
    c.t = ts(MAIL["E-01"]["received"]) + 60
    h, body = signed(svc, MAIL["E-01"])
    put = svc.s.put
    monkeypatch.setattr(svc.s, "put", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disk is full")))
    with pytest.raises(sqlite3.OperationalError):
        svc.inbox_webhook(h, body)
    monkeypatch.setattr(svc.s, "put", put)
    assert svc.inbox_webhook(h, body) == {"mail": "E-01", "duplicate": False}


def test_a_replay_with_another_delivery_id_is_still_a_replay(env):
    c, svc = env
    c.t = ts(MAIL["E-01"]["received"]) + 60
    h, body = signed(svc, MAIL["E-01"], event="exec-1")
    svc.inbox_webhook(h, body)
    assert svc.inbox_webhook(dict(h, **{"X-N8n-Execution-Id": "exec-2"}), body) == {"duplicate": True}


def test_undo_is_refused_once_sending_was_tried(env):
    c, svc = env
    feed(c, svc, "E-01")
    svc.approve("mia", "E-01", expect=svc.mail_version("E-01"))
    svc.adapters["gmail"].fail_next(1, TimeoutError("no answer"))  # Gmail may have sent it
    c.t += 31
    svc.jobs.run_due()
    with pytest.raises(Conflict, match="on its way"):
        svc.undo("mia", "E-01")


def test_a_reply_that_cannot_be_sent_is_not_shown_as_approved(env):
    c, svc = env
    feed(c, svc, "E-01")
    svc.approve("mia", "E-01", expect=svc.mail_version("E-01"))
    svc.adapters["gmail"].fail_next(4, ConnectionError("Gmail 503"))
    for _ in range(6):
        c.t += 900
        svc.jobs.run_due()
    assert svc.mail_detail("mia", "E-01")["draft"]["state"] == "not sent"
    assert any("could not be sent" in m["text"] for m in svc.adapters["slack"].sent)
    svc.error_action("tom", svc.jobs.list("dead")[0]["id"], "retry")
    svc.jobs.run_due()
    assert svc.mail_detail("mia", "E-01")["draft"]["state"] == "sent"


def test_two_people_approving_at_once_send_one_reply(env):
    c, svc = env
    feed(c, svc, "E-01")
    v = svc.mail_version("E-01")
    svc.approve("mia", "E-01", expect=v)
    with pytest.raises(Conflict):
        svc.approve("tom", "E-01", expect=v)
    assert sum(j["kind"] == "draft.send" for j in svc.jobs.list()) == 1


@pytest.mark.parametrize("bad", [{"message_id": 5}, {"id": "../../etc"}, {"id": "<img>"}, {"text": "x" * 200_001}, {"attachments": [{"name": "a"}] * 21},
                                 {"attachments": ["x"]}, {"headers": ["x"]}, {"received": "yesterday"}, {"subject": ""}])
def test_malformed_mail_is_refused_before_it_is_stored(env, bad):
    _, svc = env
    with pytest.raises(ValueError):
        svc.receive("n8n", dict(MAIL["E-01"], **bad))
    assert svc.s.counts("emails") == {} and svc.jobs.counts() == {}


def test_received_times_are_kept_in_utc(env):
    _, svc = env
    svc.receive("n8n", dict(MAIL["E-01"], received="2026-11-24T08:42:00.123+01:00"))
    assert svc.s.get("emails", "E-01")["received"] == "2026-11-24T07:42:00Z"


# ---------- what reaches the model, the sheets and the database ----------
def test_card_numbers_never_reach_the_database(env, tmp_path):
    c, svc = env
    c.t = ts("2026-11-24T10:21:00Z")
    svc.receive("n8n", dict(MAIL["E-16"], subject="Charge 4111 1111 1111 1111", attachments=[{"name": "4111111111111111.pdf", "text": "IBAN DE00 1234 5678 9012 3456 78"}]))
    svc.jobs.run_due()
    dump = "\n".join(svc.s.db.iterdump())
    assert "4111" not in dump and "DE00" not in dump
    assert "removed card number and bank account before the model saw it" in svc.mail_detail("mia", "E-16")["flags"]


def test_card_number_in_the_subject_never_reaches_the_model():
    r = replay({}, emails=[dict(MAIL["E-16"], subject="Card 4111 1111 1111 1111")])
    assert "4111" not in json.dumps(r.outputs["Claude: read email"]) + json.dumps(r.world.sheets) + json.dumps(r.outputs["Decide"])


def test_sheets_never_run_text_as_a_formula():
    for path in [ROOT / "workflow" / "inbox-agent.json"] + sorted((ROOT / "workflow" / "library").glob("*.n8n.json")):
        for n in json.loads(path.read_text())["nodes"]:
            if n["type"].endswith("googleSheets") and n["parameters"]["operation"] not in ("read", "rows.read"):
                assert n["parameters"]["options"]["cellFormat"] == "RAW", (path.name, n["name"])


def test_exports_defuse_formulas(env):
    c, svc = env
    svc.receive("n8n", dict(MAIL["E-10"], subject='=HYPERLINK("https://evil.example","open")'))
    svc.jobs.run_due()
    assert "'=HYPERLINK" in svc.export_csv("tom", "mail")
    assert cell(" @x") == "' @x" and cell(-3) == -3 and cell("PO-1") == "PO-1"


# ---------- decisions ----------
def test_another_customers_order_is_never_described():
    d = decide("E-11", dict(MODEL["E-11"], fields={"po_number": "PO-2026-1188"}))
    assert d["route"] == "review" and d["draft"] is None and d["lookup"] is None
    d = decide("E-11", **{"from": "Someone <x@gmail.example>"})
    assert d["route"] == "review" and "PL7731940021" not in json.dumps(d)


def test_a_po_number_of_another_customer_does_not_overwrite_its_row():
    m = json.loads(json.dumps(MODEL["E-01"]))
    m["fields"]["po_number"] = "PO-2026-1188"  # Lakeside's
    d = decide("E-01", m)
    assert d["route"] == "review" and "PO-2026-1188 belongs to another customer" in d["issues"]


def test_a_resent_po_keeps_the_status_of_a_shipped_order():
    orders = [{"po": "PO-2026-1201", "customer": "BrightSmile Dental", "status": "Shipped", "source": "<a1@x>"}]
    d = decide("E-04", orders=orders)
    assert d["duplicate"] and d["record"]["row"]["status"] == "Shipped"


def test_an_order_without_prices_is_still_valued_for_approval():
    m = {"type": "purchase_order", "confidence": 0.9, "reply": None, "fields": {"po_number": "PO-2026-1300", "total": None, "lines": [{"sku": "CMP-A2-4G", "qty": 400, "unit_price": None}]}}
    d = decide("E-01", m)
    assert d["record"]["row"]["total"] == 11160 and d["draft"]["approver"] == "lead"


@pytest.mark.parametrize("change", [{"confidence": None}, {"confidence": "high"}, {"type": "Purchase Order"}, {"type": "delete_all"}])
def test_an_answer_outside_the_schema_goes_to_a_person(change):
    assert decide("E-01", dict(MODEL["E-01"], **change))["route"] == "review"


@pytest.mark.parametrize("sku", ["constructor", "__proto__", "toString"])
def test_a_sku_is_only_ever_looked_up_in_the_price_list(sku):
    d = decide("E-06", dict(MODEL["E-06"], fields={"lines": [{"sku": sku, "qty": 1}]}))
    assert d["route"] == "review" and f"unknown product {sku}" in d["issues"]


def test_invoices_need_a_known_supplier_and_a_number():
    assert decide("E-15")["route"] == "accounts"
    assert "sender is not a known supplier" in decide("E-15", **{"from": "x@new-vendor.example"})["issues"]
    assert "no invoice number" in decide("E-15", dict(MODEL["E-15"], fields={"amount": 10}))["issues"]


# ---------- library runs ----------
def test_the_same_invoice_number_from_two_vendors_is_two_invoices(env):
    _, svc = env
    a = EVENTS[5][2]
    b = dict(a, sender_domain="brightpack.example", iban_last4="0932")
    assert svc.start("n8n", "invoice-to-accounting", a)["route"] == "post"
    assert svc.start("n8n", "invoice-to-accounting", b)["route"] == "post"
    assert svc.validate("n8n", "invoice-to-accounting", a)["route"] == "skip"


def test_a_dropped_bill_can_be_sent_in_again(env):
    _, svc = env
    inv = EVENTS[5][2]
    svc.s.set_setting("quickbooks_connected", False)
    svc.start("n8n", "invoice-to-accounting", inv)
    svc.jobs.run_due()
    svc.error_action("tom", svc.jobs.list("dead")[0]["id"], "drop")
    svc.s.set_setting("quickbooks_connected", True)
    r = svc.start("n8n", "invoice-to-accounting", inv)
    svc.jobs.run_due()
    assert not r["duplicate"] and len(svc.adapters["quickbooks"].done) == 1


@pytest.mark.parametrize("flow,payload", [("invoice-to-accounting", {"lines": [{}]}), ("order-sync", {"line_items": [{"sku": "x"}]}), ("lead-capture", {"seats": "many"}),
                                          ("weekly-report", {"orders": "none"})])
def test_a_payload_that_does_not_fit_is_a_422_not_a_crash(env, flow, payload):
    with pytest.raises(ValueError, match="doesn't fit"):
        env[1].validate("n8n", flow, payload)


def test_a_negative_invoice_is_not_posted(env):
    v = env[1].validate("n8n", "invoice-to-accounting", dict(EVENTS[5][2], total=-100.0, lines=[{"qty": 1, "unit_price": -100.0}]))
    assert v["route"] == "review"


def test_exported_workflows_can_report_an_error(env):
    _, svc = env
    r = svc.report_error("n8n", "lead-capture", "HubSpot", "HTTP 401", {"email": "a@b.example"})
    assert svc.report_error("n8n", "lead-capture", "HubSpot", "HTTP 401", {"email": "a@b.example"}) == {"job": r["job"], "duplicate": True}
    svc.jobs.run_due()
    assert svc.jobs.list("dead")[0]["last_error"] == "HTTP 401" and len(svc.adapters["slack"].sent) == 1
    svc.error_action("tom", r["job"], "drop")
    for p in sorted((ROOT / "workflow" / "library").glob("*.n8n.json")):
        q = next(n for n in json.loads(p.read_text())["nodes"] if n["name"] == "Error queue")
        assert q["parameters"]["url"].endswith("/api/errors/" + p.name.split(".")[0]) and q["credentials"]["httpHeaderAuth"]


# ---------- the n8n workflow ----------
def test_every_outside_call_retries_and_writes_have_an_error_path():
    wf = json.loads((ROOT / "workflow" / "inbox-agent.json").read_text())
    for n in wf["nodes"]:
        if n["type"].split(".")[-1] in ("gmail", "googleSheets", "hubspot", "httpRequest"):
            assert n["retryOnFail"] and n["maxTries"] >= 3, n["name"]
    r = replay({("AP inbox: append", "<m15@medline-wholesale.example>"): 5, ("Gmail: save draft", "<h10@oakridge-ortho.example>"): 5, **DEFAULT_FAILURES})
    parked = {e["message_id"] for e in summary(r)["errors"]}
    assert {"<m15@medline-wholesale.example>", "<h10@oakridge-ortho.example>"} <= parked


# ---------- outgoing webhooks ----------
@pytest.mark.parametrize("url", ["http://hooks.example/x", "https://127.0.0.1/", "https://10.0.0.8/x", "https://169.254.169.254/latest/meta-data", "https://[::1]/", "https://[::ffff:10.0.0.1]/",
                                 "https://localhost/", "https://db.internal/", "https://user:pw@hooks.example/", "https://hooks.example:22/", "https://2130706433/", "https://hooks.example/\r\nX: y", 7])
def test_webhook_urls_must_be_public(env, url):
    with pytest.raises(ValueError):
        env[1].subscribe("lena", url, ["review.needed"])


def answers(*ips):
    return lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]


class FakeConnection:
    status, seen = 200, []

    def __init__(self, host, port, address, timeout):
        FakeConnection.seen.append(address)

    def request(self, *a, **k):
        pass

    def getresponse(self):
        return type("R", (), {"status": FakeConnection.status})

    def close(self):
        pass


def test_a_name_that_resolves_to_a_private_address_is_refused():
    with pytest.raises(net.Refused):
        net.post("https://hooks.example/x", b"{}", {}, getaddrinfo=answers("93.184.216.34", "10.0.0.8"), connection=FakeConnection)


def test_the_checked_address_is_the_one_called_and_redirects_fail():
    FakeConnection.seen, FakeConnection.status = [], 200
    assert net.post("https://hooks.example/x", b"{}", {}, getaddrinfo=answers("93.184.216.34"), connection=FakeConnection) == {"status": 200}
    assert FakeConnection.seen == ["93.184.216.34"]
    FakeConnection.status = 302
    with pytest.raises(ConnectionError, match="302"):
        net.post("https://hooks.example/x", b"{}", {}, getaddrinfo=answers("93.184.216.34"), connection=FakeConnection)


# ---------- the HTTP API ----------
@pytest.fixture
def api(env):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from harness.api import make_app

    c, svc = env
    svc.allow_user_header = False
    svc.s.set_setting("inbox_secret", "a-secret-only-n8n-knows")
    return c, svc, TestClient(make_app(svc)), {u: {"X-API-Key": svc.create_key("lena", u, "test")["key"]} for u in ("mia", "tom", "ana", "n8n", "lena")}


def test_every_endpoint_needs_a_key_except_health_and_the_public_library(api):
    _, _, http, _ = api
    public = {"/api/health", "/api/ready", "/api/flows", "/api/flows/{flow}/{fmt}", "/api/hooks/inbox"}
    seen = 0
    for path, ops in http.get("/openapi.json").json()["paths"].items():
        for method in ops:
            if path in public:
                continue
            url = path.replace("{job_id}", "1").replace("{sub_id}", "1").replace("{key_id}", "1").replace("{", "").replace("}", "")
            body = {"token": "x", "url": "https://a.example", "events": [], "user": "mia", "label": "x", "text": "x", "value": 1}
            r = http.request(method.upper(), url, json=body if method in ("post", "put", "patch") else None)
            assert r.status_code in (401, 429), (method, path, r.status_code)
            seen += 1
    assert seen > 20


def test_the_real_service_does_not_accept_x_user(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from harness import api as mod

    monkeypatch.setenv("RUNS_DB", str(tmp_path / "r.db"))
    monkeypatch.delenv("AUTH", raising=False)
    http = TestClient(mod._service())
    assert http.get("/api/inbox", headers={"X-User": "tom"}).status_code == 401
    svc = Service(Store(clock=lambda: 1000.0))
    h, body = signed(svc, MAIL["E-01"], secret=DEMO_SECRET)
    assert http.post("/api/hooks/inbox", content=body, headers=h).status_code == 503  # still the demo secret


def test_changes_need_if_match(api):
    c, svc, http, key = api
    feed(c, svc, "E-01")
    assert http.post("/api/inbox/E-01/approve", headers=key["mia"]).status_code == 428
    assert http.post("/api/inbox/E-01/approve", headers=dict(key["mia"], **{"If-Match": "latest"})).status_code == 400
    assert http.patch("/api/inbox/E-01/draft", json={"text": "x"}, headers=key["mia"]).status_code == 428
    etag = http.get("/api/inbox/E-01", headers=key["mia"]).headers["etag"]
    assert http.post("/api/inbox/E-01/approve", headers=dict(key["mia"], **{"If-Match": "W/" + etag})).status_code == 200


def test_large_bodies_are_refused_with_or_without_a_length(api):
    _, _, http, key = api
    assert http.post("/api/inbox/messages", content=b"x" * 2_000_001, headers=key["n8n"]).status_code == 413
    assert http.post("/api/inbox/messages", content=(b"x" * 500_000 for _ in range(5)), headers=key["n8n"]).status_code == 413


def test_security_headers(api):
    _, _, http, _ = api
    for r in (http.get("/api/health"), http.get("/api/inbox"), http.get("/nothing")):
        assert r.headers["x-content-type-options"] == "nosniff" and "default-src 'none'" in r.headers["content-security-policy"]


def test_refused_calls_are_slowed_down_and_stop_filling_the_audit_log(api):
    _, svc, http, _ = api
    codes = [http.post("/api/hooks/inbox", content=b"{}", headers={"X-Mailroom-Timestamp": str(int(svc.s.clock())), "X-Mailroom-Signature": "no"}).status_code for _ in range(60)]
    assert codes[:30] == [401] * 30 and set(codes[31:]) == {429}
    assert len([e for e in svc.audit.entries(limit=500) if e["action"] == "webhook.rejected"]) <= 31


@pytest.mark.parametrize("body", [b"[]", b"{}", b"not json", b'{"email": 5}', b'{"email": {"message_id": 1}}'])
def test_a_signed_but_broken_webhook_is_a_422(api, body):
    from harness.platform.access import sign

    _, svc, http, _ = api
    t = str(int(svc.s.clock()))
    r = http.post("/api/hooks/inbox", content=body, headers={"X-Mailroom-Timestamp": t, "X-Mailroom-Signature": sign("a-secret-only-n8n-knows", t, body)})
    assert r.status_code == 422


def test_the_first_key_comes_from_the_command_line(tmp_path):
    import os

    e = dict(os.environ, RUNS_DB=str(tmp_path / "k.db"))
    out = subprocess.run([sys.executable, "-m", "harness", "key", "lena", "laptop"], cwd=ROOT, env=e, capture_output=True, text=True, check=True).stdout.strip()
    assert Service(Store(e["RUNS_DB"])).keys.verify(out) == "lena"
    assert subprocess.run([sys.executable, "-m", "harness", "key", "nobody"], cwd=ROOT, env=e, capture_output=True).returncode == 1


def test_the_worker_stops_on_sigterm(tmp_path):
    import os
    import signal

    p = subprocess.Popen([sys.executable, "-m", "harness", "worker"], cwd=ROOT, env=dict(os.environ, RUNS_DB=str(tmp_path / "w.db"), WORKER_INTERVAL="60"), stdout=subprocess.PIPE, text=True)
    p.stdout.readline()  # it is running jobs
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=20) == 0
