# Stock Anomaly Triage — Deep Agent (Gemini)

A `deepagents` example with memory, human-in-the-loop approval, two skills,
and structured output.

## What it does

Given a ticker, the agent:
1. Checks **long-term memory** for prior notes on this ticker.
2. Pulls the last 5 trading days of price/volume (`get_stock_snapshot`).
3. Reads the **anomaly-triage** skill to classify the 3-day move as
   Normal / Mild / Moderate / Severe.
4. For Moderate/Severe moves, delegates to a `news-researcher` sub-agent
   (isolated context) to find and cite a likely cause.
5. Writes findings to `findings/<TICKER>.md` — **paused for human
   approve/edit/reject** before it's persisted.
6. Reads the **compliance-escalation** skill to decide whether to call
   `escalate_to_compliance` — also **gated for human approval**.
7. Saves a note to long-term memory so a re-run doesn't repeat the research.
8. Returns both a free-text summary and a validated `TriageResult` object.

## Structure

```
stock-anomaly-deep-agent/
├── main.py                        # agent + interrupt/resume loop
├── tools.py                       # snapshot, news search, compliance escalation
├── memory.py                      # checkpointer (SQLite) + long-term store
├── schemas.py                     # TriageResult structured-output schema
├── skills/
│   ├── anomaly-triage/SKILL.md        # severity thresholds + next step per tier
│   └── compliance-escalation/SKILL.md # when/how to escalate
├── requirements.txt
├── .env.example
└── README.md
```

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# then edit .env and add your GOOGLE_API_KEY
```

## Run

```bash
python main.py NVDA
```

### What the human-in-the-loop step looks like

When the agent reaches `write_file` or `escalate_to_compliance`, execution
pauses and you'll see:

```
--- Approval needed: write_file ---
    args: {'file_path': 'findings/NVDA.md', 'content': '...'}
    [a]pprove / [e]dit / [r]eject >
```

- **approve** — the call runs exactly as proposed.
- **edit** — you supply replacement args (`key=value` pairs); the call runs
  with your version instead.
- **reject** — you give a reason; the agent sees that reason and re-plans
  (e.g. it might revise the findings and try `write_file` again, or decide
  not to escalate) instead of just stopping.

This works because `checkpointer` (SQLite-backed) persists the paused
graph state; `Command(resume={"decisions": [...]})` picks the same run back
up with your decisions injected, and the agent continues from exactly where
it paused — no context is lost, and everything before the interrupt stays
in the transcript.

### Memory in action

- **Short-term / resumable**: the checkpointer is keyed by
  `thread_id = f"triage-{TICKER}"`, backed by `triage_memory.db`. Kill the
  process mid-run and re-run the same ticker — it picks the thread back up
  rather than starting over.
- **Long-term / cross-thread**: `use_longterm_memory=True` gives the agent
  its own save/recall tools backed by the `store`. Run `python main.py NVDA`
  twice in a row and the second run's transcript will show the agent
  recalling its own prior note instead of re-researching from scratch.

## API (api.py) — non-blocking human-in-the-loop

`main.py` is unchanged; `api.py` wraps the same `agent`/`checkpointer`/`store`
objects in FastAPI so approvals happen over HTTP instead of a blocking
`input()` loop.

```bash
uvicorn api:app --port 8080
```

| Endpoint | Purpose |
|---|---|
| `POST /triage/{ticker}` | Start (or continue) a run. Returns `{"status": "completed", ...}` or `{"status": "interrupted", "pending_approval": [...]}` — never blocks. |
| `POST /triage/{ticker}/decisions` | Resume with one `{type: approve\|edit\|reject, ...}` per pending call, in order. Returns the same completed/interrupted shape. |
| `GET /triage/{ticker}/state` | Current snapshot (messages, todos, next node, whether it's paused) without advancing anything. Safe to poll. |
| `GET /triage/{ticker}/checkpoints` | Raw checkpointer contents for the thread — one row per graph step. |
| `GET /triage/{ticker}/findings` | The findings file straight off disk. |
| `GET /memory` | Every namespace/key/value currently in the long-term store. |
| `GET /memory/{namespace}` | Same, scoped to one namespace. |

Typical flow: `POST /triage/NVDA` → interrupted → a reviewer inspects
`pending_approval` (in their own time, no server thread waiting) →
`POST /triage/NVDA/decisions` with their choice → repeat until `completed`.

## Notes / where to take this next

- **Model**: set via `DEEPAGENTS_MODEL` in `.env` — any `google_genai:...`
  string `init_chat_model` accepts.
- **Data sources**: `yfinance` and `ddgs` are free/keyless. Swap `tools.py`
  for real market-data/news providers without touching anything else.
- **Persistence at scale**: swap `SqliteSaver`/`InMemoryStore` in
  `memory.py` for Postgres- or Redis-backed equivalents
  (`langgraph-checkpoint-postgres`, a Postgres `Store`) for a real
  multi-process deployment — same interface, no other code changes.
- **Manual context compaction**: `create_summarization_tool_middleware`
  gives the agent a `compact_conversation` tool it can call itself between
  tickers, on top of the automatic compaction `create_deep_agent` already
  runs at ~85% context usage — useful if you extend this to loop over a
  watchlist in one long session.
- **Sandboxing**: writes are scoped to this local folder via
  `FilesystemBackend(root_dir=...)`. If you add tools that can trade, page
  someone externally, etc., keep gating them with `interrupt_on` — don't
  rely on the prompt alone.
- **Extending toward your anomaly-detection project**: add a second
  sub-agent for the risk/bubble flow, and a third skill for how that
  writeup should be structured — the agent picks between skills based on
  their `description` fields, no extra routing logic needed.
