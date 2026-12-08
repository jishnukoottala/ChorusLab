# Cost model

What the research team costs, whether that fits the budget, and which levers would change it.
Code: `scripts/cost_model.py`. Inputs: `config/pricing.yaml` (prices), `config/cost_profile.yaml` (measured usage),
`config/decision_matrix.yaml` (volume and budget). Tracker item: T-05. Risk: R-19.

## 1. The answer in five lines

- A multi-agent run costs **$0.151 on average** ($0.226 at P95); a single-agent run costs $0.063. Measured over 12 topics.
- At **50 runs a day** that is about **$227 a month against a $300 ceiling: 24% headroom**. The ceiling pays for up to 66 runs a day.
- **Web search is the biggest single cost: 43% of a run** (8.1 Tavily searches at $0.008). The models together are the other 57%.
  Page size is *not* a big lever: the stage that reads the pages runs on the cheap model and is only 13% of cost.
- **A full failover to Anthropic would break the budget** ($347 a month, 16% over). The aggregate spend ceilings (T-19) stop that
  by refusing late-month runs rather than overspending, but the month would end early.
- **Revisions cost 12% to 18% of a run.** Halving the wasted ones (the hoped-for T-45 saving, **not yet measured**) would save about 9%.

## 2. Where the numbers come from

| Input | Source | Notes |
|---|---|---|
| Prices | `config/pricing.yaml`, `as_of: 2026-11-19` | The same file the runtime bills and reserves budget with. Entered by hand: check the vendors before trusting it (risk R-16) |
| Usage per run | `config/cost_profile.yaml` | Averages from the first full evaluation (12 topics, one run each, `eval/results/full-1`). **Generated** by `scripts/cost_model.py extract`; never hand-edited |
| Volume and budget | `config/decision_matrix.yaml` | 50 runs a day, $300 a month. A month is 30 days |

The model is plain arithmetic: **cost = sum over stages of (calls x tokens x price) + searches x price**. Each lever is a small function that edits
the usage profile and nothing else, so every row below says exactly what it assumed.

**Reproduce it:**

```bash
uv run --project backend python scripts/cost_model.py project                       # print the tables below
uv run --project backend python scripts/cost_model.py extract <path-to-eval.db>     # re-snapshot after a new evaluation
```

A test (`tests/unit/test_cost_model.py`) fails if the tables below differ from what the script prints, or if re-pricing the recorded usage no
longer gives the recorded cost, so this page cannot silently go stale when prices or the profile change.

## 3. The model

<!-- cost-model:begin -->
### Where one multi-agent run's money goes

| Item | Calls per run | Cost per run | Share |
|---|---|---|---|
| Web searches (tavily_search, $0.008 each) | 8.1 | $0.0646 | 43% |
| `critic.verify` (gpt-4.1) | 1.6 | $0.0258 | 17% |
| `writer.draft` (gpt-4.1) | 1.0 | $0.0199 | 13% |
| `researcher.extract` (gpt-4.1-mini) | 5.2 | $0.0198 | 13% |
| `writer.revise` (gpt-4.1) | 0.7 | $0.0180 | 12% |
| `planner.plan` (gpt-4.1) | 1.0 | $0.0030 | 2% |
| **Total** | | **$0.1511** | 100% |

### Monthly projection at 50 runs a day, 30 days, against a $300 ceiling

Headroom is how far under the ceiling the month lands (negative means over). The last column is the most runs a day the ceiling pays for.

| Scenario (multi-agent unless stated) | Per run | Per month | Headroom | Max runs a day |
|---|---|---|---|---|
| Measured baseline (as recorded) | $0.151 | $227 | +24% | 66 |
| Every call fails over to Anthropic | $0.232 | $347 | -16% | 43 |
| Half the searches | $0.119 | $178 | +41% | 84 |
| Three sources per question, not four | $0.148 | $222 | +26% | 68 |
| No revisions (`MAX_REVISIONS=0`) | $0.124 | $186 | +38% | 81 |
| Half the revisions (hypothetical T-45 saving) | $0.137 | $206 | +31% | 73 |
| Writer on the fast model (quality unmeasured) | $0.121 | $181 | +40% | 83 |
| Searches, sources and revisions levers together | $0.102 | $153 | +49% | 98 |
| Single-agent mode (the baseline, as recorded) | $0.063 | $95 | +68% | 157 |
| Stress: every run costs the recorded P95 | $0.226 | $339 | -13% | 44 |

### Volume sensitivity (measured baseline)

| Runs a day | Per month | Headroom |
|---|---|---|
| 10 | $45 | +85% |
| 25 | $113 | +62% |
| 50 | $227 | +24% |
| 75 | $340 | -13% |
| 100 | $453 | -51% |

### Check against the recorded runs

