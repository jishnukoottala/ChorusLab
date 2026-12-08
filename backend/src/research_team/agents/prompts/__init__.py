"""Prompt loading. Prompts are versioned files; their content hash is traced with each call."""

from __future__ import annotations

import hashlib
from functools import cache
from importlib import resources

_PACKAGE = "research_team.agents.prompts"


# Shared snippets, spliced in wherever a prompt names them. Each is the single definition of its rule (DRY).
_SNIPPETS = {"UNTRUSTED_DATA_RULES": "_untrusted_data_rules", "USER_INPUT_RULES": "_user_input_rules"}


@cache
def _raw(name: str) -> str:
    return resources.files(_PACKAGE).joinpath(f"{name}.md").read_text(encoding="utf-8")


def load_prompt(name: str, **variables: object) -> str:
    """Render a prompt: shared snippets first, then {{VARIABLES}}. Unknown placeholders fail fast."""
    text = _raw(name)
    for placeholder, snippet in _SNIPPETS.items():
        text = text.replace("{{" + placeholder + "}}", _raw(snippet).strip())
    for key, value in variables.items():
        text = text.replace("{{" + key + "}}", str(value))
    if "{{" in text:
        raise ValueError(f"Unrendered placeholder in prompt {name!r}")
    return text.strip()


def prompt_version(name: str) -> str:
    """Short content hash: lets Langfuse/eval results be tied to an exact prompt revision."""
    return hashlib.sha256(_raw(name).encode()).hexdigest()[:8]

