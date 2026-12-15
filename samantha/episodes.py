"""Every request Samantha answers becomes an episode, so she can tell what went well and what didn't.

An episode is one line in data/episodes/YYYY-MM.jsonl in your Samantha folder: the request, what she said, the
tools she used and which of them failed, how long it took, and which lessons and skills she had in front of her.
Secrets pass the secret filter first, as in the other logs.

How a turn went is read from what happened next, never asked:
  cancelled  you stopped her
  failed     an error, or she said she couldn't do it
  corrected  your next request, soon after, corrects her ("no, I meant ...", "nei, ...", "that's wrong")
  retried    your next request, soon after, asks for nearly the same thing again
  success    none of the above

scoreboard() sums that up per week; the learning_report voice tool and `python -m samantha.improve score` read it.
"""
from __future__ import annotations

import csv
import json
import re
import secrets
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from . import hidden, profile

FOLLOW_S = 180.0  # a next request within this many seconds can correct or retry the one before
OUTCOMES = ("success", "corrected", "retried", "failed", "cancelled")

CORRECTION = re.compile(
    r"^\s*(no|nope|nah|nei|neida|not that|not quite|wrong|stop)\b|"
    r"\b(that'?s (not|wrong|incorrect)|that is (not|wrong)|not what i|i (meant|said|asked)|you (forgot|missed|didn'?t)|"
    r"(it|that) didn'?t work|still (not|doesn'?t|isn'?t|wrong)|try again|do it again|wrong (one|app|file|person|"
    r"profile|account|chrome)|feil|ikke (det|riktig|sånn|slik)|jeg mente|prøv igjen|du glemte)\b", re.I)
GAVE_UP = re.compile(r"\b(sorry|couldn'?t|could not|can'?t|cannot|wasn'?t able|unable|didn'?t work|failed|"
                     r"beklager|klarte ikke|får ikke)\b", re.I)
STOP_WORDS = {"the", "and", "for", "you", "can", "please", "with", "that", "this", "what", "from", "into", "som",
              "det", "jeg", "meg", "kan", "til", "med", "now", "just", "samantha", "jarvis", "hey", "could", "would",
              "will", "some", "about", "like", "want", "need", "get", "make", "also", "then", "there", "it's", "i'm",
              "okay", "yeah", "yes", "new", "check", "one", "your", "my", "me", "have", "has", "was", "are", "not",
              "don't", "but", "all", "any", "out", "how", "why", "when", "where", "who", "its", "his", "her",
              "user", "ask", "asks", "asked", "say", "tell", "before", "after", "first", "instead", "never",
              "always", "don", "didn", "isn", "doesn", "they", "them", "their", "here", "let", "let's", "lets",
              "og", "det", "den", "har", "ikke", "hva", "kan", "skal", "vil"}


def _stem(w: str) -> str:
    for end in ("ing", "ed", "es", "s"):
        if len(w) > len(end) + 3 and w.endswith(end):
            return w[: -len(end)]
    return w


def words(s: str) -> set[str]:
    """The words that carry meaning, lightly stemmed (timers -> timer, sending -> send)."""
    return {_stem(w) for w in re.findall(r"[a-zæøå0-9']+", (s or "").lower())
            if len(w) > 2 and w not in STOP_WORDS and w.strip("'") not in STOP_WORDS}


def overlap(a: str | set, b: str | set) -> float:
    """Share of the smaller text's words that the other one has too (0..1)."""
    a, b = (words(a) if isinstance(a, str) else a), (words(b) if isinstance(b, str) else b)
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _dir() -> Path:
    return profile.path("episodes")


def _file(when: datetime) -> Path:
    return _dir() / f"{when:%Y-%m}.jsonl"


def new_id() -> str:
    return f"E{datetime.now():%y%m%d%H%M%S}{secrets.token_hex(2)}"


def record(request: str, res, lessons: list[str] | None = None, skills: list[str] | None = None,
           at: datetime | None = None, source: str = "live") -> dict:
    """Append one episode. res is an agent_core.TurnResult (or anything with the same fields)."""
    at = at or datetime.now()
    ep = {"id": new_id(), "time": at.isoformat(timespec="seconds"), "request": hidden.hide(request or "")[:500],
          "reply": hidden.hide(" ".join(getattr(res, "sentences", None) or [])
                               or getattr(res, "text", "") or "")[:600],
          "tools": list(getattr(res, "tools", None) or []),
          "tool_errors": [hidden.hide(e)[:200] for e in (getattr(res, "tool_errors", None) or [])],
          "error": getattr(res, "error", None) or "", "seconds": round(float(getattr(res, "seconds", 0) or 0), 2),
          "cost_usd": getattr(res, "cost_usd", None), "lessons": lessons or [], "skills": skills or [],
          "source": source}
    try:
        f = _file(at)
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ep, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return ep


