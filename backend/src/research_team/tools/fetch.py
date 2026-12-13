"""Safe page fetching + readability extraction."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin

import httpx
import trafilatura

from research_team.core.errors import ToolError
from research_team.core.retry import retry_async
from research_team.tools.sanitize import clean_text, find_injections
from research_team.tools.url_safety import assert_public_url

ALLOWED_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
MAX_REDIRECTS = 5
MIN_USEFUL_CHARS = 200


@dataclass(frozen=True)
class FetchedPage:
    url: str  # final URL after redirects
    title: str
    text: str  # cleaned, truncated, still UNTRUSTED
    content_hash: str
    injection_flags: tuple[str, ...]
    truncated: bool
    injection_snippets: tuple[str, ...] = ()  # the text around each match, for the trace
    published: str | None = None  # the page's own date from its metadata, as trafilatura gives it (unchecked)


class PageFetcher(Protocol):
    async def fetch(self, url: str) -> FetchedPage: ...


class HttpPageFetcher:
    name = "page_fetch"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        timeout: float,
        attempts: int,
        max_bytes: int,
        max_chars: int,
    ) -> None:
        self._client = client
        self._timeout = timeout
        self._attempts = attempts
        self._max_bytes = max_bytes
        self._max_chars = max_chars

    async def fetch(self, url: str) -> FetchedPage:
        final_url, body, content_type = await retry_async(
            lambda: self._download(url),
            attempts=self._attempts,
            is_retryable=lambda exc: isinstance(exc, ToolError) and exc.retryable,
        )
        return await asyncio.to_thread(self._extract, final_url, body, content_type)

    async def _download(self, url: str) -> tuple[str, bytes, str]:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await assert_public_url(current)  # re-checked on EVERY hop (SSRF via redirect)
            try:
                async with self._client.stream(
                    "GET", current, timeout=self._timeout, follow_redirects=False
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise ToolError(self.name, "redirect without location")
                        current = urljoin(current, location)
                        continue
                    if response.status_code == 429 or response.status_code >= 500:
                        raise ToolError(self.name, f"HTTP {response.status_code}", retryable=True)
                    if response.status_code >= 400:
                        raise ToolError(self.name, f"HTTP {response.status_code}")
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if content_type and content_type not in ALLOWED_CONTENT_TYPES:
                        raise ToolError(self.name, f"unsupported content-type {content_type!r}")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self._max_bytes:
                            break  # cap memory; extract from what we have
                    return current, bytes(body), content_type
            except httpx.TransportError as exc:
                raise ToolError(self.name, f"transport error: {exc!r}", retryable=True) from exc
        raise ToolError(self.name, f"too many redirects (> {MAX_REDIRECTS})")

    def _extract(self, url: str, body: bytes, content_type: str) -> FetchedPage:
        raw = body.decode("utf-8", errors="replace")
        published: str | None = None
        if content_type == "text/plain":
            text, title = raw, url
        else:
            text = trafilatura.extract(raw, url=url, include_comments=False, include_tables=True) or ""
            metadata = trafilatura.extract_metadata(raw)
            title = (metadata.title if metadata and metadata.title else url)
            published = str(metadata.date) if metadata and metadata.date else None
        text = clean_text(text)
        if len(text) < MIN_USEFUL_CHARS:
            raise ToolError(self.name, f"no readable content extracted from {url}")
        truncated = len(text) > self._max_chars
        text = text[: self._max_chars]
        title = clean_text(title)[:300]
        # The title goes into the prompt as well, so it is screened like the body.
        matches = find_injections(text) + find_injections(title)
        return FetchedPage(
            url=url,
            title=title,
            text=text,
            content_hash=hashlib.sha256(text.encode()).hexdigest(),
            injection_flags=tuple(dict.fromkeys(m.name for m in matches)),
            truncated=truncated,
            injection_snippets=tuple(m.snippet for m in matches),
            published=published,
        )
