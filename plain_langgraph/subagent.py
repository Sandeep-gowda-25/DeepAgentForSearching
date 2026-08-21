"""Manual replica of deepagents' sub-agent isolation.

In the deepagents version, `subagents=[news_researcher_subagent]` gives the
main agent a `task` tool that spins off a sub-agent with its OWN message
history, bound only to search_recent_news, and returns just its final
answer -- keeping noisy search results out of the main agent's context.

Here we replicate that by hand: delegate_to_news_researcher runs a short,
self-contained tool-calling loop (its own message list, its own system
prompt, only search_recent_news bound) and returns only the final text.
The main graph never sees the intermediate search calls.
"""

import os

from langchain.chat_models import init_chat_model
from langchain_core.messages import SystemMessage
from langchain_core.tools import tool

from plain_langgraph.tools import search_recent_news
from dotenv import load_dotenv
load_dotenv('plain_langgraph/.env')

MODEL = os.environ.get("DEEPAGENTS_MODEL", "google_genai:gemini-2.5-flash")

# Identical wording to the "system_prompt" used for the news-researcher
# subagent in the deepagents version's main.py.
NEWS_RESEARCHER_SYSTEM_PROMPT = (
    "You are a financial news researcher. Given a ticker and its recent "
    "price move, use search_recent_news to find the most plausible "
    "drivers: earnings/guidance, M&A, litigation, macro news, analyst "
    "actions, or insider activity. Return 3-5 bullet points max, each "
    "citing the headline/source it came from. Do not speculate beyond "
    "what the search results actually support."
)

_researcher_llm = init_chat_model(MODEL).bind_tools([search_recent_news])
_TOOLS_BY_NAME = {"search_recent_news": search_recent_news}


@tool
def delegate_to_news_researcher(ticker: str, price_move_summary: str) -> str:
    """Delegate root-cause research to an isolated news-researcher agent.
    Use this instead of calling search_recent_news yourself for
    Moderate/Severe moves, so your own context stays clean.

    Args:
        ticker: Stock ticker symbol.
        price_move_summary: 1 sentence describing the move, e.g.
            "NVDA +18.3% over 3 days on 2.4x average volume".
    """
    messages = [
        SystemMessage(content=NEWS_RESEARCHER_SYSTEM_PROMPT),
        {"role": "user", "content": f"Ticker: {ticker}. Move: {price_move_summary}. Find the likely cause."},
    ]

    # Small isolated tool-calling loop -- own history, own token budget.
    # Bounded to a few iterations; the sub-agent doesn't need many.
    for _ in range(4):
        ai_msg = _researcher_llm.invoke(messages)
        messages.append(ai_msg)
        if not ai_msg.tool_calls:
            return ai_msg.content
        for call in ai_msg.tool_calls:
            tool_fn = _TOOLS_BY_NAME[call["name"]]
            result = tool_fn.invoke(call["args"])
            messages.append(
                {"role": "tool", "content": str(result), "tool_call_id": call["id"]}
            )

    return "News researcher did not converge in time; no findings returned."
