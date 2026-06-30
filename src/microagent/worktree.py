"""Worktree — git worktree isolation per task.

s18: Each task gets its own git worktree for file isolation.
Teammate cwd auto-switches when claiming a bound worktree.

Reference: coding-agent-harness s18
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

WORKTREES_DIR_NAME = ".worktrees"


def worktrees_dir(workdir: Path) -> Path:
    d = workdir / WORKTREES_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def validate_worktree_name(name: str) -> str | None:
    """Return error message if name invalid, None if valid."""
    if not re.match(r'^[A-Za-z0-9._-]{1,64}$', name):
        return f"Invalid worktree name: {name} (use [A-Za-z0-9._-]{{1,64}})"
    return None


def _run_git(args: list[str], cwd: str | Path = ".") -> tuple[bool, str]:
    """Run git command, return (success, output)."""
    try:
        result = subprocess.run(
            ["git"] + args,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.returncode == 0, (result.stdout or result.stderr).strip()
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return False, str(e)


def create_worktree(workdir: Path, name: str, task_id: str = "") -> str:
    """Create a git worktree with branch wt/{name}."""
    err = validate_worktree_name(name)
    if err:
        return f"Error: {err}"

    # Check if workdir is a git repo
    ok, _ = _run_git(["rev-parse", "--git-dir"], cwd=workdir)
    if not ok:
        return "Error: not a git repository. Initialize with 'git init' first."

    path = worktrees_dir(workdir) / name
    if path.exists():
        return f"Error: worktree '{name}' already exists"

    ok, result = _run_git(["worktree", "add", str(path), "-b", f"wt/{name}", "HEAD"], cwd=workdir)
    if not ok:
        return f"Error: {result}"

    _log_event(workdir, "create", name, task_id)
    msg = f"Worktree '{name}' created at {path}"
    if task_id:
        msg += f" (bound to task {task_id})"
    return msg


def remove_worktree(workdir: Path, name: str, discard_changes: bool = False) -> str:
    """Remove a worktree and its branch."""
    path = worktrees_dir(workdir) / name
    if not path.exists():
        return f"Error: worktree '{name}' not found"

    if not discard_changes:
        files, commits = _count_worktree_changes(path)
        if files > 0 or commits > 0:
            return f"有未提交改动 ({files} files, {commits} commits). 使用 discard_changes=true 或 keep_worktree"

    _run_git(["worktree", "remove", str(path), "--force"], cwd=workdir)
    _run_git(["branch", "-D", f"wt/{name}"], cwd=workdir)
    _log_event(workdir, "remove", name)
    return f"Worktree '{name}' removed"


def keep_worktree(workdir: Path, name: str) -> str:
    """Keep worktree for review (don't delete)."""
    _log_event(workdir, "keep", name)
    return f"Worktree '{name}' kept for review (branch: wt/{name})"


def list_worktrees(workdir: Path) -> list[dict]:
    """List all worktrees with status."""
    wt_dir = worktrees_dir(workdir)
    if not wt_dir.exists():
        return []
    result = []
    for path in sorted(wt_dir.iterdir()):
        if path.is_dir() and not path.name.startswith("."):
            files, commits = _count_worktree_changes(path)
            result.append({
                "name": path.name,
                "path": str(path),
                "uncommitted_files": files,
                "unpushed_commits": commits,
            })
    return result


def get_worktree_path(workdir: Path, name: str) -> str | None:
    """Get worktree path by name, or None."""
    path = worktrees_dir(workdir) / name
    return str(path) if path.exists() else None


def _count_worktree_changes(path: Path) -> tuple[int, int]:
    """Count uncommitted files and unpushed commits.

    Fallback: if no upstream is configured, count all commits on the branch
    that are not on any remote-tracking branch.
    """
    files = 0
    ok, out = _run_git(["status", "--porcelain"], cwd=path)
    if ok and out:
        files = len(out.strip().split("\n"))

    commits = 0
    # Try upstream-based count first
    ok, out = _run_git(["log", "@{u}..HEAD", "--oneline"], cwd=path)
    if ok and out:
        commits = len(out.strip().split("\n"))
    else:
        # Fallback: no upstream — count commits not on any remote branch
        ok, out = _run_git(["log", "HEAD", "--oneline", "-10"], cwd=path)
        if ok and out:
            # Check if any remote tracking exists
            ok2, _ = _run_git(["rev-parse", "--abbrev-ref", "@{u}"], cwd=path)
            if not ok2:
                # No upstream at all — report total local commits (capped)
                commits = len(out.strip().split("\n"))
            # else: upstream exists but log failed for other reason — 0

    return files, commits


def _log_event(workdir: Path, event_type: str, worktree_name: str, task_id: str = "") -> None:
    wt_dir = worktrees_dir(workdir)
    event = {
        "type": event_type,
        "worktree": worktree_name,
        "task_id": task_id,
        "ts": time.time(),
    }
    with open(wt_dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


# ── Tool schemas ──

WT_CREATE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "wt_create",
        "description": "Create an isolated git worktree for a task.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Worktree name (alphanumeric, hyphens, dots)"},
                "task_id": {"type": "string", "description": "Optional task ID to bind this worktree to"},
            },
            "required": ["name"],
        },
    },
}

WT_REMOVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "wt_remove",
        "description": "Remove a worktree and its branch. Use discard_changes=true to force removal with uncommitted changes.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Worktree name to remove"},
                "discard_changes": {"type": "boolean", "description": "Force removal even with uncommitted changes"},
            },
            "required": ["name"],
        },
    },
}

WT_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "wt_list",
        "description": "List all worktrees with their status.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

WT_KEEP_SCHEMA = {
    "type": "function",
    "function": {
        "name": "wt_keep",
        "description": "Keep a worktree for review instead of removing it.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Worktree name to keep"},
            },
            "required": ["name"],
        },
    },
}


def build_worktree_handlers(workdir: Path) -> dict:
    """Build worktree tool handlers."""

    def _create(**kwargs):
        name = kwargs.get("name", "")
        task_id = kwargs.get("task_id", "")
        return create_worktree(workdir, name, task_id)

    def _remove(**kwargs):
        name = kwargs.get("name", "")
        discard = kwargs.get("discard_changes", False)
        return remove_worktree(workdir, name, discard)

    def _list(**kwargs):
        wts = list_worktrees(workdir)
        if not wts:
            return "No worktrees"
        lines = []
        for wt in wts:
            changes = f" ({wt['uncommitted_files']} files, {wt['unpushed_commits']} commits)" if wt["uncommitted_files"] or wt["unpushed_commits"] else ""
            lines.append(f"  {wt['name']}: {wt['path']}{changes}")
        return "\n".join(lines)

    def _keep(**kwargs):
        name = kwargs.get("name", "")
        return keep_worktree(workdir, name)

    return {
        "wt_create": _create,
        "wt_remove": _remove,
        "wt_list": _list,
        "wt_keep": _keep,
    }
