"""Path safety — validate paths stay within workspace."""

from pathlib import Path


def safe_path(path: str, workdir: Path) -> Path:
    """Resolve and validate path stays within workspace.

    Why: prevent agent from reading/writing outside its workspace,
    which would be a security boundary violation.
    """
    resolved = (workdir / path).resolve()
    if not resolved.is_relative_to(workdir.resolve()):
        raise ValueError(f"Path escapes workspace: {path}")
    return resolved
