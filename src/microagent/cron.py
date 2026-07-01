"""P3-14: Cron scheduler — periodic task execution.

Stores cron jobs in .microagent/cron.json. Runs a daemon thread that
checks schedules and injects user messages into the agent loop.
"""

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable


# ── Cron entry schema ─────────────────────────────────────

# {
#   "id": "job_001",
#   "schedule": "every 30m",       # "every Ns/Nm/Nh" or "cron: */5 * * * *"
#   "task": "Check build status",
#   "enabled": true,
#   "last_run": null,
#   "created": "2026-01-01T00:00:00"
# }


def _parse_interval(schedule: str) -> float:
    """Parse 'every Ns/Nm/Nh' to seconds. Returns 0 if unparseable."""
    schedule = schedule.strip().lower()
    if schedule.startswith("every "):
        val = schedule[6:].strip()
        try:
            if val.endswith("s"):
                return float(val[:-1])
            elif val.endswith("m"):
                return float(val[:-1]) * 60
            elif val.endswith("h"):
                return float(val[:-1]) * 3600
            else:
                return float(val)  # bare number = seconds
        except ValueError:
            return 0
    return 0


class CronScheduler:
    """Lightweight cron scheduler backed by JSON file."""

    def __init__(self, workdir: Path, on_task: Callable[[str], None] | None = None):
        self._workdir = workdir
        self._config_path = workdir / ".microagent" / "cron.json"
        self._on_task = on_task
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    # ── Persistence ────────────────────────────────────────

    def _load_jobs(self) -> list[dict]:
        if not self._config_path.exists():
            return []
        try:
            return json.loads(self._config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save_jobs(self, jobs: list[dict]) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")

    # ── CRUD ───────────────────────────────────────────────

    def add_job(self, schedule: str, task: str, job_id: str | None = None) -> dict:
        """Add a cron job. Returns the job dict."""
        jobs = self._load_jobs()
        if job_id is None:
            # Use timestamp to avoid ID collision after deletions
            job_id = f"cron_{int(time.time() * 1000) % 10_000_000:07d}"
        job = {
            "id": job_id,
            "schedule": schedule,
            "task": task,
            "enabled": True,
            "last_run": None,
            "created": datetime.now().isoformat(),
        }
        jobs.append(job)
        self._save_jobs(jobs)
        return job

    def remove_job(self, job_id: str) -> bool:
        """Remove a cron job by id. Returns True if found."""
        jobs = self._load_jobs()
        before = len(jobs)
        jobs = [j for j in jobs if j["id"] != job_id]
        if len(jobs) < before:
            self._save_jobs(jobs)
            return True
        return False

    def list_jobs(self) -> list[dict]:
        """List all cron jobs."""
        return self._load_jobs()

    def toggle_job(self, job_id: str, enabled: bool | None = None) -> dict | None:
        """Toggle or set enabled state. Returns updated job or None."""
        jobs = self._load_jobs()
        for job in jobs:
            if job["id"] == job_id:
                job["enabled"] = enabled if enabled is not None else not job.get("enabled", True)
                self._save_jobs(jobs)
                return job
        return None

    # ── Daemon ─────────────────────────────────────────────

    def start(self) -> None:
        """Start the scheduler daemon thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="cron-scheduler")
        self._thread.start()

    def stop(self) -> None:
        """Stop the scheduler daemon."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

    def _run_loop(self) -> None:
        """Main loop: check every 10s for due jobs."""
        while not self._stop_event.is_set():
            self._check_and_run()
            self._stop_event.wait(10)

    def _check_and_run(self) -> None:
        """Check all enabled jobs and run those that are due."""
        jobs = self._load_jobs()
        now = time.time()
        changed = False
        for job in jobs:
            if not job.get("enabled", True):
                continue
            interval = _parse_interval(job.get("schedule", ""))
            if interval <= 0:
                continue
            last = job.get("last_run")
            # First run or interval elapsed
            if last is None or (now - last) >= interval:
                job["last_run"] = now
                changed = True
                if self._on_task:
                    try:
                        self._on_task(job["task"])
                    except Exception:
                        pass
        if changed:
            self._save_jobs(jobs)

    # ── Tool schemas ───────────────────────────────────────

    def cron_add(self, schedule: str, task: str, **kw) -> str:
        job = self.add_job(schedule, task)
        return f"Cron job added: {job['id']} — every '{schedule}': {task}"

    def cron_remove(self, job_id: str, **kw) -> str:
        if self.remove_job(job_id):
            return f"Cron job removed: {job_id}"
        return f"Error: Cron job not found: {job_id}"

    def cron_list(self, **kw) -> str:
        jobs = self.list_jobs()
        if not jobs:
            return "No cron jobs configured"
        lines = []
        for j in jobs:
            status = "✅" if j.get("enabled", True) else "⏸️"
            lines.append(f"  {status} {j['id']}: {j['schedule']} — {j['task']}")
        return "\n".join(lines)


# ── Tool schemas for agent registration ───────────────────

CRON_ADD_SCHEMA = {
    "type": "function",
    "function": {
        "name": "cron_add",
        "description": "Add a periodic cron job. Schedule format: 'every 30m', 'every 1h', 'every 10s'.",
        "parameters": {
            "type": "object",
            "properties": {
                "schedule": {"type": "string", "description": "Interval, e.g. 'every 30m', 'every 1h'"},
                "task": {"type": "string", "description": "Task description to execute periodically"},
            },
            "required": ["schedule", "task"],
        },
    },
}

CRON_REMOVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "cron_remove",
        "description": "Remove a cron job by ID.",
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Cron job ID to remove"},
            },
            "required": ["job_id"],
        },
    },
}

CRON_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "cron_list",
        "description": "List all configured cron jobs.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}


def build_cron_handlers(scheduler: CronScheduler) -> dict[str, callable]:
    """Build cron tool handlers bound to a scheduler instance."""
    return {
        "cron_add": scheduler.cron_add,
        "cron_remove": scheduler.cron_remove,
        "cron_list": scheduler.cron_list,
    }
