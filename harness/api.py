"""The run API (FastAPI). n8n, Make and Zapier authenticate as service accounts; people use X-User
(swap for your SSO). Start it with RUNS_SERVICE=1 uvicorn harness.api:app

    POST /api/validate/{flow}   the shared rules, for an HTTP step in any tool
    POST /api/runs/{flow}       run the whole workflow here, once per idempotency key
    GET  /api/errors            the error queue; POST /api/errors/{job}/retry|drop
"""
import os

try:
    from fastapi import Body, FastAPI, Header, HTTPException
except ImportError:
    FastAPI = None

from workflow import library

from .platform.auth import Forbidden
from .service import Service


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Workflow run API", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify()}

    @app.get("/api/flows")
    def flows():
        return [{k: f[k] for k in ("id", "name", "category", "summary")} for f in library.FLOWS]

    @app.get("/api/flows/{flow}/{fmt}")
    def export(flow: str, fmt: str):
        f = library.BY_ID.get(flow)
        fn = {"n8n": library.to_n8n, "make": library.to_make, "zapier": library.to_zapier}.get(fmt)
        if not f or not fn:
            raise HTTPException(404, "Unknown flow or format (n8n, make, zapier).")
        return fn(f)

    @app.post("/api/validate/{flow}")
    def validate(flow: str, payload: dict = Body(...), x_user: str = Header(...)):
        return guard(svc.validate, x_user, flow, payload)

    @app.post("/api/runs/{flow}")
    def start(flow: str, payload: dict = Body(...), x_user: str = Header(...)):
        r = guard(svc.start, x_user, flow, payload, x_user)
        svc.jobs.run_due()
        return r

    @app.get("/api/runs")
    def runs(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "run.read")
        return svc.snapshot()["runs"]

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "run.read")
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "retry or drop")
        return guard(svc.error_action, x_user, job_id, what)

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "audit.read")
        return {"verify": svc.audit.verify(), "entries": svc.audit.entries()}

    @app.put("/api/settings/{key}")
    def setting(key: str, value=Body(..., embed=True), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, key, value)
        return {key: svc.s.setting(key)}

    @app.get("/api/integrations")
    def integrations():
        return svc.integrations()

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "errors.manage")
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
