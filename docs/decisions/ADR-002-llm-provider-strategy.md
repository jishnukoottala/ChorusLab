# ADR-002: LLM provider strategy: our own gateway, OpenAI primary, Anthropic fallback

- **Status:** Accepted
- **Date:** 2026-11-19
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-15, NFR-01, NFR-03, NFR-04, NFR-08, NFR-09, NFR-14
- **Related:** ADR-001 (many model calls per run), ADR-003 (framework must not own the LLM client)

## Context

One research run makes many model calls: a plan, one extraction per sub-question, a draft, a critic
pass and possibly revisions. Several of them run in parallel. That creates five problems that every
call site would otherwise have to solve on its own:

1. **Spend control (NFR-01).** The budget must be checked **before** each call and must be safe
   when parallel researchers call at the same time. Checking after the call is too late.
2. **Reliability (NFR-03, NFR-04).** Providers time out, return 5xx, rate-limit and occasionally
   return invalid JSON. A run should survive that, and should not keep hammering a provider that is down.
3. **Provider independence (NFR-14).** Models, prices and providers change often (`update_frequency` is 4/5 in the workload profile).
4. **Traceability (NFR-09).** Every call must produce tokens, cost and a trace event in one consistent shape.
5. **Structured output.** Agents exchange schema-validated objects, so invalid output must be
   handled in one place, not in every agent.

## Options considered

This decision is **not scored with the matrix**. The criteria are mostly pass/fail requirements
(budget before the call, failover with an identical request) rather than trade-offs between
weighted goals, so a numeric score would add false precision. The comparison below is qualitative.
We did not benchmark the alternatives.

| Option | What it gives | Where it falls short for us |
|---|---|---|
| **A. Call one vendor SDK directly** from each agent | Simplest start | No failover; budget, retry and tracing logic duplicated at every call site (violates DRY); vendor lock-in in every agent |
| **B. Framework chat-model abstractions** (for example LangChain chat models) | Provider switching built in | Ties model calls to the orchestration framework, which ADR-003 deliberately keeps out of agents; budget reservation and our event shape still have to be added around it |
| **C. A third-party multi-provider proxy library** | Failover and retries off the shelf | A new dependency for a two-provider need; we would still wrap it for pre-call budget reservation, our trace events and structured-output repair, so the wrapper is most of the work anyway |
| **D. Our own thin gateway with one adapter per vendor** | Exactly the five behaviours above, in one place, tested offline | We write and maintain it (about 430 lines including adapters) and must keep prices current |

## Decision

We build **option D**: an `LLMGateway` (`llm/gateway.py`) in front of small per-vendor adapters
(`llm/adapters/`). **OpenAI is the primary provider and Anthropic the fallback**, in the order given by
`LLM_PROVIDER_ORDER`. Agents depend only on the gateway and a provider-neutral `LLMRequest`.

What the gateway guarantees on every call:

| Behaviour | Detail |
|---|---|
| Budget reserved before the call | Worst-case tokens and cost are reserved atomically, then settled with real usage. Failed attempts are still charged because the vendor may bill them (NFR-01) |
| Ordered failover with an identical request | If a provider fails, the same request goes to the next one (NFR-04) |
| Circuit breaker per provider | An unhealthy provider is skipped until a cooldown passes (default: 3 failures, 30 s) |
| Rate limit and concurrency cap per provider | Token bucket per minute plus a semaphore (NFR-08) |
| Bounded retries and a hard timeout | Exponential backoff with jitter on transient errors only (NFR-03) |
| Tier routing | Agents ask for a `STRONG` or `FAST` tier; each provider maps tiers to its own models |
| Structured output | Pydantic validation with one repair attempt, then failover |
| One trace shape | Each call emits an `llm_call` event (tokens, cost, latency) and a Langfuse generation; each failover emits `llm_failover` |

Adding another provider is one adapter plus one entry in `PROVIDER_BUILDERS` (`llm/factory.py`), with no change to agents.

### Rules that keep the abstraction honest

- Vendor SDKs (`openai`, `anthropic`) are imported **only** inside `llm/adapters/`. Enforced by `test_vendor_sdks_are_imported_only_inside_adapters`.
- Agents never import adapters. Enforced by `test_agents_never_import_adapters_directly`.
- Prices live in one file, `config/pricing.yaml`. A model missing from it is billed at a deliberately **pessimistic** rate so the budget guard over-counts rather than under-counts.

