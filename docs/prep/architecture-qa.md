# Prep: answers to six architecture questions

Answers about this project (the multi-agent research team), written so you can say them out loud and defend
them. Every claim is tagged by how well it is supported:

- **[measured]**: a number from a real run. The full evaluation (12 topics, both modes, independent judge) is in
  `eval/results/full-1`; the failover experiment is in `eval/results/failover-1`. Both are git-ignored raw output; the
  summary is in `docs/EVALUATION.md`.
- **[code]**: true because of what the code and configuration do (file named).
- **[calculated]**: arithmetic on measured or configured numbers, not observed directly.
- **[designed]**: a plan that is documented but **not built**. Never present these as done.

Each answer ends with **Where it is weak**. Say those parts yourself before an interviewer finds them: it reads as
judgement, not as a gap.

---

## 1. Why split the work across multiple agents, and how do they hand off context?

### Short answer

The job has natural seams with different needs: planning is cheap, evidence gathering fans out in parallel, writing needs a
strong model, and checking should not be done by the thing that wrote the claim. Splitting lets each stage have its own
prompt, model tier, tests and failure handling, lets the research stage run in parallel (which is what keeps latency
under the gate), and puts the checker in a separate step. I chose it with a scored decision matrix, then **measured** it
against a single-agent baseline. The honest result: accuracy was the same, and the graph won on other things (below).

### How the work is split [code: `graph/builder.py`, `agents/`]

```
Planner -> (optional human approval) -> Researcher x N in parallel -> Writer <-> Critic (bounded) -> Finalize
```

| Stage | Model tier | Receives | Produces | Checked at the boundary |
|---|---|---|---|---|
| Planner | strong | the topic | 2 to 5 sub-questions, each with 1 or 2 search queries, plus a report outline | Pydantic schema; sub-question count capped |
| Researcher (one per sub-question, parallel) | fast | one sub-question and the pages it fetched | summary, 2 to 8 **verbatim** quotes with source ids, and gaps | schema, then a deterministic filter drops quotes not found in the named source |
| Writer | strong | topic, outline, the quotes grouped by source (not the pages); on a revision, also the previous draft and the critic's flagged verdicts | sections made of atomic claims, each with citations and a quote | schema; claim ids renumbered so they are unique |
| Critic | strong | each claim plus about 600 characters of the cited source around its quote | a verdict per claim (supported, unsupported, insufficient evidence) and up to 3 follow-up queries | deterministic grounding runs first; schema |
| Finalize | plain code | draft, verdicts, sources | the Markdown report with numbered citations and an "(unverified)" flag on unsupported claims | none needed |

### How context is handed off [code: `graph/state.py`]

Not by passing chat history. The agents share one typed state object (`ResearchState`: topic, plan, sources, notes, draft,
verdicts, follow-up queries, revision count, report). Each node reads only the fields it needs and returns a small
update. Three details matter:

1. **Reducers make parallel work safe.** `sources` is merged as a dictionary and `notes` is appended, so five parallel
   researchers add their results without overwriting each other. Source ids are a hash of the URL, so researchers need
   no shared counter or coordinator.
2. **Narrow handoffs save money and contain mistakes.** The writer never sees raw pages, only verified quotes. The critic
   sees only a window around the quote, not the whole page. **[measured]** Writer input averages 2.9k tokens versus 6.3k
   for a researcher call.
3. **Every handoff is a validated, persisted event.** Outputs are Pydantic models (one repair attempt on bad output). The
   state is checkpointed after every node, so a crashed or failed run **resumes** instead of restarting, and a human
   plan-approval pause (`interrupt()`) survives a restart. Each node emits trace events (tokens, cost, latency).

**Code owns the routing, not a model.** `route_after_critic` is a plain function over the critic's schema-validated
verdicts: failing claims and revisions left means write again; "insufficient evidence" plus follow-up queries means one
more researcher; otherwise finalize, publishing with warnings once the revision budget (default 2) is spent. This is also
the main prompt-injection defence: text from a web page cannot change what runs next (ADR-001, rule 1).

