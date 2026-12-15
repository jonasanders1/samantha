"""Spotify Web API client and spotify_control routing, with mocked HTTP and Keychain."""

from __future__ import annotations

import json as jsonlib

import pytest

from samantha import spotify, spotify_auth
from samantha.tools import ToolCall, dispatch, macos
from samantha.tools.macos import ActionError


@pytest.fixture(autouse=True)
def dry(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", True)
    macos.EXECUTED.clear()


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.content = b"" if body is None else jsonlib.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeHTTP:
    """Routes (method, path) to a list of responses (last one repeats)."""

    def __init__(self, routes):
        self.routes = {k: list(v) if isinstance(v, list) else [v] for k, v in routes.items()}
        self.calls = []
        self.token_posts = []

    def post(self, url, data=None, timeout=None):
        self.token_posts.append(data)
        return Resp(200, {"access_token": f"tok{len(self.token_posts)}", "expires_in": 3600})

    def request(self, method, url, params=None, json=None, timeout=None, headers=None):
        path = url.replace(spotify.API, "")
        self.calls.append((method, path, params, json, headers["Authorization"]))
        queue = self.routes.get((method, path))
        if queue is None:
            return Resp(204)
        return queue.pop(0) if len(queue) > 1 else queue[0]


def make(routes, refresh="r1"):
    store = {"cid": refresh} if refresh else {}
    opened = []
    sp = spotify.Spotify("cid", session=FakeHTTP(routes),
                         keychain=(lambda a: store.get(a), lambda a, s: store.__setitem__(a, s)),
                         opener=lambda: opened.append(1), sleep=lambda s: None)
    sp.store, sp.opened = store, opened
    return sp


TRACK = {"type": "track", "name": "Blinding Lights", "uri": "spotify:track:0VjIjW4GlUZAMYd2vXMi3b",
         "id": "0VjIjW4GlUZAMYd2vXMi3b", "artists": [{"name": "The Weeknd"}]}
ARTIST = {"type": "artist", "name": "Eminem", "uri": "spotify:artist:7dGJo4pcD2V6oG8kP0tJRR"}
PLAYLIST = {"type": "playlist", "name": "Workout Mix", "uri": "spotify:playlist:37i9dQZF1DX76Wlfdnj7AP"}


def search_result(tracks=(), artists=(), albums=(), playlists=()):
    return Resp(200, {"tracks": {"items": list(tracks)}, "artists": {"items": list(artists)},
                      "albums": {"items": list(albums)}, "playlists": {"items": list(playlists)}})


def test_play_track():
    sp = make({("GET", "/search"): search_result(tracks=[TRACK], artists=[ARTIST])})
    assert sp.play("blinding lights the weeknd") == "Playing Blinding Lights by The Weeknd."
    method, path, params, body, auth = sp.http.calls[-1]
    assert (method, path, body) == ("PUT", "/me/player/play", {"uris": [TRACK["uri"]]})
    assert auth == "Bearer tok1"
    assert sp.http.calls[0][2]["limit"] <= 10  # 2026 search cap


def test_artist_name_plays_artist():
    sp = make({("GET", "/search"): search_result(tracks=[TRACK], artists=[ARTIST])})
    assert sp.play("eminem") == "Playing Eminem."
    assert sp.http.calls[-1][3] == {"context_uri": ARTIST["uri"]}


def test_kind_hint_playlist():
    sp = make({("GET", "/search"): Resp(200, {"playlists": {"items": [None, PLAYLIST]}})})
    sp.play("the workout mix playlist")
    assert sp.http.calls[0][2]["type"] == "playlist" and sp.http.calls[0][2]["q"] == "workout mix"
    assert sp.http.calls[-1][3] == {"context_uri": PLAYLIST["uri"]}


def test_no_active_device_opens_spotify_and_transfers():
    sp = make({
        ("GET", "/search"): search_result(tracks=[TRACK]),
        ("PUT", "/me/player/play"): [Resp(404, {"error": {"status": 404, "message": "Player command failed: No active device found", "reason": "NO_ACTIVE_DEVICE"}}), Resp(204)],
        ("GET", "/me/player/devices"): [Resp(200, {"devices": []}),
                                        Resp(200, {"devices": [{"id": "mac1", "type": "Computer", "is_active": False}]})],
    })
    assert sp.play("blinding lights").startswith("Playing")
    assert sp.opened == [1]
    assert sp.http.calls[-1][2] == {"device_id": "mac1"}


def test_expired_access_token_is_refreshed():
    sp = make({("PUT", "/me/player/pause"): [Resp(401, {"error": {"message": "expired"}}), Resp(204)]})
    assert sp.pause() == "Paused."
    assert [c[4] for c in sp.http.calls] == ["Bearer tok1", "Bearer tok2"]


def test_rotated_refresh_token_saved():
    sp = make({})
    sp.http.post = lambda url, data=None, timeout=None: Resp(200, {"access_token": "a", "refresh_token": "r2"})
    sp.access_token()
    assert sp.store["cid"] == "r2"


def test_not_connected_without_login():
    sp = make({}, refresh=None)
    assert not sp.connected()
    with pytest.raises(spotify.NotConnected):
        sp.pause()


def test_premium_error_is_spoken_plainly():
    sp = make({("PUT", "/me/player/pause"): Resp(403, {"error": {"message": "Player command failed: Premium required", "reason": "PREMIUM_REQUIRED"}})})
    with pytest.raises(ActionError, match="Premium"):
        sp.pause()


def test_now_playing_and_like():
    sp = make({("GET", "/me/player/currently-playing"): Resp(200, {"is_playing": True, "item": TRACK})})
    assert sp.now_playing() == "Playing Blinding Lights by The Weeknd."
    assert sp.like() == "Saved Blinding Lights by The Weeknd to your Liked Songs."
    assert sp.http.calls[-1][:3] == ("PUT", "/me/library", {"uris": TRACK["uri"]})
    sp2 = make({("GET", "/me/player/currently-playing"): Resp(204)})
    assert sp2.now_playing() == "Nothing is playing."


def test_queue_and_my_playlist():
    sp = make({("GET", "/search"): search_result(tracks=[TRACK]),
               ("GET", "/me/playlists"): Resp(200, {"items": [{"name": "Workout", "uri": "spotify:playlist:abc"}]})})
    assert sp.queue("blinding lights") == "Added Blinding Lights by The Weeknd to the queue."
    assert sp.http.calls[-1][:3] == ("POST", "/me/player/queue", {"uri": TRACK["uri"]})
    assert sp.play_playlist("workout") == "Playing your playlist Workout."
    assert sp.http.calls[-1][3] == {"context_uri": "spotify:playlist:abc"}


def test_nothing_found():
    sp = make({("GET", "/search"): search_result()})
    with pytest.raises(ActionError, match="couldn't find"):
        sp.play("zzzz")


# -- spotify_control routing --------------------------------------------------
def test_tool_uses_web_api_when_connected(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", False)
    sp = make({("GET", "/search"): search_result(tracks=[TRACK])})
    monkeypatch.setattr(spotify, "client", lambda: sp)
    out = dispatch(ToolCall("spotify_control", {"action": "play", "query": "blinding lights"}))
    assert out.ok and out.result == "Playing Blinding Lights by The Weeknd."
    assert macos.EXECUTED == []


def test_dry_run_never_calls_the_api(monkeypatch):
    monkeypatch.setattr(spotify, "client", lambda: pytest.fail("dry run reached the Spotify API"))
    assert dispatch(ToolCall("spotify_control", {"action": "pause"})).ok
    assert macos.EXECUTED == [["osascript", "-e", 'tell application "Spotify" to pause']]


def test_non_json_ok_body():
    sp = make({("PUT", "/me/player/pause"): Resp(200, None)})
    sp.http.routes[("PUT", "/me/player/pause")][0].content = b"ok"
    assert sp.pause() == "Paused."


def test_tool_queue_needs_login(monkeypatch):
    def nope():
        raise spotify.NotConnected(spotify.NOT_CONNECTED)
    monkeypatch.setattr(spotify, "client", nope)
    monkeypatch.setattr(macos, "DRY_RUN", False)
    monkeypatch.setattr(macos, "run", lambda cmd, timeout=10: macos.EXECUTED.append(cmd) or "")
    out = dispatch(ToolCall("spotify_control", {"action": "queue", "query": "x"}))
    assert not out.ok and "isn't connected" in out.result
    assert dispatch(ToolCall("spotify_control", {"action": "shuffle_on"})).ok
    assert macos.EXECUTED[-1][-1] == 'tell application "Spotify" to set shuffling to true'


def test_tool_from_claude_does_not_delegate(monkeypatch):
    from samantha.tools import claude, media

    def nope():
        raise spotify.NotConnected(spotify.NOT_CONNECTED)
    monkeypatch.setattr(spotify, "client", nope)
    monkeypatch.setattr(claude, "HANDLER", lambda r: pytest.fail("delegated back to Claude"))
    media.CALLER.claude = True
    try:
        out = dispatch(ToolCall("spotify_control", {"action": "play", "query": "jazz"}))
    finally:
        media.CALLER.claude = False
    assert out.result == "Showing Spotify results for jazz."


def test_client_id_from_config(monkeypatch):
    monkeypatch.setitem(spotify.CONFIG, "spotify", {"client_id": " abc "})
    assert spotify.client_id() == "abc"


# -- auth helpers ---------------------------------------------------------------
def test_pkce_and_authorize_url():
    verifier, challenge = spotify_auth.pkce_pair()
    assert 43 <= len(verifier) <= 128 and "=" not in challenge
    url = spotify_auth.authorize_url("cid", challenge, "st")
    assert "code_challenge_method=S256" in url and "redirect_uri=http%3A%2F%2F127.0.0.1%3A8888%2Fcallback" in url
    assert "user-modify-playback-state" in url.replace("+", " ").replace("%20", " ")


# -- Liked Songs, strict playlists, library ----------------------------------
@pytest.mark.parametrize("q,liked", [("Liked Songs", True), ("my liked songs playlist", True), ("my favourites", True),
                                     ("saved songs", True), ("Liked Songs albums", True), ("Vibe songs", False),
                                     ("liked by you", False)])
def test_is_liked(q, liked):
    assert spotify.is_liked(q) == liked


def test_liked_songs_plays_collection():
    sp = make({("GET", "/me"): Resp(200, {"id": "alex"})})
    assert sp.play_playlist("Liked Songs") == "Playing your Liked Songs."
    assert sp.http.calls[-1][3] == {"context_uri": "spotify:user:alex:collection"}


def test_liked_songs_falls_back_to_saved_tracks():
    sp = make({("GET", "/me"): Resp(200, {"id": "alex"}),
               ("PUT", "/me/player/play"): [Resp(400, {"error": {"message": "Unsupported context"}}), Resp(204)],
               ("GET", "/me/tracks"): Resp(200, {"items": [{"track": TRACK}]})})
    assert sp.play("my liked songs") == "Playing your Liked Songs."
    assert sp.http.calls[-1][3] == {"uris": [TRACK["uri"]]}


def test_playlist_match_is_strict():
    mine = Resp(200, {"items": [{"name": "Vibe songs", "uri": "spotify:playlist:v"}, {"name": "Workout", "uri": "spotify:playlist:w"}]})
    sp = make({("GET", "/me/playlists"): mine, ("GET", "/search"): Resp(200, {"playlists": {"items": [
        {"type": "playlist", "name": "Best Chill Vibes", "uri": "spotify:playlist:x"}]}})})
    with pytest.raises(ActionError, match="couldn't find a playlist called road trip"):
        sp.play_playlist("road trip")
    assert not any(c[1] == "/me/player/play" for c in sp.http.calls)
    assert sp.play_playlist("my workout playlist") == "Playing your playlist Workout."


def test_list_playlists_speakable():
    sp = make({("GET", "/me/playlists"): Resp(200, {"items": [{"name": "Gym 💪🏆"}, {"name": "Chill"}]})})
    assert sp.list_playlists() == "You have 2 playlists, plus Liked Songs: Gym, Chill."


def test_missing_scope_asks_to_reconnect():
    sp = make({("GET", "/me/player/recently-played"): Resp(403, {"error": {"status": 403, "message": "Insufficient client scope"}})})
    with pytest.raises(ActionError, match="Connect Spotify"):
        sp.recently_played()


def test_recently_played_and_top_artists():
    sp = make({("GET", "/me/player/recently-played"): Resp(200, {"items": [{"track": TRACK}, {"track": TRACK}]}),
               ("GET", "/me/top/artists"): Resp(200, {"items": [ARTIST]})})
    assert sp.recently_played() == "Recently played: Blinding Lights by The Weeknd."
    assert sp.top_artists() == "Your top artists lately: Eminem."
