"""Agent Loop — the core of MicroAgent.

The loop doesn't think. It calls the model, checks if the model
wants to use a tool, executes it, feeds the result back. That's it.

Reference: coding-agent-harness s01-s11
"""

import argparse
import json
import os
import sys
from pathlib import Path

from openai import OpenAI

from microagent.background import (
    should_run_background, start_background_task,
    collect_background_results, format_notifications, list_active_tasks,
    kill_background_task, BG_LIST_SCHEMA, BG_KILL_SCHEMA,
)
from microagent.compact import compact_pipeline, estimate_tokens, DEFAULT_BUDGET
from microagent.hooks import (
    PRE_TOOL_USE, POST_TOOL_USE, STOP, USER_PROMPT_SUBMIT,
    HookRegistry, HookEvent, create_default_hooks,
)
from microagent.memory import (
    write_memory, read_memory, list_memories, build_memory_index,
    load_relevant_memories, extract_memories, consolidate_memories,
    MEMORY_WRITE_SCHEMA, MEMORY_READ_SCHEMA, build_memory_handlers,
)
from microagent.mcp import (
    MCP_CONNECT_SCHEMA, MCP_DISCONNECT_SCHEMA, MCP_LIST_SCHEMA,
    build_mcp_handlers, get_all_mcp_schemas, get_all_mcp_handlers,
    auto_connect_mcp_servers,
)
from microagent.team import (
    MessageBus, ProtocolState,
    TEAM_SEND_SCHEMA, TEAM_RECEIVE_SCHEMA, TEAM_LIST_SCHEMA,
    build_team_handlers,
)
from microagent.autonomous import (
    AUTO_START_SCHEMA, AUTO_STOP_SCHEMA, AUTO_STATUS_SCHEMA,
    build_auto_handlers,
)
from microagent.worktree import (
    WT_CREATE_SCHEMA, WT_REMOVE_SCHEMA, WT_LIST_SCHEMA, WT_KEEP_SCHEMA,
    build_worktree_handlers,
)
from microagent.session import (
    SESSION_SAVE_SCHEMA, SESSION_LIST_SCHEMA,
    build_session_handlers, generate_session_id, load_session,
)
from microagent.tokens import TOKEN_STATS_SCHEMA, TokenTracker, build_token_handlers
from microagent.permissions import PermissionManager
from microagent.modes import PLAN, ACT, is_read_only_command
from microagent.prompt import build_system_prompt, reset_sections
from microagent.recovery import RecoveryState, call_llm_with_recovery
from microagent.stream import collect_stream
from microagent.subagent import SUBAGENT_SPAWN_SCHEMA, build_subagent_handler
from microagent.skills import (
    SKILL_LIST_SCHEMA, SKILL_LOAD_SCHEMA, build_skill_handlers, list_skills as list_skills_catalog,
)
from microagent.tasks import (
    TASK_CREATE_SCHEMA, TASK_LIST_SCHEMA, TASK_CLAIM_SCHEMA, TASK_COMPLETE_SCHEMA,
    build_task_handlers,
)
from microagent.todo import todo_reminder, todo_write_handler, TODO_TOOL_SCHEMA, todo_read, format_todos
from microagent.tools import TOOLS, build_tool_handlers
from microagent.ui import PlainUI, RichUI, create_ui
from microagent.cron import (
    CRON_ADD_SCHEMA, CRON_REMOVE_SCHEMA, CRON_LIST_SCHEMA,
    CronScheduler, build_cron_handlers,
)
from microagent.model_fallback import (
    MODEL_GROUP_SET_SCHEMA, MODEL_GROUP_LIST_SCHEMA,
    MODEL_GROUP_SWITCH_SCHEMA, MODEL_GROUP_REMOVE_SCHEMA,
    ModelFallback, build_model_handlers,
)

# ── Shared tool schema list (single source of truth) ──

