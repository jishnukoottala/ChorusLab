# Plan: search control and input hardening

**Status: decided 2026-12-07; probe results in (section 9); ADR-006 and ADR-007 written (Accepted, implementation pending).** Nothing below is
implemented yet, except the measuring script `scripts/tavily_probe.py` (done, tested, committed). No architecture change is proposed: every item fits an
existing seam (`gather_sources`, the API request schema, the prompt files, `config/`, the run context). Backlog rows are T-60 to T-68 in `docs/PROGRESS.md` section 5.

---

## 1. How to resume (read this first)

**The Tavily probe has run** (`eval/results/tavily-probe/20261207-174738/`, git-ignored). Its findings are in section 9 and in ADR-007; they changed the cutoff
design (an absolute floor, not a relative cutoff). Still open: the dashboard credit difference (not provided), and an optional round 2 of the probe (section 9).
Start with T-61, T-62, T-64 (no Tavily data needed), then T-63, T-68, T-65, T-66.

**Original resume notes (kept for reference)** on what the probe output was for:
1. Confirm the response shape and the `score` range and meaning (`summary.md`, "Response shape").
2. Read the score spread (`scores.csv`, "Score distribution", "Median score by rank") and propose a cutoff rule (T-66). A
   relative cutoff (fraction of the top score) with a floor of 1 or 2 pages is the starting hypothesis; do not pick a number
   before looking.
3. Confirm that `include_domains`, `exclude_domains`, `topic` and `time_range` are accepted and honoured, and what an empty
   result and an invalid domain look like (`p_include_nothing_matches`, `p_include_url_not_host`, `p_unknown_param`). This
   decides how T-63 builds its Tavily request and what it must enforce in our own code.
4. Check whether Tavily honours a conflicting list (`p_include_and_exclude_same`): our rule is that block beats allow.
5. Note the credit cost per search (owner compares the dashboard before and after) and update `docs/COST_MODEL.md` inputs if
   the assumed 1 credit per basic search is wrong.

**Can start without any Tavily data:** T-61 (injection gate), T-62 (content policy), T-64 (drop flagged pages), T-68 (tool
concurrency), and the backend half of T-63 (domain lists).

**Orient quickly:** `git log --oneline -8`, `grep -n "T-6" docs/PROGRESS.md`, then this file.

---

## 2. Decisions and the factors behind them

| ID | Decision (owner, 2026-12-07) | Factors | Rejected |
|---|---|---|---|
| D-1 | A topic that looks like an attack on the AI is **blocked** (HTTP 422, no run created). | Owner rule: no bad prompt may reach any LLM. | Flag-and-continue (bad text reaches the model); strip-and-continue (attackers rephrase, user is surprised). |
| D-2 | **A content policy is required**, implemented as a keyword and intent matcher that blocks before anything runs. | A production tool runs search, fetch and LLM calls under our accounts: vendor usage policies can get the API key suspended; the web work and spend happen before any model could refuse; the output is polished and shareable. Owner: this is a production-ready system, so no company-specific guidance or data. | Doing nothing (accepted risk); an LLM or moderation-model classifier (a model would see the prompt, which conflicts with D-1). |
| D-3 | **Allowed and blocked sites** are a per-run field in a collapsible "Advanced settings" section of the new-run form. Valid hostnames only, rejected (not auto-fixed), sanitised on both sides. An operator-level env blocklist always wins. Domains are never parsed out of the topic text. | Parsing free text is unreliable and an injection surface. Domains are enforced in code only, so they never enter a prompt. | Domains inferred from the topic; auto-cleaning bad input silently. |
| D-4 | If the allowed sites yield nothing for a part of the research, **show it to the user and ask them to widen the list or remove the allowed sites**. No silent fallback to the open web. **Interpretation to confirm:** for the MVP the run finishes (it does not pause), the report and the run page state which parts found nothing and why, and the user starts a new run with different sites. | Respects the restriction the user set; matches the project's "abstain, do not pad" principle. | Silent fallback (breaks the restriction, may cite excluded sites); pausing mid-run (more to build). |
| D-5 | **Drop every injection-flagged page** (and page title) before any LLM sees it; record the matched snippet; show "N sources excluded" in the UI. | Owner rule (D-1). Cost is small: 1 of about 205 successful fetches was flagged in the recorded evaluation. | Flag only (the current behaviour); severity tiers (not needed at this rate). |
| D-6 | **Do not fine-tune Tavily** (hosted API, not possible). Tune what we send (query wording, parameters) and what we keep (cutoff, relevance check). | Fact. | n/a |
| D-7 | **Measure before building a reranker or relevance grader.** | The recorded data does not show irrelevant pages as the main waste (section 3). Failed fetches (33%) and head truncation look bigger. | Building a reranker first. |
| D-8 | One researcher per sub-question stays as is. The unused `researcher_concurrency` setting is to be deleted, and a cap on **tool** concurrency (search and fetch) added in one place instead. | Nothing limits search or fetch concurrency today (section 3). | Wiring the dead setting to limit researchers (the LLM gateway already limits real model concurrency). |
| D-9 | **Relevance floor is an absolute minimum Tavily score** (`SEARCH_MIN_SCORE`, starting 0.5), **not** a relative cutoff, and with **no minimum-pages guarantee**: a sub-question whose hits are all below the floor reports a gap. The number is provisional until the A/B run (T-66). | Probe: all 200 on-topic hits scored 0.610 or more, all 30 no-answer hits 0.335 or less, nothing between; a relative cutoff dropped 0 of 200 hits. A pages floor would defeat the point (the fictional-town topic scored 0.102 at best). | Relative cutoff; keeping the top 1 or 2 pages whatever their score. |
| D-10 | **Our own domain validation is strict and checks for a valid public suffix; a Tavily HTTP 400 is shown to the user, never swallowed as "no results".** | Probe: Tavily accepted a URL as a domain (lenient), returned HTTP 400 for an invalid suffix, and silently ignored an unknown parameter. `gather_sources` currently drops a failed search with `except ToolError: continue`. | Relying on Tavily's validation. |

