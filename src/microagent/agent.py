"""Agent Loop — the core of MicroAgent.

The loop doesn't think. It calls the model, checks if the model
wants to use a tool, executes it, feeds the result back. That's it.

Reference: coding-agent-harness s01
"""

import argparse
import json
import os
import sys
from pathlib import Path

from openai import OpenAI

from microagent.prompt import build_system_prompt
from microagent.stream import collect_stream
from microagent.tools import TOOLS, build_tool_handlers
from microagent.ui import PlainUI, RichUI, create_ui

MAX_TURNS = 30  # Prevent infinite loop
MAX_OUTPUT = 10000  # Truncate tool results


def load_dotenv() -> None:
    """Load .env file into os.environ if present.

    Why: users store API keys in .env instead of exporting every time.
    Only sets variables not already in env — explicit env vars take precedence.
    """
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
) -> None:
    """Core loop: LLM call → check tool_calls → execute → append → continue."""
    if ui is None:
        ui = PlainUI()

    for turn in range(MAX_TURNS):
        if turn > 0:
            ui.turn(turn + 1)

        # 1. Call LLM (streaming)
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            stream=True,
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

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": result,
                }
            )

    ui.error(f"Reached max turns ({MAX_TURNS})")


def run_session(client: OpenAI, model: str, workdir: Path, ui: PlainUI | RichUI) -> None:
    """Run an interactive session — user can give multiple tasks in sequence."""
    handlers = build_tool_handlers(workdir)
    messages = [
        {"role": "system", "content": build_system_prompt(str(workdir))},
    ]

    while True:
        # Get task from user
        task = ui.prompt_input()
        if not task.strip():
            break

        messages.append({"role": "user", "content": task})
        agent_loop(client, model, messages, TOOLS, handlers, ui)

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

    if args.task:
        # Single-task mode (backward compatible)
        ui.header(str(workdir), args.task, args.model)
        handlers = build_tool_handlers(workdir)
        messages = [
            {"role": "system", "content": build_system_prompt(str(workdir))},
            {"role": "user", "content": args.task},
        ]
        agent_loop(client, args.model, messages, TOOLS, handlers, ui)
        ui.done()
    else:
        # Interactive mode
        ui.header(str(workdir), "(interactive)", args.model)
        ui.interactive_hint()
        run_session(client, args.model, workdir, ui)


if __name__ == "__main__":
    main()
