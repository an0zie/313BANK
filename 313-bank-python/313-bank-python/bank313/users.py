"""Customers: registration, email verification, login and password reset."""
import re
from datetime import datetime, timedelta, timezone

from . import ledger
from .audit import audit
from .mail import send_mail
from .security import dummy_hash, hash_password, new_token, token_digest, verify_password

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VERIFY_HOURS = 24
RESET_HOURS = 1


class ValidationError(Exception):
    """The input is wrong in a way we can safely tell the person about."""


def normalise_email(value):
    email = (value or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise ValidationError("Enter a valid email address.")
    return email


def check_registration(name, email, password, accepted_terms):
    name = (name or "").strip()
    if not 2 <= len(name) <= 100:
        raise ValidationError("Enter your name (2 to 100 characters).")
    email = normalise_email(email)
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValidationError("Use a password with 12 to 128 characters.")
    if not accepted_terms:
        raise ValidationError("You need to accept the terms to open an account.")
    return name, email


def _issue_token(conn, user_id, purpose, hours):
    raw, digest = new_token()
    conn.execute(
        "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) VALUES (%s, %s, %s, %s)",
        (user_id, purpose, digest, datetime.now(timezone.utc) + timedelta(hours=hours)),
    )
    return raw


def activate(conn, user_id):
    """Mark a customer active and give them their first wallet."""
    row = conn.execute(
        "UPDATE users SET status = 'ACTIVE', email_verified_at = now() "
        "WHERE id = %s AND status = 'PENDING_VERIFICATION' RETURNING preferred_currency",
        (user_id,),
    ).fetchone()
    if row:
        ledger.open_wallet(conn, user_id, row["preferred_currency"], primary=True)
    return row is not None


def register(db, config, name, email, password, accepted_terms, ip=None):
    """Create a customer. Returns the verification link only if SHOW_DEV_LINKS is on.

    The caller always shows the same message whether the email was new or not, so
    this form cannot be used to find out who has an account."""
    name, email = check_registration(name, email, password, accepted_terms)
    password_hash = hash_password(password, config.bcrypt_rounds)
    link = None
    with db.connection() as conn:
        existing = conn.execute("SELECT id FROM users WHERE lower(email) = %s", (email,)).fetchone()
        if existing:
            audit(conn, "register.duplicate", "user", existing["id"], ip=ip)
            send_mail(config, email, "313 BANK: you already have an account",
                      "Someone tried to open a 313 BANK account with this email address.\n"
                      f"If it was you, sign in here: {config.base_url}/login\n"
                      f"Forgot your password? {config.base_url}/forgot-password")
            return None
        user = conn.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s) RETURNING id",
            (name, email, password_hash),
        ).fetchone()
        audit(conn, "register", "user", user["id"], user["id"], ip)
        if config.auto_verify_email:
            activate(conn, user["id"])
            return None
        raw = _issue_token(conn, user["id"], "VERIFY_EMAIL", VERIFY_HOURS)
        link = f"{config.base_url}/verify-email?token={raw}"
        send_mail(config, email, "Confirm your 313 BANK email",
                  f"Welcome to 313 BANK, {name}.\n\nConfirm your email to activate your account "
                  f"(link valid for {VERIFY_HOURS} hours):\n{link}\n")
    return link if config.show_dev_links else None


def verify_email(db, raw_token, ip=None):
    with db.connection() as conn:
        row = conn.execute(
            "UPDATE auth_tokens SET consumed_at = now() "
            "WHERE token_hash = %s AND purpose = 'VERIFY_EMAIL' AND consumed_at IS NULL "
            "AND expires_at > now() RETURNING user_id",
            (token_digest(raw_token or ""),),
        ).fetchone()
        if not row:
            return False
        activate(conn, row["user_id"])
        audit(conn, "email.verified", "user", row["user_id"], row["user_id"], ip)
        return True


def authenticate(db, config, email, password, ip=None):
    """Returns the user row, or None. Never says which part was wrong."""
    email = (email or "").strip().lower()
    password = password if isinstance(password, str) else ""
    with db.connection() as conn:
        user = conn.execute(
            "SELECT id, name, email, role, status, auth_version, password_hash "
            "FROM users WHERE lower(email) = %s", (email,)).fetchone()
        ok = False
        if user is None:
            verify_password(password, dummy_hash(config.bcrypt_rounds))
        else:
            ok = verify_password(password, user["password_hash"]) and user["status"] == "ACTIVE"
        audit(conn, "login.ok" if ok else "login.failed", "user",
              user["id"] if user else None, user["id"] if ok else None, ip)
    return user if ok else None


def request_password_reset(db, config, email, ip=None):
    """Always returns quietly. Returns the link only if SHOW_DEV_LINKS is on."""
    try:
        email = normalise_email(email)
    except ValidationError:
        return None
    link = None
    with db.connection() as conn:
        user = conn.execute("SELECT id, status FROM users WHERE lower(email) = %s", (email,)).fetchone()
        if not user or user["status"] != "ACTIVE":
            return None
        raw = _issue_token(conn, user["id"], "RESET_PASSWORD", RESET_HOURS)
        audit(conn, "password.reset_requested", "user", user["id"], user["id"], ip)
        link = f"{config.base_url}/reset-password?token={raw}"
        send_mail(config, email, "Reset your 313 BANK password",
                  f"Use this link to choose a new password (valid for {RESET_HOURS} hour):\n{link}\n"
                  "If you did not ask for this, you can ignore this email.")
    return link if config.show_dev_links else None


def reset_password(db, config, raw_token, new_password, ip=None):
    if not isinstance(new_password, str) or not 12 <= len(new_password) <= 128:
        raise ValidationError("Use a password with 12 to 128 characters.")
    new_hash = hash_password(new_password, config.bcrypt_rounds)
    with db.connection() as conn:
        row = conn.execute(
            "UPDATE auth_tokens SET consumed_at = now() "
            "WHERE token_hash = %s AND purpose = 'RESET_PASSWORD' AND consumed_at IS NULL "
            "AND expires_at > now() RETURNING user_id",
            (token_digest(raw_token or ""),),
        ).fetchone()
        if not row:
            return False
        # auth_version + 1 signs the person out everywhere: old sessions stop matching.
        conn.execute("UPDATE users SET password_hash = %s, auth_version = auth_version + 1 "
                     "WHERE id = %s", (new_hash, row["user_id"]))
        conn.execute("UPDATE auth_tokens SET consumed_at = now() WHERE user_id = %s "
                     "AND purpose = 'RESET_PASSWORD' AND consumed_at IS NULL", (row["user_id"],))
        audit(conn, "password.reset", "user", row["user_id"], row["user_id"], ip)
        return True
