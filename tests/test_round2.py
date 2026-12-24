"""Round 2: the inbox in the service, approvals with undo, suggestions learned from reviewers, watches,
signed webhooks both ways, keys, limits, migrations and exports."""
import hashlib
import hmac
import json
import sqlite3

import pytest

from harness.inbox import load, ts
from harness.platform.auth import Forbidden
from harness.platform.store import LATEST, Conflict, Store
from harness.service import EVENTS, Service, demo_run, signed

MAIL = {e["id"]: e for e in load("emails.json") + load("afternoon.json")["emails"]}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env():
    c = Clock(ts("2026-11-24T08:00:00Z"))
    svc = Service(Store(clock=c))
    return c, svc


def feed(c, svc, *ids, who="n8n"):
    for i in ids:
        c.t = max(c.t, ts(MAIL[i]["received"]) + 60)
        svc.receive(who, MAIL[i])
        svc.jobs.run_due()


def draft_text(svc, mid):
    return svc.mail_detail("tom", mid)["draft"]["text"]


# ---------- platform ----------
def test_migrations_upgrade_an_old_database(tmp_path):
    p = str(tmp_path / "old.db")
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    db.execute("INSERT INTO schema_version VALUES (6)")
    db.commit()
    db.close()
    s = Store(p)
    assert s.schema_version() == LATEST
    assert not s.x("SELECT name FROM sqlite_master WHERE name='schema_version'").fetchone()
    assert Store(p).migrate() == []  # nothing left to apply


def test_duplicate_invoice_check_survives_a_restart(tmp_path):
    p = str(tmp_path / "runs.db")
    inv = EVENTS[5][2]
    first = Service(Store(p)).validate("n8n", "invoice-to-accounting", inv)
    Service(Store(p)).start("n8n", "invoice-to-accounting", inv)
    again = Service(Store(p)).validate("n8n", "invoice-to-accounting", inv)
    assert first["route"] == "post" and again["route"] != "post"


@pytest.mark.parametrize("key,value", [("confidence_threshold", 1.5), ("confidence_threshold", True), ("undo_seconds", 900), ("sla_minutes", 2),
                                       ("cluster_min", 1), ("archive_newsletters", "yes"), ("ops_channel", "operations"), ("inbox_secret", "short")])
def test_settings_have_ranges(env, key, value):
    _, svc = env
    with pytest.raises(ValueError):
        svc.update_setting("lena", key, value)


def test_secret_is_never_shown(env):
    _, svc = env
    svc.update_setting("lena", "inbox_secret", "a-much-longer-shared-secret")
    snap = json.dumps(svc.snapshot())
    assert "a-much-longer-shared-secret" not in snap and "demo-inbox-secret" not in snap


# ---------- the inbox in the service ----------
def test_inbox_uses_the_same_decisions_as_the_workflow(env):
    c, svc = env
    feed(c, svc, "E-01", "E-02", "E-03", "E-06", "E-13")
    got = {m["id"]: m["route"] for m in svc.list_mail("mia", limit=100)["items"]}
    assert got == {"E-01": "orders", "E-02": "review", "E-03": "review", "E-06": "quotes", "E-13": "skipped"}
    assert svc.mail_detail("mia", "E-06")["draft"]["approver"] == "lead"
    assert svc.adapters["helpdesk"].calls == [] and len(svc.adapters["gmail"].done) == 2  # two drafts saved, nothing sent


def test_mail_is_searched_filtered_and_paged(env):
    c, svc = env
    feed(c, svc, "E-01", "E-02", "E-06", "E-07", "E-08")
    assert [m["id"] for m in svc.list_mail("mia", q="po-2026-1201")["items"]] == ["E-01"]
    assert {m["id"] for m in svc.list_mail("mia", route="quotes")["items"]} == {"E-06", "E-07"}
    p = svc.list_mail("mia", limit=2, offset=2)
    assert p["total"] == 5 and len(p["items"]) == 2
    with pytest.raises(Forbidden):
        svc.list_mail("n8n")


