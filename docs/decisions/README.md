# Architecture Decision Records

Short documents that record *why* a significant decision was made, what else was considered, and what
it costs. Each ADR states its own limits and the evidence that would make us revisit it.

| ADR | Decision | Status | Scored matrix |
|---|---|---|---|
| [001](ADR-001-agent-architecture-pattern.md) | Fixed graph: Planner, parallel Researchers, Writer, bounded Critic loop. Code owns routing. Single agent kept as the baseline | Accepted | Yes |
| [002](ADR-002-llm-provider-strategy.md) | Own LLM gateway with per-vendor adapters; OpenAI primary, Anthropic fallback | Accepted | No (qualitative) |
| [003](ADR-003-orchestration-framework.md) | LangGraph, confined to `graph/`, `container.py` and `service.py` | Accepted | Yes |
| [004](ADR-004-browser-authentication.md) | Same-origin proxy with an httpOnly session cookie; the browser never holds the API token | Accepted | No (qualitative) |
| [005](ADR-005-claim-verification.md) | Deterministic quote grounding first, then an LLM entailment check | Accepted | No (qualitative) |
| [006](ADR-006-input-screening.md) | Deterministic input gate (injection patterns, content policy) blocks before any LLM call; flagged web pages are dropped | Accepted, implementation pending | No (qualitative) |
| [007](ADR-007-search-control.md) | Domain lists enforced in our code, absolute Tavily score floor, empty result shown to the user | Accepted (floor value provisional), implementation pending | No (qualitative) |
| [008](ADR-008-plan-review-loop.md) | Plan review always on for multi-agent runs; edits and notes go back to the planner, at most 3 rounds; 24 h expiry | Accepted, implemented | No (qualitative) |
| [009](ADR-009-report-check-and-followup.md) | Report check from critic verdicts plus code and one cheap relevance call, no score until calibrated; intent-steered output; bounded follow-up rounds with report versions | Accepted, not implemented | No (qualitative) |
| [011](ADR-011-roles-and-credits.md) | Admin role from `ADMIN_USER_IDS`; credits as an append-only per-person ledger on the existing reserve-and-settle rule; regular users get allow-listed responses and a progress-only stream | Proposed | No (qualitative) |
| [010](ADR-010-search-failover.md) | Search gateway: ordered failover from Tavily to a second provider (Exa proposed), breaker per provider, rank-aware merging | Proposed | No (qualitative) |
| [012](ADR-012-run-story-and-operational-metrics.md) | Run story projected from attributed events; operational metrics in narrow tables with no user text; admins by GitHub id, metadata only | Proposed | No (qualitative) |

## How the scored decisions stay honest

ADR-001 and ADR-003 are driven by `config/decision_matrix.yaml`. The tables inside them are generated, not typed:

```bash
uv run --project backend python scripts/decision_matrix.py
```

`backend/tests/unit/test_adr_matrix.py` fails if an ADR's tables differ from that output, and fails if a
matrix is added to the YAML without an ADR. To change a score, edit the YAML, regenerate, paste the new
tables into the ADR, and update the prose that depends on them.

## Writing a new ADR

Number sequentially, never reuse a number. Keep the sections: Context, Options considered, Decision,
Consequences (positive and negative), Limits of this analysis, Validation and when to revisit, Related.
Never edit an accepted ADR to hide a mistake: add a new ADR that supersedes it and update the status line of the old one.
Architectural rules that an ADR depends on should be enforced by a test (see `tests/unit/test_architecture.py`).
