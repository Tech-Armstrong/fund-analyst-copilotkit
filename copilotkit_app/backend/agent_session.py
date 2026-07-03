"""
Agent session manager for the CopilotKit / AG-UI backend.

This module reuses the EXACT same agent brain as the Streamlit app:
it dynamically imports the project-root `main.py` once (executing all of its
module-level setup: LLMs, SQLite, Neo4j, DSPy router, tools, agents) and then
builds one `ConversationControlLayer` (CCL) per conversation thread.

Mirrors the loader in `app.py::initialize_ccl()` so behaviour is identical
between the Streamlit (8501) and CopilotKit (3000) experiments.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from typing import Optional

# ------------------------------------------------------------------
# Resolve the project root (two levels up: backend/ -> copilotkit_app/ -> root)
# ------------------------------------------------------------------
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(_THIS_DIR, "..", ".."))


# ------------------------------------------------------------------
# Module-level singletons (loaded once, shared across all threads)
# ------------------------------------------------------------------
_main_mod = None
_ConversationControlLayer = None
_HybridChatMessageHistory = None  # may stay None if memory.py is absent
_load_lock = threading.Lock()
_load_error: Optional[str] = None

# Per-thread CCL registry: thread_id -> ConversationControlLayer
_ccl_registry: dict[str, object] = {}
_registry_lock = threading.Lock()


def _load_backend() -> None:
    """Import main.py + CCL + memory exactly once. Thread-safe."""
    global _main_mod, _ConversationControlLayer, _HybridChatMessageHistory, _load_error

    if _main_mod is not None or _load_error is not None:
        return

    with _load_lock:
        if _main_mod is not None or _load_error is not None:
            return

        try:
            # Make the project root importable and the active working dir,
            # matching what app.py does (main.py expects to find its data files).
            if PROJECT_ROOT not in sys.path:
                sys.path.insert(0, PROJECT_ROOT)
            os.chdir(PROJECT_ROOT)

            # (Re)import main.py as an isolated module named "main_module".
            if "main_module" in sys.modules:
                del sys.modules["main_module"]

            main_path = os.path.join(PROJECT_ROOT, "main.py")
            if not os.path.exists(main_path):
                _load_error = f"main.py not found at: {main_path}"
                return

            spec = importlib.util.spec_from_file_location("main_module", main_path)
            assert spec and spec.loader
            main_mod = importlib.util.module_from_spec(spec)
            sys.modules["main_module"] = main_mod
            spec.loader.exec_module(main_mod)

            from conversation_control_layer import ConversationControlLayer

            # Optional hybrid memory (same as app.py)
            try:
                from memory import HybridChatMessageHistory
            except ImportError:
                HybridChatMessageHistory = None  # type: ignore[assignment]

            _main_mod = main_mod
            _ConversationControlLayer = ConversationControlLayer
            _HybridChatMessageHistory = HybridChatMessageHistory

        except Exception:
            import traceback

            _load_error = traceback.format_exc()


def _build_ccl():
    """Construct a fresh CCL wired to the shared main.py functions."""
    assert _main_mod is not None and _ConversationControlLayer is not None

    summary_llm = None
    memory = None
    if _HybridChatMessageHistory is not None:
        mem_llm = getattr(_main_mod, "summary_llm", None) or _main_mod.llm
        summary_llm = mem_llm
        memory = _HybridChatMessageHistory(mem_llm, buffer_size=6, max_messages=10)

    return _ConversationControlLayer(
        llm=_main_mod.llm,
        route_query_fn=_main_mod.route_query,
        execute_sql_fn=_main_mod.execute_sql_agent,
        execute_graphdb_fn=_main_mod.execute_graphdb_agent,
        memory=memory,
        summary_llm=summary_llm,
    )


def warmup() -> Optional[str]:
    """
    Eagerly load the backend (DB/LLM connections). Call at server startup so
    the first user request is fast. Returns an error string on failure, else None.
    """
    _load_backend()
    return _load_error


def get_ccl(thread_id: str):
    """
    Return the CCL bound to `thread_id`, creating it on first use.

    Each thread gets its own dialogue stack + hybrid memory, while the heavy
    main.py objects (LLMs, DB connections, agents) are shared across all threads.
    """
    _load_backend()
    if _load_error is not None:
        raise RuntimeError(f"Backend failed to initialize:\n{_load_error}")

    with _registry_lock:
        ccl = _ccl_registry.get(thread_id)
        if ccl is None:
            ccl = _build_ccl()
            _ccl_registry[thread_id] = ccl
        return ccl


def reset_ccl(thread_id: str) -> None:
    """Drop a thread's CCL so the next message starts a clean conversation."""
    with _registry_lock:
        _ccl_registry.pop(thread_id, None)


def get_llm():
    """Return the shared LLM from main.py (used for chart extraction), or None."""
    _load_backend()
    if _load_error is not None or _main_mod is None:
        return None
    return getattr(_main_mod, "llm", None)
