"""Tool schemas and handler registry."""

from pathlib import Path

from microagent.tools.file_ops import list_directory, read_file, write_file
from microagent.tools.search import search_files
from microagent.tools.shell import run_command

# ─── OpenAI Function Calling JSON Schemas ─────────────────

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


# ─── Handler Registry ─────────────────────────────────────

def build_tool_handlers(workdir: Path) -> dict[str, callable]:
    """Build tool handler map with workdir injected via closure."""
    return {
        "read_file": lambda **kw: read_file(workdir=workdir, **kw),
        "write_file": lambda **kw: write_file(workdir=workdir, **kw),
        "list_directory": lambda **kw: list_directory(workdir=workdir, **kw),
        "search_files": lambda **kw: search_files(workdir=workdir, **kw),
        "run_command": lambda **kw: run_command(workdir=workdir, **kw),
    }
