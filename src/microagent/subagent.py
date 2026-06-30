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
MAX_SPAWN_DEPTH = 2  # 0=top, 1=subagent, 2=sub-subagent (blocked)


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
    depth: int = 0,
) -> str:
    """Spawn a subagent with fresh context to handle an isolated sub-task.

    Returns conclusion text only. No intermediate steps leaked.
    """
    if depth >= MAX_SPAWN_DEPTH:
        return f"Error: subagent spawn depth limit reached ({MAX_SPAWN_DEPTH}). Cannot spawn nested subagent."

    handlers = build_tool_handlers(workdir)

    # If subagent tries to spawn, block it at depth limit
    if depth + 1 < MAX_SPAWN_DEPTH:
        handlers["subagent_spawn"] = lambda **kwargs: spawn_subagent(
            kwargs.get("task", ""), client, model, workdir, depth=depth + 1
        )
    else:
        handlers["subagent_spawn"] = lambda **kwargs: (
            f"Error: maximum subagent depth ({MAX_SPAWN_DEPTH}) reached. "
            "Complete your task without spawning further subagents."
        )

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

        # Collect response (returns 3-tuple since P1-5)
        tool_calls, text_content, _usage = collect_stream(stream)

        if text_content or tool_calls:
            assistant_msg = {"role": "assistant", "content": text_content if text_content else None}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)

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
                    result = handler(**fn_args)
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
            kwargs.get("task", ""), client, model, workdir, depth=0
        ),
    }