def test_signed_webhook_once_and_refusals(env):
    c, svc = env
    c.t = ts(MAIL["E-01"]["received"]) + 60
    h, body = signed(svc, MAIL["E-01"], event="exec-1")
    assert svc.inbox_webhook(h, body)["duplicate"] is False
    assert svc.inbox_webhook(h, body)["duplicate"] is True
    with pytest.raises(PermissionError):
        svc.inbox_webhook(*signed(svc, MAIL["E-02"], secret="wrong-secret-of-some-length"))
    with pytest.raises(PermissionError):
        svc.inbox_webhook(*signed(svc, MAIL["E-02"], at=c.t - 3600))
    assert [r["outcome"] for r in svc.hooks.recent()][:2] == ["rejected", "rejected"]


def test_model_down_parks_the_mail_until_the_operator_retries(env):
    c, svc = env
    svc.adapters["claude"].recorded["E-24"] = {"error": "HTTP 529"}
    feed(c, svc, "E-24")
    for _ in range(6):
        c.t += 600
        svc.jobs.run_due()
    assert svc.mail_detail("tom", "E-24")["route"] == "error"
    from harness.inbox import RETRY_E24
    svc.adapters["claude"].recorded["E-24"] = RETRY_E24
    job = svc.jobs.list("dead")[0]["id"]
    with pytest.raises(Forbidden):
        svc.error_action("mia", job, "retry")
    svc.error_action("tom", job, "retry")
    svc.jobs.run_due()
    assert svc.mail_detail("tom", "E-24")["route"] == "orders"


# ---------- drafts ----------
def test_edit_is_rechecked_by_code(env):
    c, svc = env
    feed(c, svc, "E-08")
    v = svc.mail_version("E-08")
    with pytest.raises(ValueError, match="delivery"):
        svc.edit_draft("mia", "E-08", "Your replacement will arrive on Friday.", expect=v)
    r = svc.edit_draft("mia", "E-08", draft_text(svc, "E-08") + " Replacement: 4 boxes.", expect=v)
    assert r["warning"] and r["approver"] == "lead"  # a number that isn't in the data needs the lead
    with pytest.raises(Forbidden):
        svc.approve("mia", "E-08", expect=r["version"])


def test_approve_needs_the_current_version_and_the_right_role(env):
    c, svc = env
    feed(c, svc, "E-01", "E-06")
    v = svc.mail_version("E-01")
    with pytest.raises(Conflict):
        svc.approve("mia", "E-01", expect=v - 1)
    with pytest.raises(Forbidden):
        svc.approve("mia", "E-06", expect=svc.mail_version("E-06"))
    with pytest.raises(Forbidden):
        svc.approve("ana", "E-01", expect=v)
    svc.approve("tom", "E-06", expect=svc.mail_version("E-06"))


def test_undo_inside_the_window_and_send_after_it(env):
    c, svc = env
    feed(c, svc, "E-01", "E-07")
    svc.approve("mia", "E-01", expect=svc.mail_version("E-01"))
    svc.approve("mia", "E-07", expect=svc.mail_version("E-07"))
    c.t += 10
    svc.undo("mia", "E-01")
    c.t += 60
    svc.jobs.run_due()
    assert svc.mail_detail("mia", "E-01")["draft"]["state"] == "awaiting approval"
    assert svc.mail_detail("mia", "E-07")["draft"]["state"] == "sent"
    with pytest.raises(Conflict, match="already sent"):
        svc.undo("mia", "E-07")
    assert [c_["op"] for c_ in svc.adapters["gmail"].calls].count("draft.send") == 1