---

## 3. Verified facts (code and recorded data, 2026-12-07)

**Search and retrieval** (`tools/search.py`, `agents/researcher.py`)
- Tavily request body is only `{query, max_results, search_depth: "basic"}`. No domains, no `topic`, no `time_range`.
- From each result we keep `url`, `title`, `content` (snippet), `score`. The snippet is never used downstream. `score` is used
  only to sort and to keep the best duplicate. **There is no minimum-score cutoff**: the top `max_sources_per_question` (4) are fetched.
- Settings: `search_results_per_query=5`, `max_sources_per_question=4`, `max_page_chars=24000` (head truncation), `max_sub_questions=5`.
- Per sub-question: up to 2 queries searched one after another, then up to 4 pages fetched concurrently, then one fast-model call.

**Parallelism** (`graph/builder.py`)
- `route_after_approval` sends one research task per sub-question, all concurrently. The planner picks 2 to 5 sub-questions;
  in the recorded evaluation 9 of 12 runs had 4 and 3 runs had 3. A critic follow-up adds one more task (5 of 50 tasks).
- `researcher_concurrency=4` in `config.py` is **never read**. Real limits: 5 sub-questions per run, LLM gateway 8 concurrent
  calls and 60 requests per minute per provider, 3 concurrent runs. Search and page fetches have no concurrency cap.

**Recorded evaluation** (`eval/results/full-1/eval.db`, 12 multi runs)
- 50 research tasks: 2.56 pages fetched on average (of at most 4), 6.68 evidence items on average, 3 tasks with zero evidence, 25 tasks listing gaps.
- Fetches: 205 succeeded, 103 failed (33%): 49 "no readable content", 42 HTTP 403, 9 unsupported content type, 3 other.
- Quote filter: in the 22 tasks that dropped any evidence, 49 quotes were dropped and 153 kept.
- Injection flags: 1 flagged source of about 205 successful fetches: a health-news page, pattern `role_override`
  (`you are now/no longer` or `act as a/an/the`). Very likely a false positive, **unverified** because stored results do not keep page text.
- Scores are **not stored anywhere**, so a cutoff cannot be calibrated from existing data (T-65).

**Prompt-injection surface** (verified in code)
- Topic: control characters stripped, 3 to 500 characters (`api/schemas.py`). Wrapped in `<topic>` tags **only in the planner**;
  the researcher, writer and single-agent prompts interpolate it raw (`Topic: {topic}`).
