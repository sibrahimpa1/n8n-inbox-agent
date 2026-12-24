"""Builds the live demo, site/index.html: one self-contained page with the
fixtures, the workflow graph, the eval results and the same core.js and
pipeline.js the tests run."""
import json
from pathlib import Path

from . import evals
from workflow import library

from .replay import DEFAULT_FAILURES, ROOT, load

WEB = ROOT / "web"


def runs_payload():
    """A recorded morning of the run API, plus a tamper drill on a copy of its audit log."""
    from .platform.audit import Audit
    from .platform.logs import RECENT
    from .platform.store import Store
    from .service import PERMISSIONS, demo_run

    RECENT.clear()
    svc = demo_run()
    snap = svc.snapshot()
    copy = Store()
    svc.s.db.backup(copy.db)
    copy.x("UPDATE audit SET detail='{\"edited\": \"later\"}' WHERE seq=?", (4,))
    snap["tamper"] = {"edited": 4, **Audit(copy).verify()}
    snap["perms"] = PERMISSIONS
    snap["logs"] = [{k: v for k, v in r.items() if k != "ts"} for r in RECENT if r.get("logger") in ("jobs", "runs")][-60:]
    keep = ("runs", "jobs", "job_counts", "audit", "audit_ok", "integrations", "roles", "users", "settings", "limits", "tamper", "perms", "logs",
            "suggestions", "cluster_alerts", "batches", "customers", "slack", "deliveries", "webhook_log", "subscriptions", "keys", "schema_version", "event_types")
    snap = {k: snap[k] for k in keep}
    snap["mail_states"] = {m["id"]: {"route": m["route"], "status": m["status"], "draft": (m.get("draft") or {}).get("state"),
                                     "by": (m.get("draft") or {}).get("approved_by"), "resolved": m.get("resolved")} for m in svc.snapshot()["mail"]}
    return snap


def payload():
    wf = json.loads((ROOT / "workflow" / "inbox-agent.json").read_text())
    from .inbox import RETRY_E24

    retry = dict(load("model_replies.json")["E-20"])
    retry.update(RETRY_E24)
    ev = evals.run()
    sv = evals.run_service()
    ev["service"] = sv
    aft = load("afternoon.json")
    emails = sorted(load("emails.json") + aft["emails"], key=lambda e: (e["received"], e["id"]))
    recorded = dict(load("model_replies.json"), **aft["recorded"])
    return {
        "world": load("world.json"), "emails": emails, "recorded": recorded, "morning": [e["id"] for e in load("emails.json")],
        "retry": {"E-24": retry},
        "failures": {f"{k[0]}|{k[1]}": v for k, v in DEFAULT_FAILURES.items()},
        "workflow": {"name": wf["name"], "nodes": [{"name": n["name"], "type": n["type"].split(".")[-1], "position": n["position"],
                                                    "retry": n.get("maxTries") if n.get("retryOnFail") else None,
                                                    "creds": list((n.get("credentials") or {}).keys())} for n in wf["nodes"]],
                     "connections": wf["connections"]},
        "evals": ev,
        "library": library.catalog(),
        "runs": runs_payload(),
    }


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":")).replace("</", "<\\/")
    html = (html.replace("/*CSS*/", (WEB / "style.css").read_text())
                .replace("/*DATA*/", "window.MAILROOM = " + data + ";")
                .replace("/*CORE*/", (ROOT / "src" / "core.js").read_text())
                .replace("/*PIPELINE*/", (ROOT / "src" / "pipeline.js").read_text())
                .replace("/*LIBRARY*/", (WEB / "library.js").read_text())
                .replace("/*APP*/", (WEB / "app.js").read_text()))
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
