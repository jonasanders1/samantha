"""Apps and web: open_app, quit_app, open_url, search_web."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from . import macos
from .macos import ActionError, applescript_str
from .registry import tool

APP_DIRS = [
    Path("/Applications"),
    Path("/Applications/Utilities"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path("/System/Library/CoreServices"),  # Finder
    Path.home() / "Applications",
]

# Things people say that differ from the .app name.
ALIASES = {
    "browser": "Safari",
    "chrome": "Google Chrome",
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "preferences": "System Settings",
    "word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "outlook": "Microsoft Outlook",
    "teams": "Microsoft Teams",
    "app store": "App Store",
    "terminal": "Terminal",
    "mail": "Mail",
    "messages": "Messages",
    "imessage": "Messages",
    "facetime": "FaceTime",
}


def installed_apps() -> dict[str, str]:
    """Map lower-case app name -> real app name, for apps on disk."""
    apps: dict[str, str] = {}
    for d in APP_DIRS:
        if not d.is_dir():
            continue
        for p in d.glob("*.app"):
            apps[p.stem.lower()] = p.stem
    return apps


def resolve_app(name: str, apps: dict[str, str] | None = None) -> str:
    """Turn a spoken app name into an installed app name, or raise ActionError."""
    apps = installed_apps() if apps is None else apps
    spoken = re.sub(r"[^\w\s.+-]", "", name).strip().lower()
    spoken = re.sub(r"\s+(app|application)$", "", spoken)
    if not spoken:
        raise ActionError("No app name given")
    if spoken in ALIASES and ALIASES[spoken].lower() in apps:
        return apps[ALIASES[spoken].lower()]
    if spoken in apps:
        return apps[spoken]
    # Speech-to-text often drops spaces ("visual studio code" -> "visualstudiocode").
    squashed = {k.replace(" ", ""): v for k, v in apps.items()}
    if spoken.replace(" ", "") in squashed:
        return squashed[spoken.replace(" ", "")]
    match = difflib.get_close_matches(spoken, list(apps), n=1, cutoff=0.75)
    if match:
        return apps[match[0]]
    # "spotify" vs "Spotify Premium.app": prefix match on a whole word.
    prefixed = [k for k in apps if k.startswith(spoken + " ") or k == spoken]
    if len(prefixed) == 1:
        return apps[prefixed[0]]
    raise ActionError(f"I couldn't find an app called {name} in Applications")


@tool(
    "Open or switch to an application. Example: 'open Safari'.",
    {"name": {"type": "string", "description": "App name, e.g. Safari, Notes, Spotify"}},
)
def open_app(name: str) -> str:
    app = resolve_app(name)
    macos.run(["open", "-a", app])
    return f"Opened {app}."


def _confirm_quit(name: str) -> str:
    try:
        app = resolve_app(name)
    except ActionError:
        app = name
    return f"Do you want me to quit {app}?"


@tool(
    "Quit a running application. Example: 'quit Spotify'.",
    {"name": {"type": "string", "description": "App name to quit"}},
    confirm=_confirm_quit,
)
def quit_app(name: str) -> str:
    app = resolve_app(name)
    macos.osascript(f"tell application {applescript_str(app)} to quit")
    return f"Quit {app}."


_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?$", re.I)


def normalize_url(url: str) -> str:
    url = url.strip().strip(".").replace(" dot ", ".")
    if not re.match(r"^https?://", url, re.I):
        if not _DOMAIN.match(url.replace(" ", "")):
            raise ActionError(f"'{url}' doesn't look like a web address")
        url = "https://" + url.replace(" ", "")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ActionError("Only http and https web addresses can be opened")
    return url


def _default_is_chrome() -> bool:
    """Plain links open in the default browser; only reuse Chrome's tabs when that is Chrome."""
    try:
        from AppKit import NSURL, NSWorkspace

        app = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_("https://example.com"))
        return bool(app) and "chrome" in str(app.path()).lower()
    except Exception:
        return False


@tool(
    "Open a website. Example: 'open youtube.com'. profile picks the Chrome profile from <routing>'s Chrome "
    "profiles: a work area's name for its work tools, or personal (Instagram, Facebook, private). Leave it out "
    "for neutral sites.",
    {"url": {"type": "string", "description": "Web address, e.g. youtube.com"},
     "profile": {"type": "string", "description": "a work area's name or personal (Chrome profile)"}},
    required=["url"],
)
def open_url(url: str, profile: str = "") -> str:
    url = normalize_url(url)
    if profile and not macos.DRY_RUN:
        from .. import routing

        return routing.open_in_chrome(url, profile)
    from .. import routing

    done = None if macos.DRY_RUN or not _default_is_chrome() else routing.reuse_chrome(url, None)
    if done:
        return done
    macos.run(["open", url])
    return f"Opened {urlparse(url).netloc}."


@tool(
    "Open a web search in the browser, only when the user says search. Example: 'search for pasta recipes'. "
    "Questions that need an answer (weather, news, facts) go to ask_claude.",
    {"query": {"type": "string", "description": "What to search for"}},
)
def search_web(query: str) -> str:
    from ..config import CONFIG

    base = CONFIG.get("search_url", "https://duckduckgo.com/?q={q}")
    macos.run(["open", base.replace("{q}", quote_plus(query.strip()))])
    return f"Searching the web for {query}."
