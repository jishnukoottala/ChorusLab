 
 Project : Multi-Agent Research Team
 Best for: AI Engineer, Agentic AI, Applied Scientist WHAT YOU'LL BUILD Give it a topic (“Compare vector databases for a startup”) and a team of agents produces a cited research report: a Planner breaks down the question, Researchers search and read sources, a Writer drafts, and a Critic checks claims against sources and sends work back for fixes. 

WHY IT STANDS OUT 
It shows agent orchestration, tool calling, shared state, self-correction loops, and the hard part: keeping agents reliable and costs under control. 

PREREQUISITES 
Frontend : Next’sBackend : Python
Python Tool / function calling with an LLM API Basic async programming TECH STACK LAYER OPTIONS Orchestration LangGraph, an agents SDK (OpenAI Agents SDK, Claude Agent SDK), CrewAI, or your own state machine LLM A strong model for the Planner and Critic; a cheaper model for Researchers Tools Web search API (e.g., Tavily, Brave Search), page fetch and readability extraction Memory / state Shared state object; Postgres or Redis to resume runs Observability Tracing with Langfuse, LangSmith or OpenTelemetry: every step, tool call, token and cost Output Markdown or PDF report with numbered citations 

FUNCTIONAL REQUIREMENTS 
Plan sub-questions from the topic Research sub-questions in parallel with web search Write a structured report where every claim has a citation Critic verifies claims against the cited source and requests fixes Show the live agent trace in the UI

 NON-FUNCTIONAL REQUIREMENTS 
Hard limits: max steps, max tokens, max cost per run No infinite loops: the Critic gets at most N revision rounds Timeouts and retries for every tool call Treat web content as untrusted (it can contain prompt injection)

ARCHITECTURE
Topic → Planner → [sub-questions] → Researchers (parallel: search → read → notes + sources)
→ Writer → draft → Critic (check claims vs sources) → pass ✓ → report

└→ fail ✗ → back to Writer / Researcher (max N rounds)

BUILD PLAN
1. Single agent with a search tool that writes a cited answer
2. Split into Planner → Researcher → Writer
3. Run Researchers in parallel; add shared state
4. Add the Critic loop with a revision limit
5. Add tracing, cost tracking and budget limits
6. Build the UI with a live trace and the final report


HOW TO EVALUATE IT
Citation accuracy: % of claims actually supported by
the cited source (sample 50)
Compare single-agent vs multi-agent on 10 topics:
quality (judge + you), cost, time
Failure rate: runs that hit limits or crash


STRETCH GOALS
Human-in-the-loop approval of the plan
Add a code-execution tool for data analysis
Reuse research across runs with memory