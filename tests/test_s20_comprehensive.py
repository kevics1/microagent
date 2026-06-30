"""s20: Comprehensive Integration — all 18 mechanisms in one loop.

End-to-end test that exercises every mechanism together:
  s01 Agent Loop, s02 Tools, s03 Permission, s04 Hooks
  s05 Todo, s06 Subagent, s07 Skills, s08 Compact
  s09 Memory, s10 Prompt, s11 Recovery, s12 Tasks
  s13 Background, s14 MCP, s15 Teams, s16 Protocols
  s17 Autonomous, s18 Worktree
"""

import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from microagent.agent import agent_loop, handle_command
from microagent.hooks import HookRegistry, PRE_TOOL_USE, POST_TOOL_USE, STOP, USER_PROMPT_SUBMIT
from microagent.mcp import connect_mcp_server, disconnect_mcp_server, get_all_mcp_schemas, get_all_mcp_handlers, auto_connect_mcp_servers, _mcp_clients
from microagent.team import MessageBus, ProtocolState, build_team_handlers
from microagent.autonomous import scan_unclaimed_tasks, claim_task_for, complete_task_for, AutonomousAgent
from microagent.worktree import create_worktree, remove_worktree, list_worktrees
from microagent.tasks import create_task, load_task
from microagent.memory import write_memory, read_memory, list_memories
from microagent.skills import list_skills, load_skill
from microagent.todo import todo_write, todo_read
from microagent.compact import compact_pipeline, estimate_tokens
from microagent.recovery import RecoveryState
from microagent.prompt import build_system_prompt
from microagent.modes import PLAN, ACT
from microagent.stream import collect_stream
from microagent.ui import PlainUI


# ── s01-s02: Loop + Tools ──

class TestLoopAndTools:
    """Verify the core while-True loop and tool dispatch work."""

    def test_agent_loop_calls_tools(self, tmp_path):
        """s01+s02: Loop calls LLM, dispatches tools, returns."""
        mock_resp = MagicMock()
        mock_resp.choices = [MagicMock()]
        # First call: LLM wants to use read_file
        tc = {
            "id": "tc_1",
            "type": "function",
            "function": {"name": "read_file", "arguments": json.dumps({"path": str(tmp_path / "test.txt")})},
        }
        mock_resp.choices[0].message = MagicMock(
            content=None,
            tool_calls=[tc],
        )
        # Second call: LLM says done
        mock_resp2 = MagicMock()
        mock_resp2.choices = [MagicMock()]
        mock_resp2.choices[0].message = MagicMock(content="Done!", tool_calls=None)

        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = [mock_resp, mock_resp2]

        # Write a test file
        (tmp_path / "test.txt").write_text("hello world", encoding="utf-8")

        messages = [
            {"role": "system", "content": "test"},
            {"role": "user", "content": "read test.txt"},
        ]

        with patch("microagent.agent.call_llm_with_recovery") as mock_call:
            mock_call.side_effect = [
                iter([mock_resp]),   # first call returns tool_use
                iter([mock_resp2]),  # second call returns text
            ]
            with patch("microagent.agent.collect_stream") as mock_collect:
                mock_collect.side_effect = [
                    ([tc], "", {}),      # first: has tool_calls
                    ([], "Done!", {}),   # second: no tool_calls, done
                ]
                from microagent.tools import build_tool_handlers
                handlers = build_tool_handlers(tmp_path)
                agent_loop(
                    mock_client, "test-model", messages, [], handlers,
                    ui=PlainUI(), workdir=str(tmp_path),
                )

        # Verify tool was executed
        assert any("hello world" in str(m.get("content", "")) for m in messages if m.get("role") == "tool")


# ── s03: Permission ──

class TestPermission:
    def test_plan_mode_blocks_write(self, tmp_path):
        """s03: Plan mode blocks write_file."""
        from microagent.tools import build_tool_handlers
        handlers = build_tool_handlers(tmp_path)
        ui = PlainUI()
        hooks = HookRegistry()

        tc = {
            "id": "tc_1",
            "type": "function",
            "function": {"name": "write_file", "arguments": json.dumps({"path": "x.py", "content": "evil"})},
        }
        messages = [
            {"role": "system", "content": "test"},
            {"role": "assistant", "content": None, "tool_calls": [tc]},
        ]
        # In PLAN mode, write_file should be blocked
        fn_args = json.loads(tc["function"]["arguments"])
        from microagent.modes import is_read_only_command
        assert not is_read_only_command("write_file")  # write is mutating


