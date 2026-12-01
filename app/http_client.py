from __future__ import annotations

import asyncio
import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


@dataclass
class HttpResponse:
    status_code: int
    url: str
    text: str
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.text)


class AsyncHttpSession:
    """Cookie-aware async HTTP session using Python stdlib urllib + CookieJar."""

    def __init__(self, timeout_seconds: float = 25.0):
        self.timeout_seconds = timeout_seconds
        self.cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookie_jar))
        self.default_headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
        }

    async def __aenter__(self) -> AsyncHttpSession:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    def _sync_request(
        self,
        method: str,
        url: str,
        *,
        data: Optional[bytes] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> HttpResponse:
        merged_headers = dict(self.default_headers)
        if headers:
            merged_headers.update(headers)
        req = urllib.request.Request(url, data=data, headers=merged_headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                text = raw.decode(charset, errors="replace")
                return HttpResponse(
                    status_code=resp.status,
                    url=resp.geturl(),
                    text=text,
                    headers={k.lower(): v for k, v in resp.headers.items()},
                )
        except urllib.error.HTTPError as err:
            raw = err.read() if err.fp else b""
            text = raw.decode("utf-8", errors="replace")
            return HttpResponse(
                status_code=err.code,
                url=err.geturl() or url,
                text=text,
                headers={k.lower(): v for k, v in err.headers.items()} if err.headers else {},
            )

    async def get(
        self,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> HttpResponse:
        if params:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urllib.parse.urlencode(params)}"
        return await asyncio.to_thread(self._sync_request, "GET", url, headers=headers)

    async def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: Optional[dict[str, str]] = None,
    ) -> HttpResponse:
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req_headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if headers:
            req_headers.update(headers)
        return await asyncio.to_thread(self._sync_request, "POST", url, data=encoded, headers=req_headers)

    async def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: Optional[dict[str, str]] = None,
    ) -> HttpResponse:
        encoded = json.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        return await asyncio.to_thread(self._sync_request, "POST", url, data=encoded, headers=req_headers)
