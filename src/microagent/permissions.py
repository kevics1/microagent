"""Interactive permission confirmation for dangerous operations.

Before executing high-risk tools (write_file, run_command with mutating ops),
prompt the user for confirmation. Supports auto-allow per tool or session-wide.

Storage: .microagent/permissions.json — persistent allow-list.
"""

from __future__ import annotations

import json
from pathlib import Path


PERMISSIONS_FILE = "permissions.json"


class PermissionManager:
    """Manages interactive permission prompts for dangerous operations."""

    def __init__(self, workdir: Path, ui=None):
        self.workdir = workdir
        self.ui = ui
        self._allowed: set[str] = set()  # session-level allows
        self._load_persistent()

    def _config_path(self) -> Path:
        return self.workdir / ".microagent" / PERMISSIONS_FILE

    def _load_persistent(self) -> None:
        """Load persistent allow-list from disk."""
        path = self._config_path()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self._allowed.update(data.get("allowed", []))
            except (json.JSONDecodeError, OSError):
                pass

    def _save_persistent(self) -> None:
        """Save current allow-list to disk."""
        path = self._config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"allowed": sorted(self._allowed)}, indent=2),
            encoding="utf-8",
        )

    def is_allowed(self, tool_name: str, args: dict) -> bool:
        """Check if tool call is pre-approved (no prompt needed)."""
        # Read operations always allowed
        if tool_name in ("read_file", "list_directory", "search_files", "glob_files", "edit_file"):
            return True

        # Session/persistent allow
        if tool_name in self._allowed:
            return True

        # run_command: read-only commands auto-allowed
        if tool_name == "run_command":
            from microagent.modes import is_read_only_command
            if is_read_only_command(args.get("command", "")):
                return True

        return False

    def confirm(self, tool_name: str, args: dict) -> str:
        """Prompt user for confirmation. Returns 'allow', 'yes', 'no'."""
        if self.is_allowed(tool_name, args):
            return "allow"

        # Build prompt message
        if tool_name == "write_file":
            path = args.get("path", "?")
            detail = f"write_file: {path}"
        elif tool_name == "run_command":
            cmd = args.get("command", "?")
            detail = f"run_command: {cmd[:80]}"
        else:
            detail = f"{tool_name}"

        if self.ui:
            self.ui.error(f"⚡ Permission required: {detail}")
            self.ui.error("  [y] yes (this time)  [a] allow (session)  [n] no")
            try:
                response = input("  > ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return "no"
        else:
            # No UI available (non-interactive) — deny for safety
            return "no"

        if response in ("a", "allow"):
            self._allowed.add(tool_name)
            self._save_persistent()
            return "allow"
        elif response in ("y", "yes"):
            return "yes"
        else:
            return "no"

    def allow_tool(self, tool_name: str) -> None:
        """Pre-approve a tool for the session."""
        self._allowed.add(tool_name)
        self._save_persistent()

    def reset(self) -> None:
        """Clear all permissions."""
        self._allowed.clear()
        self._save_persistent()
