# Evaluation

How we measure whether the research team is any good, and whether the multi-agent design earns its
cost over a single agent. Code: `backend/src/research_team/evaluation/`. Data: `eval/golden/`.
Tests: `backend/tests/unit/test_eval_metrics.py`, `backend/tests/integration/test_eval_harness.py`.

## 1. What is measured

Every metric is computed per **mode** (`multi` = the product, `single` = the baseline).

| Metric | Definition | Threshold (from `config/decision_matrix.yaml`) |
|---|---|---|
| **Citation accuracy** (NFR-11) | Share of claims an **independent judge** labels `supported` after reading the full text of the cited sources. Strict. A lenient figure (`supported` or `partial`) is also reported. | at least 0.85 |
| **Failure rate** (NFR-12) | Runs that produced no report, divided by runs. A run stopped by a budget limit that still has a partial report is *not* a failure, but shows in the status counts. | at most 5% |
| **Latency** (NFR-10) | Wall-clock seconds from start to a terminal status. P50, P95, max. | P95 at most 240 s |
| **Cost per run** | USD from the gateway's own accounting. Mean, P95, max, total. | P95 at most $0.50 |
| Tokens, steps, revisions per run | Means. Revisions show how often the critic loop fires. | none |
| **Quote grounding** | Share of claims whose verbatim quote is found in a cited source (deterministic, no model). | none (diagnostic) |
| Critic's own verdict | Share the system's critic called `supported`. **Not an accuracy metric** (ADR-005: it grades its own work), and not comparable across modes (single mode has no critic). Shown for diagnosis only. | none |
| Topic expectations | Per-topic sanity checks: minimum or maximum claims, minimum cited sources, an off-topic keyword check. | none (diagnostic) |
| Failovers, tool failures | Counts. Fetch failures such as HTTP 403 are normal web noise and tolerated. | none |

### Why a separate judge

The critic reads only a window around each quote and grades its own team's work, so its verdicts
cannot measure accuracy. The judge (`evaluation/judge.py`) never sees the critic's verdicts, reads the
**full** cited source texts, and is told to use only that text, even when a claim is true in the real
world. The harness records the exact page text the agents read (`RecordingFetcher`), so the judge
sees what they saw.

### How we know the judge is not just agreeing with everything

With no human labels yet, every run hides two **control claims** among the real ones:

- a verbatim quote from a source: the correct label is `supported`;
- a true-but-unrelated claim, such as "the Eiffel Tower was completed in 1889": the correct label is
  `unsupported`. A judge that answers `supported` is using its own knowledge, not the source.

The scorecard reports control accuracy. These catch a judge that is blindly lenient or blindly
strict. They do **not** prove it handles subtle cases (a changed qualifier, a dropped negation).
Only human labels or crafted adversarial cases (T-35) can show that.

## 2. How results are judged: no false confidence

Rates carry a 95% **Wilson interval**. A rate check is:

- **PASS** only if the whole interval is on the good side of the threshold;
- **FAIL** if the whole interval is on the bad side;
- **INCONCLUSIVE** otherwise (the usual outcome with few runs).

Latency and cost P95 have no interval, so below 20 runs they are only **INDICATIVE PASS / FAIL**.
With one run, even a perfect result is INCONCLUSIVE. That is intended: 14 of 14 supported claims
cannot demonstrate 85% accuracy, and the report says so.

Claims within a run are not independent (they share sources), so the intervals are somewhat
optimistic. Treat them as a floor on the uncertainty.

## 3. Multi-agent versus single-agent

The scorecard compares accuracy, cost and latency side by side. If the intervals overlap and the
single agent is cheaper it prints **ADR-001 REVISIT TRIGGER MET**, because ADR-001 chose the graph
on the expectation of a measurable accuracy gain. Both modes are scored by the same judge on the
same topics.

## 4. The golden dataset (`eval/golden/topics.yaml`)

12 topics, `version: 1`: technical, science, comparison, history, a contested health question,
three fast-moving topics, and one **thin-evidence** topic about a fictional town (many confident
claims there would indicate fabrication). Each has cheap deterministic expectations. Change a topic
or an expectation and you must bump `version`, so old scorecards stay interpretable.

**Not yet covered (T-35):** crafted adversarial cases with known labels: a prompt-injection page, a
fabricated quote, a real quote whose meaning is changed, a dropped negation. They cannot come from
live topics; they need hand-built source and claim pairs. They would also give the judge and the
critic independent ground truth.

## 5. Running it

Needs real keys in `.env` and **spends money**. `--max-cost` is mandatory and is a hard ceiling for
the whole evaluation including judging: each run is capped at what is left of it.

