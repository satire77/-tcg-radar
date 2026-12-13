from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, urlparse

from app.config import get_settings
from app.html_dom import Node, parse_html
from app.scrapers.base import (
    AuthError,
    ScrapedProduct,
    ScraperError,
    abs_url,
    build_http_client,
    clean_text,
    extract_price,
)
from app.tcg_filter import classify_tcg_product, normalize_text

logger = logging.getLogger(__name__)

DISTRIWIZ_BASE = "https://distriwiz.com"
DISTRIWIZ_LOGIN_URL = f"{DISTRIWIZ_BASE}/fr/login.aspx"


@dataclass(frozen=True)
class SectionSpec:
    name: str
    path: str
    max_pages: int
    game_hint: Optional[str] = None
    is_preorder_section: bool = False
    is_restock_section: bool = False


DISTRIWIZ_SECTIONS: list[SectionSpec] = [
    SectionSpec(
        name="nouveautes",
        path="/fr/cataloguegrille-selection=nouveautes",
        max_pages=5,
    ),
    SectionSpec(
        name="coming-soon",
        path="/fr/cataloguegrille-selection=coming-soon",
        max_pages=5,
        is_preorder_section=True,
    ),
    SectionSpec(
        name="retour-en-stock",
        path="/fr/cataloguegrille-selection=retour-en-stock",
        max_pages=5,
        is_restock_section=True,
    ),
    SectionSpec(
        name="famille-pokemon",
        path="/fr/cataloguegrille-famille=pokemon&id=s91tsca27n",
        max_pages=10,
        game_hint="pokemon",
    ),
    SectionSpec(
        name="cartes-a-jouer",
        path="/fr/cataloguegrille-rayon=cartes-a-jouer&id=ugy34dxaw4",
        max_pages=10,
    ),
]

_OUT_OF_STOCK_HINTS = (
    "rupture",
    "epuise",
    "hors stock",
    "indisponible",
    "out of stock",
    "non disponible",
    "temporairement indisponible",
    "stock : 0",
    "stock: 0",
    "me prevenir",
    "etre averti",
    "alerte stock",
    "reappro",
)

_PREORDER_HINTS = (
    "precommande",
    "pre-commande",
    "preorder",
    "pre-order",
    "coming soon",
    "bientot disponible",
    "sortie prevue",
    "a paraitre",
)

_IN_STOCK_HINTS = (
    "en stock",
    "disponible",
    "ajouter au panier",
    "in stock",
)


def extract_distriwiz_login_payload(html: str, username: str, password: str) -> tuple[str, dict[str, str]]:
    """Parse Mercator ASP.NET WebForms login page and build the POST payload."""
    root = parse_html(html)
    form = root.find("form", predicate=lambda n: n.attr("id") == "aspnetForm") or root.find("form")
    if not form:
        raise ScraperError("Formulaire de connexion Distriwiz introuvable.")

    action = abs_url(DISTRIWIZ_LOGIN_URL, form.attr("action") or "/fr/login.aspx")
    payload: dict[str, str] = {}

    for hidden in form.find_all("input", predicate=lambda n: n.attr("type").lower() == "hidden"):
        name = hidden.attr("name")
        if name:
            payload[name] = hidden.attr("value")

    email_input = (
        form.find("input", predicate=lambda n: n.attr("name") == "ctl00$ContentPlaceHolder1$TextBoxEmail1")
        or form.find("input", predicate=lambda n: n.attr("type").lower() == "email")
        or form.find("input", predicate=lambda n: "textboxemail" in n.attr("id").lower())
    )
    pass_input = (
        form.find("input", predicate=lambda n: n.attr("name") == "ctl00$ContentPlaceHolder1$TextBoxPassword1")
        or form.find("input", predicate=lambda n: n.attr("type").lower() == "password")
    )
    btn_input = (
        form.find("input", predicate=lambda n: n.attr("name") == "ctl00$ContentPlaceHolder1$ButtonLogin")
        or form.find("input", predicate=lambda n: "buttonlogin" in n.attr("id").lower())
    )

    email_name = (email_input.attr("name") if email_input else "") or "ctl00$ContentPlaceHolder1$TextBoxEmail1"
    pass_name = (pass_input.attr("name") if pass_input else "") or "ctl00$ContentPlaceHolder1$TextBoxPassword1"
    btn_name = (btn_input.attr("name") if btn_input else "") or "ctl00$ContentPlaceHolder1$ButtonLogin"

    payload["__EVENTTARGET"] = btn_name
    payload["__EVENTARGUMENT"] = ""
    payload[email_name] = username
    payload[pass_name] = password

    return action, payload


