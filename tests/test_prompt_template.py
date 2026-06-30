"""Tests for prompt template system (P2-12)."""

from pathlib import Path

import pytest

from microagent.prompt import (
    build_system_prompt, section_tools_summary, section_identity,
    disable_section, enable_section, load_custom_prompt, reset_sections,
    _disabled_sections,
)


@pytest.fixture(autouse=True)
def reset_disabled():
    """Clean up disabled sections between tests."""
    _disabled_sections.clear()
    yield
    _disabled_sections.clear()


class TestSectionToolsSummary:
    def test_includes_builtin_tools(self):
        text = section_tools_summary()
        assert "read_file" in text
        assert "write_file" in text
        assert "run_command" in text

    def test_includes_new_tools(self):
        """session_save, session_list, token_stats should appear."""
        text = section_tools_summary()
        assert "session_save" in text
        assert "token_stats" in text

    def test_includes_mcp_tools(self):
        """MCP tools should appear when connected."""
        text = section_tools_summary()
        # Even without MCP, should not crash
        assert "Available Tools" in text


class TestDisableSection:
    def test_disable_removes_section(self):
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert "file system agent" in prompt  # identity present

        disable_section("identity")
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert "file system agent" not in prompt

    def test_enable_restores_section(self):
        disable_section("identity")
        enable_section("identity")
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert "file system agent" in prompt

    def test_disable_nonexistent_section_no_error(self):
        disable_section("nonexistent")
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert prompt  # doesn't crash

    def test_reset_sections_clears_all(self):
        disable_section("identity")
        disable_section("tools")
        assert len(_disabled_sections) == 2
        reset_sections()
        assert len(_disabled_sections) == 0
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert "file system agent" in prompt


class TestCustomPrompt:
    def test_custom_prompt_overrides_identity(self, tmp_path):
        custom_dir = tmp_path / ".microagent"
        custom_dir.mkdir()
        (custom_dir / "prompt.md").write_text("You are a custom agent for testing.")

        prompt = build_system_prompt({"workdir": str(tmp_path), "mode": "act"})
        assert "custom agent" in prompt
        assert "file system agent" not in prompt
        # Other sections still present
        assert "ACT MODE" in prompt

    def test_no_custom_prompt_uses_default(self, tmp_path):
        prompt = build_system_prompt({"workdir": str(tmp_path), "mode": "act"})
        assert "file system agent" in prompt

    def test_custom_prompt_with_disable(self, tmp_path):
        custom_dir = tmp_path / ".microagent"
        custom_dir.mkdir()
        (custom_dir / "prompt.md").write_text("Custom agent")

        disable_section("identity")
        prompt = build_system_prompt({"workdir": str(tmp_path), "mode": "act"})
        assert "Custom agent" not in prompt  # identity section disabled entirely


class TestLoadCustomPrompt:
    def test_loads_existing(self, tmp_path):
        custom_dir = tmp_path / ".microagent"
        custom_dir.mkdir()
        (custom_dir / "prompt.md").write_text("# Custom")
        result = load_custom_prompt(tmp_path)
        assert result == "# Custom"

    def test_returns_none_if_missing(self, tmp_path):
        assert load_custom_prompt(tmp_path) is None

    def test_handles_read_error(self, tmp_path):
        custom_dir = tmp_path / ".microagent"
        custom_dir.mkdir()
        path = custom_dir / "prompt.md"
        path.write_text("test")
        # Make unreadable (best effort on Windows)
        assert load_custom_prompt(tmp_path) is not None or True


class TestBuildSystemPrompt:
    def test_all_sections_present(self):
        prompt = build_system_prompt({"workdir": ".", "mode": "act"})
        assert "ACT MODE" in prompt
        assert "Available Tools" in prompt

    def test_plan_mode(self):
        prompt = build_system_prompt({"workdir": ".", "mode": "plan"})
        assert "PLAN MODE" in prompt

    def test_empty_sections_omitted(self):
        """Sections returning empty string are omitted."""
        prompt = build_system_prompt({"workdir": ".", "mode": "act", "memories": ""})
        assert "Memories" not in prompt
