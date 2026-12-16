"""Fillers and vocal sounds: now and then an "Hm," or a [chuckle] in a casual spoken answer.

The guard (agent/soul.md) may start a light reply with a filler or add one [chuckle] where it would really
chuckle. This module keeps that sparse: at most one per answer, and none in a sentence with numbers, an error,
sending or deleting, or quoted text, nor in serious mode. The rest is plain code (regexes, no model calls).

Tags are only ever performed by Chatterbox Turbo. On the guard's answer stream, spoken() turns a voiced tag
into a private marker (VOICED below); the Speaker turns the marker back into "[chuckle]" for Chatterbox Turbo
and drops it for every other voice. Screens, notes, transcripts and logs get plain() text, never a tag. A tag
typed in someone's message ("[laugh]" in a Slack text being read back) isn't a marker, so it's never performed.

Checked on mlx-community/chatterbox-turbo-8bit (2026-12-16, two takes each, Parakeet transcripts and timing):
[chuckle] and [laugh] are performed (0.5-0.8 s of soft laughter before the words, never read as a word).
[sigh], [gasp] and [sniff] come out mostly as silence; [clear throat] sounds like "hmph"; [cough] is a real
cough; the style tags ([happy], [surprised], [whispering]...) change nothing. Fillers "Hm," "Um," "Uh," "Mm,"
"Oh," "Well," and "Right," are spoken naturally ("Hmm" sounds the same as "Hm").
"""

from __future__ import annotations

import re

# Every tag in Chatterbox Turbo's tokenizer (added_tokens.json): all are stripped from text, two are voiced.
TAGS = ("advertisement", "angry", "chuckle", "clear throat", "cough", "crying", "dramatic", "fear", "gasp",
        "groan", "happy", "laugh", "narration", "sarcastic", "shush", "sigh", "sniff", "surprised", "whispering")
VOICED = {"chuckle": "", "laugh": ""}  # tag -> marker (Unicode private use: never in real text)
_TAG = re.compile(r"\[\s*(" + "|".join(re.escape(t).replace(r"\ ", r"\s+") for t in TAGS) + r")\s*\]", re.I)
_MARK = re.compile("[" + "".join(VOICED.values()) + "]")
_BY_MARK = {m: t for t, m in VOICED.items()}
# A hesitation sound starting a sentence. "Oh,", "Well," and "Right," are ordinary words: never counted or cut.
_HESITATE = re.compile(r"^\s*(?:h+m+|m+h*m+|u+h+m*|u+m+|e+r+m+)\b[,.…!]*\s+", re.I)
# Sentences that stay plain: numbers, errors, sending/deleting, confirmations, quoted text. A bare number word
# is everyday talk ("three breakups"); figures come as digits or with a unit.
_PLAIN = re.compile(
    r"\d|[\"“”]|\b(?:hundred|thousand|million|percent|degrees|o'?clock|kroner|dollars?|euros?|"
    r"error|failed|fails?|couldn'?t|didn'?t work|"
    r"went wrong|sorry|denied|unable|send|sends|sent|sending|delet\w*|remov\w*|trash\w*|archiv\w*|cancel\w*|"
    r"password|confirm\w*|should i|do you want|say yes|yes or no)\b", re.I)


def mark(text: str) -> str:
    """Voiced tags become markers, other tags go (the answer stream, before brackets are stripped)."""
    def sub(m):
        return f" {VOICED[m.group(1).lower()]} " if m.group(1).lower() in VOICED else " "
    return _TAG.sub(sub, text or "")


def _tidy(text: str) -> str:
    t = re.sub(r"\s+", " ", text)
    t = re.sub(r"\s+([,.!?;:…])", r"\1", t).strip()
    t = re.sub(r"^[,.;:…]+\s*", "", t)
    return t[:1].upper() + t[1:] if t[:1].islower() else t


_ANY = re.compile(r"[ \t]*(?:" + _TAG.pattern + "|" + _MARK.pattern + r")[ \t]*([,;:]?)[ \t]*", re.I)


def plain(text: str) -> str:
    """What screens, notes, transcripts and logs show: no markers, no tags. Line breaks (markdown) stay."""
    if not text or (not _MARK.search(text) and not _TAG.search(text)):
        return text or ""

    def sub(m):
        start = m.start() == 0 or text[m.start() - 1] == "\n"
        end = m.end() == len(text) or text[m.end()] in "\n.!?…"
        return "" if start or end else (m.group(2) + " " if m.group(2) else " ")
    t = _ANY.sub(sub, text)
    return t[:1].upper() + t[1:] if _ANY.match(text) else t  # "[chuckle] fair enough." -> "Fair enough."


def for_voice(text: str, tags: bool) -> str:
    """The text a voice is given. tags: Chatterbox Turbo, which performs a marker as its tag. A literal tag
    ("[laugh]" typed in a message) is read as the word, never performed."""
    t = _TAG.sub(lambda m: m.group(1), text or "")
    if not _MARK.search(t):
        return t
    if not tags:
        return plain(t)
    t = re.sub(r"\s+", " ", _MARK.sub(lambda m: f" [{_BY_MARK[m.group(0)]}] ", t))
    return re.sub(r"\s+([,.!?;:…])", r"\1", t).strip()


class Limiter:
    """One answer's fillers and sounds: at most one, only in casual sentences. allowed=False (serious mode)
    keeps none. voice(sentence) returns the sentence as it should be spoken (markers kept for the Speaker)."""

    def __init__(self, allowed: bool = True):
        self.allowed = allowed
        self.used = False

    def voice(self, sentence: str) -> str:
        s = sentence or ""
        if not plain(s).strip():  # only a sound: nothing to show, and a laugh on its own sounds odd
            return ""
        lead = _HESITATE.match(s)
        if not lead and not _MARK.search(s):
            return s
        keep = self.allowed and not self.used and not _PLAIN.search(plain(s))
        if lead and not keep:
            s = s[lead.end():]
        if keep:  # the first one stays, any others in this sentence go
            self.used = True
            first = lead.end() if lead else _MARK.search(s).end()
            return _tidy(s[:first] + _MARK.sub(" ", s[first:])) if _MARK.search(s, first) else s
        return _tidy(_MARK.sub(" ", s))
