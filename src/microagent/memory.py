"""Memory — file-based repo + index + LLM-select.

Why LLM-select over embedding: code context is structural,
vector similarity misses semantic relationships. Model understands
task relevance better than cosine similarity.

Reference: coding-agent-harness s09
"""

from __future__ import annotations

import re
from pathlib import Path

MEMORY_DIR_NAME = ".microagent"
MEMORY_SUBDIR = "memory"
CONSOLIDATE_THRESHOLD = 50  # merge when file count exceeds this


def memory_dir(workdir: Path) -> Path:
    """Return memory directory, creating if needed."""
    d = workdir / MEMORY_DIR_NAME / MEMORY_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_memory(workdir: Path, filename: str, content: str) -> Path:
    """Write a memory file. filename should be slug-like (e.g. 'api-patterns')."""
    # Sanitize filename: only alphanumeric, hyphens, underscores
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", filename)
    if not safe_name.endswith(".md"):
        safe_name += ".md"
    path = memory_dir(workdir) / safe_name
    path.write_text(content.strip() + "\n", encoding="utf-8")
    return path


def read_memory(workdir: Path, filename: str) -> str | None:
    """Read a memory file. Returns None if not found."""
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", filename)
    if not safe_name.endswith(".md"):
        safe_name += ".md"
    path = memory_dir(workdir) / safe_name
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def list_memories(workdir: Path) -> list[str]:
    """List all memory filenames (without .md extension)."""
    d = memory_dir(workdir)
    return [f.stem for f in sorted(d.glob("*.md"))]


def build_memory_index(workdir: Path) -> str:
    """Build index: filename + first line of each memory file."""
    d = memory_dir(workdir)
    entries = []
    for f in sorted(d.glob("*.md")):
        first_line = ""
        try:
            first_line = f.read_text(encoding="utf-8").splitlines()[0].strip()
        except (IndexError, OSError):
            pass
        entries.append(f"- {f.stem}: {first_line}")
    return "\n".join(entries) if entries else ""


def load_relevant_memories(
    workdir: Path,
    context: str,
    client=None,
    model: str = "",
) -> str:
    """Load memories relevant to current context.

    Strategy: if client available, LLM-selects from index.
    Otherwise, returns full index (cheap fallback).
    """
    index = build_memory_index(workdir)
    if not index:
        return ""

    # Without LLM client, return index as-is
    if not client or not model:
        return f"## Memory Index\n{index}"

    # LLM-select: ask model which files are relevant
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "Given a context and a memory index, list the filenames (without .md) that are relevant. Return ONLY filenames, one per line. If none are relevant, return 'none'.",
                },
                {
                    "role": "user",
                    "content": f"Context: {context[:500]}\n\nMemory index:\n{index}",
                },
            ],
            max_tokens=200,
            stream=False,
        )
        text = resp.choices[0].message.content or ""
        if text.strip().lower() == "none":
            return ""
        # Parse filenames from response
        selected = []
        for line in text.strip().splitlines():
            name = line.strip().strip("- ").strip()
            if name:
                content = read_memory(workdir, name)
                if content:
                    selected.append(f"### {name}\n{content}")
        return "\n\n".join(selected) if selected else ""
    except Exception:
        # Fallback to index on any error
        return f"## Memory Index\n{index}"


def extract_memories(
    workdir: Path,
    conversation: list[dict],
    client=None,
    model: str = "",
) -> list[str]:
    """After conversation, extract durable facts worth remembering.

    Returns list of filenames written.
    """
    if not client or not model:
        return []

    # Build conversation summary for extraction
    parts = []
    for msg in conversation[-20:]:  # last 20 messages only
        role = msg.get("role", "")
        content = msg.get("content", "")
        if role in ("user", "assistant") and content and isinstance(content, str):
            parts.append(f"{role}: {content[:300]}")
    if not parts:
        return []

    conv_text = "\n".join(parts)

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract durable facts from this conversation that are worth remembering for future sessions. "
                        "Focus on: user preferences, project conventions, discovered patterns, key decisions. "
                        "Ignore: temporary task state, specific file contents, one-off commands. "
                        "Output format — one fact per line as: filename|fact_content "
                        "filename should be a short slug (e.g. 'python-conventions', 'user-prefs'). "
                        "If nothing worth remembering, output 'none'."
                    ),
                },
                {"role": "user", "content": conv_text},
            ],
            max_tokens=500,
            stream=False,
        )
        text = resp.choices[0].message.content or ""
        if text.strip().lower() == "none":
            return []

        # Parse filename|content pairs
        written = []
        for line in text.strip().splitlines():
            line = line.strip()
            if "|" not in line:
                continue
            filename, content = line.split("|", 1)
            filename = filename.strip()
            content = content.strip()
            if filename and content:
                # Append to existing file or create new
                existing = read_memory(workdir, filename)
                if existing:
                    # Avoid duplicate facts
                    if content not in existing:
                        write_memory(workdir, filename, existing.rstrip() + "\n- " + content)
                else:
                    write_memory(workdir, filename, "- " + content)
                written.append(filename)
        return written
    except Exception:
        return []


