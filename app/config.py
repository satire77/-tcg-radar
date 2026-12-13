from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse


def normalize_database_url(raw_url: str | None) -> str:
    """Normalize DATABASE_URL for psycopg v3 or fallback to local SQLite."""
    url = (raw_url or "").strip()
    if not url:
        return "sqlite:///./tcg_radar.db"
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://") :]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql://" + url[len("postgresql+psycopg2://") :]
    return url


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int, min_val: int, max_val: int) -> int:
    try:
        parsed = int((value or "").strip())
        return max(min_val, min(max_val, parsed))
    except (ValueError, TypeError):
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    encryption_key: str
    cron_token: str
    app_username: str
    app_password: str
    timezone: str
    scan_start_hour: int
    scan_start_minute: int
    scan_end_hour: int
    scan_end_minute: int
    scan_interval_minutes: int
    session_days: int
    enable_internal_scheduler: bool
    cookie_secure: bool
    http_timeout_seconds: float

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite:")

    @property
    def sqlite_path(self) -> str:
        if self.database_url.startswith("sqlite:///"):
            return self.database_url[len("sqlite:///") :]
        return "./tcg_radar.db"

    @property
    def db_backend_label(self) -> str:
        if self.is_sqlite:
            return "SQLite (local)"
        host = urlparse(self.database_url).hostname or "PostgreSQL"
        if "neon" in host.lower():
            return "PostgreSQL (Neon)"
        return "PostgreSQL"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    secret_key = os.getenv("SECRET_KEY", "").strip() or "dev-local-secret-key-change-in-production"
    encryption_key = os.getenv("ENCRYPTION_KEY", "").strip() or secret_key
    is_render = bool(os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_URL"))
    cookie_secure = _as_bool(os.getenv("COOKIE_SECURE"), default=is_render)
    return Settings(
        database_url=normalize_database_url(os.getenv("DATABASE_URL")),
        secret_key=secret_key,
        encryption_key=encryption_key,
        cron_token=os.getenv("CRON_TOKEN", "").strip(),
        app_username=os.getenv("APP_USERNAME", "").strip(),
        app_password=os.getenv("APP_PASSWORD", "").strip(),
        timezone=os.getenv("TIMEZONE", "Europe/Paris").strip() or "Europe/Paris",
        scan_start_hour=_as_int(os.getenv("SCAN_START_HOUR"), 6, 0, 23),
        scan_start_minute=_as_int(os.getenv("SCAN_START_MINUTE"), 58, 0, 59),
        scan_end_hour=_as_int(os.getenv("SCAN_END_HOUR"), 0, 0, 23),
        scan_end_minute=_as_int(os.getenv("SCAN_END_MINUTE"), 23, 0, 59),
        scan_interval_minutes=_as_int(os.getenv("SCAN_INTERVAL_MINUTES"), 20, 5, 120),
        session_days=_as_int(os.getenv("SESSION_DAYS"), 30, 1, 90),
        enable_internal_scheduler=_as_bool(os.getenv("ENABLE_INTERNAL_SCHEDULER"), default=True),
        cookie_secure=cookie_secure,
        http_timeout_seconds=float(os.getenv("HTTP_TIMEOUT_SECONDS", "25")),
    )
