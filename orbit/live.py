"""The live window's state: what you're saying (while you say it), what Orbit is doing, and its reply as
it speaks it. No AppKit here: the voice loop calls these from any thread, `on_change` gets a snapshot
(the menu bar app draws it on the main thread). Tested without a screen."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

FRIENDLY = [  # tool name pattern -> what the status line says while the guard works
    (r"send_message|send_mail|draft", "Getting the message ready…"), (r"spotify_playlist", "Making the playlist…"), (r"spotify", "Working with Spotify…"),
    (r"start_task", "Starting a background task…"), (r"message_task", "Passing that on to the task…"),
    (r"task_status|list_tasks", "Checking your tasks…"), (r"open_note", "Opening the note…"),
    (r"open_file", "Opening the file…"), (r"open_app", "Opening the app…"), (r"open_url", "Opening the page…"),
    (r"create_note|apple_notes", "Writing the note…"), (r"calendar", "Checking your calendar…"),
    (r"reminder", "Checking your reminders…"), (r"mail|gmail", "Checking your mail…"),
    (r"slack", "Looking in Slack…"), (r"linear", "Looking in Linear…"), (r"weather", "Checking the weather…"),
    (r"WebSearch|search_web|fetch", "Looking it up…"), (r"screenshot", "Looking at your screen…"),
    (r"mac_context", "Looking at what's on your Mac…"), (r"^location$", "Finding where your Mac is…"), (r"^live_view_state$", "Looking at the camera…"),
    (r"^live_view_stop$", "Turning the camera off…"), (r"^live_view", "Setting up the live view…"), (r"timer", "Setting the timer…"),
    (r"volume|brightness", "Adjusting your Mac…"), (r"remember|add_rule|add_word", "Noting that…"), (r"forget_learned|undo_learning", "Forgetting that…"),
    (r"learning_report", "Looking at how I'm doing…"), (r"tidy_learning", "Tidying what I learned…"),
    (r"^Read$|Grep|Glob", "Reading…"), (r"^Bash$", "Running a command…"),
]
# no rule above: a calm line from the tool's own verb, with the app ("Adding a slide in Paper…")
VERBS = [
    (r"^(get|list|read|search|find|fetch|query|look|check|view|show)", "Looking in {app}…", "Looking it up…"),
    (r"^(create|add|new|insert|make|build|write|draft|generate|upload)", "Making it in {app}…", "Making it…"),
    (r"^(update|edit|set|change|move|rename|replace|patch|save)", "Updating {app}…", "Updating it…"),
    (r"^(delete|remove|trash|archive|clear)", "Tidying up in {app}…", "Tidying up…"),
    (r"^(send|post|reply|share|publish)", "Getting it ready in {app}…", "Getting it ready…"),
    (r"^(ui_|click|type|press|key|scroll|open)", "Working in {app}…", "Working on your Mac…"),
]


def friendly(tool_name: str) -> str:
    """What it's doing, in a few calm words: no tool or server names ("Making the playlist…")."""
    short = tool_name.split("__")[-1]
    for pat, text in FRIENDLY:
        if re.search(pat, short, re.I) or re.search(pat, tool_name, re.I):
            return text
    app = app_name(tool_name)
    for pat, with_app, plain in VERBS:
        if re.search(pat, short, re.I):
            return with_app.format(app=app) if app else plain
    return f"Using {app}…" if app else "On it…"


APP_NAMES = {"gmail": "Gmail", "google_calendar": "Calendar", "calendar": "Calendar", "slack": "Slack",
             "linear": "Linear", "spotify": "Spotify", "sentry": "Sentry", "notion": "Notion", "figma": "Figma",
             "playwright": "Browser", "imap_mail": "Mail", "garmin": "Garmin", "drive": "Drive", "posthog": "PostHog"}


def app_name(tool_name: str) -> str:
    """The app a tool works in, as people say it ("Gmail", "Paper"), or "" (its own tools, built-ins)."""
    parts = tool_name.split("__")
    if len(parts) < 3:
        return ""
    server, short = parts[1], parts[-1]
    known = next((v for k, v in APP_NAMES.items() if k in server.lower() or short.lower().startswith(k)), None)
    if known:
        return known
    if server == "orbit" or re.fullmatch(r"[0-9a-f-]{20,}", server):
        return ""
    name = re.sub(r"^claude_ai_", "", server).replace("_", " ").replace("-", " ").strip()
    return name[:1].upper() + name[1:] if name else ""


def tool_label(tool_name: str) -> str:
    """A short name for the tool it's using: 'Gmail · search threads', 'Mac · ui click', 'Web search'."""
    parts = tool_name.split("__")
    if len(parts) >= 3:
        server, short = parts[1], parts[-1]
        app = next((v for k, v in APP_NAMES.items() if k in server.lower() or short.lower().startswith(k)), None)
        if server == "orbit":
            app = next((v for k, v in APP_NAMES.items() if short.lower().startswith(k)), "Mac")
        words = short.replace("_", " ")
        return f"{app or server.replace('_', ' ').title()} · {words}"[:48]
    return {"WebSearch": "Web search", "WebFetch": "Reading a page", "Bash": "Terminal"}.get(tool_name, tool_name)


