"""The macOS permissions Orbit needs, checked and asked for one at a time.

Runs inside Orbit.app (python is its child), so macOS files every answer under Orbit.
Menu: "Set up permissions…". Also on start with ORBIT_SETUP_PERMISSIONS=1
(`open --env ORBIT_SETUP_PERMISSIONS=1 ~/Applications/Orbit.app`).
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

APP = Path.home() / "Applications/Orbit.app"
PANE = "x-apple.systempreferences:com.apple.preference.security?"

# (key, name shown to the user, System Settings anchor)
STEPS = [
    ("accessibility", "Accessibility", "Privacy_Accessibility"),
    ("input_monitoring", "Input Monitoring", "Privacy_ListenEvent"),
    ("microphone", "Microphone", "Privacy_Microphone"),
    ("screen", "Screen & System Audio Recording", "Privacy_ScreenCapture"),
]


def _ax(prompt: bool = False) -> bool:
    from ApplicationServices import AXIsProcessTrusted, AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

    return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})) if prompt else bool(AXIsProcessTrusted())


def _mic_status() -> int:
    """0 not asked yet, 1 restricted, 2 denied, 3 allowed."""
    import objc

    objc.loadBundle("AVFoundation", {}, bundle_path="/System/Library/Frameworks/AVFoundation.framework",
                    scan_classes=False)
    return int(objc.lookUpClass("AVCaptureDevice").authorizationStatusForMediaType_("soun"))


def status() -> dict[str, bool | str]:
    out: dict[str, bool | str] = {}
    try:
        out["accessibility"] = _ax()
    except Exception as e:
        out["accessibility"] = f"unknown ({e})"
    try:
        import Quartz

        out["input_monitoring"] = bool(Quartz.CGPreflightListenEventAccess())
        out["screen"] = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception as e:
        out.setdefault("input_monitoring", f"unknown ({e})")
        out["screen"] = f"unknown ({e})"
    try:
        out["microphone"] = {3: True, 0: "not asked yet"}.get(_mic_status(), False)
    except Exception as e:
        out["microphone"] = f"unknown ({e})"
    # Location Services: not a setup step (asked the first time the user says "where am I"), only reported.
    from .tools import location

    out["location"] = location.status()
    return out


def _request(key: str) -> None:
    """Make macOS show its own question for this permission (it only does so while undecided)."""
    if key == "accessibility":
        _ax(prompt=True)
    elif key == "input_monitoring":
        import Quartz

        Quartz.CGRequestListenEventAccess()
    elif key == "microphone":
        import sounddevice as sd  # opening the mic for a moment is what asks; nothing is kept

        try:
            with sd.InputStream(channels=1, samplerate=16000):
                time.sleep(0.3)
        except Exception as e:
            print(f"[permissions] mic: {e}", flush=True)
    elif key == "screen":
        import Quartz

        Quartz.CGRequestScreenCaptureAccess()
        _touch_system_audio()


def _touch_system_audio(seconds: float = 2.0) -> None:
    """Start the system-audio tap once (plays nothing, keeps nothing) so macOS asks about System Audio Recording."""
    from .capture import helper_path

    helper = helper_path()
    if not helper:
        return
    try:
        p = subprocess.Popen([helper], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(seconds)
        p.terminate()
    except Exception as e:
        print(f"[permissions] system audio: {e}", flush=True)


def open_pane(anchor: str) -> None:
    subprocess.run(["open", PANE + anchor], check=False)


def run_setup(notify=None, wait_s: float = 120.0, poll_s: float = 2.0) -> dict:
    """Ask for each missing permission in turn: macOS's own prompt, then its System Settings page.

    Waits up to `wait_s` per step for it to be switched on, then moves on. Returns the final status.
    """
    say = notify or (lambda title, text: None)
    revealed = False
    for i, (key, name, anchor) in enumerate(STEPS, 1):
        if status().get(key) is True:
            print(f"[permissions] {name}: already on", flush=True)
            continue
        print(f"[permissions] {i}/{len(STEPS)} {name}: asking", flush=True)
        say(f"Permission {i} of {len(STEPS)}: {name}",
            "Turn on Orbit in the page that opens (or click Allow).")
        _request(key)
        if key != "microphone" or status().get("microphone") is False:
            time.sleep(1.5)  # let macOS's own question show first
            open_pane(anchor)
        if key in ("accessibility", "input_monitoring", "screen") and not revealed:
            subprocess.run(["open", "-R", str(APP)], check=False)  # to drag in with + if it's not listed
            revealed = True
        end = time.time() + wait_s
        while time.time() < end and status().get(key) is not True:
            time.sleep(poll_s)
        print(f"[permissions] {name}: {'on' if status().get(key) is True else 'still off'}", flush=True)
    final = status()
    print(f"[permissions] done: {final}", flush=True)
    return final
