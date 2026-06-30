"""MCP Plugin — discover + call external tool servers via standard protocol.

Naming convention: mcp__{server}__{tool} — prevents name collisions.
Teaching version uses stdio transport (subprocess JSON-RPC).
Config persistence: .microagent/mcp.json — auto-connected on startup.

Reference: coding-agent-harness s19
"""

from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Global registry of connected MCP clients
_mcp_clients: dict[str, MCPClient] = {}

MAX_RETRIES = 2  # reconnect attempts on tool call failure


def normalize_mcp_name(server: str, tool: str) -> str:
    """Standard naming: mcp__server__tool"""
    return f"mcp__{server}__{tool}"


def denormalize_mcp_name(mcp_name: str) -> tuple[str, str]:
    """Parse mcp__server__tool back to (server, tool)."""
    parts = mcp_name.split("__", 2)
    if len(parts) == 3 and parts[0] == "mcp":
        return parts[1], parts[2]
    return "", mcp_name


# Fields that OpenAI Function Calling doesn't accept in JSON Schema
_UNSUPPORTED_SCHEMA_KEYS = frozenset({
    "$schema", "$id", "$comment", "$defs", "$dynamicRef",
    "additionalProperties", "unevaluatedProperties",
    "patternProperties", "propertyNames", "contains",
    "minContains", "maxContains", "contentEncoding",
    "contentMediaType", "if", "then", "else",
    "dependentSchemas", "prefixItems", "unevaluatedItems",
})


def clean_input_schema(schema: dict, _depth: int = 0) -> dict:
    """Remove fields from MCP inputSchema that OpenAI doesn't support.

    Recursively walks the schema tree, stripping keys that cause
    OpenAI API validation errors (e.g. additionalProperties, $schema).
    Preserves: type, properties, items, required, enum, default,
    description, anyOf, allOf, oneOf, const, minLength, maxLength,
    minimum, maximum, minItems, maxItems, format.
    """
    if _depth > 10:
        return schema  # safety: prevent deep recursion

    cleaned = {}
    for key, value in schema.items():
        if key in _UNSUPPORTED_SCHEMA_KEYS:
            continue
        if key in ("properties",) and isinstance(value, dict):
            cleaned[key] = {k: clean_input_schema(v, _depth + 1) for k, v in value.items()}
        elif key in ("items",) and isinstance(value, dict):
            cleaned[key] = clean_input_schema(value, _depth + 1)
        elif key in ("anyOf", "allOf", "oneOf") and isinstance(value, list):
            cleaned[key] = [clean_input_schema(s, _depth + 1) for s in value if isinstance(s, dict)]
        else:
            cleaned[key] = value
    return cleaned


class MCPClient:
    """Connect to an MCP server, discover tools, call them.

    Teaching version uses stdio transport with subprocess.
    """

    def __init__(self, name: str, command: str, args: list[str] | None = None, cwd: str | None = None):
        self.name = name
        self.command = command
        self.args = args or []
        self.cwd = cwd
        self.tools: list[dict] = []
        self.handlers: dict[str, Callable] = {}
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._request_id = 0

    def connect(self) -> str:
        """Start server process and discover tools."""
        try:
            self._process = subprocess.Popen(
                [self.command] + self.args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                cwd=self.cwd,
            )
        except FileNotFoundError:
            return f"Error: command '{self.command}' not found"
        except Exception as e:
            return f"Error starting MCP server: {e}"

        # Initialize and discover tools
        init_result = self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "microagent", "version": "0.1.0"},
        })
        if not init_result:
            return f"Error: MCP server {self.name} did not respond to initialize"

        # Send initialized notification
        self._send_notification("notifications/initialized", {})

        # Discover tools
        tools_result = self._send_request("tools/list", {})
        if tools_result and "tools" in tools_result:
            self.tools = tools_result["tools"]
            for tool in self.tools:
                tool_name = tool.get("name", "")
                if tool_name:
                    mcp_name = normalize_mcp_name(self.name, tool_name)
                    self.handlers[mcp_name] = self._make_handler(tool_name)

        return f"Connected to {self.name}: {len(self.tools)} tools discovered"

    def disconnect(self) -> str:
        """Shutdown server process."""
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self.tools = []
        self.handlers = {}
        return f"Disconnected from {self.name}"

    def _make_handler(self, tool_name: str) -> Callable:
        """Create a handler that accepts **kwargs (matches agent dispatch)."""
        def handler(**kwargs):
            return self._call_tool(tool_name, kwargs)
        return handler

    def is_alive(self) -> bool:
        """Check if server process is still running."""
        return self._process is not None and self._process.poll() is None

    def _reconnect(self) -> bool:
        """Attempt to reconnect to the server. Returns True on success."""
        # Clean up old process
        if self._process:
            try:
                if self._process.poll() is None:
                    self._process.terminate()
                    self._process.wait(timeout=2)
            except Exception:
                try:
                    self._process.kill()
                except Exception:
                    pass
            self._process = None

        # Reconnect
        result = self.connect()
        return "Error" not in result

    def _call_tool(self, tool_name: str, arguments: dict) -> str:
        """Call a tool on the MCP server with auto-reconnect on failure."""
        for attempt in range(MAX_RETRIES):
            result = self._send_request("tools/call", {
                "name": tool_name,
                "arguments": arguments,
            })

            if result is not None:
                # Extract text content from MCP response
                content = result.get("content", [])
                texts = []
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        texts.append(item.get("text", ""))
                    elif isinstance(item, str):
                        texts.append(item)
                return "\n".join(texts) if texts else json.dumps(result)

            # Request failed — try reconnect if process died
            if not self.is_alive() and self._reconnect():
                continue  # retry after reconnect

            if attempt < MAX_RETRIES - 1:
                continue

        return f"Error: MCP tool {tool_name} failed after {MAX_RETRIES} attempts (server may be down)"

    def _send_request(self, method: str, params: dict) -> dict | None:
        """Send JSON-RPC request to server."""
        if not self._process or not self._process.stdin:
            return None

        with self._lock:
            self._request_id += 1
            request = {
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": method,
                "params": params,
            }

            try:
                self._process.stdin.write(json.dumps(request) + "\n")
                self._process.stdin.flush()

                # Read response line
                response_line = self._process.stdout.readline()
                if not response_line:
                    return None
                response = json.loads(response_line)
                return response.get("result")
            except (json.JSONDecodeError, OSError, BrokenPipeError):
                return None

    def _send_notification(self, method: str, params: dict) -> None:
        """Send JSON-RPC notification (no response expected)."""
        if not self._process or not self._process.stdin:
            return

        notification = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }

        try:
            self._process.stdin.write(json.dumps(notification) + "\n")
            self._process.stdin.flush()
        except (OSError, BrokenPipeError):
            pass

    def get_tool_schemas(self) -> list[dict]:
        """Get OpenAI Function Calling format schemas for all discovered tools."""
        schemas = []
        for tool in self.tools:
            tool_name = tool.get("name", "")
            if not tool_name:
                continue
            mcp_name = normalize_mcp_name(self.name, tool_name)
            description = tool.get("description", f"MCP tool: {tool_name}")

            # Convert MCP inputSchema to OpenAI format (clean incompatible fields)
            input_schema = tool.get("inputSchema", {"type": "object", "properties": {}})
            input_schema = clean_input_schema(input_schema)

            schemas.append({
                "type": "function",
                "function": {
                    "name": mcp_name,
                    "description": description,
                    "parameters": input_schema,
                },
            })
        return schemas


