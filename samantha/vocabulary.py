"""agent/vocabulary.yaml: the owner's own words, used to fix speech-recognition mishearings."""
from __future__ import annotations

import difflib
import re
import threading
from pathlib import Path

import yaml


from . import profile  # noqa: E402

PATH = profile.user_file("vocabulary.yaml")
_lock = threading.Lock()
_cache: tuple[float, dict[str, list[str]]] | None = None
_ENGLISH: set[str] | None = None


def load(path: Path | None = None) -> dict[str, list[str]]:
    global _cache
    p = path or PATH
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    if path is None and _cache and _cache[0] == mtime:
        return _cache[1]
    data = yaml.safe_load(p.read_text()) or {}
    words = {str(k): [str(v) for v in (vs or [])] for k, vs in (data.get("words") or {}).items()}
    if path is None:
        _cache = (mtime, words)
    return words


def _english() -> set[str]:
    global _ENGLISH
    if _ENGLISH is None:
        try:
            _ENGLISH = {w.strip().lower() for w in open("/usr/share/dict/words") if len(w) > 2}
        except OSError:
            _ENGLISH = set()
    return _ENGLISH


def forget() -> None:
    """Drop cached lists (after the automatic list was rebuilt)."""
    global _cache, _merged
    _cache, _merged = None, None


_merged: tuple | None = None
ACCENTS = str.maketrans({"å": "a", "ä": "a", "á": "a", "à": "a", "ø": "o", "ö": "o", "ó": "o", "é": "e", "è": "e",
                         "ê": "e", "ü": "u", "ú": "u", "í": "i", "ē": "e"})


def skeleton(word: str) -> str:
    """A rough sound key: 'Håkon', 'Harkon', 'Hawken', 'Hocken' -> 'hkn'; 'Larsen', 'Larson' -> 'lsn'."""
    w = word.lower().replace("æ", "ae").translate(ACCENTS)
    w = re.sub(r"[^a-z]", "", w)
    w = re.sub(r"c(?=[eiy])", "s", w)
    w = w.replace("ck", "k").replace("ph", "f").replace("q", "k").replace("c", "k").replace("z", "s")
    w = w.replace("w", "")
    w = w[:1] + w[1:].replace("h", "")
    w = re.sub(r"(?<=[aeiouy])r(?=[^aeiouy]|$)", "", w)
    w = w[:1] + re.sub(r"[aeiouy]", "", w[1:])
    return re.sub(r"(.)\1+", r"\1", w)


