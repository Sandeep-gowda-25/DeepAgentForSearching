"""HTTP API around the plain-LangGraph agent (main.py is untouched).

Mirrors stock-anomaly-deep-agent/api.py's endpoint shapes so the two are
easy to compare side by side -- with one real difference worth knowing
before you use it: this graph's tools_node calls interrupt() once per
gated tool call, sequentially, not as a batch. So POST .../decisions here
takes ONE decision object (not a list) and resumes exactly one pending
call at a time. If a turn gates two tool calls, you'll see "interrupted"
twice in a row -- submit a decision, get the next pending_approval, submit
again.

Run it:
    uvicorn api:app --reload --port 8001
"""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException
from langchain_core.messages import BaseMessage
from langgraph.types import Command
from pydantic import BaseModel
from yfinance import ticker

from plain_langgraph.filestore import BASE_DIR, MEMORY_NAMESPACE
from plain_langgraph.graph import build_initial_messages
from plain_langgraph.main import agent, checkpointer, store  # main.py is unmodified

from langfuse.langchain import CallbackHandler
from langchain_core.runnables.config import RunnableConfig
handler = CallbackHandler()
from uuid import uuid4

app = FastAPI(title="Stock Anomaly Triage API (plain LangGraph)")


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


def _run_result_to_response(result: dict, config:RunnableConfig) -> dict:
    if result.get("__interrupt__"):
        pending = result["__interrupt__"][0].value  # {"name": ..., "args": {...}} -- a single call, not a list
        return {"status": "interrupted", "pending_approval": pending,
                "config_id": config.get("configurable",{})["thread_id"]}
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
    edited_action: Optional[dict] = None  # required for "edit": {"name": ..., "args": {...}}
    message: Optional[str] = None  # required for "reject"


class TriageStartIn(BaseModel):
    ticker: Optional[str] = None  # only used to build the default prompt; path param is authoritative


# --------------------------------------------------------------------------
# Run lifecycle
# --------------------------------------------------------------------------

@app.post("/triage/{ticker}")
def start_triage(ticker: str):
    """Start (or continue) a triage run. Never blocks -- returns "completed"
    or "interrupted" with exactly one pending tool call."""
    config = _config(ticker)
    result = agent.invoke({"messages": build_initial_messages(ticker)}, config=config)
    return _run_result_to_response(result, config)


@app.post("/triage/{config_id}/decisions")
def submit_decision(config_id: str, decision: DecisionIn):
    """Resume with ONE decision for the current pending tool call. If
    another gated call follows immediately, the response will again be
    "interrupted" -- call this endpoint again for it."""
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    snapshot = agent.get_state(config)
    if not snapshot.next:
        raise HTTPException(400, "This thread has no pending interrupt to resume.")

    if decision.type == "edit" and not decision.edited_action:
        raise HTTPException(400, "edited_action is required when type='edit'.")
    if decision.type == "reject" and not decision.message:
        raise HTTPException(400, "message is required when type='reject'.")

    result = agent.invoke(Command(resume=decision.model_dump(exclude_none=True)), config=config)
    return _run_result_to_response(result, config)


# --------------------------------------------------------------------------
# Read-only inspection
# --------------------------------------------------------------------------

@app.get("/triage/{config_id}/state")
def get_state(config_id: str):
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
            }
        )
    if not rows:
        raise HTTPException(404, f"No checkpoints found for config_id '{config_id}'.")
    return {"config_id": config_id, "checkpoints": rows}


@app.get("/triage/{config_id}/findings")
def get_findings(config_id: str):
    """Read findings/<TICKER>.md directly off disk."""
    import os

    # Retrieve the ticker from the config or snapshot
    config = RunnableConfig(configurable={"thread_id": config_id},callbacks=[handler])
    snapshot = agent.get_state(config)
    ticker =str(snapshot.values.get("ticker"))

    path = os.path.join(BASE_DIR, "findings", f"{ticker.upper()}.md")
    if not os.path.exists(path):
        raise HTTPException(404, f"No findings file yet for {ticker.upper()}.")
    with open(path, "r", encoding="utf-8") as f:
        return {"ticker": ticker.upper(), "path": path, "content": f.read()}


# --------------------------------------------------------------------------
# Long-term memory (the Store)
# --------------------------------------------------------------------------

@app.get("/memory")
def list_memory():
    """Dump every namespace/item in the store. In this version everything
    lives under one fixed namespace (see filestore.MEMORY_NAMESPACE) since
    the agent isn't multi-user -- unlike a per-user setup, there's only one
    namespace to iterate here, but the endpoint stays generic."""
    namespaces = store.list_namespaces()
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
    ns = tuple(namespace.split("/"))
    items = store.search(ns)
    if not items:
        raise HTTPException(404, f"No items under namespace '{namespace}'.")
    return {
        "namespace": list(ns),
        "items": [
            {"key": i.key, "value": i.value, "created_at": _iso(i.created_at), "updated_at": _iso(i.updated_at)}
            for i in items
        ],
    }


def _iso(dt) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.astimezone(timezone.utc).isoformat()
    return str(dt)