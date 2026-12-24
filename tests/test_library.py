import copy
import json

import pytest

from harness.service import EVENTS, Service, demo_run
from harness.platform.auth import Forbidden
from workflow import library, rules


def test_every_export_passes_its_checks():
    for f in library.catalog():
        assert all(c["ok"] for c in f["checks"]), (f["id"], f["checks"])


def test_check_catches_a_missing_retry_and_a_pasted_token():
    f = library.FLOWS[0]
    bad = library.to_n8n(f)
    hub = next(n for n in bad["nodes"] if n["type"] == "n8n-nodes-base.hubspot")
    hub.pop("retryOnFail")
    hub["parameters"]["token"] = "pat-na1-1234"
    bad["nodes"].append({**copy.deepcopy(hub), "name": "Leak", "parameters": {"headers": "xoxb-1234-secret"}})
    res = {c["id"]: c["ok"] for c in library.check(f, bad)}
    assert not res["retries"] and not res["no_secrets"]


def test_committed_exports_match_the_specs():
    for f in library.FLOWS:
        for ext, fn in (("n8n", library.to_n8n), ("make", library.to_make), ("zapier", library.to_zapier)):
            p = library.OUT / f"{f['id']}.{ext}.json"
            assert json.loads(p.read_text()) == fn(f), p


def test_make_and_zapier_call_the_same_rules():
    for f in library.FLOWS:
        rule = next(s for s in f["steps"] if s["app"] == "rules")["op"]
        assert any(m["mapper"].get("url", "").endswith("/api/validate/" + rule) for m in library.to_make(f)["flow"])
        assert any(s.get("url", "").endswith("/api/validate/" + rule) for s in library.to_zapier(f)["steps"])


def test_rules():
    l = rules.lead({"email": " A@Praxis.example", "name": "a b", "country": "de", "phone": "030 1234", "role": "Owner", "seats": 8, "consent": True})
    assert l["data"]["email"] == "a@praxis.example" and l["data"]["phone"] == "+49301234" and l["route"] == "sales_alert"
    assert rules.lead({"email": "x@mailinator.com", "consent": True})["route"] == "reject"
    inv = {"sender_domain": "polar-logistics.example", "invoice_number": "1", "date": "2026-01-01", "due": "2026-01-10", "total": 10,
           "lines": [{"qty": 1, "unit_price": 10}], "iban_last4": "0000"}
    assert rules.invoice(inv)["route"] == "hold"
    assert rules.invoice({**inv, "iban_last4": "7781"}, {"1"})["route"] == "skip"
    r = rules.report({"week": "W1", "orders": [{"total": 10.0}], "summary": "Revenue was 10.00 from 1 orders, up 12%."})
    assert r["route"] == "post_template" and r["data"]["summary"] is None


@pytest.fixture(scope="module")
def run():
    return demo_run()


def test_duplicates_run_once(run):
    keys = [r["id"] for r in run.snapshot()["runs"]]
    assert len(keys) == len(set(keys)) == len(EVENTS) - 2
    assert run.adapters["hubspot"].done.keys() >= {"lead:dr.weber@praxis-weber.example:upsert"}


def test_retries_never_double_write(run):
    upserts = [c for c in run.adapters["hubspot"].calls if c["op"] == "contact.upsert"]
    assert len(upserts) > len({c["key"] for c in upserts})  # retried after the 429
    assert len(run.adapters["hubspot"].done) == len({c["key"] for c in run.adapters["hubspot"].calls})


def test_expired_token_parks_then_operator_recovers(run):
    bills = [r for r in run.snapshot()["runs"] if r["route"] == "post" and r["flow"] == "invoice-to-accounting"]
    assert bills and all(r["status"] == "done" for r in bills)
    acts = [(e["actor"], e["action"]) for e in run.audit.entries(limit=500)]
    assert ("ana", "denied") in acts and ("tom", "job.retry") in acts
    assert run.audit.verify()["ok"]


def test_viewer_cannot_start_runs():
    with pytest.raises(Forbidden):
        Service().start("mia", "order-sync", EVENTS[9][2])


def test_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from harness.api import make_app
    c = TestClient(make_app(demo_run()))
    assert c.get("/api/health").json() == {"ok": True}
    assert c.get("/api/status").status_code == 401
    assert c.get("/api/status", headers={"X-User": "ana"}).json()["audit"]["ok"]
    assert c.get("/api/flows/order-sync/n8n").json()["meta"]["templateId"] == "order-sync"
    v = c.post("/api/validate/lead-capture", json={"email": "x@mailinator.com", "consent": True}, headers={"X-User": "make"}).json()
    assert v["route"] == "reject"
    assert c.post("/api/runs/order-sync", json=EVENTS[9][2], headers={"X-User": "mia"}).status_code == 403
    assert c.post("/api/runs/order-sync", json=EVENTS[9][2], headers={"X-User": "zapier"}).json()["duplicate"] is True
