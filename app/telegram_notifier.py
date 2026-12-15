from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Optional

from app.http_client import AsyncHttpSession

TELEGRAM_API_BASE = "https://api.telegram.org"

EVENT_META = {
    "NEW": ("🆕", "NOUVEAU PRODUIT"),
    "RELISTED": ("🔄", "RÉAPPARITION CATALOGUE"),
    "RESTOCK": ("🔥", "RETOUR EN STOCK"),
    "PREORDER": ("⏳", "PRÉCOMMANDE"),
    "OUT_OF_STOCK": ("❌", "RUPTURE DE STOCK"),
    "REMOVED": ("🗑️", "SUPPRIMÉ DU CATALOGUE"),
}

GAME_META = {
    "pokemon": ("⚡", "Pokémon TCG"),
    "one_piece": ("🏴‍☠️", "One Piece TCG"),
}

SITE_LABELS = {
    "distriwiz": "Distriwiz",
    "pointplus": "NAP Presse",
}


@dataclass
class TelegramResult:
    ok: bool
    message: str
    chat_id: Optional[str] = None
    chat_title: Optional[str] = None


def format_alert_message(
    *,
    event_type: str,
    game: str,
    site_key: str,
    title: str,
    url: str,
    price_text: str | None = None,
    language: str | None = None,
    details: str | None = None,
    stock_status: str | None = None,
) -> str:
    ev_emoji, ev_label = EVENT_META.get(event_type, ("🔔", event_type))
    game_emoji, game_label = GAME_META.get(game, ("🃏", game))
    site_label = SITE_LABELS.get(site_key, site_key)

    effective_stock = stock_status
    if not effective_stock:
        if event_type == "RESTOCK":
            effective_stock = "in_stock"
        elif event_type in {"OUT_OF_STOCK", "REMOVED"}:
            effective_stock = "out_of_stock"
        elif event_type == "PREORDER":
            effective_stock = "preorder"

    header_suffix = ""
    if event_type in {"NEW", "RELISTED"}:
        if effective_stock == "in_stock":
            header_suffix = " — ✅ EN STOCK"
        elif effective_stock == "out_of_stock":
            header_suffix = " — ❌ HORS STOCK"
    elif event_type == "PREORDER" and effective_stock == "out_of_stock":
        header_suffix = " — ❌ HORS STOCK"

    if event_type == "REMOVED":
        stock_line = "📊 Statut : <b>🗑️ Retiré du catalogue</b>"
    elif effective_stock == "in_stock":
        stock_line = "📊 Stock : <b>✅ EN STOCK</b>"
    elif effective_stock == "out_of_stock":
        stock_line = "📊 Stock : <b>❌ HORS STOCK</b>"
    elif effective_stock == "preorder":
        stock_line = "📊 Stock : <b>⏳ PRÉCOMMANDE</b>"
    else:
        stock_line = "📊 Stock : <b>❓ À vérifier</b>"

    lang_part = f" • <b>{html.escape(language)}</b>" if language else ""
    lines = [
        f"{ev_emoji} <b>{ev_label}{header_suffix}</b>",
        f"{game_emoji} {game_label}{lang_part} — <i>{html.escape(site_label)}</i>",
        "",
        f"📦 <b>{html.escape(title)}</b>",
        stock_line,
    ]
    if price_text:
        lines.append(f"💶 Prix : <b>{html.escape(price_text)}</b>")
    if details:
        lines.append(f"ℹ️ {html.escape(details)}")
    lines.append(f'🔗 <a href="{html.escape(url, quote=True)}">Voir le produit</a>')
    return "\n".join(lines)


async def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    button_url: str | None = None,
    button_label: str = "Ouvrir la fiche produit",
) -> TelegramResult:
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not token or not cid:
        return TelegramResult(ok=False, message="Token du bot ou Chat ID manquant.")

    payload: dict = {
        "chat_id": cid,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    if button_url and button_url.startswith(("http://", "https://")):
        payload["reply_markup"] = {
            "inline_keyboard": [[{"text": button_label, "url": button_url}]]
        }

    endpoint = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    try:
        async with AsyncHttpSession(timeout_seconds=15.0) as client:
            resp = await client.post_json(endpoint, payload)
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            return TelegramResult(ok=True, message="Message Telegram envoyé avec succès !")
        desc = data.get("description") or f"Erreur HTTP {resp.status_code}"
        if "chat not found" in desc.lower():
            desc = "Chat introuvable : ouvre d'abord ton bot dans Telegram et clique sur « Démarrer » (/start)."
        elif "unauthorized" in desc.lower():
            desc = "Token Telegram invalide : vérifie la clé donnée par @BotFather."
        return TelegramResult(ok=False, message=desc)
    except Exception as exc:
        return TelegramResult(ok=False, message=f"Impossible de contacter Telegram ({exc})")


async def send_test_telegram(bot_token: str, chat_id: str) -> TelegramResult:
    text = (
        "✅ <b>TCG Radar est connecté !</b>\n\n"
        "Tes alertes instantanées pour <b>Pokémon TCG</b> et <b>One Piece TCG</b> "
        "(nouveautés, retours en stock et précommandes) arriveront directement ici."
    )
    return await send_telegram_message(bot_token, chat_id, text)


async def detect_telegram_chat_id(bot_token: str) -> TelegramResult:
    """Inspect recent bot updates to auto-fill the user's Chat ID with 1 tap."""
    token = (bot_token or "").strip()
    if not token:
        return TelegramResult(ok=False, message="Colle d'abord le token de ton bot Telegram.")

    endpoint = f"{TELEGRAM_API_BASE}/bot{token}/getUpdates"
    try:
        async with AsyncHttpSession(timeout_seconds=15.0) as client:
            resp = await client.get(endpoint, params={"limit": 20})
        data = resp.json()
        if resp.status_code != 200 or not data.get("ok"):
            desc = data.get("description") or f"Erreur HTTP {resp.status_code}"
            if "unauthorized" in desc.lower():
                desc = "Token Telegram invalide : vérifie le token donné par @BotFather."
            return TelegramResult(ok=False, message=desc)

        updates = data.get("result") or []
        for upd in reversed(updates):
            msg = upd.get("message") or upd.get("channel_post") or upd.get("edited_message")
            if not msg:
                continue
            chat = msg.get("chat") or {}
            cid = chat.get("id")
            if cid is not None:
                title = (
                    chat.get("title")
                    or " ".join(p for p in [chat.get("first_name"), chat.get("last_name")] if p).strip()
                    or chat.get("username")
                    or str(cid)
                )
                return TelegramResult(
                    ok=True,
                    message=f"Chat détecté : {title} ({cid})",
                    chat_id=str(cid),
                    chat_title=title,
                )
        return TelegramResult(
            ok=False,
            message="Aucun message reçu par ton bot. Ouvre ton bot sur Telegram, envoie « /start » puis réessaie.",
        )
    except Exception as exc:
        return TelegramResult(ok=False, message=f"Erreur lors de la détection ({exc})")
