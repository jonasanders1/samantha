"""Thin, safe wrappers around the few macOS commands Samantha is allowed to run.

Every command is passed as an argument list (never through a shell), so a
transcript like "open Safari; rm -rf ~" can never become a shell command.

When DRY_RUN is on (evals, tests, `--dry-run`), commands are recorded in
EXECUTED instead of being run, so the LLM can be tested without touching
the Mac.
"""

from __future__ import annotations

import subprocess
import sys

DRY_RUN = False
EXECUTED: list[list[str]] = []


class ActionError(Exception):
    """A tool could not run. The message is shown to the LLM so it can tell the user."""


def run(cmd: list[str], timeout: float = 10.0) -> str:
    if DRY_RUN:
        EXECUTED.append(cmd)
        return ""
    if sys.platform != "darwin":
        raise ActionError("This action only works on macOS.")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise ActionError(f"Command not found: {cmd[0]}") from e
    except subprocess.TimeoutExpired as e:
        raise ActionError(f"{cmd[0]} timed out") from e
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        # Error -1743 means the user has not allowed Automation for this app.
        if "-1743" in err or "Not authorized" in err:
            raise ActionError(
                "macOS blocked this. Allow Automation for your terminal in "
                "System Settings > Privacy & Security > Automation."
            )
        if "-1719" in err or "assistive access" in err:
            raise ActionError(
                "macOS blocked this. Allow Accessibility for your terminal in "
                "System Settings > Privacy & Security > Accessibility."
            )
        raise ActionError(err or f"{cmd[0]} failed with code {proc.returncode}")
    return proc.stdout.strip()


def osascript(script: str, timeout: float = 10.0) -> str:
    return run(["osascript", "-e", script], timeout=timeout)


def applescript_str(value: str) -> str:
    """Quote a Python string as an AppleScript string literal."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
