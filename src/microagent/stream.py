"""Streaming response collector for OpenAI SDK.

OpenAI streaming tool_calls are incremental:
each chunk contains only a delta fragment, must be assembled by index.
"""

from __future__ import annotations

from typing import Callable


def collect_stream(
    stream,
    on_token: Callable[[str], None] | None = None,
) -> tuple[list[dict], str]:
    """Collect tool_calls and text content from a streaming response.

    Args:
        stream: OpenAI streaming response iterator.
        on_token: Callback for each streamed text token. If None, prints to stdout.

    Returns:
        (tool_calls, text_content) where tool_calls is a list of
        dicts matching OpenAI's tool_calls message format.
    """
    tool_call_deltas: dict[int, dict] = {}
    text_parts: list[str] = []

    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta

        if delta.content:
            text_parts.append(delta.content)
            if on_token:
                on_token(delta.content)
            else:
                print(delta.content, end="", flush=True)

        if delta.tool_calls:
            for tc_delta in delta.tool_calls:
                idx = tc_delta.index
                if idx not in tool_call_deltas:
                    tool_call_deltas[idx] = {"id": "", "name": "", "arguments": ""}
                if tc_delta.id:
                    tool_call_deltas[idx]["id"] = tc_delta.id
                if tc_delta.function:
                    if tc_delta.function.name:
                        tool_call_deltas[idx]["name"] = tc_delta.function.name
                    if tc_delta.function.arguments:
                        tool_call_deltas[idx]["arguments"] += tc_delta.function.arguments

    text_content = "".join(text_parts)
    if text_content and not on_token:
        print()  # newline after streamed text

    tool_calls = []
    for idx in sorted(tool_call_deltas.keys()):
        tc = tool_call_deltas[idx]
        tool_calls.append(
            {
                "id": tc["id"],
                "type": "function",
                "function": {"name": tc["name"], "arguments": tc["arguments"]},
            }
        )

    return tool_calls, text_content
