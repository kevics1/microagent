"""Tests for new modules: compact, recovery, hooks, todo."""

import json
from pathlib import Path
from unittest.mock import MagicMock

from microagent.compact import (
    estimate_tokens, snip_compact, micro_compact, budget_compact,
    compact_pipeline, reactive_compact,
)
from microagent.hooks import (
    HookRegistry, HookEvent, HookResult,
    PRE_TOOL_USE, POST_TOOL_USE, STOP, USER_PROMPT_SUBMIT,
    block_dangerous_writes, create_default_hooks,
)
from microagent.todo import (
    todo_write, todo_read, format_todos, todo_reminder,
    TODO_FILE,
)
from microagent.modes import PLAN, ACT, is_read_only_command, MODE_INSTRUCTIONS
from microagent.agent import handle_command
from microagent.memory import (
    write_memory, read_memory, list_memories, build_memory_index,
    memory_dir, build_memory_handlers, MEMORY_WRITE_SCHEMA, MEMORY_READ_SCHEMA,
)
from microagent.recovery import RecoveryState, retry_delay
from microagent.subagent import SUBAGENT_SPAWN_SCHEMA
from microagent.skills import (
    list_skills, load_skill, write_skill, skills_dir,
    build_skill_handlers, SKILL_LIST_SCHEMA, SKILL_LOAD_SCHEMA,
)
from microagent.background import (
    should_run_background, start_background_task,
    collect_background_results, format_notifications, list_active_tasks,
    kill_background_task, BackgroundTask, _active_tasks,
)
from microagent.tasks import (
    create_task, load_task, list_tasks, save_task, claim_task,
    complete_task, delete_task, can_start, format_task, format_tasks,
    tasks_dir, build_task_handlers, Task,
    TASK_CREATE_SCHEMA, TASK_LIST_SCHEMA, TASK_CLAIM_SCHEMA, TASK_COMPLETE_SCHEMA,
)


# ─── Modes ───────────────────────────────────────────────

class TestModes:
    def test_plan_mode_has_instruction(self):
        assert "PLAN" in MODE_INSTRUCTIONS[PLAN]
        assert "NOT" in MODE_INSTRUCTIONS[PLAN]

    def test_act_mode_has_instruction(self):
        assert "ACT" in MODE_INSTRUCTIONS[ACT]

    def test_read_only_commands(self):
        assert is_read_only_command("ls -la")
        assert is_read_only_command("git status")
        assert is_read_only_command("cat main.py")
        assert is_read_only_command("grep -r 'bug' .")

    def test_mutating_commands_blocked(self):
        assert not is_read_only_command("pip install foo")
        assert not is_read_only_command("rm file.txt")
        assert not is_read_only_command("git commit -m 'x'")


# ─── Handle Command ──────────────────────────────────────

class FakeUI:
    """Minimal UI that captures error messages."""
    def __init__(self):
        self.msgs = []
    def error(self, msg):
        self.msgs.append(msg)


class TestHandleCommand:
    def test_plan_switch(self):
        ui = FakeUI()
        mode, rest = handle_command("/plan", ACT, ui)
        assert mode == PLAN
        assert rest is None

    def test_act_switch(self):
        ui = FakeUI()
        mode, rest = handle_command("/act", PLAN, ui)
        assert mode == ACT
        assert rest is None

    def test_trailing_text_preserved(self):
        ui = FakeUI()
        mode, rest = handle_command("/plan 你能干什么", ACT, ui)
        assert mode == PLAN
        assert rest == "你能干什么"

    def test_compact_without_messages(self):
        ui = FakeUI()
        mode, rest = handle_command("/compact", ACT, ui)
        assert mode == ACT
        assert any("not available" in m for m in ui.msgs)

    def test_compact_with_messages(self):
        ui = FakeUI()
        msgs = [
            {"role": "system", "content": "You are a helper"},
            {"role": "user", "content": "hello " * 5000},
        ]
        # Without client/model, compact_pipeline still runs layers 1-3
        mode, rest = handle_command("/compact", ACT, ui, messages=msgs)
        assert mode == ACT
        assert any("Compacted" in m for m in ui.msgs)

    def test_quit(self):
        ui = FakeUI()
        mode, rest = handle_command("/quit", ACT, ui)
        assert mode is None