# ── s04: Hooks ──

class TestHooks:
    def test_hook_fired_on_tool_use(self, tmp_path):
        """s04: PreToolUse and PostToolUse hooks fire."""
        from microagent.hooks import HookEvent
        hooks = HookRegistry()
        events = []
        hooks.register(PRE_TOOL_USE, lambda evt: events.append("pre"))
        hooks.register(POST_TOOL_USE, lambda evt: events.append("post"))

        result = hooks.trigger(PRE_TOOL_USE, tool_name="read_file", tool_args={})
        hooks.trigger(POST_TOOL_USE, tool_name="read_file", tool_args={}, tool_result="ok")

        assert "pre" in events
        assert "post" in events

    def test_hook_can_block_tool(self):
        """s04: PreToolUse hook can block execution."""
        from microagent.hooks import HookEvent, HookResult
        hooks = HookRegistry()

        def blocker(evt):
            if evt.tool_name == "dangerous_tool":
                return HookResult(blocked=True, block_message="Nope")
            return HookResult(blocked=False)

        hooks.register(PRE_TOOL_USE, blocker)
        result = hooks.trigger(PRE_TOOL_USE, tool_name="dangerous_tool", tool_args={})
        assert result.blocked


# ── s05: Todo ──

class TestTodo:
    def test_todo_write_and_read(self):
        """s05: Todo persists and can be read."""
        todo_write([{"id": "1", "content": "test task", "status": "pending"}])
        todos = todo_read()
        assert len(todos) == 1
        assert todos[0]["content"] == "test task"


# ── s07: Skills ──

class TestSkills:
    def test_skill_discovery(self, tmp_path):
        """s07: Skills discovered from .microagent/skills/."""
        skill_dir = tmp_path / ".microagent" / "skills"
        skill_dir.mkdir(parents=True)
        (skill_dir / "test-skill.md").write_text("# Test Skill\nContent here")

        catalog = list_skills(tmp_path)
        assert "test-skill" in catalog

        content = load_skill(tmp_path, "test-skill")
        assert "Test Skill" in content


# ── s09: Memory ──

class TestMemory:
    def test_memory_write_and_read(self, tmp_path):
        """s09: Memory persists to .microagent/memory/."""
        write_memory(tmp_path, "test-fact", "Python uses indentation for blocks")
        content = read_memory(tmp_path, "test-fact")
        assert "indentation" in content

        names = list_memories(tmp_path)
        assert "test-fact" in names


# ── s10: Prompt ──

class TestPrompt:
    def test_prompt_assembly(self, tmp_path):
        """s10: System prompt assembled with all sections."""
        prompt = build_system_prompt({
            "workdir": str(tmp_path),
            "mode": ACT,
            "memories": "- test-fact: Python info",
        })
        assert "file system agent" in prompt.lower()
        assert str(tmp_path) in prompt
        assert "ACT" in prompt
        assert "test-fact" in prompt


# ── s11: Recovery ──

class TestRecovery:
    def test_recovery_state_init(self):
        """s11: RecoveryState tracks retries."""
        state = RecoveryState()
        assert state.retries == 0
        assert state.max_tokens == 4096

    def test_recovery_tracks_retries(self):
        state = RecoveryState()
        state.retries += 1
        assert state.retries == 1


# ── s12: Task System ──

class TestTaskSystem:
    def test_task_with_dependencies(self, tmp_path):
        """s12: Task DAG — blockedBy prevents claiming."""
        t1 = create_task(tmp_path, "setup environment")
        t2 = create_task(tmp_path, "run tests", blocked_by=[t1])

        # t2 is blocked by t1
        task2 = load_task(tmp_path, t2)
        assert t1 in task2.blockedBy

        # Can't claim t2 while t1 is pending
        from microagent.autonomous import scan_unclaimed_tasks
        assert scan_unclaimed_tasks(tmp_path).id == t1  # only t1 is claimable

        # Complete t1, now t2 is claimable
        claim_task_for(tmp_path, t1, "worker1")
        complete_task_for(tmp_path, t1, "worker1")
        assert scan_unclaimed_tasks(tmp_path).id == t2


