"""Media: Spotify control and Shortcuts."""

from __future__ import annotations

import re
import threading
from urllib.parse import quote

from . import macos
from .macos import ActionError
from .registry import tool

_SPOTIFY = {
    "play": "play",
    "pause": "pause",
    "next": "next track",
    "skip": "next track",
    "previous": "previous track",
}


_ACTIONS = ["play", "pause", "skip", "next", "previous", "search", "now_playing", "queue", "like", "playlist",
            "shuffle_on", "shuffle_off", "my_playlists", "recently_played", "top_artists"]
# Set while Claude itself calls this tool, so "play X" never hands the request back to Claude.
CALLER = threading.local()


@tool(
    "Spotify: play any song, artist, album or playlist (action play + query), pause, play with no query "
    "(resume), next (skip), previous, queue a song, like the current song, play one of the user's playlists "
    "(action playlist + query; 'liked songs' is their Liked Songs), shuffle_on/shuffle_off, now_playing "
    "(what's playing), my_playlists (list their playlists), recently_played, top_artists. "
    "Example: 'play Blinding Lights by The Weeknd', 'skip this song', 'play my liked songs', 'name my playlists'.",
    {
        "action": {"type": "string", "enum": _ACTIONS},
        "query": {"type": "string", "description": "Song, artist, album or playlist (play, search, queue, playlist)"},
    },
    required=["action"],
)
def spotify_control(action: str, query: str = "") -> str:
    query = (query or "").strip()
    if action in ("search", "queue", "playlist") and not query:
        raise ActionError("Tell me what to look for on Spotify")
    from .. import spotify

    if macos.DRY_RUN:  # evals and tests never touch the real Spotify account
        return _spotify_fallback(action, query)
    try:
        api = spotify.client()
    except spotify.NotConnected:
        return _spotify_fallback(action, query)
    return {
        "play": lambda: api.play(query) if query else api.resume(),
        "search": lambda: api.play(query),
        "queue": lambda: api.queue(query),
        "playlist": lambda: api.play_playlist(query),
        "pause": api.pause,
        "next": api.next,
        "skip": api.next,
        "previous": api.previous,
        "like": api.like,
        "shuffle_on": lambda: api.shuffle(True),
        "shuffle_off": lambda: api.shuffle(False),
        "now_playing": api.now_playing,
        "my_playlists": api.list_playlists,
        "recently_played": api.recently_played,
        "top_artists": api.top_artists,
    }[action]()


@tool(
    "Spotify playlists the user owns: create (a new playlist, optionally filled with songs), add (songs to one of "
    "their playlists), add_current (the song playing now), rename. Songs are 'title artist' strings; pick real, "
    "specific songs yourself (e.g. for 'top ten house songs' list ten actual tracks). "
    "Example: 'make a playlist called Gym with ten house classics', 'add this song to Chill'.",
    {
        "action": {"type": "string", "enum": ["create", "add", "add_current", "rename"]},
        "playlist": {"type": "string", "description": "Name of the new playlist (create) or of an existing one"},
        "songs": {"type": "array", "items": {"type": "string"}, "description": "'title artist' for each song"},
        "new_name": {"type": "string", "description": "New name (rename)"},
        "description": {"type": "string", "description": "Playlist description (create, optional)"},
    },
    required=["action", "playlist"],
)
def spotify_playlist(action: str, playlist: str, songs: list | None = None, new_name: str = "",
                     description: str = "") -> str:
    from .. import spotify

    songs = [str(s) for s in (songs or []) if str(s).strip()]
    if action == "add" and not songs:
        raise ActionError("Tell me which songs to add")
    if action == "rename" and not new_name.strip():
        raise ActionError("Tell me the new name")
    if macos.DRY_RUN:
        return f"(dry run) Spotify playlist {action}: {playlist} ({len(songs)} songs)"
    try:
        api = spotify.client()
    except spotify.NotConnected:
        raise ActionError(spotify.NOT_CONNECTED) from None
    return {
        "create": lambda: api.create_playlist(playlist, songs, description),
        "add": lambda: api.add_to_playlist(playlist, songs),
        "add_current": lambda: api.add_current_to_playlist(playlist),
        "rename": lambda: api.rename_playlist(playlist, new_name),
    }[action]()


def _spotify_fallback(action: str, query: str) -> str:
    """Without the Web API login: AppleScript for the basics, Claude or Spotify's search page for the rest."""
    from .. import spotify

    if action in ("search", "play", "playlist") and query:
        from . import claude

        if action != "search" and claude.available() and not getattr(CALLER, "claude", False):
            # Claude finds the exact track or playlist and plays it (spotify_play_uri).
            return claude.delegate(f"Play {query} on Spotify")
        macos.run(["open", f"spotify:search:{quote(query)}"])
        return f"Showing Spotify results for {query}."
    if action in ("queue", "like", "my_playlists", "recently_played", "top_artists"):
        if macos.DRY_RUN:
            return f"(dry run) Spotify {action}"
        raise ActionError(spotify.NOT_CONNECTED)
    if action == "now_playing":
        if macos.DRY_RUN:
            macos.osascript('tell application "Spotify" to name of current track')
            return "Nothing is playing."
        out = macos.osascript(
            'tell application "Spotify" to (name of current track) & " by " & (artist of current track)'
        )
        return f"Playing {out}." if out.strip() != "by" else "Nothing is playing."
    if action in ("shuffle_on", "shuffle_off"):
        macos.osascript(f'tell application "Spotify" to set shuffling to {str(action == "shuffle_on").lower()}')
        return "Shuffle on." if action == "shuffle_on" else "Shuffle off."
    macos.osascript(f'tell application "Spotify" to {_SPOTIFY[action]}')
    return {"play": "Playing.", "pause": "Paused.", "next": "Skipped.", "skip": "Skipped.", "previous": "Went back."}[action]


def list_shortcuts() -> list[str]:
    if macos.DRY_RUN:
        return []
    return [s for s in macos.run(["shortcuts", "list"]).splitlines() if s.strip()]


@tool(
    "Run one of the user's saved Shortcuts by name. Example: 'run the shortcut Focus Mode'.",
    {"name": {"type": "string", "description": "Exact or close name of the Shortcut"}},
)
def run_shortcut(name: str) -> str:
    if not macos.DRY_RUN:
        names = list_shortcuts()
        match = next((s for s in names if s.lower() == name.strip().lower()), None)
        if match is None:
            raise ActionError(f"There is no Shortcut called {name}")
        name = match
    out = macos.run(["shortcuts", "run", name], timeout=60)
    return f"Ran {name}." + (f" It said: {out[:200]}" if out else "")


_SPOTIFY_URI = re.compile(r"^spotify:(track|album|playlist|artist|episode|show):[A-Za-z0-9]{22}$")
_SPOTIFY_URL = re.compile(r"^https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist|episode|show)/([A-Za-z0-9]{22})")


def spotify_uri(value: str) -> str:
    """Accept spotify:track:ID or an open.spotify.com link; return the spotify: URI. Raises ActionError."""
    value = (value or "").strip()
    m = _SPOTIFY_URL.match(value)
    if m:
        value = f"spotify:{m.group(1)}:{m.group(2)}"
    if not _SPOTIFY_URI.match(value):
        raise ActionError("That isn't a Spotify track, album, playlist or artist link")
    return value


def spotify_play_uri(uri: str) -> str:
    """Play a Spotify URI in the Spotify app (used by Claude, not offered to the local model)."""
    uri = spotify_uri(uri)
    macos.osascript(f'tell application "Spotify" to play track "{uri}"')
    return "Playing it on Spotify."
