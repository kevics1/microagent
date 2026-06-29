"""File operation tools: read_file, write_file, list_directory."""

from pathlib import Path

from microagent.safety import safe_path

MAX_OUTPUT = 10000


def read_file(path: str, offset: int = 1, limit: int = 200, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    if not p.exists():
        return f"Error: File not found: {path}"
    if p.is_dir():
        return "Error: Path is a directory, use list_directory instead"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        selected = lines[offset - 1 : offset - 1 + limit]
        numbered = [f"{i + offset:>6}\t{line}" for i, line in enumerate(selected)]
        header = f"File: {path} ({len(lines)} lines, showing {offset}-{min(offset + limit - 1, len(lines))})"
        return header + "\n" + "\n".join(numbered)
    except Exception as e:
        return f"Error reading file: {e}"


def write_file(path: str, content: str, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    line_count = content.count("\n") + (0 if content.endswith("\n") else 1)
    return f"Wrote {line_count} lines to {path}"


def list_directory(path: str = ".", recursive: bool = False, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    if not p.exists():
        return f"Error: Directory not found: {path}"
    if not p.is_dir():
        return "Error: Path is a file, use read_file instead"
    entries = sorted(
        p.rglob("*") if recursive else p.iterdir(),
        key=lambda x: (not x.is_dir(), str(x).lower()),
    )
    if not entries:
        return f"Empty directory: {path}"
    lines = []
    for entry in entries[:200]:
        rel = entry.relative_to(p)
        prefix = "[DIR]  " if entry.is_dir() else "       "
        size = "" if entry.is_dir() else f"  ({entry.stat().st_size}B)"
        lines.append(f"{prefix}{rel}{size}")
    return "\n".join(lines)
