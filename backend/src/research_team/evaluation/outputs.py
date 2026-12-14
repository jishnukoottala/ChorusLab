"""Writes an evaluation's artefacts to disk (everything under eval/results/ is git-ignored)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from research_team.evaluation.records import ClaimJudgement, ControlOutcome, IntentFit, RunObservation
from research_team.evaluation.render import render_markdown
from research_team.evaluation.scorecard import Scorecard

CSV_COLUMNS = ["topic_id", "mode", "run_id", "claim_id", "claim", "quote", "cited_urls", "quote_found",
               "critic_verdict", "judge_verdict", "judge_reason", "human_label"]


def write_results(
    out: Path, card: Scorecard, observations: list[RunObservation],
    judgements: list[ClaimJudgement], controls: list[ControlOutcome], intent_fits: list[IntentFit] | None = None,
) -> None:
    fits = intent_fits or []
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "scorecard": card.model_dump(mode="json"),
        "observations": [o.model_dump(mode="json") for o in observations],
        "judgements": [j.model_dump(mode="json") for j in judgements],
        "controls": [c.model_dump(mode="json") for c in controls],
        "intent_fits": [f.model_dump(mode="json") for f in fits],
    }
    (out / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (out / "scorecard.md").write_text(render_markdown(card, observations, judgements, fits), encoding="utf-8")

    reports = out / "reports"
    reports.mkdir(exist_ok=True)
    for o in observations:
        if o.report_markdown:
            purpose = "" if o.intent == "general" else f"-{o.intent}"
            (reports / f"{o.topic_id}-{o.mode}{purpose}-{o.repetition}.md").write_text(o.report_markdown,
                                                                                       encoding="utf-8")

    judged = {(j.run_id, j.claim_id): j for j in judgements}
    with (out / "claims.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for o in observations:
            urls = {s.id: s.url for s in o.sources}
            for claim in o.claims:
                verdict = judged.get((o.run_id, claim.id))
                writer.writerow({
                    "topic_id": o.topic_id, "mode": o.mode, "run_id": o.run_id, "claim_id": claim.id,
                    "claim": claim.text, "quote": claim.quote,
                    "cited_urls": " ".join(urls.get(sid, sid) for sid in claim.citations),
                    "quote_found": claim.grounded, "critic_verdict": claim.critic_verdict or "",
                    "judge_verdict": verdict.verdict if verdict else "",
                    "judge_reason": verdict.reason if verdict else "",
                    "human_label": "",  # fill in supported / partial / unsupported to validate the judge
                })


def load_results(path: Path) -> tuple[Scorecard, list[RunObservation], list[ClaimJudgement]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return (
        Scorecard.model_validate(data["scorecard"]),
        [RunObservation.model_validate(o) for o in data["observations"]],
        [ClaimJudgement.model_validate(j) for j in data["judgements"]],
    )


def load_intent_fits(path: Path) -> list[IntentFit]:
    """Fit-to-purpose ratings (ADR-009 part C); empty for results files from before they existed."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [IntentFit.model_validate(f) for f in data.get("intent_fits", [])]
