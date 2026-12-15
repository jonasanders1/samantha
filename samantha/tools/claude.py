"""ask_claude: hand a request to Claude Code (with the user's MCP servers) when no local tool fits.

The host (main.py) sets HANDLER to a function that talks to samantha.claude_bridge
and returns Claude's short spoken answer.
"""

from __future__ import annotations

from typing import Callable

from . import macos
from .macos import ActionError
from .registry import tool

HANDLER: Callable[[str], str] | None = None


def available() -> bool:
    return HANDLER is not None


def delegate(request: str) -> str:
    if HANDLER is None:
        if macos.DRY_RUN:
            return f"(dry run) Would ask Claude: {request}"
        raise ActionError("Claude isn't connected. Set claude.enabled in config.yaml")
    return HANDLER(request)


@tool(
    "Anything the other tools can't do: send messages (Slack, email), "
    "calendar, look things up online (weather, news, facts), coding tasks or messages to Claude Code sessions, "
    "and multi-step tasks. Pass the user's full request. Example: 'send Ola on Slack that I'm late'.",
    {"request": {"type": "string", "description": "The user's full request, in their words"}},
)
def ask_claude(request: str) -> str:
    return delegate(request)
