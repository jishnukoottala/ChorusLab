# ADR-003: Orchestration framework

- **Status:** Accepted
- **Date:** 2026-11-19
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-02, FR-05, FR-08, FR-09, NFR-02, NFR-13, BR-06
- **Depends on:** ADR-001 (the graph pattern). The workload profile and hard constraints are in that ADR.

## Context

ADR-001 chose a fixed graph: Planner, parallel Researchers, Writer and a bounded Critic loop. We now
need something to run it. The graph needs four things that are easy to say and tedious to build well:

- **Fan-out and join:** one researcher per sub-question, run in parallel, results merged (FR-02).
- **Checkpoint and resume:** an interrupted run continues from its last step without re-paying for
  finished work (FR-08, US-4).
- **Human in the loop:** pause after planning, wait for the user, continue (FR-09, BR-06).
- **Explicit, inspectable routing:** what runs next is code we can read and test (BR-05).

ADR-002 already fixes how models are called (our own gateway), so the framework must not insist on
owning the LLM client.

## Options considered

1. **LangGraph.** A graph runtime with a `Send` API for fan-out, pluggable checkpointers (SQLite, Postgres) and `interrupt()` for pausing.
2. **Hand-rolled asyncio state machine.** Our own loop, state object and persistence.
3. **CrewAI.** Role and crew abstractions on top of agent prompts.
4. **OpenAI Agents SDK.** Handoff-based agents from a model vendor.

## Scoring

**Criterion weights (derived from the workload profile)**

| Criterion | Driver | Weight | Rationale |
|---|---|---|---|
| parallel_fan_out | parallelism | 4 | Map sub-questions onto parallel researchers |
| checkpoint_resume | 6 - risk_tolerance | 4 | Resume interrupted runs without re-spending |
| human_in_the_loop | 6 - risk_tolerance | 4 | Plan approval before spending budget |
| explicit_control_flow | auditability | 5 | Routing is inspectable code, not prompts |
| provider_neutrality | update_frequency | 4 | Must work behind our own LLM gateway |
| scale_path | task_complexity | 5 | Growth to more agents and distributed workers |
| implementation_effort | cost_sensitivity | 3 | Engineering cost to build and maintain |

**Candidate scores (1-5) and weighted result**

| Rank | Candidate | parallel_fan_out | checkpoint_resume | human_in_the_loop | explicit_control_flow | provider_neutrality | scale_path | implementation_effort | Weighted | Gate |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | LangGraph | 5 | 5 | 5 | 4 | 4 | 5 | 3 | **4.48** (89.6%) | pass |
| 2 | Hand-rolled asyncio state machine | 4 | 2 | 2 | 5 | 5 | 2 | 2 | **3.21** (64.2%) | pass |
| 3 | OpenAI Agents SDK | 3 | 2 | 3 | 3 | 2 | 3 | 4 | **2.83** (56.6%) | pass |
| 4 | CrewAI | 3 | 2 | 3 | 2 | 3 | 3 | 4 | **2.79** (55.8%) | pass |

**Selected:** LangGraph

**Sensitivity:** robust: no +/-1 change to any workload score changes the winner.

Where each option loses: the hand-rolled machine is best on control flow and neutrality but would
make us rebuild checkpointing and approval from scratch (scores of 2 on both). CrewAI and the
OpenAI SDK are quick to start but hide or hand off control flow to prompts, which conflicts with
BR-05, and the SDK leans toward one vendor. All four pass the hard gates, so this decision is
decided on the weighted score alone.

## Decision

We use **LangGraph**, and we deliberately use only the parts that match our needs:

| Need | LangGraph feature used | Where |
|---|---|---|
| Parallel researchers | `Send` per sub-question, merged through state reducers | `route_after_approval`, `route_after_critic` in `graph/builder.py` |
| Resume | Checkpointer: `AsyncSqliteSaver` locally, `AsyncPostgresSaver` in production | `open_checkpointer` in `container.py` |
| Plan approval | `interrupt()` in `approval_node`, resumed by the run service | `graph/builder.py`, `service.py` |
| Explicit routing | Conditional edges calling plain functions over validated state | `graph/builder.py` |

We do **not** use LangChain chat models or agent abstractions. Models are called only through our
`LLMGateway` (ADR-002).

### Containment rule (this is what keeps the choice reversible)

LangGraph and `langchain_core` may be imported **only** by `graph/`, `container.py` and `service.py`.
Agents, tools, the LLM gateway and core utilities are plain async Python functions that know nothing
about the framework. This is enforced by
`test_orchestration_framework_is_confined_to_graph_container_and_service` in
`tests/unit/test_architecture.py`, so it cannot erode quietly. Replacing LangGraph later would mean
rewriting the graph module and the checkpoint wiring, not the agents.

## Consequences

**Positive**
- Resume and plan approval come from tested framework features instead of code we would have to write and trust.
- Routing stays in pure functions over state, which are unit-testable without any model.
- SQLite to Postgres is a configuration switch (`DATABASE_URL`), which supports NFR-13.

**Negative / costs we accept**
- A learning curve and subtle reducer semantics for parallel state merging.
- `langchain-core` comes in as a transitive dependency (locked at 1.8.3 alongside `langgraph` 1.2.22) even though we never use LangChain models. `service.py` imports one config type from it.
- Framework upgrades can change behaviour. Mitigation: the lockfile pins versions, upgrades go through the integration tests (happy path, bounded revision loop, approval interrupt and resume), and the containment rule limits the blast radius.
- Checkpoint state is stored in a separate SQLite file from the domain database to avoid writer-lock contention, which means two files to back up in local mode.

## Limits of this analysis

- Scores are one person's judgement, as in ADR-001. The sensitivity check perturbs workload scores only.
- The implementation-effort score (3) is a forecast. If the framework costs us more time than the hand-rolled alternative would have, the containment rule is the escape hatch.
- Checkpointing has been exercised on SQLite only. The Postgres saver is wired but not yet run in tests (backlog T-42).

## Validation and when to revisit

Revisit if any of these happen:
- a framework upgrade breaks resume or approval and we cannot fix it with a pin;
- we need behaviour LangGraph cannot express without working around it (for example distributed workers across machines);
- the Postgres checkpointer fails the T-42 verification.

## Related

- Code: `backend/src/research_team/graph/builder.py`, `container.py`, `service.py`
- Tests: `tests/integration/test_graph.py` (`test_plan_approval_interrupts_then_resumes`, `test_plan_rejection_ends_run_without_research`), `tests/api/test_api.py` (`test_failed_run_can_be_resumed_after_providers_recover`), `tests/unit/test_architecture.py`
- Other ADRs: ADR-001 (pattern), ADR-002 (LLM gateway)
