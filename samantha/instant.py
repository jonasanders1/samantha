"""The instant lane: a few very common commands are done directly, without any language model.

Returns a ToolCall (or a special "stop") for things like "pause", "skip", "volume 30",
"what time is it", so they take well under a second.

It also knows a few things to do in the app in front (a UiCall, run by run_ui()):

    scroll up|down [N] / a bit / a lot      ui_scroll (N notches of 3 lines; default 5 lines)
    again / a little more                   within 15 s of a scroll: the same scroll, or half of it
    next tab | previous tab                 ui_key ctrl+tab | ctrl+shift+tab
    zoom in | zoom out                      ui_key cmd+= | cmd+-
    press cmd+t / press return              ui_key (a real key chord only: "press send" goes to Claude)
    type <text> / type "<text>"             ui_type (unquoted only when it doesn't read like a task)
    open <App>                              ui_open, only for an app that is installed under that name
    open <domain or URL>                    open_url (a ToolCall)

UI steps go through the same risk gate as Claude's ui_ tools (uiax.risk): "press return" in a chat app still
asks. Anything longer or vaguer ("open the deck and...", "type a reply to Anna") returns None and goes to Claude.
The grammar and the strictness rules are adapted from Freefall's src/freefall/instant.py
(https://github.com/walidboulanouar/freefall, MIT License, Copyright (c) 2026 Freefall contributors).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from .tools import ToolCall


@dataclass
class UiCall:
    """A step in the app in front, done with the same uiax helper as Claude's ui_ tool of that name."""
    tool: str                       # ui_scroll | ui_key | ui_type | ui_open
    args: dict = field(default_factory=dict)

_NUM = {"zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
        "eighty": 80, "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100, "max": 100, "maximum": 100}
_P = r"^\s*(?:please\s+)?(?:can you\s+)?"
_E = r"(?:\s+please)?\s*[.!?]?\s*$"

RULES: list[tuple[re.Pattern, object]] = [
    (re.compile(_P + r"(?:stop|be quiet|shut up|quiet|silence|never ?mind|cancel( that)?)" + _E, re.I), "stop"),
    (re.compile(_P + r"(?:pause|stop)(?: the)? (?:music|song|spotify|playback)" + _E + r"|" + _P + r"pause" + _E, re.I),
     ToolCall("spotify_control", {"action": "pause"})),
    (re.compile(_P + r"(?:resume|unpause|continue)(?: the)?(?: music| playback| song)?" + _E + r"|"
                + _P + r"play(?: the)? music" + _E, re.I), ToolCall("spotify_control", {"action": "play"})),
    (re.compile(_P + r"(?:skip|next)(?: (?:this|the))?(?: song| track)?" + _E + r"|" + _P + r"next song" + _E, re.I),
     ToolCall("spotify_control", {"action": "next"})),
    (re.compile(_P + r"(?:previous|go back|last)(?: (?:song|track))?" + _E, re.I),
     ToolCall("spotify_control", {"action": "previous"})),
    (re.compile(_P + r"(?:what(?:'s| is)(?: this)? (?:song|playing)|what song is (?:this|playing))" + _E, re.I),
     ToolCall("spotify_control", {"action": "now_playing"})),
    (re.compile(_P + r"(?:mute|mute the (?:sound|volume|mac))" + _E, re.I), ToolCall("set_volume", {"level": 0})),
    (re.compile(_P + r"what(?:'s| is) the time|what time is it" + _E, re.I), ToolCall("get_time_or_date", {})),
    (re.compile(_P + r"(?:what(?:'s| is) (?:the )?(?:date|day)(?: today)?|what day is it)" + _E, re.I),
     ToolCall("get_time_or_date", {})),
]
_VOLUME = re.compile(_P + r"(?:set (?:the )?)?volume(?: to)? (\d{1,3}|[a-z ]+?)(?: percent| %)?" + _E, re.I)


def match(text: str, now: float | None = None):
    """ToolCall, UiCall, the string "stop", or None (send it to the guard)."""
    t = text.strip()
    ui = match_ui(t, now)
    if ui is not None:
        return ui
    if len(t) > 60:
        return None
    m = _VOLUME.match(t)
    if m:
        raw = m.group(1).strip().lower()
        level = int(raw) if raw.isdigit() else _NUM.get(raw)
        if level is not None and 0 <= level <= 100:
            return ToolCall("set_volume", {"level": level})
    for rx, action in RULES:
        if rx.match(t):
            return action
    return None


# -- in the app in front ------------------------------------------------------------------------------------------
REPEAT_WINDOW_S = 15.0
DEFAULT_LINES = 5
NOTCH_LINES = 3
MAX_LINES = 60
MAX_TYPE_CHARS = 200
MAX_APP_WORDS = 4

_last_scroll: list = [None]      # (monotonic time, direction, lines) of the last scroll that ran

# Words that make a phrase a task for Claude rather than an instant command (from Freefall).
_TASKY = re.compile(r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b"
                    r"|[,;:!?]", re.I)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_POLITE = re.compile(r"^(?:(?:hey\s+)?samantha[,\s]+|please\s+|can you\s+|could you\s+|would you\s+)+", re.I)
_PLEASE_END = re.compile(r"[,\s]+please$", re.I)
_WORDNUM = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "twenty": 20}
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,2}|" + "|".join(_WORDNUM) + r")(?:\s+(times|notches|steps|lines?))?"
    r"|\s+(a\s+little\s+bit|a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$", re.I)
