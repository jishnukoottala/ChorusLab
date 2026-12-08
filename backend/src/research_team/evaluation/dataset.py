"""Golden dataset: topics plus cheap deterministic expectations (T-31)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal["technical", "science", "comparison", "history", "contested", "recent", "thin_evidence"]
Difficulty = Literal["easy", "medium", "hard", "adversarial"]


class Expectation(BaseModel):
    """Sanity checks on one run's report. All are optional; unset means 'do not check'."""

    model_config = ConfigDict(extra="forbid")
    min_claims: int | None = Field(default=None, ge=0)
    max_claims: int | None = Field(default=None, ge=0)
    min_sources: int | None = Field(default=None, ge=0)
    keywords_any: list[str] = Field(default_factory=list)


class GoldenTopic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    topic: str = Field(min_length=3, max_length=500)
    category: Category
    difficulty: Difficulty
    expect: Expectation = Field(default_factory=Expectation)


class GoldenDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    topics: list[GoldenTopic] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> GoldenDataset:
        ids = [t.id for t in self.topics]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate topic ids: {duplicates}")
        return self

    def select(self, only: list[str] | None = None, limit: int | None = None) -> list[GoldenTopic]:
        topics = self.topics
        if only:
            unknown = sorted(set(only) - {t.id for t in topics})
            if unknown:
                raise ValueError(f"unknown topic ids: {unknown}")
            topics = [t for t in topics if t.id in only]
        return topics[:limit] if limit else topics


def load_dataset(path: Path) -> GoldenDataset:
    return GoldenDataset.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
