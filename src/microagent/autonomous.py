"""Autonomous Agents — idle poll + auto-claim from task board.

s17: Teammate runs own loop: IDLE → WORK → SHUTDOWN.
IDLE: poll task board every N seconds, auto-claim when available.
WORK: execute claimed task via agent_loop, complete when done.
SHUTDOWN: exit on shutdown request.

Reference: coding-agent-harness s17
"""

from __future__ import annotations

import time
import threading
from pathlib import Path
from typing import Callable

from microagent.tasks import (
    load_task, save_task, tasks_dir, Task,
    list_tasks as _list_tasks,
)


POLL_INTERVAL = 5  # seconds


def scan_unclaimed_tasks(workdir: Path) -> Task | None:
    """Find first pending, unblocked, unclaimed task."""
    for task in _list_tasks(workdir):
        if task.status != "pending":
            continue
        if task.owner:
            continue
        # Check blockers
        if task.blockedBy:
            all_done = True
            for blocker_id in task.blockedBy:
                blocker = load_task(workdir, blocker_id)
                if not blocker or blocker.status != "completed":
                    all_done = False
                    break
            if not all_done:
                continue
        return task
    return None


def claim_task_for(workdir: Path, task_id: str, owner: str) -> str:
    """Claim a task for an autonomous agent."""
    task = load_task(workdir, task_id)
    if not task:
        return f"Task {task_id} not found"
    if task.status != "pending":
        return f"Task {task_id} is {task.status}, not claimable"
    if task.owner:
        return f"Task {task_id} already claimed by {task.owner}"
    task.status = "in_progress"
    task.owner = owner
    save_task(workdir, task)
    return f"Claimed {task_id}: {task.subject}"


def complete_task_for(workdir: Path, task_id: str, owner: str) -> str:
    """Complete a task owned by an agent."""
    task = load_task(workdir, task_id)
    if not task:
        return f"Task {task_id} not found"
    if task.owner != owner:
        return f"Task {task_id} not owned by {owner}"
    task.status = "completed"
    save_task(workdir, task)
    return f"Completed {task_id}"


class AutonomousAgent:
    """Runs in a daemon thread: IDLE → WORK → SHUTDOWN."""

    def __init__(
        self,
        name: str,
        workdir: Path,
        execute_fn: Callable[[str, str], str],  # (task_id, subject) → result
        poll_interval: float = POLL_INTERVAL,
    ):
        self.name = name
        self.workdir = workdir
        self.execute_fn = execute_fn
        self.poll_interval = poll_interval
        self.state = "IDLE"
        self.current_task_id: str | None = None
        self._thread: threading.Thread | None = None
        self._shutdown = False

    def start(self) -> str:
        """Start autonomous loop in daemon thread."""
        if self._thread and self._thread.is_alive():
            return f"{self.name} already running"
        self._shutdown = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return f"{self.name} started (autonomous)"

    def stop(self) -> str:
        """Signal shutdown."""
        self._shutdown = True
        return f"{self.name} shutting down"

    def status(self) -> dict:
        return {
            "name": self.name,
            "state": self.state,
            "current_task": self.current_task_id,
        }

    def _loop(self):
        while not self._shutdown:
            if self.state == "IDLE":
                task = scan_unclaimed_tasks(self.workdir)
                if task:
                    result = claim_task_for(self.workdir, task.id, self.name)
                    if "Claimed" in result:
                        self.state = "WORK"
                        self.current_task_id = task.id
                        # Execute in same thread
                        try:
                            self.execute_fn(task.id, task.subject)
                        except Exception:
                            pass
                        complete_task_for(self.workdir, task.id, self.name)
                        self.current_task_id = None
                        self.state = "IDLE"

            time.sleep(self.poll_interval)

        self.state = "SHUTDOWN"


# ── Tool schemas ──

AUTO_START_SCHEMA = {
    "type": "function",
    "function": {
        "name": "auto_start",
        "description": "Start an autonomous agent that auto-claims tasks from the task board.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Agent name"},
            },
            "required": ["name"],
        },
    },
}

AUTO_STOP_SCHEMA = {
    "type": "function",
    "function": {
        "name": "auto_stop",
        "description": "Stop an autonomous agent.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Agent name"},
            },
            "required": ["name"],
        },
    },
}

AUTO_STATUS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "auto_status",
        "description": "Show status of all autonomous agents.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

# Registry of running autonomous agents
_auto_agents: dict[str, AutonomousAgent] = {}


def build_auto_handlers(workdir: Path, execute_fn: Callable) -> dict:
    """Build autonomous agent tool handlers."""

    def _start(**kwargs):
        name = kwargs.get("name", "")
        if not name:
            return "Error: name required"
        if name in _auto_agents and _auto_agents[name]._thread and _auto_agents[name]._thread.is_alive():
            return f"Agent {name} already running"
        agent = AutonomousAgent(name, workdir, execute_fn)
        _auto_agents[name] = agent
        return agent.start()

    def _stop(**kwargs):
        name = kwargs.get("name", "")
        agent = _auto_agents.get(name)
        if not agent:
            return f"Agent {name} not found"
        return agent.stop()

    def _status(**kwargs):
        if not _auto_agents:
            return "No autonomous agents"
        lines = []
        for name, agent in _auto_agents.items():
            s = agent.status()
            lines.append(f"  {s['name']}: {s['state']} (task: {s['current_task'] or '-'})")
        return "\n".join(lines)

    return {
        "auto_start": _start,
        "auto_stop": _stop,
        "auto_status": _status,
    }
