"""Tests for Layer 5: Multi-Agent (s15-s18)."""

import json
import time
from pathlib import Path

import pytest

from microagent.team import MessageBus, ProtocolState, _match_response
from microagent.autonomous import (
    scan_unclaimed_tasks, claim_task_for, complete_task_for,
    AutonomousAgent, build_auto_handlers,
    AUTO_START_SCHEMA, AUTO_STOP_SCHEMA, AUTO_STATUS_SCHEMA,
)
from microagent.worktree import (
    validate_worktree_name, create_worktree, remove_worktree,
    keep_worktree, list_worktrees, worktrees_dir,
    build_worktree_handlers,
    WT_CREATE_SCHEMA, WT_REMOVE_SCHEMA, WT_LIST_SCHEMA, WT_KEEP_SCHEMA,
)
from microagent.tasks import create_task, complete_task, load_task


# ── s15: MessageBus ──

class TestMessageBus:
    def test_send_and_receive(self, tmp_path):
        bus = MessageBus(tmp_path / "maildir")
        bus.send("alice", {"from": "bob", "content": "hello"})
        msgs = bus.receive("alice")
        assert len(msgs) == 1
        assert msgs[0]["content"] == "hello"

    def test_receive_clears_inbox(self, tmp_path):
        bus = MessageBus(tmp_path / "maildir")
        bus.send("alice", {"from": "bob", "content": "hello"})
        bus.receive("alice")
        msgs = bus.receive("alice")
        assert len(msgs) == 0

    def test_empty_inbox(self, tmp_path):
        bus = MessageBus(tmp_path / "maildir")
        assert bus.receive("alice") == []

    def test_multiple_messages(self, tmp_path):
        bus = MessageBus(tmp_path / "maildir")
        bus.send("alice", {"from": "bob", "content": "msg1"})
        bus.send("alice", {"from": "carol", "content": "msg2"})
        msgs = bus.receive("alice")
        assert len(msgs) == 2

    def test_list_inboxes(self, tmp_path):
        bus = MessageBus(tmp_path / "maildir")
        bus.send("alice", {"from": "bob", "content": "hi"})
        bus.send("carol", {"from": "bob", "content": "hi"})
        inboxes = bus.list_inboxes()
        assert "alice" in inboxes
        assert "carol" in inboxes


# ── s16: Protocols ──

class TestProtocols:
    def test_dispatch_request(self):
        proto = ProtocolState()
        msg = {"type": "request", "from": "alice", "request_type": "plan_request"}
        req_id = proto.dispatch(msg)
        assert req_id in proto.pending
        assert proto.pending[req_id]["request_type"] == "plan_request"

    def test_match_response(self):
        proto = ProtocolState()
        msg = {"type": "request", "from": "alice", "request_type": "plan_request"}
        req_id = proto.dispatch(msg)
        resp = {"type": "response", "from": "alice", "response_type": "plan_response"}
        result = proto.dispatch(resp)
        assert "Matched" in result
        assert req_id not in proto.pending

    def test_unmatched_response(self):
        proto = ProtocolState()
        resp = {"type": "response", "from": "unknown", "response_type": "plan_response"}
        result = proto.dispatch(resp)
        assert "Unmatched" in result

    def test_match_response_types(self):
        assert _match_response("shutdown_request", {"response_type": "shutdown_response"})
        assert _match_response("review_request", {"response_type": "review_response"})
        assert not _match_response("plan_request", {"response_type": "shutdown_response"})


# ── s17: Autonomous ──

class TestAutonomous:
    def test_scan_unclaimed(self, tmp_path):
        tid = create_task(tmp_path, "do something")
        task = scan_unclaimed_tasks(tmp_path)
        assert task is not None
        assert task.id == tid

    def test_scan_skips_claimed(self, tmp_path):
        tid = create_task(tmp_path, "do something")
        claim_task_for(tmp_path, tid, "worker1")
        assert scan_unclaimed_tasks(tmp_path) is None

    def test_scan_skips_completed(self, tmp_path):
        tid = create_task(tmp_path, "do something")
        claim_task_for(tmp_path, tid, "worker1")
        complete_task_for(tmp_path, tid, "worker1")
        assert scan_unclaimed_tasks(tmp_path) is None

    def test_claim_task(self, tmp_path):
        tid = create_task(tmp_path, "do something")
        result = claim_task_for(tmp_path, tid, "worker1")
        assert "Claimed" in result
        task = load_task(tmp_path, tid)
        assert task.owner == "worker1"
        assert task.status == "in_progress"

    def test_complete_task(self, tmp_path):
        tid = create_task(tmp_path, "do something")
        claim_task_for(tmp_path, tid, "worker1")
        result = complete_task_for(tmp_path, tid, "worker1")
        assert "Completed" in result
        task = load_task(tmp_path, tid)
        assert task.status == "completed"

    def test_autonomous_agent_lifecycle(self, tmp_path):
        results = []
        def execute_fn(task_id, subject):
            results.append((task_id, subject))

        agent = AutonomousAgent("worker1", tmp_path, execute_fn, poll_interval=0.1)
        assert agent.state == "IDLE"

        # Create a task and start agent
        tid = create_task(tmp_path, "auto task")
        agent.start()
        time.sleep(1)  # wait for agent to claim and complete
        agent.stop()

        assert len(results) == 1
        assert results[0][1] == "auto task"

    def test_auto_handlers(self, tmp_path):
        handlers = build_auto_handlers(tmp_path, lambda tid, subj: "done")
        assert "auto_start" in handlers
        assert "auto_stop" in handlers
        assert "auto_status" in handlers


# ── s18: Worktree ──

class TestWorktree:
    def test_validate_name(self):
        assert validate_worktree_name("my-task") is None
        assert validate_worktree_name("task_1") is None
        assert validate_worktree_name("bad name") is not None  # space
        assert validate_worktree_name("") is not None  # empty
        assert validate_worktree_name("a" * 65) is not None  # too long

    def test_create_and_list(self, tmp_path):
        # Need a git repo
        import subprocess
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, capture_output=True)
        (tmp_path / "README.md").write_text("hello")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        result = create_worktree(tmp_path, "my-task")
        assert "created" in result.lower()

        wts = list_worktrees(tmp_path)
        assert len(wts) == 1
        assert wts[0]["name"] == "my-task"

    def test_remove_worktree(self, tmp_path):
        import subprocess
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, capture_output=True)
        (tmp_path / "README.md").write_text("hello")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        create_worktree(tmp_path, "cleanup-test")
        result = remove_worktree(tmp_path, "cleanup-test", discard_changes=True)
        assert "removed" in result.lower()
        assert len(list_worktrees(tmp_path)) == 0

    def test_invalid_name_rejected(self, tmp_path):
        result = create_worktree(tmp_path, "bad name!")
        assert "Error" in result

    def test_worktree_handlers(self, tmp_path):
        handlers = build_worktree_handlers(tmp_path)
        assert "wt_create" in handlers
        assert "wt_remove" in handlers
        assert "wt_list" in handlers
        assert "wt_keep" in handlers

    def test_schemas_exist(self):
        assert WT_CREATE_SCHEMA["function"]["name"] == "wt_create"
        assert WT_REMOVE_SCHEMA["function"]["name"] == "wt_remove"
        assert WT_LIST_SCHEMA["function"]["name"] == "wt_list"
        assert WT_KEEP_SCHEMA["function"]["name"] == "wt_keep"
