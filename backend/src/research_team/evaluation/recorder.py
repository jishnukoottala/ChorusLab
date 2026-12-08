"""Records the text of every page a run fetches, so the judge can read what the agents read.

Wraps the real fetcher through `ContainerOverrides.wrap_fetcher`: production code is unchanged
and the recorded text is exactly what the agents saw. Runs are sequential, so one buffer suffices.
"""

from __future__ import annotations

from research_team.agents.deps import source_id_for
from research_team.tools.fetch import FetchedPage, PageFetcher


class RecordingFetcher:
    def __init__(self, inner: PageFetcher) -> None:
        self._inner = inner
        self._pages: dict[str, str] = {}

    async def fetch(self, url: str) -> FetchedPage:
        page = await self._inner.fetch(url)
        self._pages[source_id_for(page.url)] = page.text
        return page

    def take(self) -> dict[str, str]:
        """Return the pages recorded since the last call (source id -> text) and reset."""
        pages, self._pages = self._pages, {}
        return pages
