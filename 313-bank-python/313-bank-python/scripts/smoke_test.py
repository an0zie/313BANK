#!/usr/bin/env python3
"""End-to-end check of a RUNNING 313 BANK, using only the Python standard library.

    python scripts/smoke_test.py http://localhost:8000

It signs in as two existing customers and checks health, headers, funding, payments and
idempotency. The two customers must already exist, so create them first. Two ways:

  1. Pre-create them (works everywhere, including a locked-down cloud copy):
       python -m bank313 create-user --email smoke-a@example.com --name "Smoke A"
       python -m bank313 create-user --email smoke-b@example.com --name "Smoke B"
     then:  SMOKE_PASSWORD='the password you chose' python scripts/smoke_test.py URL

  2. Or set SMOKE_EMAIL_A / SMOKE_EMAIL_B to other existing active customers (same password).

It needs ENABLE_DEMO_FUNDING=true on the target (it adds 10.00 of demo money). If funding is
off, it skips the money checks and says so. It never prints passwords.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from http.cookiejar import CookieJar

BASE = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SMOKE_URL", "http://localhost:8000")).rstrip("/")
EMAIL_A = os.environ.get("SMOKE_EMAIL_A", "smoke-a@example.com")
EMAIL_B = os.environ.get("SMOKE_EMAIL_B", "smoke-b@example.com")
PASSWORD = os.environ.get("SMOKE_PASSWORD", "")

failures = []


def check(ok, label, detail=""):
    print(("PASS  " if ok else "FAIL  ") + label + ("" if ok or not detail else f"  ({detail})"))
    if not ok:
        failures.append(label)


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.csrf = None

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(BASE + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self.csrf and method != "GET":
            request.add_header("X-CSRF-Token", self.csrf)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with self.opener.open(request, timeout=15) as response:
                raw, status, hdrs = response.read(), response.status, response.headers
        except urllib.error.HTTPError as error:
            raw, status, hdrs = error.read(), error.code, error.headers
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw
        return status, parsed, hdrs

    def sign_in(self, email):
        _, session, _ = self.call("GET", "/api/session")
        self.csrf = session["csrfToken"]
        status, body, _ = self.call("POST", "/api/login", {"email": email, "password": PASSWORD})
        if status == 200:
            self.csrf = body["csrfToken"]
        return status


def balance(client):
    return sum(w["balanceMinor"] for w in client.call("GET", "/api/wallets")[1]["wallets"])


def main():
    print(f"Smoke test against {BASE}\n")
    anon = Client()
    status, body, _ = anon.call("GET", "/health")
    check(status == 200 and body.get("status") == "ok", "/health answers ok")
    status, body, _ = anon.call("GET", "/ready")
    check(status == 200, "/ready: database reachable and migrated", str(body))
    status, _, headers = anon.call("GET", "/login")
    check(status == 200, "login page loads")
    check("default-src 'self'" in (headers.get("Content-Security-Policy") or ""), "Content-Security-Policy header present")
    check(headers.get("X-Frame-Options") == "DENY", "clickjacking protection header present")
    check(anon.call("GET", "/api/wallets")[0] == 401, "wallet API refuses anonymous callers")
    check(anon.call("POST", "/api/login", {"email": EMAIL_A, "password": "x"})[0] == 400,
          "POST without a CSRF token is refused")

    if not PASSWORD:
        print("\nSMOKE_PASSWORD is not set, so the signed-in checks are skipped (see the top of this file).")
        return finish()

    a, b = Client(), Client()
    check(a.sign_in(EMAIL_A) == 200, "customer A can sign in")
    check(b.sign_in(EMAIL_B) == 200, "customer B can sign in")
    if failures:
        return finish()

    wallet_a = a.call("GET", "/api/wallets")[1]["wallets"][0]["id"]
    before_a, before_b = balance(a), balance(b)

    status, _, _ = a.call("POST", f"/api/wallets/{wallet_a}/fund", {"amountMinor": 1000},
                          {"Idempotency-Key": "smoke-fund-" + uuid.uuid4().hex})
    if status in (403, 404):
        print("SKIP  demo funding is switched off on this target; skipping the money checks")
        return finish()
    check(status == 201, "A can add 10.00 of demo money", f"status {status}")
    check(balance(a) == before_a + 1000, "A's balance went up by exactly 10.00")

    key = "smoke-pay-" + uuid.uuid4().hex
    payload = {"senderWalletId": wallet_a, "recipientEmail": EMAIL_B, "amountMinor": 250, "description": "smoke"}
    status, first, _ = a.call("POST", "/api/transfers", payload, {"Idempotency-Key": key})
    check(status == 201, "A pays B 2.50", f"status {status}")
    status, again, _ = a.call("POST", "/api/transfers", payload, {"Idempotency-Key": key})
    check(status == 200 and again["transfer"]["id"] == first["transfer"]["id"], "repeating the same request does not pay twice")
    check(balance(a) == before_a + 1000 - 250, "A's balance is exactly 2.50 lower after one payment")
    check(balance(b) == before_b + 250, "B's balance is exactly 2.50 higher")

    huge = dict(payload, amountMinor=10**9)
    check(a.call("POST", "/api/transfers", huge, {"Idempotency-Key": "smoke-big-" + uuid.uuid4().hex})[0] in (409, 422, 400),
          "an oversized payment is refused")
    txs = a.call("GET", "/api/transactions")[1]["transactions"]
    check(any(t["amountMinor"] == 250 and t["direction"] == "DEBIT" for t in txs), "payment appears in A's history")
    finish()


def finish():
    print()
    if failures:
        print(f"{len(failures)} check(s) FAILED: " + "; ".join(failures))
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    main()
