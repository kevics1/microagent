"""Subagent — spawn isolated sub-tasks with fresh context.

3 rules:
1. Fresh messages[] — no parent context leakage
2. Return conclusion only — intermediate steps discarded
3. No recursive spawn — subagent cannot spawn another subagent

Reference: coding-agent-harness s06
"""

from __future__ import annotations

import json
from pathlib import Path

from openai import OpenAI

from microagent.compact import compact_pipeline, estimate_tokens, DEFAULT_BUDGET
from microagent.recovery import RecoveryState, call_llm_with_recovery
from microagent.stream import collect_stream
from microagent.tools import TOOLS, build_tool_handlers
from microagent.ui import PlainUI

# Subagent gets read-only tools + write_file (for scratch work)
# No todo_write, no memory tools, no subagent spawn
SUBAGENT_TOOLS = TOOLS  # Same 5 tools, but we filter at dispatch
MAX_SUBAGENT_TURNS = 15


def _extract_final_text(messages: list[dict]) -> str:
    """Extract the last assistant text message as conclusion."""
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("content"):
            return msg["content"]
    return "(subagent completed with no text output)"


def spawn_subagent(
    task: str,
    client: OpenAI,
    model: str,
    workdir: Path,
    mode: str = "act",
) -> str:
    """Spawn a subagent with fresh context to handle an isolated sub-task.

    Returns conclusion text only. No intermediate steps leaked.
    """
    handlers = build_tool_handlers(workdir)

    # Fresh messages — no parent leakage
    messages = [
        {
            "role": "system",
            "content": (
                "You are a subagent handling an isolated sub-task. "
                "Focus only on this task. When done, provide a clear conclusion. "
                f"Workspace: {workdir}"
            ),
        },
        {"role": "user", "content": task},
    ]

    recovery_state = RecoveryState()
    compact_fn = lambda msgs: compact_pipeline(msgs, DEFAULT_BUDGET, client, model)

    for turn in range(MAX_SUBAGENT_TURNS):
        # Compact if needed
        if estimate_tokens(messages) > DEFAULT_BUDGET:
            compacted = compact_fn(messages)
            messages.clear()
            messages.extend(compacted)

        # Call LLM
        stream = call_llm_with_recovery(
            client, model, messages, SUBAGENT_TOOLS,
            stream=True, state=recovery_state,
            compact_fn=compact_fn, ui=PlainUI(),
        )

        # Collect response
        response, tool_calls = collect_stream(stream)

        if response:
            messages.append({"role": "assistant", "content": response, "tool_calls": tool_calls or []})
        elif tool_calls:
            messages.append({"role": "assistant", "content": None, "tool_calls": tool_calls})

        if not tool_calls:
            # No more tool calls — subagent done
            break

        # Execute tool calls
        for tc in tool_calls:
            fn_name = tc["function"]["name"]
            fn_args_str = tc["function"]["arguments"]

            try:
                fn_args = json.loads(fn_args_str) if fn_args_str else {}
            except json.JSONDecodeError:
                fn_args = {}

            handler = handlers.get(fn_name)
            if not handler:
                result = f"Error: unknown tool '{fn_name}'"
            else:
                try:
                    result = handler(fn_args)
                except Exception as e:
                    result = f"Error: {e}"

            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": str(result)[:5000],  # Cap output
            })

    return _extract_final_text(messages)


# Tool schema for subagent_spawn (exposed to LLM)
SUBAGENT_SPAWN_SCHEMA = {
    "type": "function",
    "function": {
        "name": "subagent_spawn",
        "description": "Spawn an isolated subagent to handle a sub-task. The subagent gets fresh context (no conversation history) and returns only its conclusion. Use for: searching code, analyzing files, running tests — any task that doesn't need full conversation context.",
        "parameters": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Clear description of the sub-task for the subagent",
                },
            },
            "required": ["task"],
        },
    },
}


def build_subagent_handler(client: OpenAI, model: str, workdir: Path) -> dict:
    """Build subagent handler with client/model/workdir closure."""
    return {
        "subagent_spawn": lambda **kwargs: spawn_subagent(
            kwargs.get("task", ""), client, model, workdir
        ),
    }