def connect_mcp_server(name: str, command: str, args: list[str] | None = None, cwd: str | None = None) -> str:
    """Connect to an MCP server and register its tools."""
    if name in _mcp_clients:
        return f"MCP server '{name}' already connected"

    client = MCPClient(name, command, args, cwd=cwd)
    result = client.connect()

    if "Error" in result:
        return result

    _mcp_clients[name] = client
    return result


def disconnect_mcp_server(name: str) -> str:
    """Disconnect an MCP server."""
    client = _mcp_clients.pop(name, None)
    if not client:
        return f"MCP server '{name}' not found"
    return client.disconnect()


def get_all_mcp_schemas() -> list[dict]:
    """Get tool schemas from all connected MCP servers."""
    schemas = []
    for client in _mcp_clients.values():
        schemas.extend(client.get_tool_schemas())
    return schemas


def get_all_mcp_handlers() -> dict:
    """Get tool handlers from all connected MCP servers."""
    handlers = {}
    for client in _mcp_clients.values():
        handlers.update(client.handlers)
    return handlers


def list_mcp_servers() -> list[dict]:
    """List connected MCP servers."""
    return [
        {"name": name, "tools": len(client.tools), "command": client.command}
        for name, client in _mcp_clients.items()
    ]


# Tool schemas for MCP management
MCP_CONNECT_SCHEMA = {
    "type": "function",
    "function": {
        "name": "mcp_connect",
        "description": "Connect to an MCP server to access its tools. Tools become available as mcp__server__tool.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name for this MCP server connection",
                },
                "command": {
                    "type": "string",
                    "description": "Command to start the MCP server",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Arguments for the server command",
                },
            },
            "required": ["name", "command"],
        },
    },
}

MCP_DISCONNECT_SCHEMA = {
    "type": "function",
    "function": {
        "name": "mcp_disconnect",
        "description": "Disconnect from an MCP server.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name of the MCP server to disconnect",
                },
            },
            "required": ["name"],
        },
    },
}

MCP_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "mcp_list",
        "description": "List connected MCP servers and their tools.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def build_mcp_handlers(workdir: Path) -> dict:
    """Build MCP management tool handlers."""
    return {
        "mcp_connect": lambda **kwargs: connect_mcp_server(
            kwargs.get("name", ""), kwargs.get("command", ""), kwargs.get("args"),
            cwd=str(workdir),
        ),
        "mcp_disconnect": lambda **kwargs: disconnect_mcp_server(kwargs.get("name", "")),
        "mcp_list": lambda **kwargs: _handle_mcp_list(),
    }


def load_mcp_config(workdir: Path) -> list[dict]:
    """Read .microagent/mcp.json — returns [] if missing or broken."""
    p = workdir / ".microagent" / "mcp.json"
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def auto_connect_mcp_servers(workdir: Path) -> list[str]:
    """Read mcp.json and connect all servers. Returns status messages."""
    results = []
    for cfg in load_mcp_config(workdir):
        name = cfg.get("name", "")
        command = cfg.get("command", "")
        args = cfg.get("args")
        if name and command:
            results.append(connect_mcp_server(name, command, args, cwd=str(workdir)))
    return results


def _handle_mcp_list() -> str:
    servers = list_mcp_servers()
    if not servers:
        return "No MCP servers connected"
    lines = ["Connected MCP servers:"]
    for s in servers:
        lines.append(f"  {s['name']}: {s['tools']} tools (cmd: {s['command']})")
    return "\n".join(lines)
