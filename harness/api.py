"""The run API (FastAPI). Everyone authenticates with an API key (X-API-Key): n8n, Make and Zapier as service
accounts, people as themselves. AUTH=demo also accepts X-User, which proves nothing and is for a laptop only.
Every caller has a token-bucket rate limit. Start it with RUNS_SERVICE=1 uvicorn harness.api:app

    POST /api/validate/{flow}            the shared rules, for an HTTP step in any tool
    POST /api/runs/{flow}                run the whole workflow here, once per idempotency key
    GET  /api/runs                       paged, filter by flow, status, q
    POST /api/hooks/inbox                signed delivery of an email from n8n (HMAC, age window, once)
    GET  /api/inbox                      mail, paged, filter by route, draft state, q
    GET  /api/inbox/{mail}               one email with its decision, draft and history (ETag)
    PATCH /api/inbox/{mail}/draft        edit a reply; code re-checks it (If-Match)
    POST /api/inbox/{mail}/approve|discard|undo|resolve|ask|claim|unclaim|hand-over|let-in
    POST /api/inbox/{mail}/settle/preview, /api/inbox/{mail}/settle   an order against stock and price
    GET  /api/cases, /api/cases/{id}     every email, decision and parcel of one PO
    GET  /api/deliveries; POST /api/deliveries/{sku}/{day}/move/preview, .../move   every order that waits for it
    POST /api/deliveries/moves/{move}/undo
    GET  /api/shift; POST /api/shift/deal|away; GET /api/shift/without/{user}
    GET  /api/rules; POST /api/rules, /api/rules/test; PUT /api/rules/{id}; POST /api/rules/{id}/off|trial|live|removed
    POST /api/domains/{domain}/block|unblock
    POST /api/drafts/bulk/preview, /api/drafts/bulk, /api/drafts/bulk/{batch}/undo
    GET  /api/suggestions, /api/suggestions/{id}/what-if; POST .../apply|dismiss
    GET  /api/clusters; POST /api/watches/run
    GET  /api/errors; POST /api/errors/{job}/retry|drop
    POST /api/errors/{flow}              the error branch of an exported workflow
    GET  /api/health (the process answers), /api/ready (the database does)
    GET  /api/export/{mail|drafts|runs|errors|audit}.csv
"""
import os

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
    from fastapi.responses import JSONResponse, PlainTextResponse
    from starlette.concurrency import run_in_threadpool
    from starlette.requests import ClientDisconnect
except ImportError:
    FastAPI = None

from workflow import library

from .platform.access import RateLimit
from .platform.auth import Forbidden
from .platform.store import Conflict
from .service import DEMO_SECRET, Service

MAX_BODY = 2_000_000
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"), (b"cache-control", b"no-store"), (b"x-frame-options", b"DENY")]
CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")


