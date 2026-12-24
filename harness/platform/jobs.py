"""Background jobs. Enqueue with an idempotency key and the same work is never queued twice.
A worker runs due jobs; a failure is retried with exponential backoff until max_attempts, then it
is parked as dead for a person to retry or drop from the admin view. Errors that can't succeed
on retry (bad input, permission) raise Permanent and go straight to dead.

A running job holds a lease. If its process dies, the job is picked up again when the lease ends, so work
runs at least once; handlers keep their outside effects idempotent. A job that keeps killing its process
is parked after max_attempts like any other failure."""
import json
import logging
import traceback

log = logging.getLogger("jobs")


class Permanent(Exception):
    """Retrying won't help."""


class Jobs:
    def __init__(self, store, audit=None, base_delay=30.0, lease=180.0):
        self.lease = lease  # longer than any handler's own timeouts
        self.s, self.audit, self.base_delay, self.handlers = store, audit, base_delay, {}
        self.on_dead = None  # called with (job, error) when a job is parked

    def handler(self, kind):
        def wrap(fn):
            self.handlers[kind] = fn
            return fn
        return wrap

    def enqueue(self, kind, payload, key=None, max_attempts=4, delay=0.0):
        now = self.s.clock()
        with self.s.tx():
            if key:
                row = self.s.x("SELECT id, status FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                if row:
                    return {"id": row["id"], "status": row["status"], "duplicate": True}
            cur = self.s.x("INSERT INTO jobs (kind, payload, idempotency_key, status, max_attempts, run_after, created_at) VALUES (?,?,?,?,?,?,?)",
                           (kind, json.dumps(payload), key, "queued", max_attempts, now + delay, now))
            return {"id": cur.lastrowid, "status": "queued", "duplicate": False}

    def park(self, kind, payload, error, key):
        """Put something that failed elsewhere (a step inside n8n, Make or Zapier) straight into the error queue."""
        job = self.enqueue(kind, payload, key=key, max_attempts=1)
        if not job["duplicate"]:
            self.s.x("UPDATE jobs SET status='dead', last_error=? WHERE id=?", (error, job["id"]))
        return job

    def get(self, job_id):
        r = self.s.x("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return None if r is None else self._row(r)

    def _row(self, r):
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, status=None, limit=200):
        q, a = "SELECT * FROM jobs", []
        if status:
            q, a = q + " WHERE status=?", [status]
        return [self._row(r) for r in self.s.x(q + " ORDER BY id DESC LIMIT ?", a + [limit]).fetchall()]

    def counts(self):
        return {r[0]: r[1] for r in self.s.x("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def _claim(self):
        now = self.s.clock()
        with self.s.tx():
            r = self.s.x("SELECT * FROM jobs WHERE (status IN ('queued','retry') AND run_after<=?) OR (status='running' AND COALESCE(lease_until, 0)<=?) "
                         "ORDER BY run_after, id LIMIT 1", (now, now)).fetchone()
            if r is None:
                return None, None
            job = self._row(r)
            if job["status"] == "running" and job["attempts"] >= job["max_attempts"]:
                self.s.x("UPDATE jobs SET status='dead', last_error=?, lease_until=NULL WHERE id=?", ("the worker stopped while running this job", job["id"]))
                return "dead", job
            self.s.x("UPDATE jobs SET status='running', attempts=attempts+1, lease_until=? WHERE id=?", (now + self.lease, job["id"]))
            job["attempts"] += 1
            return "run", job

    def run_due(self, limit=100, stop=None):
        """Run every job that is due now. Returns what happened, for logs and tests."""
        done = []
        for _ in range(limit):
            if stop is not None and stop():
                break
            what, job = self._claim()
            if job is None:
                break
            if what == "dead":
                self._dead(job, "the worker stopped while running this job")
                done.append({"id": job["id"], "status": "dead", "error": "the worker stopped while running this job"})
            else:
                done.append(self._run(job))
        return done

    def _finish(self, job, status, **cols):
        """Close the attempt this worker holds. If the lease ran out and another worker took the job, leave it alone."""
        sets = "".join(f", {k}=?" for k in cols)
        return self.s.x(f"UPDATE jobs SET status=?, lease_until=NULL{sets} WHERE id=? AND status='running' AND attempts=?",
                        [status] + list(cols.values()) + [job["id"], job["attempts"]]).rowcount == 1

    def _dead(self, job, error):
        if self.audit:
            self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": error})
        if self.on_dead:
            self.on_dead(job, error)

    def _run(self, job):
        fn = self.handlers.get(job["kind"])
        try:
            if fn is None:
                raise Permanent(f"no handler for {job['kind']}")
            result = fn(job["payload"], job)
            self._finish(job, "done", result=json.dumps(result), last_error=None, finished_at=self.s.clock())
            log.info("job done", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"]}})
            return {"id": job["id"], "status": "done"}
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the job
            permanent = isinstance(e, Permanent) or job["attempts"] >= job["max_attempts"]
            status = "dead" if permanent else "retry"
            delay = self.base_delay * (2 ** (job["attempts"] - 1))
            error = f"{type(e).__name__}: {e}"
            mine = self._finish(job, status, last_error=error, run_after=self.s.clock() + delay)
            log.warning("job failed", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"], "status": status, "error": str(e)}})
            if status == "dead" and mine:
                if self.audit:
                    self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": str(e)})
                if self.on_dead:
                    self.on_dead(job, error)
            if not isinstance(e, (Permanent, ConnectionError, TimeoutError, RuntimeError, ValueError, KeyError)):
                log.debug(traceback.format_exc())
            return {"id": job["id"], "status": status, "error": str(e)}

    def _change(self, job_id, actor, action, sql, args):
        with self.s.tx():
            if self.s.x(sql, args).rowcount != 1:
                return False
            if self.audit:
                self.audit.record(actor, action, f"job:{job_id}")
            return True

    def retry(self, job_id, actor="system"):
        """Only a parked job can be retried. False when it isn't one."""
        return self._change(job_id, actor, "job.retry", "UPDATE jobs SET status='queued', run_after=?, attempts=0 WHERE id=? AND status='dead'", (self.s.clock(), job_id))

    def drop(self, job_id, actor="system"):
        """Only a parked job can be dropped. False when it isn't one."""
        return self._change(job_id, actor, "job.drop", "UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status='dead'", (self.s.clock(), job_id))

    def cancel(self, job_id, actor="system"):
        """Take back a job no worker has started. False once an attempt was made, because it may have had its effect."""
        return self._change(job_id, actor, "job.drop", "UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status='queued' AND attempts=0", (self.s.clock(), job_id))
