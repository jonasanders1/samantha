"""Shared pieces for the guard agent and the background workers (both are Claude Code via the Agent SDK).

- Gate: every tool call passes here (PreToolUse hook + can_use_tool). Look-ups run; anything
  that changes things is read back and needs a spoken yes. Outgoing messages are read back
  word for word with the exact recipient, every time the text changes. This is enforced here,
  in code, whatever the model decides.
- stream_turn(): run one prompt on a client and hand out speakable sentences as they stream.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .claude_bridge import DEFAULT_READ_ONLY, READ_ONLY_BUILTINS, _speakable_target, describe_action, spoken

ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = ROOT / "agent"

# Orbit's own tools that just do what was asked out loud (or only look things up).
ORBIT_AUTO = {
    "open_app", "open_url", "search_web", "set_volume", "toggle_dark_mode", "create_note", "spotify_control",
    "spotify_play_uri", "open_note", "open_file", "run_shortcut", "get_time_or_date", "get_battery", "location", "set_timer", "cancel_timer", "list_claude_sessions",
    "start_task", "rename_task", "list_tasks", "task_status", "cancel_task", "message_task", "mac_context", "screenshot",
    "remember", "forget_learned", "add_word", "learn", "learning_report", "undo_learning", "tidy_learning", "permissions", "remote_workers", "transit", "fiken", "bring", "archive_merged_worktree", "read_note", "quit_app", "edit_note", "garmin",
    "imap_mail_find_person", "imap_mail_recent", "imap_mail_draft", "mac_calendar_events",  # reading the IMAP mail and saving drafts
    "live_view", "live_view_update", "live_view_stop", "live_view_state",  # the camera window, only when asked
}
# Other apps' tools (calendar, notes, Spotify, Linear...) run without asking unless they send, delete or cost money.
COSTLY = re.compile(r"(^|_)(pay|payment|purchase|buy|order|checkout|charge|refund|transfer|donate|subscribe|"
                    r"ads?|campaign|budget|boost|deploy|release|merge|publish|permission|permissions|secret|"
                    r"secrets|share_file|share|invite|set_auto_merge|run|execute|exec|evaluate|unsafe|write|move|shell|"
                    r"command|script|install|uninstall)(_|$)", re.I)
# Outgoing messages: always read back word for word, never cached across different text.
SEND_TOOL = re.compile(r"(^|_)(send|post|reply|forward|schedule_message|publish|share|invite|comment)(_|$)|"
                       r"^(message_claude_session|message_remote_session|sessions_send|terminals_send)$", re.I)
_RECIPIENT_KEYS = ("channel_name", "channel", "channel_id", "recipient", "recipients", "to", "user", "user_id",
                   "email", "emails", "session", "session_id", "sessionId", "thread_ts", "workspace", "name")
_BODY_KEYS = ("text", "message", "body", "content", "markdown", "prompt", "comment")
BASH_READ_ONLY = re.compile(
    r"^\s*(ls|pwd|cat|head|tail|wc|grep|rg|find|which|date|echo|"
    r"git\s+(status|log|diff|show|branch|remote|rev-parse)|"
    r"paradev\s+(\S+\s+)?(list|get|read|snapshot|status|activity|--help)|"
    r"claude\s+agents)\b[^;&><`$]*$")


# Shell commands that only read (each part of a pipe or && chain is checked on its own).
_READ_CMD = re.compile(
    r"^(ls|pwd|cat|head|tail|wc|grep|egrep|rg|find|which|date|echo|printf|sleep|true|sort|uniq|cut|tr|jq|stat|file|"
    r"du|df|ps|whoami|uname|basename|dirname|realpath|cd|mdfind|mdls|sw_vers|uptime|column|nl|less|more|diff|"
    r"tee\s+/dev/null|xargs\s+(-\S+\s+)*(ls|cat|head|wc|grep|stat|file)|"
    r"sed(?=\s)(?!.*\s-i)(?!.*\s--in-place)|"
    r"git\s+(-C\s+\S+\s+)?(status|log|diff|show|remote\s+-v|rev-parse|ls-files|blame|describe|shortlog|tag\s*$|branch(\s+(-a|-r|-v|-vv|--list|--show-current|--merged|--no-merged|--contains\s+\S+))*\s*$)|"
    r"gh\s+(repo|pr|issue|run|release|search|workflow|label|gist)\s+(list|view|status|diff|checks|search|\S+\s+--json)|"
    r"gh\s+(search)\s+\S+|gh\s+auth\s+status|"
    r"gh\s+api(?=\s)(?!.*(-X|--method)\s*(POST|PUT|PATCH|DELETE))(?!.*\s(-f|-F|--field|--raw-field|--input)\s)|"
    r"curl(?=\s)(?!.*(\s-X\s*(POST|PUT|PATCH|DELETE)|--data|\s-d\s|\s-F\s|--form|\s-T\s|--upload|\s-o\s|"
    r"--output|\s-O\b))|"
    r"paradev\s+(\S+\s+)?(list|get|read|snapshot|status|activity|--help)|claude\s+agents|"
    r"python3?\s+-c\s+(?!.*(open\(.*['\"][wa]|os\.(remove|unlink|system)|shutil|subprocess)))(\b|\s|$|(?<=\s))")


def shell_read_only(cmd: str) -> bool:
    """True for commands that only look (ls, git log, gh pr list, curl GET, sleep...), also in pipes and && chains."""
    c = re.sub(r"\s+", " ", str(cmd or "")).strip()
    c = re.sub(r"'[^']*'", "Q", c)  # single-quoted text is inert ('.[]|"x"', '>=2026-12-13')
    if not c or re.search(r"`|\$\(|<\(|\bsudo\b", c):
        return False
    c = re.sub(r'"[^"]*"', "Q", c)
    c = re.sub(r"\s*\d?>\s*/dev/null|\s*2>&1|\s*&>\s*/dev/null", "", c)
    if re.search(r"(?<![|&<])>|<<", c):
        return False  # writes a file
    parts = [p.strip() for p in re.split(r"\|\||&&|;|\|", c) if p.strip()]
    if re.search(r"\bfind\b.*\s-(exec|execdir|ok|delete|fprint)", c):
        return False
    return bool(parts) and all(_READ_CMD.match(p) for p in parts) and not DELETE_BASH.search(c)


# Deleting anything always needs a spoken yes: every folder (worktrees too), guard and workers, every tool.
DELETE_BASH = re.compile(
    r"(^|[\s;&|(`$])(sudo\s+)?(rm|rmdir|unlink|trash|srm|shred)\s|"
    r"\bgit\s+(rm\b|branch\s+.*(-[dD]\b|--delete)|worktree\s+(remove|prune)|clean\b|reset\s+--hard|"
    r"stash\s+(drop|clear)|push\b.*(--delete|\s:\S)|tag\s+(-d|--delete))|"
    r"\bfind\b.*(-delete\b|-exec\s+(rm|unlink|trash)\b)|"
    r"\bosascript\b.*\b(delete|remove|empty\s+trash)\b|"
    r"\b(paradev|superset)\s+(ws|workspaces?)\s+(archive|delete|remove)|"
    r"\bgh\s+\S+\s+delete\b|\bdocker\s+(rm|rmi|.*prune)\b|\bxargs\s+(rm|unlink)\b|"
    r"\bmv\b.*\.Trash|>\s*/dev/null\s*;\s*rm\b|\btruncate\s", re.I)
DELETE_WORD = re.compile(r"(^|[_\-\s])(delete|remove|trash|archive|clear|purge|unlink|unlike|unsave|unfollow|"
                         r"destroy|erase|discard|wipe|drop|retire|uninstall)(s|d)?([_\-\s]|$)", re.I)


def is_delete(tool_name: str, tool_input: dict) -> bool:
    """True for anything that deletes, removes, archives or clears something."""
    inp = tool_input or {}
    if tool_name == "Bash":
        return bool(DELETE_BASH.search(str(inp.get("command", ""))))
    if tool_name in READ_ONLY_BUILTINS or tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit", "TodoWrite"):
        return False
    short = tool_name.split("__")[-1]
    if DELETE_WORD.search(short):
        return True
    action = inp.get("action") or inp.get("operation") or inp.get("op")
    return isinstance(action, str) and bool(DELETE_WORD.search(action))


class Ask(str):
    """A yes/no question: the str is what Orbit says (plain words, never a command). .details is shown on
    screen (the exact command, file, message), .explain is said when the owner asks "what is it?"."""

    details: str = ""
    explain: str = ""
    target: tuple | None = None    # (x, y, w, h) on screen of the control a UI step would press (the pill)
    action: str = ""               # what the pill says there: "Press Send"

    def __new__(cls, spoken: str, details: str = "", explain: str = "", target=None, action: str = ""):
        obj = super().__new__(cls, spoken)
        obj.details, obj.explain, obj.target, obj.action = details, explain, target, action
        return obj


def ui_ask(tool: str, inp: dict, who: str = "", fallback: str = "") -> Ask | None:
    """The yes/no question for a UI step (ui_click, ui_key...) that sends, deletes, pays or submits (uiax.risk), or
    None when it's an ordinary step. Used by the gate for Claude's ui_ tools and by the instant lane."""
    from . import uiax

    q = uiax.risk(tool, inp or {}) or fallback
    if not q:
        return None
    q = f"{who}: {q}" if who else q
    from .pill import summary

    rect, label = uiax.risk_target(tool, inp or {})
    return Ask(q, q, q, target=rect if rect and len(rect) == 4 else None, action=summary(tool, inp or {}, label))


def _who(who: str) -> str:
    return re.sub(r"^Task ", "The task ", who) if who else "I"


def _plain(text: str, limit: int = 140) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".")
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0]


def _details(tool_name: str, tool_input: dict) -> str:
    inp = tool_input or {}
    if tool_name == "Bash":
        return f"Command:\n{inp.get('command', '')}"
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        body = inp.get("content") or inp.get("new_string") or ""
        return f"File: {inp.get('file_path') or inp.get('notebook_path')}\n\n{str(body)[:4000]}"
    body = next((str(inp[k]) for k in _BODY_KEYS if inp.get(k)), "")
    if tool_name.split("__")[-1] in AGENT_SENDS and body:
        return body[:4000]  # the exact message, since it's only summed up aloud
    return f"Tool: {tool_name}\n\n" + json.dumps(inp, indent=2, ensure_ascii=False, default=str)[:4000]


_RISK_WORDS = [(r"\bcurl\b|\bwget\b|https?://", "It talks to a website or a local app over the network."),
               (r"\bosascript\b", "It controls an app on your Mac with AppleScript."),
               (r"\bgit\s+push\b", "It uploads code to GitHub."),
               (r"\bsudo\b", "It needs administrator rights."),
               (r"\b(kill|killall)\b", "It stops a running program.")]


def _host(url: str) -> str:
    m = re.match(r"https?://(?:www\.)?([^/:?#]+)", str(url or ""))
    return m.group(1) if m else ""


def _purpose(tool_name: str, inp: dict, page: str = "") -> str | None:
    """What an app tool is for, in plain words ("run a small script on fjellsport.no to read the page").
    None = no plain phrase known (the caller falls back to a generic one)."""
    parts = tool_name.split("__")
    server, short = (parts[1] if len(parts) >= 3 else ""), parts[-1]
    name = str(inp.get("title") or inp.get("name") or inp.get("noteTitle") or inp.get("note") or "").strip()
    named = f' "{_plain(name, 60)}"' if name else ""
    on = f" on {page}" if page else " on the web page it's reading"
    s = short.lower()
    if server == "playwright":
        return {
            "browser_evaluate": f"run a small script{on} to read things like prices and sizes",
            "browser_run_code": f"run a small script in its private browser{on}",
            "browser_file_upload": "upload a file from your Mac to a web page",
            "browser_install": "install the browser it uses for research",
        }.get(s, f"use its private browser{on}")
    if server == "files":
        path = str(inp.get("path") or inp.get("destination") or inp.get("source") or "")
        where = f" {path.rsplit('/', 1)[-1]}" if path else ""
        if "write" in s or "create" in s:
            return f"save the file{where} in your folders"
        if "edit" in s:
            return f"change the file{where}"
        if "move" in s:
            return f"move or rename{where}"
    if "notes" in server:
        if "update" in s:
            return f"change your note{named}"
        if "move" in s:
            return f"move your note{named} to another folder"
        if "create" in s or "capture" in s:
            return f"make a new note{named}"
        if "attachment" in s:
            return f"add a picture or file to your note{named}"
    if "reminders" in server:
        return {"create_reminder": f"add a reminder{named}", "update_reminder": f"change the reminder{named}",
                "complete_reminders": "tick off reminders", "move_reminders": "move reminders to another list",
                "capture_action_items": "add reminders from a list of to-dos"}.get(s.replace("apple_reminders_", ""))
    if "calendar" in server:
        return {"create_event": f"add a calendar event{named}", "update_event": f"change the calendar event{named}",
                "schedule": f"put something in your calendar{named}"}.get(s.replace("apple_calendar_", ""))
    if server == "orbit":
        if s == "edit_note":
            act = str(inp.get("action") or "append")
            return {"rename": f"rename your note{named} to \"{_plain(inp.get('new_title', ''), 60)}\"",
                    "move": f"move your note{named} to the {inp.get('folder', 'other')} folder",
                    "replace": f"rewrite your note{named}"}.get(act, f"add to your note{named}")
        return None
    return None


def plain_question(tool_name: str, tool_input: dict, who: str = "", page: str = "") -> Ask:
    """What to ask out loud: one plain sentence. Details go on screen, never into speech."""
    inp, subject = tool_input or {}, _who(who)
    wants = "want" if subject == "I" else "wants"
    details = _details(tool_name, inp)
    if tool_name == "Bash":
        cmd = str(inp.get("command", ""))
        desc = _plain(inp.get("description") or "")
        notes = " ".join(n for p, n in _RISK_WORDS if re.search(p, cmd, re.I))
        if is_delete(tool_name, inp):
            what = desc or "delete some files"
            return Ask(f"{subject} {wants} to delete something: {what.lower()}. Is that okay?", details,
                       f"It's a terminal command that deletes something: {what}. {notes} "
                       "The exact command is in the Orbit window. Say yes or no.")
        what = desc[:1].lower() + desc[1:] if desc else "run a command on your Mac"
        return Ask(f"{subject} {wants} to {what}. Is that okay?", details,
                   f"It's a terminal command. In plain words: {desc or 'no description was given'}. {notes} "
                   "The exact command is in the Orbit window. Say yes or no.")
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        import os

        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        folder = os.path.basename(os.path.dirname(path)) or "your Mac"
        verb = "save a new file" if tool_name == "Write" else "change the file"
        return Ask(f"{subject} {wants} to {verb} {os.path.basename(path)} in {folder}. Is that okay?", details,
                   f"It writes to {path}. What it writes is in the Orbit window. Say yes or no.")
    if is_delete(tool_name, inp):
        what = re.sub(r"\s*Should I do it\?\s*$", "", describe_action(tool_name, {
            k: v for k, v in inp.items() if k not in ("text", "message", "body", "content")})).rstrip(". ")
        return Ask(f"{subject} {wants} to delete something: {what}. Is that okay?", details,
                   f"This removes something: {what}. The details are in the Orbit window. Say yes or no.")
    purpose = _purpose(tool_name, inp, page)
    if purpose:
        return Ask(f"{subject} {wants} to {purpose}. Is that okay?", details,
                   f"In plain words: {purpose}. Saying yes covers this kind of step for the rest of the task. "
                   "The exact input is in the Orbit window. Say yes or no.")
    parts = tool_name.split("__")
    app = re.sub(r"^claude_ai_", "", parts[1]).replace("_", " ") if len(parts) >= 3 else tool_name
    if len(parts) >= 3 and parts[1] == "orbit":
        # its own tools: "quit_app" + {"name": "Google Chrome"} -> "quit Google Chrome" (not "app in orbit")
        verb = parts[-1].split("_")[0]
        target = next((str(inp[k]) for k in ("name", "app", "title", "url", "path") if inp.get(k)), "")
        action = f"{verb} {target}".strip() if target else parts[-1].replace("_", " ")
        return Ask(f"{subject} {wants} to {action}. Is that okay?", details,
                   f"In plain words: {action}. The exact input is in the Orbit window. Say yes or no.")
    # other apps: drop the server's own prefix ("slack_", "apple_notes_") but keep the verb
    prefix = re.escape(app.lower().split()[0]) if app else ""
    action = re.sub(rf"^(apple_)?({prefix}_)?", "", parts[-1].lower()) if len(parts) >= 3 else ""
    action = action.replace("_", " ").strip() or "do something"
    return Ask(f"{subject} {wants} to {action} in {app}. Is that okay?", details,
               f"It's a step in {app}: {action}. Saying yes covers this kind of step for the rest of the task. "
               "The exact input is in the Orbit window. Say yes or no.")


def delete_question(tool_name: str, tool_input: dict, who: str = "") -> str:
    return plain_question(tool_name, tool_input, who)


# Worker Bash commands that still need a spoken yes (they reach outside the worktree or can't be undone).
RISKY_BASH = re.compile(
    r"\b(git\s+(push|merge|rebase|reset\s+--hard|clean|checkout\s+(main|master)\b|branch\s+-D)|"
    r"gh\s+(pr\s+(create|merge|close|comment|review)|issue\s+(create|close|comment)|release|repo\s+delete)|"
    r"rm\s+-\w*[rf]|sudo|npm\s+publish|yarn\s+publish|pnpm\s+publish|deploy|vercel|fly\s|"
    r"curl\b[^|]*-X\s*(POST|PUT|DELETE|PATCH)|curl\b[^|]*(--data|-d\s)|osascript|"
    r"paradev\s+(ws|workspaces)\s+(archive|delete)|paradev\s+\S+\s+send|killall|kill\s|shutdown|reboot|"
    r"defaults\s+write|launchctl|security\s)", re.I)


# Deletes the user allowed without asking because the tool checks their conditions itself (standing rule:
# archive a worktree once it is merged and live; anything else, it keeps and says why).
SELF_CHECKED_DELETES = {"mcp__orbit__archive_merged_worktree"}

AGENT_SENDS = ("message_claude_session", "message_remote_session", "sessions_send", "terminals_send")  # to coding agents, not people


def ensure_reminders_running(run=None) -> bool:
    """The Reminders tools only work while the app runs: start it hidden, without taking focus. True if started."""
    import subprocess
    import time

    run = run or subprocess.run
    if run(["pgrep", "-x", "Reminders"], capture_output=True).returncode == 0:
        return False
    run(["open", "-g", "-j", "-a", "Reminders"], capture_output=True)
    for _ in range(20):
        time.sleep(0.25)
        if run(["pgrep", "-x", "Reminders"], capture_output=True).returncode == 0:
            break
    time.sleep(1.0)  # let it load its lists
    return True


def tag_message(tool_name: str, tool_input: dict) -> bool:
    """Put the user's tag ("Sent hands-free") at the end of a message to people, in place.
    True if the input changed."""
    from . import signoff

    short = tool_name.split("__")[-1]
    if not tool_input or short in AGENT_SENDS or not is_send(tool_name) or is_delete(tool_name, tool_input):
        return False
    key = next((k for k in _BODY_KEYS if isinstance(tool_input.get(k), str) and tool_input.get(k).strip()), None)
    if key is None:
        return False
    email = bool(re.search(r"mail|outlook", tool_name, re.I)) or "subject" in tool_input
    new = signoff.add(tool_input[key], email=email)
    if new == tool_input[key]:
        return False
    tool_input[key] = new
    return True


BASH_RETRY_S = 120.0
# Retries of these are always asked again: messages, mail, deleting, network writes.
NEVER_RETRY = re.compile(r"(?i)\b(send|sendmail|smtp|mail|message|imessage|post|delete|remove|trash|erase|rm|"
                         r"mv|kill|pkill|killall|curl|wget|ssh|scp|rsync|chmod|chown|defaults\s+write|launchctl)\b")


def is_send(tool_name: str) -> bool:
    return bool(SEND_TOOL.search(tool_name.split("__")[-1]))


BRIEF_WORDS = 30  # longer messages to coding agents are summed up aloud; the exact text is on the card


def readback(tool_name: str, tool_input: dict, who: str = "", brief: bool = False) -> str:
    """'Send on Slack to a direct message, word for word: "I'm running late". Should I send it?'

    brief: a long message to a coding agent is summed up ("Tell a Paradev session: ...") instead. Messages to
    people are always read word for word."""
    parts = tool_name.split("__")
    service = re.sub(r"^claude_ai_", "", parts[1]).replace("_", " ") if len(parts) >= 3 else "Orbit"
    if parts[-1] in AGENT_SENDS:
        service = {"message_claude_session": "a Claude Code session",
                   "message_remote_session": "a Claude session on your VM"}.get(parts[-1], "a Paradev session")
    inp = tool_input or {}
    target = ""
    for k in _RECIPIENT_KEYS:
        v = inp.get(k)
        if v:
            target = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
            break
    body = next((str(inp[k]) for k in _BODY_KEYS if inp.get(k)), "")
    subject = str(inp.get("subject") or "")
    prefix = f"{who}: " if who else ""
    to = f" to {_speakable_target(target)}" if target else ""
    subj = f', subject "{subject}"' if subject else ""
    from . import language

    if brief and parts[-1] in AGENT_SENDS and len(body.split()) > BRIEF_WORDS:
        return f"{prefix}To the session: {language.brief(body)} Send it?"
    return f'{prefix}Send on {service}{to}{subj}, {language.spoken(body)}. Should I send it?'


@dataclass
class Gate:
    """Decides every tool call. confirm(question) -> bool is the spoken yes/no (blocking, called in a thread)."""

    confirm: Callable[[str], bool]
    who: str = ""                       # "" for the guard, "Task <name>" for workers
    _nudger: object = None              # api_first.Nudger, made on the first ui_ step
    dry_run: bool = False
    read_only_patterns: list[str] | None = None
    project: str = ""                   # a work area (profile.yaml): tools signed in to another one's account are blocked
    worker: bool = False                # workers may edit inside Paradev worktrees and run safe commands
    write_roots: list[str] = field(default_factory=list)
    auto_tools: list[str] = field(default_factory=list)  # regexes on full tool names a worker may use without asking
    log: list[tuple[str, str]] = field(default_factory=list)  # (tool, decision)
    _approved: dict[str, float] = field(default_factory=dict)
    _bash_yes: list = field(default_factory=list)  # (when, command) of terminal commands the user said yes to
    # A yes covers that kind of step for the rest of the task (workers) or this many seconds (guard).
    # Sends, deletes and terminal commands are never covered: they are asked every time.
    remember_s: float | None = None     # None = for the gate's lifetime (a task)
    _scopes: dict[str, float] = field(default_factory=dict)
    page: str = ""                      # the site the private browser is on (for plain questions)
    task: Any = None                    # the worker's Task (None for the guard): who handed off an agent
    allowed_at: dict[str, float] = field(default_factory=dict)  # tool_use_id -> when it was let through

    def scope(self, tool_name: str, tool_input: dict) -> str | None:
        if tool_name.startswith("mcp__orbit__ui_"):
            return None  # a yes to press Send covers that one press only
        if tool_name == "Bash" or is_send(tool_name) or is_delete(tool_name, tool_input):
            return None
        if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            import os

            path = str((tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path") or "")
            return f"{tool_name}:{os.path.dirname(path)}"
        return tool_name if tool_name.startswith("mcp__") else None

    def _covered(self, tool_name: str, tool_input: dict) -> bool:
        key = self.scope(tool_name, tool_input)
        if key is None or key not in self._scopes:
            return False
        if self.remember_s is not None and time.monotonic() - self._scopes[key] >= self.remember_s:
            return False
        self._scopes[key] = time.monotonic()  # each use keeps it fresh (a long loop never re-asks)
        return True

    def auto(self, tool_name: str, tool_input: dict) -> bool:
        if tool_name in READ_ONLY_BUILTINS:
            return True
        if tool_name == "Bash":
            cmd = str((tool_input or {}).get("command", ""))
            if BASH_READ_ONLY.match(cmd) or shell_read_only(cmd):
                return True
            return self.worker and not RISKY_BASH.search(cmd)
        if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            path = str((tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path") or "")
            return self.worker and self._in_roots(path)
        if tool_name in ("Task", "Agent", "TodoWrite"):
            return True
        if tool_name.startswith("mcp__orbit__ui_"):  # using apps: free unless it sends, deletes, pays...
            from . import uiax

            return uiax.risk(tool_name.split("__")[-1], tool_input or {}) is None
        if tool_name.startswith("mcp__orbit__"):
            return tool_name.split("__")[-1] in ORBIT_AUTO
        if re.match(r"mcp__(plugin_\w+_)?playwright__browser_", tool_name):
            # The private, signed-out browser: looking, clicking, typing in search boxes, page scripts are all
            # free. Uploading the user's files to a site asks.
            return not re.search(r"file_upload|unsafe", tool_name)  # run_code_unsafe runs outside the page
        if tool_name.startswith("mcp__") and not is_send(tool_name):
            if self.worker and any(re.search(p, tool_name) for p in self.auto_tools):
                return True
            short = tool_name.split("__")[-1].lower()
            if any(re.search(p, short) for p in (self.read_only_patterns or DEFAULT_READ_ONLY)):
                return True
            # Doing what was asked in other apps (a calendar event, a playlist, an issue) needs no yes; sending,
            # deleting, money and publishing do. An event with guests sends them invites: that asks.
            inp = tool_input or {}
            invites = any(inp.get(k) for k in ("attendees", "guests", "invitees"))
            return not COSTLY.search(short) and not invites and not is_delete(tool_name, inp)
        return False

    def _in_roots(self, path: str) -> bool:
        import os

        if not path:
            return False
        real = os.path.realpath(os.path.expanduser(path))
        for root in self.write_roots:
            r = os.path.realpath(os.path.expanduser(root))
            if real == r or real.startswith(r.rstrip("/") + "/"):
                return True
        return False

    def question(self, tool_name: str, tool_input: dict) -> str:
        if tool_name.startswith("mcp__orbit__ui_"):
            tool = tool_name.split("__")[-1]
            return ui_ask(tool, tool_input or {}, self.who) or ui_ask(tool, tool_input or {}, self.who,
                                                                      f"Use {tool}?")
        if tool_name == "mcp__orbit__imap_mail_send":
            from .imap_mail import describe_send

            spoken, details = describe_send(tool_input or {})
            spoken = f"{self.who}: {spoken}" if self.who else spoken
            return Ask(spoken, details, "Here's the email: " + details.replace("\n", " ") + " Should I send it?")
        if is_send(tool_name) and not is_delete(tool_name, tool_input):
            # Messages to people are read out word for word (that's the point of the read-back). A long one to a
            # coding agent is summed up; the exact text is on the card and said in full on "what is it?".
            text = readback(tool_name, tool_input, self.who)
            return Ask(readback(tool_name, tool_input, self.who, brief=True), _details(tool_name, tool_input), text)
        return plain_question(tool_name, tool_input, self.who, self.page)

    async def decide(self, tool_name: str, tool_input: dict) -> tuple[bool, str]:
        from .routing import cross_project

        if not self.who and (tool_input or {}).get("run_in_background"):
            # The conversation's own session: a background job reports back later as a turn of its own, which
            # would answer the user's next request in its place.
            self.log.append((tool_name, "denied (background in the conversation)"))
            return False, ("Not in the background here: run it now (it may take a while), or for long work start an "
                           "Orbit task with start_task, which runs on its own and reports back.")

        blocked = cross_project(self.project, tool_name)
        if blocked:
            self.log.append((tool_name, "denied (other project's account)"))
            return False, blocked
        if tool_name.startswith("mcp__apple_reminders__"):
            await asyncio.to_thread(ensure_reminders_running)
        if self.dry_run and self.worker and tool_name in ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"):
            # Dry run: workers keep only what a guard may do without asking (reads), nothing that changes things.
            worker, self.worker = self.worker, False
            try:
                ok = self.auto(tool_name, tool_input)
            finally:
                self.worker = worker
            if not ok:
                self.log.append((tool_name, "denied (dry run)"))
                return False, "Dry run: nothing may be changed right now."
        if tool_name.endswith("browser_navigate"):
            self.page = _host((tool_input or {}).get("url", "")) or self.page
        if tool_name.startswith("mcp__orbit__ui_"):  # API first: an app's window is the last resort
            from . import uiax
            from .api_first import Nudger

            if self._nudger is None:
                self._nudger = Nudger(log=lambda m: print(m, flush=True))
            why = self._nudger.check(tool_name, tool_input, uiax._last_app[0], self.who)
            if why:
                self.log.append((tool_name, "nudged to an API"))
                return False, why
        tag_message(tool_name, tool_input)  # every message to people ends with the user's tag (in place)
        if tool_name.startswith("mcp__orbit__ui_") and (why := self._untagged_send(tool_name, tool_input)):
            self.log.append((tool_name, "denied (no tag)"))
            return False, why
        if (not is_delete(tool_name, tool_input) or tool_name in SELF_CHECKED_DELETES) and self.auto(tool_name, tool_input):
            self.log.append((tool_name, "auto"))
            return True, "allowed"
        if self._covered(tool_name, tool_input):
            self.log.append((tool_name, "covered by an earlier yes"))
            return True, "The user already said yes to this kind of step."
        key = f"{tool_name}:{json.dumps(tool_input, sort_keys=True, default=str)}"
        # The SDK asks twice for one call (hook, then permission callback): don't ask the user twice.
        if time.monotonic() - self._approved.get(key, -1e9) < 30:
            return True, "already confirmed"
        if self.dry_run:
            self.log.append((tool_name, "denied (dry run)"))
            return False, "Dry run: nothing may be changed right now."
        from . import grants

        # In a thread: reading a Norwegian draft back in English asks a small model (a second or two).
        question = await asyncio.to_thread(self.question, tool_name, tool_input)
        if grants.allowed(tool_name, tool_input, question):
            self.log.append((tool_name, "covered by a standing yes"))
            return True, "The user allowed this kind of step before (a standing permission)."
        if tool_name == "Bash" and self._retry_of_yes(str((tool_input or {}).get("command", ""))):
            self.log.append((tool_name, "covered (retry of a command the user said yes to)"))
            return True, "The user already said yes to this command; this is a retry of it."
        ok = await asyncio.get_running_loop().run_in_executor(None, self.confirm, question)
        if ok and tool_name == "Bash":
            self._bash_yes = [x for x in self._bash_yes if time.monotonic() - x[0] < BASH_RETRY_S][-4:]
            self._bash_yes.append((time.monotonic(), str((tool_input or {}).get("command", ""))))
        if ok:
            grants.remember(tool_name, tool_input, question, self.who)  # never for sends, deletes or money
            self._approved[key] = time.monotonic()
            scope = self.scope(tool_name, tool_input)
            if scope:
                self._scopes[scope] = time.monotonic()
            self.log.append((tool_name, "confirmed"))
            return True, "The user confirmed by voice."
        self.log.append((tool_name, "denied"))
        return False, "The user said no (or didn't answer). Don't do it and don't retry; say it was cancelled."

    def _retry_of_yes(self, cmd: str) -> bool:
        """A command that is nearly the same as one the user just said yes to (the model fixing a failed first
        try, e.g. starting the app first) isn't asked again. Never for anything that sends, deletes or is risky."""
        import difflib

        # osascript itself is fine here (the user said yes to that script); what it does is checked by NEVER_RETRY
        if not cmd or RISKY_BASH.search(re.sub(r"(?i)\bosascript\b", "", cmd)) or NEVER_RETRY.search(cmd):
            return False
        now = time.monotonic()
        for when, prev in self._bash_yes:
            if now - when < BASH_RETRY_S and difflib.SequenceMatcher(None, prev, cmd).ratio() >= 0.75:
                return True
        return False

    def _untagged_send(self, tool_name: str, tool_input: dict) -> str:
        """A press that sends a message from an app whose text doesn't end with the tag: refused, with what to do."""
        from . import signoff, uiax

        q = uiax.risk(tool_name.split("__")[-1], tool_input or {}) or ""
        if not re.match(r"(Send|Post) this from|Press (return|enter) in", q) or signoff.skipped() or signoff.has(q):
            return ""
        return (f'Not sent: every message ends with the line "{signoff.TAG}" (the user\'s rule). Add it on a new '
                "line at the end of the message (after the text, above any signature), look, then send again.")

    async def hook(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        tool_input = input_data.get("tool_input") or {}
        ok, why = await self.decide(input_data.get("tool_name", ""), tool_input)
        out = {"hookEventName": "PreToolUse", "permissionDecision": "allow" if ok else "deny",
               "permissionDecisionReason": why}
        if ok:
            out["updatedInput"] = tool_input  # with the tag added by decide()
            if tool_use_id:  # after any spoken yes: a handed-off agent's answer is newer than this (orbit/handoffs.py)
                self.allowed_at[tool_use_id] = time.time()
                if len(self.allowed_at) > 200:
                    self.allowed_at.pop(next(iter(self.allowed_at)))
        return {"hookSpecificOutput": out}

    async def can_use_tool(self, tool_name: str, tool_input: dict, context: Any):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        ok, why = await self.decide(tool_name, tool_input)
        return PermissionResultAllow(updated_input=tool_input) if ok else PermissionResultDeny(message=why)


# -- streaming --------------------------------------------------------------
# Not after "...": "Oh... That one's a classic." stays one sentence (a lone "Oh..." comes out clipped).
_SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\.\.\.)\s+(?=[A-Z0-9\"'(])|\n{2,}|\n(?=[-*•\d])")


class SentenceSplitter:
    """Feed text deltas; get back whole sentences (speakable) as soon as they end. Voice tags stay, as
    markers (orbit/fillers.py)."""

    def __init__(self):
        self.buf = ""

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out = []
        while True:
            m = _SENTENCE_END.search(self.buf)
            if not m:
                break
            sentence, self.buf = self.buf[: m.start()], self.buf[m.end():]
            s = spoken(sentence, limit=10_000, keep_tags=True)
            if s:
                out.append(s)
        return out

    def flush(self) -> list[str]:
        s = spoken(self.buf, limit=10_000, keep_tags=True)
        self.buf = ""
        return [s] if s else []


@dataclass
class TurnResult:
    text: str = ""
    raw: str = ""                     # the final message as written (markdown and line breaks kept, for screens)
    sentences: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    sounds: int = 0                   # sentences that were only a sound (a laugh the user asked for): spoken, not shown
    cost_usd: float | None = None
    turns: int | None = None
    seconds: float = 0.0
    first_text_s: float | None = None
    error: str | None = None
    session_id: str | None = None
    seen_ids: set = field(default_factory=set)
    tool_errors: list[str] = field(default_factory=list)  # "tool: what went wrong" for each failed tool call
    tool_ids: dict = field(default_factory=dict)  # tool_use_id -> tool name


# API-equivalent $ per million tokens: input, cache read, cache write, output (plan usage, not a bill).
PRICES = {"opus": (5.0, 0.5, 6.25, 25.0), "sonnet": (3.0, 0.3, 3.75, 15.0), "haiku": (1.0, 0.1, 1.25, 5.0)}


def usage_cost(model: str | None, usage: dict | None) -> float:
    """Estimated $ of one API call from its usage block."""
    if not usage:
        return 0.0
    m = (model or "").lower()
    p = next((v for k, v in PRICES.items() if k in m), PRICES["sonnet"])
    u = usage
    return (p[0] * u.get("input_tokens", 0) + p[1] * u.get("cache_read_input_tokens", 0)
            + p[2] * u.get("cache_creation_input_tokens", 0) + p[3] * u.get("output_tokens", 0)) / 1e6


async def drain_stale(client, log: Callable[[str], Any] = print) -> int:
    """Read off messages that are already waiting before a new request is sent.

    The session can produce a turn nobody asked for right now: a subagent that went on in the background after
    Esc reports back ("task notification") and the model answers that. Left in the stream, its reply would be
    taken as the answer to the next request, and every answer after it would be one behind. If such a turn is
    still running, it's stopped. Returns how many messages were dropped."""
    rs = getattr(getattr(client, "_query", None), "_message_receive", None)
    if rs is None:  # not the real SDK client (tests), or not connected
        return 0
    import anyio
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
    from claude_agent_sdk._internal.message_parser import parse_message

    n, open_turn, said = 0, False, []
    while True:
        try:
            data = rs.receive_nowait()
        except anyio.WouldBlock:
            break
        except (anyio.EndOfStream, anyio.ClosedResourceError):
            raise RuntimeError("the Claude session ended")
        if data.get("type") in ("end", "error"):
            raise RuntimeError("the Claude session ended")
        n += 1
        try:
            msg = parse_message(data)
        except Exception:  # noqa: BLE001 - an unknown message type is still part of the stray turn
            msg = None
        if isinstance(msg, ResultMessage):
            open_turn = False
        elif data.get("type") in ("assistant", "user", "stream_event"):
            open_turn = True
        if isinstance(msg, AssistantMessage):
            said += [b.text for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
    if open_turn:  # still answering something by itself: stop it and read it to its end
        async def finish():
            await client.interrupt()
            async for m in client.receive_response():
                if isinstance(m, AssistantMessage):
                    said.extend(b.text for b in m.content if isinstance(b, TextBlock) and b.text.strip())
        await asyncio.wait_for(finish(), 8)
    if n:
        text = re.sub(r"\s+", " ", " ".join(said)).strip()
        log(f"[guard] dropped {n} stray message(s) from a turn nobody asked for" + (f": {text[:160]}" if text else ""))
    return n


async def stream_turn(client, prompt: str, on_sentence: Callable[[str], Any] | None = None,
                      on_tool: Callable[[str, dict], Any] | None = None,
                      on_usage: Callable[[float], Any] | None = None, tasks: set | None = None,
                      extras: bool = True, laugh: bool = False) -> TurnResult:
    """Send one prompt and stream the answer. on_sentence gets speakable sentences as they arrive
    (from partial messages when include_partial_messages is on, else per text block). `tasks` collects the ids
    of subagents started in this turn and still running (so a stop can stop them too). extras: an occasional
    filler or [chuckle] may be voiced (at most one per answer; orbit/fillers.py); laugh: the user asked it to
    laugh, so its [laugh] is kept. res keeps plain text."""
    from claude_agent_sdk import (TERMINAL_TASK_STATUSES, AssistantMessage, ResultMessage, StreamEvent, TaskStartedMessage,
                                  TextBlock, ToolUseBlock)

    from . import fillers

    t0 = time.perf_counter()
    res = TurnResult()
    split = SentenceSplitter()
    voice = fillers.Limiter(allowed=extras, asked=laugh)
    streamed = False
    texts: list[str] = []

    async def emit(sentences: list[str]) -> None:
        for s in sentences:
            s = voice.voice(s)
            if not s:
                continue
            if res.first_text_s is None:
                res.first_text_s = time.perf_counter() - t0
            shown = fillers.plain(s)
            if shown:
                res.sentences.append(shown)
            else:
                res.sounds += 1
            if on_sentence:
                r = on_sentence(s)
                if isinstance(r, Awaitable):
                    await r

    await drain_stale(client)
    await client.query(prompt)
    async for msg in client.receive_response():
        if tasks is not None and getattr(msg, "task_id", None):  # a subagent or background command
            if isinstance(msg, TaskStartedMessage):
                tasks.add(msg.task_id)
            elif str(getattr(msg, "status", None) or getattr(getattr(msg, "patch", None), "get", lambda k: None)("status")
                     or "") in TERMINAL_TASK_STATUSES:
                tasks.discard(msg.task_id)
        if isinstance(msg, StreamEvent):
            ev = msg.event or {}
            if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                streamed = True
                await emit(split.feed(ev["delta"].get("text", "")))
            elif ev.get("type") == "content_block_stop":
                await emit(split.flush())
        elif isinstance(msg, AssistantMessage):
            if on_usage and getattr(msg, "usage", None):
                mid = getattr(msg, "message_id", None)
                if mid is None or mid not in res.seen_ids:  # one API call can arrive as several messages
                    if mid:
                        res.seen_ids.add(mid)
                    r = on_usage(usage_cost(getattr(msg, "model", None), msg.usage))
                    if isinstance(r, Awaitable):
                        await r
            for b in msg.content:
                if isinstance(b, TextBlock) and b.text.strip():
                    texts.append(b.text)
                    if not streamed:
                        await emit(split.feed(b.text + "\n\n") + split.flush())
                elif isinstance(b, ToolUseBlock):
                    res.tools.append(b.name)
                    res.tool_ids[getattr(b, "id", "")] = b.name
                    if on_tool:
                        r = on_tool(b.name, b.input or {})
                        if isinstance(r, Awaitable):
                            await r
        elif isinstance(getattr(msg, "content", None), list):  # a UserMessage carrying tool results
            for b in msg.content:
                if getattr(b, "is_error", False):
                    body = b.content if isinstance(b.content, str) else " ".join(
                        str(x.get("text", "")) for x in (b.content or []) if isinstance(x, dict))
                    name = res.tool_ids.get(getattr(b, "tool_use_id", ""), "tool")
                    body = re.sub(r"\s+", " ", body or "").strip()[:160]
                    res.tool_errors.append(f"{name}: {body}")
        elif isinstance(msg, ResultMessage):
            res.cost_usd = getattr(msg, "total_cost_usd", None)
            res.turns = getattr(msg, "num_turns", None)
            res.session_id = getattr(msg, "session_id", None)
            if getattr(msg, "is_error", False):
                res.error = str(getattr(msg, "subtype", "error"))
            if getattr(msg, "result", None) and not texts:
                texts.append(msg.result)
                if not res.sentences:
                    await emit(split.feed(msg.result + "\n\n") + split.flush())
    await emit(split.flush())
    res.raw = fillers.plain((texts[-1] if texts else "").strip())
    res.text = spoken(res.raw, limit=2000)
    res.seconds = time.perf_counter() - t0
    return res


def read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text()
    except OSError:
        return default
