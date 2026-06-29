"""Skills — two-level loading for reusable knowledge.

Level 1: Catalog (name + description) injected into system prompt. ~100 tokens/skill.
Level 2: load_skill(name) loads full content on demand.

Reference: coding-agent-harness s07
"""

from __future__ import annotations

import json
import re
from pathlib import Path

SKILLS_DIR_NAME = ".microagent"
SKILLS_SUBDIR = "skills"


def skills_dir(workdir: Path) -> Path:
    """Return skills directory, creating if needed."""
    d = workdir / SKILLS_DIR_NAME / SKILLS_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_skills(workdir: Path) -> str:
    """List skill catalog: name + description for each skill.

    This goes into the system prompt (compact, ~100 tokens per skill).
    """
    d = skills_dir(workdir)
    entries = []
    for f in sorted(d.glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
            # Extract name from filename, description from first non-empty line
            name = f.stem
            desc = ""
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#") and not line.startswith("---"):
                    desc = line[:100]  # Truncate long descriptions
                    break
            entries.append(f"- {name}: {desc}" if desc else f"- {name}")
        except OSError:
            continue
    return "\n".join(entries) if entries else ""


def load_skill(workdir: Path, name: str) -> str | None:
    """Load full skill content by name.

    Returns None if skill not found.
    """
    # Sanitize name
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", name) if name else ""
    d = skills_dir(workdir)

    # Try exact match first
    for ext in (".md", ""):
        path = d / (safe_name + ext)
        if path.exists() and path.is_file():
            return path.read_text(encoding="utf-8")

    # Try fuzzy match (contains name)
    for f in d.glob("*.md"):
        if name.lower() in f.stem.lower():
            return f.read_text(encoding="utf-8")

    return None


def write_skill(workdir: Path, name: str, content: str) -> Path:
    """Write a skill file."""
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", name)
    if not safe_name.endswith(".md"):
        safe_name += ".md"
    path = skills_dir(workdir) / safe_name
    path.write_text(content.strip() + "\n", encoding="utf-8")
    return path


# Tool schemas for skill operations (exposed to LLM)
SKILL_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "skill_list",
        "description": "List all available skills with descriptions.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SKILL_LOAD_SCHEMA = {
    "type": "function",
    "function": {
        "name": "skill_load",
        "description": "Load full content of a skill by name. Use when you need the detailed instructions/patterns in a skill.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Skill name to load",
                },
            },
            "required": ["name"],
        },
    },
}


def build_skill_handlers(workdir: Path) -> dict:
    """Build skill tool handlers with workdir closure."""
    return {
        "skill_list": lambda **kwargs: _handle_skill_list(workdir),
        "skill_load": lambda **kwargs: _handle_skill_load(workdir, kwargs),
    }


def _handle_skill_list(workdir: Path) -> str:
    catalog = list_skills(workdir)
    if not catalog:
        return "No skills available"
    return f"Available Skills:\n{catalog}"


def _handle_skill_load(workdir: Path, args: dict) -> str:
    name = args.get("name", "")
    if not name:
        return "Error: skill name is required"
    content = load_skill(workdir, name)
    if content is None:
        return f"Skill '{name}' not found"
    return content
