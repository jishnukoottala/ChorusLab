"""Architecture fitness functions: keep the layering honest (NFR-14)."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "research_team"
VENDOR_SDKS = {"openai", "anthropic", "google.generativeai", "google.genai"}
ADAPTERS = SRC / "llm" / "adapters"
# ADR-003: the orchestration framework is confined to the graph and the code that wires/drives it.
ORCHESTRATION_PACKAGES = {"langgraph", "langchain", "langchain_core"}
ORCHESTRATION_ALLOWED = {SRC / "graph", SRC / "container.py", SRC / "service.py"}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def test_vendor_sdks_are_imported_only_inside_adapters() -> None:
    offenders = []
    for path in SRC.rglob("*.py"):
        if ADAPTERS in path.parents:
            continue
        for module in imported_modules(path):
            if module.split(".")[0] in {sdk.split(".")[0] for sdk in VENDOR_SDKS} and \
                    any(module == sdk or module.startswith(sdk + ".") for sdk in VENDOR_SDKS):
                offenders.append(f"{path.relative_to(SRC)} imports {module}")
    assert offenders == [], "Talk to models via LLMGateway only:\n" + "\n".join(offenders)


def test_agents_never_import_adapters_directly() -> None:
    agents = SRC / "agents"
    offenders = [
        str(path.relative_to(SRC))
        for path in agents.rglob("*.py")
        if any(m.startswith("research_team.llm.adapters") for m in imported_modules(path))
    ]
    assert offenders == []


def test_orchestration_framework_is_confined_to_graph_container_and_service() -> None:
    """Agents, tools, LLM gateway and core stay plain Python, so the framework can be swapped (ADR-003)."""
    offenders = []
    for path in SRC.rglob("*.py"):
        if any(path == allowed or allowed in path.parents for allowed in ORCHESTRATION_ALLOWED):
            continue
        offenders += [
            f"{path.relative_to(SRC)} imports {module}"
            for module in imported_modules(path)
            if module.split(".")[0] in ORCHESTRATION_PACKAGES
        ]
    assert offenders == [], "Keep the orchestration framework behind graph/ (ADR-003):\n" + "\n".join(offenders)