def effort_of(steps: int) -> str:
    """No tools yet: easy. One or two tool calls: normal. Three or more: hard."""
    return "easy" if steps == 0 else "normal" if steps <= 2 else "hard"


def stable_prefix(prev: str, new: str) -> int:
    """How many words at the start of `new` also started `prev` (those are unlikely to change)."""
    a, b = prev.split(), new.split()
    n = 0
    while n < min(len(a), len(b)) and a[n].lower().strip(".,!?") == b[n].lower().strip(".,!?"):
        n += 1
    return n


@dataclass
class LiveState:
    mode: str = "hidden"            # hidden | listening | thinking | responding | waiting
    you: str = ""
    stable_words: int = 0           # words of `you` that are settled (the rest shows grey)
    status: str = ""                # thinking line, or the question while waiting
    tool: str = ""                  # the tool it's using now ("Gmail · search threads")
    steps: int = 0                  # tool calls this turn
    effort: str = "easy"            # easy | normal | hard (from steps): the bars and menu bar icon speed up
    reply: list[str] = field(default_factory=list)
    started: float = 0.0            # when listening began (the timer)
    finished: float = 0.0           # when it finished talking (fades 90 s later unless you act first)
    seq: int = 0                    # bumps on every change


class LiveFeed:
    def __init__(self, on_change: Callable[[LiveState], None] | None = None, enabled: bool = True):
        self.on_change = on_change or (lambda s: None)
        self.enabled = enabled
        self._lock = threading.Lock()
        self.state = LiveState()

    def _set(self, **kw) -> None:
        with self._lock:
            self.state = replace(self.state, seq=self.state.seq + 1, **kw)
            snap = self.state
        if self.enabled:
            self.on_change(snap)

    # -- the voice loop --------------------------------------------------------------------------------
    def listening(self) -> None:
        self._set(mode="listening", you="", stable_words=0, status="", reply=[], started=time.time(), finished=0.0,
                  tool="", steps=0, effort="easy")

    def partial(self, text: str | None) -> None:
        if not text or self.state.mode != "listening":
            return
        self._set(you=text, stable_words=stable_prefix(self.state.you, text))

    def heard(self, text: str) -> None:
        """Final transcript: Orbit starts thinking."""
        self._set(mode="thinking", you=text, stable_words=len(text.split()), status="Thinking…", reply=[],
                  tool="", steps=0, effort="easy")

    def tool(self, name: str) -> None:
        if self.state.mode in ("thinking", "responding"):
            steps = self.state.steps + 1
            self._set(status=friendly(name) if self.state.mode == "thinking" else self.state.status,
                      tool=tool_label(name), steps=steps, effort=effort_of(steps))

    def sentence(self, text: str) -> None:
        """A sentence of hers starts playing (also news from background tasks while idle)."""
        if not text.strip():
            return
        s = self.state
        if s.mode in ("thinking", "responding") and not s.finished:
            self._set(mode="responding", reply=s.reply + [text.strip()], finished=0.0)
        elif s.mode in ("hidden", "done") or s.finished:  # news after the turn ended: not glued onto that turn
            self._set(mode="responding", you="", reply=[text.strip()], finished=0.0)
        elif s.mode == "waiting":
            pass  # the question card shows it

    def waiting(self, question: str) -> None:
        """It needs a yes or no (the confirm card has the details). Your request stays on screen.
        A question from a background task while no turn is going shows on its own, not under the last request."""
        s = self.state
        if s.mode not in ("listening", "waiting"):
            in_turn = s.mode in ("thinking", "responding") and not s.finished
            self._saved = (s.you, s.reply) if in_turn else ("", [])
            self._in_turn = in_turn
        you, reply = getattr(self, "_saved", (s.you, []))
        # finished=0: a stale "finished" from the last turn made the window fade on the next tick (it flashed
        # up for a split second during background tasks' questions).
        self._set(mode="waiting", you=you, stable_words=len(you.split()), status=question, reply=reply,
                  finished=0.0)

    def resume(self, status: str) -> None:
        """The question was answered: back to your request. status "" = it said no / won't do it.
        After a background task's question nothing else ends the turn, so the window lingers and fades."""
        you, reply = getattr(self, "_saved", (self.state.you, []))
        self._saved = (you, reply)
        end = 0.0 if getattr(self, "_in_turn", True) else time.time()
        self._set(mode="thinking", you=you, stable_words=len(you.split()), status=status, reply=[], finished=end)

    def done(self) -> None:
        """It finished: the answer stays (90 s, or until a new request or Esc), then fades (the panel decides,
        hover keeps it)."""
        s = self.state
        if s.mode in ("responding", "thinking", "waiting"):
            self._set(mode="responding" if s.reply else "hidden", finished=time.time(), tool="")

    def idle(self) -> None:
        """Its speech queue ran empty. Only ends news/announcements on its own (a turn ends with done())."""
        if self.state.mode == "responding" and not self.state.you and not self.state.finished:
            self._set(finished=time.time())

    def cancel(self) -> None:
        self._set(mode="hidden", finished=0.0)
