"""HTTP API around the agent defined in main.py (main.py is untouched).

Replaces main.py's blocking input()-based resume loop with a request/response
pattern: each call to POST /triage/{ticker} or POST /triage/{ticker}/decisions
advances the graph by exactly one step and returns immediately — either
"completed" or "interrupted" (with the pending tool call attached). No
process sits blocked waiting on stdin; a caller (UI, script, curl) polls or
responds whenever it's ready.

Run it:
    uvicorn api:app --reload
"""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException
from langchain_core.messages import BaseMessage
from langgraph.types import Command
from pydantic import BaseModel
from langchain_core.runnables.config import RunnableConfig

from main import agent, checkpointer, store
from uuid import uuid4
from langfuse.langchain import CallbackHandler
handler = CallbackHandler()
app = FastAPI(title="Stock Anomaly Triage API")


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def _config(ticker: str) -> RunnableConfig:
    # return {"configurable": {"thread_id": f"triage-{ticker.upper()}"}}
    return RunnableConfig(configurable={"thread_id": str(uuid4())},callbacks=[handler])


def _serialize_messages(messages: list) -> list[dict]:
    out = []
    for m in messages:
        if isinstance(m, BaseMessage):
            out.append({"role": m.type, "content": m.content})
        else:
            out.append({"role": "unknown", "content": str(m)})
    return out


def _serialize_value(v: Any) -> Any:
    """Best-effort JSON-safe serialization for arbitrary state values."""
    if isinstance(v, list) and v and isinstance(v[0], BaseMessage):
        return _serialize_messages(v)
    try:
        import json

        json.dumps(v)
        return v
    except TypeError:
        return str(v)


def _serialize_state(values: dict) -> dict:
    return {k: _serialize_value(v) for k, v in values.items()}


def _extract_pending_calls(interrupt_payload) -> list[dict]:
    payload = interrupt_payload if isinstance(interrupt_payload, list) else [interrupt_payload]
    calls = []
    for item in payload:
        action = item.get("action", item) if isinstance(item, dict) else item
        calls.append(
            {
                "name": action.get("name") or action.get("action_type"),
                "args": action.get("args", {}),
                "description": item.get("description") if isinstance(item, dict) else None,
            }
        )
    return calls


def _run_result_to_response(result: dict, config:RunnableConfig) -> dict:
    if result.get("__interrupt__"):
        pending = result["__interrupt__"][0].value
        return {
            "status": "interrupted",
            "config_id": config.get("configurable",{})["thread_id"],
            "pending_approval": _extract_pending_calls(pending),
        }
    structured = result.get("structured_response")
    return {
        "status": "completed",
        "config_id": config.get("configurable",{})["thread_id"],
        "structured_result": structured.model_dump() if structured else None,
        "final_message": result["messages"][-1].content if result.get("messages") else None,
    }


# --------------------------------------------------------------------------
# Request/response models
# --------------------------------------------------------------------------

class DecisionIn(BaseModel):
    type: Literal["approve", "edit", "reject"]
    # Required for "edit": the full replacement {"name": ..., "args": {...}}
    edited_action: Optional[dict] = None
    # Required for "reject": human-readable reason sent back to the agent
    message: Optional[str] = None


class TriageStartIn(BaseModel):
    question: Optional[str] = None  # override the default triage prompt


# --------------------------------------------------------------------------
# Run lifecycle — no blocking wait anywhere; each call advances one step
# --------------------------------------------------------------------------

@app.post("/triage/{ticker}")
def start_triage(ticker: str, body: TriageStartIn = TriageStartIn()):
    """Start (or continue, if the thread already exists) a triage run.

    Returns immediately with either the final result or a description of
    the tool call that needs human approval -- it never blocks waiting for
    that approval. Call POST /triage/{ticker}/decisions to supply it.
    """
    config =_config(ticker)
    question = body.question or (
        f"Check {ticker} for any unusual price action in the last 3 days "
        "and explain the cause if there is one."
    )
    result = agent.invoke(
        {"messages": [{"role": "user", "content": question}]},
        config=config,
    )
    return _run_result_to_response(result, config)


