"""Spotify Web API: search and play anything, queue, like, playlists, shuffle.

One-time login: `python -m samantha.spotify_auth` (needs spotify.client_id in
config.yaml). The refresh token lives in the macOS Keychain (service
"samantha-spotify"); access tokens are refreshed automatically.

Notes on the API as of 2026: search returns at most 10 items per type, library
saves go through PUT /me/library with Spotify URIs, and apps in Development Mode
only work for the owner (Premium required) plus a few allow-listed users.
"""

from __future__ import annotations

import difflib
import random
import re
import subprocess
import threading
import time
from typing import Any, Callable

import requests
import yaml

from .config import CONFIG, ROOT
from .tools.macos import ActionError

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
KEYCHAIN_SERVICE = "samantha-spotify"
SCOPES = (
    "user-read-playback-state user-modify-playback-state user-read-currently-playing "
    "playlist-read-private playlist-modify-private playlist-modify-public user-library-read user-library-modify "
    "user-read-recently-played user-top-read"
)
RECONNECT = "Spotify needs one more permission for that. Click Connect Spotify in the Samantha menu and press Agree."
LIKED = re.compile(r"^(?:(?:all\s+)?(?:of\s+)?my\s+|the\s+)?(?:liked|saved|favou?rite|loved)(?:\s+(?:songs?|tracks?|music))?"
                   r"(?:\s+(?:playlist|albums?|collection|list))?$|^my\s+(?:likes|favou?rites)$", re.I)
NOT_CONNECTED = "Spotify isn't connected yet. Click Connect Spotify in the Samantha menu once."


class NotConnected(ActionError):
    """No client ID or no stored login: callers fall back to AppleScript."""


# -- Keychain -----------------------------------------------------------------
def keychain_get(account: str, run: Callable = subprocess.run) -> str | None:
    proc = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
               capture_output=True, text=True)
    return (proc.stdout.strip() or None) if proc.returncode == 0 else None


def keychain_set(account: str, secret: str, run: Callable = subprocess.run) -> None:
    proc = run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", account,
                "-l", "Samantha Spotify login", "-w", secret], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Couldn't save the Spotify login in the Keychain: {proc.stderr.strip()}")


# -- Client -------------------------------------------------------------------
def client_id() -> str:
    cid = str((CONFIG.get("spotify") or {}).get("client_id") or "").strip()
    if not cid:
        # Added after Samantha started? Read it fresh so no restart is needed (the owner's file, then the repo's).
        from .config import user_config_path

        for path in (user_config_path(), ROOT / "config.yaml"):
            try:
                fresh = yaml.safe_load(path.read_text()) or {}
            except (OSError, yaml.YAMLError):
                continue
            cid = str((fresh.get("spotify") or {}).get("client_id") or "").strip()
            if cid:
                break
    return cid


