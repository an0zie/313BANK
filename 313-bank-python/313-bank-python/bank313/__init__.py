"""313 BANK: a banking simulation (Flask + PostgreSQL). Not a real bank."""
import json
import logging
import time
import uuid
from datetime import timedelta
from decimal import Decimal

import psycopg
from flask import Flask, g, jsonify, render_template, request
from prometheus_client import Counter, Histogram
from psycopg_pool import PoolTimeout
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import load_config
from .db import Database
from .ledger import SYMBOLS, LedgerError
from .security import RateLimiter
from .session_auth import check_csrf, csrf_token, current_user

__version__ = "1.0.0"

HTTP_REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "endpoint", "status"])
HTTP_LATENCY = Histogram("http_request_duration_seconds", "Request duration", ["endpoint"])
QUIET_PATHS = {"/health", "/ready", "/metrics"}
log = logging.getLogger("bank313")


def money(minor, currency="EUR"):
    """Format whole minor units (cents) as an amount, using integer maths only."""
    value = Decimal(int(minor)) / 100
    sign = "-" if value < 0 else ""
    return f"{sign}{SYMBOLS.get(currency, '')}{abs(value):,.2f}"


def create_app(config=None, db=None):
    config = config or load_config()
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=config.secret_key,
        SESSION_COOKIE_NAME="bank313_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.cookie_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=config.session_hours),
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    app.json.sort_keys = False
    if config.trusted_proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.trusted_proxies,
                                x_proto=config.trusted_proxies, x_host=config.trusted_proxies)
    app.bank_config = config
    app.db = db or Database(config.database_url, config.db_pool_max)
    app.limiter = RateLimiter()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(message)s")

    app.jinja_env.filters["money"] = money
    app.jinja_env.filters["when"] = lambda value: value.strftime("%d %b %Y, %H:%M") if value else ""

    @app.context_processor
    def template_globals():
        try:
            me = current_user()
        except Exception:        # e.g. database down: still show the error page
            me = None
        return {"csrf_token": csrf_token, "me": me, "version": __version__,
                "dev_links": config.show_dev_links}

    @app.before_request
    def start_request():
        g.started = time.perf_counter()
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            check_csrf()

    @app.after_request
    def finish_request(response):
        elapsed = time.perf_counter() - getattr(g, "started", time.perf_counter())
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        response.headers["X-Request-ID"] = getattr(g, "request_id", "")
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.is_secure or config.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if not request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        if endpoint != "/metrics":
            HTTP_REQUESTS.labels(request.method, endpoint, response.status_code).inc()
            HTTP_LATENCY.labels(endpoint).observe(elapsed)
        if request.path not in QUIET_PATHS and not request.path.startswith("/static/"):
            log.info(json.dumps({
                "request_id": getattr(g, "request_id", ""), "method": request.method,
                "path": request.path, "status": response.status_code,
                "ms": round(elapsed * 1000, 1), "user": getattr(g, "user_id", None)}))
        return response

    def fail(message, status):
        if request.path.startswith("/api/"):
            return jsonify(error=message), status
        return render_template("error.html", status=status, message=message), status

    @app.errorhandler(LedgerError)
    def ledger_error(error):
        return fail(error.message, error.status)

    @app.errorhandler(HTTPException)
    def http_error(error):
        return fail(error.description if error.code in (400, 403) else error.name, error.code)

    @app.errorhandler(psycopg.Error)
    @app.errorhandler(PoolTimeout)
    def database_error(error):
        log.error("database error: %s", error)
        return fail("The bank is having trouble right now. Please try again in a moment.", 503)

    @app.errorhandler(Exception)
    def unexpected_error(error):
        log.exception("unhandled error")
        return fail("Something went wrong on our side.", 500)

    from .api import api
    from .ops import ops
    from .web import web
    app.register_blueprint(ops)
    app.register_blueprint(web)
    app.register_blueprint(api)
    return app
