"""Scored architecture decision matrix.

Reads config/decision_matrix.yaml, derives criterion weights from the workload
profile, gates candidates on hard constraints, ranks the survivors and prints
Markdown tables (pasted into the ADRs, so they are reproducible, not hand-typed).

Usage:
    uv run --project backend python scripts/decision_matrix.py [--config PATH]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "decision_matrix.yaml"
SCALE_MAX = 5


@dataclass(frozen=True)
class CandidateResult:
    key: str
    label: str
    weighted_score: float  # on the 1-5 scale
    gated: bool
    gate_reasons: tuple[str, ...]
    notes: str

    @property
    def percent(self) -> float:
        return round(self.weighted_score / SCALE_MAX * 100, 1)


def derive_weights(criteria: dict[str, dict[str, Any]], profile: dict[str, int]) -> dict[str, int]:
    """Each criterion takes its weight from one workload driver (optionally inverted)."""
    weights: dict[str, int] = {}
    for name, spec in criteria.items():
        driver_value = profile[spec["driver"]]
        if not 1 <= driver_value <= SCALE_MAX:
            raise ValueError(f"Workload score {spec['driver']}={driver_value} is outside 1-5")
        weights[name] = (SCALE_MAX + 1 - driver_value) if spec.get("invert") else driver_value
    return weights


def gate(estimates: dict[str, float], constraints: dict[str, float]) -> tuple[str, ...]:
    """Return the list of violated hard constraints (empty = passes)."""
    reasons = []
    if estimates["cost_per_run_usd"] > constraints["cost_ceiling_per_run_usd"]:
        reasons.append(
            f"cost ${estimates['cost_per_run_usd']:.2f} > "
            f"${constraints['cost_ceiling_per_run_usd']:.2f}/run"
        )
    if estimates["latency_p95_sec"] > constraints["latency_p95_sec"]:
        reasons.append(
            f"P95 {estimates['latency_p95_sec']}s > {constraints['latency_p95_sec']}s"
        )
    return tuple(reasons)


def score_matrix(matrix: dict[str, Any], workload: dict[str, Any]) -> tuple[dict[str, int], list[CandidateResult]]:
    weights = derive_weights(matrix["criteria"], workload["scores"])
    total_weight = sum(weights.values())
    results = []
    for key, candidate in matrix["candidates"].items():
        missing = set(weights) - set(candidate["scores"])
        if missing:
            raise ValueError(f"Candidate {key} is missing scores for {sorted(missing)}")
        weighted = sum(weights[c] * candidate["scores"][c] for c in weights) / total_weight
        reasons = gate(candidate["estimates"], workload["constraints"])
        results.append(
            CandidateResult(
                key=key,
                label=candidate["label"],
                weighted_score=round(weighted, 2),
                gated=bool(reasons),
                gate_reasons=reasons,
                notes=candidate.get("notes", ""),
            )
        )
    # Survivors first (by score), gated candidates last.
    results.sort(key=lambda r: (r.gated, -r.weighted_score))
    return weights, results


def winner(matrix: dict[str, Any], workload: dict[str, Any]) -> str | None:
    _, results = score_matrix(matrix, workload)
    return next((r.key for r in results if not r.gated), None)


def sensitivity(matrix: dict[str, Any], workload: dict[str, Any]) -> list[tuple[str, int, str | None]]:
    """Nudge each workload score by +/-1 and report any change of winner.

    Returns (driver, delta, new_winner) for every perturbation that flips the decision.
    An empty list means the decision is robust to +/-1 mis-estimation of any driver.
    """
    baseline = winner(matrix, workload)
    flips = []
    for driver, value in workload["scores"].items():
        for delta in (-1, 1):
            nudged = min(SCALE_MAX, max(1, value + delta))
            if nudged == value:
                continue
            perturbed = {**workload, "scores": {**workload["scores"], driver: nudged}}
            new_winner = winner(matrix, perturbed)
            if new_winner != baseline:
                flips.append((driver, delta, new_winner))
    return flips


def render_markdown(matrix: dict[str, Any], workload: dict[str, Any]) -> str:
    weights, results = score_matrix(matrix, workload)
    criteria = list(weights)
    lines = [f"### {matrix['title']}", "", "**Criterion weights (derived from the workload profile)**", ""]
    lines += ["| Criterion | Driver | Weight | Rationale |", "|---|---|---|---|"]
    for name in criteria:
        spec = matrix["criteria"][name]
        driver = f"6 - {spec['driver']}" if spec.get("invert") else spec["driver"]
        lines.append(f"| {name} | {driver} | {weights[name]} | {spec['why']} |")

    lines += ["", "**Candidate scores (1-5) and weighted result**", ""]
    lines.append("| Rank | Candidate | " + " | ".join(criteria) + " | Weighted | Gate |")
    lines.append("|---|---|" + "---|" * len(criteria) + "---|---|")
    for rank, result in enumerate(results, start=1):
        scores = matrix["candidates"][result.key]["scores"]
        gate_text = "FAIL: " + "; ".join(result.gate_reasons) if result.gated else "pass"
        lines.append(
            f"| {rank} | {result.label} | "
            + " | ".join(str(scores[c]) for c in criteria)
            + f" | **{result.weighted_score:.2f}** ({result.percent}%) | {gate_text} |"
        )
    selected = next((r for r in results if not r.gated), None)
    lines += ["", f"**Selected:** {selected.label if selected else 'NONE: every candidate is gated'}", ""]
    flips = sensitivity(matrix, workload)
    if flips:
        lines.append("**Sensitivity:** the decision flips under: " + "; ".join(
            f"{d} {delta:+d} -> {w}" for d, delta, w in flips))
    else:
        lines.append("**Sensitivity:** robust: no +/-1 change to any workload score changes the winner.")
    lines.append("")
    return "\n".join(lines)


def render_profile(workload: dict[str, Any]) -> str:
    lines = ["### Workload profile", "", "| Dimension | Score (1-5) |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in workload["scores"].items()]
    lines += ["", "| Constraint | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in workload["constraints"].items()]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text())
    print(render_profile(config["workload_profile"]))
    for matrix in config["matrices"]:
        print(render_markdown(matrix, config["workload_profile"]))


if __name__ == "__main__":
    main()
