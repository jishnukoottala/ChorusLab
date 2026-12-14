"""Command line: `python -m research_team.evaluation run|report` (run from the backend directory).

    uv run python -m research_team.evaluation run --limit 2 --max-cost 2.00
    uv run python -m research_team.evaluation report ../eval/results/<stamp>/results.json
"""

from __future__ import annotations

import argparse
import asyncio
import io
import sys
from datetime import datetime
from pathlib import Path

from research_team.agents.intent import INTENTS
from research_team.config import REPO_ROOT, Settings, get_settings
from research_team.container import ContainerOverrides, open_container
from research_team.core.budget import RunLimits
from research_team.evaluation.dataset import load_dataset
from research_team.evaluation.intent_fit import IntentJudge
from research_team.evaluation.judge import ClaimJudge
from research_team.evaluation.outputs import load_intent_fits, load_results, write_results
from research_team.evaluation.recorder import RecordingFetcher
from research_team.evaluation.render import render_markdown
from research_team.evaluation.runner import EvalOutcome, EvalRunner, run_evaluation
from research_team.evaluation.scorecard import Scorecard, Thresholds, build_scorecard
from research_team.llm.factory import build_gateway
from research_team.llm.gateway import LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.observability.tracing import NoopTracer
from research_team.persistence.migrations import upgrade_to_head
from research_team.tools.fetch import PageFetcher

DEFAULT_DATASET = REPO_ROOT / "eval" / "golden" / "topics.yaml"
MATRIX = REPO_ROOT / "config" / "decision_matrix.yaml"
RESULTS_ROOT = REPO_ROOT / "eval" / "results"
VALID_MODES = ("multi", "single")


def choose_judge_provider(configured: list[str], generator: str) -> str:
    """Prefer a vendor other than the generator's; fall back to the generator's (flagged later)."""
    others = [name for name in configured if name != generator]
    return others[0] if others else generator


async def _ping(gateway: LLMGateway, label: str) -> str:
    """One tiny call, so a bad key or an uncredited account fails now rather than mid-evaluation."""
    try:
        result = await gateway.generate(LLMRequest(
            purpose="eval.preflight", tier=ModelTier.FAST, system="Reply with the single word OK.",
            messages=(Message("user", "ping"),), max_output_tokens=16))
    except Exception as exc:
        raise SystemExit(f"Pre-flight failed for the {label}: {exc}") from exc
    return result.provider


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="research_team.evaluation", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the golden dataset and score it (spends real money)")
    run.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    run.add_argument("--modes", default="multi,single", help="comma-separated: multi, single")
    run.add_argument("--topics", default="", help="comma-separated topic ids (default: all)")
    run.add_argument("--limit", type=int, default=0, help="only the first N topics")
    run.add_argument("--reps", type=int, default=1, help="repetitions per topic and mode")
    run.add_argument("--max-cost", type=float, required=True,
                     help="HARD ceiling in USD for the whole evaluation, judge included")
    run.add_argument("--run-timeout", type=float, default=600.0, help="seconds before a run is cancelled")
    run.add_argument("--generator", default="",
                     help="run every agent on this one provider (openai, anthropic or gemini); routes keep only its "
                          "steps. Default: the configured LLM_PROVIDER_ORDER")
    run.add_argument("--judge-provider", default="",
                     help="openai or anthropic (default: a vendor other than the generator)")
    run.add_argument("--intents", default="general",
                     help=f"comma-separated report purposes (ADR-009 part C): {', '.join(INTENTS)}; each non-general "
                          "report also gets a fit-to-purpose rating")
    run.add_argument("--no-claim-judge", action="store_true",
                     help="skip the citation judge (saves its cost; citation accuracy is then not measured)")
    run.add_argument("--out", type=Path, default=None,
                     help="output directory (default: eval/results/<timestamp>)")
    run.add_argument("--strict", action="store_true", help="exit 1 if any check FAILS (inconclusive does not fail)")
    report = sub.add_parser("report", help="re-render the scorecard from a results.json")
    report.add_argument("results", type=Path)
    return parser


