"""Tracing port with Langfuse and no-op implementations (NFR-09).

Application code depends on `Tracer`, not on Langfuse, so moving to LangSmith or raw
OpenTelemetry is a new adapter, not a refactor. Langfuse v5 is itself OTel-based.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, Literal, Protocol

logger = logging.getLogger(__name__)

ObservationType = Literal["span", "generation", "agent", "tool", "chain", "evaluator", "guardrail"]


class Observation(Protocol):
    def update(self, **kwargs: Any) -> Any: ...


class Tracer(Protocol):
    def observe(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any = None,
        model: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AbstractContextManager[Observation]: ...

    def run_scope(
        self, run_id: str, mode: str, *, user_id: str | None = None, intent: str | None = None
    ) -> AbstractContextManager[Any]: ...

    def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None: ...

    def flush(self) -> None: ...


class _NoopObservation:
    def update(self, **kwargs: Any) -> None:
        return None


class NoopTracer:
    @contextmanager
    def observe(self, name: str, **_: Any) -> Iterator[Observation]:
        yield _NoopObservation()

    def run_scope(
        self, run_id: str, mode: str, *, user_id: str | None = None, intent: str | None = None
    ) -> AbstractContextManager[Any]:
        return nullcontext()

    def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None:
        return None

    def flush(self) -> None:
        return None


class LangfuseTracer:
    def __init__(self, public_key: str, secret_key: str, host: str, environment: str) -> None:
        from langfuse import Langfuse  # imported lazily: optional at runtime

        self._client = Langfuse(
            public_key=public_key, secret_key=secret_key, host=host, environment=environment
        )

    def observe(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any = None,
        model: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AbstractContextManager[Observation]:
        kwargs: dict[str, Any] = {"name": name, "as_type": as_type, "input": input, "metadata": metadata}
        if model is not None:
            kwargs["model"] = model
        return self._client.start_as_current_observation(**kwargs)

    def run_scope(
        self, run_id: str, mode: str, *, user_id: str | None = None, intent: str | None = None
    ) -> AbstractContextManager[Any]:
        from langfuse import propagate_attributes

        # session_id groups every trace of a run (incl. resumes) in the Langfuse UI. user_id is the stable GitHub id
        # ("gh:<number>"), never an email or a login, so traces can be filtered by person (T-125).
        tags = [f"mode:{mode}"] + ([f"intent:{intent}"] if intent else [])
        return propagate_attributes(
            session_id=run_id, user_id=user_id, trace_name="research-run", tags=tags,
            metadata={"run_id": run_id, "mode": mode, **({"intent": intent} if intent else {})},
        )

    def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None:
        self._client.create_score(name=name, value=value, session_id=run_id, comment=comment)

    def flush(self) -> None:
        self._client.flush()


def build_tracer(
    public_key: str | None, secret_key: str | None, host: str, environment: str
) -> Tracer:
    if not (public_key and secret_key):
        logger.info("Langfuse keys not set: tracing export disabled (run events still persisted)")
        return NoopTracer()
    return LangfuseTracer(public_key, secret_key, host, environment)
