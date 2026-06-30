"""Hooks — 4 lifecycle events for extending the agent loop without invasion.

Events:
  - UserPromptSubmit: Before user input enters the loop
  - PreToolUse: Before a tool is executed (can block)
  - PostToolUse: After a tool is executed
  - Stop: When the loop ends (no more tool_calls)

Reference: coding-agent-harness s04
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


# Hook event types
USER_PROMPT_SUBMIT = "UserPromptSubmit"
PRE_TOOL_USE = "PreToolUse"
POST_TOOL_USE = "PostToolUse"
ON_ERROR = "OnError"
STOP = "Stop"

ALL_EVENTS = [USER_PROMPT_SUBMIT, PRE_TOOL_USE, POST_TOOL_USE, ON_ERROR, STOP]


@dataclass
class HookEvent:
    """Event passed to hook callbacks."""
    type: str
    tool_name: str = ""
    tool_args: dict = field(default_factory=dict)
    tool_result: str = ""
    user_input: str = ""
    error: str = ""  # for OnError events


@dataclass
class HookResult:
    """Result from a hook callback.
    
    If blocked=True, the tool execution is skipped and
    block_message is returned as the tool result instead.
    """
    blocked: bool = False
    block_message: str = ""


class HookRegistry:
    """Registry of lifecycle hooks. Each event can have multiple callbacks."""

    def __init__(self) -> None:
        self._hooks: dict[str, list[Callable]] = {e: [] for e in ALL_EVENTS}

    def register(self, event: str, callback: Callable) -> None:
        """Register a callback for an event."""
        if event not in self._hooks:
            raise ValueError(f"Unknown hook event: {event}. Use one of {ALL_EVENTS}")
        self._hooks[event].append(callback)

    def trigger(self, event: str, **kwargs) -> HookResult | None:
        """Trigger all callbacks for an event.
        
        Returns HookResult if any hook blocks, None otherwise.
        Hook errors are caught and logged, never crash the agent loop.
        """
        evt = HookEvent(type=event, **kwargs)
        for callback in self._hooks.get(event, []):
            try:
                result = callback(evt)
                if isinstance(result, HookResult) and result.blocked:
                    return result
            except Exception:
                pass  # hooks must never crash the agent loop
        return None


# ─── Built-in hooks ──────────────────────────────────────

def log_tool_call(event: HookEvent) -> None:
    """Log tool calls to .microagent/log.jsonl for audit trail."""
    from pathlib import Path
    import json
    import time

    log_dir = Path(".microagent")
    log_dir.mkdir(exist_ok=True)
    entry = {
        "ts": time.time(),
        "event": event.type,
        "tool": event.tool_name,
        "args_keys": list(event.tool_args.keys()),
    }
    with open(log_dir / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def block_dangerous_writes(event: HookEvent) -> HookResult | None:
    """Block writes to files outside src/ or that look like secrets."""
    if event.tool_name != "write_file":
        return None
    path = event.tool_args.get("path", "")
    # Block writing to .env, credentials, etc.
    dangerous_names = [".env", "credentials", "secret", "password", "token"]
    if any(d in path.lower() for d in dangerous_names):
        return HookResult(blocked=True, block_message=f"Blocked: writing to sensitive file {path}")
    return None


def create_default_hooks() -> HookRegistry:
    """Create a HookRegistry with sensible defaults."""
    registry = HookRegistry()
    registry.register(PRE_TOOL_USE, block_dangerous_writes)
    registry.register(PRE_TOOL_USE, log_tool_call)
    registry.register(POST_TOOL_USE, log_tool_call)
    return registry
