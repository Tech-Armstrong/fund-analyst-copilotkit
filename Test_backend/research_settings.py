"""
Standing instructions for the fund-researcher subagent, written by the user
(e.g. "always include downside capture; benchmark vs Nifty 500 TRI; keep the
summary to 3 bullets"). Stored in a small JSON file and read on every model
call of the subagent (ResearchInstructionsMiddleware in main.py), so edits
apply to the next research run without a restart.

Env: RESEARCH_SETTINGS_FILE=path  (default: Test_backend/research_settings.json)
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATH = Path(os.environ.get("RESEARCH_SETTINGS_FILE") or HERE / "research_settings.json")
MAX_CHARS = 4000

_lock = threading.Lock()


def get_instructions() -> str:
    try:
        return str(json.loads(PATH.read_text(encoding="utf-8")).get("instructions", ""))
    except (OSError, ValueError):
        return ""


def get() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"instructions": str(data.get("instructions", "")), "updated_ms": data.get("updated_ms")}


def set_instructions(text: str) -> dict:
    text = (text or "").strip()[:MAX_CHARS]
    data = {"instructions": text, "updated_ms": int(time.time() * 1000)}
    with _lock:
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(PATH)
    return data
