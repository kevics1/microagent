"""Task System — persistent task graph with blockedBy dependencies.

State machine: pending → in_progress → completed
blockedBy creates a DAG — task can't be claimed until all blockers completed.
File-based persistence: tasks survive across sessions.

Reference: coding-agent-harness s12
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

TASKS_DIR_NAME = ".microagent"
TASKS_SUBDIR = "tasks"


def tasks_dir(workdir: Path) -> Path:
    """Return tasks directory, creating if needed."""
    d = workdir / TASKS_DIR_NAME / TASKS_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Task:
    id: str
    subject: str
    status: str = "pending"  # pending → in_progress → completed
    owner: str = ""
    blockedBy: list[str] = field(default_factory=list)
    created_at: float = 0.0


def create_task(workdir: Path, subject: str, blocked_by: list[str] | None = None) -> str:
    """Create a new task. Returns task id."""
    task_id = f"task_{uuid.uuid4().hex[:8]}"
    task = Task(
        id=task_id,
        subject=subject,
        blockedBy=blocked_by or [],
        created_at=time.time(),
    )
    save_task(workdir, task)
    return task_id


def save_task(workdir: Path, task: Task) -> None:
    """Persist task to disk."""
    path = tasks_dir(workdir) / f"{task.id}.json"
    path.write_text(json.dumps(asdict(task), indent=2), encoding="utf-8")


def load_task(workdir: Path, task_id: str) -> Task | None:
    """Load task from disk. Returns None if not found."""
    path = tasks_dir(workdir) / f"{task_id}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return Task(**data)


def list_tasks(workdir: Path) -> list[Task]:
    """List all tasks, sorted by created_at."""
    d = tasks_dir(workdir)
    tasks = []
    for f in sorted(d.glob("task_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            tasks.append(Task(**data))
        except (json.JSONDecodeError, KeyError):
            continue
    return tasks


def can_start(workdir: Path, task: Task) -> bool:
    """Check all blockers are completed."""
    for bid in task.blockedBy:
        blocker = load_task(workdir, bid)
        if not blocker or blocker.status != "completed":
            return False
    return True


def claim_task(workdir: Path, task_id: str, owner: str = "agent") -> str:
    """Claim a task: set status to in_progress."""
    task = load_task(workdir, task_id)
    if not task:
        return f"Task {task_id} not found"
    if task.status != "pending":
        return f"Task {task_id} is {task.status}, not claimable"
    if not can_start(workdir, task):
        blockers = [bid for bid in task.blockedBy
                    if load_task(workdir, bid) and load_task(workdir, bid).status != "completed"]
        return f"Task {task_id} is blocked by: {', '.join(blockers)}"
    task.status = "in_progress"
    task.owner = owner
    save_task(workdir, task)
    return f"Claimed {task_id}: {task.subject}"


def complete_task(workdir: Path, task_id: str) -> str:
    """Complete a task."""
    task = load_task(workdir, task_id)
    if not task:
        return f"Task {task_id} not found"
    if task.status != "in_progress":
        return f"Task {task_id} is {task.status}, must be in_progress to complete"
    task.status = "completed"
    save_task(workdir, task)
    return f"Completed {task_id}: {task.subject}"


def delete_task(workdir: Path, task_id: str) -> str:
    """Delete a task."""
    path = tasks_dir(workdir) / f"{task_id}.json"
    if not path.exists():
        return f"Task {task_id} not found"
    path.unlink()
    return f"Deleted {task_id}"


def format_task(task: Task) -> str:
    """Format a single task for display."""
    icons = {"pending": "⬜", "in_progress": "🔄", "completed": "✅"}
    icon = icons.get(task.status, "?")
    blockers = f" (blocked by: {', '.join(task.blockedBy)})" if task.blockedBy else ""
    owner = f" [{task.owner}]" if task.owner else ""
    return f"{icon} {task.id}: {task.subject}{owner}{blockers}"


def format_tasks(tasks: list[Task]) -> str:
    """Format task list for display."""
    if not tasks:
        return "No tasks"
    return "\n".join(format_task(t) for t in tasks)


# Tool schemas
TASK_CREATE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "task_create",
        "description": "Create a new task with optional dependencies. Tasks are persistent across sessions.",
        "parameters": {
            "type": "object",
            "properties": {
                "subject": {
                    "type": "string",
                    "description": "Task description",
                },
                "blocked_by": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Task ids that must complete before this task can start",
                },
            },
            "required": ["subject"],
        },
    },
}

TASK_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "task_list",
        "description": "List all tasks with their status and dependencies.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

TASK_CLAIM_SCHEMA = {
    "type": "function",
    "function": {
        "name": "task_claim",
        "description": "Claim a pending task (set to in_progress). Task must not be blocked.",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "Task id to claim",
                },
            },
            "required": ["task_id"],
        },
    },
}

TASK_COMPLETE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "task_complete",
        "description": "Mark an in_progress task as completed.",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "Task id to complete",
                },
            },
            "required": ["task_id"],
        },
    },
}


def build_task_handlers(workdir: Path) -> dict:
    """Build task tool handlers with workdir closure."""
    return {
        "task_create": lambda **kwargs: _handle_task_create(workdir, kwargs),
        "task_list": lambda **kwargs: _handle_task_list(workdir),
        "task_claim": lambda **kwargs: _handle_task_claim(workdir, kwargs),
        "task_complete": lambda **kwargs: _handle_task_complete(workdir, kwargs),
    }


def _handle_task_create(workdir: Path, kwargs: dict) -> str:
    subject = kwargs.get("subject", "")
    if not subject:
        return "Error: subject is required"
    blocked_by = kwargs.get("blocked_by", [])
    task_id = create_task(workdir, subject, blocked_by)
    return f"Created {task_id}: {subject}"


def _handle_task_list(workdir: Path) -> str:
    tasks = list_tasks(workdir)
    return format_tasks(tasks)


def _handle_task_claim(workdir: Path, kwargs: dict) -> str:
    task_id = kwargs.get("task_id", "")
    if not task_id:
        return "Error: task_id is required"
    return claim_task(workdir, task_id)


def _handle_task_complete(workdir: Path, kwargs: dict) -> str:
    task_id = kwargs.get("task_id", "")
    if not task_id:
        return "Error: task_id is required"
    return complete_task(workdir, task_id)