### How I chose it (and what the numbers said)

ADR-001 scores five patterns on weights derived from the workload (not from opinion), with hard gates:

| Pattern | Weighted score | Gate |
|---|---|---|
| **Planner, parallel researchers, writer, bounded critic (chosen)** | **4.42** | pass |
| Sequential pipeline, no critic | 3.19 | fails: P95 300 s over the 240 s limit |
| LLM supervisor | 2.94 | fails: P95 260 s |
| Single ReAct agent | 2.65 | passes, kept as the baseline |
| Free-form group chat | 2.23 | fails: cost $0.70 over $0.50, P95 400 s |

Then I measured it **[measured, full-1, 12 topics, independent Anthropic judge]**:

| | multi-agent | single agent |
|---|---|---|
| Citation accuracy (judge, strict) | 0.96 | 0.96 |
| Mean cost per run | $0.151 | $0.064 |
| Median latency | 54 s | 30 s |
| Quote found verbatim in the source | 100% | 90% |
| Topics meeting their sanity checks | 12 of 12 | 9 of 12 |
| Thin-evidence topic (a fictional town) | 0 claims (abstained) | 6 claims, padded with generic history |

### Where it is weak

- **Accuracy did not separate the two designs**, and the graph costs 2.4 times more and runs about 1.8 times slower.
  That meets ADR-001's own revisit trigger (single agent within noise on accuracy at lower cost). I did **not** change the
  decision: the graph wins on things accuracy does not capture (verbatim quotes, never a thin report, declining to invent
  content). Whether that is worth 2.4 times the cost is a product judgement. T-43 (repeats, harder topics, and why the
  single agent returned only 2 or 3 claims on two topics) is the open work.
- The matrix scores are one person's judgement. The sensitivity check perturbs the workload scores, not the candidate scores.
- The critic is slightly lenient: the judge rated 7 claims "partial" that the critic had approved (all small overstatements).

### Likely follow-ups

- *Why not an LLM supervisor?* It lost on the latency gate and on predictability, and it hands control flow to model text.
- *Why LangGraph?* Fan-out (`Send`), checkpointing, and `interrupt()` for human approval. ADR-003 scores the alternatives.
- *What if the agents disagree?* There is no negotiation: the critic's verdict is authoritative and code acts on it.

---

## 2. How does the OpenAI-to-Anthropic fallback work, including latency and output consistency?

### Short answer

Every model call goes through one gateway. It sends the **same provider-neutral request** to the first provider; on
failure it retries transient errors, then fails over to the next provider in `LLM_PROVIDER_ORDER` (default OpenAI,
Anthropic, then Gemini). A per-provider circuit breaker stops wasting time on a dead provider. Output **structure** is
guaranteed by schema validation on every provider; output **quality** is not guaranteed or measured per provider.

### Mechanics, in the order they happen [code: `llm/gateway.py`, `core/`]

1. **Budget reservation** for the worst-case cost of this call (settled with the real cost afterwards).
2. **Per-provider rate limit** (token bucket, 60 requests a minute) and a **concurrency cap** (8 in flight).
3. **Hard timeout** of 60 seconds per call.
4. On error: **retry** only transient kinds (timeout, rate limit, server error, connection), up to 2 retries, with exponential
   backoff and jitter, honouring the provider's `Retry-After`. **Auth and bad-request errors are not retried**; they fail over at once.
5. If the provider still fails: record a failure on its **circuit breaker** (3 failures open it for 30 seconds), then go to
   the next provider with the identical request. An open circuit is skipped instantly. Each switch emits an `llm_failover` event.
6. **Structured output:** the response is validated against the Pydantic schema. If invalid, **one repair attempt on the same
   provider** (the validation error is sent back); if still invalid, that provider counts as failed and the call fails over.
7. If every provider fails, the run ends `failed` with every error listed, and it can be **resumed** from its checkpoint.

The tier maps to a model per provider: strong is `gpt-4.1` or `claude-sonnet-4-5`, fast is `gpt-4.1-mini` or `claude-haiku-4-5`
(Gemini uses `gemini-3.1-flash-lite` for both). A run can also be **pinned** to one provider from the UI (no failover).

