from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin

from app.http_client import AsyncHttpSession


class ScraperError(Exception):
    """Base error for wholesaler scraping."""


class AuthError(ScraperError):
    """Raised when login to a wholesaler site fails."""


@dataclass
class ScrapedProduct:
    site_key: str
    external_id: str
    title: str
    url: str
    game: str  # "pokemon" or "one_piece"
    language: Optional[str] = None
    brand: Optional[str] = None
    section: Optional[str] = None
    image_url: Optional[str] = None
    price_text: Optional[str] = None
    stock_status: str = "unknown"  # in_stock, out_of_stock, preorder, unknown
    is_preorder: bool = False
    in_restock_section: bool = False


PRICE_REGEX = re.compile(r"(?:\d[\d\s\u00a0]*[.,]\d{2}\s*€|€\s*\d[\d\s\u00a0]*[.,]\d{2})")


def extract_price(text: str | None) -> Optional[str]:
    if not text:
        return None
    m = PRICE_REGEX.search(text)
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(0)).strip()


def clean_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def abs_url(base_url: str, href: str | None) -> str:
    if not href:
        return base_url
    return urljoin(base_url, href.strip())


def build_http_client(timeout_seconds: float = 25.0) -> AsyncHttpSession:
    return AsyncHttpSession(timeout_seconds=timeout_seconds)
