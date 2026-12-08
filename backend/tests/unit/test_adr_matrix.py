"""The ADR score tables must be exactly what scripts/decision_matrix.py generates from the YAML.

Keeps config/decision_matrix.yaml the single source of truth: edit the YAML, regenerate with
    uv run --project backend python scripts/decision_matrix.py
and paste the new tables into the ADR, or this test fails.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DECISIONS = REPO_ROOT / "docs" / "decisions"
# One ADR per scored matrix. Adding a matrix to the YAML without an ADR fails the test below.
ADR_FOR_MATRIX = {
    "agent_pattern": "ADR-001-agent-architecture-pattern.md",
    "orchestration_framework": "ADR-003-orchestration-framework.md",
}


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("decision_matrix", REPO_ROOT / "scripts" / "decision_matrix.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # @dataclass resolves string annotations through sys.modules
    spec.loader.exec_module(module)
    return module


SCRIPT = _load_script()
CONFIG: dict[str, Any] = yaml.safe_load((REPO_ROOT / "config" / "decision_matrix.yaml").read_text())
MATRICES: list[dict[str, Any]] = CONFIG["matrices"]


def test_every_scored_matrix_has_an_adr() -> None:
    assert {m["id"] for m in MATRICES} == set(ADR_FOR_MATRIX)


@pytest.mark.parametrize("matrix", MATRICES, ids=lambda m: m["id"])
def test_adr_tables_match_the_generated_output(matrix: dict[str, Any]) -> None:
    adr = (DECISIONS / ADR_FOR_MATRIX[matrix["id"]]).read_text()
    generated = SCRIPT.render_markdown(matrix, CONFIG["workload_profile"])
    body = generated.split("\n", 2)[2].strip()  # drop the "### title" line; the ADR has its own heading
    assert body in adr, f"{ADR_FOR_MATRIX[matrix['id']]} is out of date: regenerate and paste the tables"


def test_adr_001_contains_the_workload_profile() -> None:
    adr = (DECISIONS / ADR_FOR_MATRIX["agent_pattern"]).read_text()
    assert SCRIPT.render_profile(CONFIG["workload_profile"]).strip() in adr
