"""P3-15: Multi-model fallback — automatic model switching on failure.

When the primary model returns 429 (rate limit) or 5xx errors,
automatically retry with the next model in the configured group.

Config stored in .microagent/models.json:
{
  "groups": {
    "default": ["gpt-4o-mini", "gpt-3.5-turbo"],
    "premium": ["gpt-4o", "gpt-4o-mini"]
  },
  "active_group": "default"
}
"""

import json
import time
from pathlib import Path

from openai import APIStatusError, APITimeoutError, APIConnectionError


class ModelFallback:
    """Multi-model fallback manager."""

    def __init__(self, workdir: Path):
        self._config_path = workdir / ".microagent" / "models.json"
        self._config = self._load_config()

    def _load_config(self) -> dict:
        if not self._config_path.exists():
            return {"groups": {}, "active_group": "default"}
        try:
            return json.loads(self._config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"groups": {}, "active_group": "default"}

    def _save_config(self) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(json.dumps(self._config, indent=2), encoding="utf-8")

    # ── Config management ──────────────────────────────────

    def set_group(self, group_name: str, models: list[str]) -> dict:
        """Create or update a model group. Returns the group config."""
        self._config.setdefault("groups", {})[group_name] = models
        self._save_config()
        return {"group": group_name, "models": models}

    def set_active_group(self, group_name: str) -> bool:
        """Set the active model group. Returns False if group doesn't exist."""
        if group_name not in self._config.get("groups", {}):
            return False
        self._config["active_group"] = group_name
        self._save_config()
        return True

    def get_active_models(self) -> list[str]:
        """Get the model list for the active group."""
        group = self._config.get("active_group", "default")
        return self._config.get("groups", {}).get(group, [])

    def get_fallback_models(self, primary: str) -> list[str]:
        """Get fallback model list, excluding the primary."""
        models = self.get_active_models()
        if not models:
            # No group configured — use primary with no fallback
            return []
        # If primary is in the group, return models after it
        if primary in models:
            idx = models.index(primary)
            return models[idx + 1:]
        # Primary not in group — return whole group as fallback
        return list(models)

    def list_groups(self) -> dict:
        """List all model groups and active group."""
        return {
            "active_group": self._config.get("active_group", "default"),
            "groups": self._config.get("groups", {}),
        }

    def remove_group(self, group_name: str) -> bool:
        """Remove a model group. Returns True if found."""
        groups = self._config.get("groups", {})
        if group_name not in groups:
            return False
        del groups[group_name]
        if self._config.get("active_group") == group_name:
            self._config["active_group"] = "default"
        self._save_config()
        return True

    # ── Fallback execution ─────────────────────────────────

    def call_with_fallback(self, client, models: list[str], **call_kwargs) -> object:
        """Call LLM with automatic fallback on retriable errors.

        Args:
            client: OpenAI client instance
            models: Ordered list of models to try (primary first)
            **call_kwargs: Arguments passed to client.chat.completions.create()

        Returns:
            The stream/response object from the first successful call.

        Raises:
            The last error if all models fail.
        """
        last_error: Exception | None = None
        if not models:
            raise ValueError("No models provided for fallback")
        for model in models:
            try:
                call_kwargs["model"] = model
                return client.chat.completions.create(**call_kwargs)
            except (APIStatusError, APITimeoutError, APIConnectionError) as e:
                last_error = e
                # Only retry on retriable errors
                if isinstance(e, APIStatusError):
                    if e.status_code == 429 or e.status_code >= 500:
                        time.sleep(1)  # brief backoff
                        continue
                    # 4xx (not 429) — don't retry, model won't help
                    raise
                # Timeout/connection — try next model
                continue
        # All models exhausted
        if last_error is None:
            raise RuntimeError("All models failed with no error captured")
        raise last_error  # ponytail: could add retry-with-backoff here


# ── Tool schemas ──────────────────────────────────────────

MODEL_GROUP_SET_SCHEMA = {
    "type": "function",
    "function": {
        "name": "model_group_set",
        "description": "Create or update a model fallback group. Models are tried in order.",
        "parameters": {
            "type": "object",
            "properties": {
                "group_name": {"type": "string", "description": "Group name (e.g. 'default', 'premium')"},
                "models": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered list of model IDs (primary first)",
                },
            },
            "required": ["group_name", "models"],
        },
    },
}

MODEL_GROUP_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "model_group_list",
        "description": "List all model groups and the active group.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}

MODEL_GROUP_SWITCH_SCHEMA = {
    "type": "function",
    "function": {
        "name": "model_group_switch",
        "description": "Switch the active model group.",
        "parameters": {
            "type": "object",
            "properties": {
                "group_name": {"type": "string", "description": "Group name to activate"},
            },
            "required": ["group_name"],
        },
    },
}

MODEL_GROUP_REMOVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "model_group_remove",
        "description": "Remove a model group.",
        "parameters": {
            "type": "object",
            "properties": {
                "group_name": {"type": "string", "description": "Group name to remove"},
            },
            "required": ["group_name"],
        },
    },
}


def build_model_handlers(fallback: ModelFallback) -> dict[str, callable]:
    """Build model group tool handlers."""
    return {
        "model_group_set": lambda group_name, models, **kw: _fmt_set(fallback.set_group(group_name, models)),
        "model_group_list": lambda **kw: _fmt_list(fallback.list_groups()),
        "model_group_switch": lambda group_name, **kw: _fmt_switch(fallback, group_name),
        "model_group_remove": lambda group_name, **kw: _fmt_remove(fallback.remove_group(group_name), group_name),
    }


def _fmt_set(result: dict) -> str:
    return f"Model group '{result['group']}' set: {' → '.join(result['models'])}"


def _fmt_list(result: dict) -> str:
    lines = [f"Active group: {result['active_group']}"]
    for name, models in result.get("groups", {}).items():
        marker = " ← active" if name == result["active_group"] else ""
        lines.append(f"  {name}: {' → '.join(models)}{marker}")
    if not result.get("groups"):
        lines.append("  (no groups configured)")
    return "\n".join(lines)


def _fmt_switch(fallback: ModelFallback, group_name: str) -> str:
    if fallback.set_active_group(group_name):
        return f"Switched to model group: {group_name}"
    return f"Error: Model group not found: {group_name}"


def _fmt_remove(removed: bool, group_name: str) -> str:
    if removed:
        return f"Model group removed: {group_name}"
    return f"Error: Model group not found: {group_name}"