def _extract_id_from_card(card: Node, title: str, url: str) -> str:
    id_span = card.find(predicate=lambda n: bool(re.search(r"LabelId$", n.attr("id"), re.I)))
    if id_span:
        val = clean_text(id_span.text())
        if val:
            return val

    img = card.find("img", predicate=lambda n: bool(n.attr("src")))
    if img:
        qs = parse_qs(urlparse(img.attr("src")).query)
        s_id = (qs.get("s_id") or [None])[0]
        if s_id:
            return str(s_id).strip()

    raw = f"{url}|{title}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _detect_card_stock(card: Node, title: str, section: SectionSpec) -> tuple[str, bool]:
    card_text_norm = normalize_text(card.text(" "))
    title_norm = normalize_text(title)

    is_preorder = section.is_preorder_section or any(h in card_text_norm or h in title_norm for h in _PREORDER_HINTS)

    if any(h in card_text_norm for h in _OUT_OF_STOCK_HINTS):
        return ("out_of_stock", is_preorder)

    if is_preorder:
        return ("preorder", True)

    has_cart_action = bool(
        card.find(
            "input",
            predicate=lambda n: bool(re.search(r"number|submit|button|text", n.attr("type"), re.I))
            and bool(re.search(r"Add|Cart|Panier|Qty|Qte|Quantit|Basket|RadNumeric", n.attr("id"), re.I)),
        )
        or card.find("a", predicate=lambda n: bool(re.search(r"Add|Cart|Panier|Basket|Order|Buy", n.attr("id"), re.I)))
        or card.find("button", predicate=lambda n: bool(re.search(r"ajouter|panier|commander", n.text(), re.I)))
        or card.find(predicate=lambda n: bool(re.search(r"fa-shopping-cart|fa-cart|add-to-cart|in-stock", n.attr("class"), re.I)))
    )
    if has_cart_action or any(h in card_text_norm for h in _IN_STOCK_HINTS):
        return ("in_stock", False)

    if section.is_restock_section:
        return ("in_stock", False)

    # If the card is from a logged-in page (no "LinkButtonLogin") and has no add-to-cart action, treat as out of stock
    has_login_prompt = bool(
        card.find("a", predicate=lambda n: "linkbuttonlogin" in n.attr("id").lower())
    )
    if not has_login_prompt:
        return ("out_of_stock", False)

    return ("unknown", False)