def consolidate_memories(
    workdir: Path,
    client=None,
    model: str = "",
) -> int:
    """When file count exceeds threshold, merge related memories.

    Returns number of files removed (merged into others).
    """
    d = memory_dir(workdir)
    files = sorted(d.glob("*.md"))
    if len(files) <= CONSOLIDATE_THRESHOLD:
        return 0

    if not client or not model:
        # Without LLM, just truncate oldest files
        to_remove = files[: len(files) - CONSOLIDATE_THRESHOLD + 5]
        for f in to_remove:
            f.unlink()
        return len(to_remove)

    # LLM consolidation: find related files and merge
    index = build_memory_index(workdir)
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Given a memory index with too many files, identify groups of related files that should be merged. "
                        "Output format — one merge per line: target_file|source_file1,source_file2 "
                        "target_file is the merged filename. source_files will be deleted after merge. "
                        "If no merges needed, output 'none'."
                    ),
                },
                {"role": "user", "content": f"Memory index ({len(files)} files, threshold {CONSOLIDATE_THRESHOLD}):\n{index}"},
            ],
            max_tokens=300,
            stream=False,
        )
        text = resp.choices[0].message.content or ""
        if text.strip().lower() == "none":
            return 0

        removed = 0
        for line in text.strip().splitlines():
            line = line.strip()
            if "|" not in line:
                continue
            target, sources_str = line.split("|", 1)
            target = target.strip()
            sources = [s.strip() for s in sources_str.split(",") if s.strip()]
            if not target or not sources:
                continue

            # Read and merge
            merged_parts = []
            existing = read_memory(workdir, target)
            if existing:
                merged_parts.append(existing)
            for src in sources:
                content = read_memory(workdir, src)
                if content:
                    merged_parts.append(f"### From {src}\n{content}")
                    # Delete source
                    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", src)
                    if not safe_name.endswith(".md"):
                        safe_name += ".md"
                    (d / safe_name).unlink(missing_ok=True)
                    removed += 1

            if merged_parts:
                write_memory(workdir, target, "\n\n".join(merged_parts))
        return removed
    except Exception:
        return 0


# Tool schema for memory_write (exposed to LLM)
MEMORY_WRITE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "memory_write",
        "description": "Save a durable fact to memory for future sessions. Use for user preferences, project conventions, discovered patterns.",
        "parameters": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "Short slug name for the memory file (e.g. 'python-conventions', 'user-prefs')",
                },
                "content": {
                    "type": "string",
                    "description": "The fact or knowledge to remember",
                },
            },
            "required": ["filename", "content"],
        },
    },
}

MEMORY_READ_SCHEMA = {
    "type": "function",
    "function": {
        "name": "memory_read",
        "description": "Read a specific memory file by name, or list all memories if no name given.",
        "parameters": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "Memory file name (without .md). Omit to list all memories.",
                },
            },
            "required": [],
        },
    },
}


def build_memory_handlers(workdir: Path) -> dict:
    """Build memory tool handlers with workdir closure."""
    return {
        "memory_write": lambda **kwargs: _handle_memory_write(workdir, kwargs),
        "memory_read": lambda **kwargs: _handle_memory_read(workdir, kwargs),
    }


def _handle_memory_write(workdir: Path, args: dict) -> str:
    filename = args.get("filename", "")
    content = args.get("content", "")
    if not filename or not content:
        return "Error: filename and content are required"
    path = write_memory(workdir, filename, content)
    return f"Memory saved: {path.name}"


def _handle_memory_read(workdir: Path, args: dict) -> str:
    filename = args.get("filename", "")
    if not filename:
        # List all memories
        names = list_memories(workdir)
        if not names:
            return "No memories stored yet"
        return "Memories:\n" + "\n".join(f"  - {n}" for n in names)
    content = read_memory(workdir, filename)
    if content is None:
        return f"Memory '{filename}' not found"
    return content