### Latency

**[measured, failover-1]** I made the OpenAI key invalid and ran one topic in both modes. Everything completed on
Anthropic. There were 9 failover events: 4 were real `auth` failures (HTTP 401) and 5 were calls skipped because the breaker
had opened after the third failure. Auth errors are not retried, so each failed attempt cost one fast round trip, and after
three the dead provider cost nothing.

| | OpenAI (normal run) | Anthropic (failover run) |
|---|---|---|
| Multi-agent run: latency / cost | 51 s / $0.118 | 75 s / $0.177 (about 1.5 times) |
| Single-agent run: latency / cost | not measured / $0.044 | 41 s / $0.067 |

Per-call latency by stage, multi-agent **[measured, but the Anthropic side is 1 to 4 calls per stage, so only indicative]**:

| Stage | OpenAI avg (12 runs) | Anthropic avg (1 run) |
|---|---|---|
| planner | 3.7 s | 8.2 s |
| researcher extract (fast model) | 8.7 s | 9.1 s |
| writer draft | 16.7 s | 21.8 s |
| critic | 5.2 s | 15.1 s |

**[calculated] worst case is a provider that hangs rather than errors.** A call can wait 60 s on each of 3 attempts, about
3 minutes, before failing over, and the breaker needs 3 failed calls to open. That would blow the 240 s latency target.
The measured experiment did not test this (a bad key fails instantly). See "Where it is weak".

### Output consistency

Three different things, with different answers:

- **Structure: enforced by validation, not by the vendors alone.** OpenAI is asked for JSON in our schema (`json_schema` response format, **not** strict
  mode), Anthropic is forced to call a tool whose input schema is ours, Gemini gets a response JSON schema. Whatever comes back is validated by the
  same Pydantic model, with one repair attempt. The vendor modes differ in how hard they constrain output, which is exactly why the validation and repair step exists.
- **Safety of the content: independent of the model.** The deterministic quote check and the grounding rules run on the
  output of whichever provider answered. A weaker fallback model cannot sneak an ungrounded claim past them.
- **Quality and style: not guaranteed and not well measured.** **[measured, one topic, SAME-vendor judge so not independent]**
  the failover run scored 0.94 citation accuracy (15 of 16) for multi and 1.00 (17 of 17) for single, with 100% verbatim
  quotes. That shows no collapse. It does not prove equivalence. Risk R-15 stays "Partial" and T-30 (quality per provider) is open.

### Where it is weak

- **A hung provider is the slow path** (calculated above). Mitigations I have not applied: lower `LLM_TIMEOUT_SECONDS` and
  `LLM_MAX_RETRIES`, or count each timeout toward the breaker immediately.
- Prompts were developed against OpenAI. Anthropic and Gemini may need prompt tuning.
- Temperature is left at the provider default (the Anthropic SDK ignores it), so output is not deterministic, and a run can mix
  providers (for example OpenAI writes, Anthropic checks) which is fine for the schema but makes run-to-run comparison harder.
- Run events record the model **alias**, not the dated snapshot (T-39), so "which exact model answered" is not fully auditable.
- Prices for Gemini 3.x are pessimistic estimates; a stale price table would under-count spend (R-16).

### Likely follow-ups

- *Why not call both providers in parallel and take the first answer?* It doubles cost for a rare event; failover is cheaper.
- *Why send an identical request?* So a failover cannot change behaviour except through the model itself, and so tests can prove it
  (`test_failover_sends_identical_request_to_fallback`).
- *How do you know failover works?* Tests with scripted providers, plus the real experiment above.

---

## 3. How are Tavily search results fed into the model?

### Short answer

Tavily only **chooses which pages to read**. The model never sees Tavily's snippets. I take the ranked URLs, fetch the pages
myself, clean and cap the text, and give **the page text** to the researcher model inside data-only tags. This way every
quote can later be checked against text I actually fetched.

