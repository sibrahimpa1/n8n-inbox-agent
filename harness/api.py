"""The run API (FastAPI). n8n, Make and Zapier authenticate with API keys (X-API-Key) as service
accounts; people use X-User until SSO is wired in (AUTH=keys turns X-User off). Every caller has a
token-bucket rate limit. Start it with RUNS_SERVICE=1 uvicorn harness.api:app

    POST /api/validate/{flow}            the shared rules, for an HTTP step in any tool
    POST /api/runs/{flow}                run the whole workflow here, once per idempotency key
    GET  /api/runs                       paged, filter by flow, status, q
    POST /api/hooks/inbox                signed delivery of an email from n8n (HMAC, age window, once)
    GET  /api/inbox                      mail, paged, filter by route, draft state, q
    GET  /api/inbox/{mail}               one email with its decision, draft and history (ETag)
    PATCH /api/inbox/{mail}/draft        edit a reply; code re-checks it (If-Match)
    POST /api/inbox/{mail}/approve|discard|undo|resolve
    POST /api/drafts/bulk/preview, /api/drafts/bulk, /api/drafts/bulk/{batch}/undo
    GET  /api/suggestions, /api/suggestions/{id}/what-if; POST .../apply|dismiss
    GET  /api/clusters; POST /api/watches/run
    GET  /api/errors; POST /api/errors/{job}/retry|drop
    GET  /api/export/{mail|drafts|runs|errors|audit}.csv
"""
import os

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
    from fastapi.responses import JSONResponse, PlainTextResponse
except ImportError:
    FastAPI = None

from workflow import library

