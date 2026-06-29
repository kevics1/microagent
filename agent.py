"""
MicroAgent — 最小文件系统Agent
从0构建的Agent核心循环：LLM调用 → 工具编排 → 结果反馈

参考: coding-agent-harness s01-s04
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from openai import OpenAI

# ─── 常量 ───────────────────────────────────────────────

MAX_TURNS = 30  # 防无限循环
MAX_OUTPUT = 10000  # 工具输出截断长度

SYSTEM_PROMPT = """You are a file system agent. You can read, write, search files and run commands to complete tasks.

Rules:
- Always read files before modifying them
- Verify your changes by running tests/commands
- Be precise: read specific sections, make targeted edits
- Report what you did and the result when done"""

# ─── 工具Schema ─────────────────────────────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file content with line numbers. Use offset/limit for large files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from workspace root"},
                    "offset": {"type": "integer", "description": "Line to start from (1-indexed, default 1)"},
                    "limit": {"type": "integer", "description": "Max lines to read (default 200)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write content to a file. Creates parent dirs. OVERWRITES existing content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from workspace root"},
                    "content": {"type": "string", "description": "Full file content to write"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "List files and directories. Use recursive=true for full tree.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative directory path (default '.')"},
                    "recursive": {"type": "boolean", "description": "List recursively (default false)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search for a regex pattern in files under a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern to search for"},
                    "path": {"type": "string", "description": "Directory to search in (default '.')"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command in the workspace directory. Returns stdout+stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute"},
                },
                "required": ["command"],
            },
        },
    },
]

# ─── 安全 ────────────────────────────────────────────────


def safe_path(path: str, workdir: Path) -> Path:
    """Resolve and validate path stays within workspace."""
    resolved = (workdir / path).resolve()
    if not resolved.is_relative_to(workdir.resolve()):
        raise ValueError(f"Path escapes workspace: {path}")
    return resolved


# ─── 工具实现 ────────────────────────────────────────────


def tool_read_file(path: str, offset: int = 1, limit: int = 200, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    if not p.exists():
        return f"Error: File not found: {path}"
    if p.is_dir():
        return f"Error: Path is a directory, use list_directory instead"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        selected = lines[offset - 1 : offset - 1 + limit]
        numbered = [f"{i + offset:>6}\t{line}" for i, line in enumerate(selected)]
        header = f"File: {path} ({len(lines)} lines total, showing {offset}-{min(offset + limit - 1, len(lines))})"
        return header + "\n" + "\n".join(numbered)
    except Exception as e:
        return f"Error reading file: {e}"


def tool_write_file(path: str, content: str, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    line_count = content.count("\n") + (0 if content.endswith("\n") else 1)
    return f"Wrote {line_count} lines to {path}"


def tool_list_directory(path: str = ".", recursive: bool = False, workdir: Path = None) -> str:
    p = safe_path(path, workdir)
    if not p.exists():
        return f"Error: Directory not found: {path}"
    if not p.is_dir():
        return f"Error: Path is a file, use read_file instead"
    entries = sorted(p.rglob("*") if recursive else p.iterdir(), key=lambda x: (not x.is_dir(), str(x).lower()))
    if not entries:
        return f"Empty directory: {path}"
    lines = []
    for entry in entries:
        rel = entry.relative_to(p)
        prefix = "[DIR]  " if entry.is_dir() else "       "
        size = "" if entry.is_dir() else f"  ({entry.stat().st_size}B)"
        lines.append(f"{prefix}{rel}{size}")
    return "\n".join(lines[:200])  # 截断防过长


def tool_search_files(pattern: str, path: str = ".", workdir: Path = None) -> str:
    import re

    search_dir = safe_path(path, workdir)
    if not search_dir.exists():
        return f"Error: Directory not found: {path}"
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return f"Error: Invalid regex: {e}"
    matches = []
    for fp in search_dir.rglob("*"):
        if not fp.is_file():
            continue
        # 跳过二进制/大文件
        if fp.stat().st_size > 500_000:
            continue
        try:
            for i, line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if regex.search(line):
                    rel = fp.relative_to(search_dir)
                    matches.append(f"{rel}:{i}: {line.strip()[:120]}")
                    if len(matches) >= 50:
                        return "\n".join(matches) + "\n... (truncated, 50+ matches)"
        except Exception:
            continue
    if not matches:
        return f"No matches for pattern: {pattern}"
    return "\n".join(matches)


def tool_run_command(command: str, workdir: Path = None) -> str:
    # 基础危险命令过滤
    dangerous = ["rm -rf /", "mkfs", "dd if=", ":(){ :|:&", "format c:"]
    if any(d in command.lower() for d in dangerous):
        return f"Error: Command blocked for safety: {command}"
    try:
        result = subprocess.run(
            command, shell=True, cwd=str(workdir), capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace"
        )
        output = result.stdout
        if result.stderr:
            output += f"\nSTDERR:\n{result.stderr}"
        if result.returncode != 0:
            output += f"\nExit code: {result.returncode}"
        # 截断过长输出
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + f"\n... (truncated, {len(output)} chars total)"
        return output if output.strip() else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Command timed out (30s limit)"
    except Exception as e:
        return f"Error running command: {e}"


# ─── 工具分发 ────────────────────────────────────────────

# ponytail: workdir通过closure注入，V0.2重构为类时改为self.workdir
def build_tool_handlers(workdir: Path) -> dict:
    return {
        "read_file": lambda **kw: tool_read_file(workdir=workdir, **kw),
        "write_file": lambda **kw: tool_write_file(workdir=workdir, **kw),
        "list_directory": lambda **kw: tool_list_directory(workdir=workdir, **kw),
        "search_files": lambda **kw: tool_search_files(workdir=workdir, **kw),
        "run_command": lambda **kw: tool_run_command(workdir=workdir, **kw),
    }


# ─── 流式收集 ────────────────────────────────────────────


def collect_stream(stream) -> tuple[list, str]:
    """从流式响应中收集tool_calls和文本内容。

    OpenAI streaming的tool_calls是增量式的：
    每个chunk只包含delta片段，需要按index拼接。
    """
    tool_call_deltas = {}  # index → {id, name, arguments}
    text_parts = []

    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta

        # 收集文本
        if delta.content:
            text_parts.append(delta.content)
            print(delta.content, end="", flush=True)

        # 收集tool_calls增量
        if delta.tool_calls:
            for tc_delta in delta.tool_calls:
                idx = tc_delta.index
                if idx not in tool_call_deltas:
                    tool_call_deltas[idx] = {"id": "", "name": "", "arguments": ""}
                if tc_delta.id:
                    tool_call_deltas[idx]["id"] = tc_delta.id
                if tc_delta.function:
                    if tc_delta.function.name:
                        tool_call_deltas[idx]["name"] = tc_delta.function.name
                    if tc_delta.function.arguments:
                        tool_call_deltas[idx]["arguments"] += tc_delta.function.arguments

    text_content = "".join(text_parts)
    if text_content:
        print()  # 文本输出后换行

    # 转换为OpenAI消息格式
    tool_calls = []
    for idx in sorted(tool_call_deltas.keys()):
        tc = tool_call_deltas[idx]
        tool_calls.append(
            {
                "id": tc["id"],
                "type": "function",
                "function": {"name": tc["name"], "arguments": tc["arguments"]},
            }
        )

    return tool_calls, text_content


# ─── Agent Loop ──────────────────────────────────────────


def agent_loop(client: OpenAI, model: str, messages: list, tools: list, handlers: dict) -> None:
    """核心循环：LLM调用 → 判断tool_calls → 执行 → 追加结果 → 继续

    参考 coding-agent-harness s01: The loop doesn't think.
    It calls the model, checks if the model wants to use a tool,
    executes it, feeds the result back. That's it.
    """
    for turn in range(MAX_TURNS):
        if turn > 0:
            print(f"\n{'─' * 60}")
            print(f"🔄 Turn {turn + 1}")
            print(f"{'─' * 60}")

        # 1. 调用LLM（流式）
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            stream=True,
        )

        # 2. 收集响应
        tool_calls, text_content = collect_stream(stream)

        # 3. 追加assistant消息
        assistant_msg = {"role": "assistant", "content": text_content if text_content else None}
        if tool_calls:
            assistant_msg["tool_calls"] = tool_calls
        messages.append(assistant_msg)

        # 4. 无tool_calls → 循环结束
        if not tool_calls:
            return

        # 5. 执行tool_calls
        for tc in tool_calls:
            fn_name = tc["function"]["name"]
            fn_args_str = tc["function"]["arguments"]
            tool_call_id = tc["id"]

            try:
                fn_args = json.loads(fn_args_str) if fn_args_str else {}
            except json.JSONDecodeError:
                fn_args = {}

            print(f"\n🔧 {fn_name}({json.dumps(fn_args, ensure_ascii=False)[:200]})")

            # 执行工具
            if fn_name in handlers:
                try:
                    result = handlers[fn_name](**fn_args)
                except Exception as e:
                    result = f"Error: {e}"
            else:
                result = f"Error: Unknown tool: {fn_name}"

            # 截断过长结果
            if len(result) > MAX_OUTPUT:
                result = result[:MAX_OUTPUT] + f"\n... (truncated, {len(result)} chars total)"

            print(f"📋 {result[:300]}{'...' if len(result) > 300 else ''}")

            # 追加tool结果
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": result,
                }
            )

    print(f"\n⚠️ Reached max turns ({MAX_TURNS})")


# ─── 主入口 ──────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="MicroAgent — 最小文件系统Agent")
    parser.add_argument("--task", "-t", required=True, help="Task description for the agent")
    parser.add_argument("--dir", "-d", default=".", help="Workspace directory (default: current)")
    parser.add_argument("--model", "-m", default="gpt-4o-mini", help="Model name (default: gpt-4o-mini)")
    args = parser.parse_args()

    workdir = Path(args.dir).resolve()
    if not workdir.exists():
        print(f"Error: Directory not found: {workdir}")
        sys.exit(1)

    print(f"🤖 MicroAgent")
    print(f"📁 Workspace: {workdir}")
    print(f"🎯 Task: {args.task}")
    print(f"🧠 Model: {args.model}")
    print(f"{'═' * 60}")

    # 构建工具处理器
    handlers = build_tool_handlers(workdir)

    # 构建消息
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + f"\n\nWorkspace: {workdir}"},
        {"role": "user", "content": args.task},
    ]

    # 启动循环
    client = OpenAI()  # 从环境变量读取 OPENAI_API_KEY, OPENAI_BASE_URL 等
    agent_loop(client, args.model, messages, TOOLS, handlers)

    print(f"\n{'═' * 60}")
    print("✅ Done")


if __name__ == "__main__":
    main()