### The path, step by step [code: `agents/researcher.py`, `tools/search.py`, `tools/fetch.py`]

1. **Search.** For each of the sub-question's 1 or 2 queries, call Tavily (`search_depth: basic`, 5 results). Transient errors
   are retried; a query that still fails is skipped and recorded as a failed tool call, not a failed run.
2. **Rank and de-duplicate.** Merge results by URL keeping the highest Tavily `score`, then take the **top 4 URLs** per sub-question.
   From Tavily I keep only `url`, `title` and `score`. The `content` snippet is dropped on purpose: it is Tavily's summary, not source
   text, so a quote could never be verified against it.
3. **Fetch concurrently, safely.** Only public `http(s)` URLs (the host is resolved and rejected if any address is private or
   internal, re-checked on **every redirect hop**, at most 5); only text-like content types; a byte cap on the download.
4. **Extract and clean.** `trafilatura` pulls the readable text. Then Unicode normalisation, zero-width and control characters
   removed, whitespace collapsed, truncated to **24,000 characters** per page. Pages with under 200 readable characters are
   rejected. Injection-like phrases are flagged into the trace.
5. **Isolate.** Each page is wrapped as `<untrusted_source id="S1a2b3c">` with its title, URL and text. Forged closing tags in the
   page are neutralised so it cannot break out, and the prompt says source text is data, never instructions.
6. **Extract evidence (fast model).** The researcher prompt contains the topic, the sub-question and up to 4 wrapped pages, and
   returns a schema: a summary, 2 to 8 **verbatim** quotes with the source id each came from, and gaps.
7. **Deterministic filter.** Any quote not found in the source it names is dropped (an `evidence_filtered` event records how many).
8. **Downstream.** The writer receives only the surviving quotes (grouped by source, wrapped again as untrusted). The critic later
   gets a window of the source around each claim's quote.

A sub-question with no retrievable sources returns "No sources could be retrieved" with a gap, so the writer knows the hole exists.

### Numbers

**[measured, full-1]** A multi-agent run makes about **25 tool calls** (searches plus fetches) and **9.5 model calls**; a researcher
call averages **6.3k input tokens** and takes 8.7 s. Across the 24 evaluation runs, fetching had steady "web noise": 49 pages with no
readable content, 42 HTTP 403, 9 PDFs, about 4 per run.

### Where it is weak

- **Web noise wastes time and money** (about 4 failed fetches a run). PDFs are unsupported and 403s are not retried through another route (T-38).
- **Single search provider.** If Tavily is down there is no evidence; the run abstains or fails (T-23, risk R-21).
- **Ranking is Tavily's score only.** There is no source-quality signal, so an SEO-heavy page can outrank a primary source (risk R-04, accepted).
- Truncation at 24k characters can cut off the part of a long page that mattered. The fetcher records a `truncated` flag, but it is not carried into the
  run state, so neither the writer nor the user is told.
- Fetched page text is stored in the run's checkpoint with no retention limit yet (T-20, risk R-11).

### Likely follow-ups

- *Why not just give the model Tavily's snippets (cheaper)?* They cannot be verified verbatim; the whole verification design needs the real text.
- *Why fetch pages yourself instead of using Tavily's extract?* One fewer dependency on the trust path, and I control the SSRF, size and cleaning rules.
- *What stops a malicious page from steering the model?* Layers: normalise, flag, isolate in tags, prompt rules, and, structurally, code-owned routing so even a successful injection cannot call a tool or change the next step.

---

## 4. How do you prevent hallucinated sources?

### Short answer

I don't ask a model to be honest; I **make fabrication structurally hard and then check it mechanically**. Sources cannot come from a model at all;
every claim must carry a quote that is found verbatim in the page I fetched; a separate critic checks that the quote supports the claim; and anything still
unverified is **published with a visible flag**, never hidden. Then an independent judge measures how well all that worked.

### The layers

