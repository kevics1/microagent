"""Context Compact — 4-layer pipeline to keep messages under token budget.

Run layers in order, cheap first, expensive last. Stop when under budget.

Reference: coding-agent-harness s08
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Rough token estimate: 1 token ≈ 4 chars for English, ~2 chars for CJK
CHARS_PER_TOKEN = 3.5

# Default budget in tokens (approximate)
DEFAULT_BUDGET = 8000
MAX_OUTPUT_COMPACT = 2000  # Layer 3: truncate tool outputs to this


def estimate_tokens(messages: list[dict]) -> int:
    """Rough token count estimation."""
    total = 0
    for msg in messages:
        if msg.get("content"):
            total += len(msg["content"]) // CHARS_PER_TOKEN
        if msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                total += len(tc.get("function", {}).get("arguments", "")) // CHARS_PER_TOKEN
        # Count role + tool_call_id overhead
        total += 4  # rough overhead per message
    return total


def snip_compact(messages: list[dict]) -> list[dict]:
    """Layer 1: Free. Strip whitespace, remove exact duplicate tool results."""
    seen_outputs = set()
    result = []
    for msg in messages:
        # Deduplicate identical tool results
        if msg.get("role") == "tool":
            content = msg.get("content", "")
            # Hash first 200 chars for dedup
            key = content[:200]
            if key in seen_outputs:
                msg = {**msg, "content": "[duplicate output snipped]"}
            else:
                seen_outputs.add(key)
        # Strip excessive whitespace in text content
        if msg.get("content") and isinstance(msg["content"], str):
            msg = {**msg, "content": re.sub(r"\n{3,}", "\n\n", msg["content"])}
        result.append(msg)
    return result


def micro_compact(messages: list[dict]) -> list[dict]:
    """Layer 2: Near-free. Abbreviate long file listings, collapse repeated patterns."""
    result = []
    for msg in messages:
        content = msg.get("content", "")
        if not content or not isinstance(content, str):
            result.append(msg)
            continue
        # Collapse file listings with many entries: keep first 5 + "... N more"
        lines = content.split("\n")
        if len(lines) > 20 and any(l.strip().startswith(("     ", "[DIR]", "File:")) for l in lines[:5]):
            header = lines[:5]
            footer = lines[-3:]
            content = "\n".join(header) + f"\n... ({len(lines) - 8} lines snipped) ...\n" + "\n".join(footer)
            msg = {**msg, "content": content}
        result.append(msg)
    return result


def _smart_truncate(content: str, max_chars: int) -> str:
    """Smart truncation that preserves structure.

    - JSON: keep first { and last } (or [ ])
    - Code: keep first/last lines
    - Log output: keep head + tail
    """
    if len(content) <= max_chars:
        return content

    head_size = int(max_chars * 0.7)
    tail_size = max_chars - head_size - 30  # 30 for ellipsis

    head = content[:head_size]
    tail = content[-tail_size:]

    # Detect JSON: try to keep closing bracket
    stripped = content.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return head + f"\n... ({len(content)} chars, truncated) ...\n" + tail
    elif stripped.startswith("[") and stripped.endswith("]"):
        return head + f"\n... ({len(content)} chars, truncated) ...\n" + tail

    # Default: head + ellipsis
    return head + f"\n... ({len(content)} chars → {max_chars}, truncated) ..."


def budget_compact(messages: list[dict], max_output: int = MAX_OUTPUT_COMPACT) -> list[dict]:
    """Layer 3: Free. Truncate large tool results using smart truncation."""
    result = []
    for msg in messages:
        content = msg.get("content", "")
        if msg.get("role") == "tool" and content and len(content) > max_output:
            truncated = _smart_truncate(content, max_output)
            msg = {**msg, "content": truncated}
        result.append(msg)
    return result


def compact_history(
    messages: list[dict],
    keep_recent: int = 4,
    client=None,
    model: str = "",
) -> list[dict]:
    """Layer 4: Expensive. LLM-summarize old turns, keep recent N verbatim.

    Why: when layers 1-3 aren't enough, we ask the LLM to summarize
    the conversation history, keeping only recent turns intact.
    """
    if len(messages) <= keep_recent + 1:
        return messages  # Nothing to compact

    # Preserve: system prompt + last N messages
    system_msgs = [m for m in messages if m.get("role") == "system"]
    recent = messages[-keep_recent:]
    old = messages[len(system_msgs):-keep_recent]

    if not old:
        return messages

    # Build summary from old turns
    summary_parts = []
    for msg in old:
        role = msg.get("role", "")
        content = msg.get("content", "")
        if role == "assistant" and content:
            summary_parts.append(f"Assistant: {content[:500]}")
        elif role == "tool":
            fn_name = ""
            if msg.get("tool_call_id"):
                # Find matching tool_call in preceding assistant message
                for prev in messages:
                    for tc in prev.get("tool_calls", []):
                        if tc["id"] == msg["tool_call_id"]:
                            fn_name = tc["function"]["name"]
            snippet = content[:300] if content else "(empty)"
            label = f"Tool({fn_name})" if fn_name else "Tool"
            summary_parts.append(f"{label}: {snippet}")

    summary_text = "\n".join(summary_parts)

    # If LLM client available, ask it to summarize; otherwise truncate
    if client and model:
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "Summarize this conversation concisely, preserving key decisions and results."},
                    {"role": "user", "content": summary_text},
                ],
                max_tokens=500,
                stream=False,
            )
            summary = resp.choices[0].message.content or ""
        except Exception:
            summary = summary_text[:1000] + "\n... (summary failed, truncated)"
    else:
        summary = summary_text[:1000] + "\n... (truncated, no LLM client for summary)"

    compacted = [
        *system_msgs,
        {"role": "user", "content": f"[Previous conversation summary]\n{summary}"},
        *recent,
    ]
    return compacted


def compact_pipeline(
    messages: list[dict],
    budget: int = DEFAULT_BUDGET,
    client=None,
    model: str = "",
) -> list[dict]:
    """Run 4-layer compact pipeline. Cheap first, expensive last. Stop when under budget."""
    # Layer 1: Snip (free)
    messages = snip_compact(messages)
    if estimate_tokens(messages) <= budget:
        return messages

    # Layer 2: Micro (near-free)
    messages = micro_compact(messages)
    if estimate_tokens(messages) <= budget:
        return messages

    # Layer 3: Budget (free truncation)
    messages = budget_compact(messages)
    if estimate_tokens(messages) <= budget:
        return messages

    # Layer 4: LLM summary (expensive, last resort)
    messages = compact_history(messages, keep_recent=4, client=client, model=model)
    return messages


def reactive_compact(
    messages: list[dict],
    client=None,
    model: str = "",
) -> list[dict]:
    """Emergency compact — more aggressive than pipeline. Triggered on prompt_too_long."""
    # Aggressive truncation first
    messages = budget_compact(messages, max_output=500)
    # Then summarize with fewer recent turns kept
    messages = compact_history(messages, keep_recent=3, client=client, model=model)
    return messages
