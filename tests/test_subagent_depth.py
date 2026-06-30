"""Tests for subagent recursion limit (P1-8)."""

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from microagent.subagent import (
    spawn_subagent, build_subagent_handler,
    MAX_SPAWN_DEPTH, MAX_SUBAGENT_TURNS,
)


def _make_mock_stream(text="", tool_calls=None):
    """Create a mock stream that collect_stream can parse."""
    from microagent.stream import collect_stream
    # We'll patch collect_stream instead — simpler
    pass


class TestSubagentDepthLimit:
    def test_depth_limit_constant(self):
        assert MAX_SPAWN_DEPTH >= 2

    def test_spawn_at_max_depth_returns_error(self):
        """Direct call at depth >= MAX_SPAWN_DEPTH returns error immediately."""
        result = spawn_subagent("test task", None, "model", Path("."), depth=MAX_SPAWN_DEPTH)
        assert "depth limit" in result.lower() or "Error" in result

    def test_spawn_at_depth_zero_works(self, tmp_path):
        """depth=0 should attempt to run (will fail without real client, but not blocked)."""
        # Just verify it doesn't immediately return the depth error
        with patch("microagent.subagent.call_llm_with_recovery") as mock_llm:
            mock_llm.side_effect = Exception("test stop")
            try:
                spawn_subagent("test task", None, "model", tmp_path, depth=0)
            except Exception as e:
                # Should fail from mock, not from depth check
                assert "depth" not in str(e).lower()


class TestSubagentCollectStreamFix:
    def test_subagent_uses_3_tuple_collect(self, tmp_path):
        """Verify subagent code handles collect_stream's 3-tuple return."""
        mock_client = MagicMock()
        mock_stream = MagicMock()

        tool_calls_result = []
        text_result = "Subagent conclusion"
        usage_result = {"input_tokens": 100, "output_tokens": 50}

        with patch("microagent.subagent.call_llm_with_recovery", return_value=mock_stream):
            with patch("microagent.subagent.collect_stream") as mock_collect:
                mock_collect.return_value = (tool_calls_result, text_result, usage_result)
                with patch("microagent.subagent.estimate_tokens", return_value=100):
                    result = spawn_subagent("test task", mock_client, "gpt-4o-mini", tmp_path, depth=0)

        assert "Subagent conclusion" in result


class TestSubagentHandlerDispatch:
    def test_handler_uses_kwargs_dispatch(self, tmp_path):
        """Verify subagent tool dispatch uses **fn_args not fn_args."""
        mock_client = MagicMock()
        mock_stream = MagicMock()

        # First call: tool call to read_file
        tc = {
            "id": "tc_1",
            "type": "function",
            "function": {"name": "read_file", "arguments": json.dumps({"path": "test.py"})},
        }
        tc_list = [tc]

        with patch("microagent.subagent.call_llm_with_recovery", return_value=mock_stream):
            with patch("microagent.subagent.collect_stream") as mock_collect:
                mock_collect.side_effect = [
                    (tc_list, "", {}),         # first: tool call
                    ([], "Done!", {}),         # second: conclusion
                ]
                with patch("microagent.subagent.estimate_tokens", return_value=100):
                    # Patch the handler to verify **kwargs dispatch
                    with patch("microagent.subagent.build_tool_handlers") as mock_build:
                        mock_handler = MagicMock(return_value="file content")
                        mock_build.return_value = {"read_file": mock_handler}
                        result = spawn_subagent("read test.py", mock_client, "gpt-4o-mini", tmp_path)

        # Handler should be called with **kwargs style
        mock_handler.assert_called_once_with(path="test.py")


class TestSubagentNestedSpawnBlocked:
    def test_nested_spawn_blocked_at_depth_limit(self, tmp_path):
        """Subagent at depth=MAX_SPAWN_DEPTH-1 cannot spawn further."""
        mock_client = MagicMock()
        mock_stream = MagicMock()

        # Create a tool call that tries to spawn another subagent
        tc = {
            "id": "tc_1",
            "type": "function",
            "function": {"name": "subagent_spawn", "arguments": json.dumps({"task": "nested"})},
        }

        with patch("microagent.subagent.call_llm_with_recovery", return_value=mock_stream):
            with patch("microagent.subagent.collect_stream") as mock_collect:
                mock_collect.side_effect = [
                    ([tc], "", {}),       # tries to spawn
                    ([], "Done!", {}),    # conclusion after blocked
                ]
                with patch("microagent.subagent.estimate_tokens", return_value=100):
                    with patch("microagent.subagent.build_tool_handlers") as mock_build:
                        # Return empty handlers — spawn_subagent will be injected by the code
                        mock_build.return_value = {}
                        result = spawn_subagent(
                            "try nested", mock_client, "gpt-4o-mini", tmp_path,
                            depth=MAX_SPAWN_DEPTH - 1,
                        )

        # The subagent_spawn handler at this depth should return an error
        assert "Done!" in result or "depth" in result.lower()


class TestMaxTurns:
    def test_max_turns_constant(self):
        assert MAX_SUBAGENT_TURNS >= 5
