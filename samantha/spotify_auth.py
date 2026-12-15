"""One-time Spotify login: python -m samantha.spotify_auth

Uses the Authorization Code flow with PKCE (no client secret). Opens the browser,
catches the redirect on http://127.0.0.1:8888/callback, and stores the refresh
token in the macOS Keychain (service "samantha-spotify").
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import sys
import threading
import webbrowser
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from . import config
from .spotify import ACCOUNTS, KEYCHAIN_SERVICE, SCOPES, client_id, keychain_set

REDIRECT_URI = "http://127.0.0.1:8888/callback"
PORT = 8888


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(cid: str, challenge: str, state: str) -> str:
    return f"{ACCOUNTS}/authorize?" + urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT_URI, "scope": SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
    })


def exchange(cid: str, code: str, verifier: str, http=requests) -> dict:
    r = http.post(f"{ACCOUNTS}/api/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
        "client_id": cid, "code_verifier": verifier}, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"Spotify refused the login: {r.text[:200]}")
    return r.json()


def wait_for_code(state: str, timeout: float = 300) -> str:
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            if url.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if q.get("state") != state:
                result["error"] = "state mismatch"
            elif "error" in q:
                result["error"] = q["error"]
            else:
                result["code"] = q.get("code", "")
            ok = "code" in result
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Spotify is connected to Samantha. You can close this tab." if ok else \
                f"Spotify login failed: {result.get('error')}. Close this tab and try again."
            self.wfile.write(f"<html><body style='font:18px -apple-system;margin:3em'>{msg}</body></html>".encode())
            done.set()

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        if not done.wait(timeout):
            raise RuntimeError("Timed out waiting for the Spotify login.")
    finally:
        server.shutdown()
        server.server_close()
    if "code" not in result:
        raise RuntimeError(f"Spotify login failed: {result.get('error')}")
    return result["code"]


def main() -> int:
    config.load()
    cid = client_id()
    if not cid:
        print("Set spotify.client_id in ~/Library/Application Support/Samantha/config.yaml first.\n"
              "1. Go to https://developer.spotify.com/dashboard and create an app (Web API).\n"
              f"2. Add this Redirect URI exactly: {REDIRECT_URI}\n"
              "3. Copy the Client ID into that config.yaml under spotify: client_id: ...\n"
              "4. Run python -m samantha.spotify_auth again.")
        return 1
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    url = authorize_url(cid, challenge, state)
    print("Opening Spotify in your browser. Log in and press Agree.\nIf nothing opens, visit:\n" + url)
    webbrowser.open(url)
    try:
        code = wait_for_code(state)
        tokens = exchange(cid, code, verifier)
        keychain_set(cid, tokens["refresh_token"])
    except (RuntimeError, OSError) as e:
        print(f"Error: {e}")
        return 1
    print(f"Done. Spotify is connected (login saved in the Keychain as '{KEYCHAIN_SERVICE}').\n"
          "Samantha picks it up on its next Spotify command.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
