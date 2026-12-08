"""Web search port + Tavily adapter (called over plain httpx: no extra SDK)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from research_team.core.errors import ToolError
from research_team.core.retry import retry_async

TAVILY_URL = "https://api.tavily.com/search"


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str
    score: float = 0.0


class SearchProvider(Protocol):
    name: str

    async def search(
        self, query: str, max_results: int, *,
        include_domains: tuple[str, ...] = (), exclude_domains: tuple[str, ...] = (),
    ) -> list[SearchResult]: ...


class TavilySearch:
    name = "tavily_search"

    def __init__(self, api_key: str, client: httpx.AsyncClient, timeout: float, attempts: int) -> None:
        self._api_key = api_key
        self._client = client
        self._timeout = timeout
        self._attempts = attempts

    async def search(
        self, query: str, max_results: int, *,
        include_domains: tuple[str, ...] = (), exclude_domains: tuple[str, ...] = (),
    ) -> list[SearchResult]:
        body: dict[str, object] = {"query": query, "max_results": max_results, "search_depth": "basic"}
        if include_domains:
            body["include_domains"] = list(include_domains)
        if exclude_domains:
            body["exclude_domains"] = list(exclude_domains)
        return await retry_async(
            lambda: self._search_once(body),
            attempts=self._attempts,
            is_retryable=lambda exc: isinstance(exc, ToolError) and exc.retryable,
        )

    async def _search_once(self, body: dict[str, object]) -> list[SearchResult]:
        max_results = int(str(body["max_results"]))
        try:
            response = await self._client.post(
                TAVILY_URL,
                json=body,
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=self._timeout,
            )
        except httpx.TransportError as exc:  # timeouts, connection resets, DNS failures
            raise ToolError(self.name, f"transport error: {exc!r}", retryable=True) from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ToolError(self.name, f"HTTP {response.status_code}", retryable=True)
        if response.status_code == 400 and ("include_domains" in body or "exclude_domains" in body):
            # Tavily validates the site lists itself (for example an ending it does not know). Say so plainly.
            raise ToolError(self.name, f"Tavily rejected the site filter (HTTP 400): {response.text[:200]}")
        if response.status_code >= 400:
            raise ToolError(self.name, f"HTTP {response.status_code}: {response.text[:200]}")
        try:
            items = response.json().get("results", [])
        except ValueError as exc:
            raise ToolError(self.name, "invalid JSON response") from exc
        return [
            SearchResult(url=item["url"], title=item.get("title") or item["url"],
                         snippet=item.get("content", ""), score=float(item.get("score") or 0.0))
            for item in items
            if item.get("url")
        ][:max_results]
