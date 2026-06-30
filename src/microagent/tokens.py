"""Token counting and cost tracking for LLM usage.

Tracks cumulative token usage across an agent session.
Cost estimates use public pricing (per 1M tokens).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


# Pricing per 1M tokens (USD) — common models
MODEL_PRICING: dict[str, dict[str, float]] = {
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4-turbo": {"input": 10.00, "output": 30.00},
    "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
    "claude-sonnet-4-20250514": {"input": 3.00, "output": 15.00},
    "claude-haiku-3-20250514": {"input": 0.80, "output": 4.00},
    "deepseek-chat": {"input": 0.27, "output": 1.10},
    "deepseek-reasoner": {"input": 0.55, "output": 2.19},
}

DEFAULT_PRICING = {"input": 1.00, "output": 4.00}  # fallback


@dataclass
class TokenTracker:
    """Accumulates token usage and estimates cost."""

    model: str = ""
    total_input: int = 0
    total_output: int = 0
    request_count: int = 0

    def update(self, input_tokens: int, output_tokens: int) -> None:
        self.total_input += input_tokens
        self.total_output += output_tokens
        self.request_count += 1

    @property
    def total_tokens(self) -> int:
        return self.total_input + self.total_output

    def _get_pricing(self) -> dict[str, float]:
        if self.model in MODEL_PRICING:
            return MODEL_PRICING[self.model]
        for key, pricing in MODEL_PRICING.items():
            if self.model.startswith(key):
                return pricing
        return DEFAULT_PRICING

    @property
    def cost_usd(self) -> float:
        pricing = self._get_pricing()
        return (self.total_input / 1_000_000 * pricing["input"]
                + self.total_output / 1_000_000 * pricing["output"])

    def summary(self) -> str:
        return (
            f"Tokens: {self.total_input:,} in + {self.total_output:,} out "
            f"= {self.total_tokens:,} total | "
            f"{self.request_count} requests | "
            f"${self.cost_usd:.4f}"
        )

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "total_input": self.total_input,
            "total_output": self.total_output,
            "request_count": self.request_count,
            "cost_usd": round(self.cost_usd, 6),
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def from_file(cls, path: Path) -> TokenTracker:
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                model=data.get("model", ""),
                total_input=data.get("total_input", 0),
                total_output=data.get("total_output", 0),
                request_count=data.get("request_count", 0),
            )
        except (json.JSONDecodeError, OSError):
            return cls()


# ── Tool schema ──

TOKEN_STATS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "token_stats",
        "description": "Show current token usage and cost estimate for this session.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def build_token_handlers(tracker: TokenTracker) -> dict:
    """Build token tracking tool handlers."""

    def _stats(**kwargs):
        return tracker.summary()

    return {"token_stats": _stats}
