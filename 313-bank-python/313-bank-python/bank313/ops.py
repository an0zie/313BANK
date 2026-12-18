"""Endpoints for the people and tools that run the app, not for customers."""
import os
import socket

from flask import Blueprint, current_app, jsonify
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

ops = Blueprint("ops", __name__)

TRANSFERS = Counter("bank_transfers_total", "Transfers attempted", ["result"])
LOGINS = Counter("bank_logins_total", "Login attempts", ["result"])
FUNDINGS = Counter("bank_demo_fundings_total", "Demo funding requests", ["result"])


@ops.get("/health")
def health():
    """Liveness: is this process running? Never touches the database, so a
    database outage cannot make a platform restart healthy app copies."""
    return jsonify(status="ok", version=os.environ.get("APP_VERSION", "dev"),
                   host=os.environ.get("HOSTNAME") or socket.gethostname())


@ops.get("/ready")
def ready():
    """Readiness: can this copy serve customers right now? Needs the database
    reachable and every migration applied."""
    ok, detail = current_app.db.ping()
    if ok:
        return jsonify(status="ready")
    return jsonify(status="not ready", reason=detail), 503


@ops.get("/metrics")
def metrics():
    """Prometheus metrics. Keep this off the public internet (block it at the ingress)."""
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}
