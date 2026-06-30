"""Tests for P3-14 Cron scheduler and P3-15 Model fallback."""

import json
import time
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from microagent.cron import CronScheduler, _parse_interval, build_cron_handlers
from microagent.model_fallback import ModelFallback, build_model_handlers


# ─── P3-14 Cron tests ─────────────────────────────────────


class TestParseInterval:
    def test_seconds(self):
        assert _parse_interval("every 30s") == 30.0

    def test_minutes(self):
        assert _parse_interval("every 5m") == 300.0

    def test_hours(self):
        assert _parse_interval("every 2h") == 7200.0

    def test_bare_number(self):
        assert _parse_interval("every 60") == 60.0

    def test_invalid(self):
        assert _parse_interval("invalid") == 0

    def test_empty(self):
        assert _parse_interval("") == 0


class TestCronScheduler:
    def test_add_job(self, tmp_path):
        cron = CronScheduler(tmp_path)
        job = cron.add_job("every 5m", "Check builds")
        assert job["schedule"] == "every 5m"
        assert job["task"] == "Check builds"
        assert job["enabled"] is True
        assert job["id"].startswith("cron_")

    def test_add_job_custom_id(self, tmp_path):
        cron = CronScheduler(tmp_path)
        job = cron.add_job("every 1h", "Test", job_id="my_job")
        assert job["id"] == "my_job"

    def test_list_jobs(self, tmp_path):
        cron = CronScheduler(tmp_path)
        cron.add_job("every 5m", "Task A")
        cron.add_job("every 10m", "Task B")
        jobs = cron.list_jobs()
        assert len(jobs) == 2

    def test_remove_job(self, tmp_path):
        cron = CronScheduler(tmp_path)
        cron.add_job("every 5m", "Task A", job_id="j1")
        assert cron.remove_job("j1") is True
        assert cron.list_jobs() == []

    def test_remove_nonexistent(self, tmp_path):
        cron = CronScheduler(tmp_path)
        assert cron.remove_job("nope") is False

    def test_toggle_job(self, tmp_path):
        cron = CronScheduler(tmp_path)
        cron.add_job("every 5m", "Task A", job_id="j1")
        job = cron.toggle_job("j1", enabled=False)
        assert job["enabled"] is False
        # Toggle back
        job = cron.toggle_job("j1")
        assert job["enabled"] is True

    def test_toggle_nonexistent(self, tmp_path):
        cron = CronScheduler(tmp_path)
        assert cron.toggle_job("nope") is None

    def test_persistence(self, tmp_path):
        cron1 = CronScheduler(tmp_path)
        cron1.add_job("every 5m", "Persist test", job_id="p1")
        # New instance reads same file
        cron2 = CronScheduler(tmp_path)
        jobs = cron2.list_jobs()
        assert len(jobs) == 1
        assert jobs[0]["task"] == "Persist test"

    def test_cron_add_handler(self, tmp_path):
        cron = CronScheduler(tmp_path)
        handlers = build_cron_handlers(cron)
        result = handlers["cron_add"](schedule="every 10m", task="Deploy check")
        assert "cron_" in result
        assert "10m" in result

    def test_cron_list_handler(self, tmp_path):
        cron = CronScheduler(tmp_path)
        handlers = build_cron_handlers(cron)
        result = handlers["cron_list"]()
        assert "No cron jobs" in result

    def test_cron_remove_handler(self, tmp_path):
        cron = CronScheduler(tmp_path)
        handlers = build_cron_handlers(cron)
        handlers["cron_add"](schedule="every 5m", task="Test")
        jobs = cron.list_jobs()
        job_id = jobs[0]["id"]
        result = handlers["cron_remove"](job_id=job_id)
        assert "removed" in result

    def test_daemon_fires_callback(self, tmp_path):
        results = []
        cron = CronScheduler(tmp_path, on_task=lambda t: results.append(t))
        cron.add_job("every 1s", "Quick test", job_id="fast")
        cron.start()
        time.sleep(2.5)
        cron.stop()
        assert len(results) >= 1
        assert results[0] == "Quick test"

    def test_corrupted_config(self, tmp_path):
        config = tmp_path / ".microagent" / "cron.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("not json{{{")
        cron = CronScheduler(tmp_path)
        assert cron.list_jobs() == []


# ─── P3-15 Model fallback tests ───────────────────────────


class TestModelFallback:
    def test_set_group(self, tmp_path):
        fb = ModelFallback(tmp_path)
        result = fb.set_group("default", ["gpt-4o-mini", "gpt-3.5-turbo"])
        assert result["group"] == "default"
        assert result["models"] == ["gpt-4o-mini", "gpt-3.5-turbo"]

    def test_get_fallback_models(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("default", ["gpt-4o", "gpt-4o-mini", "gpt-3.5-turbo"])
        fb.set_active_group("default")
        fallbacks = fb.get_fallback_models("gpt-4o")
        assert fallbacks == ["gpt-4o-mini", "gpt-3.5-turbo"]

    def test_get_fallback_primary_not_in_group(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("default", ["gpt-4o-mini", "gpt-3.5-turbo"])
        fb.set_active_group("default")
        fallbacks = fb.get_fallback_models("claude-3-haiku")
        assert fallbacks == ["gpt-4o-mini", "gpt-3.5-turbo"]

    def test_no_fallback_configured(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fallbacks = fb.get_fallback_models("gpt-4o")
        assert fallbacks == []

    def test_set_active_group(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("premium", ["gpt-4o", "gpt-4o-mini"])
        assert fb.set_active_group("premium") is True
        assert fb.get_active_models() == ["gpt-4o", "gpt-4o-mini"]

    def test_set_active_group_nonexistent(self, tmp_path):
        fb = ModelFallback(tmp_path)
        assert fb.set_active_group("nope") is False

    def test_list_groups(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("default", ["gpt-4o-mini"])
        fb.set_group("premium", ["gpt-4o"])
        result = fb.list_groups()
        assert "default" in result["groups"]
        assert "premium" in result["groups"]

    def test_remove_group(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("staging", ["gpt-4o-mini"])
        assert fb.remove_group("staging") is True
        assert fb.remove_group("staging") is False

    def test_remove_active_group_resets(self, tmp_path):
        fb = ModelFallback(tmp_path)
        fb.set_group("temp", ["gpt-4o-mini"])
        fb.set_active_group("temp")
        fb.remove_group("temp")
        result = fb.list_groups()
        assert result["active_group"] == "default"

    def test_persistence(self, tmp_path):
        fb1 = ModelFallback(tmp_path)
        fb1.set_group("default", ["gpt-4o-mini", "gpt-3.5-turbo"])
        fb2 = ModelFallback(tmp_path)
        models = fb2.get_active_models()
        # default group not active by default, but group exists
        result = fb2.list_groups()
        assert "default" in result["groups"]

    def test_corrupted_config(self, tmp_path):
        config = tmp_path / ".microagent" / "models.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("bad json{{{")
        fb = ModelFallback(tmp_path)
        assert fb.list_groups()["groups"] == {}


class TestModelHandlers:
    def test_set_handler(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        result = handlers["model_group_set"](group_name="default", models=["a", "b"])
        assert "default" in result
        assert "a → b" in result

    def test_list_handler(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        result = handlers["model_group_list"]()
        assert "no groups" in result

    def test_switch_handler(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        handlers["model_group_set"](group_name="test", models=["a"])
        result = handlers["model_group_switch"](group_name="test")
        assert "Switched" in result

    def test_switch_nonexistent(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        result = handlers["model_group_switch"](group_name="nope")
        assert "Error" in result

    def test_remove_handler(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        handlers["model_group_set"](group_name="temp", models=["a"])
        result = handlers["model_group_remove"](group_name="temp")
        assert "removed" in result

    def test_remove_nonexistent(self, tmp_path):
        fb = ModelFallback(tmp_path)
        handlers = build_model_handlers(fb)
        result = handlers["model_group_remove"](group_name="nope")
        assert "Error" in result
