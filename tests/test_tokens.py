"""Tests for token counting and cost tracking (P1-5)."""

import json
from pathlib import Path

import pytest

from microagent.tokens import (
    TokenTracker, TOKEN_STATS_SCHEMA, build_token_handlers,
    MODEL_PRICING, DEFAULT_PRICING,
)


class TestTokenTracker:
    def test_update(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(100, 50)
        assert t.total_input == 100
        assert t.total_output == 50
        assert t.total_tokens == 150
        assert t.request_count == 1

    def test_multiple_updates(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(100, 50)
        t.update(200, 100)
        assert t.total_input == 300
        assert t.total_output == 150
        assert t.total_tokens == 450
        assert t.request_count == 2

    def test_cost_gpt4o_mini(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(1_000_000, 1_000_000)
        # 0.15 per 1M input + 0.60 per 1M output
        assert abs(t.cost_usd - 0.75) < 0.001

    def test_cost_gpt4o(self):
        t = TokenTracker(model="gpt-4o")
        t.update(1_000_000, 1_000_000)
        # 2.50 + 10.00
        assert abs(t.cost_usd - 12.50) < 0.001

    def test_cost_prefix_match(self):
        t = TokenTracker(model="gpt-4o-2024-05-13")
        t.update(1_000_000, 0)
        # Should match gpt-4o prefix
        assert abs(t.cost_usd - 2.50) < 0.001

    def test_cost_unknown_model(self):
        t = TokenTracker(model="some-future-model")
        t.update(1_000_000, 1_000_000)
        # DEFAULT_PRICING: 1.00 + 4.00
        assert abs(t.cost_usd - 5.00) < 0.001

    def test_summary(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(1000, 500)
        s = t.summary()
        assert "1,000" in s
        assert "500" in s
        assert "$0.00" in s
        assert "1 requests" in s

    def test_to_dict_roundtrip(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(100, 200)
        d = t.to_dict()
        assert d["model"] == "gpt-4o-mini"
        assert d["total_input"] == 100
        assert d["total_output"] == 200
        assert d["request_count"] == 1

    def test_save_and_load(self, tmp_path):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(100, 200)
        path = tmp_path / "tokens.json"
        t.save(path)

        loaded = TokenTracker.from_file(path)
        assert loaded.model == "gpt-4o-mini"
        assert loaded.total_input == 100
        assert loaded.total_output == 200

    def test_load_nonexistent(self, tmp_path):
        t = TokenTracker.from_file(tmp_path / "nope.json")
        assert t.total_input == 0
        assert t.model == ""

    def test_load_corrupt(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text("NOT JSON")
        t = TokenTracker.from_file(path)
        assert t.total_input == 0


class TestTokenHandlers:
    def test_stats_handler(self):
        t = TokenTracker(model="gpt-4o-mini")
        t.update(500, 100)
        handlers = build_token_handlers(t)
        result = handlers["token_stats"]()
        assert "500" in result
        assert "100" in result

    def test_schema_valid(self):
        s = TOKEN_STATS_SCHEMA
        assert s["function"]["name"] == "token_stats"
