"""Standing permissions: once you say yes to a kind of step, Samantha doesn't ask again.

Each yes is remembered in rules/permissions.yaml in your Samantha folder (yours to read and edit, versioned with
the rest of the folder): which kind of step, when you allowed it, and the question she asked. Next time the same
kind of step runs without a question, in the guard and in background tasks, after a restart too.

Never remembered, asked every time (your rule): sending anything on your behalf (mail, messages, posts,
invites, shares), deleting anything, and paying or buying.

"What have you got permission for?" lists them; "stop doing X without asking" takes one back (voice tool
permissions), or delete its line in the file.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime

import yaml

from . import profile

ENABLED = [True]
COMMIT = [True]  # tests turn this off
_lock = threading.Lock()

MONEY = re.compile(r"(^|_)(pay|payment|purchase|buy|order|checkout|charge|refund|transfer|donate|subscribe|"
                   r"invoice|billing|budget|boost|ads?|campaign)(_|$)", re.I)
MONEY_LABEL = re.compile(r"\b(pay|pay now|buy|buy now|purchase|order|place order|checkout|check out|transfer|"
                         r"donate|book now|betal|kjøp|bestill|overfør)\b", re.I)
SEND_LABEL = re.compile(r"\b(send|send now|reply all|forward|post|publish|tweet|share|del med|sende|svar alle|"
                        r"videresend|publiser)\b", re.I)
DELETE_LABEL = re.compile(r"\b(delete|remove|trash|erase|discard|empty trash|slett|fjern|forkast|tøm)\b", re.I)
SENDING_BASH = re.compile(r"\bcurl\b[^|]*(-X\s*(POST|PUT|PATCH|DELETE)|--data|-d\s|-F\s|--form)|\b(sendmail|mail\s+-s)\b|"
                          r"\bgh\s+(pr\s+(create|comment|review)|issue\s+(create|comment))|\bgit\s+push\b|"
                          r"\b(npm|yarn|pnpm)\s+publish\b|\bparadev\s+\S+\s+send\b|"
                          r"\b(send\w*|reply|forward|post|tweet|publish|delete|remove|empty|pay|buy|purchase)\b", re.I)

HEADER = """# What Samantha may do without asking again: each line is a kind of step you said yes to once.
# Delete a line to make her ask again. Sending, deleting and paying are never kept here: they always ask.
"""


def _path():
    return profile.path("permissions")


def always_asks(tool_name: str, tool_input: dict, question: str = "") -> bool:
    """Sending, deleting and money: a yes is never remembered for these."""
    from .agent_core import is_delete, is_send

    inp = tool_input or {}
    short = tool_name.split("__")[-1]
    if is_send(tool_name) or is_delete(tool_name, inp) or MONEY.search(short):
        return True
    if tool_name == "Bash":
        return bool(SENDING_BASH.search(str(inp.get("command", ""))))
    if tool_name.startswith("mcp__samantha__ui_") or tool_name.endswith("imap_mail_send"):
        q = str(question or "")
        return bool(SEND_LABEL.search(q) or DELETE_LABEL.search(q) or MONEY_LABEL.search(q)) or \
            tool_name.endswith("imap_mail_send")
    return False


def key(tool_name: str, tool_input: dict, question: str = "") -> str | None:
    """The kind of step a yes covers: a tool, a file tool in one folder, a program (and subcommand), or one button
    in one app."""
    inp = tool_input or {}
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        return f"{tool_name} in {os.path.dirname(os.path.expanduser(path))}" if path else None
    if tool_name == "Bash":
        cmd = str(inp.get("command", "")).strip()
        cmd = re.split(r"\s*(?:&&|\|\||;|\|)\s*", re.sub(r"^(cd\s+\S+\s*&&\s*)+", "", cmd))[0]
        words = [w for w in cmd.split() if not re.match(r"^\w+=", w)][:3]
        if not words:
            return None
        prog = os.path.basename(words[0])
        sub = next((w for w in words[1:] if re.match(r"^[a-z][\w-]*$", w)), "")
        return f"Bash: {prog}{' ' + sub if sub and prog in SUBCOMMANDS else ''}"
    if tool_name.startswith("mcp__samantha__ui_"):
        q = re.sub(r"\s*\(.*?\)", "", str(question or "")).strip().rstrip("?")
        return f"In apps: {q}" if q else None
    if tool_name.startswith("mcp__"):
        return tool_name
    return None


SUBCOMMANDS = {"git", "gh", "npm", "pnpm", "yarn", "brew", "pip", "uv", "docker", "paradev", "vercel", "supabase",
               "python", "python3", "node", "npx", "make", "cargo", "go", "defaults", "launchctl", "osascript"}


def load() -> dict:
    try:
        d = yaml.safe_load(_path().read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {str(g["step"]): g for g in d.get("allowed") or [] if isinstance(g, dict) and g.get("step")}


def _save(items: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump({"allowed": list(items.values())}, allow_unicode=True, sort_keys=False, width=110)
    p.write_text(HEADER + "\n" + body, encoding="utf-8")


def allowed(tool_name: str, tool_input: dict, question: str = "") -> bool:
    if not ENABLED[0] or always_asks(tool_name, tool_input, question):
        return False
    k = key(tool_name, tool_input, question)
    return bool(k) and k in load()


def remember(tool_name: str, tool_input: dict, question: str = "", who: str = "") -> str | None:
    """After a yes: keep it, unless it's a send, a delete or money. Returns the key kept."""
    if not ENABLED[0] or always_asks(tool_name, tool_input, question):
        return None
    k = key(tool_name, tool_input, question)
    if not k:
        return None
    with _lock:
        items = load()
        if k in items:
            return k
        items[k] = {"step": k, "since": datetime.now().isoformat(timespec="minutes"),
                    "asked": re.sub(r"\s+", " ", str(question))[:160], **({"by": who} if who else {})}
        _save(items)
    if COMMIT[0]:
        threading.Thread(target=profile.commit, args=(f"permission: {k}"[:80],), daemon=True).start()
    return k


def revoke(words: str) -> str:
    want = {w for w in re.findall(r"[a-zæøå0-9_]+", (words or "").lower()) if len(w) > 2}
    with _lock:
        items = load()
        gone = [k for k, g in items.items()
                if want and len(want & set(re.findall(r"[a-zæøå0-9_]+", f"{k} {g.get('asked', '')}".lower())))
                >= max(1, len(want) // 2)]
        if not gone:
            return "I don't have a standing permission like that."
        for k in gone:
            items.pop(k)
        _save(items)
    return "I'll ask again before: " + "; ".join(gone)


def describe() -> str:
    items = load()
    if not items:
        return "You haven't given me any standing permissions yet. Sending, deleting and paying always ask."
    names = [re.sub(r"^mcp__([^_]+(?:_[^_]+)*?)__", lambda m: m.group(1).replace("claude_ai_", "") + ": ", k)
             for k in items]
    return (f"I can do {len(items)} kinds of steps without asking: " + "; ".join(names[:25]) +
            ". Sending, deleting and paying always ask.")