| # | Layer | What it stops | Cost | Evidence |
|---|---|---|---|---|
| 1 | **Sources are never model output.** URLs and titles come from my fetcher; ids are a hash of the URL; the writer can only cite ids. The report's source list is built from fetched data, and unknown ids render nothing | An invented URL or citation | none | `render_report`; `test_fabricated_quotes_are_rejected_without_llm_critic` |
| 2 | **Citation required and checked.** A claim with no citation fails (BR-01); one citing an id not fetched in this run fails (BR-02) | Unsourced or invented citations | none | `ground_claim` |
| 3 | **Verbatim quote check, deterministic.** The claim's quote must occur in a cited source: normalised exact match, else a fuzzy match at 90 or more, minimum 12 characters. Quotes stitched with `...` are accepted only if fragments are in order, within 600 characters, have no negation in the skipped text, and are long enough | A fabricated quote; two distant passages joined into a sentence the source never says | zero tokens | `agents/verification.py`, 25 tests, each rule mutation-checked |
| 4 | **Researcher evidence filter.** Quotes not in the named source are dropped before the writer ever sees them | Bad evidence entering the draft | zero tokens | `evidence_filtered` event |
| 5 | **LLM critic on an excerpt.** For each grounded claim, a strong model judges only the excerpt around the quote: supported, unsupported, or insufficient evidence | A real quote used for a claim it does not support | one call per revision | `critic.verify` |
| 6 | **Bounded repair, then honest publishing.** Failing claims go back to the writer (up to 2 revisions) or trigger one more research pass; after that the report ships with `(unverified)` markers and a Verification section | Silent failure | bounded | BR-03 |
| 7 | **Untrusted-content isolation.** Pages are data, tagged, and cannot steer control flow | Injection-induced fabrication | none | `tools/sanitize.py` |

### Measured results [full-1, independent Anthropic judge reading the full source text]

- **Citation accuracy 0.96** (95% interval 0.92 to 0.98) for the multi-agent run, strict (a claim must be fully supported).
- **100% of quotes found verbatim** (174 of 174) in multi mode, versus 90% in single mode (which has no mechanical check).
- **The thin-evidence topic** (a fictional town) produced **zero claims** and a warning in multi mode, while the single agent padded 6 claims.
- The judge is not a rubber stamp: it passed **47 of 47 control claims** (a planted verbatim quote must be "supported", a planted true-but-unrelated claim
  must be "unsupported"), and it caught 7 small overstatements the critic had approved.

### Where it is weak (the honest list)

- **A quote proves the text exists, not that the claim follows from it.** That gap is the LLM critic's job, and the critic is slightly lenient (7 "partial" claims got through).
- **Known hole, pinned by a failing-by-design test:** the older fuzzy matcher accepts a plain quote that drops a negation (`do work` against a source saying `do not work`).
  Only the critic can catch it. Closing this is part of T-35.
- **"Exists in a page I fetched" is not "true".** There is no source-quality or two-source corroboration step (risk R-04, accepted).
- The accuracy figure comes from a judge model, not people. **No human labels yet** (T-36): the judge's own accuracy is unverified. Adversarial cases (T-35) are not built.
- 12 topics, one run each: the intervals are real but the sample is small and mostly mainstream topics.

### Likely follow-ups

- *Why not have the critic model do everything?* It grades its own team's work and adds cost; the deterministic check is free, exact and cannot be talked round.
- *Is "supported" by the critic the accuracy metric?* No. The critic's verdict is shown for diagnosis only; accuracy comes from the independent judge (ADR-005).
- *What happens when it cannot verify?* It says so in the report instead of dropping the claim silently.

---

## 5. How do you evaluate whether the research output is good?

### Short answer

A repeatable harness runs a fixed set of topics through both the multi-agent graph and the single-agent baseline, scores every claim with an **independent judge**
that reads the full cited sources, and reports rates **with confidence intervals and honest verdicts** (pass, fail, or inconclusive). Everything has a threshold that
came from the requirements, and the harness measures its own judge with planted control claims.

### What is measured [code: `evaluation/`; `docs/EVALUATION.md`]