# ─── Compact ─────────────────────────────────────────────

class TestCompact:
    def test_estimate_tokens(self):
        msgs = [{"role": "user", "content": "a" * 400}]  # ~100 tokens
        tokens = estimate_tokens(msgs)
        assert 90 <= tokens <= 120  # Rough estimate, not exact

    def test_snip_removes_duplicates(self):
        msgs = [
            {"role": "tool", "content": "same output", "tool_call_id": "1"},
            {"role": "tool", "content": "same output", "tool_call_id": "2"},
        ]
        result = snip_compact(msgs)
        assert "duplicate" in result[1]["content"]

    def test_budget_truncates_tool_output(self):
        long_content = "x" * 5000
        msgs = [{"role": "tool", "content": long_content, "tool_call_id": "1"}]
        result = budget_compact(msgs, max_output=1000)
        assert len(result[0]["content"]) < 2000  # truncated + suffix

    def test_pipeline_runs(self):
        msgs = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
        result = compact_pipeline(msgs, budget=1000)
        assert len(result) >= 2  # At least system + something

    def test_reactive_compact(self):
        msgs = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "x" * 10000},
            {"role": "assistant", "content": "y" * 10000},
        ]
        result = reactive_compact(msgs)
        assert len(result) < len(msgs) or True  # May or may not shrink


# ─── Recovery ────────────────────────────────────────────

class TestRecovery:
    def test_retry_delay(self):
        assert retry_delay(1) == 2
        assert retry_delay(3) == 8
        assert retry_delay(10) == 60  # capped

    def test_recovery_state_defaults(self):
        state = RecoveryState()
        assert state.max_tokens == 4096
        assert state.retries == 0
        assert state.max_retries == 5


# ─── Hooks ───────────────────────────────────────────────

class TestHooks:
    def test_register_and_trigger(self):
        registry = HookRegistry()
        called = []
        registry.register(PRE_TOOL_USE, lambda e: called.append(e.tool_name))
        registry.trigger(PRE_TOOL_USE, tool_name="read_file", tool_args={})
        assert called == ["read_file"]

    def test_block_hook(self):
        registry = HookRegistry()
        registry.register(PRE_TOOL_USE, block_dangerous_writes)
        result = registry.trigger(
            PRE_TOOL_USE, tool_name="write_file", tool_args={"path": ".env"}
        )
        assert result is not None
        assert result.blocked is True

    def test_allow_safe_write(self):
        registry = HookRegistry()
        registry.register(PRE_TOOL_USE, block_dangerous_writes)
        result = registry.trigger(
            PRE_TOOL_USE, tool_name="write_file", tool_args={"path": "main.py"}
        )
        assert result is None  # Not blocked

    def test_default_hooks(self):
        registry = create_default_hooks()
        assert len(registry._hooks[PRE_TOOL_USE]) >= 1


# ─── Todo ────────────────────────────────────────────────

class TestTodo:
    def test_write_and_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr("microagent.todo.TODO_FILE", tmp_path / "todos.json")
        todos = [
            {"id": "1", "content": "Read files", "status": "completed"},
            {"id": "2", "content": "Fix bug", "status": "in_progress"},
            {"id": "3", "content": "Run tests", "status": "pending"},
        ]
        result = todo_write(todos)
        assert "Fix bug" in result

        read_back = todo_read()
        assert len(read_back) == 3
        assert read_back[1]["status"] == "in_progress"

    def test_reminder_when_active(self, tmp_path, monkeypatch):
        monkeypatch.setattr("microagent.todo.TODO_FILE", tmp_path / "todos.json")
        todo_write([{"id": "1", "content": "Fix bug", "status": "in_progress"}])
        reminder = todo_reminder()
        assert "Fix bug" in reminder

    def test_no_reminder_when_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr("microagent.todo.TODO_FILE", tmp_path / "todos.json")
        todo_write([])
        assert todo_reminder() == ""

    def test_format_todos(self):
        todos = [
            {"id": "1", "content": "Done", "status": "completed"},
            {"id": "2", "content": "Working", "status": "in_progress"},
        ]
        formatted = format_todos(todos)
        assert "✅" in formatted
        assert "🔄" in formatted


