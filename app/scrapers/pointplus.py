from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Optional
from urllib.parse import urlparse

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

POINTPLUS_BASE = "https://pointplus.nap-retail.com"
POINTPLUS_LOGIN_URL = f"{POINTPLUS_BASE}/customer/account/login/"

POINTPLUS_DEFAULT_SEARCHES: list[tuple[str, str, Optional[str], int]] = [
    ("precommandes", "/conseils-et-actus/precommandes.html", None, 4),
    ("recherche-one-piece", "/catalogsearch/result/?q=one+piece", "one_piece", 6),
    ("recherche-pokemon", "/catalogsearch/result/?q=pokemon", "pokemon", 12),
    ("recherche-pokemon-booster", "/catalogsearch/result/?q=pokemon+booster", "pokemon", 5),
    ("recherche-pokemon-coffret", "/catalogsearch/result/?q=pokemon+coffret", "pokemon", 5),
    ("recherche-pokemon-tin", "/catalogsearch/result/?q=pokemon+tin", "pokemon", 4),
    ("recherche-pokemon-portfolio", "/catalogsearch/result/?q=pokemon+portfolio", "pokemon", 4),
]

_CATEGORY_HIGH_PRIORITY_KEYWORDS = (
    "pokemon",
    "one piece",
    "one-piece",
    "tcg",
    "card game",
    "trading card",
    "jeux de cartes",
    "bandai",
    "precommand",
    "pre-command",
    "preco",
    "a-paraitre",
)

_CATEGORY_INCLUDE_KEYWORDS = _CATEGORY_HIGH_PRIORITY_KEYWORDS + (
    "cartes",
    "nouveaut",
)

_CATEGORY_EXCLUDE_FRAGMENTS = (
    "/customer/",
    "/checkout/",
    "/wishlist/",
    "/contacts",
    "/contact",
    "javascript:",
    "mailto:",
    "#",
    "/catalogsearch/",
    "librairie",
    "livre",
    "manga",
    "presse",
    "papeterie",
    "coloriage",
    "peluche",
    "puzzle",
    "carte-postale",
    "cartes-postales",
    "carte-sim",
    "cartes-sim",
    "carte-cadeau",
    "cartes-cadeaux",
    "carte-telephon",
    "cartes-telephon",
    "tabac",
    "vape",
    "e-cigarette",
    "confiserie",
    "boisson",
    "fumeur",
    "briquet",
    "telephonie",
)

