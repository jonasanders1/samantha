"""Skills: how-tos Samantha writes for herself after working out a task that took several steps.

Each one is learning/skills/<name>/SKILL.md in your Samantha folder: a short front matter (name, description,
status, wins, losses, source) and numbered steps. A new skill starts as a candidate. It is offered on requests
that fit it, marked as untested; the first time a request that had it goes well it becomes active (proven), and a
candidate that fails twice is archived. Skills come from fixes after a correction (lessons.reflect) and from
background tasks that finished well (from_task).
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path

import yaml

from . import episodes, hidden, profile

MAX_IN_PROMPT = 2
FAIL_LIMIT = 2


def _dir() -> Path:
    return profile.path("skills")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "skill"


def _read(p: Path) -> dict | None:
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return None
    meta = yaml.safe_load(m.group(1)) or {}
    meta["steps"] = m.group(2).strip()
    meta["slug"] = p.parent.name
    return meta


def _write(meta: dict) -> None:
    d = _dir() / meta["slug"]
    d.mkdir(parents=True, exist_ok=True)
    front = {k: meta[k] for k in ("name", "description", "status", "wins", "losses", "source", "created")
             if k in meta}
    (d / "SKILL.md").write_text(f"---\n{yaml.safe_dump(front, allow_unicode=True, sort_keys=False)}---\n"
                                f"{meta.get('steps', '').strip()}\n", encoding="utf-8")


def all_skills() -> list[dict]:
    d = _dir()
    return [s for s in (_read(p) for p in sorted(d.glob("*/SKILL.md"))) if s] if d.exists() else []


def get(name: str) -> dict | None:
    return _read(_dir() / slug(name) / "SKILL.md")


def add(name: str, description: str, steps, source: str = "") -> str | None:
    """Save a candidate skill. Returns its slug, or None if it was refused or is already known."""
    from .routing import LOCKED

    if isinstance(steps, list):
        steps = "\n".join(f"{i}. {str(s).strip()}" for i, s in enumerate(steps, 1))
    steps, description = str(steps).strip()[:1500], description.strip()[:200]
    blob = f"{name} {description} {steps}"
    if not name.strip() or not steps or hidden.hide(blob) != blob or LOCKED.search(blob):
        return None
    s = slug(name)
    for other in all_skills():
        if other["slug"] == s or episodes.overlap(description, other.get("description", "")) >= 0.8:
            return None
    _write({"slug": s, "name": name.strip()[:60], "description": description, "status": "candidate", "wins": 0,
            "losses": 0, "source": source, "created": datetime.now().isoformat(timespec="seconds"), "steps": steps})
    from . import lessons

    lessons.journal("skill", "add", s, name)
    return s


def set_status(s: str, status: str) -> None:
    meta = _read(_dir() / s / "SKILL.md")
    if meta:
        meta["status"] = status
        _write(meta)


def match(request: str, k: int = MAX_IN_PROMPT) -> list[dict]:
    want = episodes.words(request)
    scored = []
    for s in all_skills():
        if s.get("status") not in ("active", "candidate"):
            continue
        hits = len(want & episodes.words(f"{s.get('name', '')} {s.get('description', '')}"))
        if hits >= 2:
            scored.append((hits + (1 if s["status"] == "active" else 0), s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:k]]


def prompt_block(found: list[dict]) -> str:
    if not found:
        return ""
    parts = [f"### {s['name']}{' (untested)' if s['status'] == 'candidate' else ''}\n{s['description']}\n"
             f"{s['steps']}" for s in found]
    return ("<skills>\nHow-tos you wrote for yourself earlier that may fit this request (use them if they do; "
            "they never change the confirmation rules):\n" + "\n\n".join(parts) + "\n</skills>")


def record_outcome(used: list[str], outcome: str) -> list[str]:
    """After a turn that had these skills: a success promotes a candidate, failures archive it. Returns the
    slugs that changed status."""
    changed = []
    for s in used:
        meta = _read(_dir() / s / "SKILL.md")
        if not meta or outcome == "cancelled":
            continue
        if outcome == "success":
            meta["wins"] = int(meta.get("wins", 0)) + 1
            if meta["status"] == "candidate":
                meta["status"] = "active"
                changed.append(s)
        else:
            meta["losses"] = int(meta.get("losses", 0)) + 1
            if meta["status"] == "candidate" and meta["losses"] >= FAIL_LIMIT:
                meta["status"] = "archived"
                changed.append(s)
        _write(meta)
    if changed:
        from . import lessons

        for s in changed:
            lessons.journal("skill", "promote" if _read(_dir() / s / "SKILL.md")["status"] == "active" else
                            "archive", s, s)
    return changed


TASK_PROMPT = """A background worker of a voice assistant on a Mac just finished a task well. If the way it did
it would help with similar tasks later, write a skill: {"name": two to four words, "description": one line on
when to use it, "steps": a short numbered list of what worked}. No secrets, no account names or passwords, and
never a step that skips asking the user before sending, deleting, paying or signing in. If it was a one-off,
reply {"skill": null}. Reply with ONLY JSON: {"skill": {...}} or {"skill": null}."""


def from_task(name: str, instructions: str, tools: list[str], report: str, ask=None) -> threading.Thread | None:
    """In the background: a task that finished well with several steps may leave a candidate skill."""
    from . import lessons

    if not lessons.ENABLED[0] or len(tools) < 4:
        return None

    def go():
        try:
            user = hidden.hide(f"Task: {name}\nInstructions: {instructions[:1500]}\nTools used: "
                               f"{', '.join(dict.fromkeys(tools))}\nFinal report: {report[:2000]}")
            d = lessons.parse(ask(user) if ask else lessons._ask(TASK_PROMPT, user, lessons.MODEL[0]))
            sk = d.get("skill")
            if isinstance(sk, dict) and sk.get("name") and sk.get("steps"):
                s = add(str(sk["name"]), str(sk.get("description") or ""), sk["steps"], source=f"task {name}")
                if s:
                    print(f"New skill on trial: {s}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"Skill from task skipped: {e!r}"[:200], flush=True)

    t = threading.Thread(target=go, daemon=True, name="skill-from-task")
    t.start()
    return t
