"""Who is signed in, CSRF protection, and the login_required / admin_required guards."""
import hmac
import secrets
from functools import wraps
from urllib.parse import urlparse

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for


def csrf_token():
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def check_csrf():
    """Every state-changing request must carry the token that was given to this session."""
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("csrf", "")
    if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        abort(400, "Your session expired or the form was not valid. Reload the page and try again.")


def current_user():
    """The signed-in customer, or None. Re-checked against the database on every
    request, so suspending a user or resetting a password takes effect immediately."""
    if "user" in g:
        return g.user
    g.user = None
    user_id = session.get("uid")
    if user_id:
        with current_app.db.connection() as conn:
            row = conn.execute(
                "SELECT id, name, email, role, status, auth_version FROM users WHERE id = %s",
                (user_id,)).fetchone()
        if row and row["status"] == "ACTIVE" and row["auth_version"] == session.get("av"):
            g.user = row
            g.user_id = str(row["id"])
        else:
            session.pop("uid", None)
            session.pop("av", None)
    return g.user


def login_user(user):
    session.clear()                      # a fresh session on login prevents session fixation
    session.permanent = True
    session["uid"] = str(user["id"])
    session["av"] = user["auth_version"]
    session["csrf"] = secrets.token_urlsafe(32)


def logout_user():
    session.clear()


def safe_next(target):
    """Only allow redirects to a page on this site."""
    if target and target.startswith("/") and not target.startswith("//"):
        parsed = urlparse(target)
        if not parsed.netloc and not parsed.scheme:
            return target
    return "/"


def _wants_json():
    return request.path.startswith("/api/")


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            if _wants_json():
                return jsonify(error="Authentication required."), 401
            return redirect(url_for("web.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user()["role"] != "ADMIN":
            abort(403, "You do not have access to this area.")
        return view(*args, **kwargs)
    return wrapper