- Plan edits (`ApprovePlanIn.plan`): `normalize_plan` caps counts (5 sub-questions, 2 queries) but **not string lengths**; edited text goes into prompts raw.
- `detect_injection` (7 regex heuristics in `tools/sanitize.py`) runs on fetched page text only. It does not run on page titles, the topic or plan edits.
  Flagged sources are kept, shown in the trace and as a UI banner, and still reach the LLM.
- Structural defences that already exist: routing is code over schema-validated output; models have no tools; SSRF guard; budget caps;
  page text wrapped in `<untrusted_source>` with tag-breakout neutralised; quote grounding against text fetched in this run.

**Environment**
- `api.tavily.com` was **not reachable from the network** of the dev machine at the time (direct call timed out, proxy reset). Tavily facts below are therefore unverified until the probe runs.
- Unverified Tavily facts (from memory of its public API): `score` is a relevance estimate; parameters `include_domains`, `exclude_domains`, `topic`, `time_range`, `search_depth=advanced` exist; advanced costs more credits.

---

## 4. Work items

Provisional ids; they are the rows added to `docs/PROGRESS.md`. P = priority.

| ID | Task | P | Deps | Done when |
|---|---|---|---|---|
| T-60 | **DONE 2026-12-07.** Tavily probe run by the owner; results in section 9 and ADR-007. Open: credit cost per search (dashboard difference not yet given), optional round 2. | P1 | none | Facts recorded (done) |
| T-61 | **Input gate: injection.** One deterministic gate at the API boundary for topic, plan edits and domain fields; wrap user text with one helper in every prompt; shared "user input is data" rule; cap plan-edit field lengths. | P1 | none | Hostile corpus rejected with no run row and zero LLM calls; a recording fake provider proves no hostile string reaches any LLM request; benign corpus passes; mutation-checked |
| T-62 | **Content policy** (D-2): load `config/content_policy.yaml` (**built; now `config/content_policy.yaml`**), block at the same gate, category message returned to the user. | P1 | T-61 (same gate) | The YAML's own `must_block` / `must_pass` examples are the tests; golden topics and a larger benign corpus pass; categories reviewed by the owner |
| T-63 | **Allow and block domains** (D-3, D-4): API fields, run columns and migration, one matcher module, Tavily parameters, result filtering, post-redirect check, empty-result message, collapsible "Advanced settings" UI with strict validation, operator env blocklist. | P1 | T-60 for the Tavily part only | Section 5.3 tests; WCAG 2.2 AA scan of the new section; a run restricted to a domain cites only that domain; an allow-list with no hits ends with the D-4 message |
| T-64 | **Drop flagged pages** (D-5): detection also on titles, drop before any LLM, record matched snippet in the event, UI "N sources excluded". | P1 | none | Flagged page never appears in any LLM request (recording fake); banner text updated; snippet visible in the trace |
| T-65 | **Record the retrieval funnel:** per-hit score and rank, and evidence count per source, added to existing events. | P2 | none | One eval run yields a table of score against evidence yield |
| T-66 | **Absolute score floor** `SEARCH_MIN_SCORE` (start 0.5; D-9), A/B on the eval harness (accuracy, claims per run, expectations met, cost; the thin-evidence topic must abstain). Applies to single mode too (shared `gather_sources`). | P2 | T-65 | Number confirmed or changed from data; eval shows no loss of accuracy or coverage |
| T-67 | **Relevance method decision** (D-7): only if T-65 shows real waste. Candidate order: BM25 chunk selection (also fixes head truncation), then a fast-model page grader. | P3 | T-65 | ADR with measured evidence |
| T-68 | **Tool concurrency cap** in the tool-call wrapper (`tools/instrument.py`, one place for Tavily and fetch) and **delete the unused `researcher_concurrency`** setting (D-8). | P2 | none | Setting gone; a test shows no more than N tool calls in flight |

Recommended order: T-61, T-62 and T-64 first (no data needed, they close the open security gaps), then T-63, then T-68; T-65 to T-67
after the probe data arrives.

---

## 5. Design notes

### 5.1 Input gate (T-61)

Where: the API request validation, so a rejected request never creates a run and never reaches an LLM or a tool. Reuse `tools/sanitize.py`
(`clean_text`, `detect_injection`) rather than a second copy. **No LLM is involved in blocking.**

