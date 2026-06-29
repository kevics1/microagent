"""Tests for microagent.agent — Agent Loop with mocked LLM."""

import json
from unittest.mock import MagicMock, patch

from microagent.agent import agent_loop
from microagent.ui import PlainUI


def _make_chunk(content=None, tool_calls=None):
    """Create a mock streaming chunk."""
    delta = MagicMock()
    delta.content = content
    delta.tool_calls = tool_calls

    choice = MagicMock()
    choice.delta = delta

    chunk = MagicMock()
    chunk.choices = [choice]
    return chunk


def _make_tc_delta(index, id=None, name=None, arguments=None):
    """Create a mock tool_call delta."""
    tc = MagicMock()
    tc.index = index
    tc.id = id
    tc.function = MagicMock()
    tc.function.name = name
    tc.function.arguments = arguments
    return tc


class TestAgentLoop:
    def test_text_only_response_exits(self):
        """Agent should exit loop when LLM returns text without tool_calls."""
        client = MagicMock()
        stream = [_make_chunk(content="Hello!")]
        client.chat.completions.create.return_value = stream

        ui = PlainUI()
        messages = [{"role": "user", "content": "hi"}]
        handlers = {}
        agent_loop(client, "test-model", messages, [], handlers, ui=ui)

        assert len(messages) == 2
        assert messages[1]["role"] == "assistant"
        assert messages[1]["content"] == "Hello!"

    def test_tool_call_then_text(self):
        """Agent should execute tool, then exit on text response."""
        client = MagicMock()

        # First call: tool_use
        tc1 = _make_tc_delta(0, id="tc1", name="read_file", arguments='{"path":"a.py"}')
        stream1 = [_make_chunk(tool_calls=[tc1])]

        # Second call: text
        stream2 = [_make_chunk(content="Done!")]

        client.chat.completions.create.side_effect = [stream1, stream2]

        ui = PlainUI()
        handlers = {"read_file": MagicMock(return_value="file content")}
        messages = [{"role": "user", "content": "read a.py"}]
        agent_loop(client, "test-model", messages, [], handlers, ui=ui)

        # messages: user → assistant(tool_calls) → tool(result) → assistant(text)
        assert len(messages) == 4
        assert messages[1]["role"] == "assistant"
        assert messages[1]["tool_calls"] is not None
        assert messages[2]["role"] == "tool"
        assert messages[2]["tool_call_id"] == "tc1"
        assert messages[3]["role"] == "assistant"
        assert messages[3]["content"] == "Done!"

    def test_unknown_tool_returns_error(self):
        """Agent should handle unknown tool gracefully."""
        client = MagicMock()

        tc1 = _make_tc_delta(0, id="tc1", name="nonexistent_tool", arguments="{}")
        stream1 = [_make_chunk(tool_calls=[tc1])]
        stream2 = [_make_chunk(content="OK")]

        client.chat.completions.create.side_effect = [stream1, stream2]

        ui = PlainUI()
        handlers = {}
        messages = [{"role": "user", "content": "test"}]
        agent_loop(client, "test-model", messages, [], handlers, ui=ui)

        assert "Unknown tool" in messages[2]["content"]
