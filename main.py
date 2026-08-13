"""Stock anomaly triage deep agent — runs on Gemini via deepagents.

Usage:
    python main.py NVDA
    python main.py            # defaults to NVDA
"""

import os
import sys

from dotenv import load_dotenv
from deepagents import create_deep_agent
from deepagents.backends.filesystem import FilesystemBackend

from tools import get_stock_snapshot, search_recent_news

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(BASE_DIR, "skills")

# A focused sub-agent with its OWN isolated context. The main agent delegates
# to this instead of doing news research inline, so a noisy 10-headline
# search doesn't bloat the main agent's context window.
news_researcher_subagent = {
    "name": "news-researcher",
    "description": (
        "Digs into recent news, filings, or analyst activity to explain WHY a "
        "stock moved. Delegate to this agent for root-cause research so the "
        "main agent's context stays clean."
    ),
    "system_prompt": (
        "You are a financial news researcher. Given a ticker and its recent "
        "price move, use search_recent_news to find the most plausible "
        "drivers: earnings/guidance, M&A, litigation, macro news, analyst "
        "actions, or insider activity. Return 3-5 bullet points max, each "
        "citing the headline/source it came from. Do not speculate beyond "
        "what the search results actually support."
    ),
    "tools": [search_recent_news],
}

# Virtual filesystem backend rooted at this project directory. This is what
# lets the agent read the skill above and write its findings to disk.
backend = FilesystemBackend(root_dir=BASE_DIR)

agent = create_deep_agent(
    model=os.environ.get("DEEPAGENTS_MODEL", "google_genai:gemini-2.5-flash"),
    tools=[get_stock_snapshot, search_recent_news],
    subagents=[news_researcher_subagent],
    backend=backend,
    skills=[os.path.join(SKILLS_DIR, "anomaly-triage")],
    system_prompt=(
        "You are a stock-anomaly triage agent. For any ticker you're asked "
        "about:\n"
        "1. Call get_stock_snapshot to pull the last 5 trading days of price "
        "and volume.\n"
        "2. Consult the anomaly-triage skill to classify the 3-day move's "
        "severity (Normal/Mild/Moderate/Severe).\n"
        "3. Follow that skill's required next step for the tier you land on "
        "-- for Moderate/Severe moves this means delegating to the "
        "news-researcher sub-agent rather than researching it yourself.\n"
        "4. Write your findings to findings/<TICKER>.md using write_file, "
        "then give the user a short summary that states the severity tier "
        "explicitly.\n"
    ),
)


if __name__ == "__main__":
    ticker = sys.argv[1] if len(sys.argv) > 1 else "NVDA"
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
        }
    )
    print(result["messages"][-1].content)