## Consequences

**Positive**
- A provider outage degrades a run instead of failing it, and the failover is visible in the trace.
- No agent contains retry, budget or vendor code, so agents stay small and testable with a scripted fake provider (this is how the 82 backend tests and the browser tests run with no network and no cost).
- Swapping or adding a provider, or changing model tiers, is a configuration or adapter change.

**Negative / costs we accept**
- We own about 430 lines of infrastructure code that a library might have provided. This is the price of getting pre-call budget reservation and one trace shape exactly right.
- **The price table is maintained by hand.** `config/pricing.yaml` carries an `as_of` date and a warning to re-check vendor pricing. Stale prices make cost reports wrong; the pessimistic default for unknown models limits the damage but does not remove it.
- Failing over changes the model mid-run, so answer quality can differ between a run served by the primary and one served by the fallback. The evaluation harness should report quality per provider (see backlog T-30).
- Structured-output support differs by vendor (OpenAI response formats versus an Anthropic forced tool call). The adapters hide this, but each new vendor needs its own adapter tests.

## Limits of this analysis

- The comparison is qualitative and the alternatives were not benchmarked. Option C in particular may cover more of our needs than we assumed.
- **Neither provider has been called with a real key yet.** Adapters are tested against mocked HTTP responses (`tests/unit/test_adapters.py`) and the gateway against a scripted fake. First live verification is backlog T-40.
- The model names and prices in `config/pricing.yaml` were not re-verified against vendor pages when written.

## Validation and when to revisit

- After the first live runs (T-40), compare measured cost per run with the estimate and correct `config/pricing.yaml`.
- Revisit if we add three or more providers, or if maintaining adapters starts to cost more than adopting a proxy library would (then reconsider option C behind the same `LLMProvider` interface, which keeps agents untouched).

## Update 2026-11-20: Gemini added, and a per-run provider pin

Trigger: we wanted a third vendor, and a way to run against a single chosen vendor. This was the first real
use of the "one adapter plus one registry entry" promise above, and it held.

- **`gemini` is a third provider** (`llm/adapters/gemini_adapter.py`), last in the default failover order. It
  uses plain `httpx` against the REST API, so there is no new vendor SDK. The key goes in an `x-goog-api-key`
  header, never the URL. Keys: `GOOGLE_GEMINI_API_KEY`, `GEMINI_MODEL_STRONG`, `GEMINI_MODEL_FAST`.
- **Thinking tokens.** Gemini 3 models reason before answering. Those tokens count against `maxOutputTokens`
  and are billed as output, so the adapter adds 2,048 tokens of headroom (otherwise long JSON is cut off) and
  reports them in `tokens_out`. Consequence: a call can exceed the `max_output_tokens` the budget guard
  reserved by up to that headroom. The settled cost is always the real one, so the cap still holds after each call.
- **Per-run pin.** `POST /api/runs` accepts `llm_provider` (`openai`, `anthropic`, `gemini`, or omitted for the
  automatic chain). A pinned run uses **only** that provider and never fails over, because falling through
  to a slow or unavailable vendor costs minutes of timeouts. It is stored on the run (`runs.llm_provider`), so a
  resumed run keeps it. A provider with no key is rejected with 422. The UI offers a dropdown built from
  `/api/system/status`, and remembers the last choice.
- **Defaults chosen by measurement, not preference.** On 2026-11-20, `gemini-3.8-flash` took about 55 s for
  a trivial prompt (timeout and "high demand" errors) while `gemini-3.1-flash-lite` took 2.3 s, and
  `gemini-3.1-pro-preview` returned a quota error on the free-tier key. Both tiers therefore default to
  flash-lite. Gemini 2.5 models are listed but return 404 for new keys.
- **Unverified prices.** The Gemini 3.x entries in `config/pricing.yaml` are pessimistic estimates, not vendor
  list prices.
- **Not yet proven:** quality. Gemini has not been through the evaluation harness, so no claim is made that
  it matches OpenAI's 0.96 citation accuracy.

## Related

- Code: `backend/src/research_team/llm/` (`gateway.py`, `factory.py`, `pricing.py`, `adapters/`), `config/pricing.yaml`
- Tests: `tests/unit/test_gateway.py` (failover, circuit breaker, budget reservation, timeout), `tests/unit/test_adapters.py`, `tests/unit/test_architecture.py`
