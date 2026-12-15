from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import DB, db_scope, get_db, init_db, normalize_iso, utcnow_iso
from app.scanner import format_window_label, get_scraper, is_within_active_hours, run_scan
from app.security import (
    SESSION_COOKIE_NAME,
    constant_time_equals,
    create_session_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    verify_password,
    verify_session_token,
)
from app.telegram_notifier import detect_telegram_chat_id, send_test_telegram

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

_FAILED_LOGINS: dict[str, list[float]] = defaultdict(list)
_MAX_LOGIN_ATTEMPTS = 12
_LOGIN_WINDOW_SECONDS = 900


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    attempts = [t for t in _FAILED_LOGINS[client_ip] if now - t < _LOGIN_WINDOW_SECONDS]
    _FAILED_LOGINS[client_ip] = attempts
    if len(attempts) >= _MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Trop de tentatives. Réessaie dans quelques minutes.",
        )


def _record_failed_login(client_ip: str) -> None:
    _FAILED_LOGINS[client_ip].append(time.monotonic())


def _clear_failed_logins(client_ip: str) -> None:
    _FAILED_LOGINS.pop(client_ip, None)


def _render_login_html(setup_required: bool) -> str:
    raw = (TEMPLATES_DIR / "login.html").read_text(encoding="utf-8")
    if setup_required:
        intro = (
            "<strong>Première visite :</strong> choisis ton identifiant et ton mot de passe privé "
            "pour protéger ton radar. Tu resteras connecté 30 jours sur ton iPhone."
        )
        mode = "setup"
        ac_pwd = "new-password"
        placeholder = "6 caractères minimum"
        btn_label = "Créer mon accès privé"
    else:
        intro = "Connecte-toi à ton espace privé. Ta session restera ouverte pendant 30 jours."
        mode = "login"
        ac_pwd = "current-password"
        placeholder = "••••••••"
        btn_label = "Se connecter"
    return (
        raw.replace("{{AUTH_INTRO}}", intro)
        .replace("{{AUTH_MODE}}", mode)
        .replace("{{AUTH_AUTOCOMPLETE}}", ac_pwd)
        .replace("{{AUTH_PLACEHOLDER}}", placeholder)
        .replace("{{AUTH_BUTTON}}", btn_label)
    )


def _render_index_html() -> str:
    return (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")


def _active_cron_token(cfg: dict | None) -> str:
    env_token = get_settings().cron_token
    if env_token:
        return env_token
    return (cfg.get("cron_token_fallback") if cfg else "") or ""


def _is_setup_required(db: DB) -> bool:
    cfg = db.fetchone("SELECT admin_username, admin_password_hash FROM app_config WHERE id = 1")
    if cfg and cfg.get("admin_username") and cfg.get("admin_password_hash"):
        return False
    return True


def _set_auth_cookie(response: Response, username: str) -> None:
    settings = get_settings()
    token = create_session_token(username)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def get_current_user_optional(request: Request, db: DB = Depends(get_db)) -> Optional[str]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    username = verify_session_token(token)
    if not username:
        return None
    cfg = db.fetchone("SELECT admin_username FROM app_config WHERE id = 1")
    if not cfg or not cfg.get("admin_username"):
        return None
    if not constant_time_equals(username, cfg["admin_username"]):
        return None
    return username


def require_user(user: Optional[str] = Depends(get_current_user_optional)) -> str:
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Connexion requise.",
        )
    return user


