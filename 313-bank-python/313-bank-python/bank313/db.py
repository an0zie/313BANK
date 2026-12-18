"""Database access: a small connection pool and the migration runner."""
import logging
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
log = logging.getLogger("bank313.db")


def migration_files():
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


class Database:
    def __init__(self, url, max_size=10):
        # open=False + open() without waiting: the app can start (and report
        # "alive") even if the database is not reachable yet.
        self.pool = ConnectionPool(url, min_size=1, max_size=max_size, open=False,
                                   kwargs={"row_factory": dict_row, "connect_timeout": 3})
        self.pool.open()

    @contextmanager
    def connection(self):
        """One transaction: commits when the block ends, rolls back on an error."""
        with self.pool.connection(timeout=3) as conn:
            yield conn

    def ping(self):
        """True when the database answers AND every migration has been applied."""
        try:
            with self.connection() as conn:
                row = conn.execute(
                    "SELECT to_regclass('public.schema_migrations') IS NOT NULL AS has_table"
                ).fetchone()
                if not row["has_table"]:
                    return False, "database is not migrated (run: python -m bank313 migrate)"
                applied = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
            missing = [f.name for f in migration_files() if f.name not in applied]
            if missing:
                return False, f"pending migrations: {', '.join(missing)}"
            return True, "ok"
        except (psycopg.Error, PoolTimeout) as error:
            log.warning("database check failed: %s", error)
            return False, "database unreachable"

    def close(self):
        self.pool.close()


def migrate(url):
    """Apply any SQL files in migrations/ that have not run yet. Safe to repeat."""
    applied_now = []
    with psycopg.connect(url, row_factory=dict_row) as conn:
        conn.execute("SELECT pg_advisory_lock(31331)")   # one migrator at a time
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                         "name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            conn.commit()
            done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
            for path in migration_files():
                if path.name in done:
                    continue
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                conn.commit()
                applied_now.append(path.name)
        finally:
            conn.execute("SELECT pg_advisory_unlock(31331)")
            conn.commit()
    return applied_now
