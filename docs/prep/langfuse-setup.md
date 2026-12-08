# Setting up Langfuse (tracing) for this project

A step-by-step guide you can follow in about 10 minutes. You do not need Langfuse to use the app: it is optional,
and the app works exactly the same without it. This guide is for when you want to *see inside* a research run.

## 1. What is used here (and what is not)

| Tool | Used by this project? | Notes |
|---|---|---|
| **Langfuse** | **Yes**, the only one | Open source. `backend/src/research_team/observability/tracing.py` |
| LangSmith | No | Not connected. See section 9 if you want it |
| Anything else | No | Run events are also saved in the app's own database (see below) |

**Without Langfuse you still get a trace.** Every run stores its events (plan created, each model call with tokens and
cost, each search and fetch, verdicts) in the database, and the run page shows them live. Langfuse adds a richer,
searchable view: the exact prompt and answer of every model call, timing as a tree, cost per stage, and history across runs.

## 2. Decide first: what leaves your machine

If you turn Langfuse on, the backend sends this to the Langfuse server on every run:

- the **full prompts** for each model call (the system prompt and the user message, which includes the **text of the web
  pages that were fetched**),
- each model's **answer** (first 4,000 characters), token counts and cost,
- tool calls: search queries and fetched URLs,
- the run topic.

So: **use public topics only**, and check that your organisation allows sending this to a third-party cloud service from
your machine. If that is not allowed, either leave Langfuse off or self-host it (section 8). The project's open privacy
decision is tracked as T-21 in `docs/PROGRESS.md`.

## 3. Create a Langfuse Cloud project

1. Go to **https://cloud.langfuse.com** (EU region) or **https://us.cloud.langfuse.com** (US region). Pick one and
   remember which: your keys only work on the region where you created them.
2. Sign up and create an **organisation**, then a **project** (name it anything, for example `research-team`).
3. In the project, open **Settings, then API Keys, then Create new API keys**.
4. Copy both keys now. The secret key is shown **only once**:
   - public key starts with `pk-lf-`
   - secret key starts with `sk-lf-`

Langfuse Cloud has a free tier. Check their pricing page for the current limits; a handful of runs a day is well inside any
free tier, but a full evaluation (24 runs) sends a lot of text.

Menu names can differ slightly between Langfuse versions. If a button is not where this says, look for "API keys" in the project settings.

## 4. Put the keys in `.env`

Open **`.env` in the repository root** (the same file that holds your OpenAI key; it is git-ignored). Set:

```bash
LANGFUSE_PUBLIC_KEY=pk-lf-xxxxxxxx
LANGFUSE_SECRET_KEY=sk-lf-xxxxxxxx
# EU (default):
LANGFUSE_HOST=https://cloud.langfuse.com
# US project? use this instead:
# LANGFUSE_HOST=https://us.cloud.langfuse.com
```

Do **not** put these in `frontend/.env.local`: the browser side never talks to Langfuse, only the backend does.
Never commit the secret key.

## 5. Check the setup (one command)

```bash
uv run --project backend python scripts/check_langfuse.py
```

What you will see:

| Output | Meaning | What to do |
|---|---|---|
| `NOT CONFIGURED: ... is empty` | A key is missing or the `.env` line is blank | Fix section 4 |
| `FAILED: ... Could not reach the host` | Network, typo in `LANGFUSE_HOST`, or a proxy or firewall | Check the host; section 7 |
| `FAILED: ... rejected the keys` | Keys from different projects, or the wrong region | Re-copy both keys; match the region in `LANGFUSE_HOST` |
| `OK: host reachable and keys accepted.` | Good | Go on |

Then send one harmless test trace through the project's own tracing code:

```bash
uv run --project backend python scripts/check_langfuse.py --send-test-trace
```

It prints a session id such as `check-3f9a1c2e`. In Langfuse open **Tracing, then Sessions** and look for that id. It can take
a few seconds to show up. If it appears, everything from your machine to Langfuse works.

## 6. Turn it on in the app and look at a real run

1. **Restart the backend.** Settings are read at start-up, so a running server will not notice the new keys.
2. Check the app sees them. This prints `true` if tracing is on (it uses your token from `.env` without displaying it):

   ```bash
   TOKEN=$(grep -E '^API_TOKENS=' .env | head -1 | cut -d= -f2- | cut -d, -f1)
   curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/system/status | python3 -c "import json,sys; print('langfuse_enabled:', json.load(sys.stdin)['langfuse_enabled'])"
   ```

   Use the port your backend really listens on (8000 by default; 8001 if that is what you started).
3. In the web UI, start a research run on a public topic. The run page URL ends with the **run id**.
4. In Langfuse go to **Tracing, then Sessions**, and open the session whose id equals that run id. (A run that is resumed later adds
   more traces to the same session.)

