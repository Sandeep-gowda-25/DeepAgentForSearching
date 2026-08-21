# Stock Anomaly Triage — Plain LangGraph (no deepagents, no skills)

Same tools, same prompts, same behavior as `stock-anomaly-deep-agent/`, built
without deepagents. This exists to A/B token usage between the two
approaches — see `../langfuse/` and `run_traced.py`.

## What's identical to the deepagents version

- `tools.py`, `schemas.py`, `memory.py` — copied verbatim, unchanged.
- The 7-step workflow, severity thresholds, and escalation criteria — same
  wording, now inlined into `BASE_SYSTEM_PROMPT` in `graph.py` instead of
  living in separate `SKILL.md` files.
- The `news-researcher` sub-agent's system prompt — copied verbatim into
  `subagent.py`.
- The human-in-the-loop decision shape (`approve`/`edit`/`reject`) and CLI UX.
- Long-term memory: same idea (a `/memories/triage-notes.md` note, backed
  by the same kind of `Store`), same routing rule, hand-implemented in
  `filestore.py`.

## What's structurally different (this is the point of the comparison)

| | deepagents version | this version |
|---|---|---|
| Skill content | Loaded on demand, only when the agent reads the skill file | Always in the system prompt, every single turn |
| Sub-agent delegation | Built-in `task` tool | `subagent.py`'s hand-rolled isolated loop |
| Filesystem/memory routing | `CompositeBackend`/`StoreBackend` | `filestore.py`, hand-written |
| HITL | `interrupt_on={...}` config | `interrupt()` called manually inside `tools_node` |
| Planning (`write_todos`) | Built in | **Not replicated** — not part of this agent's actual behavior, just a deepagents extra |
| Auto context compaction | Built in at ~85% usage | **Not replicated** |
| Structured output | Part of the same graph run | **One extra LLM call** at the end (`finalize_node`) |

The last three rows matter for a fair token comparison — they're not
"missing features," they're deliberately-not-replicated deepagents extras.
If you want a stricter apples-to-apples comparison, either add planning/
compaction here too, or strip `response_format`/`middleware` from the
deepagents version for that specific test run.

## Setup

```bash
cp .env.example .env   # add your GOOGLE_API_KEY
```

## Run

```bash
python plain_langgraph/main.py NVDA
```

## Run with uvicorn

```
uvicorn plain_lanngraph.api:app --port 8081
```
