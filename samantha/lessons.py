"""Samantha learns from her own mistakes, uses it on the next request, and can undo any of it.

The loop:
1. Every turn is an episode (episodes.py). When your next request corrects her, repeats the last one, or follows
   one that failed, a small model (Haiku, no tools, through your Claude Code login) reads both turns, the miss
   and the fix, and writes at most one lesson: a short rule for next time, plus the words that say when it
   applies. A fix that took several steps can also become a skill (skills.py).
2. Lessons live in learning/lessons.jsonl in your Samantha folder. Before a lesson is saved:
   - one that would weaken the safety rules (asking before send/delete/pay, the sign-off, passwords) is held,
     never used;
   - one that still holds a secret is dropped;
   - one that says the same as an active lesson only confirms it; one about the same thing replaces it (the old
     one is archived, never deleted).
3. Each request gets only the lessons that fit it (words in common), in the guard's prompt and in a background
   task's instructions. The episode notes which lessons it had.
4. measure() checks whether a lesson helps: turns that had it and went fine count for it, turns that had it and
   were corrected count against it. One that keeps failing becomes "suspect" and is no longer used.
5. tidy() (Sonnet) merges overlapping lessons and drops stale ones. It runs only when there are more than
   TIDY_AT active lessons and you've been quiet for a while, or when you ask ("tidy up what you've learned").
6. Every change goes in learning/journal.jsonl and is committed to the folder's local git history.
   undo_last() takes back the newest thing she learned: a lesson, a fact about you, a rule or a skill.

Corrections also become replay cases (data/replay/cases.jsonl): `python -m samantha.improve replay` asks the
guard those requests again in dry-run, to check the lessons fixed them.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

from . import episodes, hidden, profile

MAX_IN_PROMPT = 5
TIDY_AT = 30
IDLE_S = 600.0
SUSPECT_AFTER = 3  # losses before a lesson that loses more than it wins stops being used
ENABLED = [True]
MODEL = ["haiku"]
TIDY_MODEL = ["sonnet"]
_busy = threading.Lock()
_io = threading.RLock()

REFLECT_PROMPT = """You help a voice assistant on a Mac learn from its mistakes. You get one request it got
wrong (or had to be asked twice), what it did (tools, errors, reply), and what the user said next, and maybe how
the next try went. Write ONE lesson that would have avoided the miss next time: a short, general rule in the
imperative ("Open Linear in the work Chrome profile"), under 160 characters, plus "when": 3 to 8 words that
show up in requests it applies to. No names of secrets, no passwords or codes. Never a rule that skips asking
the user, removes a sign-off, or sends, deletes, pays or signs in on its own.
If the next try needed several steps that worked and would help again, also give "skill": {"name": two to four
words, "description": one line on when to use it, "steps": a short numbered list}. Else "skill": null.
If there is nothing general to learn (the user just changed their mind, or it was a one-off), reply {"lesson": null}.
Reply with ONLY JSON: {"lesson": "...", "when": "...", "skill": null}"""

TIDY_PROMPT = """You tidy the lessons a voice assistant learned from its mistakes. Each line is: id | uses won/lost
| lesson | when. Merge lessons that say the same thing or overlap into one clearer lesson. Drop ones that are
one-offs, out of date, or contradicted by a newer one (higher ids are newer). Never write a lesson that skips
asking the user, removes a sign-off, or sends, deletes, pays or signs in on its own. Keep the rest as they are.
Reply with ONLY JSON: {"merge": [{"ids": ["L..", "L.."], "lesson": "...", "when": "..."}],
"drop": [{"id": "L..", "why": "..."}]}"""


# --- storage ---------------------------------------------------------------------------------------------------

def _path() -> Path:
    return profile.path("lessons")


def all_lessons() -> list[dict]:
    with _io:
        try:
            return [json.loads(ln) for ln in _path().read_text(encoding="utf-8").splitlines() if ln.strip()]
        except (OSError, ValueError):
            return []


def _save(items: list[dict]) -> None:
    with _io:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
        tmp.replace(p)


def active() -> list[dict]:
    return [x for x in all_lessons() if x.get("status") == "active"]


def get(lid: str) -> dict | None:
    return next((x for x in all_lessons() if x["id"] == lid), None)


def _update(lid: str, **changes) -> dict | None:
    with _io:
        items = all_lessons()
        for x in items:
            if x["id"] == lid:
                x.update(changes, updated=_now())
                _save(items)
                return x
    return None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- journal and undo ------------------------------------------------------------------------------------------

def journal(kind: str, action: str, ref: str, text: str = "", **extra) -> dict:
    """Note one change to what she knows (kind: lesson, fact, rule, skill) and commit the folder."""
    ev = {"id": f"J{secrets.token_hex(4)}", "time": _now(), "kind": kind, "action": action, "ref": ref,
          "text": text[:300], **extra}
    with _io:
        p = profile.path("journal")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    _commit(f"learning: {action} {kind}: {text[:60]}")
    return ev


def journal_events() -> list[dict]:
    try:
        return [json.loads(ln) for ln in profile.path("journal").read_text(encoding="utf-8").splitlines()
                if ln.strip()]
    except (OSError, ValueError):
        return []


COMMIT = [True]  # tests turn this off


def _commit(message: str) -> None:
    if COMMIT[0]:
        threading.Thread(target=profile.commit, args=(message,), daemon=True, name="home-commit").start()


def undo_last() -> str:
    """Take back the newest thing she learned on her own (lesson, fact, rule or skill)."""
    events = journal_events()
    undone = {e.get("undoes") for e in events if e["action"] == "undo"}
    for ev in reversed(events):
        if ev["action"] not in ("add", "replace", "merge") or ev["id"] in undone:
            continue
        kind, ref, text = ev["kind"], ev["ref"], ev.get("text", "")
        if kind == "lesson":
            _update(ref, status="archived", reason="undone")
            for old in ev.get("replaced") or []:
                _update(old, status="active", reason="", superseded_by="")
        elif kind == "fact":
            _drop_line(profile.path("facts"), text)
        elif kind == "rule":
            _drop_line(profile.path("learned"), text)
        elif kind == "skill":
            from . import skills

            skills.set_status(ref, "archived")
        journal(kind, "undo", ref, text, undoes=ev["id"])
        return f"Okay, I unlearned the {kind}: {text}"
    return "There's nothing I learned on my own to undo."


def _drop_line(p: Path, text: str) -> None:
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    key = text.strip().rstrip(".").lower()
    keep = [ln for ln in lines if not (ln.startswith("- ") and ln[2:].lower().startswith(key))]
    p.write_text("\n".join(keep) + "\n", encoding="utf-8")


# --- adding, matching ------------------------------------------------------------------------------------------

def add(text: str, when: str = "", source: str = "", area: str = "") -> tuple[str, dict | None]:
    """Save one lesson. Returns (what happened, the lesson or None)."""
    from .routing import LOCKED

    text = re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'").rstrip(".")[:200]
    when = re.sub(r"\s+", " ", str(when or "")).strip()[:120]
    if not text:
        return "empty", None
    if hidden.PLACEHOLDER.search(text) or hidden.hide(text) != text:
        return "secret", None
    with _io:
        items = all_lessons()
        lesson = {"id": f"L{datetime.now():%y%m%d%H%M%S}{secrets.token_hex(2)}", "text": text, "when": when,
                  "area": area, "source": source, "status": "active", "created": _now(), "updated": _now(),
                  "confirmed": 0, "wins": 0, "losses": 0}
        if LOCKED.search(text):
            lesson.update(status="held", reason="would weaken a safety rule")
            items.append(lesson)
            _save(items)
            journal("lesson", "held", lesson["id"], text)
            return "held", lesson
        live = [x for x in items if x.get("status") == "active"]
        same = next((x for x in live if _same(text, x["text"])), None)
        if same:
            same["confirmed"] = same.get("confirmed", 0) + 1
            same["updated"] = _now()
            _save(items)
            return "known", same
        near = [x for x in live if overlap_lesson(text, x) >= 0.5 and _same_topic(when, x)]
        for x in near:
            x.update(status="archived", superseded_by=lesson["id"], reason="replaced by a newer lesson",
                     updated=_now())
        items.append(lesson)
        _save(items)
    journal("lesson", "replace" if near else "add", lesson["id"], text, replaced=[x["id"] for x in near])
    _maybe_schedule_tidy()
    return ("replaced" if near else "added"), lesson


def _same(a: str, b: str) -> bool:
    """Says the same thing: most words of the longer one are shared (min-based overlap would call a longer,
    sharper lesson a duplicate of a shorter one)."""
    wa, wb = episodes.words(a), episodes.words(b)
    return bool(wa and wb) and len(wa & wb) / max(len(wa), len(wb)) >= 0.75


def overlap_lesson(text: str, x: dict) -> float:
    return episodes.overlap(text, x.get("text", ""))


def _same_topic(when: str, x: dict) -> bool:
    return not when or not x.get("when") or episodes.overlap(when, x["when"]) >= 0.34


def match(request: str, context: str = "", k: int = MAX_IN_PROMPT) -> list[dict]:
    """The active lessons that fit this request, best first. context (the turn just before: what was asked and
    said) counts half, so a follow-up like "the number is 9 6..." still finds the lesson about sending messages.
    A lesson's "when" words count double its text's."""
    if not ENABLED[0]:
        return []
    want, around = episodes.words(request), episodes.words(context) - episodes.words(request)
    if not want and not around:
        return []
    scored = []
    for x in active():
        when, text = episodes.words(x.get("when", "")), episodes.words(x.get("text", ""))

        def weight(w):
            return 2.0 if w in when else 1.0 if w in text else 0.0
        score = sum(weight(w) for w in want) + 0.5 * sum(weight(w) for w in around)
        shared = {w for w in want | around if weight(w)}
        if score >= 2.0 and len(shared) >= 2:  # one common word ("open") is not enough
            scored.append((score + 0.1 * x.get("confirmed", 0), x))
    scored.sort(key=lambda s: -s[0])
    return [x for _, x in scored[:k]]


def prompt_block(found: list[dict]) -> str:
    if not found:
        return ""
    return ("<lessons>\nRules you learned from your own mistakes with this user. Each one exists because you got "
            "this kind of request wrong before. Follow every one that applies to this request, unless the user now "
            "says otherwise (they never change the confirmation, sign-off or password rules):\n"
            + "\n".join(f"- {x['text']}" for x in found) + "\n</lessons>")


# --- does it help? ---------------------------------------------------------------------------------------------

def measure(eps: list[dict] | None = None) -> list[str]:
    """Count wins and losses for every lesson from the labelled episodes; mark the ones that keep failing
    'suspect'. Returns the ids that just became suspect."""
    eps = episodes.label(eps if eps is not None else episodes.load(120))
    score: dict[str, list[int]] = {}
    for e in eps:
        for lid in e.get("lessons") or []:
            s = score.setdefault(lid, [0, 0])
            s[0 if e["outcome"] == "success" else 1] += e["outcome"] != "cancelled"
    flagged = []
    with _io:
        items = all_lessons()
        for x in items:
            if x["id"] not in score:
                continue
            x["wins"], x["losses"] = score[x["id"]]
            if x["status"] == "active" and x["losses"] >= SUSPECT_AFTER and x["losses"] > 2 * x["wins"]:
                x.update(status="suspect", reason=f"lost {x['losses']} of {x['wins'] + x['losses']} uses",
                         updated=_now())
                flagged.append(x["id"])
        if score:
            _save(items)
    for lid in flagged:
        journal("lesson", "suspect", lid, (get(lid) or {}).get("text", ""))
    return flagged


# --- learning from a miss --------------------------------------------------------------------------------------

def _describe(ep: dict) -> str:
    return (f"Request: {ep.get('request', '')}\nTools: {', '.join(ep.get('tools') or []) or 'none'}\n"
            f"Tool errors: {'; '.join(ep.get('tool_errors') or []) or 'none'}\nError: {ep.get('error') or 'none'}\n"
            f"Reply: {ep.get('reply', '')[:500]}")


def needs_reflection(prev: dict | None, cur: dict) -> str | None:
    """Why the turn before this one is worth learning from, or None."""
    if not prev:
        return None
    how = episodes.follows(prev, cur)
    if how:
        return how
    if episodes.outcome(prev) == "failed" and prev.get("error") != "cancelled" and \
            episodes.overlap(prev.get("request", ""), cur.get("request", "")) >= 0.4:
        return "failed"
    return None


def parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _ask(system: str, user: str, model: str) -> str:
    async def go() -> str:
        from claude_agent_sdk import ClaudeAgentOptions, query
        from claude_agent_sdk.types import ResultMessage

        profile.home().mkdir(parents=True, exist_ok=True)
        opts = ClaudeAgentOptions(model=model, setting_sources=[], tools=[], max_turns=1, system_prompt=system,
                                  cwd=str(profile.home()))

        async def prompts():
            yield {"type": "user", "message": {"role": "user", "content": user}}
        out = ""
        async for m in query(prompt=prompts(), options=opts):
            if isinstance(m, ResultMessage):
                out = m.result or ""
        return out
    return asyncio.run(asyncio.wait_for(go(), 120))


def reflect(prev: dict, cur: dict, why: str, ask=None) -> dict:
    """Ask the model for a lesson (and maybe a skill) from a miss and the turn after it; save them.
    Returns {'lesson': (status, lesson) | None, 'skill': name | None}."""
    user = hidden.hide(f"WHAT WENT WRONG ({why}):\n{_describe(prev)}\n\nWHAT THE USER SAID NEXT, AND HOW THAT "
                       f"WENT:\n{_describe(cur)}")
    d = parse(ask(user) if ask else _ask(REFLECT_PROMPT, user, MODEL[0]))
    out: dict = {"lesson": None, "skill": None}
    if d.get("lesson"):
        out["lesson"] = add(str(d["lesson"]), str(d.get("when") or ""), source=prev.get("id", ""))
        add_replay_case(prev, cur, out["lesson"][1])
    sk = d.get("skill")
    if isinstance(sk, dict) and sk.get("name") and sk.get("steps") and episodes.outcome(cur) == "success":
        from . import skills

        out["skill"] = skills.add(str(sk["name"]), str(sk.get("description") or ""), sk["steps"],
                                  source=cur.get("id", ""))
    return out


def after_turn(cur: dict, prev: dict | None, ask=None) -> threading.Thread | None:
    """Called by the guard after each turn: learn from the turn before if it went wrong. Runs in the
    background and never disturbs the conversation."""
    why = needs_reflection(prev, cur) if ENABLED[0] else None
    if not why or not _busy.acquire(blocking=False):
        return None

    def go():
        try:
            r = reflect(prev, cur, why, ask=ask)
            if r["lesson"] and r["lesson"][0] in ("added", "replaced"):
                print(f"Lesson: {r['lesson'][1]['text']}", flush=True)
                try:
                    from . import transcript

                    transcript.note(f"Learned from a mistake: {r['lesson'][1]['text']}")
                except Exception:  # noqa: BLE001
                    pass
            measure()
        except Exception as e:  # noqa: BLE001 - learning is a bonus
            print(f"Reflection skipped: {e!r}"[:200], flush=True)
        finally:
            _busy.release()

    t = threading.Thread(target=go, daemon=True, name="reflect")
    t.start()
    return t


def learn_from_history(days: float = 365, ask=None, log=print) -> dict:
    """Go through past episodes once and learn from every miss that has a follow-up (a fresh start, or after a
    backfill). Sequential, one small model call per miss. Returns counts per result."""
    eps = episodes.load(days)
    counts: dict[str, int] = {}
    for prev, cur in zip(eps, eps[1:]):
        why = needs_reflection(prev, cur)
        if not why:
            continue
        try:
            r = reflect(prev, cur, why, ask=ask)
            status = r["lesson"][0] if r["lesson"] else "nothing to learn"
            log(f"[{why}] {prev.get('request', '')[:60]!r} -> {status}"
                + (f": {r['lesson'][1]['text']}" if r["lesson"] and r["lesson"][1] else ""))
        except Exception as e:  # noqa: BLE001
            status = "error"
            log(f"[{why}] {prev.get('request', '')[:60]!r} -> error {e!r}"[:200])
        counts[status] = counts.get(status, 0) + 1
    measure()
    return counts


# --- replay cases ----------------------------------------------------------------------------------------------

def add_replay_case(prev: dict, cur: dict, lesson: dict | None) -> None:
    try:
        d = profile.path("replay")
        d.mkdir(parents=True, exist_ok=True)
        with (d / "cases.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": _now(), "episode": prev.get("id", ""), "request": prev.get("request", ""),
                                 "bad_reply": prev.get("reply", ""),
                                 "follow_up": cur.get("request", ""), "lesson": (lesson or {}).get("text", "")},
                                ensure_ascii=False) + "\n")
    except OSError:
        pass


def replay_cases() -> list[dict]:
    try:
        return [json.loads(ln) for ln in (profile.path("replay") / "cases.jsonl").read_text().splitlines() if ln]
    except (OSError, ValueError):
        return []


# --- tidying ---------------------------------------------------------------------------------------------------

def tidy(ask=None) -> str:
    """Merge overlapping lessons and drop stale ones (Sonnet). Nothing is deleted: replaced ones are archived."""
    measure()
    live = active()
    if len(live) < 2:
        return "There's not enough learned yet to tidy."
    lines = "\n".join(f"{x['id']} | {x.get('wins', 0)}/{x.get('losses', 0)} | {x['text']} | {x.get('when', '')}"
                      for x in live)
    d = parse(ask(lines) if ask else _ask(TIDY_PROMPT, lines, TIDY_MODEL[0]))
    ids = {x["id"] for x in live}
    merged = dropped = 0
    for m in d.get("merge") or []:
        group = [i for i in (m.get("ids") or []) if i in ids]
        if len(group) < 2 or not m.get("lesson"):
            continue
        status, new = add(str(m["lesson"]), str(m.get("when") or ""), source="tidy")
        if not new or status == "held":
            continue
        for i in group:
            if i != new["id"]:
                _update(i, status="archived", superseded_by=new["id"], reason="merged")
        journal("lesson", "merge", new["id"], new["text"], replaced=group)
        merged += 1
    for x in d.get("drop") or []:
        if x.get("id") in ids and (get(x["id"]) or {}).get("status") == "active":
            _update(x["id"], status="archived", reason=f"tidied: {str(x.get('why') or '')[:100]}")
            journal("lesson", "archive", x["id"], (get(x["id"]) or {}).get("text", ""))
            dropped += 1
    _pending[0] = False
    return f"Tidied what I learned: merged {merged} group{'s' * (merged != 1)}, put away {dropped}, " \
           f"{len(active())} lessons in use."


_pending = [False]
_last_turn = [time.time()]


def touch() -> None:
    """The user just asked something: a tidy waits until they've been quiet for IDLE_S."""
    _last_turn[0] = time.time()