```bash
cd backend

# A small, cheap check: 1 topic, both modes
uv run python -m research_team.evaluation run --topics seasons --max-cost 1.50 --judge-provider openai

# The full dataset, both modes. Measured cost on one easy topic was about $0.20 per topic (both
# modes plus judging); harder topics with revisions cost more, so set the ceiling at 3 to 4 times
# the estimate (12 topics: estimate about $2.50)
uv run python -m research_team.evaluation run --max-cost 10

# Repeat each topic 3 times (variance), fail CI on a FAIL verdict
uv run python -m research_team.evaluation run --reps 3 --max-cost 25 --strict

# Re-print a scorecard from saved results
uv run python -m research_team.evaluation report ../eval/results/<stamp>/results.json
```

Pre-flight checks make a bad key, an uncredited account or a missing search key fail in seconds,
before any run is paid for. Output goes to `eval/results/<timestamp>/` (git-ignored):

| File | Contents |
|---|---|
| `scorecard.md` | The human-readable scorecard |
| `results.json` | Scorecard, every run, every judgement, control outcomes (no page text) |
| `reports/*.md` | Each generated report, for reading |
| `claims.csv` | One row per claim with an empty `human_label` column, for validating the judge |
| `eval.db` | The run database for this evaluation (events, usage) |

An interrupted run (Ctrl-C) still scores and writes what finished. A judge outage does not discard
finished runs: they are kept and listed as unjudged.

**The judge's vendor.** By default the judge is a vendor other than the generator's. If only one
vendor is available, pass `--judge-provider` explicitly; the scorecard then prints **SAME VENDOR,
not independent** and a caveat. Same-vendor judges can share blind spots and may be over-lenient.

### Testing the harness without spending money

`tests/integration/test_eval_harness.py` runs the whole pipeline (real run service and database,
scripted models, a fake judge) in a few seconds, including: a sloppy judge exposed by its controls,
a same-vendor judge flagged, the cost cap, a judge outage, and the ADR-001 revisit trigger. It runs
with the normal test suite.

## 6. Results so far

### Full run, 2026-11-19 (golden dataset v1, 12 topics, one run per topic and mode)

Generator: OpenAI `gpt-4.1` and `gpt-4.1-mini`. Judge: Anthropic `claude-sonnet-4-5-20250929`, an
**independent vendor**. Judge controls: 47 of 47 correct. Total spend $4.26, of which $1.69 (40%) was
judging. Wall time about 32 minutes. Raw output was written to `eval/results/full-1/` (git-ignored).

| | multi | single | Threshold |
|---|---|---|---|
| Report produced | 12 / 12 | 12 / 12 | failure rate at most 5% |
| **Citation accuracy** (judge, strict) | **0.96** (0.92-0.98) | **0.96** (0.92-0.98) | at least 0.85: **PASS** both |
| Lenient accuracy (supported or partial) | 1.00 | 0.99 | |
| Latency P50 / P95 | 54 s / 121 s | 30 s / 56 s | P95 at most 240 s (indicative pass) |
| Cost mean / P95 | $0.151 / $0.226 | $0.064 / $0.093 | P95 at most $0.50 (indicative pass) |
| Verbatim quote found in source | 100% (174/174) | 90% (144/160) | |
| Topics meeting sanity expectations | 12 / 12 | 9 / 12 | |
| Revisions per run (mean) | 0.7 | 0 | |
| Claims per report (mean) | 14.5 | 13.3 | |

**What it shows**

1. **Both designs clear the accuracy bar** with an independent judge, and the interval is entirely above 0.85.
2. **Accuracy does not separate the modes** (0.96 each). The multi-agent graph costs 2.4 times more and
   is about 1.8 times slower for the same judged accuracy. This meets ADR-001's third revisit trigger
   (see the evidence log in that ADR). Single-agent accuracy is bounded by how few claims it makes.
3. **Where the graph does win** is outside the accuracy figure: the single agent returned only 3 and 2
   claims on two topics (cause not yet investigated), and on the thin-evidence topic it produced 6 claims, padding
   the answer with generic Nebraska history (only 3 supported), while the graph correctly produced **no
   claims** and a warning.
