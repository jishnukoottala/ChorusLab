"""Source type, rating and page date for the report check (ADR-009 part B, T-84, FR-18 B-6).

Driven by `config/source_quality.yaml`. Code only: no model call, no network. The file's own examples are checked
every time it is loaded, so a list that does not behave as written stops the server at startup instead of rating
sources wrongly.
Unknown is never rated low: a site missing from the list is "unknown", which raises no flag.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Rating = Literal["high", "medium", "low", "unknown"]
AgeBucket = Literal["last_year", "one_to_three_years", "older_than_three_years", "undated"]
DEFAULT_FILE = Path(__file__).resolve().parents[3] / "config" / "source_quality.yaml"
OLD_AFTER_DAYS = 3 * 365
RECENT_DAYS = 365
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


class SourceQualityError(ValueError):
    """The source quality file is invalid or does not classify its own examples as written."""


class SourceType(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z_]*$")
    label: str = Field(min_length=3)
    rating: Literal["high", "medium", "low"]
    domains: list[str] = Field(min_length=1)
    examples: list[str] = Field(min_length=1)


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    types: list[SourceType] = Field(min_length=1)
    must_be_unknown: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self) -> _File:
        seen: dict[str, str] = {}
        for kind in self.types:
            for domain in kind.domains:
                if domain in seen:
                    raise ValueError(f"domain {domain!r} is listed under both {seen[domain]} and {kind.id}")
                if "/" in domain or domain != domain.strip().lower() or not domain:
                    raise ValueError(f"{kind.id}: {domain!r} is not a lower-case domain")
                seen[domain] = kind.id
        return self


@dataclass(frozen=True)
class SourceInfo:
    domain: str
    type: str  # a type id from the file, or "unknown"
    type_label: str
    rating: Rating


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host.removeprefix("www.")


class SourceQuality:
    def __init__(self, types: list[SourceType]) -> None:
        self._types = {t.id: t for t in types}
        self._by_domain = {domain: t for t in types for domain in t.domains}

    @classmethod
    def load(cls, path: Path) -> SourceQuality:
        try:
            parsed = _File.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError, ValidationError) as exc:
            raise SourceQualityError(f"{path}: {exc}") from exc
        quality = cls(parsed.types)
        for kind in parsed.types:
            for example in kind.examples:
                got = quality.classify(f"https://{example}/").type
                if got != kind.id:
                    raise SourceQualityError(f"{path}: example {example!r} classifies as {got!r}, not {kind.id!r}")
        for host in parsed.must_be_unknown:
            got = quality.classify(f"https://{host}/").type
            if got != "unknown":
                raise SourceQualityError(f"{path}: {host!r} must stay unknown but classifies as {got!r}")
        return quality

    def classify(self, url: str) -> SourceInfo:
        """The longest listed domain that is the host or a parent of it wins."""
        host = host_of(url)
        labels = host.split(".")
        for start in range(len(labels)):
            kind = self._by_domain.get(".".join(labels[start:]))
            if kind is not None:
                return SourceInfo(host, kind.id, kind.label, kind.rating)
        return SourceInfo(host, "unknown", "Unknown", "unknown")


@cache
def default_source_quality() -> SourceQuality:
    """The repository's list, loaded once (tests and the agents' default; the server loads its configured file)."""
    return SourceQuality.load(DEFAULT_FILE)


def parse_page_date(value: str | None, today: date) -> str | None:
    """An ISO date (YYYY-MM-DD) from page metadata, or None. A date after today is a metadata error: dropped."""
    if not value:
        return None
    match = _ISO_DATE.match(value.strip())
    if not match:
        return None
    try:
        day = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None
    if day > today + timedelta(days=1) or day.year < 1990:
        return None
    return day.isoformat()


def age_bucket(published: str | None, today: date) -> AgeBucket:
    if not published:
        return "undated"
    try:
        days = (today - date.fromisoformat(published)).days
    except ValueError:
        return "undated"
    if days <= RECENT_DAYS:
        return "last_year"
    return "older_than_three_years" if days > OLD_AFTER_DAYS else "one_to_three_years"
