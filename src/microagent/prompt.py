"""System Prompt — Runtime assembly from independent sections.

Each section assembles its own data. Empty sections omitted.
Conditional sections reflect current state, not static text.

Reference: coding-agent-harness s10
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from microagent.modes import PLAN, ACT, MODE_INSTRUCTIONS
from microagent.skills import list_skills as list_skills_catalog
from microagent.todo import todo_read, format_todos


# ─── Section generators ──────────────────────────────────

def section_identity() -> str:
    """Agent identity and core rules."""
    return """You are a file system agent. You can read, write, search files, run commands, and manage tasks.

Rules:
- Always read files before modifying them
- Verify your changes by running tests/commands
- Be precise: read specific sections, make targeted edits
- Use todo_write to plan multi-step tasks before starting
- Report what you did and the result when done"""


def section_workspace(workdir: str) -> str:
    return f"Workspace: {workdir}"


def section_mode(mode: str) -> str:
    """Mode instruction — plan or act."""
    return MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS[ACT])


def section_todos() -> str:
    """Active task plan — only if tasks exist."""
    todos = todo_read()
    if not todos:
        return ""
    return f"## Current Tasks\n{format_todos(todos)}"


def section_tools_summary() -> str:
    """Brief description of all available tools."""
    return """## Available Tools
- read_file: Read file content with line numbers
- write_file: Write content to file (overwrites)
- list_directory: List files and directories
- search_files: Search with regex in files
- run_command: Run shell command (slow commands auto-run in background)
- todo_write: Update task plan (replaces entire list)
- memory_write: Save durable fact to memory for future sessions
- memory_read: Read memory files or list all memories
- subagent_spawn: Spawn isolated subagent for a sub-task (returns conclusion only)
- skill_list: List available skills
- skill_load: Load full skill content on demand
- bg_list: List running background tasks
- bg_kill: Cancel a background task
- task_create: Create a persistent task with optional dependencies
- task_list: List all tasks with status
- task_claim: Claim a pending task (set in_progress)
- task_complete: Mark an in_progress task as completed
- mcp_connect: Connect to an MCP server for external tools
- mcp_disconnect: Disconnect from an MCP server
- mcp_list: List connected MCP servers
- team_send: Send message to a teammate
- team_receive: Check inbox for messages
- team_list: List teammate inboxes
- auto_start: Start autonomous agent (auto-claims tasks)
- auto_stop: Stop autonomous agent
- auto_status: Show autonomous agents status
- wt_create: Create isolated git worktree
- wt_remove: Remove worktree
- wt_list: List worktrees
- wt_keep: Keep worktree for review"""


def section_memories(memories: str) -> str:
    """Memory context — only if memories exist."""
    if not memories:
        return ""
    return f"## Memories\n{memories}"


def section_skills(workdir: str) -> str:
    """Skill catalog — compact listing injected into system prompt."""
    catalog = list_skills_catalog(Path(workdir))
    if not catalog:
        return ""
    return f"## Available Skills\n{catalog}\nUse skill_load(name) to load full skill content when needed."


# ─── Runtime assembly ────────────────────────────────────

# Sections ordered by importance. Callable sections receive context dict.
PROMPT_SECTIONS: list[tuple[str, str | Callable]] = [
    ("identity", lambda ctx: section_identity()),
    ("workspace", lambda ctx: section_workspace(ctx.get("workdir", "."))),
    ("mode", lambda ctx: section_mode(ctx.get("mode", ACT))),
    ("memories", lambda ctx: section_memories(ctx.get("memories", ""))),
    ("skills", lambda ctx: section_skills(ctx.get("workdir", "."))),
    ("tools", lambda ctx: section_tools_summary()),
    ("todos", lambda ctx: section_todos()),
]


def build_system_prompt(context: dict) -> str:
    """Assemble system prompt from sections at runtime.

    Why: prompt must reflect current state (active todos, workspace, mode, etc.)
    not static text. Empty sections omitted to save tokens.
    """
    sections = []
    for key, value in PROMPT_SECTIONS:
        if callable(value):
            content = value(context)
        else:
            content = value
        if content:
            sections.append(content)
    return "\n\n".join(sections)
