"""Todo/Plan — Stateful TODO list with nag reminder.

The model writes the entire list each time (not append),
forcing it to maintain a coherent plan.

Reference: coding-agent-harness s05
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TODO_FILE = Path(".microagent/todos.json")

# Status values
PENDING = "pending"
IN_PROGRESS = "in_progress"
COMPLETED = "completed"


def todo_write(todos: list[dict[str, Any]]) -> str:
    """Write the full TODO list (replaces entire list).

    Each todo: {id: str, content: str, status: "pending"|"in_progress"|"completed"}
    """
    TODO_FILE.parent.mkdir(exist_ok=True)
    TODO_FILE.write_text(json.dumps(todos, ensure_ascii=False, indent=2), encoding="utf-8")
    return format_todos(todos)


def todo_read() -> list[dict[str, Any]]:
    """Read current TODO list."""
    if not TODO_FILE.exists():
        return []
    try:
        return json.loads(TODO_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, ValueError):
        return []


def format_todos(todos: list[dict[str, Any]]) -> str:
    """Format TODO list for display."""
    if not todos:
        return "(no tasks)"
    lines = []
    status_icons = {PENDING: "⬜", IN_PROGRESS: "🔄", COMPLETED: "✅"}
    for t in todos:
        icon = status_icons.get(t.get("status", ""), "⬜")
        content = t.get("content", "")
        lines.append(f"  {icon} {content}")
    return "\n".join(lines)


def todo_reminder() -> str:
    """Nag reminder: inject into each LLM turn to prevent drift.

    Returns a reminder string if there are in-progress tasks,
    empty string otherwise.
    """
    todos = todo_read()
    active = [t for t in todos if t.get("status") == IN_PROGRESS]
    if not active:
        return ""
    items = ", ".join(t.get("content", "")[:40] for t in active)
    return f"\n[Reminder: {len(active)} task(s) in progress: {items}]"


# ─── Tool schema for Function Calling ────────────────────

TODO_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "todo_write",
        "description": "Update the task plan. Replaces entire list — include ALL tasks, not just new ones. Status: pending/in_progress/completed.",
        "parameters": {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "Unique task id"},
                            "content": {"type": "string", "description": "Task description"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                                "description": "Task status",
                            },
                        },
                        "required": ["id", "content", "status"],
                    },
                    "description": "Full task list (replaces existing)",
                },
            },
            "required": ["todos"],
        },
    },
}


def todo_write_handler(todos: list[dict[str, Any]]) -> str:
    """Handler for Function Calling."""
    return todo_write(todos)
