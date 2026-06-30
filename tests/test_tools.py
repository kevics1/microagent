"""Tests for microagent.tools — all 5 tool handlers."""

from pathlib import Path

from microagent.tools import build_tool_handlers, TOOLS

WORKDIR = Path("F:/Desktop/harness/examples/test_project").resolve()


class TestToolSchema:
    def test_tools_defined(self):
        names = [t["function"]["name"] for t in TOOLS]
        assert names == ["read_file", "write_file", "list_directory", "search_files", "edit_file", "glob_files", "run_command"]

    def test_each_tool_has_required_params(self):
        for t in TOOLS:
            params = t["function"]["parameters"]
            assert "properties" in params
            assert "required" in params or len(params["properties"]) > 0


class TestReadFile:
    def test_read_existing_file(self):
        h = build_tool_handlers(WORKDIR)
        result = h["read_file"](path="main.py")
        assert "def add" in result
        assert "lines" in result

    def test_read_with_offset(self):
        h = build_tool_handlers(WORKDIR)
        result = h["read_file"](path="main.py", offset=10)
        assert "def multiply" in result

    def test_read_nonexistent_file(self):
        h = build_tool_handlers(WORKDIR)
        result = h["read_file"](path="no_such_file.py")
        assert "Error" in result


class TestListDirectory:
    def test_list_workspace(self):
        h = build_tool_handlers(WORKDIR)
        result = h["list_directory"](path=".")
        assert "main.py" in result
        assert "test_main.py" in result


class TestSearchFiles:
    def test_search_pattern(self):
        h = build_tool_handlers(WORKDIR)
        result = h["search_files"](pattern="def divide")
        assert "divide" in result

    def test_search_no_matches(self):
        h = build_tool_handlers(WORKDIR)
        result = h["search_files"](pattern="class XXXYYYZZZ")
        assert "No matches" in result


class TestRunCommand:
    def test_run_echo(self, tmp_path):
        h = build_tool_handlers(tmp_path)
        result = h["run_command"](command="echo hello")
        assert "hello" in result

    def test_block_dangerous_command(self, tmp_path):
        h = build_tool_handlers(tmp_path)
        result = h["run_command"](command="rm -rf /")
        assert "blocked" in result


class TestWriteFile:
    def test_write_new_file(self, tmp_path):
        h = build_tool_handlers(tmp_path)
        result = h["write_file"](path="new.txt", content="hello world\n")
        assert "Wrote" in result
        assert (tmp_path / "new.txt").read_text() == "hello world\n"

    def test_write_creates_parent_dirs(self, tmp_path):
        h = build_tool_handlers(tmp_path)
        result = h["write_file"](path="sub/deep/file.txt", content="deep\n")
        assert "Wrote" in result
        assert (tmp_path / "sub/deep/file.txt").read_text() == "deep\n"