def _maybe_schedule_tidy() -> None:
    if _pending[0] or len(active()) <= TIDY_AT:
        return
    _pending[0] = True

    def wait():
        while _pending[0]:
            time.sleep(30)
            if time.time() - _last_turn[0] >= IDLE_S and _busy.acquire(blocking=False):
                try:
                    print(tidy(), flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"Tidy skipped: {e!r}"[:200], flush=True)
                    _pending[0] = False
                finally:
                    _busy.release()
    threading.Thread(target=wait, daemon=True, name="tidy-when-idle").start()


# --- what she can say about it ---------------------------------------------------------------------------------

def report(days: int = 7) -> str:
    s = episodes.scoreboard(days)
    lines = [episodes.say_score(s)]
    since = (datetime.now().timestamp() - days * 86400)
    new = [x for x in all_lessons() if x.get("status") == "active" and
           datetime.fromisoformat(x["created"]).timestamp() >= since]
    lines.append(f"{len(active())} lessons in use" + (f", {len(new)} new this week" if new else "") + ".")
    if new:
        lines.append("Newest: " + "; ".join(x["text"] for x in new[-3:]) + ".")
    sus = [x for x in all_lessons() if x.get("status") == "suspect"]
    if sus:
        lines.append(f"{len(sus)} lesson{'s' * (len(sus) != 1)} didn't help and {'are' if len(sus) != 1 else 'is'} "
                     "no longer used.")
    from . import skills

    sk = skills.all_skills()
    if sk:
        lines.append(f"Skills: {sum(x['status'] == 'active' for x in sk)} proven, "
                     f"{sum(x['status'] == 'candidate' for x in sk)} still on trial.")
    return " ".join(lines)


