"""The pages customers see."""
import secrets

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request,
                   url_for)

from . import ledger, users
from .ops import FUNDINGS, LOGINS, TRANSFERS
from .session_auth import (admin_required, current_user, login_required, login_user, logout_user,
                           safe_next)

web = Blueprint("web", __name__)

SECTIONS = {
    "cards": ("Cards", "PHASE 3", "Simulated card controls and card activity are planned for a later phase."),
    "exchange": ("Exchange", "PHASE 3", "Currency quotes, recorded rates and exchange entries are planned for this area."),
    "savings": ("Savings", "PHASE 3", "Savings goals will be linked to wallet movements and ledger entries."),
    "investments": ("Investments", "PHASE 4", "This area will host simulated stock research and trading."),
    "crypto": ("Crypto", "PHASE 4", "This area will host simulated cryptocurrency portfolios and trading."),
    "analytics": ("Analytics", "PHASE 3", "Reports will use persisted account activity rather than placeholder balances."),
    "settings": ("Settings", "PHASE 1", "Theme preferences are available in the header. Profile and security settings are planned next."),
    "help": ("Help centre", "PHASE 1", "313 BANK is a development simulation. No real banking services are connected."),
    "about": ("Our approach", "313 BANK", "Financial clarity, by design. The number 313 is at the centre of our original identity."),
}


def throttled(name, key, limit, window):
    config = current_app.bank_config
    return config.rate_limit and not current_app.limiter.allow(f"{name}:{key}", limit, window)


def too_many(template, **context):
    flash("Too many attempts. Please wait a few minutes and try again.", "error")
    return render_template(template, **context), 429


def new_key():
    return secrets.token_urlsafe(24)     # 32 characters, used as the Idempotency-Key


# ------------------------------------------------------------------ sign in / up

@web.route("/login", methods=["GET", "POST"])
def login():
    if request.method in ("GET", "HEAD"):
        if current_user():
            return redirect(url_for("web.home"))
        return render_template("login.html", next=request.args.get("next", ""))
    ip = request.remote_addr or "?"
    email = request.form.get("email", "").strip().lower()
    if throttled("login-ip", ip, 20, 300) or throttled("login-email", email, 8, 300):
        LOGINS.labels("throttled").inc()
        return too_many("login.html", next=request.form.get("next", ""))
    user = users.authenticate(current_app.db, current_app.bank_config, email,
                              request.form.get("password"), ip)
    if user is None:
        LOGINS.labels("failed").inc()
        flash("Email or password is incorrect, or the account is not active.", "error")
        return render_template("login.html", email=email, next=request.form.get("next", "")), 401
    LOGINS.labels("ok").inc()
    login_user(user)
    return redirect(safe_next(request.form.get("next")))


@web.post("/logout")
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("web.login"))


@web.route("/register", methods=["GET", "POST"])
def register():
    config = current_app.bank_config
    if not config.allow_registration:
        abort(403, "Registration is not open right now.")
    if request.method in ("GET", "HEAD"):
        return render_template("register.html")
    ip = request.remote_addr or "?"
    if throttled("register", ip, 6, 3600):
        return too_many("register.html")
    form = request.form
    try:
        link = users.register(current_app.db, config, form.get("name"), form.get("email"),
                              form.get("password"), form.get("accepted_terms") == "on", ip)
    except users.ValidationError as error:
        flash(str(error), "error")
        return render_template("register.html", name=form.get("name", ""),
                               email=form.get("email", "")), 400
    return render_template("registered.html", link=link, auto=config.auto_verify_email)


@web.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    # The link in the email only shows a button. Verifying needs a POST, so mail
    # scanners that open links automatically cannot use up the token.
    if request.method in ("GET", "HEAD"):
        return render_template("verify_email.html", token=request.args.get("token", ""))
    if users.verify_email(current_app.db, request.form.get("token"), request.remote_addr):
        flash("Your email is confirmed. You can sign in now.", "success")
        return redirect(url_for("web.login"))
    flash("That verification link is invalid or has expired.", "error")
    return render_template("verify_email.html", token=""), 400


@web.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method in ("GET", "HEAD"):
        return render_template("forgot_password.html")
    ip = request.remote_addr or "?"
    if throttled("forgot", ip, 6, 3600):
        return too_many("forgot_password.html")
    link = users.request_password_reset(current_app.db, current_app.bank_config,
                                        request.form.get("email"), ip)
    return render_template("forgot_password.html", sent=True, link=link)


@web.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if request.method in ("GET", "HEAD"):
        return render_template("reset_password.html", token=request.args.get("token", ""))
    token = request.form.get("token", "")
    if throttled("reset", request.remote_addr or "?", 10, 3600):
        return too_many("reset_password.html", token=token)
    try:
        done = users.reset_password(current_app.db, current_app.bank_config, token,
                                    request.form.get("password"), request.remote_addr)
    except users.ValidationError as error:
        flash(str(error), "error")
        return render_template("reset_password.html", token=token), 400
    if not done:
        flash("That reset link is invalid or has expired.", "error")
        return render_template("reset_password.html", token=""), 400
    flash("Your password was changed. Sign in with the new one.", "success")
    return redirect(url_for("web.login"))