| Metric | Definition | Threshold |
|---|---|---|
| **Citation accuracy** | Share of claims an independent judge labels `supported` after reading the full cited sources (strict); lenient (`supported` or `partial`) also reported | at least 0.85 |
| Failure rate | Runs that produced no report | at most 5% |
| Latency | Wall-clock P50, P95, max | P95 at most 240 s |
| Cost per run | From the gateway's own accounting: mean, P95, max | P95 at most $0.50 |
| Quote grounding | Share of claims whose quote is found in a cited source (deterministic) | diagnostic |
| Topic expectations | Cheap per-topic checks: minimum claims, minimum sources, an off-topic keyword check | diagnostic |
| Revisions, tokens, steps, failovers, tool failures | Counts and means | none |

### Why the evaluation is trustworthy, not just present

- **Independent judge.** It is a different vendor from the generator by default, never sees the critic's verdicts, and reads the **exact** page text the agents read
  (a recording fetcher captures it). The scorecard prints "SAME VENDOR, not independent" if you cannot meet that.
- **Control claims.** Each run hides two planted claims: a verbatim quote (must be supported) and a true-but-unrelated fact (must be unsupported, which catches a judge using its own
  world knowledge). **[measured]** 47 of 47 correct.
- **Wilson 95% intervals and three-way verdicts.** A rate passes only if the **whole interval** clears the threshold, fails if it is wholly on the bad side, otherwise it is
  **INCONCLUSIVE**. With one run, even a perfect result is inconclusive, on purpose. Latency and cost P95 are "indicative" below 20 runs.
- **A baseline.** The single-agent mode is scored by the same judge on the same topics, so the graph has to earn its cost. This is what triggered ADR-001's revisit rule.
- **Golden dataset, versioned.** 12 topics (technical, science, comparison, history, a contested health question, three fast-moving topics, one thin-evidence fictional topic),
  with a version number that must be bumped if a topic or expectation changes.
- **Cost-safe.** A mandatory `--max-cost` is a hard ceiling for the whole evaluation including judging; pre-flight checks fail in seconds on a bad key.
- **The harness itself is tested without money:** `tests/integration/test_eval_harness.py` runs the whole pipeline with scripted models, including a sloppy judge exposed by its
  controls and a same-vendor judge flagged.

Separately, the code is covered by **180 backend tests and 28 browser tests** (with automated WCAG 2.2 AA scans) that run with no API keys. Those check the system works. The
evaluation checks the **output is good**.

### Results so far [measured, full-1: 12 topics, 24 runs, $4.26 including $1.69 of judging, about 32 minutes]

| | multi | single | Verdict |
|---|---|---|---|
| Citation accuracy (strict) | 0.96 (0.92 to 0.98) | 0.96 (0.92 to 0.98) | PASS, both (above 0.85) |
| Latency P50 / P95 | 54 s / 121 s | 30 s / 56 s | indicative pass |
| Cost mean / P95 | $0.151 / $0.226 | $0.064 / $0.093 | indicative pass |
| Failure rate | 0 of 12 | 0 of 12 | **INCONCLUSIVE** (0 of 12 only shows below about 24%; proving under 5% needs roughly 73 clean runs) |

### Where it is weak

- **No human labels (T-36).** Citation accuracy is a judge's estimate. About 40 hand-labelled rows would give judge-versus-human agreement.
- **No adversarial cases (T-35).** Prompt-injection pages, a fabricated quote, a meaning-changing quote, and a dropped negation need hand-built source and claim pairs. The controls prove
  the judge is not blindly lenient or strict; they do **not** prove it handles subtle cases.
- **One run per topic**, so no variance estimate, and mostly mainstream topics (T-43).
- It measures whether what is stated is **supported**, not whether the report is **complete** or well written.
- The live web changes, so the same topic gives different sources next week; the costs depend on a hand-maintained price table.
- Claims inside a run share sources, so the intervals are somewhat optimistic.

### Likely follow-ups

