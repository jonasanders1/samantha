"""Claude Code bridge: hands requests the local model can't do to Claude, with the user's MCP servers.

    bridge = ClaudeBridge(cfg["claude"])
    reply = bridge.ask("send Ola on Slack that I'm late", confirm=ask_yes_no)

- One long-lived ClaudeSDKClient, so follow-ups ("and tell him why") keep context.
- Loads the user's Claude Code settings and MCP servers (setting_sources=["user"]).
- Every tool call passes through a PreToolUse hook (it runs even for tools the
  user's settings auto-allow): read-only tools go ahead, anything that sends,
  posts, deletes or changes something is read back and needs a spoken "yes".
- Orbit's own Mac tools, Spotify playback by URI and Claude Code session tools
  are offered to Claude as an in-process MCP server named "orbit".
"""

from __future__ import annotations

import asyncio
import csv
import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

VOICE_PROMPT = """
You are the brain behind Orbit, a voice assistant on the user's Mac. The user is speaking, not typing.
- Do the task with your tools, then end with ONE or TWO short spoken sentences: no markdown, no lists, no URLs, no code.
- Anything that sends, posts, deletes, buys or changes something outside the Mac is confirmed by voice by the host
  before it runs: just call the tool. If it's denied, say it was cancelled.
- Music: use mcp__orbit__spotify_control (play + "<song> <artist>", queue, like, playlist, shuffle, now_playing,
  my_playlists, recently_played, top_artists; "liked songs" plays their Liked Songs). Making or changing
  playlists: mcp__orbit__spotify_playlist (create with real songs you pick, add, add_current, rename).
  Never use any other Spotify connector or MCP.
  Only if it says Spotify isn't connected or can't find it: find the open.spotify.com link with WebSearch
  ("<song> <artist> site:open.spotify.com/track") and call mcp__orbit__spotify_play_uri with it.
- Mac actions (open apps or sites, volume, dark mode, notes, timers, Shortcuts) have tools in mcp__orbit__.
- "Where am I" / the Mac's location (also for "weather here"): mcp__orbit__location. Never guess it from an IP address.
- Live camera requests ("label me", "count my fingers", "put a hat on me"): mcp__orbit__live_view.
- Claude Code sessions and worktrees: mcp__orbit__list_claude_sessions shows them (e.g. ones working in a
  given repo); mcp__orbit__message_claude_session sends one a message. Paradev/Superset sessions can
  also be reached with the superset MCP tools.
- For looking things up use WebSearch and WebFetch (e.g. weather: WebFetch https://api.met.no/weatherapi/
  locationforecast/2.0/compact?lat=..&lon=..), not Bash: Bash and file edits need the user's spoken OK.
- Don't cite sources or read out links. Round numbers. Use the user's units (Celsius, 24-hour time).
- Be quick: don't explore or explain more than the request needs. Ask a short question if something is ambiguous.
""".strip()

READ_ONLY_BUILTINS = {
    "Read", "Grep", "Glob", "WebSearch", "WebFetch", "TodoWrite", "ToolSearch", "ListMcpResourcesTool",
    "ReadMcpResourceTool", "Task", "Agent", "Skill", "ExitPlanMode",
}
DEFAULT_READ_ONLY = [
    r"(^|_)(get|list|search|read|fetch|find|query|describe|view|show|lookup|retrieve|whoami|status|check|count)(_|$)",
]
ORBIT_SAFE = {  # Orbit's own Mac tools: the user asked for them out loud; quit_app has its own question
    "open_app", "open_url", "search_web", "set_volume", "toggle_dark_mode", "create_note", "spotify_control",
    "spotify_play_uri", "open_note", "read_note", "open_file", "run_shortcut", "get_time_or_date", "get_battery", "location", "set_timer", "cancel_timer", "list_claude_sessions",
}

_TARGET_KEYS = ("channel_name", "channel", "channel_id", "recipient", "to", "user", "user_id", "email",
                "thread_ts", "session", "session_id", "workspace", "title", "subject", "path", "file_path", "name")
_TEXT_KEYS = ("text", "message", "body", "content", "prompt", "command", "description", "query")