EXTENDED_TOOL_SCHEMAS = [
    TODO_TOOL_SCHEMA, MEMORY_WRITE_SCHEMA, MEMORY_READ_SCHEMA,
    SUBAGENT_SPAWN_SCHEMA, SKILL_LIST_SCHEMA, SKILL_LOAD_SCHEMA,
    BG_LIST_SCHEMA, BG_KILL_SCHEMA,
    TASK_CREATE_SCHEMA, TASK_LIST_SCHEMA, TASK_CLAIM_SCHEMA, TASK_COMPLETE_SCHEMA,
    MCP_CONNECT_SCHEMA, MCP_DISCONNECT_SCHEMA, MCP_LIST_SCHEMA,
    TEAM_SEND_SCHEMA, TEAM_RECEIVE_SCHEMA, TEAM_LIST_SCHEMA,
    AUTO_START_SCHEMA, AUTO_STOP_SCHEMA, AUTO_STATUS_SCHEMA,
    WT_CREATE_SCHEMA, WT_REMOVE_SCHEMA, WT_LIST_SCHEMA, WT_KEEP_SCHEMA,
    SESSION_SAVE_SCHEMA, SESSION_LIST_SCHEMA, TOKEN_STATS_SCHEMA,
    CRON_ADD_SCHEMA, CRON_REMOVE_SCHEMA, CRON_LIST_SCHEMA,
    MODEL_GROUP_SET_SCHEMA, MODEL_GROUP_LIST_SCHEMA,
    MODEL_GROUP_SWITCH_SCHEMA, MODEL_GROUP_REMOVE_SCHEMA,
]

ALL_TOOL_SCHEMAS = TOOLS + EXTENDED_TOOL_SCHEMAS


def _register_all_handlers(
    handlers: dict, client: OpenAI, model: str, workdir: Path,
    messages: list[dict], session_id: str, tracker: TokenTracker,
) -> None:
    """Register all tool handlers (eliminates duplication between run_session and main)."""
    handlers["todo_write"] = todo_write_handler
    handlers.update(build_memory_handlers(workdir))
    handlers.update(build_subagent_handler(client, model, workdir))
    handlers.update(build_skill_handlers(workdir))
    handlers.update(build_bg_handlers())
    handlers.update(build_task_handlers(workdir))
    handlers.update(build_mcp_handlers(workdir))
    # Layer 5: Multi-Agent
    _bus = MessageBus(workdir / ".microagent" / "maildir")
    _proto = ProtocolState()
    handlers.update(build_team_handlers(_bus, "lead", _proto))
    handlers.update(build_worktree_handlers(workdir))
    handlers.update(build_auto_handlers(workdir, lambda tid, subj: f"[auto] {subj} done"))
    handlers.update(build_session_handlers(workdir, messages, session_id))
    handlers.update(build_token_handlers(tracker))
    # P3-14: Cron scheduler
    _cron = CronScheduler(workdir)
    handlers.update(build_cron_handlers(_cron))
    # P3-15: Model fallback
    _fallback = ModelFallback(workdir)
    handlers.update(build_model_handlers(_fallback))

MAX_TURNS = 30
MAX_OUTPUT = 10000

# Commands available in interactive mode
COMMANDS = {
    "/plan": "Switch to plan mode (read-only, no file modifications)",
    "/act": "Switch to act mode (full read/write/execute)",
    "/compact": "Manually trigger context compaction",
    "/status": "Show current mode, todos, and stats",
    "/help": "Show available commands",
    "/quit": "Exit the session",
}


