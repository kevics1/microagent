"""Tests for microagent.safety — path validation."""

import pytest
from pathlib import Path

from microagent.safety import safe_path

WORKDIR = Path("F:/Desktop/harness/examples/test_project").resolve()


class TestSafePath:
    def test_valid_file(self):
        p = safe_path("main.py", WORKDIR)
        assert p.name == "main.py"
        assert p.is_relative_to(WORKDIR)

    def test_valid_subdirectory(self):
        p = safe_path("sub/file.txt", WORKDIR)
        assert p.name == "file.txt"
        assert "sub" in p.parts

    def test_dot_path(self):
        p = safe_path(".", WORKDIR)
        assert p == WORKDIR

    def test_escape_with_dotdot(self):
        with pytest.raises(ValueError, match="escapes workspace"):
            safe_path("../../etc/passwd", WORKDIR)

    def test_escape_with_absolute(self, tmp_path):
        # Absolute paths on Windows resolve differently
        with pytest.raises(ValueError, match="escapes workspace"):
            safe_path("C:/Windows/System32/config", WORKDIR)

    def test_workdir_itself_is_valid(self):
        p = safe_path(".", WORKDIR)
        assert p == WORKDIR
