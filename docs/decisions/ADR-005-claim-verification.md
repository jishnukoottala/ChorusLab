# ADR-005: Claim verification: deterministic quote grounding first, then an LLM entailment check

- **Status:** Accepted
- **Date:** 2026-11-19
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-03, FR-04, FR-05, FR-06, NFR-05, NFR-11, BR-01, BR-02, BR-03, BR-05
- **Related:** ADR-001 (code owns routing; this is the rule it points to)

## Context

The product promise is a report where each claim can be trusted and checked. The obvious design is to
ask a second model "is this claim supported?" That has a flaw: a model grading another model's
output is **circular**. It shares the same blind spots, it can be fooled by the same fluent
nonsense, and it spends tokens even on claims that cite a source which never said anything of the kind.

The most damaging failure for this product is a **fabricated or misattributed citation**: a
confident sentence, a plausible-looking reference, and no support in the source. We want that class of
failure caught cheaply, deterministically and before any model is asked for an opinion.

## Options considered

This decision is **not scored with the matrix**; it is a design choice about how verification works,
compared qualitatively.

| Option | Strength | Weakness |
|---|---|---|
| **A. LLM-only critic** | Can judge meaning and overstatement | Circular; cannot reliably detect an invented quote; costs tokens on every claim; verdict quality is only as good as one model call |
| **B. Deterministic check only** (the quote appears in the source) | Free, repeatable, catches fabrication and invented sources | A real quote can still be used to claim something it does not say; cannot judge entailment or overstatement |
| **C. Hybrid: deterministic first, then an LLM entailment check on what passed** | Cheap filter removes fabrications; the model only judges meaning on text that provably exists | Two stages to maintain; inherits the weaknesses of both where they overlap (see Limits) |
| **D. A human reviews every claim** | Best accuracy | Does not scale. Human review is used only for the *plan*, before spending (FR-09) |

A fifth possibility, a dedicated entailment model instead of a general LLM, was **not evaluated**.

## Decision

We use **option C**. The Writer must output **structured claims**, each with citation ids and a
**verbatim supporting quote** taken from the evidence. Verification then runs in two stages
(`agents/verification.py`, `agents/critic.py`):

**Stage 1: deterministic grounding, zero tokens.**
- A claim with no citation fails (BR-01). A claim citing a source id that was not fetched in this run fails (BR-02).
- Otherwise the quote must be found in the full text of a cited source. Both are normalised (lowercased, punctuation removed) and matched exactly, falling back to a fuzzy match (`rapidfuzz` `partial_ratio` at 90 or higher). Quotes shorter than 12 characters never match.
- Failures are marked `unsupported` immediately, with the reason, **without calling a model**.

**Stage 2: LLM entailment on the survivors.**
- Only claims that passed stage 1 are sent to the strong-tier model, each with the text window (600 characters either side) around its matched quote, wrapped as untrusted data.
- The model returns a schema-validated verdict per claim: `supported`, `unsupported` (contradicted or overstated) or `insufficient_evidence`, with a one-sentence reason, plus up to 3 follow-up search queries.
- If the model skips a claim, the claim defaults to `unsupported`. The system fails conservatively.

The same grounding check also runs earlier, inside the Researcher: evidence quotes that are not actually in the
source they name are dropped before the Writer ever sees them (`evidence_filtered` trace event).

**Routing is code, not the model (BR-05).** `unsupported` claims go back to the Writer; `insufficient_evidence`
triggers one targeted round of extra research; both stop after `MAX_REVISIONS`, after which the report is published with
the unverified claims flagged (BR-03). Verdicts are an enum, so nothing in fetched text can steer what runs next.

## What "supported" means

> **"Supported" means the cited source says this. It does not mean the claim is true.**

The system verifies *faithfulness to sources*, not truth in the world. If a fetched page is wrong, outdated or
misleading, a claim that faithfully quotes it will be marked supported. The report therefore presents verification as
"N of M claims were verified against their cited sources" and lists each source for the reader to judge.

## Consequences

**Positive**
- Fabricated quotes and invented citations are rejected for free, before any model is asked (proved by `test_fabricated_quotes_are_rejected_without_llm_critic`).
- The expensive model sees only text that provably exists, and only the relevant window of it.
- Every verdict has a stored reason, and the UI shows each claim with its quote, citations and verdict, so a reader can audit it.
- Routing cannot be hijacked by injected text.