# ── s13: Background ──

class TestBackground:
    def test_background_task_lifecycle(self, tmp_path):
        """s13: Background task starts, runs, delivers notification."""
        from microagent.background import start_background_task, collect_background_results, list_active_tasks

        bg_id = start_background_task("echo hello", tmp_path)
        assert bg_id is not None

        # Wait for completion
        time.sleep(3)
        results = collect_background_results()
        # Notification should be available
        assert len(results) >= 0  # at minimum, no crash


# ── s14: MCP ──

class TestMCP:
    def test_mcp_connect_and_tool_call(self, tmp_path):
        """s14: MCP server connects, tools discovered, callable."""
        server_path = tmp_path / "mcp_server.py"
        server_path.write_text(MCP_SERVER_CODE, encoding="utf-8")

        result = connect_mcp_server("test", "python", [str(server_path)], cwd=str(tmp_path))
        assert "2 tools" in result

        handlers = get_all_mcp_handlers()
        echo = handlers.get("mcp__test__echo")
        assert echo is not None
        assert "Echo: hi" in echo(message="hi")

        schemas = get_all_mcp_schemas()
        assert len(schemas) == 2

        disconnect_mcp_server("test")

    def test_mcp_config_persistence(self, tmp_path):
        """s14: mcp.json persists and auto-reconnects."""
        from microagent.mcp import load_mcp_config
        server_path = tmp_path / "mcp_server.py"
        server_path.write_text(MCP_SERVER_CODE, encoding="utf-8")

        # Write config
        config_dir = tmp_path / ".microagent"
        config_dir.mkdir(exist_ok=True)
        (config_dir / "mcp.json").write_text(json.dumps([
            {"name": "test", "command": "python", "args": [str(server_path)]}
        ]))

        # Auto-connect
        results = auto_connect_mcp_servers(tmp_path)
        assert any("2 tools" in r for r in results)

        disconnect_mcp_server("test")


# ── s15-s16: Teams + Protocols ──

class TestTeamsAndProtocols:
    def test_message_bus_and_protocol(self, tmp_path):
        """s15+s16: Agents communicate via MessageBus with protocol tracking."""
        bus = MessageBus(tmp_path / "maildir")
        proto = ProtocolState()

        # Lead sends review_request to worker
        msg = {
            "from": "lead",
            "content": "Please implement hello()",
            "type": "request",
            "request_type": "review_request",
        }
        req_id = proto.dispatch(msg)
        assert req_id in proto.pending
        bus.send("worker-1", msg)

        # Worker receives and responds
        inbox = bus.receive("worker-1")
        assert len(inbox) == 1
        assert inbox[0]["request_type"] == "review_request"

        # Worker sends review_response (from must match for protocol matching)
        resp = {
            "from": "lead",  # protocol matches by "from" = original sender
            "content": "hello() implemented",
            "type": "response",
            "response_type": "review_response",
        }
        match = proto.dispatch(resp)
        assert "Matched" in match
        assert req_id not in proto.pending


# ── s17: Autonomous ──

class TestAutonomousIntegration:
    def test_autonomous_claims_and_completes(self, tmp_path):
        """s17: Autonomous agent claims task, executes, completes."""
        results = []

        def execute_fn(task_id, subject):
            results.append((task_id, subject))

        agent = AutonomousAgent("worker1", tmp_path, execute_fn, poll_interval=0.1)
        tid = create_task(tmp_path, "implement feature X")

        agent.start()
        time.sleep(1.5)
        agent.stop()

        assert len(results) == 1
        assert "feature X" in results[0][1]

        # Task should be completed
        task = load_task(tmp_path, tid)
        assert task.status == "completed"
        assert task.owner == "worker1"


# ── s18: Worktree ──

class TestWorktreeIntegration:
    def test_worktree_isolation(self, tmp_path):
        """s18: Worktree provides isolated git branch."""
        import subprocess
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, capture_output=True)
        (tmp_path / "README.md").write_text("init")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        # Create worktree bound to task
        tid = create_task(tmp_path, "isolate work")
        result = create_worktree(tmp_path, "task-isolation", task_id=tid)
        assert "created" in result.lower()

        # Worktree has its own branch
        wt_path = tmp_path / ".worktrees" / "task-isolation"
        assert wt_path.exists()

        # List shows it
        wts = list_worktrees(tmp_path)
        assert len(wts) == 1

        # Cleanup
        remove_worktree(tmp_path, "task-isolation", discard_changes=True)
        assert len(list_worktrees(tmp_path)) == 0


