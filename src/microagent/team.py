"""Agent Teams — MessageBus + Protocol dispatch.

s15: File-based inbox for inter-agent communication.
s16: Typed message dispatch + request tracking + response matching.

Reference: coding-agent-harness s15-s16
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Callable


# ── s15: MessageBus ──

class MessageBus:
    """File-based inbox. Each agent gets {name}.jsonl in maildir."""

    def __init__(self, maildir: Path):
        self.maildir = maildir
        self.maildir.mkdir(parents=True, exist_ok=True)

    def send(self, recipient: str, message: dict) -> str:
        inbox = self.maildir / f"{recipient}.jsonl"
        with open(inbox, "a", encoding="utf-8") as f:
            f.write(json.dumps(message, ensure_ascii=False) + "\n")
        return f"Sent to {recipient}"

    def receive(self, recipient: str) -> list[dict]:
        inbox = self.maildir / f"{recipient}.jsonl"
        if not inbox.exists():
            return []
        text = inbox.read_text(encoding="utf-8").strip()
        if not text:
            return []
        messages = []
        for line in text.split("\n"):
            try:
                messages.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        # Clear after read
        inbox.write_text("", encoding="utf-8")
        return messages

    def list_inboxes(self) -> list[str]:
        return [f.stem for f in sorted(self.maildir.glob("*.jsonl"))]


# ── s16: Protocols ──

# Request→Response type mapping
TYPE_MAP = {
    "shutdown_request": "shutdown_response",
    "plan_request": "plan_response",
    "review_request": "review_response",
    "task_request": "task_response",
}


class ProtocolState:
    """Track pending requests and match responses."""

    def __init__(self):
        self.pending: dict[str, dict] = {}

    def dispatch(self, message: dict) -> str:
        """Route by type, track requests, match responses."""
        msg_type = message.get("type", "response")

        if msg_type == "request":
            req_id = message.get("request_id") or uuid.uuid4().hex[:8]
            self.pending[req_id] = {
                "from": message.get("from", ""),
                "request_type": message.get("request_type", ""),
                "created_at": time.time(),
            }
            return req_id

        elif msg_type == "response":
            # Match to pending request
            for req_id, req in list(self.pending.items()):
                if req["from"] == message.get("from", ""):
                    if _match_response(req["request_type"], message):
                        del self.pending[req_id]
                        return f"Matched to {req_id}"
            return "Unmatched response"

        return f"Unknown type: {msg_type}"

    def pending_count(self) -> int:
        return len(self.pending)


def _match_response(request_type: str, response: dict) -> bool:
    expected = TYPE_MAP.get(request_type)
    return response.get("response_type") == expected


# ── Tool schemas ──

TEAM_SEND_SCHEMA = {
    "type": "function",
    "function": {
        "name": "team_send",
        "description": "Send a message to a teammate via MessageBus.",
        "parameters": {
            "type": "object",
            "properties": {
                "recipient": {"type": "string", "description": "Teammate name to send to"},
                "content": {"type": "string", "description": "Message content"},
                "msg_type": {"type": "string", "description": "Message type: request, response, or notification"},
                "request_type": {"type": "string", "description": "For requests: shutdown_request, plan_request, review_request, task_request"},
            },
            "required": ["recipient", "content"],
        },
    },
}

TEAM_RECEIVE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "team_receive",
        "description": "Check inbox for new messages from teammates.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

TEAM_LIST_SCHEMA = {
    "type": "function",
    "function": {
        "name": "team_list",
        "description": "List all teammate inboxes.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def build_team_handlers(bus: MessageBus, agent_name: str, protocol: ProtocolState) -> dict:
    """Build team communication tool handlers."""

    def _send(**kwargs):
        recipient = kwargs.get("recipient", "")
        content = kwargs.get("content", "")
        msg_type = kwargs.get("msg_type", "notification")
        request_type = kwargs.get("request_type", "")

        message = {
            "from": agent_name,
            "content": content,
            "type": msg_type,
            "ts": time.time(),
        }
        if request_type:
            message["request_type"] = request_type
            req_id = protocol.dispatch(message)
            message["request_id"] = req_id

        return bus.send(recipient, message)

    def _receive(**kwargs):
        messages = bus.receive(agent_name)
        if not messages:
            return "No new messages"
        # Process responses through protocol
        results = []
        for msg in messages:
            if msg.get("type") == "response":
                match = protocol.dispatch(msg)
                results.append(f"[{match}] From {msg.get('from', '?')}: {msg.get('content', '')[:200]}")
            else:
                results.append(f"From {msg.get('from', '?')}: {msg.get('content', '')[:200]}")
        return "\n".join(results)

    def _list(**kwargs):
        inboxes = bus.list_inboxes()
        if not inboxes:
            return "No inboxes"
        pending = protocol.pending_count()
        return f"Inboxes: {', '.join(inboxes)} | Pending requests: {pending}"

    return {
        "team_send": _send,
        "team_receive": _receive,
        "team_list": _list,
    }
