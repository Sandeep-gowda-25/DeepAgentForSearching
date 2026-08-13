# Stock Anomaly Triage — Deep Agent (Gemini)

A moderate-complexity `deepagents` example, sized to show off planning,
sub-agents, the filesystem, and skills together without being a full
production build.

## What it does

Given a ticker, the agent:
1. Pulls the last 5 trading days of price/volume (`get_stock_snapshot`).
2. Reads the `anomaly-triage` skill to classify the 3-day move as
   Normal / Mild / Moderate / Severe (severity thresholds + a volume
   adjustment rule live in `skills/anomaly-triage/SKILL.md`, not in the
   prompt).
3. For Moderate/Severe moves, delegates to a `news-researcher` sub-agent
   (isolated context) to find and cite a likely cause, instead of doing
   that research inline.
4. Writes its findings to `findings/<TICKER>.md` via the agent's virtual
   filesystem, then reports back with the severity tier stated explicitly.

## Structure

```
stock-anomaly-deep-agent/
├── main.py                        # wires model + tools + subagent + skill together
├── tools.py                       # get_stock_snapshot, search_recent_news
├── skills/
│   └── anomaly-triage/
│       └── SKILL.md               # severity thresholds + required next step per tier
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

Findings get written to `findings/NVDA.md` in this directory as the agent
runs (created automatically via the filesystem backend).

## Notes / where to take this next

- **Model**: set via `DEEPAGENTS_MODEL` in `.env` — any `google_genai:...`
  string `init_chat_model` accepts. Point it at whichever Gemini tier your
  key has access to.
- **Data sources**: `yfinance` and `ddgs` are free/keyless so this runs
  out of the box. Swap `tools.py` for your real market-data and news
  providers — nothing else in the package needs to change.
- **Sandboxing**: Deep Agents follows a "trust the LLM" model — it can do
  anything its tools allow. This example's tools are read-only (price data,
  news search) plus writes scoped to the local `findings/` folder via
  `FilesystemBackend(root_dir=...)`. If you add tools that can trade, send
  email, etc., enforce boundaries at the tool/sandbox level, not by relying
  on the prompt.
- **Extending toward your anomaly-detection project**: add a second
  sub-agent for the "risk/bubble flow" (segregating a ticker into a
  dedicated reasoning path), and a second skill for how that risk
  assessment should be written up — the agent will pick between the two
  skills based on their `description` fields, no extra routing logic needed.
