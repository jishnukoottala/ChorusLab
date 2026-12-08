"""Check that Langfuse tracing is set up correctly, and say what is wrong if it is not.

    uv run --project backend python scripts/check_langfuse.py                     # keys present, host reachable, keys accepted
    uv run --project backend python scripts/check_langfuse.py --send-test-trace   # also send one small trace via our own tracer

Reads the same `.env` as the app (repo root), so what it reports is what the backend will do. It sends no research
content: the optional test trace contains one harmless dummy generation.
"""

from __future__ import annotations

import argparse
import sys
import uuid

from research_team.config import Settings
from research_team.observability.tracing import LangfuseTracer


def explain(exc: Exception) -> str:
    """Turn an SDK error into the next thing to try."""
    status = getattr(exc, "status_code", None)
    text = f"{type(exc).__name__}: {exc}"
    if status in (401, 403) or "no project found" in text.lower():
        return (f"{text}\n  -> The host answered but rejected the keys. Check that LANGFUSE_PUBLIC_KEY (pk-lf-...) and "
                "LANGFUSE_SECRET_KEY (sk-lf-...) belong to the SAME project, and that LANGFUSE_HOST is the region the "
                "project lives in (EU https://cloud.langfuse.com, US https://us.cloud.langfuse.com).")
    if any(word in text.lower() for word in ("connect", "timeout", "resolve", "refused", "ssl", "proxy")):
        return (f"{text}\n  -> Could not reach the host. Check LANGFUSE_HOST for typos, your network connection, and whether "
                "a proxy or firewall blocks it.")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--send-test-trace", action="store_true", help="also send one dummy trace through our tracer")
    args = parser.parse_args()

    settings = Settings()  # same .env and environment as the backend
    print(f"host: {settings.langfuse_host}   environment label: {settings.app_env}")
    missing = [name for name, value in (("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key),
                                        ("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key)) if not value]
    if missing:
        print(f"NOT CONFIGURED: {', '.join(missing)} is empty. Tracing is off; the app still works and still stores run events.")
        print("  -> Add both keys to the repo-root .env (see docs/prep/langfuse-setup.md), then run this again.")
        return 2

    from langfuse import Langfuse

    client = Langfuse(
        public_key=settings.langfuse_public_key.get_secret_value(),  # type: ignore[union-attr]
        secret_key=settings.langfuse_secret_key.get_secret_value(),  # type: ignore[union-attr]
        host=settings.langfuse_host,
    )
    try:
        client.auth_check()
        print("OK: host reachable and keys accepted.")
    except Exception as exc:  # the SDK raises its own error types; every one needs the same treatment
        print(f"FAILED: {explain(exc)}")
        return 1
    finally:
        client.shutdown()

    if args.send_test_trace:
        tracer = LangfuseTracer(
            settings.langfuse_public_key.get_secret_value(),  # type: ignore[union-attr]
            settings.langfuse_secret_key.get_secret_value(),  # type: ignore[union-attr]
            settings.langfuse_host, settings.app_env,
        )
        session = f"check-{uuid.uuid4().hex[:8]}"
        with tracer.run_scope(session, "check"), tracer.observe("check_langfuse", as_type="chain", input={"hello": "world"}):
            with tracer.observe("check.generation", as_type="generation", model="dummy-model", input="ping") as observation:
                observation.update(output="pong", usage_details={"input": 1, "output": 1})
        tracer.flush()
        print(f"Sent a test trace. In Langfuse open Tracing > Sessions and look for session id: {session}")
        print("It can take a few seconds to appear.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