class Shell:
    """Around every request: a body limit that also holds for chunked uploads, and the security headers."""

    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        extra = HEADERS + ([] if scope["path"] in ("/docs", "/redoc", "/openapi.json") else [CSP])

        async def reply(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message["headers"]}
                message["headers"] = list(message["headers"]) + [h for h in extra if h[0] not in have]
            await send(message)

        size = dict(scope["headers"]).get(b"content-length", b"0")
        if not size.isdigit() or int(size) > self.limit:
            return await JSONResponse({"detail": "The request is too large."}, 413)(scope, receive, reply)
        parts, total = [], 0
        while True:  # read here, up to the limit, then hand the whole body on
            m = await receive()
            if m["type"] == "http.disconnect":
                raise ClientDisconnect()
            parts.append(m.get("body", b""))
            total += len(parts[-1])
            if total > self.limit:
                return await JSONResponse({"detail": "The request is too large."}, 413)(scope, receive, reply)
            if not m.get("more_body"):
                break
        body, sent = b"".join(parts), []

        async def replay():
            if not sent:
                sent.append(1)
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, reply)


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Mailroom run API", version="4.0")
    app.add_middleware(Shell)
    keys_only = os.environ.get("AUTH") == "keys" or not svc.allow_user_header
    strangers = RateLimit(svc.s.clock, per_minute=30)  # refused calls, per address: guessing is slow and can't flood the audit log

    def refuse(request, status, why):
        wait = strangers.take(request.client.host if request.client else "?")
        if wait:
            raise HTTPException(429, f"Too many refused calls: try again in {wait} s.", headers={"Retry-After": str(int(wait) + 1)})
        raise HTTPException(status, why)

    def identity(request: Request, x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else None
        if x_api_key and who is None:
            refuse(request, 401, "Unknown or revoked API key.")
        if who is None and x_user and not keys_only:
            who = x_user
        if who is None:
            refuse(request, 401, "Send X-API-Key" + ("" if keys_only else " or X-User") + ".")
        if who not in svc.roles.users:
            refuse(request, 403, "Unknown user.")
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
        """The version the caller saw. Changing mail without saying which version is refused, or the last click would win."""
        v = str(if_match or "").strip()
        v = v[2:] if v.startswith("W/") else v
        v = v.strip('"')
        if not v:
            raise HTTPException(428, "Send If-Match with the version you read (the ETag of GET /api/inbox/{mail}).")
        if not v.isdigit() or len(v) > 12:
            raise HTTPException(400, "If-Match is the ETag of GET /api/inbox/{mail}.")
        return int(v)

    def obj(body, key):
        v = (body or {}).get(key)
        if v is not None and not isinstance(v, dict):
            raise HTTPException(422, f"{key} is an object")
        return v

    def text(body, key):
        v = (body or {}).get(key)
        if v is not None and not (isinstance(v, str) and len(v) <= 20000):
            raise HTTPException(422, f"{key} is text")
        return v

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/ready")
    def ready():
        try:
            schema = svc.s.schema_version()
        except Exception:  # noqa: BLE001 - whatever is wrong with the database, the answer is the same
            raise HTTPException(503, "The database does not answer.")
        return {"ready": True, "schema": schema}

    @app.get("/api/status")
    def status(who: str = Depends(identity)):
        guard(svc.roles.require, who, "audit.read")
        return {"jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "schema": svc.s.schema_version()}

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
        if keys_only and svc.s.setting("inbox_secret") == DEMO_SECRET:
            raise HTTPException(503, "Set INBOX_SECRET before taking mail: it still has the demo value.")
        if strangers.peek(request.client.host if request.client else "?"):  # refused too often: don't even write the refusal down
            refuse(request, 401, "")

        def work():
            try:
                r = svc.inbox_webhook(dict(request.headers), body)
            except PermissionError as e:
                refuse(request, 401, str(e))
            except ValueError as e:
                raise HTTPException(422, str(e))
            svc.jobs.run_due()
            return r

        return await run_in_threadpool(work)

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

    @app.post("/api/inbox/{mail}/settle/preview")
    def settle_preview(mail: str, body: dict = Body(None), who: str = Depends(identity)):
        return guard(svc.settle_preview, who, mail, obj(body, "choice"))

    @app.post("/api/inbox/{mail}/settle")
    def settle(mail: str, body: dict = Body(...), who: str = Depends(identity)):
        r = guard(svc.settle, who, mail, str(body.get("token", "")), obj(body, "choice"), text(body, "reply"))
        svc.jobs.run_due()
        return r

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
        elif action == "ask":
            r = guard(svc.ask, who, mail, text(body, "reply"), expect=match(if_match))
        elif action == "claim":
            r = guard(svc.claim, who, mail, take_over=body.get("take_over") is True)
        elif action == "unclaim":
            r = guard(svc.unclaim, who, mail)
        elif action == "hand-over":
            r = guard(svc.hand_over, who, mail, str(body.get("to", "")))
        elif action == "let-in":
            r = guard(svc.let_in, who, mail, expect=match(if_match))
        elif action == "confirm-sender":
            r = guard(svc.confirm_sender, who, mail, body.get("how"), text(body, "spoke_to"), expect=match(if_match))
        else:
            raise HTTPException(404, "approve, discard, undo, resolve, ask, claim, unclaim, hand-over, let-in or confirm-sender")
        svc.jobs.run_due()
        return r

    @app.get("/api/cases")
    def cases(who: str = Depends(identity)):
        return guard(svc.cases, who)

    @app.get("/api/cases/{cid}")
    def case(cid: str, who: str = Depends(identity)):
        return guard(svc.case, who, cid)

    @app.get("/api/deliveries")
    def deliveries(who: str = Depends(identity)):
        return guard(svc.deliveries, who)

    @app.post("/api/deliveries/moves/{move}/undo")
    def undo_move(move: str, who: str = Depends(identity)):
        return guard(svc.undo_move, who, move)

    @app.post("/api/deliveries/{sku}/{day}/move/preview")
    def move_preview(sku: str, day: str, to: str = Body(..., embed=True), who: str = Depends(identity)):
        return guard(svc.move_preview, who, sku, day, to)

    @app.post("/api/deliveries/{sku}/{day}/move")
    def move_delivery(sku: str, day: str, to: str = Body(...), token: str = Body(...), who: str = Depends(identity)):
        r = guard(svc.move_delivery, who, sku, day, to, token)
        svc.jobs.run_due()
        return r

    @app.get("/api/shift")
    def shift(who: str = Depends(identity)):
        return guard(svc.shift, who)

    @app.get("/api/shift/without/{user}")
    def shift_without(user: str, who: str = Depends(identity)):
        return guard(svc.shift, who, [user])

    @app.post("/api/shift/deal")
    def deal(token: str = Body(..., embed=True), who: str = Depends(identity)):
        return guard(svc.deal_out, who, token)

    @app.post("/api/shift/away")
    def away(user: str = Body(...), away: bool = Body(...), who: str = Depends(identity)):
        return guard(svc.set_away, who, user, away)

    @app.get("/api/rules")
    def rules(who: str = Depends(identity)):
        guard(svc._need, who, "mail.read", "rules")
        return svc.rules()

    @app.post("/api/rules/test")
    def rule_test(rule: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.rule_test, who, rule)

    @app.post("/api/rules")
    def rule_new(rule: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.save_rule, who, rule)

    @app.put("/api/rules/{rid}")
    def rule_save(rid: str, rule: dict = Body(...), if_match: str = Header(None), who: str = Depends(identity)):
        return guard(svc.save_rule, who, rule, rid, expect=match(if_match))

    @app.get("/api/rules/{rid}/versions")
    def rule_versions(rid: str, who: str = Depends(identity)):
        return guard(svc.rule_versions, who, rid)

    @app.post("/api/rules/{rid}/{state}")
    def rule_state(rid: str, state: str, who: str = Depends(identity)):
        return guard(svc.rule_state, who, rid, state)

    @app.post("/api/domains/{domain}/{what}")
    def domain(domain: str, what: str, who: str = Depends(identity)):
        if what not in ("block", "unblock"):
            raise HTTPException(404, "block or unblock")
        return guard(svc.block_domain if what == "block" else svc.unblock_domain, who, domain)

    @app.post("/api/drafts/bulk/preview")
    def bulk_preview(body: dict = Body(None), who: str = Depends(identity)):
        return guard(svc.bulk_preview, who, (body or {}).get("ids"))

    @app.post("/api/drafts/bulk")
    def bulk(token: str = Body(...), ids: list = Body(None), who: str = Depends(identity)):
        return guard(svc.bulk_approve, who, token, ids)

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

    @app.post("/api/errors/{flow}")
    def report_error(flow: str, body: dict = Body(...), who: str = Depends(identity)):
        r = guard(svc.report_error, who, flow, body.get("node"), body.get("error"), body.get("item"))
        svc.jobs.run_due()
        return r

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
        guard(svc.roles.require, who, "audit.read")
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
    def integrations(who: str = Depends(identity)):
        guard(svc.roles.require, who, "audit.read")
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
    svc = Service(Store(os.environ.get("RUNS_DB", "var/runs.db")), allow_user_header=os.environ.get("AUTH") == "demo")
    secret = os.environ.get("INBOX_SECRET")
    if secret and secret != svc.s.setting("inbox_secret"):
        if len(secret) < 16:
            raise SystemExit("INBOX_SECRET needs at least 16 characters")
        svc.s.set_setting("inbox_secret", secret)
        svc.audit.record("system", "settings.changed", "inbox_secret", {"from": "INBOX_SECRET"}, role="Service")
    return make_app(svc)


app = _service() if FastAPI and os.environ.get("RUNS_SERVICE") == "1" else None
