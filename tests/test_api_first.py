"""API first: driving a mail/calendar/Slack window is nudged once toward the proper tool; other apps aren't."""
import asyncio

from samantha import uiax
from samantha.agent_core import Gate


def ok(gate, name, inp):
    return asyncio.run(gate.decide(name, inp))


def test_outlook_window_is_nudged_once_then_allowed():
    gate = Gate(confirm=lambda q: True, who="Task Email")
    allowed, why = ok(gate, "mcp__samantha__ui_fill", {"app": "Microsoft Outlook", "field": "To", "text": "x"})
    assert not allowed and "imap_mail_draft" in why
    assert ok(gate, "mcp__samantha__ui_fill", {"app": "Microsoft Outlook", "field": "To", "text": "x"})[0]


def test_last_app_counts_and_looking_is_never_nudged():
    uiax._last_app[0] = "Slack"
    gate = Gate(confirm=lambda q: True)
    assert ok(gate, "mcp__samantha__ui_look", {})[0]
    assert ok(gate, "mcp__samantha__ui_open", {"app": "Slack"})[0]
    allowed, why = ok(gate, "mcp__samantha__ui_type", {"text": "hi"})
    assert not allowed and "slack_send_message" in why


def test_apps_without_an_api_are_driven_directly():
    uiax._last_app[0] = "TextEdit"
    gate = Gate(confirm=lambda q: True)
    assert ok(gate, "mcp__samantha__ui_type", {"text": "hello"})[0]
    assert ok(gate, "mcp__samantha__ui_click", {"id": 3, "app": "Figma"})[0]


def test_reminders_is_started_hidden_only_when_needed():
    from samantha.agent_core import ensure_reminders_running

    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        class P: returncode = 0 if (cmd[0] == "pgrep" and any(c[0] == "open" for c in calls)) else 1
        return P
    assert ensure_reminders_running(run) and ["open", "-g", "-j", "-a", "Reminders"] in calls


def test_mac_calendar_rows_are_readable():
    from samantha import mac_calendar

    class P:
        returncode, stderr = 0, ""
        stdout = "Jobb\t2026-12-13T14:00:00\t2026-12-13T15:00:00\tMøte med Per\tfalse\n"
    mac_calendar._cache["names"] = ["Jobb"]
    out = mac_calendar.events("2026-12-13", 1, run=lambda *a, **k: P)
    assert out == "2026-12-13 14:00–15:00 | Møte med Per | calendar: Jobb"