def load(days: float | None = None) -> list[dict]:
    """Episodes, oldest first (the last `days` days, or all)."""
    since = datetime.now() - timedelta(days=days) if days else None
    out = []
    for f in sorted(_dir().glob("*.jsonl")) if _dir().exists() else []:
        if since and f.stem < f"{since:%Y-%m}":
            continue
        for ln in f.read_text(encoding="utf-8").splitlines():
            try:
                ep = json.loads(ln)
            except ValueError:
                continue
            if not since or ep.get("time", "") >= since.isoformat(timespec="seconds"):
                out.append(ep)
    out.sort(key=lambda e: e.get("time", ""))
    return out


def _t(ep: dict) -> float:
    try:
        return datetime.fromisoformat(ep["time"]).timestamp()
    except (KeyError, ValueError):
        return 0.0


def follows(prev: dict, nxt: dict) -> str | None:
    """'corrected' or 'retried' if nxt (soon after prev) corrects or repeats it, else None."""
    if not prev or not nxt or not 0 <= _t(nxt) - _t(prev) <= FOLLOW_S:
        return None
    if CORRECTION.search(nxt.get("request", "")):
        return "corrected"
    if overlap(prev.get("request", ""), nxt.get("request", "")) >= 0.6 and len(words(nxt.get("request", ""))) >= 2:
        return "retried"
    return None


def outcome(ep: dict, nxt: dict | None = None) -> str:
    err = ep.get("error") or ""
    if err == "cancelled":
        return "cancelled"
    if err:
        return "failed"
    after = follows(ep, nxt) if nxt else None
    if after:
        return after
    if GAVE_UP.search((ep.get("reply") or "")[:200]) and (ep.get("tool_errors") or not ep.get("tools")):
        return "failed"
    return "success"


def label(eps: list[dict]) -> list[dict]:
    """The same episodes with 'outcome' filled in from what came next."""
    for i, ep in enumerate(eps):
        ep["outcome"] = outcome(ep, eps[i + 1] if i + 1 < len(eps) else None)
    return eps


def scoreboard(days: int = 7) -> dict:
    """This period against the one before: counts per outcome, success rate, what tends to go wrong."""
    eps = label(load(days * 2))
    cut = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    now = [e for e in eps if e["time"] >= cut]
    before = [e for e in eps if e["time"] < cut]

    def rate(xs):
        return round(sum(e["outcome"] == "success" for e in xs) / len(xs), 3) if xs else None

    bad = [e for e in now if e["outcome"] != "success"]
    tools = Counter(t.split(":")[0] for e in bad for t in (e.get("tool_errors") or []))
    secs = sorted(e.get("seconds") or 0 for e in now)
    return {"days": days, "turns": len(now), "outcomes": dict(Counter(e["outcome"] for e in now)),
            "success_rate": rate(now), "before_rate": rate(before), "before_turns": len(before),
            "median_s": secs[len(secs) // 2] if secs else None, "failing_tools": tools.most_common(5),
            "examples": [{"request": e["request"][:120], "outcome": e["outcome"]} for e in bad[-5:]]}


def say_score(s: dict) -> str:
    if not s["turns"]:
        return f"No requests in the last {s['days']} days yet."
    pct = round(100 * (s["success_rate"] or 0))
    out = f"In the last {s['days']} days: {s['turns']} requests, {pct}% went fine"
    if s["before_rate"] is not None and s["before_turns"]:
        diff = pct - round(100 * s["before_rate"])
        out += f" ({'up' if diff >= 0 else 'down'} {abs(diff)} points from the {s['days']} days before)"
    o = s["outcomes"]
    parts = [f"{o[k]} {k}" for k in ("corrected", "retried", "failed", "cancelled") if o.get(k)]
    return out + (". " + ", ".join(parts) + "." if parts else ".")


def backfill(csv_path: Path | None = None) -> int:
    """Turn the old logs/guard.csv into episodes once, so the scoreboard has a history. Returns how many."""
    if _dir().exists() and any(_dir().glob("*.jsonl")):
        return 0
    p = csv_path or (profile.path("logs") / "guard.csv")
    if not p.exists():
        return 0
    n = 0
    with p.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                at = datetime.fromisoformat(row.get("time") or "")
            except ValueError:
                continue

            class R:  # the CSV's fields under TurnResult's names
                sentences = [row.get("reply") or ""]
                tools = [t for t in (row.get("tools") or "").split(";") if t]
                tool_errors: list = []
                error = row.get("error") or ""
                seconds = float(row.get("seconds") or 0)
                cost_usd = float(row["cost_usd"]) if row.get("cost_usd") else None
            record(row.get("request") or "", R, at=at, source="guard.csv")
            n += 1
    return n


def recent(n: int = 2) -> list[dict]:
    """The last n episodes (this month and last), oldest first."""
    return load(40)[-n:]


__all__ = ["record", "load", "label", "outcome", "follows", "scoreboard", "say_score", "backfill", "recent",
           "words", "overlap"]

_ = time  # used by callers through record(); keeps the import for type checkers