def test_bulk_approve_previews_skips_and_undoes(env):
    c, svc = env
    feed(c, svc, "E-01", "E-06", "E-07", "E-08")
    p = svc.bulk_preview("mia")
    assert {o["id"] for o in p["approve"]} == {"E-01", "E-07", "E-08"}
    assert p["skip"] == [{"id": "E-06", "why": "waits for the operations lead"}]
    svc.edit_draft("mia", "E-01", draft_text(svc, "E-01"), expect=svc.mail_version("E-01"))
    with pytest.raises(Conflict, match="preview again"):
        svc.bulk_approve("mia", p["token"])
    b = svc.bulk_approve("mia", svc.bulk_preview("mia")["token"])
    assert set(b["approved"]) == {"E-01", "E-07", "E-08"}
    u = svc.undo_batch("mia", b["batch"])
    assert set(u["undone"]) == {"E-01", "E-07", "E-08"} and u["already_sent"] == []


# ---------- review and suggestions ----------
def test_spoofs_cannot_be_accepted(env):
    c, svc = env
    feed(c, svc, "E-03")
    with pytest.raises(ValueError, match="spoof"):
        svc.resolve("tom", "E-03", "accepted", expect=svc.mail_version("E-03"))
    svc.resolve("tom", "E-03", "blocked", expect=svc.mail_version("E-03"))


def test_suggestion_learned_from_reviewers_with_what_if_and_apply(env):
    c, svc = env
    feed(c, svc, "A-01")
    svc.resolve("mia", "A-01", "accepted", expect=svc.mail_version("A-01"))
    assert svc.suggestions("tom") == []  # one accepted order is not a pattern
    feed(c, svc, "A-02")
    svc.resolve("mia", "A-02", "accepted", expect=svc.mail_version("A-02"))
    (s,) = svc.suggestions("tom")
    assert s["domain"] == "lindenhof-dental.example" and len(s["evidence"]) == 2
    wi = svc.what_if("tom", s["id"])
    assert wi["would_change"] == 2 and {c_["after"] for c_ in wi["changes"]} == {"orders"}
    with pytest.raises(Forbidden):
        svc.apply_suggestion("mia", s["id"])
    svc.apply_suggestion("tom", s["id"], name="Lindenhof Dental")
    feed(c, svc, "A-03")
    assert svc.mail_detail("tom", "A-03")["route"] == "orders"
    with pytest.raises(Conflict):
        svc.apply_suggestion("tom", s["id"])


# ---------- watches and outgoing webhooks ----------
def test_sla_and_cluster_alerts_post_once(env):
    c, svc = env
    feed(c, svc, "E-08", "A-04", "A-05")
    c.t = ts("2026-11-24T17:00:00Z")
    svc.run_watches("tom")
    svc.run_watches("tom")
    svc.jobs.run_due()
    texts = [m["text"] for m in svc.adapters["slack"].sent]
    assert sum("damaged-goods" in t for t in texts) == 1
    assert "3 of them shipped with Polar Logistics" in next(t for t in texts if "damaged-goods" in t)
    assert sum("waited" in t for t in texts) == 3  # each overdue draft once
    c.t = ts("2026-11-26T09:00:00Z")
    assert svc.complaint_clusters() == []  # outside the window


def test_outgoing_webhooks_are_signed_and_retried(env):
    c, svc = env
    sub = svc.subscribe("lena", "https://hooks.example/mail", ["review.needed"])
    svc.adapters["webhooks"].failing["https://hooks.example/mail"] = 1
    feed(c, svc, "E-02")
    c.t += 120
    svc.jobs.run_due()
    calls = svc.adapters["webhooks"].calls
    assert len(calls) == 2  # failed once, then delivered
    last = calls[-1]
    want = hmac.new(sub["secret"].encode(), (last["headers"]["X-Mailroom-Timestamp"] + "." + last["body"]).encode(), hashlib.sha256).hexdigest()
    assert last["headers"]["X-Mailroom-Signature"] == want
    with pytest.raises(ValueError):
        svc.subscribe("lena", "http://plain.example", ["review.needed"])
    with pytest.raises(Forbidden):
        svc.subscribe("tom", "https://x.example", ["review.needed"])


def test_exports_need_the_role(env):
    c, svc = env
    feed(c, svc, "E-01")
    assert svc.export_csv("tom", "mail").startswith("mail,received,from,subject")
    with pytest.raises(Forbidden):
        svc.export_csv("mia", "audit")


