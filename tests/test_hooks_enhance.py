"""Tests for hook callback enhancements (P2-13)."""

import pytest

from microagent.hooks import (
    HookRegistry, HookEvent, HookResult,
    PRE_TOOL_USE, POST_TOOL_USE, ON_ERROR, STOP, USER_PROMPT_SUBMIT,
    ALL_EVENTS, create_default_hooks,
)


class TestOnErrorEvent:
    def test_on_error_in_all_events(self):
        assert ON_ERROR in ALL_EVENTS

    def test_register_on_error(self):
        registry = HookRegistry()
        errors = []
        registry.register(ON_ERROR, lambda e: errors.append(e.error))
        registry.trigger(ON_ERROR, error="test error")
        assert errors == ["test error"]


class TestHookEventErrorField:
    def test_hook_event_has_error(self):
        evt = HookEvent(type=ON_ERROR, error="something broke")
        assert evt.error == "something broke"

    def test_hook_event_default_error_empty(self):
        evt = HookEvent(type=PRE_TOOL_USE)
        assert evt.error == ""


class TestHookErrorProtection:
    def test_failing_hook_doesnt_crash(self):
        """A hook that raises should not crash the trigger."""
        registry = HookRegistry()

        def bad_hook(event):
            raise RuntimeError("hook crashed")

        registry.register(PRE_TOOL_USE, bad_hook)
        # Should not raise
        result = registry.trigger(PRE_TOOL_USE, tool_name="read_file")
        assert result is None  # no block result

    def test_good_hook_still_works_after_bad_hook(self):
        registry = HookRegistry()
        calls = []

        def bad_hook(event):
            raise RuntimeError("crash")

        def good_hook(event):
            calls.append(event.tool_name)

        registry.register(PRE_TOOL_USE, bad_hook)
        registry.register(PRE_TOOL_USE, good_hook)
        registry.trigger(PRE_TOOL_USE, tool_name="read_file")
        assert calls == ["read_file"]

    def test_blocking_hook_after_bad_hook(self):
        registry = HookRegistry()

        def bad_hook(event):
            raise RuntimeError("crash")

        def blocking_hook(event):
            return HookResult(blocked=True, block_message="nope")

        registry.register(PRE_TOOL_USE, bad_hook)
        registry.register(PRE_TOOL_USE, blocking_hook)
        result = registry.trigger(PRE_TOOL_USE, tool_name="write_file")
        assert result is not None
        assert result.blocked


class TestPostToolUseWithArgs:
    def test_post_tool_use_receives_args(self):
        registry = HookRegistry()
        captured = []
        registry.register(POST_TOOL_USE, lambda e: captured.append(e.tool_args))
        registry.trigger(POST_TOOL_USE, tool_name="read_file", tool_args={"path": "test.py"}, tool_result="content")
        assert captured == [{"path": "test.py"}]

    def test_post_tool_use_receives_result(self):
        registry = HookRegistry()
        captured = []
        registry.register(POST_TOOL_USE, lambda e: captured.append(e.tool_result))
        registry.trigger(POST_TOOL_USE, tool_name="read_file", tool_args={}, tool_result="file content here")
        assert captured == ["file content here"]


class TestCreateDefaultHooks:
    def test_default_hooks_created(self):
        registry = create_default_hooks()
        assert isinstance(registry, HookRegistry)

    def test_default_hooks_include_on_error(self):
        """OnError should be registerable on default hooks."""
        registry = create_default_hooks()
        called = []
        registry.register(ON_ERROR, lambda e: called.append(e.error))
        registry.trigger(ON_ERROR, error="test")
        assert called == ["test"]
