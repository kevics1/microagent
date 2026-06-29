"""Tests for microagent.agent — Agent Loop with mocked LLM."""

import json
from unittest.mock import MagicMock, patch

from microagent.agent import agent_loop
from microagent.ui import PlainUI

# Use a temp dir to avoid .microagent dir creation in real paths
import tempfile
from pathlib import Path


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


def _get_assistant_msgs(messages):
    """Get all assistant content messages from the list."""
    return [m for m in messages if m.get("role") == "assistant" and m.get("content")]


class TestAgentLoop:
    def test_text_only_response_exits(self):
        """Agent should exit loop when LLM returns text without tool_calls."""
        client = MagicMock()
        stream = [_make_chunk(content="Hello!")]
        client.chat.completions.create.return_value = stream

        ui = PlainUI()
        with tempfile.TemporaryDirectory() as tmp:
            messages = [{"role": "user", "content": "hi"}]
            handlers = {}
            agent_loop(client, "test-model", messages, [], handlers, ui=ui, workdir=tmp)

        # Should have assistant response with "Hello!"
        assistants = _get_assistant_msgs(messages)
        assert len(assistants) >= 1
        assert assistants[-1]["content"] == "Hello!"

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
        with tempfile.TemporaryDirectory() as tmp:
            handlers = {"read_file": MagicMock(return_value="file content")}
            messages = [{"role": "user", "content": "read a.py"}]
            agent_loop(client, "test-model", messages, [], handlers, ui=ui, workdir=tmp)

        # Should have tool result + final text
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["tool_call_id"] == "tc1"

        assistants = _get_assistant_msgs(messages)
        assert len(assistants) >= 1
        assert assistants[-1]["content"] == "Done!"

    def test_unknown_tool_returns_error(self):
        """Agent should handle unknown tool gracefully."""
        client = MagicMock()

        tc1 = _make_tc_delta(0, id="tc1", name="nonexistent_tool", arguments="{}")
        stream1 = [_make_chunk(tool_calls=[tc1])]
        stream2 = [_make_chunk(content="OK")]

        client.chat.completions.create.side_effect = [stream1, stream2]

        ui = PlainUI()
        with tempfile.TemporaryDirectory() as tmp:
            handlers = {}
            messages = [{"role": "user", "content": "test"}]
            agent_loop(client, "test-model", messages, [], handlers, ui=ui, workdir=tmp)

        # Tool result should contain error message
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "Unknown tool" in tool_msgs[0]["content"]