# -------------------------------------------------------------------- signed in

@web.get("/")
@login_required
def home():
    me = current_user()
    with current_app.db.connection() as conn:
        wallets = ledger.list_wallets(conn, me["id"])
        recent = ledger.history(conn, me["id"], limit=5)
        notes = conn.execute("SELECT title, body, created_at, read_at FROM notifications "
                             "WHERE user_id = %s ORDER BY id DESC LIMIT 3", (me["id"],)).fetchall()
    return render_template("home.html", section="overview", wallets=wallets, recent=recent, notes=notes)


@web.get("/accounts")
@login_required
def accounts():
    me = current_user()
    with current_app.db.connection() as conn:
        wallets = ledger.list_wallets(conn, me["id"])
    owned = {w["currency"] for w in wallets}
    return render_template("accounts.html", section="accounts", wallets=wallets,
                           available=[c for c in ledger.CURRENCIES if c not in owned],
                           fund_key=new_key(), funding=current_app.bank_config.demo_funding)


@web.post("/accounts/wallets")
@login_required
def open_wallet():
    me = current_user()
    try:
        with current_app.db.connection() as conn:
            wallet = ledger.open_wallet(conn, me["id"], request.form.get("currency", ""))
        flash(f"Your {wallet['currency']} wallet is open.", "success")
    except ledger.LedgerError as error:
        flash(error.message, "error")
    return redirect(url_for("web.accounts"))


@web.post("/accounts/<uuid:wallet_id>/fund")
@login_required
def fund_wallet(wallet_id):
    me = current_user()
    try:
        amount = ledger.parse_amount(request.form.get("amount", ""))
        result = ledger.add_demo_funds(current_app.db, current_app.bank_config, me["id"], wallet_id,
                                       amount, request.form.get("key", ""), request.remote_addr)
        FUNDINGS.labels("ok").inc()
        flash("Demo funds were added." if not result["reused"]
              else "That request was already processed. Nothing was added twice.", "success")
    except ledger.LedgerError as error:
        FUNDINGS.labels(error.code).inc()
        flash(error.message, "error")
    return redirect(url_for("web.accounts"))


@web.route("/payments", methods=["GET", "POST"])
@login_required
def payments():
    me = current_user()
    with current_app.db.connection() as conn:
        wallets = [w for w in ledger.list_wallets(conn, me["id"]) if w["status"] == "ACTIVE"]
    if request.method in ("GET", "HEAD"):
        return render_template("payments.html", section="payments", wallets=wallets, key=new_key())
    form = request.form
    key = form.get("key", "") or new_key()
    try:
        amount = ledger.parse_amount(form.get("amount", ""))
        result = ledger.transfer(current_app.db, me["id"], form.get("wallet", ""),
                                 form.get("recipient", ""), amount, form.get("description"),
                                 key, request.remote_addr)
    except ledger.LedgerError as error:
        TRANSFERS.labels(error.code).inc()
        flash(error.message, "error")
        return render_template("payments.html", section="payments", wallets=wallets, key=key,
                               form=form), error.status
    TRANSFERS.labels("reused" if result["reused"] else "ok").inc()
    flash("That request was already processed. Nothing was sent twice." if result["reused"]
          else f"Transfer sent. Reference {result['reference']}.", "success")
    return redirect(url_for("web.transactions"))


@web.get("/transactions")
@login_required
def transactions():
    me = current_user()
    page = max(request.args.get("page", 1, type=int), 1)
    with current_app.db.connection() as conn:
        rows = ledger.history(conn, me["id"], limit=26, offset=(page - 1) * 25)
    return render_template("transactions.html", section="transactions", rows=rows[:25],
                           page=page, more=len(rows) > 25)


@web.get("/notifications")
@login_required
def notifications():
    me = current_user()
    with current_app.db.connection() as conn:
        rows = conn.execute("SELECT id, title, body, created_at, read_at FROM notifications "
                            "WHERE user_id = %s ORDER BY id DESC LIMIT 50", (me["id"],)).fetchall()
        conn.execute("UPDATE notifications SET read_at = now() WHERE user_id = %s AND read_at IS NULL",
                     (me["id"],))
    return render_template("notifications.html", section="notifications", rows=rows)


@web.get("/admin")
@admin_required
def admin():
    with current_app.db.connection() as conn:
        counts = conn.execute(
            "SELECT (SELECT count(*) FROM users WHERE status = 'ACTIVE') AS active_users, "
            "(SELECT count(*) FROM users WHERE status = 'PENDING_VERIFICATION') AS pending_users, "
            "(SELECT count(*) FROM ledger_transactions WHERE status = 'POSTED') AS posted").fetchone()
        report = ledger.integrity_report(conn)
        events = conn.execute("SELECT created_at, action, entity_type, ip FROM audit_events "
                              "ORDER BY id DESC LIMIT 15").fetchall()
    return render_template("admin.html", section="admin", counts=counts, report=report,
                           events=events, balanced=all(r["net_minor"] == 0 for r in report))


@web.get("/<section>")
@login_required
def placeholder(section):
    if section not in SECTIONS:
        abort(404)
    title, phase, description = SECTIONS[section]
    return render_template("placeholder.html", section=section, title=title, phase=phase,
                           description=description)
