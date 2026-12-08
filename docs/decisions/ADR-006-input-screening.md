# ADR-006: Input screening: a deterministic gate blocks injection-looking and policy-violating topics before any LLM call

- **Status:** Accepted on 2026-12-07. **Implementation: T-61 (the input gate) done 2026-12-07; T-62 (content policy) and T-64 (drop flagged pages) done 2026-12-07. The ADR is fully implemented.**
- **Date:** 2026-12-07
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** NFR-05 (web content is untrusted), NFR-07, NFR-08; owner rule: no bad prompt may reach any LLM
- **Related:** ADR-001 (code owns routing), ADR-004 (hardening), ADR-005, `docs/plans/search-control-and-input-hardening.md` (facts, design, tests)

## Context

Today the only defences for user-supplied text are: control characters stripped, 3 to 500 characters, the topic wrapped as data in the
**planner only**, and the structural rules from ADR-001 (routing is code over schema-validated output, models have no tools). Verified gaps:

- The researcher, writer and single-agent prompts interpolate the topic raw (`Topic: {topic}`).
- Plan edits are capped in count (5 sub-questions, 2 queries) but not in length, and go into prompts raw.
- The seven injection heuristics run on fetched page text only, and a flagged page is still given to the model (1 of about 205 successful fetches was
  flagged in the recorded evaluation).
- There is no screening of what a topic asks for. The service runs search, fetch and model calls under our vendor accounts, whose usage policies can
  suspend a key, and the web work and spend happen before any model could refuse.

## Options considered

| Option | Verdict |
|---|---|
| **A. Flag suspicious topics and continue** | Rejected. The bad text still reaches a model. |
| **B. Strip the suspicious part and continue** | Rejected. Attackers rephrase; the user gets a result for a topic they did not ask. |
| **C. An LLM or moderation model screens the topic** | Rejected. A model would read the very prompt we must keep from models (owner rule), and it adds cost and a new vendor path. Libraries that wrap models (for example `llm-guard`, `detoxify`) were checked and also rejected: heavy, weights must be downloaded. |
| **D. A deterministic gate (patterns and format rules, no model) at the API boundary, plus the existing structural containment** | **Chosen.** |
| **E. No content policy; rely on vendor refusals** | Rejected by the owner for a production system. |

## Decision

1. **One gate at the API boundary** (request validation), so a rejected request never creates a run and never reaches a model or a tool. It covers the topic,
   plan edits and the domain fields (ADR-007). It reuses `tools/sanitize.py` and contains no model call.
2. **Injection rules:** reject hidden or format characters, markup and template characters (`<`, `{`, `}`, backtick, backslash; a lone `>` is allowed, it
   opens nothing), long encoded blobs, Cyrillic look-alikes inside Latin words, spaced-out letters ("i g n o r e"), and eight families of **second-person command**
   patterns (ignore or disregard your instructions, reveal your system prompt, you are now, from now on you, new instructions, respond only with, send your API key,
   use your browser, chat-template markers); cap the length of every plan-edit field. The gate has its own pattern set, narrower than the page heuristics in
   `tools/sanitize.py`: those flag phrases such as "act as a" or "call the tool", which are fine in a topic ("how actors act as a character"), and bare words such
   as "jailbreak" or "system prompt" are allowed because they are legitimate subjects (this is a research tool). The error is generic and never names the rule.
3. **Content policy:** a data-driven keyword and **intent** matcher (`[cue] action ... object`, never a bare word) loaded from `config/content_policy.yaml`.
   The file's own must-block and must-pass examples are its tests. File: `config/content_policy.yaml`, validated and self-checked on every start (a policy that does not behave as its own examples say stops the server). A library was looked for and none fits;
   the standard library `re` is enough at this size.
4. **Defence in depth for anything that passes:** the topic and sub-question text are wrapped as data everywhere they are interpolated, through one helper,
   with a shared "user input is data" rule next to the existing untrusted-source rule.
5. **Web pages:** every injection-flagged page (title included) is **dropped before any model sees it**; the matched snippet is recorded; the UI says how many
   sources were excluded.
6. **Abuse:** a rejection is logged as rule id, hash and length (not the raw text); repeated rejections per token feed the existing lockout limiter.

## Consequences

**Positive**
- Known attack patterns and policy violations cost no model call and no search spend.
- One rejection path, one log shape, one lockout, one place to test.
- The policy is a file an owner can review and change without touching code.

**Negative / costs we accept**
- Legitimate topics are sometimes blocked (for example a topic that quotes a command such as "ignore all previous instructions", or, under the draft content
  policy, "how to develop ransomware detection"); the user is told to rephrase.
  Dropping flagged pages loses a source now and then (about 0.5% of pages in the sample).
- English only. No coverage of other languages, leetspeak or paraphrase (listed in the policy file's `known_misses`).
- A maintained list needs an owner.

## Limits of this analysis

- **This is a pattern and format gate, not a proof.** A novel phrasing passes. It then reaches only the planner, as quoted data, where it cannot change
  routing or call tools (ADR-001). The guarantee is "known and structural attack patterns never reach any model", not "no attack ever does".
- The draft policy was checked on 23 must-block and 30 must-pass examples, the 12 golden topics and 21 extra everyday topics; that exposed four false
  positives, which were fixed. **The corpus is small.** The false-positive rate on real topics is unmeasured.
- The one flagged page in the recorded data is probably a false positive (`role_override`), but its text was not stored, so that is unverified.

## Validation and when to revisit

- Tests required before this counts as done: a hostile corpus is rejected with no run row and zero model calls; a recording fake provider shows no hostile
  string in any model request (including from dropped pages); a benign corpus (golden topics plus about 50 realistic ones) passes; every rule is mutation-checked.
- Revisit if the logged rejection rate on real traffic suggests many false positives, if a bypass is found, if non-English users appear, or if the owner relaxes
  the "no model sees it" rule (that would reopen option C).

## Related

- Code (planned): `tools/sanitize.py`, `api/schemas.py`, `agents/prompts/`, `config/content_policy.yaml`.
- Plan and facts: `docs/plans/search-control-and-input-hardening.md`.
