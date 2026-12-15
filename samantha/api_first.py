"""API first, app windows last. When a task drives an app's window (ui_* tools) for something that has a proper
tool (mail, calendar, Slack, notes, reminders, Spotify, Linear, GitHub...), the first such step per app is sent
back with the tool to use instead. Calling it again goes through: it's a nudge, not a wall (some steps really
have no API, and "open it / show me" is fine). Opening or looking at an app is never nudged."""

from __future__ import annotations

import re

ACTIONS = {"ui_do", "ui_click", "ui_fill", "ui_set", "ui_type", "ui_key", "ui_menu", "ui_focus", "ui_click_xy",
           "ui_draw"}

# (app or browser page pattern, what to use instead)
APIS = [
    (r"outlook|^mail$|mail\.google|gmail|outlook\.office|outlook\.live",
     "mail through code: the IMAP account = mcp__samantha__imap_mail_find_person / imap_mail_recent / "
     "imap_mail_draft / imap_mail_send; Gmail = the Gmail tools (search_threads, get_thread, create_draft, send); "
     "<routing> says which account is which"),
    (r"calendar|kalender|calendar\.google",
     "the calendar tools <routing> names (Google Calendar, apple_calendar, Outlook via Graph)"),
    (r"slack", "the Slack tools (slack_search_*, slack_read_*, slack_send_message)"),
    (r"^notes$|notater", "mcp__samantha__read_note / edit_note / create_note or the apple_notes tools"),
    (r"reminders|påminnelser", "the apple_reminders tools"),
    (r"spotify", "mcp__samantha__spotify_control / spotify_play_uri"),
    (r"linear", "the Linear tools (list_issues, save_issue, ...)"),
    (r"github", "the gh CLI or the GitHub tools"),
    (r"messages|imessage", "the apple_messages tools"),
    (r"contacts|kontakter", "the apple_contacts tools"),
    (r"finder", "shell commands (ls, open, mv) in a worker"),
]


def better_tool(tool_name: str, tool_input: dict, last_app: str = "") -> tuple[str, str] | None:
    """(app, what to use instead) when this ui_ step drives an app that has an API; else None."""
    short = tool_name.split("__")[-1]
    if short not in ACTIONS:
        return None
    inp = tool_input or {}
    target = " ".join(str(inp.get(k) or "") for k in ("app", "window")).strip() or last_app or ""
    for pat, use in APIS:
        if target and re.search(pat, target.lower()):
            return target, use
    return None


class Nudger:
    """Per gate (one task): the first ui_ action per API-backed app is answered with the tool to use instead."""

    def __init__(self, log=print):
        self.seen: set[str] = set()
        self.log = log

    def check(self, tool_name: str, tool_input: dict, last_app: str = "", who: str = "") -> str:
        hit = better_tool(tool_name, tool_input, last_app)
        if not hit:
            return ""
        app, use = hit
        key = app.lower()
        if key in self.seen:
            self.log(f"[api-first] {who or 'guard'}: {tool_name.split('__')[-1]} in {app} after the nudge: allowed")
            return ""
        self.seen.add(key)
        self.log(f"[api-first] {who or 'guard'}: {tool_name.split('__')[-1]} in {app}: nudged to {use}")
        return (f"Not done: {app} has a proper tool, so don't drive its window. Use {use}. Only if this step "
                f"really has no tool (or the user asked you to do it in the app), call the same ui_ step again.")
