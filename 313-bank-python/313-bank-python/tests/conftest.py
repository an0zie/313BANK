"""Test fixtures. The tests need a real, empty-ish PostgreSQL database and WILL WIPE its tables.

    TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/bank313_test pytest

Never point TEST_DATABASE_URL at a database you care about.
"""
import os

import psycopg
import pytest

from bank313 import create_app, mail
from bank313.config import Config
from bank313.db import migrate

TEST_URL = os.environ.get("TEST_DATABASE_URL")
CLEARING = "00000000-0000-0000-0000-0000000003a1"


def pytest_collection_modifyitems(config, items):
    if TEST_URL:
        return
    skip = pytest.mark.skip(reason="set TEST_DATABASE_URL to run the database tests")
    for item in items:
        item.add_marker(skip)


def make_config(**overrides):
    values = dict(database_url=TEST_URL, secret_key="t" * 40, mail_mode="memory", rate_limit=False,
                  bcrypt_rounds=4, auto_verify_email=False, show_dev_links=False, demo_funding=True)
    values.update(overrides)
    return Config(**values)


@pytest.fixture(scope="session", autouse=True)
def _migrated():
    if TEST_URL:
        migrate(TEST_URL)


@pytest.fixture(autouse=True)
def _clean():
    if not TEST_URL:
        yield
        return
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute("TRUNCATE ledger_entries, ledger_transactions, wallets, auth_tokens, "
                     "audit_events, notifications CASCADE")
        conn.execute("DELETE FROM users WHERE id <> %s", (CLEARING,))
    mail.OUTBOX.clear()
    yield


@pytest.fixture
def app():
    app = create_app(make_config())
    yield app
    app.db.close()


class Browser:
    """A tiny test browser that keeps cookies and handles the CSRF token for form posts."""

    def __init__(self, app):
        self.app = app
        self.client = app.test_client()

    def csrf(self):
        return self.client.get("/api/session").get_json()["csrfToken"]

    def post(self, path, data=None, **kw):
        data = dict(data or {})
        data.setdefault("csrf_token", self.csrf())
        return self.client.post(path, data=data, **kw)

    def api(self, method, path, body=None, key=None):
        headers = {"X-CSRF-Token": self.csrf()}
        if key:
            headers["Idempotency-Key"] = key
        return self.client.open(path, method=method, json=body, headers=headers)


@pytest.fixture
def browser(app):
    return Browser(app)


def make_user(app, email, name="Test User", password="correct horse battery", currency="EUR"):
    """Create an active user with a primary wallet (what a verified customer looks like)."""
    from bank313 import users
    from bank313.security import hash_password
    with app.db.connection() as conn:
        row = conn.execute("INSERT INTO users (name, email, password_hash, role) VALUES (%s,%s,%s,'USER') "
                           "RETURNING id", (name, email, hash_password(password, 4))).fetchone()
        users.activate(conn, row["id"])
        wallet = conn.execute("SELECT id FROM wallets WHERE owner_id=%s", (row["id"],)).fetchone()
    return {"id": row["id"], "email": email, "password": password, "wallet": str(wallet["id"])}


def login(browser, user):
    response = browser.api("POST", "/api/login", {"email": user["email"], "password": user["password"]})
    assert response.status_code == 200, response.get_data(as_text=True)


def fund(browser, user, minor, key=None):
    key = key or f"fund-{os.urandom(6).hex()}"
    response = browser.api("POST", f"/api/wallets/{user['wallet']}/fund", {"amountMinor": minor}, key=key)
    assert response.status_code in (200, 201), response.get_data(as_text=True)


def balance(app, wallet_id):
    from bank313 import ledger
    with app.db.connection() as conn:
        return ledger.wallet_balance(conn, wallet_id)
