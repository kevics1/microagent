"""Background Tasks — slow ops run in daemon threads, don't block the loop.

Flow:
1. should_run_background() detects slow command
2. start_background_task() runs in daemon thread, returns placeholder
3. Next loop iteration: collect_background_results() checks completions
4. Completed results injected as <task_notification> into messages

Reference: coding-agent-harness s13
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Commands that typically take >5 seconds
SLOW_PATTERNS = [
    "npm install", "pip install", "docker build",
    "pytest", "make", "cargo build", "yarn install",
    "python -m pytest", "python -m unittest",
    "pip install -e .", "npm run build",
]

BG_TIMEOUT = 300  # 5 min timeout for background commands


@dataclass
class BackgroundTask:
    id: str
    command: str
    done: bool = False
    output: str = ""
    exit_code: int | None = None
    thread: threading.Thread | None = field(default=None, repr=False)


# Global registry of active background tasks
_active_tasks: dict[str, BackgroundTask] = {}


def should_run_background(command: str) -> bool:
    """Heuristic: detect commands that should run in background."""
    cmd_lower = command.lower()
    return any(p in cmd_lower for p in SLOW_PATTERNS)


def start_background_task(
    command: str,
    workdir: Path,
    on_complete: Callable[[BackgroundTask], None] | None = None,
) -> str:
    """Start a command in a background daemon thread.

    Returns bg_id for tracking. Caller gets a placeholder immediately.
    """
    bg_id = f"bg_{uuid.uuid4().hex[:6]}"
    task = BackgroundTask(id=bg_id, command=command)

    def worker():
        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=BG_TIMEOUT,
            )
            task.output = (result.stdout or "") + (result.stderr or "")
            task.exit_code = result.returncode
        except subprocess.TimeoutExpired:
            task.output = f"[Background task timed out after {BG_TIMEOUT}s]"
            task.exit_code = -1
        except Exception as e:
            task.output = f"[Background task error: {e}]"
            task.exit_code = -1
        finally:
            task.done = True
            if on_complete:
                on_complete(task)

    thread = threading.Thread(target=worker, daemon=True)
    task.thread = thread
    thread.start()

    _active_tasks[bg_id] = task
    return bg_id


def collect_background_results() -> list[dict]:
    """Check completed bg tasks, return notifications.

    Called each loop iteration before LLM call.
    Removes completed tasks from registry.
    """
    notifications = []
    for bg_id, task in list(_active_tasks.items()):
        if task.done:
            output = task.output[-2000:] if task.output else "(no output)"
            status = "✅" if task.exit_code == 0 else f"❌ (exit {task.exit_code})"
            notifications.append({
                "type": "task_notification",
                "id": bg_id,
                "command": task.command[:80],
                "status": status,
                "output": output,
            })
            del _active_tasks[bg_id]
    return notifications


def format_notifications(notifications: list[dict]) -> str:
    """Format notifications for injection into messages."""
    if not notifications:
        return ""
    parts = []
    for n in notifications:
        parts.append(
            f"<task_notification id=\"{n['id']}\">\n"
            f"Command: {n['command']}\n"
            f"Status: {n['status']}\n"
            f"Output:\n{n['output']}\n"
            f"</task_notification>"
        )
    return "\n\n".join(parts)


def list_active_tasks() -> list[dict]:
    """List currently running background tasks."""
    result = []
    for bg_id, task in _active_tasks.items():
        result.append({
            "id": bg_id,
            "command": task.command[:80],
            "done": task.done,
        })
    return result


def kill_background_task(bg_id: str) -> str:
    """Cancel a background task by id. Best-effort."""
    task = _active_tasks.get(bg_id)
    if not task:
        return f"Background task {bg_id} not found"
    if task.done:
        return f"Background task {bg_id} already completed"
    # Can't truly kill a running subprocess thread safely,
    # but we can mark it and remove from registry
    task.output = "[Cancelled by user]"
    task.exit_code = -1
    task.done = True
    del _active_tasks[bg_id]
    return f"Cancelled {bg_id}"


# Tool schema for background task management
BG_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "bg_list",
        "description": "List currently running background tasks.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

BG_KILL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "bg_kill",
        "description": "Cancel a running background task by id.",
        "parameters": {
            "type": "object",
            "properties": {
                "bg_id": {
                    "type": "string",
                    "description": "Background task id to cancel",
                },
            },
            "required": ["bg_id"],
        },
    },
}