async def _run(
    args: argparse.Namespace, settings: Settings, out: Path
) -> tuple[EvalOutcome, Scorecard | None]:
    dataset = load_dataset(args.dataset)
    topics = dataset.select([t for t in args.topics.split(",") if t] or None, args.limit or None)
    modes = [m for m in args.modes.split(",") if m]
    if not modes or any(m not in VALID_MODES for m in modes):
        raise SystemExit(f"--modes must be a subset of {VALID_MODES}")
    intents = [i for i in args.intents.split(",") if i]
    if not intents or any(i not in INTENTS for i in intents):
        raise SystemExit(f"--intents must be a subset of {INTENTS}")

    configured = build_gateway(settings, NoopTracer()).provider_names
    if not configured:
        raise SystemExit("No model provider has an API key configured (see .env).")
    generator = args.generator or configured[0]
    if generator not in configured:
        raise SystemExit(f"Generator provider {generator!r} has no API key; configured: {configured}")
    judge_provider = args.judge_provider or choose_judge_provider(configured, generator)
    if judge_provider not in configured:
        raise SystemExit(f"Judge provider {judge_provider!r} has no API key; configured: {configured}")
    judge_gateway = build_gateway(settings.model_copy(update={"llm_provider_order": [judge_provider]}), NoopTracer())

    holder: list[RecordingFetcher] = []

    def record(inner: PageFetcher) -> PageFetcher:
        holder.append(RecordingFetcher(inner))
        return holder[0]

    outcome = EvalOutcome()
    run_settings = settings.model_copy(update={"llm_provider_order": [generator]}) if args.generator else settings
    async with open_container(run_settings, ContainerOverrides(wrap_fetcher=record)) as container:
        print(f"Pre-flight: generator ok via {await _ping(container.gateway, 'generator')}, "
              f"judge ok via {await _ping(judge_gateway, 'judge')}")
        if not container.search_configured:
            raise SystemExit("TAVILY_API_KEY is not configured: runs cannot search the web.")
        limits = RunLimits(settings.max_steps, settings.max_tokens, settings.max_cost_usd, settings.max_revisions)
        runner = EvalRunner(container, holder[0], limits=limits, run_timeout_seconds=args.run_timeout)
        judge = ClaimJudge(judge_gateway)
        intent_judge = IntentJudge(judge_gateway)
        print(f"{len(topics)} topic(s) x {modes} x {args.reps} rep(s); hard ceiling ${args.max_cost:.2f}; "
              f"judge: {judge_provider}; output: {out}")
        try:
            await run_evaluation(runner, None if args.no_claim_judge else judge, topics, modes, args.reps,
                                 args.max_cost, outcome, progress=print, intents=intents, intent_judge=intent_judge)
        except (KeyboardInterrupt, asyncio.CancelledError):
            outcome.stopped_early = "interrupted by the user"
            print("Interrupted: scoring what finished so far.")
    card = None
    if outcome.observations:
        card = build_scorecard(outcome, Thresholds.from_matrix(MATRIX), dataset_version=dataset.version,
                               repetitions=args.reps, judge_providers=sorted(judge.providers_used) or [judge_provider],
                               judge_models=sorted(judge.models_used | intent_judge.models_used))
    return outcome, card


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)  # progress stays visible when piped to a file
    args = _parser().parse_args(argv)
    if args.command == "report":
        card, observations, judgements = load_results(args.results)
        print(render_markdown(card, observations, judgements, load_intent_fits(args.results)))
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = args.out or RESULTS_ROOT / stamp
    out.mkdir(parents=True, exist_ok=True)
    settings = get_settings().model_copy(update={"database_url": f"sqlite+aiosqlite:///{out / 'eval.db'}"})
    upgrade_to_head(settings.database_url)  # before the event loop: Alembic starts its own
    outcome, new_card = asyncio.run(_run(args, settings, out))
    if new_card is None:
        print("No runs finished; nothing to score.")
        return 1
    write_results(out, new_card, outcome.observations, outcome.judgements, outcome.controls, outcome.intent_fits)
    print(render_markdown(new_card, outcome.observations, outcome.judgements, outcome.intent_fits))
    print(f"Wrote {out}/scorecard.md, results.json, claims.csv and reports/")
    return 1 if args.strict and any(c.verdict == "FAIL" for c in new_card.checks) else 0


if __name__ == "__main__":
    sys.exit(main())
