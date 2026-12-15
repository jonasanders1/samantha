"""The automatic vocabulary: names Samantha should know without the owner typing them in.

Sources (read-only, names only, never phone numbers, emails or other details):
  contacts  macOS Contacts: first, last and company names (asks for Contacts access once)
  slack     people and channels from Slack, via a small Claude call (Haiku, read-only Slack tools, ~$0.01)
  apps      installed app names
  tools     MCP servers and connectors she uses
  spotify   the owner's playlist names
  garmin    Garmin terms
  heard     proper nouns that keep coming up in transcript.log

Written to agent/vocabulary.auto.yaml. agent/vocabulary.yaml stays the manual list and always wins; its
`block:` list removes a wrong word from the automatic one. Refreshed in the background once a day.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml

from .config import ROOT

from . import profile  # noqa: E402

AUTO_PATH = profile.user_file("vocabulary.auto.yaml")
MAX_AGE_S = 24 * 3600
CONNECTORS = ["Slack", "Linear", "Sentry", "Figma", "PostHog", "Gmail", "Google Calendar", "Google Drive", "Spotify",
              "Meta Ads", "Shopify", "Paradev", "LangSmith", "Notion", "GitHub", "Garmin", "Claude"]
GARMIN = ["Garmin", "Body Battery", "HRV", "VO2 max", "fēnix", "Garmin Connect", "Index S2"]
_lock = threading.Lock()


def _names(text: str) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t if 2 <= len(t) <= 60 and not re.search(r"[@\d]{3,}|https?:", t) else ""


def contacts() -> list[str]:
    """First/last/company names. Needs Contacts access (macOS asks once, for Samantha)."""
    try:
        import Contacts as C
    except ImportError:
        return []
    store = C.CNContactStore.alloc().init()
    status = C.CNContactStore.authorizationStatusForEntityType_(C.CNEntityTypeContacts)
    if status == 0:  # not asked yet: ask, wait for the answer
        done = threading.Event()
        store.requestAccessForEntityType_completionHandler_(C.CNEntityTypeContacts, lambda ok, err: done.set())
        done.wait(120)
        status = C.CNContactStore.authorizationStatusForEntityType_(C.CNEntityTypeContacts)
    if status not in (3, 4):  # authorized / limited
        return []
    keys = [C.CNContactGivenNameKey, C.CNContactFamilyNameKey, C.CNContactOrganizationNameKey]
    req = C.CNContactFetchRequest.alloc().initWithKeysToFetch_(keys)
    out: list[str] = []

    def each(contact, stop):
        full = _names(f"{contact.givenName()} {contact.familyName()}")
        if full:
            out.append(full)
        org = _names(contact.organizationName())
        if org:
            out.append(org)
    store.enumerateContactsWithFetchRequest_error_usingBlock_(req, None, each)
    return out


def slack() -> list[str]:
    """People and channels, via Claude with Slack read tools only."""
    from claude_agent_sdk import ClaudeAgentOptions, query
    from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny, ResultMessage

    async def allow(name, inp, ctx):
        ok = "slack" in name.lower() and re.search(r"(read|list|search|get)", name.split("__")[-1])
        return PermissionResultAllow() if ok else PermissionResultDeny(message="Only Slack read tools.")

    prompt = ("Using the Slack tools only, list the names of the people I have DMs or shared channels with, and my "
              "channel names. Reply with JSON only: {\"people\": [...], \"channels\": [...]}. Names only: no emails, "
              "phone numbers or ids.")
    opts = ClaudeAgentOptions(model="claude-haiku-5-5", setting_sources=["user"], max_turns=8,
                              can_use_tool=allow, cwd=str(ROOT / "agent"))

    async def run():
        text = ""

        async def prompts():
            yield {"type": "user", "message": {"role": "user", "content": prompt}}
        async for m in query(prompt=prompts(), options=opts):
            if isinstance(m, ResultMessage):
                text = m.result or ""
        return text

    text = asyncio.run(run())
    try:
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except ValueError:
        return []
    return [n for n in (_names(x) for x in (data.get("people") or []) + (data.get("channels") or [])) if n]


def apps() -> list[str]:
    out = []
    for d in (Path("/Applications"), Path.home() / "Applications", Path("/System/Applications")):
        for p in d.glob("*.app"):
            out.append(p.stem)
    return out


def tools() -> list[str]:
    out = list(CONNECTORS)
    try:
        out += list((json.loads((Path.home() / ".claude.json").read_text()).get("mcpServers") or {}).keys())
    except (OSError, ValueError):
        pass
    return [n.replace("_", " ").replace("-", " ") if n.islower() else n for n in out]


def spotify() -> list[str]:
    try:
        from . import spotify as sp

        return [_names(p.get("name")) for p in sp.client().my_playlists() if _names(p.get("name"))]
    except Exception:
        return []


def heard(min_count: int = 2) -> list[str]:
    """Capitalised words in the middle of sentences that keep coming up in what the owner said."""
    from . import vocabulary

    from . import config as config_mod

    p = config_mod.logs_dir() / "transcript.log"
    try:
        lines = [l for l in p.read_text(errors="ignore").splitlines()[-3000:] if "You:" in l]
    except OSError:
        return []
    eng = vocabulary._english()
    c = Counter()
    for l in lines:
        said = vocabulary.correct(l.split("You:", 1)[1], auto=False)  # known mishearings fixed first
        words = re.findall(r"(?<=[a-z,] )[A-ZÆØÅ][\wæøå]{2,}", said)
        c.update(w for w in words if w.lower() not in eng)
    return [w for w, n in c.most_common(200) if n >= min_count]


SOURCES = {"contacts": contacts, "slack": slack, "apps": apps, "tools": tools, "spotify": spotify,
           "garmin": lambda: list(GARMIN), "heard": heard}


def refresh(only: list[str] | None = None, log=print) -> dict[str, int]:
    """Rebuild the automatic list (a source that fails keeps its last names). Returns counts per source."""
    with _lock:
        old = load_auto()
        out: dict[str, list[str]] = dict(old.get("sources") or {})
        for name, fn in SOURCES.items():
            if only and name not in only:
                continue
            try:
                got = sorted(set(n for n in fn() if n), key=str.lower)
                if got or name not in out:
                    out[name] = got
            except Exception as e:
                log(f"[vocabulary] {name}: {type(e).__name__}")
        AUTO_PATH.parent.mkdir(parents=True, exist_ok=True)
        AUTO_PATH.write_text("# Made by Samantha from your Contacts, Slack, apps, tools and playlists. Don't edit:\n"
                             "# put fixes in vocabulary.yaml (it always wins; `block:` removes a word from here).\n"
                             + yaml.safe_dump({"updated": datetime.now().isoformat(timespec="seconds"),
                                               "sources": out}, allow_unicode=True, sort_keys=False))
        from . import vocabulary
        vocabulary.forget()
        counts = {k: len(v) for k, v in out.items()}
        log(f"[vocabulary] refreshed: {counts}")
        return counts


def load_auto() -> dict:
    try:
        return yaml.safe_load(AUTO_PATH.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}


def stale() -> bool:
    try:
        return time.time() - AUTO_PATH.stat().st_mtime > MAX_AGE_S
    except OSError:
        return True


def run_daily(log=print) -> None:
    """Background: refresh now if older than a day, then once a day. Never blocks speech."""
    def loop():
        time.sleep(20)  # let Samantha finish starting
        tried_contacts = False
        while True:
            if stale() or (not tried_contacts and not (load_auto().get("sources") or {}).get("contacts")):
                tried_contacts = True
                try:
                    refresh(log=log)
                except Exception as e:
                    log(f"[vocabulary] refresh failed: {type(e).__name__}")
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="vocab-refresh").start()