def load_dotenv() -> None:
    """Load .env file into os.environ if present."""
    for candidate in [Path(".env"), Path(__file__).resolve().parents[3] / ".env"]:
        if candidate.exists():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key, value = key.strip(), value.strip()
                if value and value[0] == value[-1] in ('"', "'"):
                    value = value[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = value
            return


def agent_loop(
    client: OpenAI,
    model: str,
    messages: list,
    tools: list,
    handlers: dict,
    ui: PlainUI | RichUI | None = None,
    hooks: HookRegistry | None = None,
    recovery_state: RecoveryState | None = None,
    mode: str = ACT,
    workdir: str = ".",
    tracker: TokenTracker | None = None,
    perm_manager: PermissionManager | None = None,
) -> None:
    """Core loop: LLM call → check tool_calls → execute → append → continue."""
    if ui is None:
        ui = PlainUI()
    if hooks is None:
        hooks = create_default_hooks()
    if recovery_state is None:
        recovery_state = RecoveryState()

    compact_fn = lambda msgs: compact_pipeline(msgs, DEFAULT_BUDGET, client, model)

    for turn in range(MAX_TURNS):
        if turn > 0:
            ui.turn(turn + 1)

        # Inject todo reminder
        reminder = todo_reminder()
        if reminder:
            messages.append({"role": "user", "content": reminder})

        # Compact pipeline
        if estimate_tokens(messages) > DEFAULT_BUDGET:
            compacted = compact_pipeline(messages, DEFAULT_BUDGET, client, model)
            messages.clear()
            messages.extend(compacted)

        # Inject background task notifications
        bg_notifications = collect_background_results()
        if bg_notifications:
            notif_text = format_notifications(bg_notifications)
            messages.append({"role": "user", "content": notif_text})

        # Rebuild system prompt with current mode
        messages[0] = {"role": "system", "content": build_system_prompt({"workdir": workdir, "mode": mode})}

        # Assemble dynamic tool pool (builtin + MCP)
        dynamic_tools = tools + get_all_mcp_schemas()
        dynamic_handlers = {**handlers, **get_all_mcp_handlers()}

        # 1. Call LLM
        stream = call_llm_with_recovery(
            client, model, messages, dynamic_tools,
            stream=True, state=recovery_state,
            compact_fn=compact_fn, ui=ui,
        )

        # 2. Collect response
        tool_calls, text_content, usage = collect_stream(stream, on_token=ui.stream_token)
        if text_content:
            ui.stream_end()

        # 2b. Track token usage
        if tracker and usage:
            tracker.update(usage.get("input_tokens", 0), usage.get("output_tokens", 0))

        # 3. Append assistant message
        assistant_msg = {"role": "assistant", "content": text_content if text_content else None}
        if tool_calls:
            assistant_msg["tool_calls"] = tool_calls
        messages.append(assistant_msg)

        # 4. No tool_calls → done
        if not tool_calls:
            hooks.trigger(STOP)
            return

        # 5. Execute tool_calls (concurrent for multiple calls)
        def _execute_single(tc: dict) -> tuple[str, str, str, str, dict]:
            """Execute one tool_call. Returns (tool_call_id, fn_name, result_str, status, fn_args)."""
            fn_name = tc["function"]["name"]
            fn_args_str = tc["function"]["arguments"]
            tool_call_id = tc["id"]

            try:
                fn_args = json.loads(fn_args_str) if fn_args_str else {}
            except json.JSONDecodeError:
                fn_args = {}

            # Plan mode: block write_file and mutating commands
            if mode == PLAN:
                if fn_name == "write_file":
                    return tool_call_id, fn_name, "⛔ BLOCKED: write_file not allowed in plan mode. Switch to act mode with /act", "blocked", fn_args
                if fn_name == "run_command" and not is_read_only_command(fn_args.get("command", "")):
                    return tool_call_id, fn_name, "⛔ BLOCKED: mutating command not allowed in plan mode. Switch to act mode with /act", "blocked", fn_args

            # Interactive permission check
            if perm_manager and not perm_manager.is_allowed(fn_name, fn_args):
                decision = perm_manager.confirm(fn_name, fn_args)
                if decision == "no":
                    return tool_call_id, fn_name, f"⛔ Permission denied: {fn_name}", "blocked", fn_args

            # PreToolUse hook
            hook_result = hooks.trigger(PRE_TOOL_USE, tool_name=fn_name, tool_args=fn_args)
            if hook_result and hook_result.blocked:
                return tool_call_id, fn_name, f"BLOCKED: {hook_result.block_message}", "blocked", fn_args

            ui.tool_call(fn_name, fn_args)

            if fn_name in dynamic_handlers:
                # Background task interception for run_command
                if fn_name == "run_command" and should_run_background(fn_args.get("command", "")):
                    cmd = fn_args.get("command", "")
                    bg_id = start_background_task(cmd, Path(workdir))
                    result = f"[Background task {bg_id} started: {cmd[:60]}]\nUse bg_list to check status. Results will appear when done."
                else:
                    try:
                        result = dynamic_handlers[fn_name](**fn_args)
                    except Exception as e:
                        result = f"Error: {e}"
            else:
                result = f"Error: Unknown tool: {fn_name}"

            if len(result) > MAX_OUTPUT:
                result = result[:MAX_OUTPUT] + f"\n... (truncated, {len(result)} chars total)"

            return tool_call_id, fn_name, result, "ok", fn_args

        # Run tool_calls concurrently
        if len(tool_calls) == 1:
            # Single call — no thread overhead
            results = [_execute_single(tool_calls[0])]
        else:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=min(len(tool_calls), 4)) as pool:
                futures = {pool.submit(_execute_single, tc): tc for tc in tool_calls}
                results = []
                for future in as_completed(futures):
                    results.append(future.result())
            # Sort by tool_call_id to maintain deterministic order
            results.sort(key=lambda r: r[0])

        # Append all results
        for tool_call_id, fn_name, result, status, fn_args in results:
            ui.tool_result(result)
            hooks.trigger(POST_TOOL_USE, tool_name=fn_name, tool_args=fn_args, tool_result=result)
            messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": result})

    ui.error(f"Reached max turns ({MAX_TURNS})")