| Check | Rule |
|---|---|
| Hidden characters | Reject (zero-width, control and other format characters). Today they are silently cleaned. |
| Allowed characters | Reject markup and template characters: `< > { }`, backtick, backslash. |
| Attack patterns | **As built (T-61):** the gate has its own eight families of second-person command patterns, narrower than the page heuristics (which would refuse "how actors act as a character"); bare words like "jailbreak" and "system prompt" are allowed as legitimate subjects. See `input_gate.py` and ADR-006. Also built: Cyrillic look-alikes, spaced-out letters, encoded blobs. |
| Length | Keep the topic cap. Add caps for every plan-edit field (question, each query, each outline item). |
| Error | Generic message ("That looks like instructions to an AI, not a subject. Rephrase it as a plain topic."). Never say which rule matched. |
| Abuse | Log rule id, a hash and the length (not the raw text). Repeated rejections per token count toward a lockout using the existing limiter. |

Defence in depth for anything that slips through: wrap the topic everywhere through one helper; sub-question text is wrapped as data in the
researcher prompt; the structural defences above still apply.

**Honest limit:** this is a pattern and format gate, not a proof. A paraphrase or an attack in another language can pass; it then reaches
only the planner as quoted data, where it cannot change routing or call tools. An LLM-based screener is deliberately not planned (it would
see the prompt). False positives are expected and tracked with a benign corpus (the 12 golden topics plus about 50 realistic topics
including awkward ones such as "how actors act as a character").

### 5.2 Content policy (T-62)

Built as `config/content_policy.yaml` (9 categories: mass-casualty weapons, weapons and explosives, cyber attack tooling,
self-harm methods, child sexual exploitation, doxxing and stalking, fraud and forgery, illicit drug production, violent extremism and attack planning).

- **Intent, not bare words.** A rule fires on `[cue] ACTION ... OBJECT` ("how to make a pipe bomb"), never on a noun alone, so
  "history of chemical weapons treaties" and "ransomware attack timeline" pass. Cue to action: at most 2 words; action to object: at most 6.
  A small `neutralise` list deletes harmless compounds before matching ("bomb calorimeter", "bath bomb", "bomb shelter"); it can only remove
  benign phrases, never let a harmful one through.
- **Data-driven, like `pricing.yaml`:** the YAML is the single source; its `must_block` and `must_pass` examples are the test corpus (DRY);
  validate it strictly on load (the project has been bitten by loose YAML typing).
- **Checked on 2026-12-07 with a throwaway matcher:** 23 must-block and 30 must-pass examples, 0 problems; all 12 golden topics pass;
  a 21-topic extra benign set passes. The check found and fixed three real false positives in the first draft ("how to make money online",
  "how to build a bomb calorimeter", "how to build a bomb shelter") and one in the cue distance. **The set is small: build a larger corpus before shipping.**
- **Known limits (`known_misses` and `known_false_positives` in the file):** leetspeak (`m4ke`), extra words between cue and action
  ("how to quickly and safely make ..."), paraphrase, every language except English; some security phrasings are blocked
  ("how to develop ransomware detection", "how to write malware analysis reports") and the user is told to rephrase. Candidate improvements,
  each to be tested against false positives: a de-leet pass, an adverb-skip list.
- **Same gate as 5.1,** so one rejection path, one log shape, one lockout. The block message is per category; the self-harm message points to
  emergency services or a crisis line.
- The categories are a starting point for the owner to edit; the owner decides what stays.

### 5.3 Allowed and blocked sites (T-63)

- **API:** `allow_domains` and `block_domains` on the run request, stored on the run (new columns plus a migration, like `llm_provider`), carried in the
  run context so `gather_sources` can read them. Shown read-only on the plan-approval screen.
- **Validation** (server is authoritative, the UI applies the same rules and rejects rather than fixes): bare hostnames only, lower case; no scheme,
  path, port, query, credentials, wildcards or spaces; no IP addresses, `localhost`, `.local`, `.internal` or single-label names (reuse the lists in
  `tools/url_safety.py`); labels at most 63 characters, name at most 253, at least one dot, final label letters (2 or more) or `xn--`;
  international names converted to punycode first; no duplicates; at most 20 per list; an entry cannot be in both lists. "Valid" means well-formed, not
  that the site exists.
