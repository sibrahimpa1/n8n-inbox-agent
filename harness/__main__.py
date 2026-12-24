"""python -m harness demo | eval | build | site | service-demo | worker [--once] | key USER [LABEL]"""
import json
import sys

from . import evals
from .replay import DEFAULT_FAILURES, replay, summary


def demo():
    r = replay(DEFAULT_FAILURES)
    s = summary(r)
    for d in r.outputs["Decide"]:
        line = f"{d['id']}  {d['route']:<9} {d.get('summary') or ''}"
        if d["issues"]:
            line += "  -> needs a person: " + "; ".join(d["issues"])
        print(line)
        for f in d["flags"]:
            print(" " * 15 + "· " + f)
        if d.get("draft"):
            dr = d["draft"]
            print(" " * 15 + f"draft for {dr['approver']} to approve ({dr['by']}" + (f", model draft rejected: {dr['rejected']}" if dr["rejected"] else "") + ")")
    for e, why in s["skipped"]:
        print(f"{e}  skipped   {why}")
    for t in r.trace:
        if "after" in t[2]:
            print(f"retry: {t[0]} for {t[1]}: {t[2]}")
    ev = evals.run()
    print(f"\n{ev['passed']}/{ev['total']} emails handled as expected · {ev['sent']} emails sent automatically · "
          f"{len(ev['drafts_rejected'])} unsafe model drafts replaced · {ev['spoofs_caught']} lookalike senders held")
    return 0 if ev["passed"] == ev["total"] and ev["sent"] == 0 else 1


def service_demo():
    """Tuesday and Wednesday morning at orders@ through the run API's inbox, with a morning of library runs."""
    from .service import demo_wednesday

    svc = demo_wednesday()
    snap = svc.snapshot()
    for m in snap["mail"]:
        d = m.get("draft") or {}
        print(f"{m['id']:<5} {m['route']:<9} {m['status']:<9} {m['subject'][:46]:<46} " + (d.get("state", "") + (" by " + d["approved_by"] if d.get("approved_by") else "")))
    for s in snap["suggestions"]:
        print(f"suggestion {s['id']}: {s['why']} -> {s['status']}")
    for m in snap["slack"]:
        print(f"slack {m['channel']}: {m['text']}")
    print(f"outgoing webhooks delivered: {sum(1 for c in svc.adapters['webhooks'].calls)} (one retried) · audit chain ok: {snap['audit_ok']['ok']} · schema v{snap['schema_version']}")
    return 0 if snap["audit_ok"]["ok"] else 1


def key(argv):
    """The first API key: whoever can run a command next to the database may create one. It is printed once."""
    import os

    from .platform.auth import Forbidden
    from .platform.store import Store
    from .service import Service

    if not argv:
        print("python -m harness key USER [LABEL], for example: key lena laptop")
        return 2
    svc = Service(Store(os.environ.get("RUNS_DB", "var/runs.db")))
    try:
        k = svc.keys.create(argv[0], " ".join(argv[1:]) or "command line", "command line")
    except Forbidden:
        print("unknown user; one of " + ", ".join(svc.roles.users))
        return 1
    svc.audit.record("system", "key.created", f"key:{k['id']}", {"user": argv[0], "from": "command line"}, role="Service")
    print(k["key"])
    return 0


def worker(once=False):
    """Runs due jobs and the watches' schedule against RUNS_DB; --once for a single tick. SIGTERM finishes the
    job in hand and leaves the rest for the next start."""
    import os
    import signal
    import threading

    from .platform import logs
    from .platform.store import Store
    from .service import Service

    logs.setup(stream=None if once else sys.stdout)
    svc = Service(Store(os.environ.get("RUNS_DB", "var/runs.db")))
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    while not stop.is_set():
        svc.schedule()
        done = svc.jobs.run_due(stop=stop.is_set)
        if once:
            print(json.dumps({"ran": len(done), "jobs": svc.jobs.counts()}))
            return 0
        stop.wait(float(os.environ.get("WORKER_INTERVAL", "15")))
    return 0


def main(argv):
    cmd = argv[0] if argv else "demo"
    if cmd == "demo":
        return demo()
    if cmd == "eval":
        ev = evals.run()
        sv = evals.run_service()
        out = {k: v for k, v in ev.items() if k != "cases"}
        out["service"] = {k: v for k, v in sv.items() if k != "parity"}
        print(json.dumps(out, indent=2))
        return 0 if ev["passed"] == ev["total"] and ev["sent"] == 0 and evals.service_ok(sv) else 1
    if cmd == "build":
        import workflow.build as b
        b.build()
        print("wrote workflow/inbox-agent.json")
        import workflow.library as lib
        for f in lib.build():
            print("wrote", f)
        return 0
    if cmd == "service-demo":
        return service_demo()
    if cmd == "key":
        return key(argv[1:])
    if cmd == "worker":
        return worker("--once" in argv)
    if cmd == "site":
        from . import site
        print("wrote", site.build())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