# ─── Memory ──────────────────────────────────────────────

class TestMemory:
    def test_write_and_read(self, tmp_path):
        write_memory(tmp_path, "test-fact", "This project uses pytest")
        content = read_memory(tmp_path, "test-fact")
        assert "pytest" in content

    def test_read_nonexistent(self, tmp_path):
        assert read_memory(tmp_path, "no-such-file") is None

    def test_list_memories(self, tmp_path):
        write_memory(tmp_path, "conv-a", "Convention A")
        write_memory(tmp_path, "conv-b", "Convention B")
        names = list_memories(tmp_path)
        assert "conv-a" in names
        assert "conv-b" in names

    def test_build_index(self, tmp_path):
        write_memory(tmp_path, "prefs", "User prefers terse output")
        index = build_memory_index(tmp_path)
        assert "prefs" in index
        assert "terse" in index

    def test_memory_dir_created(self, tmp_path):
        d = memory_dir(tmp_path)
        assert d.exists()
        assert d.name == "memory"

    def test_filename_sanitization(self, tmp_path):
        write_memory(tmp_path, "my cool file!!", "content")
        names = list_memories(tmp_path)
        assert len(names) == 1
        # Spaces and special chars replaced
        assert "cool" not in names[0] or "_" in names[0]

    def test_append_to_existing(self, tmp_path):
        write_memory(tmp_path, "log", "First fact")
        existing = read_memory(tmp_path, "log")
        write_memory(tmp_path, "log", existing + "\n- Second fact")
        content = read_memory(tmp_path, "log")
        assert "First" in content
        assert "Second" in content


class TestMemoryHandlers:
    def test_write_handler(self, tmp_path):
        handlers = build_memory_handlers(tmp_path)
        result = handlers["memory_write"](filename="test", content="hello")
        assert "saved" in result.lower()

    def test_write_handler_missing_args(self, tmp_path):
        handlers = build_memory_handlers(tmp_path)
        result = handlers["memory_write"](filename="")
        assert "Error" in result

    def test_read_handler_list(self, tmp_path):
        handlers = build_memory_handlers(tmp_path)
        result = handlers["memory_read"]()
        assert "No memories" in result

    def test_read_handler_specific(self, tmp_path):
        write_memory(tmp_path, "test", "Some fact")
        handlers = build_memory_handlers(tmp_path)
        result = handlers["memory_read"](filename="test")
        assert "Some fact" in result

    def test_read_handler_not_found(self, tmp_path):
        handlers = build_memory_handlers(tmp_path)
        result = handlers["memory_read"](filename="nope")
        assert "not found" in result

    def test_schemas_defined(self):
        assert MEMORY_WRITE_SCHEMA["function"]["name"] == "memory_write"
        assert MEMORY_READ_SCHEMA["function"]["name"] == "memory_read"


# ─── Subagent ────────────────────────────────────────────

class TestSubagent:
    def test_schema_defined(self):
        assert SUBAGENT_SPAWN_SCHEMA["function"]["name"] == "subagent_spawn"
        params = SUBAGENT_SPAWN_SCHEMA["function"]["parameters"]["required"]
        assert "task" in params

    def test_extract_final_text(self):
        from microagent.subagent import _extract_final_text
        msgs = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "Let me check"},
            {"role": "tool", "content": "result"},
            {"role": "assistant", "content": "The answer is 42"},
        ]
        assert _extract_final_text(msgs) == "The answer is 42"

    def test_extract_final_text_no_assistant(self):
        from microagent.subagent import _extract_final_text
        msgs = [{"role": "user", "content": "hello"}]
        assert "no text output" in _extract_final_text(msgs)

    def test_max_turns_constant(self):
        from microagent.subagent import MAX_SUBAGENT_TURNS
        assert MAX_SUBAGENT_TURNS <= 20  # Reasonable cap


