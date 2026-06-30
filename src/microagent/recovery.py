"""Error Recovery — 3 paths for LLM call failures.

1. max_tokens reached → double max_tokens, up to limit
2. prompt_too_long → reactive compact, then retry
3. 429/529 rate limit → exponential backoff + optional fallback model

Reference: coding-agent-harness s11
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from openai import APITimeoutError, APIConnectionError, BadRequestError, RateLimitError, InternalServerError


@dataclass
class RecoveryState:
    """Mutable state for retry logic."""
    retries: int = 0
    max_tokens: int = 4096
    model: str = ""
    fallback_model: str = ""
    max_retries: int = 5
    max_tokens_limit: int = 16384


def retry_delay(retries: int) -> float:
    """Exponential backoff: 2^n seconds, capped at 60s."""
    return min(2 ** retries, 60)


MAX_RECOVERY_DEPTH = 10  # prevent infinite recursion

def call_llm_with_recovery(
    client,
    model: str,
    messages: list[dict],
    tools: list,
    stream: bool = True,
    state: RecoveryState | None = None,
    compact_fn: Callable | None = None,
    ui=None,
    _depth: int = 0,
) -> object:
    """Call LLM with automatic error recovery.

    Args:
        client: OpenAI client
        model: Primary model name
        messages: Chat messages
        tools: Tool schemas
        stream: Enable streaming
        state: Mutable recovery state (preserved across retries)
        compact_fn: Reactive compact function for prompt_too_long
        ui: UI object for error messages
        _depth: Internal recursion guard

    Returns:
        LLM response (stream or non-stream)
    """
    if _depth > MAX_RECOVERY_DEPTH:
        if ui:
            ui.error(f"Recovery depth limit ({MAX_RECOVERY_DEPTH}) reached")
        raise RuntimeError(f"Recovery depth limit ({MAX_RECOVERY_DEPTH}) reached")

    if state is None:
        state = RecoveryState()
    if not state.model:
        state.model = model

    try:
        response = client.chat.completions.create(
            model=state.model,
            messages=messages,
            tools=tools,
            max_tokens=state.max_tokens,
            stream=stream,
            stream_options={"include_usage": True} if stream else None,
        )
        # Success — reset retry count
        state.retries = 0
        return response

    except BadRequestError as e:
        error_body = str(e)

        # Path 1: max_tokens reached
        if "max_tokens" in error_body.lower() or "context_length" in error_body.lower():
            if state.max_tokens < state.max_tokens_limit:
                state.max_tokens *= 2
                if ui:
                    ui.error(f"max_tokens reached, upgrading to {state.max_tokens}")
                return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)

            # Already at max — ask model to continue
            messages.append({"role": "user", "content": "Continue your response."})
            if ui:
                ui.error("max_tokens at limit, requesting continuation")
            return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)

        # Path 2: prompt too long → reactive compact
        if "too many tokens" in error_body.lower() or "prompt is too long" in error_body.lower():
            if compact_fn:
                if ui:
                    ui.error("Prompt too long, running reactive compact")
                compacted = compact_fn(messages)
                messages.clear()
                messages.extend(compacted)
                return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)
            # No compact function — can't recover
            if ui:
                ui.error("Prompt too long and no compact function available")
            raise

        # Unknown BadRequestError — re-raise
        raise

    except (RateLimitError, APITimeoutError) as e:
        # Path 3: Rate limit / timeout → exponential backoff
        state.retries += 1

        if state.retries > state.max_retries:
            # Try fallback model if available
            if state.fallback_model and state.model != state.fallback_model:
                if ui:
                    ui.error(f"Rate limit exhausted, switching to fallback model: {state.fallback_model}")
                state.model = state.fallback_model
                state.retries = 0
                return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)
            # No fallback — give up
            if ui:
                ui.error(f"Rate limit exhausted after {state.retries} retries")
            raise

        delay = retry_delay(state.retries)
        if ui:
            ui.error(f"Rate limit/timeout, retry {state.retries}/{state.max_retries} in {delay:.0f}s")
        time.sleep(delay)
        return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)

    except (InternalServerError, APIConnectionError) as e:
        # Path 4: Server error / connection issue → short backoff + retry
        state.retries += 1
        if state.retries > state.max_retries:
            if ui:
                ui.error(f"Server/connection error after {state.retries} retries: {type(e).__name__}")
            raise

        delay = min(2 ** state.retries, 30)
        if ui:
            ui.error(f"{type(e).__name__}, retry {state.retries}/{state.max_retries} in {delay:.0f}s")
        time.sleep(delay)
        return call_llm_with_recovery(client, model, messages, tools, stream, state, compact_fn, ui, _depth + 1)

    except Exception:
        # Unexpected error — re-raise immediately
        raise
