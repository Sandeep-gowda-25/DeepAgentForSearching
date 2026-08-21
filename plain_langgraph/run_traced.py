"""Run the plain-LangGraph agent with Langfuse tracing attached.

main.py stays untouched -- this just imports its pieces and passes a
Langfuse callback handler through `config`, tagging traces "plain-langgraph"
so they're distinguishable from the deepagents run in the Langfuse UI.

Usage:
    python run_traced.py NVDA
"""

import sys

from dotenv import load_dotenv
from langfuse.langchain import CallbackHandler

from main import run

load_dotenv()

handler = CallbackHandler()

if __name__ == "__main__":
    ticker = sys.argv[1] if len(sys.argv) > 1 else "NVDA"
    run(
        ticker,
        extra_config={
            "callbacks": [handler],
            "metadata": {"langfuse_tags": ["plain-langgraph", ticker.upper()]},
        },
    )