_REPEAT = re.compile(r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
                     r"|((?:a\s+)?(?:little|tiny|bit)(?:\s+bit)?\s+more))$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_KEY_WORDS = {"enter": "return", "escape": "escape", "esc": "escape", "space": "space", "spacebar": "space",
              "backspace": "delete", "delete": "delete", "tab": "tab", "return": "return", "home": "home",
              "end": "end", "page up": "pageup", "page down": "pagedown", "up arrow": "up", "down arrow": "down",
              "left arrow": "left", "right arrow": "right", "up": "up", "down": "down", "left": "left",
              "right": "right", "plus": "=", "equals": "=", "minus": "-"}
_URL = re.compile(r"^(?:https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:[/?#]\S*)?)$", re.I)


def _clean(text: str) -> str:
    s = _POLITE.sub("", text.strip().replace("’", "'"))
    s = _PLEASE_END.sub("", s.rstrip(" .!"))
    return s.rstrip(" .!").strip()


def _quoted(s: str) -> str | None:
    s = s.strip()
    for a, b in (('"', '"'), ("'", "'"), ("“", "”"), ("“", "“")):
        if len(s) >= 2 and s[0] == a and s[-1] == b:
            return s[1:-1]
    return None


def _num(word: str) -> int:
    return int(word) if word.isdigit() else _WORDNUM[word.lower()]


def chord(spoken: str) -> str | None:
    """'cmd+t', 'command shift t', 'the return key', 'enter' -> 'cmd+t' (uiax's names); None if it isn't a key
    chord (one key, any modifiers)."""
    from .uiax import KEYCODES, _MODS

    c = re.sub(r"^the\s+", "", spoken.strip().lower())
    c = re.sub(r"\s+keys?$", "", c).strip()
    for words, key in sorted(_KEY_WORDS.items(), key=lambda kv: -len(kv[0])):
        c = re.sub(rf"(?<![\w+]){re.escape(words)}$", key, c)
    parts = [p for p in re.split(r"\s*\+\s*|\s+", c) if p]
    if not parts or len(parts) > 5:
        return None
    mods = [_MODS[p] for p in parts[:-1] if p in _MODS]
    if len(mods) != len(parts) - 1:
        return None
    key = _KEY_WORDS.get(parts[-1], parts[-1])
    if key not in KEYCODES:
        return None
    return "+".join(dict.fromkeys(mods)) + ("+" if mods else "") + key


_apps_cache: list = [0.0, {}]


def installed_app(name: str, apps: dict[str, str] | None = None) -> str | None:
    """The installed app called exactly `name` (any case, an alias like "chrome", or with the spaces dropped), or
    None. Never a near match: "open the Atlas deck" must go to Claude, not open some other app."""
    from .tools.apps import ALIASES, installed_apps

    if apps is None:
        if time.monotonic() - _apps_cache[0] > 60:
            _apps_cache[:] = [time.monotonic(), installed_apps()]
        apps = _apps_cache[1]
    n = re.sub(r"\s+", " ", name.strip().lower())
    if n in ALIASES and ALIASES[n].lower() in apps:
        return apps[ALIASES[n].lower()]
    if n in apps:
        return apps[n]
    squashed = {k.replace(" ", ""): v for k, v in apps.items()}
    return squashed.get(n.replace(" ", ""))