# ---------- the HTTP API ----------
def test_api_keys_rate_limits_and_if_match(env):
    fastapi = pytest.importorskip("fastapi")  # noqa: F841
    from fastapi.testclient import TestClient

    from harness.api import make_app

    c, svc = env
    svc.allow_user_header = False
    api = TestClient(make_app(svc))
    assert api.get("/api/inbox", headers={"X-User": "mia"}).status_code == 401
    n8n = svc.create_key("lena", "n8n", "inbox workflow")["key"]
    mia = svc.create_key("lena", "mia", "Mia's laptop")["key"]
    c.t = ts(MAIL["E-01"]["received"]) + 60
    assert api.post("/api/inbox/messages", json=MAIL["E-01"], headers={"X-API-Key": n8n}).json()["duplicate"] is False
    r = api.get("/api/inbox/E-01", headers={"X-API-Key": mia})
    etag = r.headers["etag"]
    assert api.post("/api/inbox/E-01/approve", headers={"X-API-Key": mia, "If-Match": '"0"'}).status_code == 409
    assert api.post("/api/inbox/E-01/approve", headers={"X-API-Key": mia, "If-Match": etag}).status_code == 200
    assert api.post("/api/inbox/E-01/undo", headers={"X-API-Key": mia}).status_code == 200
    svc.revoke_key("lena", 2)
    assert api.get("/api/inbox", headers={"X-API-Key": mia}).status_code == 401
    assert api.get("/api/inbox", headers={"X-API-Key": n8n}).status_code == 403  # a service account doesn't read mail
    tom = svc.create_key("lena", "tom", "Tom's laptop")["key"]
    svc.update_setting("lena", "rate_per_minute", 10)
    codes = [api.get("/api/inbox", headers={"X-API-Key": tom}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]
    c.t += 60
    assert api.get("/api/inbox", headers={"X-API-Key": tom}).status_code == 200


def test_api_webhook_refuses_forged_mail(env):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from harness.api import make_app

    c, svc = env
    api = TestClient(make_app(svc))
    c.t = ts(MAIL["E-02"]["received"]) + 60
    h, body = signed(svc, MAIL["E-02"], secret="not-the-right-secret!")
    assert api.post("/api/hooks/inbox", content=body, headers=h).status_code == 401
    h, body = signed(svc, MAIL["E-02"], event="x-1")
    assert api.post("/api/hooks/inbox", content=body, headers=h).json()["duplicate"] is False


# ---------- the recorded day ----------
def test_demo_day_is_consistent():
    svc = demo_run()
    snap = svc.snapshot()
    assert snap["audit_ok"]["ok"] and snap["schema_version"] == LATEST
    states = {m["id"]: (m.get("draft") or {}).get("state") for m in snap["mail"]}
    assert states["E-09"] == "sent" and states["E-23"] == "awaiting approval"
    assert next(s for s in snap["suggestions"])["status"] == "applied"
    assert snap["cluster_alerts"] and snap["cluster_alerts"][0]["carrier"] == "Polar Logistics"
    assert not any(c["op"] == "message.send" for c in svc.adapters["gmail"].calls)
    acts = {(a["actor"], a["action"]) for a in snap["audit"]}
    assert {("mia", "draft.undone"), ("mia", "draft.edit_refused"), ("n8n", "webhook.rejected"), ("tom", "suggestion.applied")} <= acts


def test_live_page_carries_round_two():
    """The published demo shows the new parts: rail, bulk preview, undo, learned suggestion, ops, tour, service eval."""
    from harness.replay import ROOT

    html = (ROOT / "site" / "index.html").read_text()
    for needle in ('class="rail"', "bulkPanel", "undoBar", "Learned from reviewers", "function ops()", "mailroom.tour.v2", "service-eval", "lindenhof-dental.example", "complaints.cluster"):
        assert needle in html, needle
    assert '"service": {' in html or '"service":{' in html