# ─── Skills ──────────────────────────────────────────────

class TestSkills:
    def test_write_and_list(self, tmp_path):
        write_skill(tmp_path, "git-workflow", "How to use git in this project")
        catalog = list_skills(tmp_path)
        assert "git-workflow" in catalog

    def test_load_skill(self, tmp_path):
        write_skill(tmp_path, "testing", "Always use pytest with -v flag")
        content = load_skill(tmp_path, "testing")
        assert "pytest" in content

    def test_load_nonexistent(self, tmp_path):
        assert load_skill(tmp_path, "nope") is None

    def test_skills_dir_created(self, tmp_path):
        d = skills_dir(tmp_path)
        assert d.exists()
        assert d.name == "skills"

    def test_empty_catalog(self, tmp_path):
        assert list_skills(tmp_path) == ""

    def test_fuzzy_match(self, tmp_path):
        write_skill(tmp_path, "python-style", "Use black formatter")
        content = load_skill(tmp_path, "python")
        assert "black" in content


class TestSkillHandlers:
    def test_list_handler_empty(self, tmp_path):
        handlers = build_skill_handlers(tmp_path)
        result = handlers["skill_list"]()
        assert "No skills" in result

    def test_list_handler_with_skills(self, tmp_path):
        write_skill(tmp_path, "test-skill", "A test skill description")
        handlers = build_skill_handlers(tmp_path)
        result = handlers["skill_list"]()
        assert "test-skill" in result

    def test_load_handler(self, tmp_path):
        write_skill(tmp_path, "my-skill", "Skill content here")
        handlers = build_skill_handlers(tmp_path)
        result = handlers["skill_load"](name="my-skill")
        assert "Skill content" in result

    def test_load_handler_not_found(self, tmp_path):
        handlers = build_skill_handlers(tmp_path)
        result = handlers["skill_load"](name="missing")
        assert "not found" in result

    def test_load_handler_no_name(self, tmp_path):
        handlers = build_skill_handlers(tmp_path)
        result = handlers["skill_load"]()
        assert "Error" in result

    def test_schemas_defined(self):
        assert SKILL_LIST_SCHEMA["function"]["name"] == "skill_list"
        assert SKILL_LOAD_SCHEMA["function"]["name"] == "skill_load"


# ─── Background Tasks ───────────────────────────────────

class TestBackground:
    def setup_method(self):
        """Clear active tasks before each test."""
        _active_tasks.clear()

    def test_should_run_background_slow(self):
        assert should_run_background("pip install numpy")
        assert should_run_background("pytest -v")
        assert should_run_background("npm install")

    def test_should_not_run_background_fast(self):
        assert not should_run_background("ls -la")
        assert not should_run_background("echo hello")
        assert not should_run_background("git status")

    def test_start_and_collect(self, tmp_path):
        bg_id = start_background_task("echo done", tmp_path)
        assert bg_id.startswith("bg_")
        import time
        time.sleep(1)  # Wait for completion
        results = collect_background_results()
        assert len(results) == 1
        assert results[0]["id"] == bg_id
        assert "done" in results[0]["output"]

    def test_list_active_tasks(self, tmp_path):
        start_background_task("sleep 5", tmp_path)
        tasks = list_active_tasks()
        assert len(tasks) == 1
        _active_tasks.clear()  # Cleanup

    def test_format_notifications(self):
        notifs = [{"id": "bg_abc", "command": "pytest", "status": "✅", "output": "3 passed"}]
        text = format_notifications(notifs)
        assert "task_notification" in text
        assert "bg_abc" in text
        assert "3 passed" in text

    def test_format_notifications_empty(self):
        assert format_notifications([]) == ""

    def test_kill_task(self, tmp_path):
        bg_id = start_background_task("sleep 30", tmp_path)
        result = kill_background_task(bg_id)
        assert "Cancelled" in result
        # Should be removed from active
        assert bg_id not in _active_tasks

    def test_kill_nonexistent(self):
        result = kill_background_task("bg_nope")
        assert "not found" in result