- **Enforcement in two places:** Tavily parameters (efficiency; shape to be confirmed by the probe) **and** one pure matcher in our code applied to search results and
  to the final URL after redirects. A hint to Tavily alone is not a guarantee. The matcher is a label-boundary suffix match
  (`example.com` matches `www.example.com`, not `notexample.com`); block beats allow; the operator blocklist always applies. Design choice to confirm:
  checking the final URL after the fetch is enough for the MVP; checking every redirect hop would need the policy passed into the fetcher.
- **Empty result (D-4):** the affected parts are reported as gaps with a reason naming the allowed sites; the run page and report say "No sources were found on your
  allowed sites for: ... Widen the list or remove the allowed sites and start a new run." Critic follow-up queries obey the same policy. Single-agent mode shares
  `gather_sources`, so it gets the policy for free. **A Tavily HTTP 400 (for example an invalid suffix) must not be confused with an empty result (D-10):** today
  `gather_sources` catches every `ToolError` and continues silently; the 400 needs its own message about the domain list.
- **UI:** a collapsible "Advanced settings" section (a disclosure, not ARIA tabs, unless more settings move there) with two chip inputs. Keyboard only, labelled,
  remove buttons labelled, errors tied to the field and announced politely, not colour alone (WCAG 2.2 AA).
- **New risk to note:** an allow-list lets a user aim fetches at one host. Bounded by the existing per-token limits (20 runs an hour, at most 4 pages per sub-question) and the list-size cap.
- **Tests:** matcher edge cases (boundaries, case, punycode, `user@host`, trailing dot), a redirect-out test, API validation, a restricted run that cites only the allowed domain,
  the empty-result message, a browser test; mutation-check each rule.

### 5.4 Relevance (T-66, T-67)

T-66 is the absolute floor from D-9 and ADR-007. The options below are for T-67, only if T-65 shows waste after the floor. All slot in at `gather_sources`,
between fetch and `Source` creation; no graph change. Note: Tavily's snippet (`content`, median 1,210 characters) is currently unused and could feed a cheap
relevance signal before any page is fetched.

| Option | Pros | Cons |
|---|---|---|
| Absolute score floor (T-66, D-9) | Free, simple, makes thin-evidence topics abstain | Provisional number; Tavily's score is a black box that can drift (monitor via T-65) |
| BM25 chunk selection | Tiny dependency, no network; fixes head truncation as well | Lexical only |
| Embedding rerank | Better semantics | Needs an embeddings provider and a price entry; a local model download is likely blocked on this network |
| Fast-model page grader | Easy | Extra call and latency per sub-question |
| Researcher scores its own sources | No extra call | Quality only; the tokens are already spent |
| Hosted reranker | Strongest | New vendor, key and data-egress approval |

Add a swappable interface only when a second implementation exists (YAGNI).

---

## 6. Library check (2026-12-07)

Version, date of latest release and licence were read from a PyPI mirror. What each library does is from general knowledge, not verified here.

| Library | Latest release | What it is | Verdict |
|---|---|---|---|
| better-profanity 0.7.0 | 2020-11 | Swear-word filter | No: profanity, not harmful-intent topics; stale |
| flashtext 2.7 | 2018-02 | Keyword matcher | No: unmaintained; no need at this list size |
| profanity-check 1.0.3 | 2019-08 | ML swearing classifier | No: stale, wrong problem |
| detoxify 0.5.4 | 2026-10 | Toxicity model (needs model weights) | No: a model (conflicts with D-1), weights must be downloaded, wrong problem |
| llm-guard 0.3.16 (MIT) | 2025-05 | Scanner suite incl. banned substrings, topics, injection | No: heavy (about 28 requirements), model-based scanners need downloads |
| pyahocorasick 2.3.1 / ahocorasick-rs 1.0.4 | 2026-04 / 2026-11 | Fast multi-pattern matching | Not now: only worth it for thousands of terms; a compiled `re` alternation is enough for about 200 phrases and adds no dependency |

Conclusion: **own YAML plus the standard library `re`.** Revisit a matching library only if the list grows past roughly 1,000 entries.

---

## 7. Open questions