def write_review() -> Path:
    """learning/review.md: everything she learned on her own, for reading and editing in a text editor."""
    from . import skills

    s = episodes.scoreboard(7)
    out = ["# What Samantha learned on her own", "",
           "Say \"undo the last thing you learned\" or use the menu to take something back. Lessons are in "
           "lessons.jsonl; skills in skills/. Nothing here is ever sent anywhere.", "",
           "## How it's going", "", episodes.say_score(s), ""]
    for title, status in (("Lessons in use", "active"), ("Not used: didn't help", "suspect"),
                          ("Held: would weaken a safety rule", "held")):
        xs = [x for x in all_lessons() if x.get("status") == status]
        if xs:
            out += [f"## {title}", ""] + [f"- {x['text']}  _(when: {x.get('when') or '-'}; "
                                          f"{x.get('wins', 0)} won, {x.get('losses', 0)} lost; {x['id']})_"
                                          for x in xs] + [""]
    sk = skills.all_skills()
    if sk:
        out += ["## Skills", ""] + [f"- **{x['name']}** ({x['status']}): {x['description']}" for x in sk] + [""]
    ev = journal_events()[-15:]
    if ev:
        out += ["## Latest changes", ""] + [f"- {e['time'][:16]} {e['action']} {e['kind']}: {e.get('text', '')}"
                                            for e in reversed(ev)] + [""]
    p = profile.path("review")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(out), encoding="utf-8")
    return p