def handle_command(
    user_input: str, mode: str, ui: PlainUI | RichUI,
    messages: list[dict] | None = None,
    client=None, model: str = "",
) -> tuple[str | None, str | None]:
    """Handle slash commands. Returns (new_mode_or_None, remaining_text_or_None).

    remaining_text is the part after the command, e.g. "/plan 你能干什么" → "你能干什么".
    If no remaining text, returns None for the second element.
    """
    parts = user_input.strip().split(None, 1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else None

    if cmd == "/plan":
        ui.error("Switched to PLAN mode (read-only)")
        return PLAN, rest
    elif cmd == "/act":
        ui.error("Switched to ACT mode (full access)")
        return ACT, rest
    elif cmd == "/compact":
        if messages is not None:
            before = estimate_tokens(messages)
            compacted = compact_pipeline(messages, DEFAULT_BUDGET, client, model)
            messages.clear()
            messages.extend(compacted)
            after = estimate_tokens(messages)
            ui.error(f"Compacted: {before} → {after} tokens")
        else:
            ui.error("Compact not available (no messages)")
        return mode, rest
    elif cmd == "/status":
        todos = todo_read()
        token_info = ""
        if messages is not None:
            token_info = f" | Tokens: ~{estimate_tokens(messages)}"
        ui.error(f"Mode: {mode.upper()}{token_info} | Todos: {len(todos)} tasks")
        if todos:
            ui.error(format_todos(todos))
        return mode, rest
    elif cmd == "/help":
        for k, v in COMMANDS.items():
            ui.error(f"  {k:8s} {v}")
        return mode, rest
    elif cmd == "/quit":
        return None, rest
    else:
        ui.error(f"Unknown command: {cmd}. Type /help for commands.")
        return mode, rest


def build_bg_handlers() -> dict:
    """Build background task tool handlers."""
    return {
        "bg_list": lambda **kwargs: _handle_bg_list(),
        "bg_kill": lambda **kwargs: kill_background_task(kwargs.get("bg_id", "")),
    }


def _handle_bg_list() -> str:
    tasks = list_active_tasks()
    if not tasks:
        return "No background tasks running"
    lines = ["Running background tasks:"]
    for t in tasks:
        status = "✅ done" if t["done"] else "⏳ running"
        lines.append(f"  {t['id']}: {t['command']} ({status})")
    return "\n".join(lines)


def run_session(client: OpenAI, model: str, workdir: Path, ui: PlainUI | RichUI) -> None:
    """Run an interactive session with mode switching."""
    reset_sections()
    mode = ACT
    messages = [
        {"role": "system", "content": build_system_prompt({"workdir": str(workdir), "mode": mode, "memories": ""})},
    ]

    handlers = build_tool_handlers(workdir)
    session_id = generate_session_id()
    tracker = TokenTracker(model=model)
    perm_manager = PermissionManager(workdir, ui=ui)
    _register_all_handlers(handlers, client, model, workdir, messages, session_id, tracker)
    all_tools = ALL_TOOL_SCHEMAS

    while True:
        user_input = ui.prompt_input()
        if not user_input.strip():
            break

        # Handle slash commands
        if user_input.strip().startswith("/"):
            new_mode, rest = handle_command(user_input.strip(), mode, ui, messages, client, model)
            if new_mode is None:
                break
            mode = new_mode
            # Rebuild system prompt with current mode
            messages[0] = {"role": "system", "content": build_system_prompt({"workdir": str(workdir), "mode": mode})}
            # If command had trailing text, treat it as user input
            if rest:
                user_input = rest
            else:
                continue

        # Normal task input
        hooks = create_default_hooks()
        hooks.trigger(USER_PROMPT_SUBMIT, user_input=user_input)
        messages.append({"role": "user", "content": user_input})
        agent_loop(client, model, messages, all_tools, handlers, ui=ui, hooks=hooks, mode=mode, workdir=str(workdir), tracker=tracker, perm_manager=perm_manager)

    ui.done()


def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="MicroAgent — minimal file-system agent")
    parser.add_argument("--task", "-t", default=None, help="Task description (omit for interactive mode)")
    parser.add_argument("--dir", "-d", default=".", help="Workspace directory (default: .)")
    default_model = os.environ.get("DEFAULT_MODEL", "gpt-4o-mini")
    parser.add_argument("--model", "-m", default=default_model, help=f"Model name (default: {default_model})")
    parser.add_argument("--plan", action="store_true", help="Start in plan mode (read-only)")
    parser.add_argument("--resume", "-r", default=None, help="Resume session ID")
    parser.add_argument("--version", "-V", action="store_true", help="Show version and exit")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output (show tool args, timing)")
    args = parser.parse_args()

    if args.version:
        from microagent import __version__
        print(f"MicroAgent {__version__}")
        sys.exit(0)

    workdir = Path(args.dir).resolve()
    if not workdir.exists():
        print(f"Error: Directory not found: {workdir}")
        sys.exit(1)

    ui = create_ui()
    client = OpenAI()

    handlers = build_tool_handlers(workdir)
    session_id = generate_session_id()
    messages = []  # will be populated below
    tracker = TokenTracker(model=args.model)
    perm_manager = PermissionManager(workdir, ui=ui)
    # In task mode (-t), pre-allow dangerous tools (no stdin for interactive confirm)
    if args.task:
        for tool in ("write_file", "run_command"):
            perm_manager.allow_tool(tool)
    _register_all_handlers(handlers, client, args.model, workdir, messages, session_id, tracker)
    all_tools = ALL_TOOL_SCHEMAS

    reset_sections()
    initial_mode = PLAN if args.plan else ACT

    # Auto-connect MCP servers from .microagent/mcp.json
    for r in auto_connect_mcp_servers(workdir):
        ui.error(r)

    # --resume: load previous session (only non-system messages)
    if args.resume:
        loaded = load_session(workdir, args.resume)
        if loaded is None:
            ui.error(f"Session '{args.resume}' not found")
            sys.exit(1)
        # Keep only user/assistant/tool messages (system always rebuilt fresh)
        for m in loaded:
            if m.get("role") != "system":
                messages.append(m)
        session_id = args.resume
        ui.error(f"Resumed session: {session_id} ({len(messages)} messages)")

    if args.task:
        if args.task.lstrip().startswith("/"):
            ui.error("Slash commands (like /plan) are for interactive mode only.")
            ui.error("Use --plan flag instead: microagent --plan -t \"your task\"")
            sys.exit(1)
        # Inject relevant memories into system prompt
        mem_ctx = load_relevant_memories(workdir, args.task, client, args.model)
        system_content = build_system_prompt({"workdir": str(workdir), "mode": initial_mode, "memories": mem_ctx})
        ui.header(str(workdir), args.task, args.model)
        # Insert system at front, then restored context, then new user task
        messages.insert(0, {"role": "system", "content": system_content})
        messages.append({"role": "user", "content": args.task})
        agent_loop(client, args.model, messages, all_tools, handlers, ui=ui, mode=initial_mode, workdir=str(workdir), tracker=tracker, perm_manager=perm_manager)
        # Extract memories after session
        extract_memories(workdir, messages, client, args.model)
        consolidate_memories(workdir, client, args.model)
        # Print token usage summary
        if tracker.request_count > 0:
            ui.error(f"📊 {tracker.summary()}")
        ui.done()
    else:
        ui.header(str(workdir), "(interactive)", args.model)
        ui.error(f"Mode: {initial_mode.upper()} | Commands: /plan /act /status /help /quit")
        run_session(client, args.model, workdir, ui)


if __name__ == "__main__":
    main()
