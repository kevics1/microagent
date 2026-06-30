"""Tests for session persistence (P0-3)."""

import json
import time
from pathlib import Path

import pytest

from microagent.session import (
    SESSION_SAVE_SCHEMA, SESSION_LIST_SCHEMA,
    build_session_handlers, generate_session_id,
    save_session, load_session, list_sessions, sessions_dir,
)


@pytest.fixture
def tmp_workdir(tmp_path):
    return tmp_path


class TestSessionStorage:
    def test_sessions_dir_created(self, tmp_workdir):
        d = sessions_dir(tmp_workdir)
        assert d.exists()
        assert d.name == "sessions"

    def test_save_and_load(self, tmp_workdir):
        sid = "sess_123"
        msgs = [
            {"role": "system", "content": "You are helpful"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"},
        ]
        path = save_session(tmp_workdir, sid, msgs)
        assert Path(path).exists()

        loaded = load_session(tmp_workdir, sid)
        assert loaded == msgs

    def test_load_nonexistent(self, tmp_workdir):
        assert load_session(tmp_workdir, "no_such") is None

    def test_load_empty_file(self, tmp_workdir):
        d = sessions_dir(tmp_workdir)
        (d / "sess_empty.jsonl").write_text("")
        assert load_session(tmp_workdir, "sess_empty") is None

    def test_load_corrupt_line(self, tmp_workdir):
        d = sessions_dir(tmp_workdir)
        (d / "sess_bad.jsonl").write_text('{"role":"user","content":"ok"}\nBROKEN\n{"role":"assistant","content":"hi"}\n')
        loaded = load_session(tmp_workdir, "sess_bad")
        assert len(loaded) == 2  # corrupt line skipped

    def test_list_sessions(self, tmp_workdir):
        save_session(tmp_workdir, "sess_a", [{"role": "user", "content": "task A"}])
        time.sleep(0.05)
        save_session(tmp_workdir, "sess_b", [{"role": "user", "content": "task B is longer"}])

        sessions = list_sessions(tmp_workdir)
        assert len(sessions) == 2
        # Most recent first
        assert sessions[0]["id"] == "sess_b"
        assert sessions[0]["messages"] == 1
        assert "task B" in sessions[0]["preview"]

    def test_list_empty(self, tmp_workdir):
        assert list_sessions(tmp_workdir) == []

    def test_generate_session_id(self):
        sid = generate_session_id()
        assert sid.startswith("sess_")
        # Timestamp should be recent
        ts = int(sid.split("_")[1])
        assert abs(ts - int(time.time())) < 2


class TestSessionHandlers:
    def test_save_handler(self, tmp_workdir):
        msgs = [{"role": "user", "content": "hello"}]
        handlers = build_session_handlers(tmp_workdir, msgs, "sess_test")
        result = handlers["session_save"]()
        assert "sess_test" in result
        assert "1 messages" in result

        # Verify file exists
        loaded = load_session(tmp_workdir, "sess_test")
        assert loaded == msgs

    def test_list_handler_empty(self, tmp_workdir):
        msgs = []
        handlers = build_session_handlers(tmp_workdir, msgs, "sess_test")
        result = handlers["session_list"]()
        assert "No saved sessions" in result

    def test_list_handler_with_data(self, tmp_workdir):
        save_session(tmp_workdir, "sess_old", [{"role": "user", "content": "old task"}])
        msgs = []
        handlers = build_session_handlers(tmp_workdir, msgs, "sess_test")
        result = handlers["session_list"]()
        assert "sess_old" in result

    def test_save_handler_updates_live_messages(self, tmp_workdir):
        """Handlers reference the same list object — new messages get saved too."""
        msgs = [{"role": "user", "content": "first"}]
        handlers = build_session_handlers(tmp_workdir, msgs, "sess_live")
        msgs.append({"role": "assistant", "content": "reply"})
        result = handlers["session_save"]()
        assert "2 messages" in result

        loaded = load_session(tmp_workdir, "sess_live")
        assert len(loaded) == 2


class TestSessionSchemas:
    def test_save_schema_valid(self):
        s = SESSION_SAVE_SCHEMA
        assert s["type"] == "function"
        assert s["function"]["name"] == "session_save"

    def test_list_schema_valid(self):
        s = SESSION_LIST_SCHEMA
        assert s["type"] == "function"
        assert s["function"]["name"] == "session_list"
