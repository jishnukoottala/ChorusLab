"""Run ONE research job in-process and offline, so a debugger can step through it with no browser (test-only).

    cd backend && uv run python -m tests.offline_run "How do vector databases work?"
    cd backend && uv run python -m tests.offline_run "Is a hot dog a sandwich?" --mode single

The same scripted fakes as the browser tests stand in for the model, search and page fetcher: no API keys, no network,
no cost. Everything else is the real code: the service, the LangGraph graph, the gateway, budget, verification and the
database. Put a breakpoint anywhere under `src/research_team` and run this file from the debugger
(launch configuration "Backend: one offline run (step through the graph)").
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from typing import Literal

from research_team.core.budget import RunLimits
from research_team.persistence.repository import RunRepository
from research_team.service import TERMINAL, RunRequest
from tests.e2e_server import build_app


async def run_offline(topic: str, mode: Literal["multi", "single"], llm_delay: float) -> int:
    with tempfile.TemporaryDirectory() as directory:
        # build_app migrates the throwaway database, and the migration cannot run inside an event loop.
        app = await asyncio.to_thread(build_app, Path(directory) / "offline.db", llm_delay)
        async with app.router.lifespan_context(app):
            container = app.state.container
            settings = container.settings
            limits = RunLimits(settings.max_steps, settings.max_tokens, settings.max_cost_usd, settings.max_revisions)
            run = await container.service.start(RunRequest(
                topic=topic, mode=mode, require_plan_approval=False, limits=limits, owner="offline",
            ))
            print(f"run {run.id}  topic={topic!r}  mode={mode}\n")

            cursor, final = 0, run
            while final.status not in TERMINAL:
                cursor = await _print_new_events(container.repository, run.id, cursor)
                await asyncio.sleep(0.05)
                final = await container.repository.get(run.id)
            await _print_new_events(container.repository, run.id, cursor)  # whatever landed with the last state change

            print(f"\nstatus={final.status}  steps={final.steps}  tokens={final.tokens_in}/{final.tokens_out}  "
                  f"cost=${final.cost_usd:.4f}")
            if final.error:
                print(f"error: {final.error}")
            print("\n" + (final.report_markdown or "(no report)"))
            return 0 if final.status.startswith("completed") else 1


async def _print_new_events(repository: RunRepository, run_id: str, cursor: int) -> int:
    for event in await repository.events_after(run_id, cursor):
        detail = " ".join(f"{key}={value!r}" for key, value in event.payload.items())[:110]
        print(f"{event.seq:>3}  {event.type:<18} {event.agent:<11} {detail}")
        cursor = event.seq
    return cursor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("topic", nargs="?", default="How do vector databases work?")
    parser.add_argument("--mode", choices=("multi", "single"), default="multi")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds each fake model call takes (default 0)")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_offline(args.topic, args.mode, args.delay)))


if __name__ == "__main__":
    main()