def is_read_only(tool_name: str, patterns: list[str] | None = None) -> bool:
    """True for tools that only look things up (no confirmation needed)."""
    if tool_name in READ_ONLY_BUILTINS:
        return True
    if tool_name.startswith("mcp__orbit__"):
        return tool_name.split("__")[-1] in ORBIT_SAFE
    if tool_name.startswith("mcp__"):
        short = tool_name.split("__")[-1].lower()
        return any(re.search(p, short) for p in (patterns or DEFAULT_READ_ONLY))
    return False  # Bash, Edit, Write, NotebookEdit and anything unknown


def _speakable_target(target: str) -> str:
    """Slack IDs mean nothing out loud: U.../D... is a direct message, C.../G... a channel."""
    if re.fullmatch(r"[UWD][A-Z0-9]{8,}", target):
        return "a direct message"
    if re.fullmatch(r"[CG][A-Z0-9]{8,}", target):
        return "a Slack channel"
    return target


def describe_action(tool_name: str, tool_input: dict) -> str:
    """A short spoken read-back of what a tool is about to do."""
    parts = tool_name.split("__")
    if tool_name.startswith("mcp__") and len(parts) >= 3:
        server = re.sub(r"^claude_ai_", "", parts[1]).replace("_", " ")
        action = re.sub(rf"^{re.escape(server.lower().split()[0])}_", "", parts[-1].lower()).replace("_", " ")
        what = f"{server}: {action}"
    else:
        what = {"Bash": "run a command", "Edit": "edit a file", "Write": "write a file"}.get(tool_name, tool_name)
    inp = tool_input or {}
    target = next((str(inp[k]) for k in _TARGET_KEYS if inp.get(k)), "")
    target = _speakable_target(target)
    text = next((str(inp[k]) for k in _TEXT_KEYS if inp.get(k)), "")
    if len(text) > 160:
        text = text[:157].rsplit(" ", 1)[0] + "..."
    out = what + (f", to {target}" if target else "") + (f': "{text}"' if text else "")
    return out + ". Should I do it?"


@dataclass
class ClaudeReply:
    text: str
    seconds: float = 0.0
    cost_usd: float | None = None
    turns: int | None = None
    tools: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    error: str | None = None


