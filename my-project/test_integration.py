#!/usr/bin/env python3
"""Integration test: skill loading + MCP client against test_mcp_server."""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pathlib import Path
from microagent.skills import list_skills, load_skill
from microagent.mcp import connect_mcp_server, disconnect_mcp_server, get_all_mcp_schemas, get_all_mcp_handlers, list_mcp_servers

WORKDIR = Path(__file__).parent
MCP_SERVER = str(WORKDIR / "test_mcp_server.py")

passed = 0
failed = 0

def check(label: str, condition: bool, detail: str = ""):
    global passed, failed
    if condition:
        print(f"  ✓ {label}")
        passed += 1
    else:
        print(f"  ✗ {label} — {detail}")
        failed += 1


# ── Skill tests ──
print("\n=== Skill Tests ===")

catalog = list_skills(WORKDIR)
check("skill catalog not empty", bool(catalog), f"got: {catalog!r}")
check("catalog contains python-debug", "python-debug" in catalog, f"got: {catalog!r}")

content = load_skill(WORKDIR, "python-debug")
check("load skill content not None", content is not None)
check("content has debugging sequence", "debugging" in (content or "").lower() or "Follow this sequence" in (content or ""))

content2 = load_skill(WORKDIR, "nonexistent")
check("nonexistent skill returns None", content2 is None)


# ── MCP tests ──
print("\n=== MCP Client Tests ===")

# Connect
result = connect_mcp_server("test", "python", [MCP_SERVER])
check("connect succeeds", "Error" not in result, f"got: {result!r}")
check("2 tools discovered", "2 tools" in result, f"got: {result!r}")

# List servers
servers = list_mcp_servers()
check("1 server in list", len(servers) == 1, f"got: {len(servers)}")
check("server name is 'test'", servers[0]["name"] == "test" if servers else False)

# Schemas
schemas = get_all_mcp_schemas()
check("2 schemas returned", len(schemas) == 2, f"got: {len(schemas)}")
schema_names = [s["function"]["name"] for s in schemas]
check("schema names have mcp__ prefix", all(n.startswith("mcp__test__") for n in schema_names), f"got: {schema_names}")

# Handlers
handlers = get_all_mcp_handlers()
check("2 handlers returned", len(handlers) == 2, f"got: {len(handlers)}")
check("handlers have mcp__test__ prefix", all(n.startswith("mcp__test__") for n in handlers), f"got: {list(handlers.keys())}")

# Call echo tool
echo_handler = handlers.get("mcp__test__echo")
check("echo handler exists", echo_handler is not None)
if echo_handler:
    echo_result = echo_handler(message="hello world")
    check("echo returns correct text", "Echo: hello world" in echo_result, f"got: {echo_result!r}")

# Call add tool
add_handler = handlers.get("mcp__test__add")
check("add handler exists", add_handler is not None)
if add_handler:
    add_result = add_handler(a=3, b=5)
    check("add returns 8", add_result == "8", f"got: {add_result!r}")

# Disconnect
disc_result = disconnect_mcp_server("test")
check("disconnect succeeds", "Disconnected" in disc_result, f"got: {disc_result!r}")

# Verify cleanup
schemas_after = get_all_mcp_schemas()
check("schemas empty after disconnect", len(schemas_after) == 0, f"got: {len(schemas_after)}")
handlers_after = get_all_mcp_handlers()
check("handlers empty after disconnect", len(handlers_after) == 0, f"got: {len(handlers_after)}")

# Double connect prevention
connect_mcp_server("test2", "python", [MCP_SERVER])
dup_result = connect_mcp_server("test2", "python", [MCP_SERVER])
check("duplicate connect prevented", "already connected" in dup_result, f"got: {dup_result!r}")
disconnect_mcp_server("test2")


# ── Summary ──
print(f"\n{'='*40}")
print(f"Results: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
