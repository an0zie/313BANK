import re

from bank313 import mail

from conftest import Browser, make_user


def register(browser, email="ada@example.com", password="correct horse battery"):
    return browser.post("/register", {"name": "Ada Obi", "email": email, "password": password,
                                      "accepted_terms": "on"})


def test_pages_render(browser):
    for path in ("/login", "/register", "/forgot-password"):
        assert browser.client.get(path).status_code == 200
    assert browser.client.head("/login").status_code == 200


def test_register_verify_login(app, browser):
    response = register(browser)
    assert response.status_code == 200
    sent = [m for m in mail.OUTBOX if m["to"] == "ada@example.com"]
    assert len(sent) == 1
    token = re.search(r"verify-email\?token=([\w-]+)", sent[0]["body"]).group(1)

    # cannot sign in before confirming the address
    assert browser.api("POST", "/api/login", {"email": "ada@example.com",
                                              "password": "correct horse battery"}).status_code == 401
    # a GET must not consume the token (mail scanners open links)
    assert browser.client.get(f"/verify-email?token={token}").status_code == 200
    assert browser.post("/verify-email", {"token": token}).status_code in (200, 302)
    assert browser.api("POST", "/api/login", {"email": "ada@example.com",
                                              "password": "correct horse battery"}).status_code == 200
    wallets = browser.client.get("/api/wallets").get_json()["wallets"]
    assert len(wallets) == 1 and wallets[0]["isPrimary"]


def test_token_is_single_use(app, browser):
    register(browser)
    token = re.search(r"token=([\w-]+)", mail.OUTBOX[-1]["body"]).group(1)
    browser.post("/verify-email", {"token": token})
    again = browser.post("/verify-email", {"token": token})
    assert b"invalid" in again.data.lower() or b"expired" in again.data.lower()


def test_no_account_enumeration(app, browser):
    make_user(app, "taken@example.com")
    a = register(browser, "taken@example.com")
    b = register(Browser(app), "fresh@example.com")
    assert a.status_code == b.status_code
    strip = lambda r: re.sub(rb"\s+", b" ", re.sub(rb'value="[^"]*"', b"", r.data))  # noqa: E731
    assert strip(a) == strip(b)
    # the owner of the existing address is told by email instead
    assert any(m["to"] == "taken@example.com" for m in mail.OUTBOX)


def test_wrong_password_and_unknown_user_look_the_same(app, browser):
    make_user(app, "bob@example.com")
    one = browser.api("POST", "/api/login", {"email": "bob@example.com", "password": "nope-nope-nope"})
    two = browser.api("POST", "/api/login", {"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert one.status_code == two.status_code == 401
    assert one.get_json() == two.get_json()


def test_weak_password_rejected(browser):
    assert b"at least" in register(browser, password="short").data.lower()


def test_csrf_required(app, browser):
    make_user(app, "carl@example.com")
    response = browser.client.post("/api/login", json={"email": "carl@example.com", "password": "x"})
    assert response.status_code == 400
    assert browser.client.post("/login", data={"email": "carl@example.com", "password": "x"}).status_code == 400


def test_protected_pages_redirect(browser):
    for path in ("/", "/accounts", "/payments", "/transactions", "/admin"):
        response = browser.client.get(path)
        assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert browser.client.get("/api/wallets").status_code == 401


def test_open_redirect_blocked(app, browser):
    make_user(app, "dana@example.com")
    response = browser.post("/login?next=https://evil.example/", {"email": "dana@example.com",
                                                                  "password": "correct horse battery"})
    assert response.status_code == 302 and "evil.example" not in response.headers["Location"]


def test_password_reset_ends_old_sessions(app, browser):
    user = make_user(app, "eve@example.com")
    other = Browser(app)
    other.api("POST", "/api/login", {"email": user["email"], "password": user["password"]})
    assert other.client.get("/api/wallets").status_code == 200

    browser.post("/forgot-password", {"email": "eve@example.com"})
    token = re.search(r"token=([\w-]+)", mail.OUTBOX[-1]["body"]).group(1)
    browser.post("/reset-password", {"token": token, "password": "a brand new passphrase"})
    assert other.client.get("/api/wallets").status_code == 401        # old session is dead
    assert browser.api("POST", "/api/login", {"email": "eve@example.com",
                                              "password": "a brand new passphrase"}).status_code == 200


def test_reset_request_does_not_reveal_accounts(app, browser):
    a = browser.post("/forgot-password", {"email": "nobody@example.com"})
    make_user(app, "real@example.com")
    b = browser.post("/forgot-password", {"email": "real@example.com"})
    assert a.status_code == b.status_code


def test_rate_limit(app):
    from dataclasses import replace
    from bank313 import create_app
    limited = create_app(replace(app.bank_config, rate_limit=True))
    try:
        b = Browser(limited)
        codes = [b.api("POST", "/api/login", {"email": "x@example.com", "password": "bad-password"}).status_code
                 for _ in range(12)]
        assert 429 in codes and codes[0] == 401
    finally:
        limited.db.close()


def test_security_headers_and_no_inline_code(browser):
    response = browser.client.get("/login")
    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"
    html = response.get_data(as_text=True)
    assert "style=" not in html and "<script>" not in html and "onclick" not in html


def test_ops_endpoints(browser):
    assert browser.client.get("/health").get_json()["status"] == "ok"
    assert browser.client.get("/ready").status_code == 200
    metrics = browser.client.get("/metrics")
    assert metrics.status_code == 200 and b"http_requests_total" in metrics.data