@app.post("/triage/{config_id}/decisions")
def submit_decisions(config_id: str, decisions: list[DecisionIn]):
    """Resume a paused run with one decision per pending tool call.

    Order must match the order returned in `pending_approval` from the last
    /triage/{ticker} or /triage/{ticker}/decisions response.
    """
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    snapshot = agent.get_state(config)
    if not snapshot.next:
        raise HTTPException(400, "This thread has no pending interrupt to resume.")

    for d in decisions:
        if d.type == "edit" and not d.edited_action:
            raise HTTPException(400, "edited_action is required when type='edit'.")
        if d.type == "reject" and not d.message:
            raise HTTPException(400, "message is required when type='reject'.")

    result = agent.invoke(
        Command(resume={"decisions": [d.model_dump(exclude_none=True) for d in decisions]}),
        config=config,
    )
    return _run_result_to_response(result, config)


# --------------------------------------------------------------------------
# Read-only inspection — safe to poll from a UI, never advances the graph
# --------------------------------------------------------------------------

@app.get("/triage/state")
def get_state(config_id: str):
    """Current snapshot: state values (messages, todos, ...), next node(s),
    and any pending interrupt. Does not advance execution."""
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    snapshot = agent.get_state(config)
    if snapshot.values == {}:
        raise HTTPException(404, f"No run found for config_id '{config_id}'.")
    return {
        "ticker": snapshot.values.get("ticker"),
        "next_nodes": list(snapshot.next),
        "is_interrupted": bool(snapshot.next) and bool(snapshot.tasks and any(t.interrupts for t in snapshot.tasks)),
        "values": _serialize_state(snapshot.values),
        "checkpoint_id": snapshot.config.get("configurable", {}).get("checkpoint_id"),
    }


@app.get("/triage/{config_id}/checkpoints")
def list_checkpoints(config_id: str, limit: int = 20):
    """Raw checkpointer contents for this thread: one entry per graph step,
    most recent first. This is the literal "what's in the checkpointer"
    view -- each row is a point the run could be resumed/rewound from."""
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    rows = []
    for tup in checkpointer.list(config, limit=limit):
        values = tup.checkpoint.get("channel_values", {})
        rows.append(
            {
                "checkpoint_id": tup.checkpoint.get("id"),
                "ts": tup.checkpoint.get("ts"),
                "step": tup.metadata.get("step") if tup.metadata else None,
                "message_count": len(values.get("messages", [])) if "messages" in values else None,
                "has_todos": "todos" in values,
            }
        )
    if not rows:
        raise HTTPException(404, f"No checkpoints found for config_id '{config_id}'.")
    return {"config_id": config_id, "checkpoints": rows}


@app.get("/triage/{config_id}/findings")
def get_findings(config_id: str):
    """Read findings/<TICKER>.md directly off disk (FilesystemBackend writes
    real files), independent of graph/checkpoint state."""
    import os

    from main import BASE_DIR

    # Assuming the ticker is stored in the agent's state
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    snapshot = agent.get_state(config)
    ticker = str(snapshot.values.get("ticker"))

    path = os.path.join(BASE_DIR, "findings", f"{ticker.upper()}.md")
    if not os.path.exists(path):
        raise HTTPException(404, f"No findings file yet for {ticker.upper()}.")
    with open(path, "r", encoding="utf-8") as f:
        return {"ticker": ticker.upper(), "path": path, "content": f.read()}


# --------------------------------------------------------------------------
# Long-term memory (the Store) — cross-thread, separate from the above
# --------------------------------------------------------------------------

@app.get("/memory")
def list_memory():
    """Dump every namespace and item currently in the long-term store.

    Useful for answering "what has the agent actually chosen to remember" --
    see the explanation in the chat response for when these entries appear.
    """
    namespaces = store.list_namespaces()
    print(f"DEBUG: list_memory() found {len(namespaces)} namespaces: {namespaces}")
    out = []
    for ns in namespaces:
        for item in store.search(ns):
            out.append(
                {
                    "namespace": list(ns),
                    "key": item.key,
                    "value": item.value,
                    "created_at": _iso(item.created_at),
                    "updated_at": _iso(item.updated_at),
                }
            )
    return {"count": len(out), "items": out}


@app.get("/memory/{namespace}")
def get_memory_namespace(namespace: str):
    """Same as /memory but scoped to one namespace segment, e.g. 'memories'."""
    ns = tuple(namespace.split("/"))
    items = store.search(ns)
    if not items:
        raise HTTPException(404, f"No items under namespace '{namespace}'.")
    return {
        "namespace": list(ns),
        "items": [
            {
                "key": i.key,
                "value": i.value,
                "created_at": _iso(i.created_at),
                "updated_at": _iso(i.updated_at),
            }
            for i in items
        ],
    }


def _iso(dt) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.astimezone(timezone.utc).isoformat()
    return str(dt)
