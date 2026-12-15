"""Typing to Samantha: the type box (menu or shortcut) puts text here, and the voice loop takes it like speech.

Typed text is exact, so it is also how she learns a word she keeps mishearing: a typed message right after a
spoken one that has a name the speech model got wrong ("Per" heard as "pear") adds it to the vocabulary, with
what it was heard as, so the next transcript is corrected.
"""
from __future__ import annotations

import difflib
import queue
import re
import time

INBOX: queue.Queue = queue.Queue()
_last_typed = ["", 0.0]
_last_heard = ["", 0.0]
FIX_WINDOW_S = 180.0


def submit(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    INBOX.put(text)
    return True


def has() -> bool:
    return not INBOX.empty()


def take() -> str | None:
    try:
        text = INBOX.get_nowait()
    except queue.Empty:
        return None
    _last_typed[:] = [text, time.monotonic()]
    return text


def was_typed(text: str) -> bool:
    """True for the request the type box just sent (the guard is told it is exact)."""
    return bool(text) and text == _last_typed[0] and time.monotonic() - _last_typed[1] < 120


def heard(text: str) -> None:
    """A spoken request, as transcribed: what a following typed fix is compared with."""
    _last_heard[:] = [text or "", time.monotonic()]


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'-]*", text)


def fixes(heard_text: str, typed_text: str) -> list[tuple[str, str]]:
    """(word, heard as) for names in the typed text that the transcript got wrong: a capitalised word (or one
    with æ, ø, å) that isn't in what was heard but looks like a word that is. Plain words aren't learned."""
    said = _words(heard_text)
    said_low = {w.lower() for w in said}
    out = []
    for i, w in enumerate(_words(typed_text)):
        name = (w[0].isupper() and i > 0) or re.search(r"[æøåÆØÅ]", w) or (w[0].isupper() and len(_words(typed_text)) <= 3)
        if len(w) < 3 or not name or w.lower() in said_low:
            continue
        best = max(said, key=lambda s: difflib.SequenceMatcher(None, s.lower(), w.lower()).ratio(), default="")
        if best and difflib.SequenceMatcher(None, best.lower(), w.lower()).ratio() >= 0.5:
            out.append((w, best))
    return out


def learn_from(typed_text: str, add=None) -> list[str]:
    """After a typed message: learn the names a recent spoken request got wrong. Returns what was added."""
    text, at = _last_heard
    if not text or time.monotonic() - at > FIX_WINDOW_S:
        return []
    if add is None:
        from .vocabulary import add
    learned = []
    for word, heard_as in fixes(text, typed_text):
        try:
            add(word, heard_as)
            learned.append(f"{word} (heard as {heard_as})")
        except Exception:  # noqa: BLE001
            pass
    if learned:
        _last_heard[:] = ["", 0.0]
    return learned
