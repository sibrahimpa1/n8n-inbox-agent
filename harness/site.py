"""Builds the live demo, site/index.html: one self-contained page that starts where the service stands on Wednesday
at 10:15, and works on from there in the browser with the same JavaScript the service, the tests and n8n run."""
import base64
import hashlib
import json
import re
from pathlib import Path

from workflow import library

from . import evals
from .replay import DEFAULT_FAILURES, ROOT, load

WEB = ROOT / "web"
SCRIPTS = {"CORE": ROOT / "src" / "core.js", "PIPELINE": ROOT / "src" / "pipeline.js", "CASES": ROOT / "src" / "cases.js", "SHIFT": ROOT / "src" / "shift.js", "DELIVERIES": ROOT / "src" / "deliveries.js",
           "DESK": WEB / "desk.js", "ICONS": WEB / "icons.js", "WORKFLOWS": WEB / "workflows.js", "ADMIN": WEB / "admin.js", "APP": WEB / "app.js"}


def day():
    """The two sample days as the service left them, with what the admin pages show."""
    from .platform.logs import RECENT
    from .service import PERMISSIONS, demo_wednesday

    RECENT.clear()
    svc = demo_wednesday(apply=False)  # the suggestion to add a customer is still open
    snap = svc.snapshot()
    keep = ("runs", "jobs", "audit", "audit_ok", "integrations", "roles", "users", "settings", "limits", "cluster_alerts", "customers", "slack",
            "deliveries", "webhook_log", "subscriptions", "keys", "mail", "orders", "stock", "rules")
    out = {k: snap[k] for k in keep}
    out["perms"] = PERMISSIONS
    out["logs"] = [{k: v for k, v in r.items() if k != "ts"} for r in RECENT if r.get("logger") in ("jobs", "runs")][-60:]
    return out


def payload():
    wf = json.loads((ROOT / "workflow" / "inbox-agent.json").read_text())
    aft, wed = load("afternoon.json"), load("wednesday.json")
    ev = evals.run()
    ev["service"] = evals.run_service()
    return {
        "world": load("world.json"), "emails": sorted(load("emails.json") + aft["emails"] + wed["emails"], key=lambda e: (e["received"], e["id"])),
        "answers": {**load("model_replies.json"), **aft["answers"], **wed["answers"]},
        "failures": {f"{k[0]}|{k[1]}": v for k, v in DEFAULT_FAILURES.items()},
        "workflow": {"name": wf["name"], "nodes": [{"name": n["name"], "type": n["type"].split(".")[-1], "position": n["position"],
                                                    "retry": n.get("maxTries") if n.get("retryOnFail") else None,
                                                    "creds": list((n.get("credentials") or {}).keys())} for n in wf["nodes"]],
                     "connections": wf["connections"]},
        "evals": ev,
        "library": library.catalog(),
        "day": day(),
    }


def build(out=ROOT / "site" / "index.html"):
    data = json.dumps(payload(), separators=(",", ":"), sort_keys=True).replace("</", "<\\/").replace("<!--", "<\\!--")
    css = re.sub(r"url\((fonts/[\w.-]+)\)", lambda m: "url(data:font/woff2;base64," + base64.b64encode((WEB / m.group(1)).read_bytes()).decode() + ")", (WEB / "style.css").read_text())
    parts = {"CSS": css, "DATA": "window.MAILROOM = " + data + ";", **{k: p.read_text() for k, p in SCRIPTS.items()}}
    html = re.sub(r"/\*(" + "|".join(parts) + r")\*/", lambda m: parts[m.group(1)], (WEB / "index.html").read_text())
    # The page may run these scripts and nothing else, and may not call out at all.
    sha = lambda tag: " ".join("'sha256-" + base64.b64encode(hashlib.sha256(x.encode()).digest()).decode() + "'" for x in re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.S))  # noqa: E731
    policy = f"default-src 'none'; script-src {sha('script')}; style-src {sha('style')}; img-src data:; font-src data:; base-uri 'none'; form-action 'none'"
    html = html.replace("CONTENT_POLICY", policy, 1)
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