def parse_distriwiz_catalog_html(html: str, section: SectionSpec) -> tuple[list[ScrapedProduct], Optional[str]]:
    """Parse a Distriwiz Mercator grid page and return matching TCG products + next page URL."""
    root = parse_html(html)
    products: list[ScrapedProduct] = []

    for card in root.find_all("div", predicate=lambda n: n.has_class("border-product")):
        title_link = card.find("a", predicate=lambda n: bool(re.search(r"HyperLinkDesignatio", n.attr("id"), re.I)))
        img = card.find("img", predicate=lambda n: bool(n.attr("src")))

        title = clean_text(title_link.text() if title_link else "")
        if not title and img:
            title = clean_text(img.attr("alt"))
        if not title:
            continue

        href = title_link.attr("href") if title_link else ""
        if not href or "login.aspx" in href.lower():
            url = abs_url(DISTRIWIZ_BASE, section.path)
        else:
            url = abs_url(DISTRIWIZ_BASE, href)

        external_id = _extract_id_from_card(card, title, url)

        brand_el = card.find(predicate=lambda n: bool(re.search(r"LabelBrand", n.attr("id"), re.I))) or card.find(
            predicate=lambda n: n.has_class("brand")
        )
        brand = clean_text(brand_el.text()) if brand_el else None
        effective_brand = brand or (
            "POKEMON" if external_id.upper().startswith(("POKACT", "POK")) else None
        )

        classification = classify_tcg_product(
            title=title,
            brand=effective_brand,
            section=section.name,
            section_game_hint=section.game_hint,
        )
        if classification is None:
            continue

        image_url = abs_url(DISTRIWIZ_BASE, img.attr("src")) if img and img.attr("src") else None

        price_el = card.find(
            predicate=lambda n: bool(re.search(r"Price|Prix|Tarif", n.attr("id"), re.I))
            or bool(re.search(r"\b(?:price|prix)\b", n.attr("class"), re.I))
        )
        price_text = extract_price(price_el.text(" ")) if price_el else None
        if not price_text:
            price_text = extract_price(card.text(" "))

        stock_status, is_preorder = _detect_card_stock(card, title, section)

        products.append(
            ScrapedProduct(
                site_key="distriwiz",
                external_id=external_id,
                title=title,
                url=url,
                game=classification.game,
                language=classification.language,
                brand=effective_brand,
                section=section.name,
                image_url=image_url,
                price_text=price_text,
                stock_status=stock_status,
                is_preorder=is_preorder,
                in_restock_section=section.is_restock_section,
            )
        )

    next_url: Optional[str] = None
    pag_ul = root.find("ul", predicate=lambda n: n.has_class("pagination"))
    if pag_ul:
        next_link = pag_ul.find("a", predicate=lambda n: n.has_class("next") and bool(n.attr("href")))
        if next_link:
            next_url = abs_url(DISTRIWIZ_BASE, next_link.attr("href"))

    return products, next_url


def discover_extra_distriwiz_sections(html: str, existing_paths: set[str]) -> list[SectionSpec]:
    """Auto-discover One Piece and promo/action/pack-partage pages present in the Distriwiz menu."""
    root = parse_html(html)
    extras: list[SectionSpec] = []
    seen = set(existing_paths)

    for a in root.find_all("a", predicate=lambda n: bool(n.attr("href"))):
        href = a.attr("href").strip()
        href_low = href.lower()
        if "cataloguegrille-" not in href_low or href in seen:
            continue
        link_norm = normalize_text(f"{a.text(' ')} {href}")
        if any(k in href_low or k in link_norm for k in ("one-piece", "onepiece", "one_piece", "one piece")):
            seen.add(href)
            extras.append(SectionSpec(name="one-piece", path=href, max_pages=6, game_hint="one_piece"))
        elif any(k in href_low or k in link_norm for k in ("pack-partage", "pack partage", "selection=action", "selection=promo", "actions", "promotions", "destockage")):
            seen.add(href)
            extras.append(SectionSpec(name="actions-promos", path=href, max_pages=4))
        if len(extras) >= 6:
            break
    return extras


def _merge_product(existing: ScrapedProduct, incoming: ScrapedProduct) -> ScrapedProduct:
    is_preorder = existing.is_preorder or incoming.is_preorder
    in_restock = existing.in_restock_section or incoming.in_restock_section

    status_priority = {"in_stock": 4, "preorder": 3, "out_of_stock": 2, "unknown": 1}
    stock_status = existing.stock_status
    if status_priority.get(incoming.stock_status, 0) > status_priority.get(existing.stock_status, 0):
        stock_status = incoming.stock_status
    if is_preorder and stock_status != "out_of_stock":
        stock_status = "preorder"

    url = existing.url
    if "cataloguegrille-" in url and "cataloguegrille-" not in incoming.url:
        url = incoming.url

    section_name = existing.section
    if incoming.section in {"coming-soon", "retour-en-stock", "nouveautes"}:
        section_name = incoming.section

    return ScrapedProduct(
        site_key="distriwiz",
        external_id=existing.external_id,
        title=existing.title or incoming.title,
        url=url,
        game=existing.game,
        language=existing.language or incoming.language,
        brand=existing.brand or incoming.brand,
        section=section_name,
        image_url=existing.image_url or incoming.image_url,
        price_text=existing.price_text or incoming.price_text,
        stock_status=stock_status,
        is_preorder=is_preorder,
        in_restock_section=in_restock,
    )


