from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Generator, Iterable, Optional

from app.config import get_settings
from app.security import generate_token, hash_password


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_iso(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=timezone.utc)
        return val.isoformat()
    return str(val)


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_config (
    id INTEGER PRIMARY KEY,
    admin_username TEXT,
    admin_password_hash TEXT,
    telegram_bot_token_enc TEXT,
    telegram_chat_id TEXT,
    telegram_enabled INTEGER NOT NULL DEFAULT 1,
    scan_start_hour INTEGER NOT NULL DEFAULT 6,
    scan_start_minute INTEGER NOT NULL DEFAULT 58,
    scan_end_hour INTEGER NOT NULL DEFAULT 0,
    scan_end_minute INTEGER NOT NULL DEFAULT 23,
    scan_interval_minutes INTEGER NOT NULL DEFAULT 20,
    cron_token_fallback TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS site_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    username TEXT,
    password_enc TEXT,
    baseline_completed INTEGER NOT NULL DEFAULT 0,
    last_scan_at TEXT,
    last_status TEXT NOT NULL DEFAULT 'not_configured',
    last_message TEXT,
    last_products_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_key TEXT NOT NULL,
    external_id TEXT NOT NULL,
    game TEXT NOT NULL,
    language TEXT,
    title TEXT NOT NULL,
    brand TEXT,
    section TEXT,
    url TEXT NOT NULL,
    image_url TEXT,
    price_text TEXT,
    stock_status TEXT NOT NULL DEFAULT 'unknown',
    is_preorder INTEGER NOT NULL DEFAULT 0,
    in_restock_section INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    in_catalog INTEGER NOT NULL DEFAULT 1,
    missed_scans INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_restock_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(site_key, external_id)
);

