"""Tests for P3-17 edit_file and P3-18 glob_files tools."""

import pytest
from pathlib import Path

from microagent.tools.file_ops import edit_file, glob_files


# ─── edit_file tests ──────────────────────────────────────


class TestEditFile:
    def test_simple_replace(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hello world")
        result = edit_file("a.txt", "world", "python", workdir=tmp_path)
        assert "Replaced 1" in result
        assert f.read_text() == "hello python"

    def test_not_found(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hello world")
        result = edit_file("a.txt", "missing", "python", workdir=tmp_path)
        assert "not found" in result
        assert f.read_text() == "hello world"  # unchanged

    def test_file_not_exists(self, tmp_path):
        result = edit_file("nope.txt", "a", "b", workdir=tmp_path)
        assert "not found" in result

    def test_directory_error(self, tmp_path):
        d = tmp_path / "subdir"
        d.mkdir()
        result = edit_file("subdir", "a", "b", workdir=tmp_path)
        assert "directory" in result.lower()

    def test_ambiguous_match_rejected(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("foo bar foo baz foo")
        result = edit_file("a.txt", "foo", "qux", workdir=tmp_path)
        assert "found 3 times" in result
        assert f.read_text() == "foo bar foo baz foo"  # unchanged

    def test_replace_all(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("foo bar foo baz foo")
        result = edit_file("a.txt", "foo", "qux", replace_all=True, workdir=tmp_path)
        assert "Replaced 3" in result
        assert f.read_text() == "qux bar qux baz qux"

    def test_multiline_replace(self, tmp_path):
        f = tmp_path / "a.py"
        f.write_text("def old():\n    pass\n\ndef new():\n    pass\n")
        result = edit_file("a.py", "def old():\n    pass", "def renamed():\n    return 1", workdir=tmp_path)
        assert "Replaced 1" in result
        assert "def renamed()" in f.read_text()

    def test_empty_new_string_deletes(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hello world")
        result = edit_file("a.txt", " world", "", workdir=tmp_path)
        assert "Replaced 1" in result
        assert f.read_text() == "hello"

    def test_unique_match_succeeds(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("foo bar baz")
        result = edit_file("a.txt", "bar", "qux", workdir=tmp_path)
        assert "Replaced 1" in result
        assert f.read_text() == "foo qux baz"


# ─── glob_files tests ─────────────────────────────────────


class TestGlobFiles:
    def test_find_py_files(self, tmp_path):
        (tmp_path / "a.py").write_text("pass")
        (tmp_path / "b.py").write_text("pass")
        (tmp_path / "c.txt").write_text("hi")
        result = glob_files("*.py", workdir=tmp_path)
        assert "a.py" in result
        assert "b.py" in result
        assert "c.txt" not in result

    def test_recursive_glob(self, tmp_path):
        sub = tmp_path / "src"
        sub.mkdir()
        (sub / "main.py").write_text("pass")
        (tmp_path / "top.py").write_text("pass")
        result = glob_files("**/*.py", workdir=tmp_path)
        assert "main.py" in result
        assert "top.py" in result

    def test_no_matches(self, tmp_path):
        (tmp_path / "a.txt").write_text("hi")
        result = glob_files("*.rs", workdir=tmp_path)
        assert "No files" in result

    def test_dir_not_found(self, tmp_path):
        result = glob_files("*.py", path="nonexistent", workdir=tmp_path)
        assert "not found" in result.lower()

    def test_path_is_file(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hi")
        result = glob_files("*.py", path="a.txt", workdir=tmp_path)
        assert "not a directory" in result.lower()

    def test_shows_dir_entries(self, tmp_path):
        sub = tmp_path / "pkg"
        sub.mkdir()
        (sub / "mod.py").write_text("pass")
        result = glob_files("**/pkg", workdir=tmp_path)
        assert "[DIR]" in result

    def test_result_limit(self, tmp_path):
        # Create 110 files
        for i in range(110):
            (tmp_path / f"f{i:03d}.txt").write_text("x")
        result = glob_files("*.txt", workdir=tmp_path)
        assert "more" in result.lower()