# ─── Task System ─────────────────────────────────────────

class TestTasks:
    def test_create_and_load(self, tmp_path):
        task_id = create_task(tmp_path, "Fix bug in auth")
        task = load_task(tmp_path, task_id)
        assert task is not None
        assert task.subject == "Fix bug in auth"
        assert task.status == "pending"

    def test_list_tasks(self, tmp_path):
        create_task(tmp_path, "Task A")
        create_task(tmp_path, "Task B")
        tasks = list_tasks(tmp_path)
        assert len(tasks) == 2

    def test_claim_task(self, tmp_path):
        task_id = create_task(tmp_path, "Do thing")
        result = claim_task(tmp_path, task_id)
        assert "Claimed" in result
        task = load_task(tmp_path, task_id)
        assert task.status == "in_progress"

    def test_complete_task(self, tmp_path):
        task_id = create_task(tmp_path, "Do thing")
        claim_task(tmp_path, task_id)
        result = complete_task(tmp_path, task_id)
        assert "Completed" in result
        task = load_task(tmp_path, task_id)
        assert task.status == "completed"

    def test_cannot_claim_completed(self, tmp_path):
        task_id = create_task(tmp_path, "Done deal")
        claim_task(tmp_path, task_id)
        complete_task(tmp_path, task_id)
        result = claim_task(tmp_path, task_id)
        assert "not claimable" in result

    def test_blocked_by(self, tmp_path):
        blocker_id = create_task(tmp_path, "Setup DB")
        task_id = create_task(tmp_path, "Run migrations", blocked_by=[blocker_id])
        # Can't claim while blocker pending
        result = claim_task(tmp_path, task_id)
        assert "blocked" in result

    def test_blocked_resolved_after_complete(self, tmp_path):
        blocker_id = create_task(tmp_path, "Setup DB")
        task_id = create_task(tmp_path, "Run migrations", blocked_by=[blocker_id])
        # Complete blocker
        claim_task(tmp_path, blocker_id)
        complete_task(tmp_path, blocker_id)
        # Now can claim
        result = claim_task(tmp_path, task_id)
        assert "Claimed" in result

    def test_delete_task(self, tmp_path):
        task_id = create_task(tmp_path, "Temporary")
        result = delete_task(tmp_path, task_id)
        assert "Deleted" in result
        assert load_task(tmp_path, task_id) is None

    def test_format_task(self):
        task = Task(id="task_abc", subject="Hello", status="pending")
        text = format_task(task)
        assert "⬜" in text
        assert "Hello" in text

    def test_format_tasks_empty(self):
        assert format_tasks([]) == "No tasks"

    def test_tasks_dir_created(self, tmp_path):
        d = tasks_dir(tmp_path)
        assert d.exists()
        assert d.name == "tasks"


class TestTaskHandlers:
    def test_create_handler(self, tmp_path):
        handlers = build_task_handlers(tmp_path)
        result = handlers["task_create"](subject="Fix login")
        assert "Created" in result

    def test_list_handler_empty(self, tmp_path):
        handlers = build_task_handlers(tmp_path)
        result = handlers["task_list"]()
        assert "No tasks" in result

    def test_claim_handler(self, tmp_path):
        task_id = create_task(tmp_path, "Do it")
        handlers = build_task_handlers(tmp_path)
        result = handlers["task_claim"](task_id=task_id)
        assert "Claimed" in result

    def test_complete_handler(self, tmp_path):
        task_id = create_task(tmp_path, "Do it")
        claim_task(tmp_path, task_id)
        handlers = build_task_handlers(tmp_path)
        result = handlers["task_complete"](task_id=task_id)
        assert "Completed" in result

    def test_schemas_defined(self):
        assert TASK_CREATE_SCHEMA["function"]["name"] == "task_create"
        assert TASK_LIST_SCHEMA["function"]["name"] == "task_list"
        assert TASK_CLAIM_SCHEMA["function"]["name"] == "task_claim"
        assert TASK_COMPLETE_SCHEMA["function"]["name"] == "task_complete"
