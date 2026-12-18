"""Settings, read from environment variables (and from a local .env file if present).

Nothing secret has a default: a missing DATABASE_URL or SECRET_KEY stops the app
at start-up with a clear message instead of running half-configured.
"""
import os
from dataclasses import dataclass


def _flag(env, name, default=False):
    value = env.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    database_url: str
    secret_key: str
    base_url: str = "http://localhost:8000"
    cookie_secure: bool = False          # set true once the site is served over HTTPS
    trusted_proxies: int = 0             # number of reverse proxies / load balancers in front
    allow_registration: bool = True
    demo_funding: bool = True            # the "add demo funds" button; switch off for anything real
    auto_verify_email: bool = False      # demo shortcut: skip the email step
    mail_mode: str = "console"           # console | smtp | memory (memory is for tests)
    show_dev_links: bool = False         # show verification/reset links on the page (local only)
    rate_limit: bool = True
    bcrypt_rounds: int = 12
    session_hours: int = 8
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "313 BANK <no-reply@313bank.example>"
    db_pool_max: int = 10


def load_config(env=None):
    env = os.environ if env is None else env
    database_url = env.get("DATABASE_URL", "").strip()
    secret_key = env.get("SECRET_KEY", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set. See .env.example.")
    if len(secret_key) < 32:
        raise RuntimeError("SECRET_KEY must be set and at least 32 characters long.")
    mail_mode = env.get("MAIL_MODE", "console").strip().lower()
    if mail_mode not in ("console", "smtp", "memory"):
        raise RuntimeError("MAIL_MODE must be console, smtp or memory.")
    if mail_mode == "smtp" and not env.get("SMTP_HOST"):
        raise RuntimeError("MAIL_MODE=smtp needs SMTP_HOST (and usually SMTP_USER/SMTP_PASSWORD).")
    return Config(
        database_url=database_url,
        secret_key=secret_key,
        base_url=env.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        cookie_secure=_flag(env, "COOKIE_SECURE"),
        trusted_proxies=int(env.get("TRUSTED_PROXIES", "0")),
        allow_registration=_flag(env, "ALLOW_REGISTRATION", True),
        demo_funding=_flag(env, "ENABLE_DEMO_FUNDING", True),
        auto_verify_email=_flag(env, "AUTO_VERIFY_EMAIL"),
        mail_mode=mail_mode,
        show_dev_links=_flag(env, "SHOW_DEV_LINKS"),
        rate_limit=_flag(env, "RATE_LIMIT", True),
        bcrypt_rounds=int(env.get("BCRYPT_ROUNDS", "12")),
        session_hours=int(env.get("SESSION_HOURS", "8")),
        smtp_host=env.get("SMTP_HOST", ""),
        smtp_port=int(env.get("SMTP_PORT", "587")),
        smtp_user=env.get("SMTP_USER", ""),
        smtp_password=env.get("SMTP_PASSWORD", ""),
        mail_from=env.get("MAIL_FROM", "313 BANK <no-reply@313bank.example>"),
        db_pool_max=int(env.get("DB_POOL_MAX", "10")),
    )