- *How do you know the judge is right?* Controls (47 of 47) show it is not blindly lenient; human labels (T-36) are the real answer and are not done yet.
- *Would you trust 0.96?* As a floor-ish estimate on mainstream topics from one independent judge; I would not claim it for adversarial inputs.
- *How would you catch regression after a model update?* A scheduled evaluation run compared to this scorecard (T-24, T-33); the dataset version and snapshot pinning (T-39) make that comparable.

---

## 6. How would you scale the system and handle rate limits and cost?

### Short answer

Today it is deliberately a **single-process** system sized for about 50 runs a day, with layered limits so that no single run, token, or month can run away. Scaling
beyond that is a **designed path, not a built one**: move run execution to workers behind a queue, share state through Postgres and Redis, and turn the in-process limiters
and spend check into shared, atomic ones. The binding constraint is not CPU, it is **vendor rate limits and money**.

### Today: the limits that exist [code]

| Layer | Limit | What happens at the limit |
|---|---|---|
| API per token | 120 requests a minute; 20 run creations an hour | 429 with `Retry-After` |
| Failed logins | 10 wrong tokens a minute per client address | 429, even for a valid token from that address |
| Concurrent runs | `MAX_CONCURRENT_RUNS` = 3 per process | 429 "try again shortly" |
| Per provider (LLM) | 60 requests a minute, 8 in flight | callers **queue** (they wait for a token), they do not fail |
| Provider errors | retry with backoff and jitter, honouring `Retry-After`; 3 failures open a 30 s breaker; then fail over | degraded run, not a failed one |
| Per run | $0.50, 300,000 tokens, 40 steps, 2 revisions; cost **reserved before each call** | the run stops and still publishes a partial report |
| Aggregate | $25 per rolling 24 hours, $300 per rolling 30 days; in-flight runs count at their cap | 429 `spend_ceiling` before the run starts |

### Cost

Full detail, with generated tables, is in `docs/COST_MODEL.md` (`scripts/cost_model.py`).

**[measured]** A multi-agent run costs **$0.151 on average** ($0.226 at P95); a single-agent run $0.063. A run makes **9.5 model calls and about 25 tool calls**
(8.1 of them paid web searches).

**Where the money goes [measured, repriced from the recorded usage; the model reproduces the recorded cost exactly]:**

| Item | Share of a run |
|---|---|
| **Web searches** (8.1 at $0.008) | **43%** |
| Critic (1.6 calls, strong model) | 17% |
| Writer first draft | 13% |
| Researchers (5.2 calls, fast model, about 6.3k input tokens each) | 13% |
| Writer revisions (0.7 calls) | 12% |
| Planner | 2% |

The researcher stage reads most of the *tokens*, but it runs on the cheap model, so it is only 13% of the *money*. Search is the biggest line: an earlier version of
this answer pointed at page size, which the model shows is a minor lever (about 2%).

- **[calculated]** At 50 runs a day: about **$227 a month against the $300 ceiling (24% headroom)**; the ceiling pays for 66 runs a day. At the P95 cost for every run it would be
  $339. A **full failover to Anthropic would be about $347** (over the ceiling; measured once at 1.5 times), so the aggregate ceiling would refuse runs late in the month rather than overspend.
