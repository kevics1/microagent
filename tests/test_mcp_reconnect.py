"""Tests for MCP auto-reconnect (P0-4)."""

import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from microagent.mcp import MCPClient, MAX_RETRIES


@pytest.fixture
def echo_server(tmp_path):
    """Create a minimal echo MCP server script."""
    server_script = tmp_path / "echo_server.py"
    server_script.write_text(
        'import sys, json\n'
        'def main():\n'
        '    while True:\n'
        '        line = sys.stdin.readline()\n'
        '        if not line: break\n'
        '        try:\n'
        '            req = json.loads(line)\n'
        '        except json.JSONDecodeError:\n'
        '            continue\n'
        '        mid = req.get("id")\n'
        '        if mid is None: continue  # notification, skip\n'
        '        method = req.get("method", "")\n'
        '        if method == "initialize":\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"echo","version":"0.1.0"}}}\n'
        '        elif method == "tools/list":\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"tools":[{"name":"echo","description":"Echo input","inputSchema":{"type":"object","properties":{"text":{"type":"string"}},"required":["text"]}}]}}\n'
        '        elif method == "tools/call":\n'
        '            args = req.get("params",{}).get("arguments",{})\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"content":[{"type":"text","text":args.get("text","")}]}}\n'
        '        else:\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{}}\n'
        '        sys.stdout.write(json.dumps(resp)+"\\n")\n'
        '        sys.stdout.flush()\n'
        'if __name__ == "__main__": main()\n'
    )
    return server_script


@pytest.fixture
def crash_server(tmp_path):
    """Server that crashes after N requests."""
    server_script = tmp_path / "crash_server.py"
    server_script.write_text(
        'import sys, json\n'
        'count = 0\n'
        'def main():\n'
        '    global count\n'
        '    while True:\n'
        '        line = sys.stdin.readline()\n'
        '        if not line: break\n'
        '        try:\n'
        '            req = json.loads(line)\n'
        '        except json.JSONDecodeError:\n'
        '            continue\n'
        '        mid = req.get("id")\n'
        '        if mid is None: continue  # notification, skip\n'
        '        count += 1\n'
        '        if count > 3:\n'
        '            sys.exit(1)  # crash after a few requests\n'
        '        method = req.get("method", "")\n'
        '        if method == "initialize":\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"crash","version":"0.1.0"}}}\n'
        '        elif method == "tools/list":\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"tools":[{"name":"ping","description":"Ping","inputSchema":{"type":"object","properties":{}}}]}}\n'
        '        elif method == "tools/call":\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{"content":[{"type":"text","text":"pong"}]}}\n'
        '        else:\n'
        '            resp = {"jsonrpc":"2.0","id":mid,"result":{}}\n'
        '        sys.stdout.write(json.dumps(resp)+"\\n")\n'
        '        sys.stdout.flush()\n'
        'if __name__ == "__main__": main()\n'
    )
    return server_script


class TestMCPReconnect:
    def test_is_alive_connected(self, echo_server):
        client = MCPClient("echo", sys.executable, [str(echo_server)])
        client.connect()
        assert client.is_alive()
        client.disconnect()

    def test_is_alive_after_crash(self, echo_server):
        client = MCPClient("echo", sys.executable, [str(echo_server)])
        client.connect()
        # Kill process directly
        client._process.kill()
        client._process.wait()
        assert not client.is_alive()

    def test_reconnect_after_crash(self, echo_server):
        client = MCPClient("echo", sys.executable, [str(echo_server)])
        client.connect()
        assert len(client.tools) > 0
        # Kill the process
        client._process.kill()
        client._process.wait()
        # Reconnect
        ok = client._reconnect()
        assert ok
        assert client.is_alive()
        assert len(client.tools) > 0
        client.disconnect()

    def test_call_tool_auto_reconnects(self, echo_server):
        """Tool call after crash should auto-reconnect and succeed."""
        client = MCPClient("echo", sys.executable, [str(echo_server)])
        result = client.connect()
        assert "Error" not in result

        # First call works
        resp = client._call_tool("echo", {"text": "hello"})
        assert "hello" in resp

        # Kill process to simulate crash
        client._process.kill()
        client._process.wait()
        assert not client.is_alive()

        # Next call should auto-reconnect
        resp = client._call_tool("echo", {"text": "world"})
        assert "world" in resp
        assert client.is_alive()
        client.disconnect()

    def test_call_tool_max_retries_exhausted(self):
        """Non-existent command should fail after MAX_RETRIES."""
        client = MCPClient("bad", "__nonexistent_command__xyz__")
        # connect will fail
        result = client.connect()
        assert "Error" in result

        # _call_tool should exhaust retries
        resp = client._call_tool("foo", {})
        assert "failed after" in resp
        assert str(MAX_RETRIES) in resp

    def test_reconnect_failure(self):
        """_reconnect with bad command returns False."""
        client = MCPClient("bad", "__nonexistent_command__xyz__")
        assert not client._reconnect()

    def test_max_retries_constant(self):
        assert MAX_RETRIES >= 1
