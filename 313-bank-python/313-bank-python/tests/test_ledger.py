import threading
import uuid

import psycopg
import pytest

from bank313 import ledger

from conftest import TEST_URL, Browser, balance, fund, login, make_user


@pytest.fixture
def two(app):
    a = make_user(app, "alice@example.com", "Alice")
    b = make_user(app, "bob@example.com", "Bob")
    ba = Browser(app)
    login(ba, a)
    fund(ba, a, 100_00)
    return a, b, ba


def send(browser, sender, to, minor, key=None):
    return browser.api("POST", "/api/transfers", {"senderWalletId": sender["wallet"], "recipientEmail": to,
                                                  "amountMinor": minor, "description": "test"},
                       key=key or uuid.uuid4().hex)


def test_funding_creates_money_from_clearing_wallet(app, two):
    a, _, _ = two
    assert balance(app, a["wallet"]) == 100_00
    with app.db.connection() as conn:
        report = ledger.integrity_report(conn)
    assert all(r["net_minor"] == 0 for r in report)


def test_transfer_moves_money(app, two):
    a, b, ba = two
    assert send(ba, a, b["email"], 25_50).status_code == 201
    assert balance(app, a["wallet"]) == 74_50
    assert balance(app, b["wallet"]) == 25_50


def test_insufficient_funds(app, two):
    a, b, ba = two
    response = send(ba, a, b["email"], 100_01)
    assert response.status_code == 409
    assert balance(app, a["wallet"]) == 100_00


@pytest.mark.parametrize("amount", [0, -5, 1.5, "abc", None, 10**12])
def test_bad_amounts(two, amount):
    a, b, ba = two
    assert send(ba, a, b["email"], amount).status_code in (400, 422)


def test_unknown_and_unavailable_recipients_get_the_same_answer(app, two):
    a, b, ba = two
    with app.db.connection() as conn:       # a registered customer who never confirmed their email
        conn.execute("INSERT INTO users (name, email, password_hash) VALUES ('Pending', 'pending@example.com', 'x')")
    unknown = send(ba, a, "nobody@example.com", 100)
    pending = send(ba, a, "pending@example.com", 100)
    assert unknown.status_code == pending.status_code == 422
    assert unknown.get_json()["error"] == pending.get_json()["error"]     # nothing to learn about who exists
    assert send(ba, a, a["email"], 100).status_code in (400, 422)                # paying yourself is refused


def test_cannot_spend_from_someone_elses_wallet(app, two):
    a, b, ba = two
    bb = Browser(app)
    login(bb, b)
    response = bb.api("POST", "/api/transfers", {"senderWalletId": a["wallet"], "recipientEmail": b["email"],
                                                 "amountMinor": 100}, key="steal-key-0000000001")
    assert response.status_code in (403, 404, 422)
    assert balance(app, a["wallet"]) == 100_00


def test_cannot_fund_someone_elses_wallet(app, two):
    a, b, _ = two
    bb = Browser(app)
    login(bb, b)
    response = bb.api("POST", f"/api/wallets/{a['wallet']}/fund", {"amountMinor": 500}, key="fund-other-0000000001")
    assert response.status_code in (403, 404)
    assert balance(app, a["wallet"]) == 100_00


def test_idempotent_replay(app, two):
    a, b, ba = two
    first = send(ba, a, b["email"], 10_00, key="same-key-000000000001")
    second = send(ba, a, b["email"], 10_00, key="same-key-000000000001")
    assert first.status_code == 201 and second.status_code == 200
    assert second.get_json()["transfer"]["reused"] is True
    assert balance(app, a["wallet"]) == 90_00


def test_key_reuse_with_different_request_is_refused(app, two):
    a, b, ba = two
    send(ba, a, b["email"], 10_00, key="reuse-key-00000000001")
    assert send(ba, a, b["email"], 20_00, key="reuse-key-00000000001").status_code == 422
    assert balance(app, a["wallet"]) == 90_00


def test_missing_idempotency_key(two):
    a, b, ba = two
    assert ba.api("POST", "/api/transfers", {"senderWalletId": a["wallet"], "recipientEmail": b["email"],
                                             "amountMinor": 100}).status_code in (400, 422)


