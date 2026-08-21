"""Plain-LangGraph stock anomaly triage agent (no deepagents, no skills).

Usage:
    python main.py NVDA
    python main.py            # defaults to NVDA
"""

import sys

from dotenv import load_dotenv
from langgraph.types import Command

from plain_langgraph import filestore
from plain_langgraph.graph import build_graph, build_initial_messages
from plain_langgraph.memory import build_checkpointer, build_store
from langchain_core.runnables.config import RunnableConfig
from plain_langgraph.graph import AgentState

load_dotenv('plain_langgraph/.env')

checkpointer = build_checkpointer()
store = build_store()
filestore.bind_store(store)  # wire the same store instance into the file tools

agent = build_graph(checkpointer)


def _prompt_for_decision(pending: dict) -> dict:
    """Same UX as the deepagents version's CLI loop."""
    name, args = pending["name"], pending["args"]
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


def run(ticker: str, extra_config: dict | None = None) -> None:
    config = {"configurable": {"thread_id": f"triage-{ticker.upper()}"}}
    if extra_config:
        config.update(extra_config)

    result = agent.invoke({"messages": build_initial_messages(ticker)}, config=config)

    while result.get("__interrupt__"):
        pending = result["__interrupt__"][0].value
        decision = _prompt_for_decision(pending)
        result = agent.invoke(Command(resume=decision), config=config)

    structured = result.get("structured_response")
    if structured:
        print("\n=== Structured result ===")
        print(structured.model_dump_json(indent=2))
    else:
        print("\n=== Final message ===")
        print(result["messages"][-1].content)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "NVDA")
