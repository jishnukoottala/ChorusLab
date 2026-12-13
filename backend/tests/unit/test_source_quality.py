"""Source type, rating and page date (ADR-009 part B, T-84, FR-18 B-6)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from research_team.source_quality import (
    SourceQuality,
    SourceQualityError,
    age_bucket,
    default_source_quality,
    parse_page_date,
)
from tests.fakes import REPO_ROOT

TODAY = date(2026, 12, 13)


def test_the_repository_file_loads_and_checks_its_own_examples() -> None:
    quality = SourceQuality.load(REPO_ROOT / "config" / "source_quality.yaml")
    assert quality.classify("https://www.cdc.gov/flu/").type == "government"


@pytest.mark.parametrize(("url", "kind", "rating"), [
    ("https://pubmed.ncbi.nlm.nih.gov/123/", "academic", "high"),  # the longest entry beats "gov"
    ("https://www.nist.gov/x", "official_body", "high"),
    ("https://en.wikipedia.org/wiki/X", "reference", "medium"),
    ("https://www.reuters.com/a", "news", "medium"),
    ("https://someone.medium.com/post", "blog_forum", "low"),
    ("https://WWW.Reddit.com/r/x", "blog_forum", "low"),  # case and www do not matter
])
def test_classify_by_the_longest_listed_domain(url: str, kind: str, rating: str) -> None:
    info = default_source_quality().classify(url)
    assert (info.type, info.rating) == (kind, rating)


@pytest.mark.parametrize("url", ["https://example.com/a", "https://governance.io/", "https://notmedium.com/",
                                 "https://education.com/"])
def test_an_unlisted_site_is_unknown_and_never_rated_low(url: str) -> None:
    info = default_source_quality().classify(url)
    assert (info.type, info.rating) == ("unknown", "unknown")


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "q.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_an_example_that_does_not_classify_as_written_stops_the_load(tmp_path: Path) -> None:
    path = _write(tmp_path, """
version: 1
types:
  - {id: news, label: News, rating: medium, domains: [reuters.com], examples: [bbc.co.uk]}
""")
    with pytest.raises(SourceQualityError, match="bbc.co.uk"):
        SourceQuality.load(path)


def test_a_domain_listed_twice_stops_the_load(tmp_path: Path) -> None:
    path = _write(tmp_path, """
version: 1
types:
  - {id: news, label: News, rating: medium, domains: [x.com], examples: [x.com]}
  - {id: blog_forum, label: Blogs, rating: low, domains: [x.com], examples: [x.com]}
""")
    with pytest.raises(SourceQualityError, match="listed under both"):
        SourceQuality.load(path)


def test_a_host_that_must_stay_unknown_is_checked(tmp_path: Path) -> None:
    path = _write(tmp_path, """
version: 1
types:
  - {id: vendor, label: Vendors, rating: medium, domains: [com], examples: [a.com]}
must_be_unknown: [example.com]
""")
    with pytest.raises(SourceQualityError, match="must stay unknown"):
        SourceQuality.load(path)


@pytest.mark.parametrize(("raw", "expected"), [
    ("2025-03-04", "2025-03-04"),
    ("2025-03-04T10:00:00", "2025-03-04"),
    (None, None), ("", None), ("March 2025", None), ("2025-02-30", None),
    ("2027-06-01", None),  # after today: a metadata error
    ("1970-01-01", None),  # an epoch default, not a real date
])
def test_page_dates_are_checked(raw: str | None, expected: str | None) -> None:
    assert parse_page_date(raw, TODAY) == expected


@pytest.mark.parametrize(("published", "bucket"), [
    ("2026-06-01", "last_year"), ("2024-12-13", "one_to_three_years"), ("2023-01-01", "older_than_three_years"),
    (None, "undated"),
])
def test_age_buckets(published: str | None, bucket: str) -> None:
    assert age_bucket(published, TODAY) == bucket