Re-pricing the recorded usage with today's `config/pricing.yaml` must give the cost the runs actually booked. A gap means the price table changed since the evaluation (re-extract the profile) or the model is wrong.

| Mode | Runs | Recorded mean | Re-priced mean | Gap |
|---|---|---|---|---|
| multi | 12 | $0.1511 | $0.1511 | +0.0% |
| single | 12 | $0.0635 | $0.0635 | -0.0% |
<!-- cost-model:end -->

## 4. Reading the levers

| Lever | Is it a setting today? | What it assumes | Risk to quality |
|---|---|---|---|
| Half the searches | **No.** The number of queries per sub-question comes from the planner prompt (`agents/prompts/planner.md`), not a setting | One query per sub-question instead of up to two | Unmeasured. Fewer queries can mean fewer relevant sources. Check with an evaluation run |
| Three sources per question | Yes, `MAX_SOURCES_PER_QUESTION` | Researcher input scales with the number of pages (approximation) | Less evidence per question. Saves little (about 2%), so probably not worth it |
| No revisions | Yes, `MAX_REVISIONS=0` | Writer revisions removed, critic runs once. Ignores the follow-up searches a revision can trigger, so it slightly under-states the saving | Large. The critic could flag claims but the writer could never fix them: more `(unverified)` claims in reports |
| Half the revisions | No. Hypothetical | The stitched-quote fix (T-45) removes half of the revisions that were only caused by over-strict quote matching | None expected, but **the real saving is unmeasured** |
| Writer on the fast model | No (tier is fixed per role) | Writer calls priced as `gpt-4.1-mini` | Unmeasured; the writer is the stage that composes the final claims |
| Failover to Anthropic | Automatic when OpenAI fails | Same tokens, Anthropic prices. Measured once for real: 1.5 times | None by design, but a month of it breaks the budget |

## 5. What bounds the bill when the projection is wrong

Four independent caps, each refusing *before* the money is spent:

1. **Per call:** cost is reserved before every model call, so a call that would pass the run's limit never starts.
2. **Per run:** $0.50, 300,000 tokens, 40 steps, 2 revisions (the client may only lower these). A capped run still publishes a partial report.
3. **Per day:** $25 over a rolling 24 hours (about 3.3 times today's expected $7.55 a day).
4. **Per month:** $300 over a rolling 30 days. In-flight runs count at their cap.

The worst case without caps 3 and 4 would be 50 runs a day at the $0.50 run cap, $750 a month. With them it cannot exceed $300 of booked spend,
though a run's *actual* cost can be lower than its reservation, so the ceiling is conservative.

## 6. Limits of this model (read before quoting a number)

- **Twelve mainstream topics, one run each.** Harder, contested or thin-evidence topics trigger more revisions and follow-up searches and will
  cost more. The P95 comes from 12 runs and is indicative only. Re-run the evaluation with `--reps` and harder topics (T-43) and re-extract.
- **Tavily's real price depends on your plan.** `pricing.yaml` records $0.008 a search as of 2026-11-19; this repo cannot verify it. At 8.1 searches a run
  and 50 runs a day that is about **12,000 searches a month**, so confirm your plan includes that many credits and what an extra one costs.
  A free tier (typically around a thousand credits a month: check) would not cover it, and this is the largest single line in the model.
- **Gemini prices are pessimistic estimates** that could not be confirmed (see `pricing.yaml`). Gemini is not in the model's failover scenario.
- **Only per-run cost is modelled.** Hosting, the database, Langfuse and the evaluation itself are not included. Evaluation judging was 40% of the first
  evaluation's $4.26, but that is a development cost, not a per-run cost.
- **Levers are arithmetic, not experiments.** "Half the searches" and "writer on the fast model" show what the money would be; only an evaluation run shows what
  they do to accuracy. Never adopt one on this page's say-so.
- **Cache and prompt-caching savings are not modelled** because neither is built (FR-17).
- **Latency is not modelled.** A cheaper configuration is not necessarily a faster one.

## 7. Recommendations, in order

1. **Confirm the Tavily plan** covers about 12,000 searches a month. It is 43% of the bill and the likeliest source of a surprise.
2. **Test fewer searches with the evaluation harness** before anything else: it is the biggest lever, and one run (about $4) shows whether accuracy holds.
3. **Re-run the evaluation to measure the T-45 saving**, then re-extract the profile so this page uses the real revision rate.
4. **Keep the monthly ceiling as the backstop** and treat failover as a budget event: if OpenAI is down for days, expect the ceiling to bind.
5. **Re-extract the profile after any change to prompts, models or limits** (`scripts/cost_model.py extract`), because the model is only as current as its profile.
6. Not built, worth adding once volume grows: a spend alert at 80% of the ceiling (the dashboard shows the meters but nothing notifies you).
