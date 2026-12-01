from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.database import DB, db_scope, utcnow_iso
from app.scrapers.base import AuthError, ScrapedProduct
from app.scrapers.distriwiz import DistriwizScraper
from app.scrapers.pointplus import PointPlusScraper
from app.security import decrypt_secret
from app.telegram_notifier import format_alert_message, send_telegram_message

logger = logging.getLogger(__name__)

_SCAN_LOCK = asyncio.Lock()


def get_scraper(site_key: str):
    if site_key == "distriwiz":
        return DistriwizScraper()
    if site_key == "pointplus":
        return PointPlusScraper()
    raise ValueError(f"Site inconnu : {site_key}")


def is_within_active_hours(
    start_hour: int,
    end_hour: int,
    tz_name: str | None = None,
    now_dt: datetime | None = None,
) -> tuple[bool, datetime]:
    tz = ZoneInfo(tz_name or get_settings().timezone)
    local_now = now_dt.astimezone(tz) if now_dt else datetime.now(tz)
    hour = local_now.hour
    if start_hour <= end_hour:
        active = start_hour <= hour < end_hour
    else:
        active = hour >= start_hour or hour < end_hour
    return active, local_now


@dataclass
class SiteDiffResult:
    products_scanned: int
    created_alerts: list[dict[str, Any]]
    is_baseline_run: bool