4. **The judge is discriminating, not a rubber stamp.** It marked 7 multi-agent claims `partial` that the
   critic had approved, each a real small overstatement (for example adding "without medical
   supervision" or "actively advancing" where the source only lists names). All 7 non-supported
   multi-agent claims were of this kind. This also means the critic is slightly lenient: it sees only a
   window around the quote.
5. **The deterministic quote check is over-strict.** The 16 single-agent claims whose quote was "not
   found" were all judged supported. The quotes stitch passages together with `...` or `[...]`, which the
   matcher does not accept. In multi mode this probably causes some of the 0.7 revisions per run, i.e.
   wasted cost (T-45). *Update 2026-11-20:* the matcher now accepts such quotes under strict rules (ADR-005); the
   saving has not been measured yet and needs a live re-run.
6. **Fetch failures are web noise**, about 4 per run: 49 pages with no readable content, 42 HTTP 403, 9 PDFs.
   Tolerated, but wasted time and money (T-38).

**What it does not show**

- **Failure rate is INCONCLUSIVE.** 0 failures in 12 runs only proves the rate is below about 24%. To show it
  is below 5% needs roughly 73 runs without a failure.
- **No human labels.** The judge is independent and passed its controls, but its overall accuracy is
  still unverified against people (T-36).
- One run per topic: no variance estimate, and 12 topics of mostly mainstream subjects. Harder and adversarial
  topics are where a critic should matter most (T-35, T-43).
- P95 values are indicative until 20 or more runs per mode.

### Failover, tested for real

With the OpenAI key deliberately invalid (the environment only, `.env` unchanged), a full evaluation of one topic
in both modes completed using only Anthropic (`claude-haiku-4-5` and `claude-sonnet-4-5`), with 9 failover events
recorded. The circuit breaker opened on OpenAI after 3 failures. Anthropic was the more expensive generator on the
same topic: multi $0.177 versus $0.118 and single $0.067 versus $0.044 with OpenAI, and slower (75 s versus
51 s for multi). Failover therefore cost roughly 1.5 times more (one topic only).

### Fit to purpose: owner spot check (2026-12-14, ADR-009 part C)

The owner chose a spot check over the planned 16-run eval (4 topics x 4 intents, about $3) to save spend. One live run
per intent on one topic family (heat pumps in cold climates), provider Auto (OpenAI writer, Anthropic critic), each
report rated in a fresh chat by `claude-sonnet-5-5` with the fit rubric in `agents/prompts/eval_intent_judge.md`
(fit only, not truth; a different vendor from the writer).

| Intent | Rating (1-5) | Unsourced text | What cost points |
|---|---|---|---|
| Presentation | 4 | no | "Key messages" was one dense paragraph; body read like a general report |
| Data analysis | 4 | no | several figures undated; "Data gaps and caveats" one sentence while the real gaps sat in Limitations |
| Learning | 3 | no | a dense ten-sentence section; jargon used before it was explained; frost and defrost not covered |
| Decision brief | 4 | no | Answer conditional rather than a lead finding; Options one paragraph, not one per option; thin Open questions |

Mean 3.75. Every intent got its required sections in order and no report carried unsourced text. n = 1 per intent,
one topic, one judge: a direction, not a measurement. Changes made from it (2026-12-14): an intent's own sections render
one claim per bullet (presentation: every section; learning: paragraphs of at most 3 claims), and sharper writer guidance
(learning defines terms before use; data analysis dates every figure; decision brief one claim per option and per open
question, Answer leads with the most direct finding). Not re-rated after the change. A conditional Answer is expected:
the brief may not contain an unsourced recommendation (C-3).

## 7. Known limitations

1. No human labels. Citation accuracy is a judge's estimate. Labelling about 40 rows of `claims.csv`
   would let us compute judge-versus-human agreement. The `claims.csv` from the full run is at
   `eval/results/full-1/claims.csv`.
2. The judge is Anthropic and the generator is OpenAI. If either provider changes, check the scorecard says "independent vendor".
3. Small samples: use `--reps` and the full dataset before drawing conclusions.
4. The live web changes: the same topic can yield different sources next week. Run-to-run variance is
   real; repetitions measure it.
5. Costs depend on `config/pricing.yaml`, maintained by hand.
6. Runs are sequential (so latency is not distorted), so a full run takes tens of minutes.
7. The report check (ADR-009 part B) is not calibrated (T-87, waiting on the owner). Its AI part (question
   "answers it" and section relevance) needs about 60 question-status and 40 section-relevance labels by a
   person on the 12 golden topics, from reports made by an evaluation run with the check in place (that run
   costs money and was held on 2026-12-13). Bar: status agreement at least 0.8 and `off_target` precision at
   least 0.9. Until then the UI says "checked by AI" and shows no score (T-88).
8. Citation accuracy is claim-level. It does not measure whether the report is *complete* or well
   written, only whether what it states is supported.
