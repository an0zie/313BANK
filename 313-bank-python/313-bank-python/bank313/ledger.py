"""Wallets and money movement.

The rules (the database enforces the first three as well, see migrations/0001_init.sql):
  * Entries are append-only: nothing in the ledger is ever edited or deleted.
  * A transaction is posted only if its debits equal its credits.
  * A wallet balance is never stored. It is always the sum of its posted entries.
  * Money only leaves a wallet that belongs to the person asking, and never below zero.
  * Sending the same request twice (same Idempotency-Key) moves the money once.
"""
import hashlib
import re
import secrets
import uuid
from decimal import Decimal

import psycopg

from .audit import audit

CURRENCIES = ("EUR", "USD", "GBP", "NGN", "CHF", "CAD", "HUF")
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "NGN": "₦", "CHF": "CHF ", "CAD": "CA$", "HUF": "Ft "}
CLEARING_USER_ID = "00000000-0000-0000-0000-0000000003a1"
MAX_TRANSFER_MINOR = 10_000_000_00      # 10,000,000.00
FUND_MIN_MINOR = 100                     # 1.00
FUND_MAX_MINOR = 1_000_000               # 10,000.00
BALANCE_SQL = ("COALESCE(SUM(CASE e.direction WHEN 'CREDIT' THEN e.amount_minor "
               "ELSE -e.amount_minor END), 0)::bigint")