_OUT_OF_STOCK_HINTS = (
    "epuise",
    "rupture",
    "hors stock",
    "indisponible",
    "out of stock",
    "non disponible",
    "recevoir une alerte",
    "alerte stock",
    "etre averti",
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


def extract_pointplus_login_payload(html: str, username: str, password: str) -> tuple[str, dict[str, str]]:
    """Parse Magento 1 RWD login form and extract form_key + loginPost action URL."""
    root = parse_html(html)
    form = (
        root.find("form", predicate=lambda n: n.attr("id") == "login-form")
        or root.find("form", predicate=lambda n: "loginpost" in n.attr("action").lower())
        or root.find("form")
    )
    if not form:
        raise ScraperError("Formulaire de connexion NAP Presse introuvable.")

    action = abs_url(POINTPLUS_BASE, form.attr("action") or "/customer/account/loginPost/")
    form_key_input = form.find("input", predicate=lambda n: n.attr("name") == "form_key")
    form_key = form_key_input.attr("value") if form_key_input else ""

    payload = {
        "form_key": form_key,
        "login[username]": username,
        "login[password]": password,
        "send": "",
    }
    return action, payload


def discover_pointplus_categories(html: str) -> list[tuple[str, str, Optional[str]]]:
    """Automatically discover TCG, Pokémon, One Piece, and new/preorder categories in Magento nav."""
    root = parse_html(html)
    prioritized: list[tuple[int, tuple[str, str, Optional[str]]]] = []
    seen_urls: set[str] = set()

    nav_containers = root.find_all(
        predicate=lambda n: n.tag in {"nav", "header"}
        or n.attr("id") == "nav"
        or bool(n.classes() & {"nav-primary", "header-nav", "megamenu", "menu"})
    )
    anchors: list[Node] = []
    for container in nav_containers:
        anchors.extend(container.find_all("a", predicate=lambda n: bool(n.attr("href"))))
    if not anchors:
        anchors = root.find_all("a", predicate=lambda n: bool(n.attr("href")))

    for a in anchors:
        href = a.attr("href").strip()
        if not href:
            continue
        href_low = href.lower()
        if any(bad in href_low for bad in _CATEGORY_EXCLUDE_FRAGMENTS):
            continue

        full_url = abs_url(POINTPLUS_BASE, href)
        parsed = urlparse(full_url)
        if parsed.netloc and "pointplus.nap-retail.com" not in parsed.netloc.lower():
            continue
        if full_url in seen_urls or parsed.path in ("", "/"):
            continue

        text_norm = normalize_text(a.text(" "))
        url_norm = normalize_text(parsed.path)
        combined = f"{text_norm} {url_norm}"
        if any(bad in combined for bad in ("carte postale", "cartes postales", "carte cadeau", "cartes cadeaux", "carte sim", "cartes sim", "telephon")):
            continue
        if not any(kw in combined for kw in _CATEGORY_INCLUDE_KEYWORDS):
            continue

        seen_urls.add(full_url)
        game_hint: Optional[str] = None
        if "one piece" in combined or "one-piece" in combined:
            game_hint = "one_piece"
        elif "pokemon" in combined:
            game_hint = "pokemon"

        priority = 0 if any(kw in combined for kw in _CATEGORY_HIGH_PRIORITY_KEYWORDS) else 1
        label = clean_text(a.text(" ")) or parsed.path.strip("/").split("/")[-1]
        prioritized.append((priority, (f"cat:{label[:40]}", full_url, game_hint)))

    prioritized.sort(key=lambda pair: pair[0])
    return [entry for _, entry in prioritized[:10]]


def _extract_magento_external_id(item: Node, url: str, title: str) -> str:
    pid = item.attr("data-product-id")
    if pid:
        return pid.strip()

    price_id_el = item.find(predicate=lambda n: bool(re.search(r"(?:product|old)-price-(\d+)", n.attr("id"), re.I)))
    if price_id_el:
        m = re.search(r"(\d+)$", price_id_el.attr("id"))
        if m:
            return m.group(1)

    for el in item.find_all(predicate=lambda n: n.tag in {"button", "a"}):
        blob = f"{el.attr('onclick')} {el.attr('href')}"
        m = re.search(r"/product/(\d+)", blob)
        if m:
            return m.group(1)

    parsed_path = urlparse(url).path.strip("/")
    if parsed_path:
        return parsed_path[-140:]
    return hashlib.sha1(f"{url}|{title}".encode("utf-8")).hexdigest()[:16]


def _detect_magento_stock(item: Node, title: str, section_name: str) -> tuple[str, bool]:
    text_norm = normalize_text(item.text(" "))
    title_norm = normalize_text(title)
    section_norm = normalize_text(section_name)

    is_preorder = any(h in text_norm or h in title_norm or h in section_norm for h in _PREORDER_HINTS)

    has_oos_el = bool(item.find(predicate=lambda n: n.has_class("out-of-stock")))
    if has_oos_el or any(h in text_norm for h in _OUT_OF_STOCK_HINTS):
        return ("out_of_stock", is_preorder)

    if is_preorder:
        return ("preorder", True)

    has_cart_btn = bool(
        item.find(
            predicate=lambda n: n.has_class("btn-cart")
            or n.has_class("in-stock")
            or n.has_class("add-to-cart")
            or n.has_class("addtocart")
            or (n.tag in {"select", "input"} and "qty" in (n.attr("name") + " " + n.attr("class")).lower())
            or (n.tag in {"button", "a"} and "cart" in (n.attr("class") + " " + n.attr("onclick")).lower())
        )
        or "ajouter au panier" in text_norm
        or "en stock" in text_norm
    )
    if has_cart_btn:
        return ("in_stock", False)

    return ("unknown", False)


_VERIFY_DETAIL_KEYWORDS = ("combo", "pack", "lot", "assortiment", "par magasin", "bundle")


def verify_pointplus_product_page_stock(html: str) -> Optional[str]:
    """Verify real stock status on a Point Plus product detail page (essential for Combo/Bundle items)."""
    root = parse_html(html)
    # Match innermost product block first so related/upsell OOS items in .col-main never pollute this product
    main = (
        root.find(predicate=lambda n: n.has_class("product-essential"))
        or root.find(predicate=lambda n: n.has_class("product-shop"))
        or root.find(predicate=lambda n: n.has_class("product-view"))
        or root.find(predicate=lambda n: n.has_class("col-main"))
        or root
    )
    text_norm = normalize_text(main.text(" "))

    if (
        main.find(predicate=lambda n: n.has_class("out-of-stock"))
        or "en rupture de stock" in text_norm
        or "rupture de stock" in text_norm
        or "recevoir une alerte lorsque ce produit" in text_norm
        or re.search(r"prix\s+configure\s*:\s*0[.,]00\s*€", text_norm)
        or "0,00 € ht" in text_norm
    ):
        return "out_of_stock"

    has_cart_btn = bool(
        main.find(
            predicate=lambda n: n.has_class("btn-cart")
            or n.has_class("in-stock")
            or n.has_class("add-to-cart")
            or n.has_class("addtocart")
            or (n.tag in {"select", "input"} and "qty" in (n.attr("name") + " " + n.attr("class")).lower())
            or (n.tag in {"button", "a"} and "cart" in (n.attr("class") + " " + n.attr("onclick")).lower())
        )
        or "ajouter au panier" in text_norm
    )
    if has_cart_btn:
        if any(h in text_norm for h in _PREORDER_HINTS):
            return "preorder"
        return "in_stock"

    if any(h in text_norm for h in _OUT_OF_STOCK_HINTS):
        return "out_of_stock"

    if any(h in text_norm for h in _PREORDER_HINTS):
        return "preorder"

    # Logged-in Point Plus detail page with product-essential block but no cart button = out of stock
    if root.find(predicate=lambda n: n.has_class("product-essential") or n.has_class("product-shop")):
        return "out_of_stock"

    return None


def discover_preorder_sublinks(html: str) -> list[tuple[str, str, Optional[str]]]:
    """Extract TCG preorder sub-links from Point Plus /conseils-et-actus/precommandes.html if it acts as a hub page."""
    root = parse_html(html)
    main_area = (
        root.find(predicate=lambda n: n.has_class("col-main") or n.has_class("std") or n.tag == "main")
        or root
    )
    sublinks: list[tuple[str, str, Optional[str]]] = []
    seen: set[str] = set()

    for a in main_area.find_all("a", predicate=lambda n: bool(n.attr("href"))):
        href = a.attr("href").strip()
        href_low = href.lower()
        if not href or any(bad in href_low for bad in _CATEGORY_EXCLUDE_FRAGMENTS):
            continue
        full_url = abs_url(POINTPLUS_BASE, href)
        parsed = urlparse(full_url)
        if parsed.netloc and "pointplus.nap-retail.com" not in parsed.netloc.lower():
            continue
        if full_url in seen or parsed.path in ("", "/", "/conseils-et-actus/precommandes.html"):
            continue
        combined = f"{normalize_text(a.text(' '))} {normalize_text(a.attr('title'))} {normalize_text(parsed.path)}"
        if any(k in combined for k in ("pokemon", "one piece", "one-piece", "tcg", "cartes", "precommand", "pre-command")):
            seen.add(full_url)
            label = clean_text(a.text(" ")) or parsed.path.strip("/").split("/")[-1]
            sublinks.append((f"precommandes:{label[:30]}", full_url, None))
            if len(sublinks) >= 5:
                break

    return sublinks


def parse_pointplus_catalog_html(
    html: str,
    section_name: str,
    game_hint: Optional[str] = None,
) -> tuple[list[ScrapedProduct], Optional[str]]:
    """Parse Magento 1 RWD catalog, search, or CMS preorder widget page."""
    root = parse_html(html)
    products: list[ScrapedProduct] = []

    containers = root.find_all(
        predicate=lambda n: bool(
            n.classes()
            & {
                "products-grid",
                "products-list",
                "category-products",
                "widget-product-grid",
                "widget-new-products",
                "products-carousel",
            }
        )
    )
    items: list[Node] = []
    seen_nodes: set[int] = set()
    for cont in containers:
        for el in cont.find_all(predicate=lambda n: n.tag in {"li", "div"} and (n.has_class("item") or n.has_class("product-item"))):
            if id(el) not in seen_nodes:
                seen_nodes.add(id(el))
                items.append(el)
    if not items:
        items = root.find_all(predicate=lambda n: n.tag in {"li", "div"} and (n.has_class("item") or n.has_class("product-item")))

    for item in items:
        name_container = item.find(predicate=lambda n: n.has_class("product-name"))
        name_link = (
            name_container.find("a", predicate=lambda n: bool(n.attr("href"))) if name_container else None
        ) or item.find("a", predicate=lambda n: n.has_class("product-image") and bool(n.attr("href")))
        if not name_link:
            continue

        text_title = clean_text(name_link.text())
        attr_title = clean_text(name_link.attr("title"))
        img = item.find("img")
        alt_title = clean_text(img.attr("alt")) if img else ""
        title_candidates = [t for t in (attr_title, alt_title, text_title) if t]
        non_truncated = [t for t in title_candidates if not t.endswith(("...", "…"))]
        title = (
            max(non_truncated, key=len)
            if non_truncated
            else (max(title_candidates, key=len) if title_candidates else "")
        )
        if not title:
            continue

        classification = classify_tcg_product(
            title=title,
            brand=None,
            section=section_name,
            section_game_hint=game_hint,
        )
        if classification is None:
            continue

        url = abs_url(POINTPLUS_BASE, name_link.attr("href"))
        image_url = None
        if img:
            src = img.attr("data-src") or img.attr("src")
            if src:
                image_url = abs_url(POINTPLUS_BASE, src)

        price_el = (
            item.find(predicate=lambda n: n.has_class("special-price"))
            or item.find(predicate=lambda n: n.has_class("regular-price"))
            or item.find(predicate=lambda n: n.has_class("price-box"))
            or item.find(predicate=lambda n: n.has_class("price"))
        )
        price_text = extract_price(price_el.text(" ")) if price_el else extract_price(item.text(" "))

        stock_status, is_preorder = _detect_magento_stock(item, title, section_name)
        external_id = _extract_magento_external_id(item, url, title)

        products.append(
            ScrapedProduct(
                site_key="pointplus",
                external_id=external_id,
                title=title,
                url=url,
                game=classification.game,
                language=classification.language,
                brand=None,
                section=section_name,
                image_url=image_url,
                price_text=price_text,
                stock_status=stock_status,
                is_preorder=is_preorder,
                in_restock_section=False,
            )
        )

    next_url: Optional[str] = None
    pages_box = root.find(predicate=lambda n: n.has_class("pages")) or root
    next_link = pages_box.find(
        "a",
        predicate=lambda n: (n.has_class("next") or n.has_class("i-next")) and bool(n.attr("href")),
    )
    if next_link:
        next_url = abs_url(POINTPLUS_BASE, next_link.attr("href"))

    return products, next_url


class PointPlusScraper:
    site_key = "pointplus"

    def __init__(self, timeout_seconds: float | None = None):
        self.timeout_seconds = timeout_seconds or get_settings().http_timeout_seconds

    async def _login(self, client, username: str, password: str) -> str:
        resp_get = await client.get(POINTPLUS_LOGIN_URL)
        if resp_get.status_code >= 400:
            raise ScraperError(f"NAP Presse inaccessible (HTTP {resp_get.status_code}).")

        action, payload = extract_pointplus_login_payload(resp_get.text, username, password)
        resp_post = await client.post_form(
            action,
            data=payload,
            headers={
                "Referer": POINTPLUS_LOGIN_URL,
                "Origin": POINTPLUS_BASE,
            },
        )

        if resp_post.status_code >= 400:
            raise AuthError(f"NAP Presse a refusé la requête (HTTP {resp_post.status_code}).")

        final_url = resp_post.url.lower()
        body = resp_post.text
        body_norm = normalize_text(body)

        root_post = parse_html(body)
        err_node = root_post.find(predicate=lambda n: n.has_class("error-msg"))
        magento_err = clean_text(err_node.text(" ")) if err_node else ""

        login_required_hdr = resp_post.headers.get("login-required", "").lower() == "true"
        still_on_login = "/customer/account/login" in final_url
        has_error = (
            bool(magento_err)
            or "identifiant ou mot de passe" in body_norm
            or "invalid login" in body_norm
            or "adresse email ou mot de passe" in body_norm
        )
        if still_on_login or login_required_hdr or has_error:
            if magento_err:
                raise AuthError(f"NAP Presse : {magento_err}")
            raise AuthError("Échec de connexion à NAP Presse : vérifie ton email et ton mot de passe.")

        return body

    async def test_login(self, username: str, password: str) -> tuple[bool, str]:
        if not username or not password:
            return False, "Renseigne ton email et ton mot de passe NAP Presse."
        try:
            async with build_http_client(self.timeout_seconds) as client:
                await self._login(client, username, password)
            return True, "Connexion à NAP Presse réussie !"
        except AuthError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"Erreur de connexion NAP Presse : {exc}"

    async def scrape(self, username: str, password: str) -> list[ScrapedProduct]:
        merged: dict[str, ScrapedProduct] = {}
        async with build_http_client(self.timeout_seconds) as client:
            dashboard_html = await self._login(client, username, password)

            nav_html = dashboard_html
            try:
                home_resp = await client.get(POINTPLUS_BASE + "/")
                if home_resp.status_code == 200 and "/customer/account/login" not in home_resp.url.lower():
                    nav_html = home_resp.text
            except Exception:
                pass

            targets: list[tuple[str, str, Optional[str], int]] = [
                (name, abs_url(POINTPLUS_BASE, path), hint, max_pages)
                for name, path, hint, max_pages in POINTPLUS_DEFAULT_SEARCHES
            ]
            seen_targets = {u for _, u, _, _ in targets}
            for name, url, hint in discover_pointplus_categories(nav_html):
                if url not in seen_targets:
                    seen_targets.add(url)
                    targets.append((name, url, hint, 6))

            idx = 0
            while idx < len(targets):
                section_name, start_url, game_hint, max_pages = targets[idx]
                idx += 1
                url: Optional[str] = start_url
                visited: set[str] = set()
                for page_num in range(1, max_pages + 1):
                    if not url or url in visited:
                        break
                    visited.add(url)
                    try:
                        resp = await client.get(url)
                        if resp.status_code >= 400:
                            break
                        if "/customer/account/login" in resp.url.lower():
                            raise AuthError("Session NAP Presse expirée pendant le scan.")

                        # If scanning the main precommandes page, also follow any TCG preorder sub-links
                        if section_name == "precommandes" and page_num == 1:
                            for sub_name, sub_url, sub_hint in discover_preorder_sublinks(resp.text):
                                if sub_url not in seen_targets:
                                    seen_targets.add(sub_url)
                                    targets.append((sub_name, sub_url, sub_hint, 4))

                        items, next_url = parse_pointplus_catalog_html(
                            resp.text,
                            section_name=section_name,
                            game_hint=game_hint,
                        )
                        for item in items:
                            if item.external_id not in merged:
                                merged[item.external_id] = item
                            else:
                                cur = merged[item.external_id]
                                if cur.stock_status == "unknown" and item.stock_status != "unknown":
                                    cur.stock_status = item.stock_status
                                if item.is_preorder:
                                    cur.is_preorder = True
                                    cur.section = item.section or cur.section
                                    if cur.stock_status != "out_of_stock":
                                        cur.stock_status = "preorder"
                                if not cur.price_text and item.price_text:
                                    cur.price_text = item.price_text
                                if not cur.image_url and item.image_url:
                                    cur.image_url = item.image_url
                        url = next_url
                        if page_num < max_pages and url:
                            await asyncio.sleep(0.2)
                    except AuthError:
                        raise
                    except Exception as exc:
                        logger.warning("Point Plus page error on %s: %s", url, exc)
                        break

            # Verify real stock on product detail pages (unknown-stock items first, then Combo/Pack/Bundle)
            # (Magento 1 grids can hide stock or show bundle items as in-stock when child products are OOS)
            candidates = sorted(
                merged.values(),
                key=lambda it: 0 if it.stock_status == "unknown" else 1,
            )
            verified_count = 0
            for item in candidates:
                if verified_count >= 60:
                    break
                title_norm = normalize_text(item.title)
                needs_verify = item.stock_status == "unknown" or (
                    item.stock_status == "in_stock"
                    and any(kw in title_norm for kw in _VERIFY_DETAIL_KEYWORDS)
                )
                if not needs_verify or not item.url:
                    continue
                verified_count += 1
                try:
                    detail_resp = await client.get(item.url)
                    if detail_resp.status_code == 200 and "/customer/account/login" not in detail_resp.url.lower():
                        real_status = verify_pointplus_product_page_stock(detail_resp.text)
                        if real_status == "out_of_stock":
                            item.stock_status = "out_of_stock"
                        elif real_status == "preorder":
                            item.stock_status = "preorder"
                            item.is_preorder = True
                        elif real_status == "in_stock" and item.stock_status == "unknown":
                            item.stock_status = "in_stock"
                    await asyncio.sleep(0.15)
                except Exception as exc:
                    logger.warning("Point Plus detail verify error on %s: %s", item.url, exc)

        return list(merged.values())
