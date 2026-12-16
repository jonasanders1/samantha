"""The line Orbit puts at the end of every message it writes or sends for the user (the user's rule, 2026-12-13).

Emails: its own line after the body, with a blank line before it (above the user's signature).
Chats: a new line at the end. Saying "no tag" / "uten tag" in a request skips it for that request.
"""
from __future__ import annotations

import re

from . import profile


def __getattr__(name: str):
    if name == "TAG":  # "Sent hands-free"
        return profile.tag()
    raise AttributeError(name)


NO_TAG = re.compile(r"\b(no|without( the)?|skip( the)?|uten|ingen|drop( the)?)\s+(tag|signature|signatur|sign-?off)\b",
                    re.I)
_skip = [False]


def new_request(text: str) -> None:
    """Called with each request the user makes: "no tag" in it turns the tag off for that request."""
    _skip[0] = bool(NO_TAG.search(text or ""))


def skipped() -> bool:
    return _skip[0]


def has(text: str) -> bool:
    t = re.sub(r"[’`]", "'", text or "").lower()
    return "sent hands-free" in t or "sent hands free" in t or "sent by samantha" in t or "sent by orbit" in t


def add(text: str, email: bool = False) -> str:
    """text with the tag at the end (once); unchanged when it's already there or the user said no tag."""
    if skipped() or has(text):
        return text
    body = (text or "").rstrip()
    if not body:
        return text
    tag = profile.tag()
    return f"{body}\n\n{tag}" if email else f"{body}\n{tag}"
