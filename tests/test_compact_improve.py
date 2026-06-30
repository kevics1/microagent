"""Tests for compact strategy improvements (P2-10)."""

import pytest

from microagent.compact import (
    estimate_tokens, snip_compact, micro_compact,
    budget_compact, compact_history, compact_pipeline,
    _smart_truncate, DEFAULT_BUDGET, MAX_OUTPUT_COMPACT,
)


class TestEstimateTokens:
    def test_counts_content(self):
        msgs = [{"role": "user", "content": "hello world"}]
        assert estimate_tokens(msgs) > 0

    def test_counts_tool_calls(self):
        msgs = [{"role": "assistant", "content": None, "tool_calls": [
            {"id": "tc1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "test.py"}'}}
        ]}]
        tokens = estimate_tokens(msgs)
        assert tokens > 4  # 4 overhead + some argument tokens

    def test_overhead_per_message(self):
        msgs = [{"role": "user", "content": ""}, {"role": "assistant", "content": ""}]
        tokens = estimate_tokens(msgs)
        assert tokens >= 8  # 4 overhead * 2 messages

    def test_empty_messages(self):
        assert estimate_tokens([]) == 0


class TestSmartTruncate:
    def test_short_content_unchanged(self):
        content = "short"
        assert _smart_truncate(content, 100) == content

    def test_json_preserves_brackets(self):
        content = '{"items": [' + ', '.join([f'{{"id": {i}}}' for i in range(100)]) + ']}'
        result = _smart_truncate(content, 200)
        assert result.strip().startswith("{")
        assert result.strip().endswith("}")
        assert "truncated" in result

    def test_array_preserves_brackets(self):
        content = '[' + ', '.join(str(i) for i in range(500)) + ']'
        result = _smart_truncate(content, 200)
        assert result.strip().startswith("[")
        assert result.strip().endswith("]")

    def test_plain_text_head_only(self):
        content = "x" * 5000
        result = _smart_truncate(content, 500)
        assert result.startswith("x")
        assert "truncated" in result
        assert len(result) < 1000

    def test_truncation_size_reasonable(self):
        content = "a" * 10000
        result = _smart_truncate(content, 2000)
        assert len(result) < 3000  # head + ellipsis, not original size


class TestBudgetCompact:
    def test_truncates_large_tool_output(self):
        msgs = [{"role": "tool", "content": "x" * 5000, "tool_call_id": "tc1"}]
        result = budget_compact(msgs, max_output=500)
        assert len(result[0]["content"]) < 1000
        assert "truncated" in result[0]["content"]

    def test_preserves_small_output(self):
        msgs = [{"role": "tool", "content": "short", "tool_call_id": "tc1"}]
        result = budget_compact(msgs, max_output=500)
        assert result[0]["content"] == "short"

    def test_preserves_non_tool_messages(self):
        msgs = [{"role": "user", "content": "x" * 5000}]
        result = budget_compact(msgs, max_output=500)
        assert len(result[0]["content"]) == 5000  # not truncated


class TestSnipCompact:
    def test_deduplicates_tool_output(self):
        msgs = [
            {"role": "tool", "content": "same output here", "tool_call_id": "tc1"},
            {"role": "tool", "content": "same output here", "tool_call_id": "tc2"},
        ]
        result = snip_compact(msgs)
        assert "duplicate" in result[1]["content"].lower() or "snipped" in result[1]["content"].lower()

    def test_strips_excessive_newlines(self):
        msgs = [{"role": "user", "content": "hello\n\n\n\n\nworld"}]
        result = snip_compact(msgs)
        assert "\n\n\n" not in result[0]["content"]


class TestMicroCompact:
    def test_collapses_long_listings(self):
        lines = ["[DIR] item" + str(i) for i in range(30)]
        content = "\n".join(lines)
        msgs = [{"role": "tool", "content": content, "tool_call_id": "tc1"}]
        result = micro_compact(msgs)
        assert "snipped" in result[0]["content"]

    def test_preserves_short_content(self):
        msgs = [{"role": "user", "content": "short message"}]
        result = micro_compact(msgs)
        assert result[0]["content"] == "short message"


class TestCompactPipeline:
    def test_pipeline_under_budget(self):
        msgs = [{"role": "user", "content": "hello"}]
        result = compact_pipeline(msgs, budget=10000)
        assert result == msgs

    def test_pipeline_applies_layers(self):
        # Create messages that exceed budget
        msgs = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "x" * 50000},
            {"role": "assistant", "content": "ok"},
        ]
        result = compact_pipeline(msgs, budget=1000)
        assert estimate_tokens(result) < 50000  # should be compressed
