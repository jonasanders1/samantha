"""Look at, and check, how Samantha improves herself.

  python -m samantha.improve score [--days 7]   how requests went, against the period before
  python -m samantha.improve report             the same, plus lessons and skills, in words
  python -m samantha.improve review             write learning/review.md and open it
  python -m samantha.improve undo               take back the newest thing she learned on her own
  python -m samantha.improve tidy               merge and put away lessons now (Sonnet)
  python -m samantha.improve learn-past         learn lessons from every past miss once (one Haiku call each)
  python -m samantha.improve backfill           turn the old logs/guard.csv into episodes (once)
  python -m samantha.improve replay [--limit N] ask the guard the requests she got wrong again, in dry-run
                                                (nothing on the Mac changes), and judge whether she'd still miss
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
import subprocess
import sys

from . import episodes, lessons, profile

JUDGE = """You check whether a voice assistant now follows a lesson it learned from an earlier mistake. You get
the request, the turn before it (context), the earlier reply that went wrong, what the user said next, the lesson,
and the new reply. The new reply was made in a dry run: it could not change anything on the Mac, so judge what it
says it would do or asks, not whether the action happened. Reply with ONLY JSON:
{"fixed": true or false, "why": "one short line"}"""


def _context(case: dict) -> str:
    """Up to three turns before the case's request (within ten minutes), from the episodes: a follow-up only makes
    sense after them."""
    eps = episodes.load()
    for i, e in enumerate(eps):
        if (case.get("episode") and e.get("id") == case["episode"]) or e.get("request") == case["request"]:
            return "\n".join(f"User: {p.get('request', '')}\nAssistant: {p.get('reply', '')[:300]}"
                             for p in eps[max(0, i - 3):i] if p.get("time", "") >= _minus(e.get("time", ""), 600))
    return ""


def _minus(iso: str, seconds: float) -> str:
    try:
        return datetime.fromtimestamp(datetime.fromisoformat(iso).timestamp() - seconds).isoformat(timespec="seconds")
    except ValueError:
        return ""


def replay(limit: int = 10, ask=None, judge=None) -> list[dict]:
    """Run the guard on each replay case in dry-run, with the turn before it as context; a judge (Haiku) says
    whether the new reply follows the lesson. Returns [{request, reply, fixed, why}]."""
    cases = lessons.replay_cases()[-limit:]
    if not cases:
        return []
    if ask is None:
        from . import config as config_mod
        from .assistant import Assistant
        from .conversation import Conversation
        from .tools import macos

        macos.DRY_RUN = True
        conv = Conversation(speak=lambda s: None, notify=lambda a, b: None)
        conv.ask = lambda question, timeout=0: False  # dry-run: every "may I?" is a no
        guard = Assistant(config_mod.load(), conv).guard
        guard.record_episodes = False
        lessons.ENABLED[0] = True

        def ask(text: str, context: str = "") -> str:
            guard._prev_ep = None
            asyncio.run_coroutine_threadsafe(guard._drop(), guard.loop).result(15)  # each case starts fresh
            if context:
                guard._prev_ep = {"time": datetime.now().isoformat(timespec="seconds"), "request": context,
                                  "reply": ""}
                text = f"(Earlier in this conversation:\n{context})\n\n{text}"
            r = guard.ask(text)
            tools = ", ".join(t.split("__")[-1] for t in r.tools) or "none"
            return f"{' '.join(r.sentences) or r.text}\n[tools it called: {tools}]"
    out = []
    for c in cases:
        ctx = _context(c)
        try:
            reply = ask(c["request"], ctx)
        except TypeError:  # a test's ask(text)
            reply = ask(c["request"])
        verdict = lessons.parse((judge or (lambda u: lessons._ask(JUDGE, u, "haiku")))(
            f"Context: {ctx or '(none)'}\nRequest: {c['request']}\nEarlier reply: {c['bad_reply']}\n"
            f"User said next: {c['follow_up']}\nLesson: {c.get('lesson') or '(none)'}\nNew reply: {reply}"))
        out.append({"request": c["request"], "reply": reply[:300], "fixed": bool(verdict.get("fixed")),
                    "why": verdict.get("why", ""),
                    "had_lesson": bool(lessons.match(c["request"], ctx)) if c.get("lesson") else None})
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="samantha.improve", description="How Samantha improves herself")
    p.add_argument("command", choices=["score", "report", "review", "undo", "tidy", "backfill", "replay",
                                       "learn-past"])
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--limit", type=int, default=10)
    a = p.parse_args(argv)
    profile.ensure()
    if a.command == "score":
        s = episodes.scoreboard(a.days)
        print(episodes.say_score(s))
        print(json.dumps(s, indent=2, ensure_ascii=False))
    elif a.command == "report":
        print(lessons.report(a.days))
    elif a.command == "review":
        path = lessons.write_review()
        print(path)
        subprocess.run(["open", "-e", str(path)], check=False)
    elif a.command == "undo":
        print(lessons.undo_last())
    elif a.command == "tidy":
        print(lessons.tidy())
    elif a.command == "backfill":
        print(f"{episodes.backfill()} episodes from logs/guard.csv")
    elif a.command == "learn-past":
        print(lessons.learn_from_history())
    elif a.command == "replay":
        rows = replay(a.limit)
        if not rows:
            print("No replay cases yet: they're added when she learns from a correction.")
        for r in rows:
            print(f"{'FIXED ' if r['fixed'] else 'MISSED'}  {'' if r.get('had_lesson') else '(lesson not matched) '}"
                  f"{r['request'][:70]}  ({r['why']})")
        if rows:
            print(f"{sum(r['fixed'] for r in rows)}/{len(rows)} fixed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
