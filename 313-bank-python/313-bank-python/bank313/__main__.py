"""Command line tools:  python -m bank313 <command>

  migrate        create or update the database tables (run this before starting the app)
  create-user    add a customer without going through email (for demos and smoke tests)
  make-admin     give an existing customer the ADMIN role
  activate-user  activate a customer who is still waiting for email confirmation
  ledger-check   confirm that every currency's ledger entries add up to zero
  check-config   show which settings the app will use (secrets are hidden)
"""
import argparse
import getpass
import os
import sys

import psycopg
from psycopg.rows import dict_row

from . import db as database
from . import ledger, users
from .config import load_config
from .security import hash_password


def _load_dotenv():
    """Read .env for local use. Real environment variables always win."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass


def cmd_migrate(args, config):
    applied = database.migrate(config.database_url)
    print("Applied: " + ", ".join(applied) if applied else "Database is already up to date.")
    return 0


def cmd_create_user(args, config):
    password = args.password or os.environ.get("NEW_USER_PASSWORD") or getpass.getpass("Password: ")
    name, email = users.check_registration(args.name, args.email, password, True)
    with psycopg.connect(config.database_url, row_factory=dict_row) as conn:
        if conn.execute("SELECT 1 FROM users WHERE lower(email) = %s", (email,)).fetchone():
            print(f"{email} already exists.")
            return 1
        user = conn.execute(
            "INSERT INTO users (name, email, password_hash, role) VALUES (%s, %s, %s, %s) RETURNING id",
            (name, email, hash_password(password, config.bcrypt_rounds),
             "ADMIN" if args.admin else "USER")).fetchone()
        if not args.pending:
            users.activate(conn, user["id"])
    print(f"Created {'admin' if args.admin else 'customer'} {email}" +
          ("" if args.pending else " (active, with a primary EUR wallet)."))
    return 0


def cmd_make_admin(args, config):
    with psycopg.connect(config.database_url) as conn:
        count = conn.execute("UPDATE users SET role = 'ADMIN' WHERE lower(email) = %s",
                             (args.email.lower(),)).rowcount
    print("Done." if count else "No such user.")
    return 0 if count else 1


def cmd_activate_user(args, config):
    with psycopg.connect(config.database_url, row_factory=dict_row) as conn:
        row = conn.execute("SELECT id FROM users WHERE lower(email) = %s", (args.email.lower(),)).fetchone()
        if not row:
            print("No such user.")
            return 1
        print("Activated." if users.activate(conn, row["id"]) else "That user was already active.")
    return 0


def cmd_ledger_check(args, config):
    with psycopg.connect(config.database_url, row_factory=dict_row) as conn:
        report = ledger.integrity_report(conn)
    bad = [r for r in report if r["net_minor"] != 0]
    for r in report:
        print(f"{r['currency']}: {r['entries']} entries, net {r['net_minor']}")
    print("LEDGER OUT OF BALANCE" if bad else "Ledger is balanced.")
    return 2 if bad else 0


def cmd_check_config(args, config):
    shown = {k: ("***hidden***" if k in ("secret_key", "smtp_password") else v)
             for k, v in config.__dict__.items()}
    shown["database_url"] = "***hidden***"
    for key, value in shown.items():
        print(f"{key:20} {value}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m bank313", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate").set_defaults(run=cmd_migrate)
    p = sub.add_parser("create-user")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--password", help="avoid this: it lands in shell history. Use NEW_USER_PASSWORD or the prompt.")
    p.add_argument("--admin", action="store_true")
    p.add_argument("--pending", action="store_true", help="leave the user waiting for email confirmation")
    p.set_defaults(run=cmd_create_user)
    for name, func in (("make-admin", cmd_make_admin), ("activate-user", cmd_activate_user)):
        p = sub.add_parser(name)
        p.add_argument("email")
        p.set_defaults(run=func)
    sub.add_parser("ledger-check").set_defaults(run=cmd_ledger_check)
    sub.add_parser("check-config").set_defaults(run=cmd_check_config)
    args = parser.parse_args(argv)
    _load_dotenv()
    try:
        config = load_config()
        return args.run(args, config)
    except (RuntimeError, users.ValidationError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
