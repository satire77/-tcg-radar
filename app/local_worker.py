from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.database import db_scope, init_db
from app.scanner import is_within_active_hours, run_scan


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env.local or .env without overriding existing env vars."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def _configure_logging(log_file: Path) -> logging.Logger:
    logger = logging.getLogger("tcg_radar.worker")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=1_500_000,
        backupCount=2,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    if sys.stdout is not None:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(fmt)
        logger.addHandler(stream_handler)

    return logger


def _paris_clock() -> str:
    return datetime.now(ZoneInfo(get_settings().timezone)).strftime("%H:%M:%S")


def _parse_worker_sites(raw_site: str | None) -> list[str]:
    raw = (raw_site or "").strip().lower()
    if not raw:
        return ["pointplus"]
    if raw in {"all", "both", "*"}:
        return ["pointplus", "distriwiz"]
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    return parts or ["pointplus"]


async def worker_loop(
    site_key: str,
    run_once: bool = False,
    respect_hours: bool = False,
    logger: logging.Logger | None = None,
) -> None:
    log = logger or logging.getLogger("tcg_radar.worker")
    init_db()
    settings = get_settings()
    sites = _parse_worker_sites(site_key)
    sites_label = ", ".join(sites)
    log.info("====================================================")
    log.info("TCG Radar — Surveillance locale (%s)", sites_label)
    log.info("Base connectee : %s", settings.db_backend_label)
    log.info("====================================================")

    if settings.is_sqlite:
        log.warning(
            "DATABASE_URL n'est pas renseigne ! Les alertes ne seront pas synchronisees avec l'iPhone."
        )

    first_run = True
    while True:
        try:
            with db_scope() as db:
                cfg = (
                    db.fetchone(
                        "SELECT scan_start_hour, scan_start_minute, scan_end_hour, scan_end_minute, scan_interval_minutes FROM app_config WHERE id = 1"
                    )
                    or {}
                )
                start_h = int(cfg.get("scan_start_hour", settings.scan_start_hour))
                start_m = int(cfg.get("scan_start_minute", settings.scan_start_minute))
                end_h = int(cfg.get("scan_end_hour", settings.scan_end_hour))
                end_m = int(cfg.get("scan_end_minute", settings.scan_end_minute))
                interval_min = int(cfg.get("scan_interval_minutes", settings.scan_interval_minutes))

            active, _ = is_within_active_hours(start_h, end_h, start_minute=start_m, end_minute=end_m)
            should_run_now = active if respect_hours else (first_run or active)
            if should_run_now:
                for sk in sites:
                    log.info("[%s] Lancement du scan (%s)...", _paris_clock(), sk)
                    res = await run_scan(
                        trigger="local",
                        force=(not respect_hours) and (first_run or run_once),
                        site_key=sk,
                        ignore_enabled=(sk == "pointplus"),
                    )
                    log.info(
                        "[%s] Resultat (%s) : %s",
                        _paris_clock(),
                        sk,
                        res.get("summary") or res.get("message") or res.get("status"),
                    )
                    if res.get("alerts_created"):
                        log.info(
                            "[%s] Alertes creees (%s) : %s (Telegram envoyes : %s)",
                            _paris_clock(),
                            sk,
                            res["alerts_created"],
                            res.get("telegram_sent", 0),
                        )
                first_run = False
            else:
                log.info(
                    "[%s] En pause hors horaires (%02dh%02d-%02dh%02d, heure de Paris).",
                    _paris_clock(),
                    start_h,
                    start_m,
                    end_h,
                    end_m,
                )

            if run_once:
                return

            log.info("[%s] Prochain scan dans %d minutes.", _paris_clock(), interval_min)
            await asyncio.sleep(max(5, interval_min) * 60)
        except KeyboardInterrupt:
            log.info("Arret demande.")
            return
        except Exception as exc:
            log.exception("[%s] Erreur temporaire : %s", _paris_clock(), exc)
            if run_once:
                sys.exit(1)
            log.info("[%s] Nouvelle tentative dans 2 minutes...", _paris_clock())
            await asyncio.sleep(120)


def main() -> None:
    base_dir = Path(__file__).resolve().parent.parent
    load_env_file(base_dir / ".env.local")
    load_env_file(base_dir / ".env")
    get_settings.cache_clear()

    parser = argparse.ArgumentParser(description="Worker TCG Radar")
    parser.add_argument(
        "--site",
        default=os.getenv("WORKER_SITE", "pointplus"),
        help="Site a surveiller (defaut: pointplus)",
    )
    parser.add_argument("--once", action="store_true", help="Effectuer un seul scan puis quitter")
    parser.add_argument(
        "--respect-hours",
        action="store_true",
        help="Respecter la plage horaire active configuree meme en mode --once",
    )
    parser.add_argument(
        "--log-file",
        default=str(base_dir / "pointplus_worker.log"),
        help="Fichier journal pour le mode silencieux",
    )
    args = parser.parse_args()

    log = _configure_logging(Path(args.log_file))
    pid_file = base_dir / "worker.pid"
    if not args.once:
        try:
            pid_file.write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass
    try:
        asyncio.run(
            worker_loop(
                site_key=args.site,
                run_once=args.once,
                respect_hours=args.respect_hours,
                logger=log,
            )
        )
    except KeyboardInterrupt:
        log.info("Arrete.")


if __name__ == "__main__":
    main()
