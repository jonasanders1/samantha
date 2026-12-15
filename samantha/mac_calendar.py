"""Read the Mac's Calendar app (iCloud, personal and other accounts) through AppleScript.

The apple_calendar MCP reads Calendar's database file, which needs Full Disk Access; asking the Calendar app
itself only needs Samantha's permission to control Calendar (asked once by macOS)."""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import time

SCRIPT = r'''
on run argv
  set {y1, m1, d1, days_n} to {item 1 of argv as integer, item 2 of argv as integer, item 3 of argv as integer, item 4 of argv as integer}
  set skip to item 5 of argv
  set t1 to current date
  set day of t1 to 1
  set year of t1 to y1
  set month of t1 to m1
  set day of t1 to d1
  set time of t1 to 0
  set t2 to t1 + days_n * days
  set out to ""
  tell application "Calendar"
    repeat with c in calendars
      set cname to name of c
      if skip is "" or (skip does not contain ("|" & cname & "|")) then
      try
        set evs to (every event of c whose start date < t2 and end date > t1)
        repeat with e in evs
          set out to out & cname & tab & (start date of e as «class isot» as string) & tab & (end date of e as «class isot» as string) & tab & (summary of e) & tab & (allday event of e as string) & linefeed
        end repeat
      end try
      end if
    end repeat
  end tell
  return out
end run
'''


# Subscribed holiday calendars take ~10 s each to search and hold no meetings: skipped unless asked for.
SLOW = re.compile(r"helligdag|merkedag|holiday|siri|scheduled reminders", re.I)
_cache: dict = {}


def calendar_names(run=subprocess.run) -> list[str]:
    if "names" not in _cache:
        p = run(["osascript", "-e", 'tell application "Calendar" to get name of calendars'],
                capture_output=True, text=True, timeout=30)
        _cache["names"] = [n.strip() for n in p.stdout.split(",") if n.strip()] if p.returncode == 0 else []
    return _cache["names"]


def events(start: str, days: int = 1, run=subprocess.run, holidays: bool = False) -> str:
    """Events in the Mac Calendar app from start (YYYY-MM-DD) for `days` days, all calendars (holiday
    subscriptions only with holidays=True). Cached for a minute."""
    d = dt.date.fromisoformat(start)
    key = (start, days, holidays)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    skip = "" if holidays else "|" + "|".join(n for n in calendar_names(run) if SLOW.search(n)) + "|"
    p = run(["osascript", "-e", SCRIPT, str(d.year), str(d.month), str(d.day), str(max(1, min(days, 31))), skip],
            capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        err = p.stderr.strip()
        if "-1743" in err or "not allowed" in err.lower():
            return ("Error: macOS hasn't let Samantha control Calendar yet: System Settings > Privacy & Security > "
                    "Automation > Samantha > Calendar.")
        return f"Error: {err[:300]}"
    rows = [line.split("\t") for line in p.stdout.strip().splitlines() if line.strip()]
    if not rows:
        out = f"No events in the Mac Calendar from {start} for {days} day(s)."
        _cache[key] = (time.time(), out)
        return out
    rows.sort(key=lambda r: r[1] if len(r) > 1 else "")
    out = "\n".join(f"{r[1][:16].replace('T', ' ')}–{r[2][11:16]} | {r[3]} | calendar: {r[0]}"
                     + (" | all day" if len(r) > 4 and r[4] == "true" else "") for r in rows if len(r) >= 4)
    _cache[key] = (time.time(), out)
    return out


def sdk_tools() -> list:
    import asyncio

    from claude_agent_sdk import tool

    @tool("mac_calendar_events", "Events in the Mac Calendar app (iCloud/personal and any other accounts there), all "
          "calendars, from start (YYYY-MM-DD) for `days` days. Use this to read the Mac calendars (the "
          "apple_calendar read tools need Full Disk Access); Google Calendar has its own tools.",
          {"type": "object", "properties": {"start": {"type": "string"}, "days": {"type": "integer"},
                          "holidays": {"type": "boolean", "description": "include holiday calendars (slow)"}},
           "required": ["start"]})
    async def mac_events(args):
        try:
            text = await asyncio.to_thread(events, args.get("start") or dt.date.today().isoformat(),
                                           int(args.get("days") or 1), holidays=bool(args.get("holidays")))
        except Exception as e:  # noqa: BLE001
            text = f"Error: {e}"
        return {"content": [{"type": "text", "text": text}]}

    return [mac_events]
