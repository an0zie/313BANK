# 313 BANK (Python)

A small, runnable digital-bank **simulation** written in Python: sign-up with email confirmation, wallets, demo funding, money transfers backed by a double-entry ledger, notifications, an admin view, and the operational endpoints a DevOps engineer needs (`/health`, `/ready`, `/metrics`, JSON logs).

It is a Python equivalent of the Node.js app Codex produced, with the same screens and the same ledger idea. **No real money is involved.** Funding is simulated.

This repository contains **application code only**. There is deliberately no Dockerfile, Kubernetes manifest, CI workflow or Terraform. Those are yours to write.

---

## 1. What you need installed

| Thing | Version | Why |
|---|---|---|
| Python | 3.11 or newer (built and tested on 3.13) | runs the app |
| PostgreSQL | 14 or newer (tested on 16) | the database |
| `pip` and `venv` | come with Python | install the packages below |

### Python packages (pinned in `requirements.txt`)

| Package | What it does here |
|---|---|
| Flask | the web framework |
| gunicorn | production web server (`gunicorn wsgi:app`). Linux/macOS/WSL only |
| psycopg[binary] + psycopg-pool | PostgreSQL driver and connection pool |
| bcrypt | password hashing |
| prometheus-client | the `/metrics` endpoint |
| python-dotenv | reads a local `.env` file (convenience for local use only) |

Test and lint tools (`pytest`, `flake8`) are in `requirements-dev.txt`.

---

## 2. Run it locally (about 10 minutes)

### Step 1: get a PostgreSQL database

Pick one. You only need a database and a user that can create tables in it.

**Option A. WSL / Ubuntu (matches your setup):**

```bash
sudo apt update && sudo apt install -y postgresql
sudo service postgresql start
sudo -u postgres psql -c "CREATE USER bank313 WITH PASSWORD 'pick-a-local-password';"
sudo -u postgres psql -c "CREATE DATABASE bank313 OWNER bank313;"
```

**Option B. Docker, for the local database only** (not the app):

```bash
docker run -d --name bank313-db -p 5432:5432 \
  -e POSTGRES_USER=bank313 -e POSTGRES_PASSWORD=pick-a-local-password -e POSTGRES_DB=bank313 \
  postgres:16
```

**Option C. Windows or macOS installer** from postgresql.org, then create the same user and database.

### Step 2: install the app

```bash
cd 313-bank-python
python3 -m venv venv
source venv/bin/activate            # Windows PowerShell: venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt # use requirements.txt if you do not need the test tools
```

### Step 3: configure it

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # copy the output
```

Open `.env` and set:

- `DATABASE_URL=postgresql://bank313:pick-a-local-password@localhost:5432/bank313`
- `SECRET_KEY=` the random string you just generated

Everything else can stay as it is for local use. `.env` is in `.gitignore`. **Never commit it.**

Check the settings load (secrets are hidden in the output):

```bash
python -m bank313 check-config
```

### Step 4: create the tables

```bash
python -m bank313 migrate
```

This is a separate step on purpose. The web app never changes the database schema by itself, so in the cloud you run it once per release (a Kubernetes Job or an init step), not from every replica. It is safe to run twice.

### Step 5: start the app

```bash
flask --app wsgi run --port 8000          # development server, auto-reload off
# or, closer to production:
gunicorn wsgi:app -b 127.0.0.1:8000 -w 2
```

Open <http://localhost:8000>.

### Step 6: get a user to sign in with

Either use the website (**Open an account**), or create one from the command line:

```bash
NEW_USER_PASSWORD='a long passphrase here' python -m bank313 create-user --email you@example.com --name "Your Name"
python -m bank313 make-admin you@example.com        # optional: unlocks the Administration page
```

If you register on the website, the confirmation email is **written to the terminal log** (`MAIL_MODE=console`). Copy the link from there. With `SHOW_DEV_LINKS=true` (the default in `.env.example`) the link is also shown on the page, so you do not need to dig through logs.

Then: sign in, open **Accounts**, press **Add demo funds**, create a second user, and send money from **Payments**.

---

## 3. Test it before you deploy

**Automated tests** (they need an empty PostgreSQL database and **wipe its tables**, so never use your real one):

```bash
sudo -u postgres psql -c "CREATE DATABASE bank313_test OWNER bank313;"
export TEST_DATABASE_URL="postgresql://bank313:pick-a-local-password@localhost:5432/bank313_test"
pytest -q
flake8 .
```

The 39 tests cover sign-up and email confirmation, CSRF, login without leaking which emails exist, rate limiting, password reset ending old sessions, security headers, health and metrics endpoints, transfers, insufficient funds, idempotency (the same request twice moves money once), 10 simultaneous transfers that cannot overspend, opposite-direction transfers that cannot deadlock, and the database refusing to let anyone edit or delete ledger rows.

**Smoke test against a running copy** (works on localhost and later against the cloud URL):

```bash
NEW_USER_PASSWORD='smoke passphrase 123' python -m bank313 create-user --email smoke-a@example.com --name "Smoke A"
NEW_USER_PASSWORD='smoke passphrase 123' python -m bank313 create-user --email smoke-b@example.com --name "Smoke B"
SMOKE_PASSWORD='smoke passphrase 123' python scripts/smoke_test.py http://localhost:8000
```

Check the ledger at any time (every currency must add up to exactly zero):

```bash
python -m bank313 ledger-check
```

---

## 4. Settings (environment variables)

