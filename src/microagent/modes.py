"""Agent modes — Plan vs Act.

Plan mode: Agent only reads and plans, does NOT modify files.
Act mode: Agent reads, plans, AND executes changes.

Why: users want to review a plan before letting the Agent loose on their code.
"""

from __future__ import annotations

PLAN = "plan"
ACT = "act"

# Mode-specific instruction injected into system prompt
MODE_INSTRUCTIONS = {
    PLAN: """## ⚠️ PLAN MODE
You are in PLAN mode. You may:
- Read files (read_file, list_directory, search_files)
- Run read-only commands (e.g. `ls`, `cat`, `git status`)
- Create a task plan with todo_write
You may NOT:
- Write or modify any files (write_file is BLOCKED)
- Run commands that change state (e.g. `pip install`, `rm`, `git commit`)
When you have a complete plan, tell the user to switch to act mode with /act.""",

    ACT: """## ACT MODE
You are in ACT mode. You may read, write, search files, run commands, and manage tasks freely.
Use todo_write to track your progress on multi-step tasks.""",
}


def is_read_only_command(command: str) -> bool:
    """Check if a shell command is safe in plan mode (read-only)."""
    # Commands that only read/display
    safe_prefixes = [
        "ls", "cat", "head", "tail", "find", "grep", "rg", "fd",
        "git status", "git log", "git diff", "git branch", "git show",
        "pwd", "which", "whoami", "echo", "type", "file",
        "wc", "sort", "uniq", "awk", "sed -n",  # sed print only
        "python -c \"import", "python -m pytest --collect",  # dry run
        "pytest --collect-only", "pytest -v --dry-run",
    ]
    cmd_lower = command.strip().lower()
    return any(cmd_lower.startswith(p) for p in safe_prefixes)
