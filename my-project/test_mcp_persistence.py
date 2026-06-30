#!/usr/bin/env python3
"""Integration test: MCP config persistence (save/load/auto-connect)."""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
from pathlib import Path
from microagent.mcp import (
    connect_mcp_server, disconnect_mcp_server,
    get_all_mcp_schemas, get_all_mcp_handlers,
    list_mcp_servers, save_mcp_config, load_mcp_config,
    auto_connect_mcp_servers,
)
from microagent.mcp import _mcp_clients

WORKDIR = Path(__file__).parent
MCP_SERVER = str(WORKDIR / "test_mcp_server.py")
CONFIG_PATH = WORKDIR / ".microagent" / "mcp.json"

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

# Clean slate
for name in list(_mcp_clients.keys()):
    disconnect_mcp_server(name)
if CONFIG_PATH.exists():
    CONFIG_PATH.unlink()

print("\n=== Config Persistence Tests ===")

# 1. Connect and save
connect_mcp_server("test", "python", [MCP_SERVER])
save_mcp_config(WORKDIR)

check("mcp.json created", CONFIG_PATH.exists())
config = load_mcp_config(WORKDIR)
check("config has 1 entry", len(config) == 1, f"got: {len(config)}")
check("entry name is 'test'", config[0].get("name") == "test")
check("entry command is 'python'", config[0].get("command") == "python")
check("entry args contains server path", MCP_SERVER in (config[0].get("args") or []))

# 2. Disconnect and verify config updated
disconnect_mcp_server("test")
save_mcp_config(WORKDIR)
config2 = load_mcp_config(WORKDIR)
check("config empty after disconnect", len(config2) == 0, f"got: {len(config2)}")

# 3. Auto-connect from config
# Re-save a config manually
CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
CONFIG_PATH.write_text(json.dumps([
    {"name": "test", "command": "python", "args": [MCP_SERVER]}
], indent=2) + "\n", encoding="utf-8")

results = auto_connect_mcp_servers(WORKDIR)
check("auto-connect returns 1 result", len(results) == 1)
check("auto-connect succeeded", "Error" not in results[0], f"got: {results[0]!r}")
check("auto-connect found 2 tools", "2 tools" in results[0], f"got: {results[0]!r}")

# Verify tools are available after auto-connect
schemas = get_all_mcp_schemas()
check("schemas available after auto-connect", len(schemas) == 2)
handlers = get_all_mcp_handlers()
echo_result = handlers["mcp__test__echo"](message="persisted!")
check("echo works after auto-connect", "Echo: persisted!" in echo_result, f"got: {echo_result!r}")

# 4. Auto-connect skips already connected
results2 = auto_connect_mcp_servers(WORKDIR)
check("re-auto-connect skipped (already connected)", "already connected" in results2[0], f"got: {results2[0]!r}")

# Cleanup
disconnect_mcp_server("test")
if CONFIG_PATH.exists():
    CONFIG_PATH.unlink()

print(f"\n{'='*40}")
print(f"Results: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
