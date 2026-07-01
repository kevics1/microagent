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
    """Brief description of all available tools — auto-generated from schemas."""
    # Collect tool descriptions from ALL_TOOL_SCHEMAS (dynamic, single source of truth)
    from microagent.agent import ALL_TOOL_SCHEMAS
    from microagent.mcp import get_all_mcp_schemas

    tool_descriptions = []
    for schema in ALL_TOOL_SCHEMAS:
        fn = schema.get("function", {})
        name = fn.get("name", "")
        desc = fn.get("description", "")[:80]
        if name:
            tool_descriptions.append(f"- {name}: {desc}")

    # Add MCP tools dynamically
    for schema in get_all_mcp_schemas():
        fn = schema.get("function", {})
        name = fn.get("name", "")
        desc = fn.get("description", "")[:60]
        if name:
            tool_descriptions.append(f"- {name}: {desc}")

    return "## Available Tools\n" + "\n".join(tool_descriptions)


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

# Sections that can be disabled — reset per session to avoid cross-session pollution
_disabled_sections: set[str] = set()


def disable_section(name: str) -> None:
    """Disable a prompt section by name."""
    _disabled_sections.add(name)


def enable_section(name: str) -> None:
    """Re-enable a prompt section."""
    _disabled_sections.discard(name)


def reset_sections() -> None:
    """Reset all disabled sections — call at session start."""
    _disabled_sections.clear()


def load_custom_prompt(workdir: Path) -> str | None:
    """Load custom prompt override from .microagent/prompt.md."""
    path = workdir / ".microagent" / "prompt.md"
    if path.exists():
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return None


def build_system_prompt(context: dict) -> str:
    """Assemble system prompt from sections at runtime.

    Why: prompt must reflect current state (active todos, workspace, mode, etc.)
    not static text. Empty sections omitted to save tokens.

    Custom override: if .microagent/prompt.md exists, its content replaces
    the identity section. Other sections still appended.
    """
    # Check for custom prompt override
    workdir = context.get("workdir", ".")
    custom = load_custom_prompt(Path(workdir)) if workdir else None

    sections = []
    for key, value in PROMPT_SECTIONS:
        if key in _disabled_sections:
            continue
        # Replace identity with custom prompt if available
        if key == "identity" and custom:
            sections.append(custom)
            continue
        if callable(value):
            content = value(context)
        else:
            content = value
        if content:
            sections.append(content)
    return "\n\n".join(sections)
