"""Session persistence — save/restore conversation across restarts.

Storage: .microagent/sessions/{session_id}.jsonl
Each line is one message dict (JSON).
"""

from __future__ import annotations

import json
import time
from pathlib import Path


SESSIONS_DIR_NAME = ".microagent"
SESSIONS_SUBDIR = "sessions"


def sessions_dir(workdir: Path) -> Path:
    d = workdir / SESSIONS_DIR_NAME / SESSIONS_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_session(workdir: Path, session_id: str, messages: list[dict]) -> str:
    """Save messages to session file. Returns path."""
    d = sessions_dir(workdir)
    path = d / f"{session_id}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for msg in messages:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")
    return str(path)


def load_session(workdir: Path, session_id: str) -> list[dict] | None:
    """Load messages from session file. Returns None if not found."""
    d = sessions_dir(workdir)
    path = d / f"{session_id}.jsonl"
    if not path.exists():
        return None
    messages = []
    for line in path.read_text(encoding="utf-8").strip().split("\n"):
        try:
            messages.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return messages if messages else None


def list_sessions(workdir: Path) -> list[dict]:
    """List saved sessions with metadata."""
    d = sessions_dir(workdir)
    result = []
    for path in sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        # Count messages and get first user message
        lines = path.read_text(encoding="utf-8").strip().split("\n")
        msg_count = len(lines)
        first_user = ""
        for line in lines:
            try:
                msg = json.loads(line)
                if msg.get("role") == "user" and msg.get("content"):
                    first_user = msg["content"][:80]
                    break
            except json.JSONDecodeError:
                pass
        result.append({
            "id": path.stem,
            "messages": msg_count,
            "preview": first_user,
            "mtime": path.stat().st_mtime,
        })
    return result


def generate_session_id() -> str:
    """Generate a session ID from timestamp."""
    return f"sess_{int(time.time())}"


# ── Tool schemas ──

SESSION_SAVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "session_save",
        "description": "Save current conversation for later resume.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SESSION_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "session_list",
        "description": "List saved sessions.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def build_session_handlers(workdir: Path, messages: list[dict], session_id: str) -> dict:
    """Build session tool handlers."""

    def _save(**kwargs):
        path = save_session(workdir, session_id, messages)
        return f"Session saved: {session_id} ({len(messages)} messages)"

    def _list(**kwargs):
        sessions = list_sessions(workdir)
        if not sessions:
            return "No saved sessions"
        lines = []
        for s in sessions[:10]:
            from datetime import datetime
            ts = datetime.fromtimestamp(s["mtime"]).strftime("%Y-%m-%d %H:%M")
            lines.append(f"  {s['id']}: {s['messages']} msgs | {ts} | {s['preview']}")
        return "\n".join(lines)

    return {
        "session_save": _save,
        "session_list": _list,
    }