async def _internal_scheduler_loop() -> None:
    """Lightweight background scheduler for local / awake server runs (7h-23h Europe/Paris)."""
    await asyncio.sleep(15)
    while True:
        try:
            should_run = False
            with db_scope() as db:
                cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1")
                if cfg:
                    active, _ = is_within_active_hours(
                        int(cfg["scan_start_hour"]),
                        int(cfg["scan_end_hour"]),
                        start_minute=int(cfg.get("scan_start_minute", 0)),
                        end_minute=int(cfg.get("scan_end_minute", 0)),
                    )
                    if active:
                        site_cnt = db.fetchone(
                            "SELECT COUNT(*) AS cnt FROM site_accounts WHERE enabled = ? AND username IS NOT NULL AND password_enc IS NOT NULL",
                            (True,),
                        )
                        if site_cnt and int(site_cnt["cnt"]) > 0:
                            last_run = db.fetchone(
                                "SELECT started_at FROM scan_runs WHERE status IN ('completed', 'running') ORDER BY started_at DESC LIMIT 1"
                            )
                            if last_run is None:
                                should_run = True
                            else:
                                started_raw = normalize_iso(last_run["started_at"])
                                started_dt = datetime.fromisoformat(started_raw)
                                if started_dt.tzinfo is None:
                                    started_dt = started_dt.replace(tzinfo=timezone.utc)
                                elapsed = (datetime.now(timezone.utc) - started_dt).total_seconds()
                                if elapsed >= int(cfg["scan_interval_minutes"]) * 60:
                                    should_run = True
            if should_run:
                logger.info("Internal scheduler triggering scan")
                await run_scan(trigger="scheduler", force=False)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Scheduler loop error: %s", exc)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler_task = None
    if get_settings().enable_internal_scheduler:
        scheduler_task = asyncio.create_task(_internal_scheduler_loop())
    try:
        yield
    finally:
        if scheduler_task:
            scheduler_task.cancel()
            try:
                await scheduler_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="TCG Radar", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------- Pydantic Schemas ----------------


class AuthPayload(BaseModel):
    username: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=4, max_length=200)


class SiteUpdatePayload(BaseModel):
    username: Optional[str] = Field(default=None, max_length=255)
    password: Optional[str] = Field(default=None, max_length=255)
    enabled: Optional[bool] = None