class Spotify:
    def __init__(self, cid: str, session: Any = None, keychain: tuple[Callable, Callable] | None = None,
                 opener: Callable[[], None] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.cid = cid
        self.http = session or requests.Session()
        self._kc_get, self._kc_set = keychain or (keychain_get, keychain_set)
        self._open_app = opener or (lambda: subprocess.run(["open", "-g", "-a", "Spotify"], capture_output=True))
        self._sleep = sleep
        self._token: str | None = None
        self._expires = 0.0
        self._lock = threading.Lock()

    # Auth
    def connected(self) -> bool:
        return bool(self.cid and (self._token or self._kc_get(self.cid)))

    def access_token(self, force: bool = False) -> str:
        with self._lock:
            if self._token and not force and time.time() < self._expires - 60:
                return self._token
            refresh = self._kc_get(self.cid) if self.cid else None
            if not refresh:
                raise NotConnected(NOT_CONNECTED)
            r = self.http.post(f"{ACCOUNTS}/api/token", data={
                "grant_type": "refresh_token", "refresh_token": refresh, "client_id": self.cid}, timeout=10)
            if r.status_code in (400, 401):
                raise NotConnected("The Spotify login expired. Click Connect Spotify in the Samantha menu to connect again.")
            r.raise_for_status()
            data = r.json()
            self._token = data["access_token"]
            self.scope = data.get("scope", "")
            self._expires = time.time() + float(data.get("expires_in", 3600))
            if data.get("refresh_token") and data["refresh_token"] != refresh:
                self._kc_set(self.cid, data["refresh_token"])  # Spotify may rotate it
            return self._token

    def api(self, method: str, path: str, params: dict | None = None, json: Any = None) -> Any:
        last = 0
        for attempt in range(3):
            token = self.access_token(force=last == 401)
            try:
                r = self.http.request(method, API + path, params=params, json=json, timeout=10,
                                      headers={"Authorization": f"Bearer {token}"})
            except requests.RequestException as e:
                raise ActionError("I couldn't reach Spotify") from e
            last = r.status_code
            if r.status_code == 401:
                continue
            if r.status_code == 429 and attempt < 2:
                self._sleep(min(float(r.headers.get("Retry-After", 1)), 3))
                continue
            break
        if r.status_code in (200, 201, 202, 204):
            try:  # player commands may answer 200 with an empty or non-JSON body
                return r.json() if r.content else None
            except ValueError:
                return None
        reason = _error_reason(r)
        if r.status_code == 404 and "device" in reason.lower():
            raise NoDevice(reason)
        if r.status_code == 403 and "premium" in reason.lower():
            raise ActionError("Spotify needs a Premium account for that")
        if r.status_code in (401, 403) and "scope" in reason.lower():
            raise ActionError(RECONNECT)
        raise ActionError(f"Spotify said: {reason}" if reason else f"Spotify error {r.status_code}")

    # Devices
    def ensure_device(self) -> str | None:
        """Return a device id to play on when nothing is active (opening the Spotify app if needed)."""
        for i in range(10):
            devices = (self.api("GET", "/me/player/devices") or {}).get("devices", [])
            if any(d.get("is_active") for d in devices):
                return None
            usable = [d for d in devices if not d.get("is_restricted")]
            if usable:
                computer = [d for d in usable if d.get("type") == "Computer"]
                return (computer or usable)[0]["id"]
            if i == 0:
                self._open_app()
            self._sleep(1.0)
        raise ActionError("I couldn't find a Spotify device. Open Spotify and try again")

    def _player(self, method: str, path: str, params: dict | None = None, json: Any = None) -> None:
        params = dict(params or {})
        try:
            self.api(method, path, params=params, json=json)
        except NoDevice:
            device = self.ensure_device()
            if device:
                params["device_id"] = device
            self.api(method, path, params=params, json=json)

    # Search
    def search(self, query: str, kind: str | None = None) -> dict:
        kind, query = _kind_hint(query, kind)
        types = [kind] if kind else ["track", "artist", "album", "playlist"]
        data = self.api("GET", "/search", params={"q": query, "type": ",".join(types), "limit": 5}) or {}
        found = {t: [x for x in (data.get(t + "s") or {}).get("items", []) if x] for t in types}
        best = pick_best(query, found, kind)
        if not best:
            raise ActionError(f"I couldn't find {query} on Spotify")
        return best

    # Actions
    def play(self, query: str, kind: str | None = None) -> str:
        if is_liked(query):
            return self.play_liked()
        item = self.search(query, kind)
        if item["type"] == "track":
            self._player("PUT", "/me/player/play", json={"uris": [item["uri"]]})
        else:
            self._player("PUT", "/me/player/play", json={"context_uri": item["uri"]})
        return f"Playing {describe(item)}."

    def queue(self, query: str) -> str:
        item = self.search(query, "track")
        self._player("POST", "/me/player/queue", params={"uri": item["uri"]})
        return f"Added {describe(item)} to the queue."

    def my_playlists(self) -> list[dict]:
        items, url = [], "/me/playlists"
        params: dict | None = {"limit": 50}
        while url and len(items) < 200:
            page = self.api("GET", url, params=params) or {}
            items += [p for p in page.get("items", []) if p]
            nxt = page.get("next")
            url, params = (nxt.replace(API, ""), None) if nxt else (None, None)
        return items

    def play_playlist(self, name: str) -> str:
        name = re.sub(r"^(?:my|the)\s+|\s+(?:playlist|on spotify)$", "", name.strip(), flags=re.I).strip()
        if is_liked(name):
            return self.play_liked()
        match = _closest(name, self.my_playlists(), key=lambda p: p.get("name", ""))
        if match is None:  # not one of theirs: only a public playlist with (almost) that exact name
            data = self.api("GET", "/search", params={"q": name, "type": "playlist", "limit": 5}) or {}
            public = [p for p in (data.get("playlists") or {}).get("items", []) if p]
            match = _closest(name, public, key=lambda p: p.get("name", ""))
            if match is None:
                raise ActionError(f"I couldn't find a playlist called {name}")
            self._player("PUT", "/me/player/play", json={"context_uri": match["uri"]})
            return f"Playing the playlist {match['name']}."
        self._player("PUT", "/me/player/play", json={"context_uri": match["uri"]})
        return f"Playing your playlist {match['name']}."

    def saved_tracks(self, limit: int = 50) -> list[dict]:
        for path, params in (("/me/tracks", {"limit": limit}), ("/me/library", {"limit": limit, "type": "track"})):
            try:
                data = self.api("GET", path, params=params) or {}
            except ActionError as e:
                if str(e) == RECONNECT:
                    raise
                continue
            tracks = [(x.get("track") or x.get("item") or x) for x in data.get("items", []) if x]
            tracks = [t for t in tracks if t and str(t.get("uri", "")).startswith("spotify:track:")]
            if tracks:
                return tracks
        return []

    def play_liked(self, shuffle: bool = False) -> str:
        """Liked Songs is the saved-tracks collection, not a playlist."""
        me = self.api("GET", "/me") or {}
        try:
            if not me.get("id"):
                raise ActionError("no user id")
            self._player("PUT", "/me/player/play", json={"context_uri": f"spotify:user:{me['id']}:collection"})
        except ActionError as e:
            if str(e) == RECONNECT:
                raise
            tracks = self.saved_tracks()
            if not tracks:
                raise ActionError("I couldn't load your Liked Songs") from e
            uris = [t["uri"] for t in tracks]
            if shuffle:
                random.shuffle(uris)
            self._player("PUT", "/me/player/play", json={"uris": uris})
        return "Playing your Liked Songs."

    def list_playlists(self) -> str:
        names = [_speakable(p.get("name", "")) for p in self.my_playlists()]
        names = [n for n in names if n]
        if not names:
            return "You don't have any playlists."
        more = f", and {len(names) - 15} more" if len(names) > 15 else ""
        return f"You have {len(names)} playlists, plus Liked Songs: " + ", ".join(names[:15]) + more + "."

    def recently_played(self) -> str:
        items = (self.api("GET", "/me/player/recently-played", params={"limit": 10}) or {}).get("items", [])
        seen, out = set(), []
        for it in items:
            t = (it or {}).get("track") or {}
            d = describe(t)
            if t and d not in seen:
                seen.add(d)
                out.append(d)
        return ("Recently played: " + "; ".join(out[:6]) + ".") if out else "Nothing played recently."

    def top_artists(self) -> str:
        items = (self.api("GET", "/me/top/artists", params={"limit": 10, "time_range": "short_term"}) or {}).get("items", [])
        names = [a.get("name") for a in items if a and a.get("name")]
        return ("Your top artists lately: " + ", ".join(names[:8]) + ".") if names else "I don't have top artists for you yet."

    def resume(self) -> str:
        self._player("PUT", "/me/player/play")
        return "Playing."

    def pause(self) -> str:
        self.api("PUT", "/me/player/pause")
        return "Paused."

    def next(self) -> str:
        self._player("POST", "/me/player/next")
        return "Skipped."

    def previous(self) -> str:
        self._player("POST", "/me/player/previous")
        return "Went back."

    def shuffle(self, on: bool) -> str:
        self._player("PUT", "/me/player/shuffle", params={"state": "true" if on else "false"})
        return "Shuffle on." if on else "Shuffle off."

    def now_playing(self) -> str:
        data = self.api("GET", "/me/player/currently-playing")
        item = (data or {}).get("item")
        if not item:
            return "Nothing is playing."
        return f"{'Playing' if data.get('is_playing') else 'Paused on'} {describe(item)}."

    def like(self) -> str:
        item = (self.api("GET", "/me/player/currently-playing") or {}).get("item")
        if not item:
            raise ActionError("Nothing is playing to like")
        try:
            self.api("PUT", "/me/library", params={"uris": item["uri"]})
        except ActionError:
            self.api("PUT", "/me/tracks", params={"ids": item["id"]})  # pre-2026 endpoint
        return f"Saved {describe(item)} to your Liked Songs."


    # -- playlists you own ---------------------------------------------------
    def _find_own_playlist(self, name: str) -> dict:
        name = re.sub(r"^(?:my|the)\s+|\s+(?:playlist|on spotify)$", "", name.strip(), flags=re.I).strip()
        match = _closest(name, self.my_playlists(), key=lambda p: p.get("name", ""))
        if match is None:
            raise ActionError(f"I couldn't find a playlist of yours called {name}")
        return match

    def _track_uris(self, songs: list[str]) -> tuple[list[str], list[str]]:
        uris, missing = [], []
        for song in songs:
            song = (song or "").strip()
            if not song:
                continue
            try:
                uris.append(self.search(song, "track")["uri"])
            except ActionError:
                missing.append(song)
        return uris, missing

    def _add_uris(self, playlist_id: str, uris: list[str]) -> None:
        for i in range(0, len(uris), 100):
            chunk = uris[i:i + 100]
            try:
                self.api("POST", f"/playlists/{playlist_id}/items", json={"uris": chunk})
            except ActionError:
                self.api("POST", f"/playlists/{playlist_id}/tracks", json={"uris": chunk})  # older endpoint

    def create_playlist(self, name: str, songs: list[str] | None = None, description: str = "",
                        public: bool = False) -> str:
        name = (name or "").strip() or "Samantha mix"
        body = {"name": name, "public": public, "description": description or "Made by Samantha"}
        try:
            pl = self.api("POST", "/me/playlists", json=body)
        except ActionError:
            me = self.api("GET", "/me") or {}
            pl = self.api("POST", f"/users/{me.get('id')}/playlists", json=body)
        uris, missing = self._track_uris(songs or [])
        if uris:
            self._add_uris(pl["id"], uris)
        out = f"Made the playlist {_speakable(name)} with {len(uris)} song{'s' if len(uris) != 1 else ''}."
        return out + (f" I couldn't find {len(missing)} of them." if missing else "")

    def add_to_playlist(self, playlist: str, songs: list[str]) -> str:
        pl = self._find_own_playlist(playlist)
        uris, missing = self._track_uris(songs)
        if not uris:
            raise ActionError("I couldn't find those songs on Spotify")
        self._add_uris(pl["id"], uris)
        out = f"Added {len(uris)} song{'s' if len(uris) != 1 else ''} to {_speakable(pl['name'])}."
        return out + (f" I couldn't find {len(missing)}." if missing else "")

    def add_current_to_playlist(self, playlist: str) -> str:
        item = (self.api("GET", "/me/player/currently-playing") or {}).get("item")
        if not item:
            raise ActionError("Nothing is playing to add")
        pl = self._find_own_playlist(playlist)
        self._add_uris(pl["id"], [item["uri"]])
        return f"Added {describe(item)} to {_speakable(pl['name'])}."

    def rename_playlist(self, playlist: str, new_name: str) -> str:
        pl = self._find_own_playlist(playlist)
        self.api("PUT", f"/playlists/{pl['id']}", json={"name": new_name.strip()})
        return f"Renamed {_speakable(pl['name'])} to {_speakable(new_name)}."


class NoDevice(ActionError):
    pass


def _error_reason(r) -> str:
    try:
        err = r.json().get("error")
        return (err.get("reason") or err.get("message") or "") if isinstance(err, dict) else str(err or "")
    except Exception:
        return ""


# -- Matching -----------------------------------------------------------------
_KIND_WORDS = [
    ("playlist", re.compile(r"\b(?:the\s+)?playlist\b", re.I)),
    ("album", re.compile(r"\b(?:the\s+)?album\b", re.I)),
    ("artist", re.compile(r"^(?:(?:some\s+)?(?:songs?|music|tracks)\s+by|(?:the\s+)?artist)\s+", re.I)),
]


def _kind_hint(query: str, kind: str | None) -> tuple[str | None, str]:
    query = re.sub(r"\s+on\s+spotify\s*$", "", query.strip(), flags=re.I)
    if kind in ("track", "artist", "album", "playlist"):
        return kind, query
    for k, rx in _KIND_WORDS:
        if rx.search(query):
            stripped = rx.sub(" ", query).strip(" ,")
            if k != "artist":  # "the workout mix playlist" -> "workout mix"
                stripped = re.sub(r"^(?:the|my|a)\s+", "", stripped, flags=re.I)
            return k, re.sub(r"\s+", " ", stripped) or query
    return None, query


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", s.lower().replace("&", "and")).strip()


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _speakable(name: str) -> str:
    """Drop emoji and symbols so the voice doesn't read them out."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&'.,#-]", " ", name or "")).strip(" -")


def is_liked(query: str) -> bool:
    q = re.sub(r"\s+on\s+spotify$", "", (query or "").strip(" .!?"), flags=re.I)
    return bool(LIKED.match(q))


def _words_match(name: str, candidate: str) -> bool:
    """Every word the user said appears (allowing small mishearings) in the playlist name."""
    have = _norm(candidate).split()
    return all(any(difflib.SequenceMatcher(None, w, h).ratio() >= 0.8 for h in have) for w in _norm(name).split())


def _closest(name: str, items: list[dict], key: Callable[[dict], str], cutoff: float = 0.85) -> dict | None:
    """Strict: a near-exact name, or a name containing every spoken word. "liked songs" never matches "Vibe songs"."""
    scored = []
    for x in items:
        cand = key(x)
        if not _norm(cand):
            continue
        score = 1.0 if _norm(name) == _norm(cand) else _ratio(name, cand)
        if score >= cutoff or (_words_match(name, cand) and score >= 0.5):
            scored.append((score, x))
    return max(scored, key=lambda s: s[0])[1] if scored else None


def pick_best(query: str, found: dict[str, list[dict]], kind: str | None = None) -> dict | None:
    """Pick what the user most likely meant. Spotify's own ranking wins, except that a query that *is* an
    artist's name ("play Eminem") plays the artist rather than one of their songs."""
    if kind:
        items = found.get(kind) or []
        return items[0] if items else None
    artists = found.get("artist") or []
    if artists and _ratio(query, artists[0].get("name", "")) >= 0.85:
        return artists[0]
    for t in ("track", "album", "playlist", "artist"):
        if found.get(t):
            return found[t][0]
    return None


def describe(item: dict) -> str:
    name = item.get("name", "it")
    if item.get("type") in ("track", "album"):
        artists = ", ".join(a.get("name", "") for a in (item.get("artists") or [])[:2])
        return f"{name} by {artists}" if artists else name
    if item.get("type") == "playlist":
        return f"the playlist {name}"
    return name


# -- Shared instance ----------------------------------------------------------
_CLIENT: Spotify | None = None


def client() -> Spotify:
    """The shared client. Raises NotConnected when there is no client ID or login yet."""
    global _CLIENT
    cid = client_id()
    if not cid:
        raise NotConnected(NOT_CONNECTED)
    if _CLIENT is None or _CLIENT.cid != cid:
        _CLIENT = Spotify(cid)
    if not _CLIENT.connected():
        raise NotConnected(NOT_CONNECTED)
    return _CLIENT
