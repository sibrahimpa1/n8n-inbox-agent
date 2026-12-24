"""Machine access: API keys, rate limits, webhook de-duplication and signatures for outgoing webhooks.

API keys are shown once, stored as a SHA-256 hash and can be revoked; each key acts as one user, so the
same role checks apply to a script (n8n, Make, Zapier) as to a person. Rate limits are a token
bucket per caller. Senders retry webhooks: an event is accepted once per signed body, so a retry is recorded
and ignored.
Outgoing webhooks are signed with HMAC-SHA256 over "<timestamp>.<body>" so a receiver can check them."""
import hashlib
import hmac
import secrets


def _h(key):
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    def __init__(self, store, roles, token=None):
        self.s, self.roles = store, roles
        self.token = token or secrets.token_urlsafe  # the recorded demo passes a seeded one

    def create(self, user_id, label, created_by):
        self.roles.user(user_id)  # unknown users can't get keys
        key = "mr_" + self.token(24)
        cur = self.s.x("INSERT INTO api_keys (prefix, hash, user_id, label, created_by, created_at) VALUES (?,?,?,?,?,?)",
                       (key[:7], _h(key), user_id, label, created_by, self.s.clock()))
        return {"id": cur.lastrowid, "key": key, "user": user_id, "label": label}

    def verify(self, key):
        r = self.s.x("SELECT id, user_id, revoked_at FROM api_keys WHERE hash=?", (_h(key or ""),)).fetchone()
        if r is None or r["revoked_at"]:
            return None
        self.s.x("UPDATE api_keys SET last_used_at=? WHERE id=?", (self.s.clock(), r["id"]))
        return r["user_id"]

    def revoke(self, key_id):
        return self.s.x("UPDATE api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (self.s.clock(), key_id)).rowcount == 1

    def list(self):
        return [dict(r) for r in self.s.x("SELECT id, prefix, user_id, label, created_by, created_at, last_used_at, revoked_at FROM api_keys ORDER BY id")]


class RateLimit:
    """Token bucket: `per_minute` requests a minute per caller, with bursts up to the same number."""

    def __init__(self, clock, per_minute=120):
        self.clock, self.per_minute, self.buckets = clock, per_minute, {}

    def peek(self, who):
        """Seconds to wait, without using a token."""
        tokens, at = self.buckets.get(who, (float(self.per_minute), self.clock()))
        tokens = min(float(self.per_minute), tokens + max(0.0, self.clock() - at) * self.per_minute / 60.0)
        return 0 if tokens >= 1 else round((1 - tokens) * 60.0 / self.per_minute, 1)

    def take(self, who):
        now = self.clock()
        tokens, at = self.buckets.get(who, (float(self.per_minute), now))
        if len(self.buckets) > 5000:  # callers can be IP addresses: forget the ones that are full again
            self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < 60}
        tokens = min(float(self.per_minute), tokens + max(0.0, now - at) * self.per_minute / 60.0)  # a clock set back must not lock callers out
        if tokens < 1:
            self.buckets[who] = (tokens, now)
            return round((1 - tokens) * 60.0 / self.per_minute, 1)  # seconds to wait
        self.buckets[who] = (tokens - 1, now)
        return 0


def sign(secret, timestamp, body: bytes):
    return hmac.new(secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256).hexdigest()


def event_id(provider, headers, body: bytes):
    """A hash of the signed body. Delivery-id headers are not covered by the signature, so anyone replaying a
    captured call could change them; they are not trusted here."""
    return hashlib.sha256(provider.encode() + b":" + body).hexdigest()[:32]


class WebhookLog:
    def __init__(self, store):
        self.s = store

    def log(self, source, eid, outcome, reason=None):
        self.s.x("INSERT INTO webhook_events (at, source, event_id, outcome, reason) VALUES (?,?,?,?,?)", (self.s.clock(), source, eid, outcome, reason))

    def once(self, source, eid):
        """True the first time an event id is accepted from a sender (survives restarts); a repeat is logged as duplicate."""
        if self.s.x("SELECT 1 FROM webhook_events WHERE source=? AND event_id=? AND outcome='accepted'", (source, eid)).fetchone():
            self.log(source, eid, "duplicate")
            return False
        self.log(source, eid, "accepted")
        return True

    def recent(self, limit=50):
        return [dict(r) for r in self.s.x("SELECT * FROM webhook_events ORDER BY seq DESC LIMIT ?", (limit,))]
