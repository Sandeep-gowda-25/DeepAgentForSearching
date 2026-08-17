"""Memory setup for the agent.

Two distinct kinds of memory, both used here:

1. Checkpointer (short-term / within-thread): required for BOTH
   human-in-the-loop interrupts (resuming needs saved state) and for
   picking a conversation back up later. Backed by SQLite so it survives
   process restarts, keyed by thread_id.

2. Store (long-term / cross-thread): lets the agent remember facts across
   *different* threads/runs -- e.g. "AAPL's Jan spike was already
   investigated and attributed to earnings." Passing use_longterm_memory=True
   to create_deep_agent auto-registers memory tools the agent can call
   itself to save/recall notes, on top of this store.

Swap InMemoryStore / SqliteSaver for Postgres-backed equivalents
(langgraph-checkpoint-postgres, a Postgres/Redis Store) for real multi-process
production deployments -- the interface is identical.
"""

import os
import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.memory import InMemoryStore

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "triage_memory.db")


def build_checkpointer() -> SqliteSaver:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    return SqliteSaver(conn)


def build_store() -> InMemoryStore:
    # Swap for a persistent Store (Postgres, Redis) in production; the
    # in-memory one resets when the process exits.
    return InMemoryStore()