class SiteTestPayload(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None


class TelegramUpdatePayload(BaseModel):
    bot_token: Optional[str] = Field(default=None, max_length=255)
    chat_id: Optional[str] = Field(default=None, max_length=120)
    telegram_enabled: Optional[bool] = None


class TelegramTestPayload(BaseModel):
    bot_token: Optional[str] = None
    chat_id: Optional[str] = None


class ScheduleUpdatePayload(BaseModel):
    scan_start_hour: int = Field(..., ge=0, le=23)
    scan_start_minute: int = Field(default=0, ge=0, le=59)
    scan_end_hour: int = Field(..., ge=0, le=23)
    scan_end_minute: int = Field(default=0, ge=0, le=59)
    scan_interval_minutes: int = Field(..., ge=5, le=60)


class PasswordChangePayload(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_username: Optional[str] = Field(default=None, min_length=2, max_length=100)
    new_password: str = Field(..., min_length=6, max_length=200)


class ScanNowPayload(BaseModel):
    site_key: Optional[str] = None


# ---------------- Public / PWA Routes ----------------


@app.get("/health")
def health_check():
    return {"status": "ok", "db": get_settings().db_backend_label}


@app.get("/manifest.webmanifest")
def manifest_file():
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
def service_worker_file():
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/login", response_class=HTMLResponse)
def login_page(
    db: DB = Depends(get_db),
    user: Optional[str] = Depends(get_current_user_optional),
):
    if user:
        return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)
    return HTMLResponse(_render_login_html(_is_setup_required(db)))


@app.get("/", response_class=HTMLResponse)
def index_page(user: Optional[str] = Depends(get_current_user_optional)):
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    return HTMLResponse(_render_index_html())


# ---------------- Auth API ----------------


@app.post("/api/auth/setup")
def auth_setup(payload: AuthPayload, response: Response, db: DB = Depends(get_db)):
    if not _is_setup_required(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Le compte privé est déjà configuré.",
        )
    username = payload.username.strip()
    if len(username) < 2 or len(payload.password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Identifiant (min 2 car.) et mot de passe (min 6 car.) requis.",
        )
    db.execute(
        "UPDATE app_config SET admin_username = ?, admin_password_hash = ?, updated_at = ? WHERE id = 1",
        (username, hash_password(payload.password), utcnow_iso()),
    )
    db.commit()
    _set_auth_cookie(response, username)
    return {"ok": True, "username": username}


@app.post("/api/auth/login")
def auth_login(
    payload: AuthPayload,
    request: Request,
    response: Response,
    db: DB = Depends(get_db),
):
    client_ip = request.client.host if request.client else "unknown"
    _check_rate_limit(client_ip)

    if _is_setup_required(db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Crée d'abord ton accès privé.",
        )

    cfg = db.fetchone("SELECT admin_username, admin_password_hash FROM app_config WHERE id = 1")
    valid_user = cfg is not None and constant_time_equals(payload.username.strip(), cfg.get("admin_username"))
    valid_pass = cfg is not None and verify_password(payload.password, cfg.get("admin_password_hash"))

    if not (valid_user and valid_pass):
        _record_failed_login(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identifiant ou mot de passe incorrect.",
        )

    _clear_failed_logins(client_ip)
    _set_auth_cookie(response, cfg["admin_username"])
    return {"ok": True, "username": cfg["admin_username"]}


@app.post("/api/auth/logout")
def auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


# ---------------- Cron Endpoint (cron-job.org) ----------------


@app.api_route("/api/cron/scan", methods=["GET", "POST", "HEAD"])
async def cron_scan(
    request: Request,
    token: Optional[str] = Query(default=None),
    force: bool = Query(default=False),
    wait: bool = Query(default=False),
    db: DB = Depends(get_db),
):
    provided = (token or request.headers.get("X-Cron-Token") or "").strip()
    cfg = db.fetchone(
        "SELECT cron_token_fallback, scan_start_hour, scan_start_minute, scan_end_hour, scan_end_minute, scan_interval_minutes FROM app_config WHERE id = 1"
    )
    expected = _active_cron_token(cfg)
    if not expected or not constant_time_equals(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token cron invalide.",
        )

    is_head = request.method.upper() == "HEAD"

    if wait and not is_head:
        return await run_scan(trigger="cron", force=force)

    start_h = int(cfg["scan_start_hour"]) if cfg else get_settings().scan_start_hour
    start_m = int(cfg.get("scan_start_minute", get_settings().scan_start_minute)) if cfg else get_settings().scan_start_minute
    end_h = int(cfg["scan_end_hour"]) if cfg else get_settings().scan_end_hour
    end_m = int(cfg.get("scan_end_minute", get_settings().scan_end_minute)) if cfg else get_settings().scan_end_minute
    interval_min = int(cfg["scan_interval_minutes"]) if cfg else get_settings().scan_interval_minutes
    active, local_now = is_within_active_hours(start_h, end_h, start_minute=start_m, end_minute=end_m)
    if not force and not active:
        if is_head:
            return Response(status_code=status.HTTP_200_OK)
        return {
            "status": "skipped",
            "reason": "outside_active_hours",
            "paris_time": local_now.strftime("%H:%M"),
            "window": format_window_label(start_h, end_h, start_m, end_m),
        }

    # Respect configured scan_interval_minutes even if cron-job.org pings every 10 min to keep Render Free awake
    if not force:
        last_run = db.fetchone(
            "SELECT started_at FROM scan_runs WHERE trigger IN ('cron', 'scheduler') AND status IN ('completed', 'running') ORDER BY started_at DESC LIMIT 1"
        )
        if last_run and last_run.get("started_at"):
            try:
                started_dt = datetime.fromisoformat(normalize_iso(last_run["started_at"]))
                if started_dt.tzinfo is None:
                    started_dt = started_dt.replace(tzinfo=timezone.utc)
                elapsed = (datetime.now(timezone.utc) - started_dt).total_seconds()
                if elapsed < max(5, interval_min - 1) * 60:
                    if is_head:
                        return Response(status_code=status.HTTP_200_OK)
                    return {"status": "ok", "reason": "interval_not_elapsed"}
            except Exception:
                pass

    asyncio.create_task(run_scan(trigger="cron", force=force))
    if is_head:
        return Response(status_code=status.HTTP_200_OK)
    return {"status": "started", "message": "Scan lancé en arrière-plan."}


# ---------------- Authenticated Dashboard API ----------------


@app.get("/api/overview")
def api_overview(db: DB = Depends(get_db), user: str = Depends(require_user)):
    cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1") or {}
    start_h = int(cfg.get("scan_start_hour", get_settings().scan_start_hour))
    start_m = int(cfg.get("scan_start_minute", get_settings().scan_start_minute))
    end_h = int(cfg.get("scan_end_hour", get_settings().scan_end_hour))
    end_m = int(cfg.get("scan_end_minute", get_settings().scan_end_minute))
    interval = int(cfg.get("scan_interval_minutes", 20))
    active, paris_now = is_within_active_hours(start_h, end_h, start_minute=start_m, end_minute=end_m)

    since_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    total_products = int((db.fetchone("SELECT COUNT(*) AS c FROM products WHERE hidden = ?", (False,)) or {"c": 0})["c"])
    pokemon_count = int((db.fetchone("SELECT COUNT(*) AS c FROM products WHERE hidden = ? AND game = 'pokemon'", (False,)) or {"c": 0})["c"])
    one_piece_count = int((db.fetchone("SELECT COUNT(*) AS c FROM products WHERE hidden = ? AND game = 'one_piece'", (False,)) or {"c": 0})["c"])
    alerts_24h = int(
        (db.fetchone("SELECT COUNT(*) AS c FROM alert_events WHERE created_at >= ?", (since_24h,)) or {"c": 0})["c"]
    )
    alerts_total = int((db.fetchone("SELECT COUNT(*) AS c FROM alert_events") or {"c": 0})["c"])

    sites = db.fetchall("SELECT * FROM site_accounts ORDER BY id ASC")
    configured_sites = sum(
        1 for s in sites if s.get("username") and s.get("password_enc") and bool(s.get("enabled"))
    )
    last_runs = db.fetchall("SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT 6")

    return {
        "username": user,
        "paris_time": paris_now.strftime("%H:%M"),
        "active_window": active,
        "window_label": format_window_label(start_h, end_h, start_m, end_m),
        "scan_interval_minutes": interval,
        "db_backend": get_settings().db_backend_label,
        "telegram_configured": bool(
            cfg.get("telegram_bot_token_enc") and cfg.get("telegram_chat_id") and bool(cfg.get("telegram_enabled"))
        ),
        "counts": {
            "products": total_products,
            "pokemon": pokemon_count,
            "one_piece": one_piece_count,
            "alerts_24h": alerts_24h,
            "alerts_total": alerts_total,
            "configured_sites": configured_sites,
            "total_sites": len(sites),
        },
        "recent_scans": [
            {
                "id": r["id"],
                "trigger": r["trigger"],
                "status": r["status"],
                "started_at": normalize_iso(r.get("started_at")),
                "finished_at": normalize_iso(r.get("finished_at")),
                "products_scanned": int(r.get("products_scanned", 0)),
                "alerts_created": int(r.get("alerts_created", 0)),
                "summary": r.get("summary"),
            }
            for r in last_runs
        ],
    }


@app.get("/api/alerts")
def api_alerts(
    game: str = Query(default="all"),
    event_type: str = Query(default="all"),
    site: str = Query(default="all"),
    limit: int = Query(default=60, ge=1, le=200),
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    clauses: list[str] = []
    params: list = []
    if game in {"pokemon", "one_piece"}:
        clauses.append("a.game = ?")
        params.append(game)
    if event_type in {"NEW", "RELISTED", "RESTOCK", "PREORDER", "OUT_OF_STOCK", "REMOVED"}:
        clauses.append("a.event_type = ?")
        params.append(event_type)
    if site in {"distriwiz", "pointplus"}:
        clauses.append("a.site_key = ?")
        params.append(site)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    rows = db.fetchall(
        f"""
        SELECT a.*, p.stock_status AS product_stock_status
        FROM alert_events a
        LEFT JOIN products p ON p.id = a.product_id
        {where}
        ORDER BY a.created_at DESC
        LIMIT ?
        """,
        params,
    )
    return {
        "alerts": [
            {
                "id": a["id"],
                "site_key": a["site_key"],
                "event_type": a["event_type"],
                "game": a["game"],
                "language": a.get("language"),
                "title": a["title"],
                "price_text": a.get("price_text"),
                "url": a["url"],
                "image_url": a.get("image_url"),
                "details": a.get("details"),
                "stock_status": a.get("product_stock_status"),
                "telegram_sent": bool(a.get("telegram_sent")),
                "telegram_error": a.get("telegram_error"),
                "created_at": normalize_iso(a.get("created_at")),
            }
            for a in rows
        ]
    }


@app.delete("/api/alerts/{alert_id}")
def api_delete_alert(
    alert_id: int,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    row = db.fetchone("SELECT id FROM alert_events WHERE id = ?", (alert_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Alerte introuvable.")
    db.execute("DELETE FROM alert_events WHERE id = ?", (alert_id,))
    db.commit()
    return {"ok": True}


@app.get("/api/products")
def api_products(
    game: str = Query(default="all"),
    site: str = Query(default="all"),
    stock: str = Query(default="all"),
    sort: str = Query(default="recent"),
    q: str = Query(default=""),
    limit: int = Query(default=120, ge=1, le=300),
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    clauses: list[str] = ["hidden = ?"]
    params: list = [False]
    if game in {"pokemon", "one_piece"}:
        clauses.append("game = ?")
        params.append(game)
    if site in {"distriwiz", "pointplus"}:
        clauses.append("site_key = ?")
        params.append(site)
    if stock == "in_stock":
        clauses.append("stock_status = ?")
        params.append("in_stock")
    elif stock == "preorder":
        clauses.append("(stock_status = ? OR is_preorder = ?)")
        params.extend(["preorder", True])
    elif stock == "out_of_stock":
        clauses.append("(stock_status IN (?, ?) AND is_preorder = ?)")
        params.extend(["out_of_stock", "unknown", False])
    search = q.strip()
    if search:
        like_pat = f"%{search.lower()}%"
        clauses.append("(LOWER(title) LIKE ? OR LOWER(COALESCE(brand, '')) LIKE ?)")
        params.extend([like_pat, like_pat])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    count_row = db.fetchone(f"SELECT COUNT(*) AS c FROM products {where}", params)
    total = int(count_row["c"]) if count_row else 0

    if sort == "created":
        order_by = "first_seen_at DESC, id DESC"
    elif sort == "restock":
        order_by = "CASE WHEN last_restock_at IS NULL THEN 1 ELSE 0 END ASC, last_restock_at DESC, first_seen_at DESC, id DESC"
    else:
        order_by = "COALESCE(last_restock_at, first_seen_at) DESC, first_seen_at DESC, id DESC"

    rows = db.fetchall(
        f"SELECT * FROM products {where} ORDER BY {order_by} LIMIT ?",
        [*params, limit],
    )
    return {
        "total": total,
        "products": [
            {
                "id": p["id"],
                "site_key": p["site_key"],
                "external_id": p["external_id"],
                "game": p["game"],
                "language": p.get("language"),
                "title": p["title"],
                "brand": p.get("brand"),
                "section": p.get("section"),
                "url": p["url"],
                "image_url": p.get("image_url"),
                "price_text": p.get("price_text"),
                "stock_status": p["stock_status"],
                "is_preorder": bool(p.get("is_preorder")),
                "first_seen_at": normalize_iso(p.get("first_seen_at")),
                "last_restock_at": normalize_iso(p.get("last_restock_at")),
                "last_seen_at": normalize_iso(p.get("last_seen_at")),
            }
            for p in rows
        ],
    }


@app.post("/api/products/{product_id}/hide")
def api_hide_product(
    product_id: int,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    row = db.fetchone("SELECT id FROM products WHERE id = ?", (product_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Produit introuvable.")
    db.execute("UPDATE products SET hidden = ?, updated_at = ? WHERE id = ?", (True, utcnow_iso(), product_id))
    db.execute("DELETE FROM alert_events WHERE product_id = ?", (product_id,))
    db.commit()
    return {"ok": True}


@app.get("/api/sites")
def api_sites(db: DB = Depends(get_db), _: str = Depends(require_user)):
    rows = db.fetchall("SELECT * FROM site_accounts ORDER BY id ASC")
    return {
        "sites": [
            {
                "site_key": s["site_key"],
                "display_name": s["display_name"],
                "base_url": s["base_url"],
                "enabled": bool(s["enabled"]),
                "username": s.get("username") or "",
                "has_password": bool(s.get("password_enc")),
                "baseline_completed": bool(s.get("baseline_completed")),
                "last_scan_at": normalize_iso(s.get("last_scan_at")),
                "last_status": s["last_status"],
                "last_message": s.get("last_message"),
                "last_products_count": int(s.get("last_products_count", 0)),
            }
            for s in rows
        ]
    }


@app.put("/api/sites/{site_key}")
def api_update_site(
    site_key: str,
    payload: SiteUpdatePayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = ?", (site_key,))
    if not site:
        raise HTTPException(status_code=404, detail="Site introuvable.")

    new_user = payload.username.strip() or None if payload.username is not None else site.get("username")
    new_pwd_enc = (
        encrypt_secret(payload.password.strip())
        if (payload.password is not None and payload.password.strip())
        else site.get("password_enc")
    )
    new_enabled = payload.enabled if payload.enabled is not None else bool(site["enabled"])
    new_status = site["last_status"]
    new_msg = site.get("last_message")
    if new_user and new_pwd_enc and new_status == "not_configured":
        new_status = "ready"
        new_msg = "Identifiants enregistrés (chiffrés)"

    db.execute(
        """
        UPDATE site_accounts
        SET username = ?, password_enc = ?, enabled = ?, last_status = ?, last_message = ?, updated_at = ?
        WHERE site_key = ?
        """,
        (new_user, new_pwd_enc, new_enabled, new_status, new_msg, utcnow_iso(), site_key),
    )
    db.commit()
    return {"ok": True, "message": f"Identifiants {site['display_name']} enregistrés et chiffrés."}


@app.post("/api/sites/{site_key}/test")
async def api_test_site(
    site_key: str,
    payload: SiteTestPayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    site = db.fetchone("SELECT * FROM site_accounts WHERE site_key = ?", (site_key,))
    if not site:
        raise HTTPException(status_code=404, detail="Site introuvable.")

    username = (payload.username or "").strip() or (site.get("username") or "")
    password = (payload.password or "").strip() or (decrypt_secret(site.get("password_enc")) or "")

    scraper = get_scraper(site_key)
    ok, msg = await scraper.test_login(username, password)

    db.execute(
        "UPDATE site_accounts SET last_status = ?, last_message = ?, updated_at = ? WHERE site_key = ?",
        ("ok" if ok else "auth_error", msg, utcnow_iso(), site_key),
    )
    db.commit()
    return {"ok": ok, "message": msg}


@app.post("/api/scan/now")
async def api_scan_now(
    payload: ScanNowPayload | None = None,
    _: str = Depends(require_user),
):
    site_key = payload.site_key if payload else None
    return await run_scan(trigger="manual", force=True, site_key=site_key)


@app.get("/api/settings")
def api_get_settings(
    request: Request,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1") or {}
    cron_token = _active_cron_token(cfg)
    base_url = str(request.base_url).rstrip("/")
    forwarded_proto = request.headers.get("x-forwarded-proto")
    if forwarded_proto == "https" and base_url.startswith("http://"):
        base_url = "https://" + base_url[len("http://") :]

    return {
        "admin_username": cfg.get("admin_username") or "",
        "telegram_enabled": bool(cfg.get("telegram_enabled", True)),
        "has_telegram_token": bool(cfg.get("telegram_bot_token_enc")),
        "telegram_chat_id": cfg.get("telegram_chat_id") or "",
        "scan_start_hour": int(cfg.get("scan_start_hour", get_settings().scan_start_hour)),
        "scan_start_minute": int(cfg.get("scan_start_minute", get_settings().scan_start_minute)),
        "scan_end_hour": int(cfg.get("scan_end_hour", get_settings().scan_end_hour)),
        "scan_end_minute": int(cfg.get("scan_end_minute", get_settings().scan_end_minute)),
        "scan_interval_minutes": int(cfg.get("scan_interval_minutes", 20)),
        "cron_url": f"{base_url}/api/cron/scan?token={cron_token}",
        "db_backend": get_settings().db_backend_label,
    }


@app.put("/api/settings/telegram")
def api_update_telegram(
    payload: TelegramUpdatePayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1")
    if not cfg:
        raise HTTPException(status_code=500, detail="Configuration introuvable.")

    new_tok_enc = (
        encrypt_secret(payload.bot_token.strip())
        if (payload.bot_token is not None and payload.bot_token.strip())
        else cfg.get("telegram_bot_token_enc")
    )
    new_chat = payload.chat_id.strip() or None if payload.chat_id is not None else cfg.get("telegram_chat_id")
    new_enabled = payload.telegram_enabled if payload.telegram_enabled is not None else bool(cfg["telegram_enabled"])

    db.execute(
        """
        UPDATE app_config
        SET telegram_bot_token_enc = ?, telegram_chat_id = ?, telegram_enabled = ?, updated_at = ?
        WHERE id = 1
        """,
        (new_tok_enc, new_chat, new_enabled, utcnow_iso()),
    )
    db.commit()
    return {"ok": True, "message": "Paramètres Telegram enregistrés."}


@app.post("/api/settings/telegram/detect-chat")
async def api_detect_telegram_chat(
    payload: TelegramTestPayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1") or {}
    token = (payload.bot_token or "").strip() or (decrypt_secret(cfg.get("telegram_bot_token_enc")) or "")
    res = await detect_telegram_chat_id(token)
    if res.ok and res.chat_id:
        new_tok_enc = (
            encrypt_secret(payload.bot_token.strip())
            if (payload.bot_token and payload.bot_token.strip())
            else cfg.get("telegram_bot_token_enc")
        )
        db.execute(
            "UPDATE app_config SET telegram_bot_token_enc = ?, telegram_chat_id = ?, updated_at = ? WHERE id = 1",
            (new_tok_enc, res.chat_id, utcnow_iso()),
        )
        db.commit()
    return {
        "ok": res.ok,
        "message": res.message,
        "chat_id": res.chat_id,
        "chat_title": res.chat_title,
    }


@app.post("/api/settings/telegram/test")
async def api_test_telegram(
    payload: TelegramTestPayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1") or {}
    token = (payload.bot_token or "").strip() or (decrypt_secret(cfg.get("telegram_bot_token_enc")) or "")
    chat_id = (payload.chat_id or "").strip() or (cfg.get("telegram_chat_id") or "")
    res = await send_test_telegram(token, chat_id)
    return {"ok": res.ok, "message": res.message}


@app.put("/api/settings/schedule")
def api_update_schedule(
    payload: ScheduleUpdatePayload,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    db.execute(
        """
        UPDATE app_config
        SET scan_start_hour = ?, scan_start_minute = ?, scan_end_hour = ?, scan_end_minute = ?,
            scan_interval_minutes = ?, updated_at = ?
        WHERE id = 1
        """,
        (
            payload.scan_start_hour,
            payload.scan_start_minute,
            payload.scan_end_hour,
            payload.scan_end_minute,
            payload.scan_interval_minutes,
            utcnow_iso(),
        ),
    )
    db.commit()
    return {"ok": True, "message": "Horaires de surveillance enregistrés."}


@app.post("/api/settings/password")
def api_change_password(
    payload: PasswordChangePayload,
    response: Response,
    db: DB = Depends(get_db),
    _: str = Depends(require_user),
):
    cfg = db.fetchone("SELECT admin_username, admin_password_hash FROM app_config WHERE id = 1")
    if not cfg or not verify_password(payload.current_password, cfg.get("admin_password_hash")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mot de passe actuel incorrect.",
        )
    new_user = (payload.new_username.strip() if payload.new_username and payload.new_username.strip() else cfg["admin_username"])
    db.execute(
        "UPDATE app_config SET admin_username = ?, admin_password_hash = ?, updated_at = ? WHERE id = 1",
        (new_user, hash_password(payload.new_password), utcnow_iso()),
    )
    db.commit()
    _set_auth_cookie(response, new_user)
    return {"ok": True, "message": "Mot de passe mis à jour !"}
