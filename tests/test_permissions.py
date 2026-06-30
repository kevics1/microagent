"""Tests for interactive permission confirmation (P1-6)."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from microagent.permissions import PermissionManager


@pytest.fixture
def tmp_workdir(tmp_path):
    return tmp_path


class TestPermissionManager:
    def test_read_tools_always_allowed(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        assert pm.is_allowed("read_file", {"path": "foo.py"})
        assert pm.is_allowed("list_directory", {"path": "."})
        assert pm.is_allowed("search_files", {"pattern": "test"})

    def test_write_file_needs_permission(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        assert not pm.is_allowed("write_file", {"path": "foo.py"})

    def test_run_command_readonly_allowed(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        assert pm.is_allowed("run_command", {"command": "ls -la"})

    def test_run_command_mutating_needs_permission(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        assert not pm.is_allowed("run_command", {"command": "rm -rf /"})

    def test_allow_tool(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        pm.allow_tool("write_file")
        assert pm.is_allowed("write_file", {"path": "foo.py"})

    def test_allow_persists_to_disk(self, tmp_workdir):
        pm1 = PermissionManager(tmp_workdir)
        pm1.allow_tool("write_file")
        # New instance loads from disk
        pm2 = PermissionManager(tmp_workdir)
        assert pm2.is_allowed("write_file", {"path": "foo.py"})

    def test_reset_clears_permissions(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        pm.allow_tool("write_file")
        pm.reset()
        assert not pm.is_allowed("write_file", {"path": "foo.py"})

    def test_confirm_returns_allow_for_preapproved(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        pm.allow_tool("write_file")
        assert pm.confirm("write_file", {"path": "foo.py"}) == "allow"

    def test_confirm_no_ui_defaults_deny(self, tmp_workdir):
        """No UI → non-interactive, defaults to deny for safety."""
        pm = PermissionManager(tmp_workdir, ui=None)
        assert pm.confirm("write_file", {"path": "foo.py"}) == "no"

    def test_confirm_user_says_yes(self, tmp_workdir):
        mock_ui = type("UI", (), {"error": lambda self, m: None})()
        pm = PermissionManager(tmp_workdir, ui=mock_ui)
        with patch("builtins.input", return_value="y"):
            assert pm.confirm("write_file", {"path": "foo.py"}) == "yes"

    def test_confirm_user_says_allow(self, tmp_workdir):
        mock_ui = type("UI", (), {"error": lambda self, m: None})()
        pm = PermissionManager(tmp_workdir, ui=mock_ui)
        with patch("builtins.input", return_value="a"):
            result = pm.confirm("write_file", {"path": "foo.py"})
        assert result == "allow"
        # Now it's pre-approved
        assert pm.is_allowed("write_file", {"path": "bar.py"})

    def test_confirm_user_says_no(self, tmp_workdir):
        mock_ui = type("UI", (), {"error": lambda self, m: None})()
        pm = PermissionManager(tmp_workdir, ui=mock_ui)
        with patch("builtins.input", return_value="n"):
            assert pm.confirm("write_file", {"path": "foo.py"}) == "no"

    def test_confirm_eof_treated_as_no(self, tmp_workdir):
        mock_ui = type("UI", (), {"error": lambda self, m: None})()
        pm = PermissionManager(tmp_workdir, ui=mock_ui)
        with patch("builtins.input", side_effect=EOFError):
            assert pm.confirm("write_file", {"path": "foo.py"}) == "no"

    def test_permissions_file_format(self, tmp_workdir):
        pm = PermissionManager(tmp_workdir)
        pm.allow_tool("write_file")
        pm.allow_tool("run_command")
        path = tmp_workdir / ".microagent" / "permissions.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "allowed" in data
        assert "write_file" in data["allowed"]
        assert "run_command" in data["allowed"]

    def test_corrupt_permissions_file(self, tmp_workdir):
        path = tmp_workdir / ".microagent" / "permissions.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("NOT JSON")
        pm = PermissionManager(tmp_workdir)
        # Should not crash, just start with empty permissions
        assert not pm.is_allowed("write_file", {"path": "foo.py"})
