"""Search tool: search_files."""

import re
from pathlib import Path

from microagent.safety import safe_path


def search_files(pattern: str, path: str = ".", workdir: Path = None) -> str:
    search_dir = safe_path(path, workdir)
    if not search_dir.exists():
        return f"Error: Directory not found: {path}"
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return f"Error: Invalid regex: {e}"
    matches = []
    for fp in search_dir.rglob("*"):
        if not fp.is_file():
            continue
        # Skip binary/large files
        if fp.stat().st_size > 500_000:
            continue
        try:
            for i, line in enumerate(
                fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                if regex.search(line):
                    rel = fp.relative_to(search_dir)
                    matches.append(f"{rel}:{i}: {line.strip()[:120]}")
                    if len(matches) >= 50:
                        return "\n".join(matches) + "\n... (truncated, 50+ matches)"
        except Exception:
            continue
    if not matches:
        return f"No matches for pattern: {pattern}"
    return "\n".join(matches)