CREATE INDEX IF NOT EXISTS idx_products_site_game ON products(site_key, game);
CREATE INDEX IF NOT EXISTS idx_products_last_seen ON products(last_seen_at);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_key TEXT NOT NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    game TEXT NOT NULL,
    language TEXT,
    title TEXT NOT NULL,
    price_text TEXT,
    url TEXT NOT NULL,
    image_url TEXT,
    details TEXT,
    telegram_sent INTEGER NOT NULL DEFAULT 0,
    telegram_error TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alerts_created ON alert_events(created_at);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    products_scanned INTEGER NOT NULL DEFAULT 0,
    alerts_created INTEGER NOT NULL DEFAULT 0,
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_scans_started ON scan_runs(started_at);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_config (
    id INTEGER PRIMARY KEY,
    admin_username TEXT,
    admin_password_hash TEXT,
    telegram_bot_token_enc TEXT,
    telegram_chat_id TEXT,
    telegram_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    scan_start_hour INTEGER NOT NULL DEFAULT 6,
    scan_start_minute INTEGER NOT NULL DEFAULT 58,
    scan_end_hour INTEGER NOT NULL DEFAULT 0,
    scan_end_minute INTEGER NOT NULL DEFAULT 23,
    scan_interval_minutes INTEGER NOT NULL DEFAULT 20,
    cron_token_fallback TEXT,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS site_accounts (
    id SERIAL PRIMARY KEY,
    site_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    username TEXT,
    password_enc TEXT,
    baseline_completed BOOLEAN NOT NULL DEFAULT FALSE,
    last_scan_at TIMESTAMPTZ,
    last_status TEXT NOT NULL DEFAULT 'not_configured',
    last_message TEXT,
    last_products_count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id SERIAL PRIMARY KEY,
    site_key TEXT NOT NULL,
    external_id TEXT NOT NULL,
    game TEXT NOT NULL,
    language TEXT,
    title TEXT NOT NULL,
    brand TEXT,
    section TEXT,
    url TEXT NOT NULL,
    image_url TEXT,
    price_text TEXT,
    stock_status TEXT NOT NULL DEFAULT 'unknown',
    is_preorder BOOLEAN NOT NULL DEFAULT FALSE,
    in_restock_section BOOLEAN NOT NULL DEFAULT FALSE,
    hidden BOOLEAN NOT NULL DEFAULT FALSE,
    in_catalog BOOLEAN NOT NULL DEFAULT TRUE,
    missed_scans INTEGER NOT NULL DEFAULT 0,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    last_restock_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(site_key, external_id)
);

CREATE INDEX IF NOT EXISTS idx_products_site_game ON products(site_key, game);
CREATE INDEX IF NOT EXISTS idx_products_last_seen ON products(last_seen_at);

CREATE TABLE IF NOT EXISTS alert_events (
    id SERIAL PRIMARY KEY,
    site_key TEXT NOT NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    game TEXT NOT NULL,
    language TEXT,
    title TEXT NOT NULL,
    price_text TEXT,
    url TEXT NOT NULL,
    image_url TEXT,
    details TEXT,
    telegram_sent BOOLEAN NOT NULL DEFAULT FALSE,
    telegram_error TEXT,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alerts_created ON alert_events(created_at);

CREATE TABLE IF NOT EXISTS scan_runs (
    id SERIAL PRIMARY KEY,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ,
    products_scanned INTEGER NOT NULL DEFAULT 0,
    alerts_created INTEGER NOT NULL DEFAULT 0,
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_scans_started ON scan_runs(started_at);
"""


DEFAULT_SITES = [
    ("distriwiz", "Distriwiz", "https://distriwiz.com"),
    ("pointplus", "NAP Presse", "https://pointplus.nap-retail.com"),
]


class DB:
    """Thin dual-backend SQL adapter supporting local SQLite and PostgreSQL (Neon)."""

    def __init__(self, conn: Any, is_postgres: bool):
        self._conn = conn
        self.is_postgres = is_postgres

    def _adapt_sql(self, sql: str) -> str:
        if self.is_postgres:
            return sql.replace("?", "%s")
        return sql

    def _adapt_params(self, params: Iterable[Any]) -> tuple[Any, ...]:
        if self.is_postgres:
            return tuple(params)
        return tuple(int(p) if isinstance(p, bool) else p for p in params)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Any:
        cur = self._conn.cursor()
        cur.execute(self._adapt_sql(sql), self._adapt_params(params))
        return cur

    def fetchone(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict[str, Any]]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        cur.close()
        if row is None:
            return None
        return dict(row)

    def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return [dict(r) for r in rows]

    def execute_returning_id(self, sql: str, params: Iterable[Any] = ()) -> int:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        cur.close()
        if row is None:
            return 0
        if isinstance(row, dict):
            return int(row["id"])
        return int(row[0])

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def open_db() -> DB:
    settings = get_settings()
    if settings.is_sqlite:
        conn = sqlite3.connect(settings.sqlite_path, timeout=20.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return DB(conn, is_postgres=False)

    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=15)
    return DB(conn, is_postgres=True)


@contextmanager
def db_scope() -> Generator[DB, None, None]:
    db = open_db()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Generator[DB, None, None]:
    db = open_db()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables if needed and seed default AppConfig and SiteAccount rows."""
    settings = get_settings()
    now = utcnow_iso()

    with db_scope() as db:
        schema = POSTGRES_SCHEMA if db.is_postgres else SQLITE_SCHEMA
        for stmt in [s.strip() for s in schema.split(";") if s.strip()]:
            db.execute(stmt)

        # Safe migrations for existing databases (avoid unnecessary ALTER TABLE locks on Postgres)
        migrated_schedule_minutes = False
        if db.is_postgres:
            pg_cols = {
                c["column_name"]
                for c in db.fetchall(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'products'"
                )
            }
            if "hidden" not in pg_cols:
                db.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS hidden BOOLEAN NOT NULL DEFAULT FALSE")
            if "in_catalog" not in pg_cols:
                db.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS in_catalog BOOLEAN NOT NULL DEFAULT TRUE")
            if "missed_scans" not in pg_cols:
                db.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS missed_scans INTEGER NOT NULL DEFAULT 0")

            cfg_cols = {
                c["column_name"]
                for c in db.fetchall(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'app_config'"
                )
            }
            if "scan_start_minute" not in cfg_cols:
                db.execute("ALTER TABLE app_config ADD COLUMN IF NOT EXISTS scan_start_minute INTEGER NOT NULL DEFAULT 58")
                migrated_schedule_minutes = True
            if "scan_end_minute" not in cfg_cols:
                db.execute("ALTER TABLE app_config ADD COLUMN IF NOT EXISTS scan_end_minute INTEGER NOT NULL DEFAULT 23")
                migrated_schedule_minutes = True
        else:
            cols = {c["name"] for c in db.fetchall("PRAGMA table_info(products)")}
            if "hidden" not in cols:
                db.execute("ALTER TABLE products ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
            if "in_catalog" not in cols:
                db.execute("ALTER TABLE products ADD COLUMN in_catalog INTEGER NOT NULL DEFAULT 1")
            if "missed_scans" not in cols:
                db.execute("ALTER TABLE products ADD COLUMN missed_scans INTEGER NOT NULL DEFAULT 0")

            cfg_cols = {c["name"] for c in db.fetchall("PRAGMA table_info(app_config)")}
            if "scan_start_minute" not in cfg_cols:
                db.execute("ALTER TABLE app_config ADD COLUMN scan_start_minute INTEGER NOT NULL DEFAULT 58")
                migrated_schedule_minutes = True
            if "scan_end_minute" not in cfg_cols:
                db.execute("ALTER TABLE app_config ADD COLUMN scan_end_minute INTEGER NOT NULL DEFAULT 23")
                migrated_schedule_minutes = True

        cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1")
        if cfg is None:
            admin_user = settings.app_username or None
            admin_hash = hash_password(settings.app_password) if (settings.app_username and settings.app_password) else None
            cron_fb = settings.cron_token or generate_token(24)
            db.execute(
                """
                INSERT INTO app_config (
                    id, admin_username, admin_password_hash, telegram_enabled,
                    scan_start_hour, scan_start_minute, scan_end_hour, scan_end_minute,
                    scan_interval_minutes, cron_token_fallback, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    admin_user,
                    admin_hash,
                    True,
                    settings.scan_start_hour,
                    settings.scan_start_minute,
                    settings.scan_end_hour,
                    settings.scan_end_minute,
                    settings.scan_interval_minutes,
                    cron_fb,
                    now,
                ),
            )
        else:
            if migrated_schedule_minutes:
                db.execute(
                    """
                    UPDATE app_config
                    SET scan_start_hour = ?, scan_start_minute = ?, scan_end_hour = ?, scan_end_minute = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (6, 58, 0, 23, now),
                )
            if not cfg.get("cron_token_fallback"):
                db.execute(
                    "UPDATE app_config SET cron_token_fallback = ?, updated_at = ? WHERE id = 1",
                    (settings.cron_token or generate_token(24), now),
                )
            if not cfg.get("admin_password_hash") and settings.app_username and settings.app_password:
                db.execute(
                    "UPDATE app_config SET admin_username = ?, admin_password_hash = ?, updated_at = ? WHERE id = 1",
                    (settings.app_username, hash_password(settings.app_password), now),
                )

        for site_key, display_name, base_url in DEFAULT_SITES:
            exists = db.fetchone("SELECT id, display_name FROM site_accounts WHERE site_key = ?", (site_key,))
            if not exists:
                db.execute(
                    """
                    INSERT INTO site_accounts (
                        site_key, display_name, base_url, enabled,
                        baseline_completed, last_status, last_message,
                        last_products_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        site_key,
                        display_name,
                        base_url,
                        True,
                        False,
                        "not_configured",
                        "Identifiants non renseignés",
                        0,
                        now,
                    ),
                )
            elif exists.get("display_name") != display_name:
                db.execute(
                    "UPDATE site_accounts SET display_name = ?, updated_at = ? WHERE id = ?",
                    (display_name, now, exists["id"]),
                )

        cleanup_catalog_with_filter(db)


def cleanup_catalog_with_filter(db: DB) -> dict[str, int]:
    """Re-apply TCG classifier to existing DB products to hide books/mangas/toys and fix language tags.

    Uses hidden=True instead of deleting rows so an older local worker never treats
    a filtered item as a brand-new product.
    """
    from app.tcg_filter import classify_tcg_product

    rows = db.fetchall("SELECT id, title, brand, section, game, language, hidden, first_seen_at FROM products")
    removed = 0
    restored = 0
    updated_lang = 0

    for row in rows:
        sec = row.get("section") or ""
        sec_low = sec.lower()
        hint = None
        if "pokemon" in sec_low:
            hint = "pokemon"
        elif "one-piece" in sec_low or "one piece" in sec_low or "onepiece" in sec_low:
            hint = "one_piece"
        elif row.get("game") in {"pokemon", "one_piece"}:
            hint = row.get("game")

        res = classify_tcg_product(
            title=row["title"],
            brand=row.get("brand"),
            section=sec,
            section_game_hint=hint,
        )
        if res is None:
            if not bool(row.get("hidden")):
                db.execute("DELETE FROM alert_events WHERE product_id = ?", (row["id"],))
                db.execute("UPDATE products SET hidden = ? WHERE id = ?", (True, row["id"]))
                removed += 1
        else:
            # Restore genuine TCG items with truncated Point Plus titles accidentally hidden during today's filter pass
            first_seen_iso = normalize_iso(row.get("first_seen_at")) or ""
            if (
                bool(row.get("hidden"))
                and first_seen_iso >= "2026-12-13"
                and (row["title"].endswith(("...", "…")) or "pokemon" in sec_low)
            ):
                db.execute(
                    "UPDATE products SET hidden = ?, game = ?, language = ? WHERE id = ?",
                    (False, res.game, res.language, row["id"]),
                )
                restored += 1
            elif not bool(row.get("hidden")) and (
                res.language != row.get("language") or res.game != row.get("game")
            ):
                db.execute(
                    "UPDATE products SET game = ?, language = ? WHERE id = ?",
                    (res.game, res.language, row["id"]),
                )
                updated_lang += 1

    # Also clean stale non-TCG alert events while preserving valid alerts whose titles were truncated
    alert_rows = db.fetchall("SELECT id, product_id, event_type, title, game FROM alert_events ORDER BY created_at DESC, id DESC")
    seen_preorder_products: set[int] = set()
    for arow in alert_rows:
        ahint = arow.get("game") if arow.get("game") in {"pokemon", "one_piece"} else None
        if classify_tcg_product(title=arow["title"], section_game_hint=ahint) is None:
            db.execute("DELETE FROM alert_events WHERE id = ?", (arow["id"],))
            continue
        if arow.get("event_type") == "PREORDER" and arow.get("product_id") is not None:
            pid = int(arow["product_id"])
            if pid in seen_preorder_products:
                db.execute("DELETE FROM alert_events WHERE id = ?", (arow["id"],))
            else:
                seen_preorder_products.add(pid)

    return {"removed": removed, "restored": restored, "updated_lang": updated_lang}