Only the first two are required.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | none | `postgresql://USER:PASSWORD@HOST:PORT/DB` |
| `SECRET_KEY` | none | 32+ random characters. Signs session cookies. Use the same value on every replica |
| `BASE_URL` | `http://localhost:8000` | public address, used for links in emails |
| `COOKIE_SECURE` | `false` | set `true` once served over HTTPS |
| `TRUSTED_PROXIES` | `0` | number of proxies/load balancers in front (so the real client IP and `https` are trusted) |
| `MAIL_MODE` | `console` | `console` logs emails, `smtp` sends them (also set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`) |
| `SHOW_DEV_LINKS` | `false` | show confirmation/reset links on the page. **Local only** |
| `AUTO_VERIFY_EMAIL` | `false` | skip email confirmation (demos) |
| `ALLOW_REGISTRATION` | `true` | close sign-ups |
| `ENABLE_DEMO_FUNDING` | `true` | the simulated "Add demo funds" button. Turn it off for anything but a demo |
| `RATE_LIMIT` | `true` | login/register/reset throttling (kept in memory per process) |
| `BCRYPT_ROUNDS` | `12` | password hashing cost. Raise CPU requests if you raise this |
| `SESSION_HOURS` | `8` | how long a login lasts |
| `DB_POOL_MAX` | `10` | connections per process |

---

## 5. Things you need to know for hosting it

These are the lessons from reviewing the Codex version, built in here so you do not trip over them:

- **Email in the cloud.** The Codex app only produced confirmation tokens in development mode, so nobody could activate an account in production. Here, set `MAIL_MODE=smtp` with a real provider. For a demo with no mail server, use `AUTO_VERIFY_EMAIL=true` instead (insecure; demos only).
- **Health checks.** `/health` says the process is alive and does not touch the database (use it for a liveness probe). `/ready` checks that the database answers and every migration is applied (use it for a readiness probe). If the database is down the app stays up and answers 503 instead of crashing.
- **Migrations are a separate step:** `python -m bank313 migrate`.
- **Behind a load balancer / ingress**, set `TRUSTED_PROXIES=1` and `COOKIE_SECURE=true`, and make sure the proxy sends `X-Forwarded-For` and `X-Forwarded-Proto`.
- **Keep `/metrics` private.** It is unauthenticated. Do not expose it through the public ingress. Let Prometheus scrape it inside the cluster.
- **Logging.** One JSON line per request on stdout, with an `X-Request-ID`. Passwords, tokens and secrets are never logged. (In `MAIL_MODE=console` the email body, including its link, is logged, which is another reason not to use it in production.)
- **Secrets.** `DATABASE_URL`, `SECRET_KEY` and `SMTP_PASSWORD` belong in a secret store (Key Vault, a Kubernetes Secret), not in the image or the repository.
- **Scaling.** The app is stateless, so you can run several replicas. Two things are per-process: the rate limiter, and the Prometheus counters. For strict global rate limits, put limits at the ingress as well.
- **Not run in production with the dev server.** Use `gunicorn wsgi:app`.

## 6. What is in the app

- **Pages:** Overview, Accounts (wallets, demo funding, open another currency), Payments, Transactions, Notifications, Administration (admins only: counts, ledger integrity, recent audit events). Cards, Exchange, Savings, Investments, Crypto, Analytics, Settings and Help are placeholder pages, like in the Codex version. They are good candidates for the "new feature" you want to ship later.
- **JSON API** (prefix `/api`; every POST needs the `X-CSRF-Token` header from `GET /api/session`): `session`, `login`, `logout`, `wallets`, `wallets/<id>/fund`, `transfers`, `transactions`. Money is in minor units (`1250` = 12.50). Transfers and funding need an `Idempotency-Key` header of 16 to 100 characters.
- **Ledger rules enforced by the database itself**, not only by the app: entries cannot be changed or deleted, a transaction must balance (debits = credits, one currency) before it can be posted, and posted transactions are frozen. A balance is always the sum of posted entries.
- **Security:** bcrypt passwords (SHA-256 pre-hash, so long passphrases are not silently cut at 72 bytes), signed session cookies re-checked against the database on every request, CSRF protection, a strict Content-Security-Policy (no inline scripts or styles), the usual security headers, rate limiting, no account enumeration (same answers for known and unknown emails), a full audit trail.

## 7. Honest limits

- The tests, lint, a live gunicorn run and the smoke test were run against PostgreSQL 16 on Python 3.13. It has **not** been run on Windows (gunicorn does not run natively on Windows; use WSL or `flask run`), and **not** in Docker or Kubernetes. That part is yours.
- Funding is simulated and there is no KYC, no real payment network, no card issuing. It is a learning and DevOps practice application, not something to put real money through.
- Single currency per transfer; no exchange yet.
- Fixed list of currencies: EUR, USD, GBP, NGN, CHF, CAD, HUF.

## 8. Project layout

```
bank313/            application package
  __init__.py       app factory, security headers, logging, error handling
  config.py         settings from environment variables
  db.py             connection pool and migration runner
  migrations/       SQL files (0001_init.sql)
  ledger.py         wallets, transfers, funding, history, integrity report
  users.py          registration, email confirmation, login, password reset
  web.py            HTML pages        api.py   JSON API        ops.py   /health /ready /metrics
  templates/ static/
tests/              pytest suite (needs TEST_DATABASE_URL)
scripts/smoke_test.py   checks a running copy
wsgi.py             entry point for gunicorn
```
