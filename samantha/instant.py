"""The instant lane: a few very common commands are done directly, without any language model.

Returns a ToolCall (or a special "stop") for things like "pause", "skip", "volume 30",
"what time is it", so they take well under a second.
"""

from __future__ import annotations

import re

from .tools import ToolCall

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


def match(text: str):
    """ToolCall, the string "stop", or None (send it to the guard)."""
    t = text.strip()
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
