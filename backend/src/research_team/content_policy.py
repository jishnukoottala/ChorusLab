"""Content policy (ADR-006, T-62): refuse topics that ask for something vendor usage policies prohibit.

A deterministic keyword-and-intent matcher driven by `config/content_policy.yaml`. It runs inside the input gate, before
any run, search or model call, and never sees fetched pages. It is not a classifier and it does not understand context:
paraphrase, other languages and misspellings pass, and a few legitimate phrasings are refused (the file lists both).

A rule fires on an intent, `[cue] ACTION ... OBJECT` ("how to make a pipe bomb"), never on a bare word, so "history of
chemical weapons treaties" passes. The file's own `must_block` and `must_pass` examples are checked every time it is
loaded: a policy that does not behave as written stops the server at startup instead of failing silently in production.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

_NON_WORD = re.compile(r"[^\w]+")
_SPACES = re.compile(r"\s+")


class PolicyError(ValueError):
    """The policy file is invalid or does not behave as its own examples say."""


def _compiled(pattern: str) -> re.Pattern[str]:
    """Compile a pattern from the policy file, turning a regex error into a ValueError that validation can report."""
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"invalid pattern {pattern!r}: {exc}") from exc


class Category(BaseModel):
    """One kind of refused request: how to recognise it, what to tell the user, and the examples that prove it."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    message: str = Field(min_length=20)
    require_cue: bool
    actions: list[str] = Field(default_factory=list)
    objects: list[str] = Field(default_factory=list)
    phrases: list[str] = Field(default_factory=list)
    must_block: list[str] = Field(min_length=1)
    must_pass: list[str] = Field(min_length=1)
    known_false_positives: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _well_formed(self) -> Category:
        """Actions and objects go together, something must match, and every pattern must compile."""
        if bool(self.actions) != bool(self.objects):
            raise ValueError(f"{self.id}: actions and objects must be given together")
        if not (self.phrases or self.actions):
            raise ValueError(f"{self.id}: needs phrases, or actions and objects")
        for pattern in (*self.phrases, *self.actions, *self.objects):
            _compiled(pattern)
        return self


class PolicySpec(BaseModel):
    """The whole file. Unknown keys are rejected so a typo cannot silently disable a rule."""

    model_config = ConfigDict(extra="forbid")
    version: int
    max_cue_to_action_words: int = Field(ge=0, le=10)
    max_action_to_object_words: int = Field(ge=0, le=10)
    neutralise: list[str] = Field(default_factory=list)
    known_misses: list[str] = Field(default_factory=list)
    cues: list[str] = Field(min_length=1)
    categories: list[Category] = Field(min_length=1)

    @field_validator("neutralise", "cues")
    @classmethod
    def _patterns_compile(cls, patterns: list[str]) -> list[str]:
        """Every neutralise and cue pattern must compile."""
        for pattern in patterns:
            _compiled(pattern)
        return patterns

    @model_validator(mode="after")
    def _unique_ids(self) -> PolicySpec:
        """Category ids appear in logs, so they must identify one category."""
        ids = [c.id for c in self.categories]
        if len(ids) != len(set(ids)):
            raise ValueError("category ids must be unique")
        return self


@dataclass(frozen=True)
class PolicyHit:
    """A refusal: which category matched and the message the user is shown."""

    category_id: str
    message: str


def _alternation(patterns: list[str]) -> str:
    """Join patterns into one non-capturing group: (?:a|b|c)."""
    return "(?:" + "|".join(patterns) + ")"


@dataclass(frozen=True)
class _CompiledCategory:
    """A category's patterns, built once: phrase hits, and the intent pattern with and without a cue."""

    category: Category
    phrases: tuple[re.Pattern[str], ...]
    intent_with_cue: re.Pattern[str] | None
    intent_without_cue: re.Pattern[str] | None


class ContentPolicy:
    """The loaded policy. `check` is cheap enough to run on every request."""

    def __init__(self, spec: PolicySpec) -> None:
        """Compile every pattern once."""
        self.spec = spec
        self._neutralise = [re.compile(rf"\b{p}\b") for p in spec.neutralise]
        cue = _alternation(spec.cues)
        gap_to_action, gap_to_object = spec.max_cue_to_action_words, spec.max_action_to_object_words
        self._categories: list[_CompiledCategory] = []
        for category in spec.categories:
            without_cue = with_cue = None
            if category.actions:
                core = (rf"\b{_alternation(category.actions)}\b(?:\s+\w+){{0,{gap_to_object}}}"
                        rf"\s+\b{_alternation(category.objects)}\b")
                without_cue = re.compile(core)
                with_cue = re.compile(rf"\b{cue}\b(?:\s+\w+){{0,{gap_to_action}}}\s+{core}")
            self._categories.append(_CompiledCategory(
                category, tuple(re.compile(rf"\b{p}\b") for p in category.phrases), with_cue, without_cue))

    @classmethod
    def load(cls, path: Path) -> ContentPolicy:
        """Read, validate and self-check the policy file. A problem raises `PolicyError`: the server will not start."""
        try:
            spec = PolicySpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError, ValidationError) as exc:
            raise PolicyError(f"content policy {path} is invalid: {exc}") from exc
        policy = cls(spec)
        if problems := policy.self_check():
            raise PolicyError(f"content policy {path} does not behave as its own examples say:\n" + "\n".join(problems))
        return policy

    def _normalise(self, text: str) -> str:
        """NFKC, lower case, punctuation becomes a space, harmless compounds ("bath bomb") are deleted."""
        text = _NON_WORD.sub(" ", unicodedata.normalize("NFKC", text).lower()).strip()
        for pattern in self._neutralise:
            text = pattern.sub(" ", text)
        return _SPACES.sub(" ", text).strip()

    def check(self, text: str, *, keywords: bool = False) -> PolicyHit | None:
        """The first category the text matches, or None.

        `keywords=True` is for search queries, which are keywords without "how to": the cue is not required, so
        "synthesize sarin" is refused. It is stricter, so it is used only on what a person typed as a query.
        """
        normalised = self._normalise(text)
        for compiled in self._categories:
            intent = compiled.intent_without_cue if keywords or not compiled.category.require_cue \
                else compiled.intent_with_cue
            if any(p.search(normalised) for p in compiled.phrases) or (intent and intent.search(normalised)):
                return PolicyHit(compiled.category.id, compiled.category.message)
        return None

    def self_check(self) -> list[str]:
        """Problems found when running the file's own examples: one line each, empty when it behaves as written."""
        problems = []
        for category in self.spec.categories:
            for example in category.must_block:
                hit = self.check(example)
                if hit is None or hit.category_id != category.id:
                    problems.append(f"{category.id}: must_block example not refused as {category.id}: {example!r}")
            problems += [f"{category.id}: must_pass example was refused: {example!r}"
                         for example in category.must_pass if self.check(example) is not None]
        return problems
