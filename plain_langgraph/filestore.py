"""File tools — a hand-written replica of what deepagents' FilesystemBackend
+ StoreBackend + CompositeBackend give you for free.

Routing rule (identical to main.py's CompositeBackend in the deepagents
version): any path under MEMORY_PREFIX goes to the long-term Store;
everything else is a real file under BASE_DIR.
"""

import os
from datetime import datetime, timezone

from langchain_core.tools import tool
from langgraph.store.memory import InMemoryStore

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_PREFIX = "/memories/"
MEMORY_NAMESPACE = ("stock-anomaly-agent",)

# Set by main.py at startup (needs the same `store` instance the graph uses).
# _store = None
_store = InMemoryStore()  # default to a dummy store so the tools can be imported without main.py


def bind_store(store) -> None:
    global _store
    _store = store


def _is_memory_path(path: str) -> bool:
    return path.startswith(MEMORY_PREFIX)


def _memory_key(path: str) -> str:
    return path[len(MEMORY_PREFIX):]


def _disk_path(path: str) -> str:
    return os.path.join(BASE_DIR, path.lstrip("/"))


def read_memory_file_for_prompt() -> str:
    """Called once at startup (see main.py) to replicate deepagents'
    `memory=[...]` behavior: proactively load the memory file's content so
    it can be injected into the system prompt, instead of making the agent
    call read_file for it every run."""
    if _store is None:
        return ""
    item = _store.get(MEMORY_NAMESPACE, "triage-notes.md")
    return item.value.get("content", "") if item else ""


@tool
def ls(path: str = "/") -> list[str]:
    """List files under a directory path (real disk, or '/memories/' for
    long-term notes)."""
    if _is_memory_path(path):
        return [MEMORY_PREFIX + it.key for it in _store.search(MEMORY_NAMESPACE)]
    full = _disk_path(path)
    if not os.path.isdir(full):
        return []
    return sorted(os.listdir(full))


@tool
def read_file(path: str) -> str:
    """Read a file's full content. Use '/memories/triage-notes.md' for
    long-term notes, or a relative path like 'findings/NVDA.md' for real
    files on disk."""
    if _is_memory_path(path):
        item = _store.get(MEMORY_NAMESPACE, _memory_key(path))
        return item.value.get("content", "") if item else f"(no memory file at {path} yet)"
    full = _disk_path(path)
    if not os.path.exists(full):
        return f"(no file at {path} yet)"
    with open(full, "r", encoding="utf-8") as f:
        return f.read()


@tool
def write_file(path: str, content: str) -> str:
    """Create or overwrite a file. Use '/memories/triage-notes.md' for
    long-term notes (persists across tickers/runs), or a relative path like
    'findings/NVDA.md' for real files on disk."""
    if _is_memory_path(path):
        _store.put(
            MEMORY_NAMESPACE,
            _memory_key(path),
            {"content": content, "updated_at": datetime.now(timezone.utc).isoformat()},
        )
        return f"Wrote {path} to long-term memory."
    full = _disk_path(path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content)
    return f"Wrote {path} to disk."


@tool
def edit_file(path: str, old_str: str, new_str: str) -> str:
    """Replace one exact occurrence of old_str with new_str in a file.
    Works on both '/memories/...' paths and real disk paths."""
    current = read_file.invoke({"path":path})
    if current.startswith("(no ") :
        # Nothing to edit yet -- treat as a fresh write of just new_str.
        return write_file.invoke({"path":path,"content":new_str})
    if current.count(old_str) != 1:
        return f"Edit failed: old_str must match exactly once in {path} (found {current.count(old_str)})."
    updated = current.replace(old_str, new_str, 1)
    return write_file.invoke({"path":path, "content":updated})


FILE_TOOLS = [ls, read_file, write_file, edit_file]
