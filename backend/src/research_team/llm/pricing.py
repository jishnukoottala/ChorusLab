"""Price table loaded from config/pricing.yaml (shared with scripts/cost_model.py)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

CHARS_PER_TOKEN = 4  # conservative heuristic; padded below so reservations over-estimate
ESTIMATE_PADDING = 1.2


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, tokens_in: float, tokens_out: float) -> float:  # float: the cost model prices per-run averages
        return (tokens_in * self.input_per_mtok + tokens_out * self.output_per_mtok) / 1_000_000


@dataclass(frozen=True)
class PriceTable:
    models: dict[str, ModelPrice]
    unknown_model: ModelPrice
    tools: dict[str, float]

    @classmethod
    def load(cls, path: Path) -> PriceTable:
        raw = yaml.safe_load(path.read_text())
        return cls(
            models={name: ModelPrice(**price) for name, price in raw["models"].items()},
            unknown_model=ModelPrice(**raw["unknown_model"]),
            tools={name: float(cost) for name, cost in raw.get("tools", {}).items()},
        )

    def for_model(self, model: str) -> ModelPrice:
        return self.models.get(model, self.unknown_model)

    def cost(self, model: str, tokens_in: float, tokens_out: float) -> float:
        return self.for_model(model).cost(tokens_in, tokens_out)

    def tool_cost(self, tool: str) -> float:
        return self.tools.get(tool, 0.0)


def estimate_tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN * ESTIMATE_PADDING) + 1