class ClaudeBridge:
    def __init__(self, cfg: dict, log_dir: Path | None = None, dry_run: bool = False,
                 client_factory: Callable[[Any], Any] | None = None):
        self.cfg = cfg
        self.dry_run = dry_run
        self.log_path = (log_dir or _default_logs()) / "claude.csv"
        self.workspace = Path(cfg.get("workspace") or Path(__file__).resolve().parent.parent / "agent-workspace")
        self.patterns = cfg.get("read_only_patterns") or DEFAULT_READ_ONLY
        self._client_factory = client_factory
        self.client = None
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="claude-bridge").start()
        self._confirm: Callable[[str], bool] = lambda q: False
        self._approved: dict[str, float] = {}  # tool+input already confirmed (hook and callback both ask)
        self._turn_tools: list[str] = []
        self._turn_denied: list[str] = []
        self.busy = False
        self._connect_lock = asyncio.Lock()

    # -- setup -------------------------------------------------------------
    def _options(self):
        from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, create_sdk_mcp_server

        from . import hidden

        self.workspace.mkdir(parents=True, exist_ok=True)
        return ClaudeAgentOptions(
            cwd=str(self.workspace),
            setting_sources=["user"],  # the user's MCP servers, settings and skills
            system_prompt={"type": "preset", "preset": "claude_code", "append": VOICE_PROMPT},
            model=self.cfg.get("model") or None,
            max_turns=self.cfg.get("max_turns", 25),
            max_budget_usd=self.cfg.get("max_budget_usd"),
            permission_mode="default",
            mcp_servers={"orbit": create_sdk_mcp_server("orbit", "1.0", orbit_mcp_tools(self))},
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[self._pre_tool_hook])],
                   "PostToolUse": [HookMatcher(matcher=None, hooks=[hidden.post_tool_hook])]},
            can_use_tool=self._can_use_tool,
        )

    async def _ensure(self):
        async with self._connect_lock:
            if self.client is None:
                if self._client_factory:
                    self.client = self._client_factory(None)
                else:
                    from claude_agent_sdk import ClaudeSDKClient

                    self.client = ClaudeSDKClient(self._options())
                await self.client.connect()
        return self.client

    def warm(self) -> None:
        """Start Claude Code in the background so the first request doesn't wait for it."""
        asyncio.run_coroutine_threadsafe(self._ensure(), self.loop)

    def close(self) -> None:
        if self.client is not None:
            asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop)

    # -- permissions -------------------------------------------------------
    async def _decide(self, tool_name: str, tool_input: dict) -> tuple[bool, str]:
        self._turn_tools.append(tool_name)
        if is_read_only(tool_name, self.patterns):
            return True, "read-only"
        key = f"{tool_name}:{json.dumps(tool_input, sort_keys=True, default=str)}"
        if time.monotonic() - self._approved.get(key, -1e9) < 120:
            return True, "already confirmed"
        if self.dry_run:
            self._turn_denied.append(tool_name)
            return False, "Dry run: Orbit is not allowed to change anything right now."
        question = describe_action(tool_name, tool_input)
        ok = await self.loop.run_in_executor(None, self._confirm, question)
        if ok:
            self._approved[key] = time.monotonic()
            return True, "confirmed by voice"
        self._turn_denied.append(tool_name)
        return False, "The user said no. Don't do it and don't retry; say it was cancelled."

    async def _pre_tool_hook(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        ok, why = await self._decide(input_data.get("tool_name", ""), input_data.get("tool_input") or {})
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "permissionDecision": "allow" if ok else "deny",
                                       "permissionDecisionReason": why}}

    async def _can_use_tool(self, tool_name: str, tool_input: dict, context: Any):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        ok, why = await self._decide(tool_name, tool_input)
        if self._turn_tools and self._turn_tools[-1] == tool_name:
            self._turn_tools.pop()  # counted by the hook already
        return PermissionResultAllow(updated_input=tool_input) if ok else PermissionResultDeny(message=why)

    # -- one request -------------------------------------------------------
    def ask(self, text: str, confirm: Callable[[str], bool], timeout: float | None = None) -> ClaudeReply:
        """Blocking. confirm(question) -> bool is called (from another thread) for anything that changes things."""
        self._confirm = confirm
        fut = asyncio.run_coroutine_threadsafe(self._ask(text), self.loop)
        try:
            return fut.result(timeout or self.cfg.get("timeout_s", 300))
        except Exception as e:  # timeout or SDK failure: tell the user, keep Orbit running
            self.cancel()
            reply = ClaudeReply(text="Sorry, Claude didn't finish that.", error=repr(e))
            self._log(text, reply)
            return reply

    async def _ask(self, text: str) -> ClaudeReply:
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

        t0 = time.perf_counter()
        self.busy = True
        self._turn_tools, self._turn_denied = [], []
        texts: list[str] = []
        reply = ClaudeReply(text="")
        try:
            client = await self._ensure()
            await client.query(text)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    texts += [b.text for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
                elif isinstance(msg, ResultMessage):
                    reply.cost_usd = getattr(msg, "total_cost_usd", None)
                    reply.turns = getattr(msg, "num_turns", None)
                    if getattr(msg, "is_error", False):
                        reply.error = str(getattr(msg, "subtype", "error"))
                    if getattr(msg, "result", None):
                        texts.append(msg.result)
        except Exception as e:
            reply.error = repr(e)
            self.client = None  # reconnect next time
        finally:
            self.busy = False
        reply.seconds = time.perf_counter() - t0
        reply.tools, reply.denied = list(self._turn_tools), list(self._turn_denied)
        reply.text = spoken(texts[-1] if texts else "") or (
            "Sorry, that didn't work." if reply.error else "Done.")
        self._log(text, reply)
        return reply

    def cancel(self) -> None:
        if self.busy and self.client is not None:
            asyncio.run_coroutine_threadsafe(self.client.interrupt(), self.loop)

    def _log(self, request: str, r: ClaudeReply) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.log_path.exists()
        with self.log_path.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "request", "seconds", "cost_usd", "turns", "tools", "denied", "reply", "error"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), request, round(r.seconds, 1),
                        r.cost_usd if r.cost_usd is None else round(r.cost_usd, 4), r.turns,
                        ";".join(r.tools), ";".join(r.denied), r.text, r.error or ""])


