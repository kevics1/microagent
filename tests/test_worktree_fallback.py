"""Tests for worktree change detection fallback (P1-9)."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from microagent.worktree import (
    create_worktree, remove_worktree, list_worktrees,
    _count_worktree_changes, _run_git,
)


@pytest.fixture
def git_repo(tmp_path):
    """Create a minimal git repo for worktree testing."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, capture_output=True, check=True)
    (tmp_path / "README.md").write_text("# test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True, check=True)
    return tmp_path


class TestCountWorktreeChanges:
    def test_no_changes(self, git_repo):
        files, commits = _count_worktree_changes(git_repo)
        assert files == 0

    def test_uncommitted_files(self, git_repo):
        (git_repo / "new_file.txt").write_text("hello")
        files, commits = _count_worktree_changes(git_repo)
        assert files >= 1

    def test_no_upstream_fallback(self, git_repo):
        """No remote/upstream — fallback should still work without crash."""
        # Make a commit
        (git_repo / "another.txt").write_text("world")
        subprocess.run(["git", "add", "."], cwd=git_repo, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "second"], cwd=git_repo, capture_output=True, check=True)
        # No upstream configured — should not crash
        files, commits = _count_worktree_changes(git_repo)
        assert isinstance(files, int)
        assert isinstance(commits, int)

    def test_git_log_upstream_fails_gracefully(self, git_repo):
        """git log @{u}..HEAD fails when no upstream — should fallback."""
        # Patch _run_git to simulate @{u} failure
        original_run = _run_git
        call_count = {"n": 0}

        def mock_run(args, cwd="."):
            call_count["n"] += 1
            if "log" in args and "@{u}" in args:
                return False, "no upstream configured"
            return original_run(args, cwd)

        with patch("microagent.worktree._run_git", side_effect=mock_run):
            files, commits = _count_worktree_changes(git_repo)
            assert isinstance(files, int)
            assert isinstance(commits, int)


class TestCreateWorktreeNonGit:
    def test_create_in_non_git_dir(self, tmp_path):
        """Creating worktree in non-git dir gives clear error."""
        result = create_worktree(tmp_path, "test-wt")
        assert "not a git repository" in result.lower() or "Error" in result

    def test_create_in_git_dir(self, git_repo):
        """Creating worktree in git repo works."""
        result = create_worktree(git_repo, "test-wt")
        assert "Error" not in result or "already exists" in result
        # Cleanup
        remove_worktree(git_repo, "test-wt", discard_changes=True)


class TestListWorktreesFallback:
    def test_list_no_worktrees(self, git_repo):
        wts = list_worktrees(git_repo)
        assert wts == []

    def test_list_with_worktree(self, git_repo):
        result = create_worktree(git_repo, "test-wt")
        assert "Error" not in result
        wts = list_worktrees(git_repo)
        assert len(wts) >= 1
        assert wts[0]["name"] == "test-wt"
        # Cleanup
        remove_worktree(git_repo, "test-wt", discard_changes=True)


class TestRunGit:
    def test_invalid_command(self):
        ok, out = _run_git(["nonexistent-arg-xyz"], cwd=".")
        assert not ok

    def test_git_not_found(self):
        with patch("subprocess.run", side_effect=FileNotFoundError("no git")):
            ok, out = _run_git(["status"], cwd=".")
            assert not ok