class LedgerError(Exception):
    def __init__(self, message, status=400, code="ledger_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


AMOUNT_PATTERN = re.compile(r"\d{1,12}(\.\d{1,2})?")


def parse_amount(text):
    """'12.50' -> 1250. Plain decimal numbers only: positive, at most 2 decimals (no '1e3', no signs)."""
    cleaned = str(text).strip().replace(",", "")
    if not AMOUNT_PATTERN.fullmatch(cleaned) or Decimal(cleaned) <= 0:
        raise LedgerError("Enter an amount like 25.00 (at most two decimals).", 400, "invalid_amount")
    return int(Decimal(cleaned) * 100)


def _reference():
    return "313-" + secrets.token_hex(10).upper()


def _request_hash(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


# --------------------------------------------------------------------- wallets

def open_wallet(conn, user_id, currency, primary=False):
    if currency not in CURRENCIES:
        raise LedgerError("Choose a supported currency.", 400, "invalid_currency")
    row = conn.execute(
        "INSERT INTO wallets (owner_id, currency, is_primary) VALUES (%s, %s, %s) "
        "ON CONFLICT (owner_id, currency) DO NOTHING RETURNING id, currency, status, is_primary",
        (user_id, currency, primary),
    ).fetchone()
    if row is None:
        raise LedgerError("You already have a wallet in that currency.", 409, "wallet_exists")
    return row


def list_wallets(conn, user_id):
    return conn.execute(
        f"""
        SELECT w.id, w.currency, w.status, w.is_primary, {BALANCE_SQL} AS balance_minor
        FROM wallets w
        LEFT JOIN ledger_entries e ON e.wallet_id = w.id
        LEFT JOIN ledger_transactions t ON t.id = e.transaction_id AND t.status = 'POSTED'
        WHERE w.owner_id = %s AND (e.id IS NULL OR t.id IS NOT NULL)
        GROUP BY w.id ORDER BY w.is_primary DESC, w.currency
        """,
        (user_id,),
    ).fetchall()


def wallet_balance(conn, wallet_id):
    return conn.execute(
        f"""
        SELECT {BALANCE_SQL} AS balance FROM ledger_entries e
        JOIN ledger_transactions t ON t.id = e.transaction_id AND t.status = 'POSTED'
        WHERE e.wallet_id = %s
        """,
        (wallet_id,),
    ).fetchone()["balance"]


# ------------------------------------------------------------------- movements

def _existing(conn, user_id, key, request_hash):
    row = conn.execute(
        "SELECT id, status, request_hash, reference FROM ledger_transactions "
        "WHERE initiator_id = %s AND idempotency_key = %s", (user_id, key)).fetchone()
    if row is None:
        return None
    if row["request_hash"] != request_hash:
        raise LedgerError("That request key was already used for a different request.",
                          422, "idempotency_key_reused")
    return {"id": row["id"], "reference": row["reference"], "status": row["status"], "reused": True}


def _post(conn, kind, initiator, key, request_hash, description, entries):
    """Create a PENDING transaction with its entries, then post it. The database
    refuses to post it unless the entries balance."""
    tx = conn.execute(
        "INSERT INTO ledger_transactions (type, initiator_id, idempotency_key, request_hash, "
        "reference, description) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, reference",
        (kind, initiator, key, request_hash, _reference(), description),
    ).fetchone()
    for wallet_id, direction, amount, currency in entries:
        conn.execute(
            "INSERT INTO ledger_entries (transaction_id, wallet_id, direction, amount_minor, currency) "
            "VALUES (%s, %s, %s, %s, %s)", (tx["id"], wallet_id, direction, amount, currency))
    conn.execute("UPDATE ledger_transactions SET status = 'POSTED' WHERE id = %s", (tx["id"],))
    return tx


def _lock_wallets(conn, wallet_ids):
    """Lock wallet rows in a fixed order so two transfers going in opposite
    directions can never wait on each other forever."""
    return conn.execute(
        "SELECT id, owner_id, currency, status FROM wallets WHERE id = ANY(%s) "
        "ORDER BY id FOR UPDATE", (list(wallet_ids),)).fetchall()


def transfer(db, sender_id, sender_wallet_id, recipient_email, amount_minor, description,
             idempotency_key, ip=None):
    try:
        sender_wallet_id = uuid.UUID(str(sender_wallet_id))
    except ValueError:
        raise LedgerError("That wallet is unavailable.", 404, "wallet_not_found")
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
        raise LedgerError("Enter a positive amount.", 400, "invalid_amount")
    if amount_minor > MAX_TRANSFER_MINOR:
        raise LedgerError("The demo transfer limit is 10,000,000 currency units.", 400, "too_large")
    if not 16 <= len(idempotency_key or "") <= 100:
        raise LedgerError("A unique Idempotency-Key (16 to 100 characters) is required.",
                          400, "idempotency_key_required")
    recipient_email = (recipient_email or "").strip().lower()
    description = (description or "").strip()[:140] or None
    request_hash = _request_hash(sender_wallet_id, recipient_email, amount_minor, description)
    unavailable = LedgerError("We could not complete that transfer. Check the recipient's email "
                              "and that they have an active wallet in the same currency.",
                              422, "recipient_unavailable")
    try:
        with db.connection() as conn:
            sender = conn.execute(
                "SELECT id, owner_id, currency FROM wallets "
                "WHERE id = %s AND owner_id = %s AND status = 'ACTIVE'",
                (sender_wallet_id, sender_id)).fetchone()
            if sender is None:
                raise LedgerError("That wallet is unavailable.", 404, "wallet_not_found")
            recipient = conn.execute(
                "SELECT id, name FROM users WHERE lower(email) = %s AND status = 'ACTIVE'",
                (recipient_email,)).fetchone()
            if recipient is None:
                raise unavailable
            if str(recipient["id"]) == str(sender_id):
                raise LedgerError("Choose another 313 BANK user. Moves between your own wallets "
                                  "will arrive with currency exchange.", 400, "same_owner")
            target = conn.execute(
                "SELECT id FROM wallets WHERE owner_id = %s AND currency = %s AND status = 'ACTIVE'",
                (recipient["id"], sender["currency"])).fetchone()
            if target is None:
                raise unavailable

            _lock_wallets(conn, [sender["id"], target["id"]])
            # Checked AFTER the lock, so a duplicate request that arrives at the
            # same moment waits here and then sees the first one's result.
            again = _existing(conn, sender_id, idempotency_key, request_hash)
            if again:
                return again
            if wallet_balance(conn, sender["id"]) < amount_minor:
                raise LedgerError("There are not enough available funds for this transfer.",
                                  409, "insufficient_funds")

            tx = _post(conn, "TRANSFER", sender_id, idempotency_key, request_hash, description,
                       [(sender["id"], "DEBIT", amount_minor, sender["currency"]),
                        (target["id"], "CREDIT", amount_minor, sender["currency"])])
            money = f"{amount_minor // 100:,}.{amount_minor % 100:02d} {sender['currency']}"
            sender_name = conn.execute("SELECT name FROM users WHERE id = %s", (sender_id,)).fetchone()["name"]
            conn.execute("INSERT INTO notifications (user_id, title, body) VALUES (%s, %s, %s)",
                         (sender_id, "Transfer sent", f"You sent {money} to {recipient['name']}."))
            conn.execute("INSERT INTO notifications (user_id, title, body) VALUES (%s, %s, %s)",
                         (recipient["id"], "Money received", f"{sender_name} sent you {money}."))
            audit(conn, "transfer.posted", "ledger_transaction", tx["id"], sender_id, ip,
                  {"amount_minor": amount_minor, "currency": sender["currency"]})
            return {"id": tx["id"], "reference": tx["reference"], "status": "POSTED",
                    "currency": sender["currency"], "reused": False}
    except psycopg.errors.UniqueViolation:
        # Two identical requests raced past each other: the loser lands here.
        with db.connection() as conn:
            again = _existing(conn, sender_id, idempotency_key, request_hash)
        if again:
            return again
        raise


def add_demo_funds(db, config, user_id, wallet_id, amount_minor, idempotency_key, ip=None):
    if not config.demo_funding:
        raise LedgerError("Demo funding is switched off.", 404, "funding_disabled")
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) \
            or not FUND_MIN_MINOR <= amount_minor <= FUND_MAX_MINOR:
        raise LedgerError("Choose a demo funding amount from 1.00 to 10,000.00.", 400, "invalid_amount")
    if not 16 <= len(idempotency_key or "") <= 100:
        raise LedgerError("A unique request key (16 to 100 characters) is required.",
                          400, "idempotency_key_required")
    request_hash = _request_hash("fund", wallet_id, amount_minor)
    try:
        with db.connection() as conn:
            wallet = conn.execute(
                "SELECT id, currency FROM wallets WHERE id = %s AND owner_id = %s AND status = 'ACTIVE'",
                (wallet_id, user_id)).fetchone()
            if wallet is None:
                raise LedgerError("That wallet is unavailable.", 404, "wallet_not_found")
            _lock_wallets(conn, [wallet["id"]])
            again = _existing(conn, user_id, idempotency_key, request_hash)
            if again:
                return again
            clearing = conn.execute(
                "INSERT INTO wallets (owner_id, currency) VALUES (%s, %s) "
                "ON CONFLICT (owner_id, currency) DO UPDATE SET status = 'ACTIVE' RETURNING id",
                (CLEARING_USER_ID, wallet["currency"])).fetchone()
            tx = _post(conn, "FUNDING", user_id, idempotency_key, request_hash,
                       "Simulated demo funding",
                       [(clearing["id"], "DEBIT", amount_minor, wallet["currency"]),
                        (wallet["id"], "CREDIT", amount_minor, wallet["currency"])])
            conn.execute("INSERT INTO notifications (user_id, title, body) VALUES (%s, %s, %s)",
                         (user_id, "Demo funds added",
                          f"{amount_minor // 100:,}.{amount_minor % 100:02d} {wallet['currency']} "
                          "of simulated money was added to your wallet."))
            audit(conn, "funding.posted", "ledger_transaction", tx["id"], user_id, ip,
                  {"amount_minor": amount_minor, "simulation": True})
            return {"id": tx["id"], "reference": tx["reference"], "reused": False}
    except psycopg.errors.UniqueViolation:
        with db.connection() as conn:
            again = _existing(conn, user_id, idempotency_key, request_hash)
        if again:
            return again
        raise


# --------------------------------------------------------------------- reading

def history(conn, user_id, limit=50, offset=0):
    return conn.execute(
        """
        SELECT t.id, t.type, t.reference, t.description, t.posted_at, e.direction,
               e.amount_minor, e.currency, cu.name AS counterparty
        FROM ledger_entries e
        JOIN wallets w ON w.id = e.wallet_id AND w.owner_id = %s
        JOIN ledger_transactions t ON t.id = e.transaction_id AND t.status = 'POSTED'
        LEFT JOIN ledger_entries o ON o.transaction_id = t.id AND o.id <> e.id
        LEFT JOIN wallets ow ON ow.id = o.wallet_id
        LEFT JOIN users cu ON cu.id = ow.owner_id
        ORDER BY t.posted_at DESC, e.id DESC LIMIT %s OFFSET %s
        """,
        (user_id, limit, offset),
    ).fetchall()


def integrity_report(conn):
    """For each currency: do all posted entries add up to zero? (They always should.)"""
    return conn.execute(
        """
        SELECT e.currency,
               COALESCE(SUM(CASE e.direction WHEN 'CREDIT' THEN e.amount_minor
                                ELSE -e.amount_minor END), 0)::bigint AS net_minor,
               COUNT(*) AS entries
        FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id
        WHERE t.status = 'POSTED' GROUP BY e.currency ORDER BY e.currency
        """).fetchall()
