"""JSON API for scripts, smoke tests and monitoring checks.

Signed-in calls use the same session cookie as the website. Every POST must send
the CSRF token in an X-CSRF-Token header: get it from GET /api/session.
Money is always whole minor units (cents): 1250 means 12.50.
"""
from flask import Blueprint, current_app, jsonify, request

from . import ledger, users
from .ops import FUNDINGS, LOGINS, TRANSFERS
from .session_auth import csrf_token, current_user, login_required, login_user, logout_user

api = Blueprint("api", __name__, url_prefix="/api")


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _wallet_json(row):
    return {"id": str(row["id"]), "currency": row["currency"], "status": row["status"],
            "isPrimary": row["is_primary"], "balanceMinor": int(row.get("balance_minor", 0))}


@api.get("/session")
def session_info():
    me = current_user()
    return jsonify(csrfToken=csrf_token(),
                   user={"id": str(me["id"]), "name": me["name"], "email": me["email"],
                         "role": me["role"]} if me else None)


@api.post("/login")
def login():
    ip = request.remote_addr or "?"
    data = _body()
    email = str(data.get("email", "")).strip().lower()
    config = current_app.bank_config
    if config.rate_limit and not (current_app.limiter.allow(f"login-ip:{ip}", 20, 300)
                                  and current_app.limiter.allow(f"login-email:{email}", 8, 300)):
        LOGINS.labels("throttled").inc()
        return jsonify(error="Too many attempts. Please wait a few minutes."), 429
    user = users.authenticate(current_app.db, config, email, data.get("password"), ip)
    if user is None:
        LOGINS.labels("failed").inc()
        return jsonify(error="Email or password is incorrect, or the account is not active."), 401
    LOGINS.labels("ok").inc()
    login_user(user)
    return jsonify(user={"id": str(user["id"]), "name": user["name"], "email": user["email"]},
                   csrfToken=csrf_token())


@api.post("/logout")
def logout():
    logout_user()
    return jsonify(signedOut=True)


@api.get("/wallets")
@login_required
def list_wallets():
    with current_app.db.connection() as conn:
        rows = ledger.list_wallets(conn, current_user()["id"])
    return jsonify(wallets=[_wallet_json(r) for r in rows])


@api.post("/wallets")
@login_required
def open_wallet():
    with current_app.db.connection() as conn:
        row = ledger.open_wallet(conn, current_user()["id"], str(_body().get("currency", "")))
    return jsonify(wallet=_wallet_json(dict(row, balance_minor=0))), 201


@api.post("/wallets/<uuid:wallet_id>/fund")
@login_required
def fund_wallet(wallet_id):
    amount = _body().get("amountMinor")
    try:
        result = ledger.add_demo_funds(current_app.db, current_app.bank_config,
                                       current_user()["id"], wallet_id, amount,
                                       request.headers.get("Idempotency-Key", ""),
                                       request.remote_addr)
    except ledger.LedgerError as error:
        FUNDINGS.labels(error.code).inc()
        raise
    FUNDINGS.labels("reused" if result["reused"] else "ok").inc()
    return jsonify(funding={"id": str(result["id"]), "reused": result["reused"]}), \
        200 if result["reused"] else 201


@api.post("/transfers")
@login_required
def create_transfer():
    data = _body()
    try:
        result = ledger.transfer(current_app.db, current_user()["id"],
                                 str(data.get("senderWalletId", "")),
                                 str(data.get("recipientEmail", "")), data.get("amountMinor"),
                                 data.get("description"), request.headers.get("Idempotency-Key", ""),
                                 request.remote_addr)
    except ledger.LedgerError as error:
        TRANSFERS.labels(error.code).inc()
        raise
    TRANSFERS.labels("reused" if result["reused"] else "ok").inc()
    return jsonify(transfer={"id": str(result["id"]), "reference": result["reference"],
                             "status": result["status"], "reused": result["reused"]}), \
        200 if result["reused"] else 201


@api.get("/transactions")
@login_required
def list_transactions():
    limit = min(max(request.args.get("limit", 25, type=int), 1), 100)
    with current_app.db.connection() as conn:
        rows = ledger.history(conn, current_user()["id"], limit=limit)
    return jsonify(transactions=[
        {"id": str(r["id"]), "type": r["type"], "reference": r["reference"],
         "direction": r["direction"], "amountMinor": r["amount_minor"], "currency": r["currency"],
         "counterparty": r["counterparty"], "postedAt": r["posted_at"].isoformat()}
        for r in rows])