**Negative / costs we accept**
- **Writers must quote verbatim.** A paraphrased quote fails stage 1 even if the claim is true. This pushes the Writer toward quoting, and legitimate claims that need a synthesised sentence across sources are harder to publish.
- More model calls and loop iterations than an unverified pipeline (this is part of the cost in ADR-001).
- False rejections cost extra revision rounds; after the cap they surface as flagged claims rather than errors.

## Limits of this approach (known weaknesses)

- **A real quote can be used to support a different claim.** Stage 1 cannot see this; only stage 2 can, and stage 2 is a model with the usual error rate.
- **The fuzzy threshold is a risk.** A match score of 90 tolerates whitespace and punctuation drift, but on a long quote a single changed word, for example a dropped "not", could still score above the cutoff. Stage 2 is the backstop, and **no test currently covers this near-miss case.** The golden dataset should include it (backlog T-31).
- **Stage 2 sees one excerpt per claim.** For a claim citing several sources, only the first matching source's window is shown to the model, and claims that need wider context may be judged `insufficient_evidence`.
- **Prompt injection can still bias a verdict**, not control flow: text in an excerpt could nudge the model toward `supported`. Untrusted-data wrapping and the injection heuristics reduce this, and flagged sources are surfaced in the UI, but it is not eliminated.
- **The verifier cannot grade itself.** The target "citation accuracy of 0.85 or higher" (NFR-11) must be measured against labels that did **not** come from this critic, for example human-labelled claims in the golden dataset or an independent judge. Using the critic's own verdicts to measure the critic would be circular.

## Validation and when to revisit

- Measure citation accuracy on the golden dataset against independent labels (backlog T-30 to T-33). Include adversarial cases: fabricated quotes, a real quote with a changed meaning, a negation dropped from a quote, and a page containing injected instructions.
- Revisit the 90 threshold and the excerpt window using those results.
- Revisit if measured citation accuracy is below 0.85, or if a dedicated entailment model would match stage 2 at lower cost (the stage boundary is a single function, `critique`).

## Update 2026-11-20: quotes stitched with an ellipsis (T-45)

Writers legitimately quote with `...` or `[...]` to skip words. The first evaluation found 21 of 334 claims doing
so; 15 were single-mode claims the matcher rejected and the independent judge rated supported. Rejecting honest
elision wastes revisions, so stage 1 now accepts a stitched quote, but only under rules chosen to keep fabrication out:

| Rule | Why |
|---|---|
| Every fragment must be present, in source order | A different order is a different claim |
| Each fragment must start within 600 characters of the previous one | Two distant real passages must not be joined into a sentence the source never says |
| The source text skipped between fragments must contain no negation (`not`, `no`, `never`, `cannot`, `without`, `neither`, `nor`, `none`, `n't`) | `do ... work` must not hide `do not work`. The cost is an occasional false refusal, which is the safe direction: the writer is told to quote the negation |
| Each fragment needs at least 10 characters, and fragments under 25 must match exactly | Fuzzy matching is meaningless on a few words, and a 3-character tail can match anywhere |

**Monotone by construction:** the original whole-quote match (ellipses read as spaces) runs first, so every quote
accepted before this change is still accepted. A replay of the recorded multi-mode ellipsis quotes against their stored
source text found that a first version, without this property, rejected a legitimate list quote (`... StoreDot, ...`);
the property and a regression test came from that.

Limits: the stitched path guards against a hidden negation, but the older whole-quote fuzzy fallback (score 90 or more)
still tolerates a dropped negation in a plain quote. That is pinned by a strict `xfail` in
`tests/unit/test_verification.py` and belongs to T-35. The saving in revisions and cost has not been measured yet; it needs a
live evaluation re-run.

## Related

- Code: `backend/src/research_team/agents/verification.py`, `agents/critic.py`, `agents/researcher.py`, `agents/report.py`, `graph/builder.py` (`route_after_critic`)
- Tests: `tests/integration/test_graph.py` (`test_fabricated_quotes_are_rejected_without_llm_critic`, `test_critic_rejection_triggers_one_revision`, `test_revision_loop_is_bounded_and_publishes_with_warnings`, `test_insufficient_evidence_triggers_targeted_followup_research`)
- Other ADRs: ADR-001 (routing and bounds)
