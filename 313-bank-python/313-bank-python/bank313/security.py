"""Passwords, one-time tokens, and a simple rate limiter."""
import base64
import hashlib
import hmac
import secrets
import threading
import time
from functools import lru_cache

import bcrypt


def _prehash(password):
    # bcrypt only reads the first 72 bytes. Hashing first means long passwords
    # are used in full and never silently cut short.
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password, rounds=12):
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(rounds)).decode("ascii")


def verify_password(password, hashed):
    try:
        return bcrypt.checkpw(_prehash(password), hashed.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False


@lru_cache(maxsize=4)
def dummy_hash(rounds):
    """A real hash we compare against when the email is unknown, so an unknown
    email and a wrong password take the same time."""
    return hash_password("this-is-not-anyones-password", rounds)


def new_token():
    """Returns (raw token to send to the user, digest to store in the database)."""
    raw = secrets.token_urlsafe(32)
    return raw, token_digest(raw)


def token_digest(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def same_secret(a, b):
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class RateLimiter:
    """Allows `limit` hits per `window` seconds per key. Lives in this process's
    memory, so with several copies of the app each one counts separately:
    for a real deployment also limit at the load balancer or ingress."""

    def __init__(self):
        self._hits = {}
        self._lock = threading.Lock()

    def allow(self, key, limit, window):
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._hits.get(key, []) if now - t < window]
            allowed = len(recent) < limit
            if allowed:
                recent.append(now)
            self._hits[key] = recent
            if len(self._hits) > 20_000:       # keep memory bounded
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < window}
            return allowed
