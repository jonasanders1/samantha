"""Light clean-up of what speech recognition heard, before it is shown, logged or sent to Claude.

Rules only (microseconds, nothing leaves the Mac), and never adds words: it removes hesitations ("uh", "um"),
stutters and restarts ("why do I need why do I need" -> once, "gar garmin" -> "garmin"), joins
spelled-out letters ("V O two" -> "VO2"), and tidies spaces, capitals and the final full stop.
"""
from __future__ import annotations

import re

FILLERS = re.compile(r"(?<![\w'-])(?:u+h+m*|u+m+|e+r+m+|h+m+|e+h+|ah+m*|mm+)(?![\w'-])[,.]?\s*", re.I)
NUM = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
       "eight": "8", "nine": "9"}
LETTERS = re.compile(r"\b((?:[A-Z]\s){1,4})(?:([A-Z])\b|(zero|one|two|three|four|five|six|seven|eight|nine)\b)")
KEEP = set("""a i in on at to an so go no we he be do is it of or me my us up the for and you can all any not
its his our out use add are was has had see one two own new how who why may get set put run pin tab man car pan
fan ten win sun bus cat dog red bad big top hot low far few now day way say pay play show sea some any per pre
con pro sub non mis dis un re""".split())
NUMBERS = set("""zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen
sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million
""".split())
WORD = re.compile(r"[\w'’-]+", re.U)


FILLER_WORD = r"(?:u+h+m*|u+m+|e+r+m+|h+m+|e+h+|ah+m*|mm+)"


def _drop_fillers(t: str) -> str:
    t = re.sub(rf",\s*{FILLER_WORD},\s*", " ", t, flags=re.I)  # "can you, um, check" -> "can you check"
    return FILLERS.sub("", t)


def _repeats(t: str) -> str:
    """'why do I need why do I need an app' -> 'why do I need an app'; 'the the' -> 'the';
    'gar garmin' -> 'garmin' (a cut-off start of the next word). Only exact runs of 1-6 words, case-insensitive."""
    words = t.split(" ")
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        bare = re.sub(r"[^\w']", "", w).lower()
        nxt = re.sub(r"[^\w']", "", words[i + 1]).lower() if i + 1 < len(words) else ""
        # a cut-off word: "gar garmin", "fa facetime" (2+ letters, the next word starts with it, no punctuation)
        if (len(bare) >= 2 and nxt.startswith(bare) and len(nxt) > len(bare) + 1 and w.lower() == bare
                and bare not in KEEP):
            i += 1
            continue
        out.append(w)
        i += 1
    # exact repeated phrases
    changed = True
    while changed:
        changed = False
        low = [re.sub(r"[^\w']", "", w).lower() for w in out]
        for n in range(6, 0, -1):
            for j in range(len(out) - 2 * n + 1):
                a, b = low[j:j + n], low[j + n:j + 2 * n]
                if (a == b and all(a) and not set(a) & NUMBERS and not any(w.endswith(",") for w in out[j:j + n])
                        and not (n == 1 and a[0] in ("ha", "no", "very", "so", "bye", "yeah", "yes", "many",
                                                     "really", "had", "that", "knock", "bla", "blah"))):
                    # keep the second copy (it carries the sentence's punctuation)
                    if not re.search(r"[.!?]$", out[j + n - 1]):
                        del out[j:j + n]
                        changed = True
                        break
            if changed:
                break
    return " ".join(out)


def _letters(t: str) -> str:
    """'V O two' -> 'VO2', 'A P I' -> 'API'. Only runs of capital single letters (how Parakeet spells them)."""
    def join(m):
        head = m.group(1).replace(" ", "")
        tail = m.group(2) or NUM[m.group(3).lower()]
        return head + tail
    return LETTERS.sub(join, t)


def _tidy(t: str) -> str:
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = re.sub(r"([,;:])(?=[^\s\d])", r"\1 ", t)
    t = re.sub(r",\s*([.!?])", r"\1", t)
    t = re.sub(r"^[,.;:\s]+", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    t = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t


def clean(text: str) -> str:
    if not text or not text.strip():
        return text
    t = text.strip()
    t = _drop_fillers(t)
    t = _repeats(t)
    t = _letters(t)
    t = _tidy(t)
    return t if re.search(r"[^\W\d_]", t) else text.strip()