def spoken(text: str, limit: int = 400, keep_tags: bool = False) -> str:
    """Make Claude's final message speakable: no markdown, no links, not too long. Voice tags ([chuckle]) are
    dropped, or with keep_tags turned into markers for the Speaker (orbit/fillers.py)."""
    from . import fillers

    text = fillers.mark(text) if keep_tags else fillers.plain(text or "")
    text = re.sub(r"```.*?```", "", text or "", flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|\[\]{}]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        text = cut[: max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? ")) + 1] or \
            (cut.rsplit(" ", 1)[0].rstrip(",;:") + ".")  # never stop mid-word
    return text


# -- Claude Code sessions -------------------------------------------------------
def _claude_cli() -> str:
    return shutil.which("claude") or "/opt/homebrew/bin/claude"


def list_sessions() -> list[dict]:
    out = subprocess.run([_claude_cli(), "agents", "--json"], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(out.stdout or "[]")
    except json.JSONDecodeError:
        return []


def find_session(query: str, sessions: list[dict]) -> dict | None:
    q = query.strip().lower()
    for key in ("sessionId", "id"):
        for s in sessions:
            if str(s.get(key, "")).lower().startswith(q):
                return s
    hits = [s for s in sessions if q in str(s.get("name", "")).lower() or q in str(s.get("cwd", "")).lower()]
    return hits[0] if len(hits) == 1 else None


def message_session(query: str, text: str, sessions: list[dict] | None = None, run=subprocess.run) -> str:
    sessions = list_sessions() if sessions is None else sessions
    s = find_session(query, sessions)
    if s is None:
        names = ", ".join(f"{x.get('name')} ({x.get('id') or x.get('sessionId', '')[:8]})" for x in sessions[:8])
        return f"No single session matches '{query}'. Sessions: {names or 'none'}."
    if s.get("kind") != "background":
        return (f"'{s.get('name')}' is open in a terminal, so it can't be messaged from outside. "
                "If it's a Paradev/Superset session, use the superset sessions_send tool.")
    run([_claude_cli(), "--bg", "--resume", s["sessionId"], text], cwd=s.get("cwd") or None,
        capture_output=True, text=True, timeout=60)
    return f"Sent to '{s.get('name')}'. It continues in the background."


def orbit_mcp_tools(bridge: ClaudeBridge) -> list:
    """Orbit's own tools, offered to Claude as mcp__orbit__*."""
    from claude_agent_sdk import tool as sdk_tool

    from .tools import TOOLS, ToolCall, dispatch
    from .tools.macos import ActionError
    from .tools.media import spotify_play_uri

    def text(s: str) -> dict:
        return {"content": [{"type": "text", "text": s}]}

    made = []
    for t in TOOLS.values():
        if t.name == "ask_claude":
            continue
        schema = {"type": "object", "properties": t.parameters, "required": t.required}

        def make(name):
            async def handler(args):
                # Claude's question was already answered in _decide; quit_app counts as confirmed.
                from .tools import media

                media.CALLER.claude = True  # spotify_control must not hand "play X" back to Claude
                try:
                    out = dispatch(ToolCall(name, args or {}), confirmed=True)
                finally:
                    media.CALLER.claude = False
                return text(out.result)
            return handler

        made.append(sdk_tool(t.name, t.description, schema)(make(t.name)))

    from . import imap_mail

    made += imap_mail.sdk_tools()
    from . import mac_calendar

    made += mac_calendar.sdk_tools()  # the Mac Calendar app (iCloud/personal) via AppleScript
    from . import liveview

    made += liveview.sdk_tools()  # the live camera view with labels, counters and props that follow the user

    @sdk_tool("spotify_play_uri", "Play a Spotify track, album, playlist or artist in the Spotify app. "
              "Pass a spotify: URI or an open.spotify.com link.",
              {"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]})
    async def play_uri(args):
        try:
            return text(spotify_play_uri(args.get("uri", "")))
        except ActionError as e:
            return text(f"Error: {e}")

    @sdk_tool("list_claude_sessions", "List the user's running Claude Code sessions and worktrees "
              "(name, folder, background or terminal, state).", {"type": "object", "properties": {}})
    async def list_tool(args):
        rows = [f"{s.get('id') or s.get('sessionId', '')[:8]}: {s.get('name')} | {s.get('kind')} | "
                f"{s.get('state') or s.get('status')} | {s.get('cwd')}" for s in list_sessions()]
        return text("\n".join(rows) or "No sessions.")

    @sdk_tool("message_claude_session", "Send a message to one of the user's Claude Code background sessions "
              "(by id, name or a word from its folder such as the repo name).",
              {"type": "object", "properties": {"session": {"type": "string"}, "text": {"type": "string"}},
               "required": ["session", "text"]})
    async def message_tool(args):
        return text(message_session(args.get("session", ""), args.get("text", "")))

    return made + [play_uri, list_tool, message_tool]


def _default_logs():
    from .config import logs_dir

    return logs_dir()