def test_concurrent_transfers_never_overspend(app, two):
    a, b, ba = two                          # alice has 100.00, ten threads each try to send 30.00
    results = []

    def run():
        client = Browser(app)
        login(client, a)
        results.append(send(client, a, b["email"], 30_00).status_code)

    threads = [threading.Thread(target=run) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(201) == 3 and results.count(409) == 7
    assert balance(app, a["wallet"]) == 10_00 and balance(app, b["wallet"]) == 90_00


def test_concurrent_duplicate_requests_post_once(app, two):
    a, b, _ = two
    results = []

    def run():
        client = Browser(app)
        login(client, a)
        results.append(send(client, a, b["email"], 5_00, key="duplicate-key-0000001").status_code)

    threads = [threading.Thread(target=run) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(201) == 1 and set(results) <= {200, 201}
    assert balance(app, a["wallet"]) == 95_00


def test_opposite_direction_transfers_do_not_deadlock(app, two):
    a, b, ba = two
    bb = Browser(app)
    login(bb, b)
    fund(bb, b, 100_00)
    codes = []

    def run(browser, me, other):
        for _ in range(5):
            codes.append(send(browser, me, other["email"], 1_00).status_code)

    t1 = threading.Thread(target=run, args=(ba, a, b))
    t2 = threading.Thread(target=run, args=(bb, b, a))
    t1.start(); t2.start(); t1.join(15); t2.join(15)  # noqa: E702
    assert len(codes) == 10 and set(codes) == {201}
    assert balance(app, a["wallet"]) + balance(app, b["wallet"]) == 200_00


def test_database_refuses_edits_to_the_ledger(app, two):
    a, b, ba = two
    send(ba, a, b["email"], 1_00)
    with psycopg.connect(TEST_URL) as conn:
        for sql in ("UPDATE ledger_entries SET amount_minor = 1",
                    "DELETE FROM ledger_entries",
                    "DELETE FROM ledger_transactions",
                    "UPDATE ledger_transactions SET description = 'tampered' WHERE status = 'POSTED'"):
            with pytest.raises(psycopg.Error):
                conn.execute(sql)
            conn.rollback()


def test_database_refuses_unbalanced_posting(app, two):
    a, _, _ = two
    with psycopg.connect(TEST_URL) as conn:
        tx = conn.execute("INSERT INTO ledger_transactions (type, status, initiator_id, idempotency_key, "
                          "request_hash, reference) SELECT 'TRANSFER','PENDING', owner_id, 'k', 'h', 'REF-X' "
                          "FROM wallets WHERE id = %s RETURNING id", (a["wallet"],)).fetchone()[0]
        conn.execute("INSERT INTO ledger_entries (transaction_id, wallet_id, direction, amount_minor, currency) "
                     "VALUES (%s, %s, 'DEBIT', 500, 'EUR')", (tx, a["wallet"]))
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE ledger_transactions SET status = 'POSTED' WHERE id = %s", (tx,))


def test_demo_funding_can_be_switched_off(app):
    from dataclasses import replace
    from bank313 import create_app
    off = create_app(replace(app.bank_config, demo_funding=False))
    try:
        user = make_user(off, "off@example.com")
        b = Browser(off)
        login(b, user)
        response = b.api("POST", f"/api/wallets/{user['wallet']}/fund", {"amountMinor": 500}, key="funding-off-00000001")
        assert response.status_code in (403, 404)
        assert balance(off, user["wallet"]) == 0
    finally:
        off.db.close()


def test_pages_for_signed_in_user(app, two):
    a, b, ba = two
    send(ba, a, b["email"], 12_34)
    for path in ("/", "/accounts", "/payments", "/transactions", "/notifications", "/cards", "/help"):
        response = ba.client.get(path)
        assert response.status_code == 200, path
    assert b"12.34" in ba.client.get("/transactions").data
    assert ba.client.get("/admin").status_code in (403, 404)


def test_html_transfer_form_and_replay(app, two):
    a, b, ba = two
    form = {"wallet": a["wallet"], "recipient": b["email"], "amount": "7.50", "description": "lunch",
            "key": "form-key-0000000001"}
    assert ba.post("/payments", form).status_code in (200, 302)
    assert ba.post("/payments", form).status_code in (200, 302)      # a refresh must not pay twice
    assert balance(app, a["wallet"]) == 92_50


def test_admin_sees_integrity(app):
    admin = make_user(app, "root@example.com")
    with app.db.connection() as conn:
        conn.execute("UPDATE users SET role='ADMIN' WHERE id=%s", (admin["id"],))
    b = Browser(app)
    login(b, admin)
    response = b.client.get("/admin")
    assert response.status_code == 200 and b"Ledger" in response.data


def test_parse_amount():
    assert ledger.parse_amount("12.5") == 12_50
    assert ledger.parse_amount("0.01") == 1
    for bad in ("0", "-1", "1.001", "1e3", "", "abc"):
        with pytest.raises(ledger.LedgerError):
            ledger.parse_amount(bad)
