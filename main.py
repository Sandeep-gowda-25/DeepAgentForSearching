"""Stock anomaly triage deep agent — Gemini + memory + human-in-the-loop.

Usage:
    python main.py NVDA
    python main.py            # defaults to NVDA

Run it twice on the same ticker to see cross-run memory in action (the
checkpointer resumes the same thread; the long-term store lets the agent
recall notes even under a different thread_id).
"""

import os
import sys

from dotenv import load_dotenv
from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StoreBackend
from deepagents.middleware.summarization import create_summarization_tool_middleware
from langgraph.types import Command

from memory import build_checkpointer, build_store
from schemas import TriageResult
from tools import escalate_to_compliance, get_stock_snapshot, search_recent_news
from deepagents.middleware.subagents import SubAgent
from langchain_core.runnables.config import RunnableConfig
load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(BASE_DIR, "skills")
MODEL = os.environ.get("DEEPAGENTS_MODEL", "google_genai:gemini-2.5-flash")

news_researcher_subagent : SubAgent = SubAgent(
    name="news-researcher",
    description=(
        "Digs into recent news, filings, or analyst activity to explain WHY a "
        "stock moved. Delegate to this agent for root-cause research so the "
        "main agent's context stays clean."
    ),
    system_prompt=(
        "You are a financial news researcher. Given a ticker and its recent "
        "price move, use search_recent_news to find the most plausible "
        "drivers: earnings/guidance, M&A, litigation, macro news, analyst "
        "actions, or insider activity. Return 3-5 bullet points max, each "
        "citing the headline/source it came from. Do not speculate beyond "
        "what the search results actually support."
    ),
    tools=[search_recent_news],
)

MEMORY_FILE = "/memories/triage-notes.md"
# Agent-scoped: every ticker/thread reads and writes the SAME memory file,
# so the agent accumulates a running log across tickers and runs.
MEMORY_NAMESPACE = ("stock-anomaly-agent",)

# Everything else (findings/<TICKER>.md) goes to real disk via
# FilesystemBackend; only the /memories/ path is routed to the persistent
# Store. This is the actual mechanism deepagents uses for long-term memory
# -- there is no separate "enable long-term memory" flag.
backend = CompositeBackend(
    default=FilesystemBackend(root_dir=BASE_DIR),
    routes={
        MEMORY_FILE.rsplit("/", 1)[0] + "/": StoreBackend(
            namespace=lambda rt: MEMORY_NAMESPACE
        ),
    },
)
checkpointer = build_checkpointer()  # required for both HITL and cross-run resume
store = build_store()  # backs the /memories/ route above

agent = create_deep_agent(
    model=MODEL,
    tools=[get_stock_snapshot, search_recent_news, escalate_to_compliance],
    subagents=[news_researcher_subagent],
    backend=backend,
    memory=[MEMORY_FILE],
    skills=[
        os.path.join(SKILLS_DIR, "anomaly-triage"),
        os.path.join(SKILLS_DIR, "compliance-escalation"),
    ],
    checkpointer=checkpointer,
    store=store,
    response_format=TriageResult,
    # Manual "/compact"-style tool on top of the automatic compaction
    # create_deep_agent already does at ~85% context usage.
    middleware=[create_summarization_tool_middleware(MODEL, backend)],
    interrupt_on={
        # Finalizing the findings file is consequential -- let a human
        # review/edit/reject it before it's persisted.
        "write_file": True,
        # edit_file is what updates /memories/triage-notes.md -- gate it too,
        # since anything written there is shared across every future run.
        "edit_file": True,
        # Notifying compliance is the most consequential action this agent
        # can take -- always gated, no default-approve.
        "escalate_to_compliance": True,
    },
    system_prompt=(
        "You are a stock-anomaly triage agent. For any ticker you're asked "
        "about:\n"
        f"1. {MEMORY_FILE} is loaded into your context automatically if it "
        "exists -- check it for prior notes on this ticker before doing new "
        "research, and reuse them if still relevant.\n"
        "2. Call get_stock_snapshot to pull the last 5 trading days of price "
        "and volume.\n"
        "3. Consult the anomaly-triage skill to classify the 3-day move's "
        "severity (Normal/Mild/Moderate/Severe).\n"
        "4. Follow that skill's required next step for the tier you land on "
        "-- for Moderate/Severe moves this means delegating to the "
        "news-researcher sub-agent rather than researching it yourself.\n"
        "5. Write your findings to findings/<TICKER>.md using write_file.\n"
        "6. Consult the compliance-escalation skill to decide whether this "
        "ticker needs escalating, and if so call escalate_to_compliance.\n"
        f"7. Use edit_file to append a short dated entry to {MEMORY_FILE} "
        "summarizing what you found for this ticker (severity + one-line "
        "cause), so a future run doesn't repeat the research.\n"
        "Always state the severity tier explicitly in your final summary."
    ),
)


def _prompt_for_decision(call) -> dict:
    """Ask the human what to do with one pending tool call."""
    name = call.get("name") or call.get("action", {}).get("name", "unknown_tool")
    args = call.get("args") or call.get("action", {}).get("args", {})
    print(f"\n--- Approval needed: {name} ---")
    print(f"    args: {args}")
    choice = input("    [a]pprove / [e]dit / [r]eject > ").strip().lower()

    if choice == "e":
        print("    Enter edited args as key=value, comma-separated (blank to skip):")
        raw = input("    edits > ").strip()
        edited_args = dict(args)
        if raw:
            for pair in raw.split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    edited_args[k.strip()] = v.strip()
        return {"type": "edit", "edited_action": {"name": name, "args": edited_args}}

    if choice == "r":
        message = input("    Reason for rejecting (sent back to the agent) > ").strip()
        return {"type": "reject", "message": message or "Rejected by reviewer."}

    return {"type": "approve"}


def run(ticker: str) -> None:
    config : RunnableConfig = {"configurable": {"thread_id": f"triage-{ticker.upper()}"}}
    result = agent.invoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"Check {ticker} for any unusual price action in the "
                        "last 3 days and explain the cause if there is one."
                    ),
                }
            ]
        },
        config=config,
    )

    # Resume loop: keep handling interrupts until the agent finishes.
    while result.get("__interrupt__"):
        pending = result["__interrupt__"][0].value
        calls = pending if isinstance(pending, list) else pending.get("action_requests", [pending])
        decisions = [_prompt_for_decision(c) for c in calls]
        result = agent.invoke(Command(resume={"decisions": decisions}), config=config)

    structured = result.get("structured_response")
    if structured:
        print("\n=== Structured result ===")
        print(structured.model_dump_json(indent=2))
    else:
        print("\n=== Final message ===")
        print(result["messages"][-1].content)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "NVDA")