from .platform.auth import Forbidden
from .platform.store import Conflict
from .service import Service


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Mailroom run API", version="3.0")
    keys_only = os.environ.get("AUTH") == "keys" or not svc.allow_user_header

    def identity(x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else None
        if x_api_key and who is None:
            raise HTTPException(401, "Unknown or revoked API key.")
        if who is None and x_user and not keys_only:
            who = x_user
        if who is None:
            raise HTTPException(401, "Send X-API-Key" + ("" if keys_only else " or X-User") + ".")
        if who not in svc.roles.users:
            raise HTTPException(403, "Unknown user.")
        wait = svc.limits.take(who)
        if wait:
            raise HTTPException(429, f"Rate limit: try again in {wait} s.", headers={"Retry-After": str(int(wait) + 1)})
        return who

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except Conflict as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(422, str(e))

    def match(if_match):
        return None if if_match in (None, "", "*") else int(str(if_match).strip('"W/'))

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "schema": svc.s.schema_version()}

    @app.get("/api/flows")
    def flows():
        return [{k: f[k] for k in ("id", "name", "category", "summary")} for f in library.FLOWS]

    @app.get("/api/flows/{flow}/{fmt}")
    def export_flow(flow: str, fmt: str):
        f = library.BY_ID.get(flow)
        fn = {"n8n": library.to_n8n, "make": library.to_make, "zapier": library.to_zapier}.get(fmt)
        if not f or not fn:
            raise HTTPException(404, "Unknown flow or format (n8n, make, zapier).")
        return fn(f)

    @app.post("/api/validate/{flow}")
    def validate(flow: str, payload: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.validate, who, flow, payload)

    @app.post("/api/runs/{flow}")
    def start(flow: str, payload: dict = Body(...), who: str = Depends(identity)):
        r = guard(svc.start, who, flow, payload, who)
        svc.jobs.run_due()
        return r

    @app.get("/api/runs")
    def runs(flow: str = None, status: str = None, q: str = None, limit: int = 25, offset: int = 0, who: str = Depends(identity)):
        return guard(svc.list_runs, who, flow=flow, status=status, q=q, limit=limit, offset=offset)

    # ---------- the inbox ----------
    @app.post("/api/hooks/inbox")
    async def inbox_hook(request: Request):
        body = await request.body()
        try:
            r = svc.inbox_webhook(dict(request.headers), body)
        except PermissionError as e:
            raise HTTPException(401, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        svc.jobs.run_due()
        return r

    @app.post("/api/inbox/messages")
    def receive(email: dict = Body(...), who: str = Depends(identity)):
        r = guard(svc.receive, who, email)
        svc.jobs.run_due()
        return r

    @app.get("/api/inbox")
    def inbox(route: str = None, state: str = None, q: str = None, limit: int = 25, offset: int = 0, who: str = Depends(identity)):
        return guard(svc.list_mail, who, route=route, state=state, q=q, limit=limit, offset=offset)

    @app.get("/api/inbox/{mail}")
    def mail(mail: str, who: str = Depends(identity)):
        r = guard(svc.mail_detail, who, mail)
        return JSONResponse(r, headers={"ETag": f'"{r["version"]}"'})

    @app.patch("/api/inbox/{mail}/draft")
    def edit(mail: str, text: str = Body(..., embed=True), if_match: str = Header(None), who: str = Depends(identity)):
        return guard(svc.edit_draft, who, mail, text, expect=match(if_match))

    @app.post("/api/inbox/{mail}/{action}")
    def act(mail: str, action: str, body: dict = Body(None), if_match: str = Header(None), who: str = Depends(identity)):
        body = body or {}
        if action == "approve":
            r = guard(svc.approve, who, mail, expect=match(if_match))
        elif action == "discard":
            r = guard(svc.discard, who, mail, expect=match(if_match))
        elif action == "undo":
            r = guard(svc.undo, who, mail)
        elif action == "resolve":
            r = guard(svc.resolve, who, mail, body.get("outcome"), body.get("note", ""), expect=match(if_match))
        else:
            raise HTTPException(404, "approve, discard, undo or resolve")
        svc.jobs.run_due()
        return r

    @app.post("/api/drafts/bulk/preview")
    def bulk_preview(body: dict = Body(None), who: str = Depends(identity)):
        return guard(svc.bulk_preview, who, (body or {}).get("ids"))

    @app.post("/api/drafts/bulk")
    def bulk(token: str = Body(..., embed=True), who: str = Depends(identity)):
        return guard(svc.bulk_approve, who, token)

    @app.post("/api/drafts/bulk/{batch}/undo")
    def bulk_undo(batch: str, who: str = Depends(identity)):
        return guard(svc.undo_batch, who, batch)

    @app.get("/api/suggestions")
    def suggestions(who: str = Depends(identity)):
        return guard(svc.suggestions, who)

    @app.get("/api/suggestions/{sid}/what-if")
    def what_if(sid: str, name: str = None, who: str = Depends(identity)):
        return guard(svc.what_if, who, sid, name)

    @app.post("/api/suggestions/{sid}/{action}")
    def suggestion(sid: str, action: str, body: dict = Body(None), who: str = Depends(identity)):
        if action == "apply":
            return guard(svc.apply_suggestion, who, sid, (body or {}).get("name"))
        if action == "dismiss":
            return guard(svc.dismiss_suggestion, who, sid)
        raise HTTPException(404, "apply or dismiss")

    @app.get("/api/clusters")
    def clusters(who: str = Depends(identity)):
        guard(svc._need, who, "mail.read", "clusters")
        return svc.complaint_clusters()

    @app.post("/api/watches/run")
    def watches(who: str = Depends(identity)):
        r = guard(svc.run_watches, who)
        svc.jobs.run_due()
        return r

    # ---------- operations ----------
    @app.get("/api/errors")
    def errors(who: str = Depends(identity)):
        guard(svc.roles.require, who, "run.read")
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, who: str = Depends(identity)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "retry or drop")
        r = guard(svc.error_action, who, job_id, what)
        svc.jobs.run_due()
        return r

    @app.get("/api/audit")
    def audit(who: str = Depends(identity)):
        guard(svc.roles.require, who, "audit.read")
        return {"verify": svc.audit.verify(), "entries": svc.audit.entries()}

    @app.get("/api/settings")
    def settings(who: str = Depends(identity)):
        return svc.settings()

    @app.put("/api/settings/{key}")
    def setting(key: str, value=Body(..., embed=True), who: str = Depends(identity)):
        return guard(svc.update_setting, who, key, value)

    @app.get("/api/webhooks")
    def webhooks(who: str = Depends(identity)):
        guard(svc._need, who, "webhooks.manage", "webhooks")
        return svc.subscriptions()

    @app.post("/api/webhooks")
    def subscribe(url: str = Body(...), events: list = Body(...), who: str = Depends(identity)):
        return guard(svc.subscribe, who, url, events)

    @app.delete("/api/webhooks/{sub_id}")
    def unsubscribe(sub_id: int, who: str = Depends(identity)):
        guard(svc.unsubscribe, who, sub_id)
        return {"removed": sub_id}

    @app.get("/api/keys")
    def keys(who: str = Depends(identity)):
        guard(svc._need, who, "keys.manage", "keys")
        return svc.keys.list()

    @app.post("/api/keys")
    def create_key(user: str = Body(...), label: str = Body(...), who: str = Depends(identity)):
        return guard(svc.create_key, who, user, label)

    @app.delete("/api/keys/{key_id}")
    def revoke_key(key_id: int, who: str = Depends(identity)):
        guard(svc.revoke_key, who, key_id)
        return {"revoked": key_id}

    @app.get("/api/export/{what}.csv")
    def export(what: str, who: str = Depends(identity)):
        return PlainTextResponse(guard(svc.export_csv, who, what), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{what}.csv"'})

    @app.get("/api/integrations")
    def integrations():
        return svc.integrations()

    @app.get("/api/logs")
    def logs(who: str = Depends(identity)):
        guard(svc.roles.require, who, "errors.manage")
        return list(RECENT)[-200:]

    app.state.service = svc
    return app


def _service():
    import sys

    from .platform import logs
    from .platform.store import Store

    logs.setup(stream=sys.stdout)
    return make_app(Service(Store(os.environ.get("RUNS_DB", "var/runs.db"))))


app = _service() if FastAPI and os.environ.get("RUNS_SERVICE") == "1" else None
