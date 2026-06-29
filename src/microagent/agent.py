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

from microagent.compact import compact_pipeline, estimate_tokens, DEFAULT_BUDGET
from microagent.hooks import (
    PRE_TOOL_USE, POST_TOOL_USE, STOP, USER_PROMPT_SUBMIT,
    HookRegistry, HookEvent, create_default_hooks,
)
from microagent.prompt import build_system_prompt
from microagent.recovery import RecoveryState, call_llm_with_recovery
from microagent.stream import collect_stream
from microagent.todo import todo_reminder, todo_write_handler, TODO_TOOL_SCHEMA
from microagent.tools import TOOLS, build_tool_handlers
from microagent.ui import PlainUI, RichUI, create_ui

MAX_TURNS = 30  # Prevent infinite loop
MAX_OUTPUT = 10000  # Truncate tool results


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
) -> None:
    """Core loop: LLM call → check tool_calls → execute → append → continue.

    Now with: compact, error recovery, hooks, todo reminder.
    """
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

        # Inject todo reminder into messages (nag pattern)
        reminder = todo_reminder()
        if reminder:
            # Append as system-level nudge before LLM call
            messages.append({"role": "user", "content": reminder})

        # Compact pipeline before LLM call
        if estimate_tokens(messages) > DEFAULT_BUDGET:
            compacted = compact_pipeline(messages, DEFAULT_BUDGET, client, model)
            messages.clear()
            messages.extend(compacted)

        # 1. Call LLM (streaming) with error recovery
        stream = call_llm_with_recovery(
            client, model, messages, tools,
            stream=True, state=recovery_state,
            compact_fn=compact_fn, ui=ui,
        )

        # 2. Collect response — stream tokens through UI
        tool_calls, text_content = collect_stream(stream, on_token=ui.stream_token)
        if text_content:
            ui.stream_end()

        # 3. Append assistant message
        assistant_msg = {"role": "assistant", "content": text_content if text_content else None}
        if tool_calls:
            assistant_msg["tool_calls"] = tool_calls
        messages.append(assistant_msg)

        # 4. No tool_calls → done
        if not tool_calls:
            hooks.trigger(STOP)
            return

        # 5. Execute tool_calls
        for tc in tool_calls:
            fn_name = tc["function"]["name"]
            fn_args_str = tc["function"]["arguments"]
            tool_call_id = tc["id"]

            try:
                fn_args = json.loads(fn_args_str) if fn_args_str else {}
            except json.JSONDecodeError:
                fn_args = {}

            # PreToolUse hook (can block)
            hook_result = hooks.trigger(
                PRE_TOOL_USE, tool_name=fn_name, tool_args=fn_args
            )
            if hook_result and hook_result.blocked:
                result = hook_result.block_message
                ui.tool_call(fn_name, fn_args)
                ui.tool_result(f"BLOCKED: {result}")
                messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": result})
                continue

            ui.tool_call(fn_name, fn_args)

            if fn_name in handlers:
                try:
                    result = handlers[fn_name](**fn_args)
                except Exception as e:
                    result = f"Error: {e}"
            else:
                result = f"Error: Unknown tool: {fn_name}"

            if len(result) > MAX_OUTPUT:
                result = result[:MAX_OUTPUT] + f"\n... (truncated, {len(result)} chars total)"

            ui.tool_result(result)

            # PostToolUse hook
            hooks.trigger(POST_TOOL_USE, tool_name=fn_name, tool_args=fn_args, tool_result=result)

            messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": result})

    ui.error(f"Reached max turns ({MAX_TURNS})")


def run_session(client: OpenAI, model: str, workdir: Path, ui: PlainUI | RichUI) -> None:
    """Run an interactive session — user can give multiple tasks in sequence."""
    handlers = build_tool_handlers(workdir)
    # Add todo_write handler
    handlers["todo_write"] = todo_write_handler

    all_tools = TOOLS + [TODO_TOOL_SCHEMA]
    messages = [
        {"role": "system", "content": build_system_prompt({"workdir": str(workdir)})},
    ]

    while True:
        task = ui.prompt_input()
        if not task.strip():
            break

        # UserPromptSubmit hook
        hooks = create_default_hooks()
        hooks.trigger(USER_PROMPT_SUBMIT, user_input=task)

        messages.append({"role": "user", "content": task})
        agent_loop(client, model, messages, all_tools, handlers, ui=ui, hooks=hooks)

    ui.done()


def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="MicroAgent — minimal file-system agent")
    parser.add_argument("--task", "-t", default=None, help="Task description (omit for interactive mode)")
    parser.add_argument("--dir", "-d", default=".", help="Workspace directory (default: .)")
    default_model = os.environ.get("DEFAULT_MODEL", "gpt-4o-mini")
    parser.add_argument("--model", "-m", default=default_model, help=f"Model name (default: {default_model})")
    args = parser.parse_args()

    workdir = Path(args.dir).resolve()
    if not workdir.exists():
        print(f"Error: Directory not found: {workdir}")
        sys.exit(1)

    ui = create_ui()
    client = OpenAI()

    # Build tools + handlers (including todo_write)
    handlers = build_tool_handlers(workdir)
    handlers["todo_write"] = todo_write_handler
    all_tools = TOOLS + [TODO_TOOL_SCHEMA]

    if args.task:
        # Single-task mode
        ui.header(str(workdir), args.task, args.model)
        messages = [
            {"role": "system", "content": build_system_prompt({"workdir": str(workdir)})},
            {"role": "user", "content": args.task},
        ]
        agent_loop(client, args.model, messages, all_tools, handlers, ui=ui)
        ui.done()
    else:
        # Interactive mode
        ui.header(str(workdir), "(interactive)", args.model)
        ui.interactive_hint()
        run_session(client, args.model, workdir, ui)


if __name__ == "__main__":
    main()
