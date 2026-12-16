"""Where the Mac is: one Location Services fix, asked for by Orbit.app itself.

The lookup runs as `Orbit.app/Contents/MacOS/Orbit --locate` (scripts/app/ui/Location.swift), so macOS asks in
Orbit's name and lists Orbit under Location Services. It prints one line of JSON; this module turns it into a
sentence. No IP lookups: an IP address can be a whole region off.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from . import macos
from .macos import ActionError
from .registry import tool

APP_EXE = Path.home() / "Applications/Orbit.app/Contents/MacOS/Orbit"
SETTINGS = "System Settings > Privacy & Security > Location Services"
# The helper waits up to 20 s for a click on the Allow prompt, 10 s for a fix and 8 s for the place name.
TIMEOUT_S = 45.0


def helper(*args: str, timeout: float = TIMEOUT_S) -> dict:
    """Run Orbit.app's location helper and return its JSON."""
    if sys.platform != "darwin":
        raise ActionError("Location only works on macOS.")
    if not APP_EXE.exists():
        raise ActionError("Orbit.app isn't built. Run scripts/build_app.sh, then start Orbit again.")
    # An older build ignores --locate and would start a second Orbit: only builds with the location text know it.
    plist = APP_EXE.parent.parent / "Info.plist"
    if "NSLocationWhenInUseUsageDescription" not in (plist.read_text(errors="ignore") if plist.exists() else ""):
        raise ActionError("This Orbit.app is older than the location tool. Rebuild it with scripts/build_app.sh "
                          "and start Orbit again.")
    try:
        proc = subprocess.run([str(APP_EXE), *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise ActionError("Location Services didn't answer in time.") from e
    line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.startswith("{")), "")
    if not line:
        err = proc.stderr.strip()[:200]
        raise ActionError("Orbit.app gave no location answer." + (f" {err}" if err else ""))
    try:
        return json.loads(line)
    except json.JSONDecodeError as e:
        raise ActionError("Couldn't read the location answer.") from e


def place_name(r: dict) -> str:
    """'Main Street, Old Town, Springfield, Freedonia', skipping what's missing or repeated."""
    out: list[str] = []
    for k in ("street", "area", "city", "country"):
        v = str(r.get(k) or "").strip()
        if v and v not in out:
            out.append(v)
    return ", ".join(out)


def describe(r: dict) -> str:
    """The helper's answer as one sentence to say, then the details."""
    status = r.get("status")
    if status == "ok":
        lat, lon, acc = float(r["lat"]), float(r["lon"]), int(r.get("accuracy_m") or 0)
        place = place_name(r)
        said = f"Your Mac is in {place}." if place else "I have your Mac's position, but not a place name for it."
        return f"{said} Accurate to about {acc} metres; coordinates {lat:.5f}, {lon:.5f}."
    if status == "off":
        return ("Location Services is off on this Mac. Turn it on in " + SETTINGS + ", switch on Orbit there, "
                "and ask again.")
    if status in ("denied", "restricted"):
        extra = " (it is restricted, for example by a management profile)" if status == "restricted" else ""
        return (f"Orbit isn't allowed to use your location{extra}. Turn on Orbit in {SETTINGS} "
                "(Location Services itself must be on too), then ask again.")
    if status == "asked":
        return "macOS is asking whether Orbit may use your location. Click Allow, then ask me again."
    if status == "timeout":
        return "Location Services didn't find a position within 10 seconds. Try again in a moment."
    return f"Couldn't get the location ({r.get('message') or status or 'no answer'})."


@tool("Where the Mac is right now (street/area, city, country) from Location Services, with accuracy and "
      "coordinates. Use for 'where am I'. Example: 'where am I', 'read my Mac's location'.", {})
def location() -> str:
    if macos.DRY_RUN:
        return "Your Mac is in Springfield."
    return describe(helper("--locate"))


def status() -> bool | str:
    """For permissions.status(): True allowed, 'not asked yet', False denied/off, or 'unknown (...)'."""
    try:
        st = helper("--location-status", timeout=10).get("status")
    except ActionError as e:
        return f"unknown ({e})"
    return {"allowed": True, "not_determined": "not asked yet"}.get(st, False)