class DistriwizScraper:
    site_key = "distriwiz"

    def __init__(self, timeout_seconds: float | None = None):
        self.timeout_seconds = timeout_seconds or get_settings().http_timeout_seconds

    async def _login(self, client, username: str, password: str) -> str:
        resp_get = await client.get(DISTRIWIZ_LOGIN_URL)
        if resp_get.status_code >= 400:
            raise ScraperError(f"Distriwiz inaccessible (HTTP {resp_get.status_code}).")

        action, payload = extract_distriwiz_login_payload(resp_get.text, username, password)
        resp_post = await client.post_form(
            action,
            data=payload,
            headers={
                "Referer": DISTRIWIZ_LOGIN_URL,
                "Origin": DISTRIWIZ_BASE,
            },
        )

        final_url = resp_post.url.lower()
        body = resp_post.text
        body_norm = normalize_text(body)

        still_on_login = "login.aspx" in final_url and "textboxpassword1" in body.lower()
        has_logout = any(
            marker in body_norm
            for marker in ("deconnexion", "se deconnecter", "mon compte", "linkbuttonlogout", "logoff")
        )
        has_auth_error = any(
            err in body_norm
            for err in (
                "mot de passe incorrect",
                "email ou mot de passe",
                "identifiant incorrect",
                "compte introuvable",
                "connexion echouee",
                "compte non actif",
            )
        )

        if has_auth_error or (still_on_login and not has_logout):
            raise AuthError("Échec de connexion à Distriwiz : vérifie ton email et ton mot de passe.")

        check_resp = await client.get(abs_url(DISTRIWIZ_BASE, "/fr/cataloguegrille-selection=nouveautes"))
        if check_resp.status_code == 200:
            if "LinkButtonLogin" in check_resp.text and "HyperLinkDesignatio" in check_resp.text:
                root = parse_html(check_resp.text)
                first_prod = root.find("a", predicate=lambda n: bool(re.search(r"HyperLinkDesignatio", n.attr("id"), re.I)))
                if first_prod and "login.aspx" in first_prod.attr("href").lower():
                    raise AuthError(
                        "Distriwiz a refusé la connexion (session non ouverte). Vérifie tes identifiants."
                    )
            return check_resp.text

        return body

    async def test_login(self, username: str, password: str) -> tuple[bool, str]:
        if not username or not password:
            return False, "Renseigne ton email et ton mot de passe Distriwiz."
        try:
            async with build_http_client(self.timeout_seconds) as client:
                await self._login(client, username, password)
            return True, "Connexion à Distriwiz réussie !"
        except AuthError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"Erreur de connexion Distriwiz : {exc}"

    async def scrape(self, username: str, password: str) -> list[ScrapedProduct]:
        merged: dict[str, ScrapedProduct] = {}
        async with build_http_client(self.timeout_seconds) as client:
            first_html = await self._login(client, username, password)

            sections = list(DISTRIWIZ_SECTIONS)
            existing_paths = {s.path for s in sections}
            sections.extend(discover_extra_distriwiz_sections(first_html, existing_paths))

            for section in sections:
                url: Optional[str] = abs_url(DISTRIWIZ_BASE, section.path)
                visited: set[str] = set()
                for page_num in range(1, section.max_pages + 1):
                    if not url or url in visited:
                        break
                    visited.add(url)
                    try:
                        resp = await client.get(url)
                        if resp.status_code >= 400:
                            logger.warning("Distriwiz HTTP %s on %s", resp.status_code, url)
                            break
                        items, next_url = parse_distriwiz_catalog_html(resp.text, section)
                        for item in items:
                            if item.external_id in merged:
                                merged[item.external_id] = _merge_product(merged[item.external_id], item)
                            else:
                                merged[item.external_id] = item
                        url = next_url
                        if page_num < section.max_pages and url:
                            await asyncio.sleep(0.25)
                    except Exception as exc:
                        logger.warning("Distriwiz page error on %s: %s", url, exc)
                        break

        return list(merged.values())