### What you should see

Each run is one trace named `research-run`, tagged `mode:multi` or `mode:single`, with the app environment (`APP_ENV`) as its
environment label. Inside it, a tree:

```
research_run                      (chain, one per run)
  planner                         (agent span: one per graph node)
    planner.plan                  (generation: the model call, with prompt, answer, tokens, cost)
  researcher                      (one per sub-question, running in parallel)
    tool.tavily_search            (tool: the search arguments and a short summary of the result)
    tool.page_fetch               (tool: the URL and a short summary of what came back)
    researcher.extract            (generation)
  writer
    writer.draft                  (generation)
  critic
    critic.verify                 (generation)
  writer / critic again           (only if claims needed a revision)
```

Handy things to look at: the **latency** of each generation, **tokens and cost** per call, and the **input** of `researcher.extract` to see exactly which page text the model was given.
The cost Langfuse shows is the one this app calculated from `config/pricing.yaml`, not Langfuse's own price table.

| Trace name | Created in |
|---|---|
| `research_run` | `backend/src/research_team/service.py` |
| agent spans (`planner`, `researcher`, ...) | `backend/src/research_team/graph/builder.py` (`agent_node`) |
| model calls (`planner.plan`, `writer.draft`, ...) | `backend/src/research_team/llm/gateway.py` (`_invoke`) |
| `tool.*` | `backend/src/research_team/tools/instrument.py` |

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| The check script says OK but a real run shows nothing | The backend was not restarted after editing `.env` | Restart it, then confirm `langfuse_enabled` is `true` (section 6) |
| `langfuse_enabled` is `false` after restart | Keys are in the wrong file, or have a stray space or quote | They must be in the **repo-root** `.env`, one `NAME=value` per line, no quotes needed |
| Traces appear late | They are sent in batches, and each run flushes when it ends | Wait a few seconds after the run finishes |
| The trace has the run but no model calls | The run failed before the first model call (for example a bad provider key) | Look at the run's error in the app; fix that first |
| `Could not reach the host` only from the backend | A network proxy | If your network needs a proxy, the standard `HTTPS_PROXY` variable is what the HTTP libraries use. Note: the `OUTBOUND_PROXY` setting in this repo is **not wired up** (T-22), so do not rely on it |
| Keys rejected | Region mismatch | EU keys need `cloud.langfuse.com`, US keys need `us.cloud.langfuse.com` |

To switch tracing **off** again: empty both keys in `.env` and restart. The app logs `Langfuse keys not set: tracing export disabled`
at start-up and carries on.

## 8. Self-hosting instead (only if Cloud is not allowed)

Langfuse can run on your own infrastructure, so prompts never leave it. It needs Docker and several services (a database, a
queue and object storage), so it is a bigger job than Cloud. This project has no Docker set up on the development machine
(T-51), so treat it as a later step. The official instructions are at https://langfuse.com/self-hosting. Once it runs, create a
project in **your** instance, create keys there, and set `LANGFUSE_HOST` to its URL. Nothing else in the app changes.

## 9. What about LangSmith?

It is not connected, and you do not need it: Langfuse covers the same ground here. If you still want it:

- **The clean way:** write a small adapter. `observability/tracing.py` defines a `Tracer` interface with four methods
  (`observe`, `run_scope`, `score`, `flush`), and the rest of the code only knows that interface. A LangSmith version is a new class
  of roughly 40 lines plus one line in `build_tracer`. No agent or gateway code would change.
- **The quick way:** LangGraph can send its own traces to LangSmith through environment variables. That would show the graph's nodes
  but **not** the model calls, because those go through this project's gateway rather than through LangChain. It has not been tried here.

## 10. Known gaps (so nothing surprises you)

- **Verification status:** the Langfuse code has been tested against a fake server and the SDK, but **never against a live Langfuse
  project**, because no keys existed. When you complete this guide, you will have done the first real check (tracker item T-41).
- **Scores are not sent yet.** The tracer has a `score` method, but nothing calls it. The evaluation harness results stay in its own
  scorecard, not in Langfuse.
- **Evaluation runs are traced too.** A full evaluation sends 24 runs of full prompts. Leave the keys empty when running one if you do
  not want that.
- **No automatic deletion.** Langfuse keeps what it receives according to its own retention settings. The app's own data has no
  retention limit yet either (T-20).

## Done when

- [ ] `check_langfuse.py` prints `OK`
- [ ] `--send-test-trace` appears under Sessions in Langfuse
- [ ] `langfuse_enabled` is `true` after a backend restart
- [ ] A real run shows up as a session named by its run id, with the tree from section 6