- **Levers, biggest first [arithmetic, not experiments; quality effects unmeasured]:**
  1. **Fewer searches**: halving them saves about $0.032 a run, 21%, about $49 a month. It is not a setting today (query count comes from the planner prompt) and its effect on accuracy needs an evaluation run.
  2. **Writer on the fast model**: about 20% cheaper, but the writer composes the final claims, so quality must be measured first.
  3. **Fewer revisions**: `MAX_REVISIONS=0` saves about 18% but leaves flagged claims unfixed. Halving only the *wasted* ones (the stitched-quote fix, T-45) would save about 9%, **not yet measured**.
  4. Fewer pages per question (`MAX_SOURCES_PER_QUESTION` 4 to 3): only about 2%.
  5. Cache fetched pages across runs (FR-17) and use provider prompt caching. **[designed, not built]** Batch pricing for evaluation judging (40% of the evaluation's spend). **[designed, not built]**
- **Check the Tavily plan.** 8.1 searches a run at 50 runs a day is about 12,000 searches a month, and the $0.008 price in `pricing.yaml` is recorded, not verified.

### Rate limits: how they interact [calculated]

A median multi run lasts 54 s and makes 9.5 calls, about 10 calls a minute per run in flight. Three concurrent runs is about 30 calls a minute, comfortably under one provider's
60-a-minute bucket. Raising concurrency to 8 would need about 84 a minute, so the **limiter would start queueing calls and stretch latency**: the vendor limit binds long before the
process does. That is why the answer to "scale up" is admission control, not just more workers.

### The scale-out path [designed, not built] and what each step needs

1. **Run execution out of the API process** into workers pulling from a queue (`docs/REQUIREMENTS.md` assumption A5 names this as the scale path). The graph already
   checkpoints after every node, so any worker can resume any run. **The Postgres checkpointer is wired but never run against a real Postgres (T-42, risk R-23).**
2. **Event fan-out.** Today a small in-process bus feeds the live trace. Across replicas it needs Redis pub/sub or Postgres `LISTEN/NOTIFY`. The stream already replays missed events from
   the database by sequence number, so a dropped message is recoverable.
3. **Shared rate limiters.** The in-memory token buckets (`core/rate_limit.py`) need a Redis-backed implementation behind the same interface, because provider quotas are per API key,
   not per process.
4. **Atomic spend ceilings.** The ceiling check today holds an **in-process lock**, which is correct for one process only. With several replicas it must become a database-level guard
   (a transaction with a row or advisory lock, or a reservation row), otherwise two replicas can each admit a run that together breach the ceiling.
5. **SQLite to Postgres** (a `DATABASE_URL` change in principle, NFR-13, unproven).
6. **Admission control and priority** in front of the queue, so a burst cannot starve interactive runs or blow the vendor limits.

### Where it is weak

- **It has never been load-tested.** The evaluation runs sequentially so latency is not distorted; I have no P95 under concurrency. That is the first thing I would measure.
- The cost model is built on 12 mainstream topics, one run each. Harder topics trigger more revisions and searches, so treat $227 a month as a floor-ish estimate, not a guarantee.
- Postgres, Redis, Docker and CI are not in place (T-42, T-50, T-51), and Langfuse tracing has never been verified against a live project (T-41).
- The hung-provider latency problem from question 2 matters more at scale: slow failovers hold concurrency slots.
- The per-token limits assume one shared token per client; there is no per-user quota (ADR-004).

### Likely follow-ups

- *What breaks first at 10 times the load?* Vendor rate limits and cost, then the single-process run cap, then SQLite's single writer.
- *How do you stop a runaway bill?* Four independent caps: per call (reservation), per run, per day, per month; each refuses before spending.
- *Why not build the distributed version now?* Single user, 50 runs a day, and no measurement showing it is needed. YAGNI, with the path written down.

---

## One-minute cheat sheet

| Question | The line to remember |
|---|---|
| 1. Multi-agent | Roles with different needs; typed shared state, not chat history; code owns routing. Measured: same accuracy as one agent, 2.4 times the cost; wins on verbatim quotes and abstaining. |
| 2. Fallback | Identical request, retry transient, circuit breaker, ordered failover, schema-validated on every provider. Proven with a bad key: 9 failovers, 1.5 times the cost. Hung providers are the weak spot. |
| 3. Tavily | Tavily picks URLs only; I fetch, clean, cap and tag the pages; the model sees page text, never snippets. |
| 4. Hallucination | Sources never come from a model; verbatim quote check (free, deterministic); critic; honest `(unverified)` flags. 100% verbatim quotes, 0.96 judged accuracy, with named gaps. |
| 5. Evaluation | Independent judge plus planted controls (47 of 47), confidence intervals with INCONCLUSIVE verdicts, a baseline, a versioned dataset. Missing: human labels and adversarial cases. |
| 6. Scale and cost | Layered caps (call, run, day, month). About $227 a month at 50 runs a day against $300; **web search is 43% of the bill**, so fewer searches is the biggest lever. Scale-out is designed, not built; never load-tested. |