def _block() -> set[str]:
    try:
        data = yaml.safe_load(PATH.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return set()
    return {str(x).lower() for x in (data.get("block") or [])}


def auto_terms() -> list[str]:
    """Names from the automatic list (vocabulary.auto.yaml), minus blocked ones, in priority order."""
    from .vocab_auto import load_auto

    blocked = _block()
    src = load_auto().get("sources") or {}
    seen, out = set(), []
    for name in ("slack", "tools", "spotify", "garmin", "heard", "apps", "contacts"):
        for t in src.get(name) or []:
            if t.lower() not in seen and t.lower() not in blocked:
                seen.add(t.lower())
                out.append(t)
    return out


def _auto_index():
    """{token lower: proper spelling} and {skeleton: [tokens]} for single-word parts of automatic names."""
    global _merged
    from .vocab_auto import AUTO_PATH

    try:
        stamp = AUTO_PATH.stat().st_mtime
    except OSError:
        stamp = 0
    if _merged and _merged[0] == stamp:
        return _merged[1], _merged[2], _merged[3]
    eng, toks, skel, full = _english(), {}, {}, {}
    for term in auto_terms() + [w for w in load() if " " in w]:
        parts = re.findall(r"[^\W\d_][\w'-]*", term)
        if 2 <= len(parts) <= 3 and all(p[0].isupper() for p in parts):
            k = skeleton("".join(parts))
            if len(k) >= 5:
                full.setdefault(k, term)
        for t in re.findall(r"[^\W\d_][\w'-]*", term):
            lt = t.lower()
            if len(lt) < 4 or lt in eng or lt in toks:
                continue
            toks[lt] = t
            skel.setdefault(skeleton(t), []).append(lt)
    _merged = (stamp, toks, skel, full)
    return toks, skel, full


CUES = set("""email e-mail text message call ping tell ask send remind dm slack write reply answer invite meet
open play show find check from to with and the for""".split())


def _fix_full_names(text: str, full: dict[str, str], eng: set[str]) -> str:
    """'Remmy Hogland' -> 'Remi Haugland', 'Sinder Ovrebo' -> 'Sindre Øvrebø': 1-3 capitalised words heard
    in a row that together sound like a known full name (no lowercase word in between, not all English)."""
    words = list(re.finditer(r"[^\W\d_][\w'-]*", text))
    keys = list(full)
    known = {t.lower().replace(" ", "") for t in full.values()}

    def match(win) -> str | None:
        if not all(w.group(0)[0].isupper() for w in win):
            return None
        if any(text[a.end():b.start()].strip() for a, b in zip(win, win[1:])):
            return None  # punctuation between them
        if any(w.group(0).isupper() and len(w.group(0)) > 1 for w in win):
            return None
        heard = "".join(w.group(0) for w in win)
        first = win[0].group(0).lower()
        if heard.lower() in known or first in CUES or len(win) == 1 and first in eng:
            return None
        if first in eng and not re.search(r"[a-z,]\s+$", text[:win[0].start()]):
            return None  # an English word that starts a sentence ("Call ...", "Tell ...") is never part of a name
        return _match_key(heard)

    def _match_key(heard: str) -> str | None:
        k = skeleton(heard)
        best = difflib.get_close_matches(k, keys, n=2, cutoff=0.85) if len(k) >= 5 else []
        if not best:
            return None
        term = full[best[0]]
        letters = difflib.SequenceMatcher(None, heard.lower().translate(ACCENTS),
                                          term.lower().replace(" ", "").translate(ACCENTS)).ratio()
        return term if letters >= 0.6 and (len(best) == 1 or full[best[1]] == term) else None

    out, i, last = [], 0, 0
    while i < len(words):
        done = False
        for n in (3, 2, 1):
            win = words[i:i + n]
            if len(win) < n:
                continue
            term = match(win)
            if term:
                out.append(text[last:win[0].start()] + term)
                last, i, done = win[-1].end(), i + n, True
                break
        if not done:
            i += 1
    return "".join(out) + text[last:]


def correct(text: str, words: dict[str, list[str]] | None = None, auto: bool = True) -> str:
    """Replace known mishearings, and words that sound close to a known name (never real English words).
    Manual words (vocabulary.yaml) match any spelling; automatic names (Contacts, Slack, apps...) only replace
    a capitalised word that isn't English and sounds like them, so ordinary words are never touched."""
    manual = words is None
    words = load() if words is None else words
    if not text:
        return text
    out = text
    for term, heard in words.items():  # 1. exact known mishearings (longest first)
        for h in sorted(heard, key=len, reverse=True):
            if h:
                out = re.sub(rf"(?<![\w']){re.escape(h)}(?!\w)(?!['’](?![sS]\b))", term, out, flags=re.I)  # "Kuax's" too
    names = {t.lower(): t for t in words if " " not in t and len(t) >= 4}
    toks, skel, full = _auto_index() if (auto and manual) else ({}, {}, {})
    eng = _english()
    if full:
        out = _fix_full_names(out, full, eng)

    def fix(m: re.Match) -> str:  # 2. close-sounding single words
        word = m.group(0)
        poss = re.search(r"['’]s$", word)
        w = word[:poss.start()] if poss else word
        tail = poss.group(0) if poss else ""
        return _fix_one(w) + tail

    def _fix_one(w: str) -> str:
        lw = w.lower()
        if lw in names or lw in toks or lw in eng or len(lw) < 4:
            return w
        best = difflib.get_close_matches(lw, list(names), n=1, cutoff=0.8)
        if best:
            return names[best[0]]
        english_plural = lw.endswith("s") and (lw[:-1] in eng or lw[:-2] in eng)
        acronym = len(w) > 1 and w[:2].isupper()
        if toks and len(lw) >= 5 and w[0].isupper() and not acronym and not english_plural:  # not "MCPs", "Prov"
            k = skeleton(lw)
            cands = skel.get(k, []) or [c for sk in difflib.get_close_matches(k, list(skel), n=3, cutoff=0.8)
                                        if len(k) >= 4 for c in skel[sk]]
            fold = lw.translate(ACCENTS)
            scored = sorted(((difflib.SequenceMatcher(None, fold, c.translate(ACCENTS)).ratio(), c) for c in cands),
                            reverse=True)
            need = 0.75 if len(k) <= 3 else 0.68
            if scored and scored[0][0] >= need and (len(scored) == 1 or scored[0][0] - scored[1][0] > 0.05):
                return toks[scored[0][1]]
        return w

    return re.sub(r"[A-Za-zÆØÅæøå'’]+", fix, out)


def add(term: str, heard_as: str = "", path: Path | None = None) -> str:
    term, heard_as = term.strip(), heard_as.strip()
    if not term:
        return "Tell me the word."
    p = path or PATH
    with _lock:
        data = (yaml.safe_load(p.read_text()) if p.exists() else None) or {}
        words = data.setdefault("words", {}) or {}
        data["words"] = words
        key = next((k for k in words if k.lower() == term.lower()), term)
        heard = list(words.get(key) or [])
        if heard_as and heard_as.lower() != key.lower() and heard_as.lower() not in (h.lower() for h in heard):
            heard.append(heard_as)
        words[key] = heard
        header = "".join(l + "\n" for l in p.read_text().splitlines() if l.startswith("#")) if p.exists() else ""
        p.write_text(header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None))
    return f"Got it: {key}" + (f" (not {heard_as})." if heard_as else ".")


def prompt_block(max_auto: int = 120) -> str:
    """Names Claude should spell right: the manual list, then the most useful automatic ones (capped)."""
    words = list(load())
    have = {w.lower() for w in words}
    words += [t for t in auto_terms() if t.lower() not in have][:max_auto]
    return ("<vocabulary>\n" + ", ".join(words) + "\n</vocabulary>") if words else ""