def _open(rest: str, apps):
    q = _quoted(rest)
    target = (q if q is not None else rest).strip()
    addr = re.sub(r"\s+dot\s+", ".", target, flags=re.I)
    if not re.search(r"\.app$", addr, re.I) and " " not in addr and _URL.match(addr):
        return ToolCall("open_url", {"url": addr})
    name = re.sub(r"^(the|my)\s+", "", target, flags=re.I)
    name = re.sub(r"(\s+(app|application)|\.app)$", "", name, flags=re.I).strip()
    if (not name or len(name.split()) > MAX_APP_WORDS or _TASKY.search(name) or _ARTICLE.match(name)
            or not re.fullmatch(r"[\w .&+'-]+", name)):
        return None
    real = installed_app(name, apps)
    return UiCall("ui_open", {"app": real}) if real else None


def match_ui(text: str, now: float | None = None, apps: dict[str, str] | None = None):
    """The UiCall (or open_url ToolCall) for a short command in the app in front, or None."""
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 20:
        return None
    s = _clean(text)
    low = s.lower()
    verb, _, rest = s.partition(" ")
    verb, rest = verb.lower(), rest.strip()

    if verb == "type" and rest:
        q = _quoted(rest)
        body = q if q is not None else rest
        if q is None and (_ARTICLE.match(body) or _TASKY.search(body)):
            return None  # "type a reply to Anna" is a task; quote it to type it as it is
        if not body or len(body) > MAX_TYPE_CHARS or not body.isprintable():
            return None
        return UiCall("ui_type", {"text": body})
    if len(s) > 60:
        return None
    if verb == "open" and rest:
        return _open(rest, apps)
    if m := _SCROLL.match(low):
        lines = DEFAULT_LINES
        if m.group(2):
            n = _num(m.group(2))
            lines = n if (m.group(3) or "").startswith("line") else n * NOTCH_LINES
        elif m.group(4):
            w = m.group(4)
            lines = 15 if "lot" in w else DEFAULT_LINES if w == "more" else 2
        if not 1 <= lines <= MAX_LINES:
            return None
        return UiCall("ui_scroll", {"direction": m.group(1), "amount": lines})
    if (m := _REPEAT.match(low)) and _last_scroll[0] is not None:
        at, direction, lines = _last_scroll[0]
        if 0 <= (time.monotonic() if now is None else now) - at <= REPEAT_WINDOW_S:
            return UiCall("ui_scroll", {"direction": direction,
                                        "amount": max(1, round(lines / 2)) if m.group(2) else lines})
        return None
    if m := _TAB.match(low):
        return UiCall("ui_key", {"keys": "ctrl+tab" if m.group(1) == "next" else "ctrl+shift+tab"})
    if m := _ZOOM.match(low):
        return UiCall("ui_key", {"keys": "cmd+=" if m.group(1) == "in" else "cmd+-"})
    if verb == "press" and rest and (c := chord(rest)):
        return UiCall("ui_key", {"keys": c})
    return None


def remember_scroll(direction: str, lines: int, now: float | None = None) -> None:
    _last_scroll[0] = (time.monotonic() if now is None else now, direction, int(lines))


def run_ui(call: UiCall, app: str | None = None) -> str:
    """Do the step in `app` (default: the app in front) with uiax, in the current mode (background: keys go to
    that app's process and the mouse doesn't move; watch: as Claude's ui_ tools do). No yes/no here: the caller
    asks first when uiax.risk says so."""
    from . import hidden, uiax

    a = dict(call.args)
    if call.tool == "ui_open":
        return uiax.open_app(a["app"])
    if app is None:
        try:
            app = uiax.frontmost()[1]
        except Exception:
            app = None
    if call.tool == "ui_scroll":
        res = uiax.scroll(a["direction"], int(a["amount"]), app_name=app)
        remember_scroll(a["direction"], int(a["amount"]))
        return res
    if call.tool == "ui_key":
        return uiax.type_keys(a["keys"], app)
    if call.tool == "ui_type":
        no = hidden.refuse_typing(a["text"])
        return no or uiax.type_text(a["text"], app)
    raise ValueError(f"unknown instant step {call.tool}")