def sync_scraped_products(
    db: DB,
    site: dict[str, Any],
    scraped_items: list[ScrapedProduct],
) -> SiteDiffResult:
    """Compare scraped products against DB state and create NEW / RESTOCK / PREORDER alerts."""
    now = utcnow_iso()
    site_key = site["site_key"]
    existing_rows = db.fetchall("SELECT * FROM products WHERE site_key = ?", (site_key,))
    by_ext_id = {row["external_id"]: row for row in existing_rows}

    is_baseline_run = not bool(site["baseline_completed"])
    alerts: list[dict[str, Any]] = []

    for item in scraped_items:
        existing = by_ext_id.get(item.external_id)
        if existing is None:
            product_id = db.execute_returning_id(
                """
                INSERT INTO products (
                    site_key, external_id, game, language, title, brand, section,
                    url, image_url, price_text, stock_status, is_preorder,
                    in_restock_section, first_seen_at, last_seen_at, last_restock_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    site_key,
                    item.external_id,
                    item.game,
                    item.language,
                    item.title,
                    item.brand,
                    item.section,
                    item.url,
                    item.image_url,
                    item.price_text,
                    item.stock_status,
                    item.is_preorder,
                    item.in_restock_section,
                    now,
                    now,
                    now if (item.in_restock_section or item.stock_status == "in_stock") else None,
                    now,
                ),
            )
            by_ext_id[item.external_id] = {
                "id": product_id,
                "external_id": item.external_id,
                "stock_status": item.stock_status,
                "is_preorder": item.is_preorder,
                "in_restock_section": item.in_restock_section,
            }

            if not is_baseline_run:
                if item.is_preorder or item.stock_status == "preorder":
                    event_type = "PREORDER"
                    details = "Nouvelle précommande détectée"
                elif item.in_restock_section:
                    event_type = "RESTOCK"
                    details = "Apparu dans la section Retour en stock"
                else:
                    event_type = "NEW"
                    details = "Nouveau produit détecté"

                alert_id = db.execute_returning_id(
                    """
                    INSERT INTO alert_events (
                        site_key, product_id, event_type, game, language, title,
                        price_text, url, image_url, details, telegram_sent, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    (
                        site_key,
                        product_id,
                        event_type,
                        item.game,
                        item.language,
                        item.title,
                        item.price_text,
                        item.url,
                        item.image_url,
                        details,
                        False,
                        now,
                    ),
                )
                alerts.append(
                    {
                        "id": alert_id,
                        "site_key": site_key,
                        "event_type": event_type,
                        "game": item.game,
                        "language": item.language,
                        "title": item.title,
                        "price_text": item.price_text,
                        "url": item.url,
                        "details": details,
                    }
                )
        else:
            if bool(existing.get("hidden")):
                continue

            prev_stock = existing["stock_status"]
            prev_preorder = bool(existing["is_preorder"])
            prev_restock_section = bool(existing["in_restock_section"])

            new_title = item.title or existing["title"]
            new_url = item.url or existing["url"]
            new_lang = item.language or existing.get("language")
            new_brand = item.brand or existing.get("brand")
            new_section = item.section or existing.get("section")
            new_image = item.image_url or existing.get("image_url")
            new_price = item.price_text or existing.get("price_text")
            new_stock = item.stock_status if item.stock_status != "unknown" else prev_stock

            became_in_stock = prev_stock == "out_of_stock" and item.stock_status == "in_stock"
            entered_restock_section = (not prev_restock_section) and item.in_restock_section
            became_preorder = (not prev_preorder) and (item.is_preorder or item.stock_status == "preorder")
            became_out_of_stock = prev_stock in {"in_stock", "preorder"} and item.stock_status == "out_of_stock"

            restock_at = now if (became_in_stock or entered_restock_section) else existing.get("last_restock_at")

            db.execute(
                """
                UPDATE products
                SET title = ?, url = ?, game = ?, language = ?, brand = ?, section = ?,
                    image_url = ?, price_text = ?, stock_status = ?, is_preorder = ?,
                    in_restock_section = ?, last_seen_at = ?, last_restock_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_title,
                    new_url,
                    item.game,
                    new_lang,
                    new_brand,
                    new_section,
                    new_image,
                    new_price,
                    new_stock,
                    item.is_preorder,
                    item.in_restock_section,
                    now,
                    restock_at,
                    now,
                    existing["id"],
                ),
            )

            if not is_baseline_run:
                event_type = None
                details = None
                if became_in_stock or entered_restock_section:
                    event_type = "RESTOCK"
                    details = (
                        "Repassé en stock"
                        if became_in_stock
                        else "Ajouté à la section Retour en stock"
                    )
                elif became_out_of_stock:
                    event_type = "OUT_OF_STOCK"
                    details = "Passé en rupture de stock"
                elif became_preorder:
                    event_type = "PREORDER"
                    details = "Disponible en précommande"

                if event_type:
                    alert_id = db.execute_returning_id(
                        """
                        INSERT INTO alert_events (
                            site_key, product_id, event_type, game, language, title,
                            price_text, url, image_url, details, telegram_sent, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        RETURNING id
                        """,
                        (
                            site_key,
                            existing["id"],
                            event_type,
                            item.game,
                            new_lang,
                            new_title,
                            new_price,
                            new_url,
                            new_image,
                            details,
                            False,
                            now,
                        ),
                    )
                    alerts.append(
                        {
                            "id": alert_id,
                            "site_key": site_key,
                            "event_type": event_type,
                            "game": item.game,
                            "language": new_lang,
                            "title": new_title,
                            "price_text": new_price,
                            "url": new_url,
                            "details": details,
                        }
                    )

    last_msg = (
        f"Initialisation réussie ({len(scraped_items)} produits TCG en veille)"
        if is_baseline_run
        else f"OK — {len(scraped_items)} produits analysés, {len(alerts)} alerte(s)"
    )

    db.execute(
        """
        UPDATE site_accounts
        SET baseline_completed = ?, last_scan_at = ?, last_status = ?,
            last_message = ?, last_products_count = ?, updated_at = ?
        WHERE id = ?
        """,
        (True, now, "ok", last_msg, len(scraped_items), now, site["id"]),
    )

    return SiteDiffResult(
        products_scanned=len(scraped_items),
        created_alerts=alerts,
        is_baseline_run=is_baseline_run,
    )


async def run_scan(
    trigger: str = "manual",
    force: bool = False,
    site_key: Optional[str] = None,
    ignore_enabled: bool = False,
) -> dict:
    """Execute a full scan across configured sites with schedule guard and Telegram alerts."""
    if _SCAN_LOCK.locked():
        return {
            "status": "skipped",
            "reason": "scan_already_running",
            "message": "Un scan est déjà en cours.",
        }

    async with _SCAN_LOCK:
        with db_scope() as db:
            cfg = db.fetchone("SELECT * FROM app_config WHERE id = 1") or {}
            start_hour = int(cfg.get("scan_start_hour", get_settings().scan_start_hour))
            end_hour = int(cfg.get("scan_end_hour", get_settings().scan_end_hour))
            active, local_now = is_within_active_hours(start_hour, end_hour)

            if not force and not active:
                summary = f"Hors plage horaire ({start_hour}h–{end_hour}h, heure Paris : {local_now.strftime('%H:%M')})"
                now = utcnow_iso()
                db.execute(
                    """
                    INSERT INTO scan_runs (trigger, status, started_at, finished_at, products_scanned, alerts_created, summary)
                    VALUES (?, ?, ?, ?, 0, 0, ?)
                    """,
                    (trigger, "skipped", now, now, summary),
                )
                return {
                    "status": "skipped",
                    "reason": "outside_active_hours",
                    "paris_time": local_now.strftime("%H:%M"),
                    "window": f"{start_hour:02d}h-{end_hour:02d}h",
                    "message": summary,
                }

            tg_enabled = bool(cfg.get("telegram_enabled", True))
            tg_token = decrypt_secret(cfg.get("telegram_bot_token_enc"))
            tg_chat_id = (cfg.get("telegram_chat_id") or "").strip()

            if site_key and ignore_enabled:
                site_rows = db.fetchall(
                    "SELECT * FROM site_accounts WHERE site_key = ? ORDER BY id ASC",
                    (site_key,),
                )
            elif site_key:
                site_rows = db.fetchall(
                    "SELECT * FROM site_accounts WHERE enabled = ? AND site_key = ? ORDER BY id ASC",
                    (True, site_key),
                )
            else:
                site_rows = db.fetchall(
                    "SELECT * FROM site_accounts WHERE enabled = ? ORDER BY id ASC",
                    (True,),
                )

            sites_snapshot = [
                {
                    "id": s["id"],
                    "site_key": s["site_key"],
                    "display_name": s["display_name"],
                    "username": s.get("username"),
                    "password": decrypt_secret(s.get("password_enc")),
                }
                for s in site_rows
            ]

            run_id = db.execute_returning_id(
                """
                INSERT INTO scan_runs (trigger, status, started_at, products_scanned, alerts_created)
                VALUES (?, ?, ?, 0, 0)
                RETURNING id
                """,
                (trigger, "running", utcnow_iso()),
            )

        total_products = 0
        total_alerts = 0
        site_summaries: list[str] = []
        pending_telegram_alerts: list[tuple[int, str, str]] = []
        baseline_notices: list[str] = []

        for s_info in sites_snapshot:
            sk = s_info["site_key"]
            if not s_info["username"] or not s_info["password"]:
                with db_scope() as db:
                    db.execute(
                        "UPDATE site_accounts SET last_status = ?, last_message = ?, updated_at = ? WHERE id = ?",
                        ("not_configured", "Identifiants non renseignés", utcnow_iso(), s_info["id"]),
                    )
                site_summaries.append(f"{s_info['display_name']}: non configuré")
                continue

            scraper = get_scraper(sk)
            try:
                items = await scraper.scrape(s_info["username"], s_info["password"])
                with db_scope() as db:
                    s_row = db.fetchone("SELECT * FROM site_accounts WHERE id = ?", (s_info["id"],))
                    diff = sync_scraped_products(db, s_row, items)
                    total_products += diff.products_scanned
                    total_alerts += len(diff.created_alerts)
                    if diff.is_baseline_run:
                        site_summaries.append(
                            f"{s_info['display_name']}: initialisé ({diff.products_scanned} produits)"
                        )
                        baseline_notices.append(
                            f"✅ <b>{s_info['display_name']} initialisé</b> : {diff.products_scanned} produits Pokémon &amp; One Piece TCG mis sous surveillance.\n"
                            "Les prochaines nouveautés, précommandes et retours en stock déclencheront une alerte instantanée !"
                        )
                    else:
                        site_summaries.append(
                            f"{s_info['display_name']}: {diff.products_scanned} produits, {len(diff.created_alerts)} alerte(s)"
                        )
                        for alert in diff.created_alerts:
                            msg = format_alert_message(
                                event_type=alert["event_type"],
                                game=alert["game"],
                                site_key=alert["site_key"],
                                title=alert["title"],
                                url=alert["url"],
                                price_text=alert.get("price_text"),
                                language=alert.get("language"),
                                details=alert.get("details"),
                            )
                            pending_telegram_alerts.append((alert["id"], msg, alert["url"]))
            except AuthError as exc:
                logger.warning("Auth error on %s: %s", sk, exc)
                now = utcnow_iso()
                with db_scope() as db:
                    db.execute(
                        "UPDATE site_accounts SET last_scan_at = ?, last_status = ?, last_message = ?, updated_at = ? WHERE id = ?",
                        (now, "auth_error", str(exc), now, s_info["id"]),
                    )
                site_summaries.append(f"{s_info['display_name']}: erreur identifiants")
            except Exception as exc:
                logger.exception("Scan error on %s", sk)
                now = utcnow_iso()
                with db_scope() as db:
                    db.execute(
                        "UPDATE site_accounts SET last_scan_at = ?, last_status = ?, last_message = ?, updated_at = ? WHERE id = ?",
                        (now, "error", f"Erreur scan : {exc}", now, s_info["id"]),
                    )
                site_summaries.append(f"{s_info['display_name']}: erreur ({exc})")

        sent_count = 0
        if tg_enabled and tg_token and tg_chat_id:
            for notice in baseline_notices:
                await send_telegram_message(tg_token, tg_chat_id, notice)

            for idx, (alert_id, msg_text, prod_url) in enumerate(pending_telegram_alerts):
                res = await send_telegram_message(tg_token, tg_chat_id, msg_text, button_url=prod_url)
                with db_scope() as db:
                    db.execute(
                        "UPDATE alert_events SET telegram_sent = ?, telegram_error = ? WHERE id = ?",
                        (res.ok, None if res.ok else res.message, alert_id),
                    )
                if res.ok:
                    sent_count += 1
                if idx < len(pending_telegram_alerts) - 1:
                    await asyncio.sleep(0.35)

        summary_text = " | ".join(site_summaries) if site_summaries else "Aucun site actif configuré"
        with db_scope() as db:
            db.execute(
                """
                UPDATE scan_runs
                SET status = ?, finished_at = ?, products_scanned = ?, alerts_created = ?, summary = ?
                WHERE id = ?
                """,
                ("completed", utcnow_iso(), total_products, total_alerts, summary_text, run_id),
            )

        return {
            "status": "completed",
            "products_scanned": total_products,
            "alerts_created": total_alerts,
            "telegram_sent": sent_count,
            "summary": summary_text,
        }
