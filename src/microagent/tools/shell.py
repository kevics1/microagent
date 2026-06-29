"""Shell tool: run_command."""

import subprocess
from pathlib import Path

MAX_OUTPUT = 10000
CMD_TIMEOUT = 30

# Basic dangerous command patterns — not comprehensive, just a safety net
DANGEROUS_PATTERNS = ["rm -rf /", "mkfs", "dd if=", ":(){ :|:&", "format c:"]


def run_command(command: str, workdir: Path = None) -> str:
    if any(d in command.lower() for d in DANGEROUS_PATTERNS):
        return f"Error: Command blocked for safety: {command}"
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=CMD_TIMEOUT,
            encoding="utf-8",
            errors="replace",
        )
        output = result.stdout
        if result.stderr:
            output += f"\nSTDERR:\n{result.stderr}"
        if result.returncode != 0:
            output += f"\nExit code: {result.returncode}"
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + f"\n... (truncated, {len(output)} chars total)"
        return output if output.strip() else "(no output)"
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out ({CMD_TIMEOUT}s limit)"
    except Exception as e:
        return f"Error running command: {e}"