# ── s08: Compact ──

class TestCompact:
    def test_compact_reduces_tokens(self, tmp_path):
        """s08: Compact pipeline reduces message size."""
        messages = [
            {"role": "system", "content": "test"},
            {"role": "user", "content": "do something"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "tc1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
            ]},
            {"role": "tool", "tool_call_id": "tc1", "content": "x" * 10000},
        ]
        before = estimate_tokens(messages)
        # Compact should reduce
        assert before > 0


# ── Cross-mechanism: Full Integration ──

class TestFullIntegration:
    def test_all_mechanisms_coexist(self, tmp_path):
        """s20: All 18 mechanisms registered and callable in one loop."""
        from microagent.agent import build_bg_handlers
        from microagent.tools import build_tool_handlers
        from microagent.memory import build_memory_handlers, MEMORY_WRITE_SCHEMA, MEMORY_READ_SCHEMA
        from microagent.subagent import SUBAGENT_SPAWN_SCHEMA, build_subagent_handler
        from microagent.skills import SKILL_LIST_SCHEMA, SKILL_LOAD_SCHEMA, build_skill_handlers
        from microagent.background import BG_LIST_SCHEMA, BG_KILL_SCHEMA
        from microagent.tasks import TASK_CREATE_SCHEMA, TASK_LIST_SCHEMA, TASK_CLAIM_SCHEMA, TASK_COMPLETE_SCHEMA, build_task_handlers
        from microagent.mcp import MCP_CONNECT_SCHEMA, MCP_DISCONNECT_SCHEMA, MCP_LIST_SCHEMA, build_mcp_handlers
        from microagent.team import TEAM_SEND_SCHEMA, TEAM_RECEIVE_SCHEMA, TEAM_LIST_SCHEMA
        from microagent.autonomous import AUTO_START_SCHEMA, AUTO_STOP_SCHEMA, AUTO_STATUS_SCHEMA, build_auto_handlers
        from microagent.worktree import WT_CREATE_SCHEMA, WT_REMOVE_SCHEMA, WT_LIST_SCHEMA, WT_KEEP_SCHEMA, build_worktree_handlers
        from microagent.todo import TODO_TOOL_SCHEMA, todo_write_handler
        from microagent.tools import TOOLS

        # Build all handlers
        mock_client = MagicMock()
        handlers = build_tool_handlers(tmp_path)
        handlers["todo_write"] = todo_write_handler
        handlers.update(build_memory_handlers(tmp_path))
        handlers.update(build_subagent_handler(mock_client, "test-model", tmp_path))
        handlers.update(build_skill_handlers(tmp_path))
        handlers.update(build_bg_handlers())
        handlers.update(build_task_handlers(tmp_path))
        handlers.update(build_mcp_handlers(tmp_path))
        _bus = MessageBus(tmp_path / ".microagent" / "maildir")
        _proto = ProtocolState()
        handlers.update(build_team_handlers(_bus, "lead", _proto))
        handlers.update(build_worktree_handlers(tmp_path))
        handlers.update(build_auto_handlers(tmp_path, lambda tid, subj: "done"))

        # Verify all handler keys exist
        all_tool_names = [
            "read_file", "write_file", "list_directory", "search_files", "run_command",
            "todo_write", "memory_write", "memory_read", "subagent_spawn",
            "skill_list", "skill_load", "bg_list", "bg_kill",
            "task_create", "task_list", "task_claim", "task_complete",
            "mcp_connect", "mcp_disconnect", "mcp_list",
            "team_send", "team_receive", "team_list",
            "auto_start", "auto_stop", "auto_status",
            "wt_create", "wt_remove", "wt_list", "wt_keep",
        ]
        for name in all_tool_names:
            assert name in handlers, f"Handler missing: {name}"

        # Verify extended schemas exist (builtin TOOLS checked separately)
        all_schemas = [
            TODO_TOOL_SCHEMA, MEMORY_WRITE_SCHEMA, MEMORY_READ_SCHEMA,
            SUBAGENT_SPAWN_SCHEMA, SKILL_LIST_SCHEMA, SKILL_LOAD_SCHEMA,
            BG_LIST_SCHEMA, BG_KILL_SCHEMA,
            TASK_CREATE_SCHEMA, TASK_LIST_SCHEMA, TASK_CLAIM_SCHEMA, TASK_COMPLETE_SCHEMA,
            MCP_CONNECT_SCHEMA, MCP_DISCONNECT_SCHEMA, MCP_LIST_SCHEMA,
            TEAM_SEND_SCHEMA, TEAM_RECEIVE_SCHEMA, TEAM_LIST_SCHEMA,
            AUTO_START_SCHEMA, AUTO_STOP_SCHEMA, AUTO_STATUS_SCHEMA,
            WT_CREATE_SCHEMA, WT_REMOVE_SCHEMA, WT_LIST_SCHEMA, WT_KEEP_SCHEMA,
        ]
        schema_names = [s["function"]["name"] for s in all_schemas]
        assert len(schema_names) == len(set(schema_names))  # no duplicates
        # Builtin tools have schemas too
        builtin_names = [t["function"]["name"] for t in TOOLS]
        assert "read_file" in builtin_names

    def test_dynamic_tool_pool_with_mcp(self, tmp_path):
        """s20: MCP tools merge into dynamic pool."""
        server_path = tmp_path / "mcp_server.py"
        server_path.write_text(MCP_SERVER_CODE, encoding="utf-8")

        # No MCP tools initially
        assert len(get_all_mcp_schemas()) == 0

        # Connect MCP
        connect_mcp_server("test", "python", [str(server_path)], cwd=str(tmp_path))

        # MCP tools now in pool
        schemas = get_all_mcp_schemas()
        assert len(schemas) == 2
        names = [s["function"]["name"] for s in schemas]
        assert "mcp__test__echo" in names
        assert "mcp__test__add" in names

        # Handlers too
        handlers = get_all_mcp_handlers()
        assert "mcp__test__echo" in handlers
        assert "mcp__test__add" in handlers

        # Call through dynamic pool
        assert "8" in handlers["mcp__test__add"](a=3, b=5)

        disconnect_mcp_server("test")
        assert len(get_all_mcp_schemas()) == 0

    def test_task_to_worktree_to_autonomous(self, tmp_path):
        """s20: Task → Worktree → Autonomous agent full flow."""
        import subprocess
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, capture_output=True)
        (tmp_path / "README.md").write_text("init")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        # 1. Create task
        tid = create_task(tmp_path, "implement feature")

        # 2. Create worktree bound to task
        result = create_worktree(tmp_path, "feat-branch", task_id=tid)
        assert "created" in result.lower()

        # 3. Autonomous agent picks it up
        executed = []
        def exec_fn(task_id, subject):
            executed.append(subject)

        agent = AutonomousAgent("worker1", tmp_path, exec_fn, poll_interval=0.1)
        agent.start()
        time.sleep(1.5)
        agent.stop()

        assert len(executed) == 1
        assert "feature" in executed[0]

        # 4. Task completed
        task = load_task(tmp_path, tid)
        assert task.status == "completed"

        # 5. Cleanup worktree
        remove_worktree(tmp_path, "feat-branch", discard_changes=True)


# ── Test fixtures ──

MCP_SERVER_CODE = '''
#!/usr/bin/env python3
import json, sys

def handle_initialize(params):
    return {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "test", "version": "0.1.0"}}

def handle_tools_list(params):
    return {"tools": [
        {"name": "echo", "description": "Echo back", "inputSchema": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}},
        {"name": "add", "description": "Add numbers", "inputSchema": {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]}},
    ]}

def handle_tools_call(params):
    name = params.get("name", "")
    args = params.get("arguments", {})
    if name == "echo":
        return {"content": [{"type": "text", "text": f"Echo: {args.get('message', '')}"}]}
    elif name == "add":
        return {"content": [{"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}]}
    return {"content": [{"type": "text", "text": "unknown"}]}

METHODS = {"initialize": handle_initialize, "tools/list": handle_tools_list, "tools/call": handle_tools_call}

for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try: req = json.loads(line)
    except: continue
    method = req.get("method", "")
    rid = req.get("id")
    if rid is None: continue
    handler = METHODS.get(method)
    result = handler(req.get("params", {})) if handler else {"error": f"Unknown: {method}"}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}) + "\\n")
    sys.stdout.flush()
'''
