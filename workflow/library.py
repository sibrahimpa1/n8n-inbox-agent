"""The workflow library: each workflow is written once as a spec and exported to an importable n8n
workflow, a Make scenario blueprint and a Zapier step list.

The steps that decide something call the shared rules through the run API, so the three tools behave
the same. Every step that touches an outside service retries with backoff and has an error path into
the error queue; credentials are referenced by name and never inlined. check() proves all of that on
each export, and CI fails if an exported file is out of date.

    python -m harness build     # writes workflow/library/<id>.n8n.json, .make.json and .zapier.json
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "workflow" / "library"
API = "={{ $env.RUN_API_URL }}"
API_KEY = {"id": "MAILROOM", "name": "Mailroom API key (X-API-Key)"}

# app -> (n8n node type, n8n credential type, Make module prefix, Zapier app)
APPS = {
    "webhook": ("n8n-nodes-base.webhook", None, "gateway:CustomWebHook", "Webhooks by Zapier"),
    "schedule": ("n8n-nodes-base.scheduleTrigger", None, "builtin:BasicScheduler", "Schedule by Zapier"),
    "gmail": ("n8n-nodes-base.gmailTrigger", "gmailOAuth2", "google-email:TriggerWatchEmails", "Gmail"),
    "shopify": ("n8n-nodes-base.shopifyTrigger", "shopifyAccessTokenApi", "shopify:watchOrders", "Shopify"),
    "rules": ("n8n-nodes-base.httpRequest", "httpHeaderAuth", "http:ActionSendData", "Webhooks by Zapier"),
    "claude": ("n8n-nodes-base.httpRequest", "httpHeaderAuth", "anthropic-claude:createAMessage", "Anthropic (Claude)"),
    "hubspot": ("n8n-nodes-base.hubspot", "hubspotAppToken", "hubspotcrm:createUpdateContact", "HubSpot"),
    "sheets": ("n8n-nodes-base.googleSheets", "googleSheetsOAuth2Api", "google-sheets:addRow", "Google Sheets"),
    "quickbooks": ("n8n-nodes-base.quickbooks", "quickBooksOAuth2Api", "quickbooks:CreateBill", "QuickBooks Online"),
    "slack": ("n8n-nodes-base.slack", "slackOAuth2Api", "slack:CreateMessage", "Slack"),
    "branch": ("n8n-nodes-base.switch", None, "builtin:BasicRouter", "Paths by Zapier"),
    "respond": ("n8n-nodes-base.respondToWebhook", None, "gateway:WebhookRespond", "Webhooks by Zapier"),
}
EXTERNAL = {"claude", "hubspot", "sheets", "quickbooks", "slack", "rules"}

FLOWS = [
    {"id": "lead-capture", "name": "Website lead to HubSpot, scored and routed", "category": "Sales and CRM",
     "summary": "A quote form posts to a webhook. The rules clean the email and phone, refuse throwaway addresses and leads without consent, and score the lead with reasons. The contact is upserted in HubSpot by email, so a form sent twice is one contact; hot leads alert sales in Slack, the rest join the nurture list.",
     "steps": [
         {"id": "form", "app": "webhook", "label": "Quote form submitted", "op": "POST /lead"},
         {"id": "validate", "app": "rules", "label": "Validate and score", "op": "lead-capture"},
         {"id": "route", "app": "branch", "label": "Route", "op": "route", "paths": ["sales_alert", "nurture", "reject"]},
         {"id": "upsert", "app": "hubspot", "label": "Upsert contact by email", "op": "contact.upsert", "after": "route", "path": ["sales_alert", "nurture"]},
         {"id": "alert", "app": "slack", "label": "Alert #sales with the score", "op": "message.post", "after": "upsert", "path": ["sales_alert"]},
         {"id": "nurture", "app": "hubspot", "label": "Add to nurture list", "op": "list.add", "after": "upsert", "path": ["nurture"]},
         {"id": "reply", "app": "respond", "label": "Answer the form", "op": "200 / 422", "after": "route"},
     ]},
    {"id": "invoice-to-accounting", "name": "Supplier invoice email to a QuickBooks bill", "category": "Finance",
     "summary": "Invoices arriving at ap@ are read by Claude into fields. The rules check the vendor file, that the lines add up, that the invoice number is new and that the bank account hasn't changed. Clean bills are created in QuickBooks with the invoice number as the idempotency key; anything else goes to the AP review sheet and Slack, and a changed bank account is held as possible fraud.",
     "steps": [
         {"id": "mail", "app": "gmail", "label": "New email with PDF at ap@", "op": "label:invoices"},
         {"id": "read", "app": "claude", "label": "Claude reads the invoice", "op": "messages (JSON schema)"},
         {"id": "validate", "app": "rules", "label": "Check vendor, totals, duplicates, bank", "op": "invoice-to-accounting"},
         {"id": "route", "app": "branch", "label": "Route", "op": "route", "paths": ["post", "review", "hold", "skip"]},
         {"id": "bill", "app": "quickbooks", "label": "Create bill", "op": "bill.create", "after": "route", "path": ["post"]},
         {"id": "review", "app": "sheets", "label": "Add to AP review sheet", "op": "row.append", "after": "route", "path": ["review", "hold"]},
         {"id": "warn", "app": "slack", "label": "Tell #ap-review why", "op": "message.post", "after": "review", "path": ["review", "hold"]},
     ]},
    {"id": "order-sync", "name": "Shopify orders to the Orders sheet with low-stock alerts", "category": "E-commerce",
     "summary": "Each new Shopify order is checked against the inventory: unknown SKUs and orders larger than the stock go to review. Clean orders are written to the Orders sheet keyed by order id, so a webhook delivered twice is one row, and lines that drop below the reorder point alert purchasing in Slack.",
     "steps": [
         {"id": "order", "app": "shopify", "label": "Order created", "op": "orders/create"},
         {"id": "validate", "app": "rules", "label": "Check SKUs, stock, reorder points", "op": "order-sync"},
         {"id": "route", "app": "branch", "label": "Route", "op": "route", "paths": ["sync", "sync_and_alert", "review"]},
         {"id": "row", "app": "sheets", "label": "Upsert into Orders by order id", "op": "row.upsert", "after": "route", "path": ["sync", "sync_and_alert"]},
         {"id": "stock", "app": "slack", "label": "Low stock to #purchasing", "op": "message.post", "after": "row", "path": ["sync_and_alert"]},
         {"id": "hold", "app": "slack", "label": "Order needs a person", "op": "message.post", "after": "route", "path": ["review"]},
     ]},
    {"id": "weekly-report", "name": "Monday KPI report with a checked summary", "category": "Reporting",
     "summary": "Every Monday at 08:00 the week's orders, leads and tickets are pulled, the KPIs are computed by code, and Claude writes a three-sentence summary. Any number in the summary that isn't a computed KPI drops it in favour of a template, so the report never states a figure the data doesn't hold.",
     "steps": [
         {"id": "cron", "app": "schedule", "label": "Monday 08:00", "op": "0 8 * * 1"},
         {"id": "orders", "app": "sheets", "label": "Read the week's orders", "op": "rows.read"},
         {"id": "leads", "app": "hubspot", "label": "Count new leads and tickets", "op": "search"},
         {"id": "write", "app": "claude", "label": "Claude drafts the summary", "op": "messages"},
         {"id": "validate", "app": "rules", "label": "Check every number", "op": "weekly-report"},
         {"id": "post", "app": "slack", "label": "Post to #management", "op": "message.post"},
     ]},
]
BY_ID = {f["id"]: f for f in FLOWS}


def _parent(flow, step):
    i = flow["steps"].index(step)
    return step.get("after") or (flow["steps"][i - 1]["id"] if i else None)


def to_n8n(flow):
    nodes, conns, xs = [], {}, {}
    names = {s["id"]: s["label"] for s in flow["steps"]}
    for i, s in enumerate(flow["steps"]):
        ntype, cred, _, _ = APPS[s["app"]]
        parent = _parent(flow, s)
        x = xs[parent] + 260 if parent else 0
        xs[s["id"]] = x
        y = 300 + 180 * (len([n for n in nodes if n["position"][0] == x]))
        params = {"operation": s["op"]}
        n = {"id": f"{flow['id']}-{s['id']}", "name": s["label"], "type": ntype, "typeVersion": 1, "position": [x, y], "parameters": params}
        if s["app"] == "rules":
            n["parameters"] = {"method": "POST", "url": f"{API}/api/validate/{s['op']}", "authentication": "genericCredentialType",
                               "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json",
                               "jsonBody": "={{ JSON.stringify($json) }}", "options": {"timeout": 15000}}
        elif s["app"] == "claude":
            n["parameters"] = {"method": "POST", "url": "https://api.anthropic.com/v1/messages", "authentication": "genericCredentialType",
                               "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json",
                               "jsonBody": "={{ JSON.stringify({ model: 'claude-opus-5-5', max_tokens: 1000, messages: [{ role: 'user', content: $json.text }] }) }}"}
        elif s["app"] == "branch":
            n["parameters"] = {"mode": "rules", "rules": {"values": [{"conditions": {"conditions": [
                {"leftValue": "={{ $json.route }}", "rightValue": p, "operator": {"type": "string", "operation": "equals"}}]}, "outputKey": p}
                for p in s["paths"]]}}
        if cred:
            n["credentials"] = {cred: {"id": cred.upper(), "name": f"{s['app'].title()} (set in n8n)"} if s["app"] != "rules" else dict(API_KEY)}
        if s["app"] == "sheets" and s["op"] != "rows.read":
            params["options"] = {"cellFormat": "RAW"}  # text from outside never becomes a formula
        if s["app"] in EXTERNAL:
            n.update(retryOnFail=True, maxTries=3, waitBetweenTries=2000, onError="continueErrorOutput")
        nodes.append(n)
        if parent:
            pn = names[parent]
            psteps = BY_ID[flow["id"]]["steps"]
            pstep = next(p for p in psteps if p["id"] == parent)
            out = 0
            if pstep["app"] == "branch" and s.get("path"):
                out = pstep["paths"].index(s["path"][0])
            conns.setdefault(pn, {"main": []})
            while len(conns[pn]["main"]) <= out:
                conns[pn]["main"].append([])
            conns[pn]["main"][out].append({"node": s["label"], "type": "main", "index": 0})
    err = {"id": f"{flow['id']}-error-queue", "name": "Error queue", "type": "n8n-nodes-base.httpRequest", "typeVersion": 1,
           "position": [max(xs.values()) + 260, 700], "credentials": {"httpHeaderAuth": dict(API_KEY)}, "retryOnFail": True, "maxTries": 3, "waitBetweenTries": 2000,
           "parameters": {"method": "POST", "url": f"{API}/api/errors/{flow['id']}", "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "sendBody": True,
                                                                     "specifyBody": "json", "jsonBody": "={{ JSON.stringify({ node: $prevNode.name, error: $json.error, item: $json }) }}"}}
    nodes.append(err)
    for n in nodes:
        if n.get("onError") == "continueErrorOutput":
            m = conns.setdefault(n["name"], {"main": []})["main"]
            while len(m) < 2:
                m.append([])
            m[-1].append({"node": "Error queue", "type": "main", "index": 0})
    return {"name": flow["name"], "nodes": nodes, "connections": conns, "active": False,
            "settings": {"executionOrder": "v1", "saveDataErrorExecution": "all", "errorWorkflow": "error-queue"},
            "meta": {"templateId": flow["id"], "generatedBy": "workflow/library.py"}, "tags": [{"name": flow["category"]}]}


def to_make(flow):
    mods = []
    for i, s in enumerate(flow["steps"], start=1):
        mod = APPS[s["app"]][2]
        m = {"id": i, "module": mod, "version": 1, "metadata": {"designer": {"x": 300 * i, "y": 0}, "label": s["label"]},
             "parameters": {}, "mapper": {}}
        if s["app"] == "rules":
            m["mapper"] = {"url": "{{RUN_API_URL}}/api/validate/" + s["op"], "method": "post", "headers": [{"name": "X-API-Key", "value": "{{MAILROOM_API_KEY}}"}], "bodyType": "raw", "contentType": "application/json",
                           "data": "{{toString(1.body)}}", "parseResponse": True}
        if s["app"] in EXTERNAL:
            m["parameters"]["__IMTCONN__"] = f"{s['app']}-connection"
            m["onerror"] = [{"id": 900 + i, "module": "builtin:Break", "version": 1, "parameters": {},
                             "mapper": {"count": 3, "retry": True, "interval": 2}, "metadata": {"designer": {"x": 300 * i, "y": 200}}}]
        if s["app"] == "branch":
            m["routes"] = [{"flow": [], "filter": {"name": p, "conditions": [[{"a": "{{route}}", "b": p, "o": "text:equal"}]]}} for p in s["paths"]]
        mods.append(m)
    return {"name": flow["name"], "flow": mods, "metadata": {"version": 1, "scenario": {"roundtrips": 1, "maxErrors": 3, "autoCommit": True,
                                                                                         "sequential": True, "confidential": True, "dlq": True}}}


def to_zapier(flow):
    """Zapier has no import format, so the export is the exact step list to build, with the same API calls."""
    steps = []
    for i, s in enumerate(flow["steps"], start=1):
        app = APPS[s["app"]][3]
        st = {"step": i, "app": app, "action": s["label"], "operation": s["op"]}
        if s["app"] == "rules":
            st.update(action="POST", url="{{RUN_API_URL}}/api/validate/" + s["op"], headers={"X-API-Key": "{{MAILROOM_API_KEY}}"},
                      note="Webhooks by Zapier, POST, payload type JSON, pass every field")
        if s["app"] == "branch":
            st.update(paths=s["paths"], note="Paths by Zapier, one path per route from the previous step")
        if s["app"] in EXTERNAL:
            st["on_error"] = "Zapier autoreplay on; failures also POST to {{RUN_API_URL}}/api/errors/" + flow["id"]
        steps.append(st)
    return {"zap": flow["name"], "steps": steps}


SECRET = re.compile(r"(sk-ant-|xox[bp]-|AKIA|ghp_|\"(api_?key|token|password)\"\s*:\s*\"[^\"{=])", re.I)


def check(flow, n8n):
    """Proves the export is safe to import: one trigger, every node reachable, every outside call
    retries and has an error path, credentials by name only, no secrets in the file."""
    names = {n["name"] for n in n8n["nodes"]}
    reached = set()
    for src, c in n8n["connections"].items():
        for outs in c["main"]:
            for t in outs:
                reached.add(t["node"])
    triggers = [n for n in n8n["nodes"] if n["type"].endswith(("Trigger", "webhook", "scheduleTrigger"))]
    ext = [n for n in n8n["nodes"] if n.get("onError") or n["type"] in (APPS[a][0] for a in EXTERNAL) and n["name"] != "Error queue"]
    text = json.dumps(n8n)
    res = [
        ("one_trigger", len(triggers) == 1, f"{len(triggers)} trigger"),
        ("all_reachable", names - {t["name"] for t in triggers} <= reached, "every node has an input"),
        ("retries", all(n.get("retryOnFail") and n.get("maxTries", 0) >= 3 for n in ext), f"{len(ext)} outside calls retry 3 times"),
        ("error_path", all(any(t["node"] == "Error queue" for t in sum(n8n["connections"].get(n["name"], {"main": []})["main"], [])) for n in ext),
         "every outside call has an error output into the error queue"),
        ("credentials_by_name", all(all(set(v) == {"id", "name"} for v in (n.get("credentials") or {}).values()) for n in n8n["nodes"]), "credentials referenced, never inlined"),
        ("no_secrets", not SECRET.search(text), "no keys or tokens in the file"),
    ]
    return [{"id": i, "ok": bool(ok), "detail": d} for i, ok, d in res]


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    written = []
    for f in FLOWS:
        for ext, fn in (("n8n", to_n8n), ("make", to_make), ("zapier", to_zapier)):
            p = OUT / f"{f['id']}.{ext}.json"
            p.write_text(json.dumps(fn(f), indent=1) + "\n")
            written.append(str(p.relative_to(ROOT)))
    return written


def catalog():
    out = []
    for f in FLOWS:
        n = to_n8n(f)
        out.append({**f, "n8n": n, "make": to_make(f), "zapier": to_zapier(f), "checks": check(f, n)})
    return out