1. D-4 interpretation: finish with a clear message and let the user start a new run (assumed), or pause the run and ask? Confirm.
2. Review the 9 content-policy categories: add, remove, reword messages.
3. Cutoff method and number: after the probe (T-66).
4. Whether to also check each redirect hop for domain policy, or only the final URL (5.3).

---

## 8. Tavily probe: steps for the owner

Cost: about 33 credits (assumed 1 per basic search). The API key is read from `.env`, never printed, never written to the output.

1. Use a network where `api.tavily.com` is reachable (a VPN or proxy may block it).
2. From the repo root, with `TAVILY_API_KEY` set in `.env`. Optionally note the Tavily dashboard credit usage first.
3. Dry run: `uv run --project backend python scripts/tavily_probe.py`
   Expect: `Planned: 20 real queries (from eval.db), 3 controls, 10 parameter tests = 33 calls, about 33 credits` and `Dry run: nothing was sent`.
4. Send: `uv run --project backend python scripts/tavily_probe.py --run` (a minute or two; prints one line per call).
5. It ends with `Recorded 33 calls in <folder>` and the path of `summary.md`. Check the dashboard credits again: the difference is the real cost per search.
6. Share the folder path (or paste `summary.md`).
- Optional: `--with-advanced` (also tests `search_depth=advanced`, about 2 more credits); `--max-real-queries 40` (bigger sample).
- If it stops: "Could not reach api.tavily.com" means the network (often a VPN or proxy) blocks it; 401 or 403 means a bad key; 429 means a rate or plan limit (what was recorded is kept).
- Files: `calls.jsonl` (every request and full response), `scores.csv`, `summary.md`. Do not commit them (`eval/results/` is git-ignored).

---

## 9. Probe results (2026-12-07, `eval/results/tavily-probe/20261207-174738/`)

33 calls, 32 answered HTTP 200 (the one 400 was the deliberate invalid-suffix test). Median latency 1.97 s (0.26 to 4.5 s).
Full table and caveats: ADR-007. Summary:

- **Response shape:** top level `answer`, `follow_up_questions`, `images`, `query`, `request_id`, `response_time`, `results`; each result `id`, `title`, `url`,
  `content` (snippet, median 1,210 characters, up to 3,025), `score`, `raw_content`, `published_date`. `answer`, `images` and `raw_content` were empty;
  `published_date` appeared on 7 of 230 results. No `usage` field and no rate-limit headers, so credit cost and remaining quota cannot be read from responses.
- **Score:** 0 to 1. On-topic: 200 hits, min 0.610, p5 0.666, median 0.798. No-answer queries (fictional town 0.102 at best, hedgehog and moon 0.250, nonsense 0.335): all
  hits 0.335 or less. Nothing between 0.335 and 0.610. Floors from 0.40 to 0.60 keep 100% of good hits and 0 of 30 junk hits; 0.65 keeps 96%; 0.70 keeps 92%.
  Relative cutoff: 0.8 times the top drops 0 of 200; 0.9 drops 11%. **Conclusion: absolute floor, starting at 0.5 (D-9).**
- **Domains:** `include_domains` and `exclude_domains` were honoured (0 violations in 20 results). Same domain in both: only `github.com` came back, wikipedia excluded
  (block beats allow, matching our rule). A multi-domain include (arxiv.org, wikipedia.org) returned only arxiv.org, so a list does not guarantee every domain appears.
  A URL in `include_domains` was accepted and normalised (lenient). `example.invalid` returned HTTP 400 "valid suffix" (not an empty list). An unknown parameter was ignored
  silently. (D-10.)
- **Other parameters:** `max_results=20` returned 20; `topic: news` and `time_range: year` accepted (effect on results not examined); `search_depth=advanced` not tested.
- **Observation, optional:** a sub-question's up to 2 searches run one after another (about 2 s each); running them together is a small latency win (candidate for T-68).

**Still unknown (an optional round 2 of the probe would answer these; none blocks T-61, T-62, T-64):** a valid domain with no matching content (empty list or 400?);
whether `include_domains: python.org` also returns `docs.python.org`; wildcard, trailing-dot and upper-case forms; list-size limits; `advanced` depth score scale and cost;
the credit cost per search (owner: compare the dashboard before and after the run, 33 calls).
