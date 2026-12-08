"""JSON-schema helpers shared by all adapters (DRY)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

_MAX_DEPTH = 32


def to_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema with every `$ref` inlined.

    Providers differ in how well they support `$defs`/`$ref`; a flat, self-contained
    schema behaves the same on all of them, which matters for failover parity.
    """
    schema = model.model_json_schema()
    defs: dict[str, Any] = schema.pop("$defs", {})

    def resolve(node: Any, depth: int = 0) -> Any:
        if depth > _MAX_DEPTH:
            raise ValueError(f"Schema for {model.__name__} is too deep or recursive")
        if isinstance(node, dict):
            if "$ref" in node:
                target = defs[node["$ref"].rsplit("/", 1)[-1]]
                siblings = {k: v for k, v in node.items() if k != "$ref"}
                return resolve({**target, **siblings}, depth + 1)
            return {key: resolve(value, depth + 1) for key, value in node.items()}
        if isinstance(node, list):
            return [resolve(item, depth + 1) for item in node]
        return node

    resolved: dict[str, Any] = resolve(schema)
    return resolved
