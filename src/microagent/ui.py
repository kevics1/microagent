"""UI layer — Rich TUI with plain-text fallback.

Agent logic never calls print() directly.
All output goes through a UI object so we can swap display modes.
"""

from __future__ import annotations

import sys
from typing import Callable

# Rich may not be installed; graceful fallback
try:
    from rich.console import Console
    from rich.live import Live
    from rich.markdown import Markdown
    from rich.panel import Panel
    from rich.text import Text

    HAS_RICH = True
except ImportError:
    HAS_RICH = False


class PlainUI:
    """Fallback: plain print statements, no Rich dependency."""

    def header(self, workdir: str, task: str, model: str) -> None:
        print(f"\n🤖 MicroAgent")
        print(f"📁 Workspace: {workdir}")
        print(f"🎯 Task: {task}")
        print(f"🧠 Model: {model}")
        print(f"{'═' * 60}")

    def turn(self, n: int) -> None:
        print(f"\n{'─' * 60}")
        print(f"🔄 Turn {n}")
        print(f"{'─' * 60}")

    def stream_token(self, token: str) -> None:
        print(token, end="", flush=True)

    def stream_end(self) -> None:
        print()

    def tool_call(self, name: str, args: dict) -> None:
        import json
        print(f"\n🔧 {name}({json.dumps(args, ensure_ascii=False)[:200]})")

    def tool_result(self, result: str) -> None:
        print(f"📋 {result[:300]}{'...' if len(result) > 300 else ''}")

    def error(self, msg: str) -> None:
        print(f"⚠️ {msg}")

    def done(self) -> None:
        print(f"\n{'═' * 60}")
        print("✅ Done")

    def prompt_input(self) -> str:
        return input("\n💬 You: ")

    def interactive_hint(self) -> None:
        print("Type a new task or press Enter to exit")


class RichUI:
    """Rich TUI — panels, markdown, live streaming."""

    def __init__(self) -> None:
        self.console = Console()
        self._live: Live | None = None
        self._stream_text: str = ""

    def header(self, workdir: str, task: str, model: str) -> None:
        self.console.print()
        self.console.print(Panel(
            f"[bold]Workspace:[/] {workdir}\n[bold]Task:[/] {task}\n[bold]Model:[/] {model}",
            title="🤖 MicroAgent",
            border_style="blue",
        ))

    def turn(self, n: int) -> None:
        self.console.rule(f"[bold cyan]Turn {n}[/]")

    def stream_token(self, token: str) -> None:
        """Stream token with Rich Live for smooth rendering."""
        if HAS_RICH:
            if self._live is None:
                self._live = Live("", console=self.console, vertical_overflow="visible", transient=True)
                self._live.start()
            self._stream_text += token
            self._live.update(Text(self._stream_text))
        else:
            print(token, end="", flush=True)

    def stream_end(self) -> None:
        """Finish streaming — print final text and stop Live."""
        if self._live:
            self._live.stop()
            self._live = None
        if self._stream_text:
            self.console.print(Text(self._stream_text))
            self._stream_text = ""

    def tool_call(self, name: str, args: dict) -> None:
        import json
        self.console.print()
        self.console.print(f"🔧 [bold yellow]{name}[/]({json.dumps(args, ensure_ascii=False)[:200]})")

    def tool_result(self, result: str) -> None:
        # Show first few lines in a dimmed panel
        lines = result.split("\n")
        preview = "\n".join(lines[:8])
        if len(lines) > 8 or len(result) > 300:
            preview += f"\n[dim]... ({len(lines)} lines total)[/]"
        self.console.print(Panel(preview, border_style="dim", padding=(0, 1)))

    def error(self, msg: str) -> None:
        self.console.print(f"⚠️ [bold red]{msg}[/]")

    def done(self) -> None:
        self.console.rule(style="green")
        self.console.print("[bold green]✅ Done[/]")

    def prompt_input(self) -> str:
        self.console.print()
        try:
            return input("💬 You: ")
        except EOFError:
            return ""

    def interactive_hint(self) -> None:
        self.console.print("[dim]Type a new task or press Enter to exit[/]")


def create_ui() -> PlainUI | RichUI:
    """Create the best available UI."""
    if HAS_RICH and sys.stdout.isatty():
        return RichUI()
    return PlainUI()
