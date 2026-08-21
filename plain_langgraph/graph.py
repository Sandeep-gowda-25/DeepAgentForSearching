"""Plain LangGraph version of the same agent.

Everything deepagents provided automatically is done by hand here:
- Skills -> baked directly into BASE_SYSTEM_PROMPT (always present, not
  loaded on demand). This is the main lever for the token comparison:
  deepagents only pays for skill content on the turns it actually reads
  the skill file; this version pays for it on every single turn.
- Sub-agent isolation -> subagent.delegate_to_news_researcher (own loop).
- Filesystem + long-term memory routing -> filestore.py.
- Human-in-the-loop -> interrupt() called directly inside the tools node
  for gated tool names, mirroring deepagents' interrupt_on.
- Planning (write_todos) and automatic context summarization are NOT
  replicated -- they're extras deepagents adds on top of the core loop,
  not part of this agent's actual triage behavior. Their absence is itself
  a data point for the token comparison.
"""

import os
from typing import Annotated, Optional, TypedDict

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from plain_langgraph.filestore import FILE_TOOLS, read_memory_file_for_prompt
from plain_langgraph.schemas import TriageResult
from plain_langgraph.subagent import delegate_to_news_researcher
from plain_langgraph.tools import escalate_to_compliance, get_stock_snapshot, search_recent_news

MODEL = os.environ.get("DEEPAGENTS_MODEL", "google_genai:gemini-2.5-flash")

# Same 7-step workflow as the deepagents version's system_prompt, with the
# two SKILL.md files' content inlined instead of loaded on demand.
BASE_SYSTEM_PROMPT = """You are a stock-anomaly triage agent. For any ticker you're asked about:

1. Prior long-term notes (if any) are provided in a separate system message below -- check them for this ticker before doing new research, and reuse them if still relevant.
2. Call get_stock_snapshot to pull the last 5 trading days of price and volume.
3. Classify the 3-day move's severity using this table (unsigned |pct_change_3d|):
   | < 5%      | Normal   | No further action. Report the number and stop. |
   | 5% - 12%  | Mild     | Make a single search_recent_news call yourself; summarize in 1-2 sentences. |
   | 12% - 25% | Moderate | Delegate to delegate_to_news_researcher for a sourced root-cause summary. |
   | > 25%     | Severe   | Delegate to delegate_to_news_researcher, AND flag as a possible bubble/dislocation candidate for human review. |
   Volume adjustment: if latest_volume is more than 2x avg_5d_volume, bump the severity tier up by one level from what the price-move table alone suggests.
4. Follow the required next step for the tier you land on -- for Moderate/Severe moves this means delegating to delegate_to_news_researcher rather than researching it yourself.
5. Write your findings to findings/<TICKER>.md using write_file.
6. Decide whether to escalate: only call escalate_to_compliance when BOTH are true -- (a) severity is Severe, or Moderate with a driver mentioning fraud/restatement/investigation/delisting, AND (b) findings/<TICKER>.md has already been written (never escalate before that write; reference the findings file in your reason). Do not escalate for Normal/Mild moves, and never more than once per ticker per run.
7. Use edit_file to append a short dated entry to /memories/triage-notes.md summarizing what you found for this ticker (severity + one-line cause), so a future run doesn't repeat the research.

Always state the severity tier explicitly in your final summary."""

TOOLS = [get_stock_snapshot, search_recent_news, escalate_to_compliance, delegate_to_news_researcher, *FILE_TOOLS]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}

# Same tool names as interrupt_on in the deepagents version's main.py.
GATED_TOOLS = {"write_file", "edit_file", "escalate_to_compliance"}

llm = init_chat_model(MODEL).bind_tools(TOOLS)
structured_llm = init_chat_model(MODEL).with_structured_output(TriageResult)


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    structured_response: Optional[TriageResult]


def agent_node(state: AgentState) -> dict:
    ai_msg = llm.invoke(state["messages"])
    return {"messages": [ai_msg]}


def route_after_agent(state: AgentState) -> str:
    last = state["messages"][-1]
    return "tools" if getattr(last, "tool_calls", None) else "finalize"


def tools_node(state: AgentState) -> dict:
    last = state["messages"][-1]
    outputs = []
    for call in last.tool_calls:
        name, args = call["name"], call["args"]

        if name in GATED_TOOLS:
            # Pauses the whole graph here; resumes with whatever value the
            # caller passes to Command(resume=...). Decision shape mirrors
            # the deepagents version for consistency:
            #   {"type": "approve"}
            #   {"type": "edit", "edited_action": {"name": ..., "args": {...}}}
            #   {"type": "reject", "message": "..."}
            decision = interrupt({"name": name, "args": args})
            if decision["type"] == "reject":
                outputs.append(
                    ToolMessage(
                        content=f"Rejected by reviewer: {decision.get('message', 'No reason given.')}",
                        tool_call_id=call["id"],
                        name=name,
                    )
                )
                continue
            if decision["type"] == "edit":
                args = decision["edited_action"].get("args", args)

        result = TOOLS_BY_NAME[name].invoke(args)
        outputs.append(ToolMessage(content=str(result), tool_call_id=call["id"], name=name))

    return {"messages": outputs}


def finalize_node(state: AgentState) -> dict:
    # deepagents' response_format does this implicitly; here it's an
    # explicit extra call -- one more LLM call than the deepagents version
    # makes for the same output, worth accounting for when comparing tokens.
    structured = structured_llm.invoke(
        state["messages"] + [HumanMessage(content="Produce the final TriageResult for this run.")]
    )
    return {"structured_response": structured}


def build_graph(checkpointer):
    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_node("finalize", finalize_node)
    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "finalize": "finalize"})
    graph.add_edge("tools", "agent")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


def build_initial_messages(ticker: str) -> list:
    """Manual replica of deepagents' memory=[...] behavior: proactively
    read /memories/triage-notes.md and inject it, instead of making the
    agent call read_file for it every run."""
    prior_notes = read_memory_file_for_prompt()
    messages = []
    messages.append(SystemMessage(content=BASE_SYSTEM_PROMPT))
    if prior_notes:
        messages.append(SystemMessage(content=f"Prior long-term notes:\n\n{prior_notes}"))
    messages.append(
        HumanMessage(
            content=(
                f"Check {ticker} for any unusual price action in the last 3 "
                "days and explain the cause if there is one."
            )
        )
    )
    return messages
