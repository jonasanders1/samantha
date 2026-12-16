"""Menu bar app: python -m samantha.menubar  (normally started by ~/Applications/Samantha.app)

Shows Samantha's state in the menu bar and runs the voice loop in the background.
Say "Samantha, ..." or tap the shortcut (right Option by default), then speak.
Only one copy runs at a time.
"""

from __future__ import annotations

import fcntl
import os
import re
import queue
import subprocess
import sys
import threading
import time
import urllib.request

import rumps

from . import config as config_mod
from . import uitiming
from .main import quiet_startup, run_voice

ICONS = {"loading": "◌", "ready": "◉", "listening": "●", "thinking": "◍", "speaking": "◎", "paused": "○",
         "waiting": "?"}
LABELS = {"loading": "Samantha · loading…", "ready": "Samantha · ready: tap Right Command to talk",
          "listening": "Samantha · listening: tap Right Command to stop",
          "waiting": "Samantha · needs your OK (window, or tap Right Command and say it)",
          "thinking": "Samantha · thinking…", "speaking": "Samantha · speaking…",
          "paused": "Samantha · paused: only the shortcut works"}
APP_PATH = os.path.expanduser("~/Applications/Samantha.app")
LOGIN_NAME = "Samantha"


def _run_dir():
    from . import profile

    d = profile.path("run")
    d.mkdir(parents=True, exist_ok=True)
    return d


def single_instance(lock_path) -> object | None:
    """Hold an exclusive lock for the life of the process. None if another copy holds it."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.write(str(os.getpid()))
    f.flush()
    return f


def ensure_ollama(host: str, wait_s: int = 30) -> bool:
    """Start the Ollama service if it isn't answering."""
    def up() -> bool:
        try:
            urllib.request.urlopen(f"{host}/api/version", timeout=2)
            return True
        except Exception:
            return False

    if up():
        return True
    for brew in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if os.path.exists(brew):
            subprocess.run([brew, "services", "start", "ollama"], capture_output=True)
            break
    for _ in range(wait_s):
        if up():
            return True
        time.sleep(1)
    return False


def request_shortcut_permissions() -> dict:
    """Ask macOS for what the global shortcut needs. Shows the system prompts only if not yet allowed."""
    state = {}
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

        state["accessibility"] = bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}))
    except Exception as e:
        state["accessibility"] = f"unknown ({e})"
    try:
        import Quartz

        state["input_monitoring"] = bool(Quartz.CGPreflightListenEventAccess()) or bool(Quartz.CGRequestListenEventAccess())
    except Exception as e:
        state["input_monitoring"] = f"unknown ({e})"
    return state


def _osa(script: str) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=15)
    return r.stdout.strip() if r.returncode == 0 else ""


def login_item_enabled() -> bool:
    return LOGIN_NAME in _osa('tell application "System Events" to get the name of every login item').split(", ")


def set_login_item(on: bool) -> None:
    if on:
        _osa(f'tell application "System Events" to make login item at end with properties '
             f'{{path:"{APP_PATH}", hidden:true, name:"{LOGIN_NAME}"}}')
    else:
        _osa(f'tell application "System Events" to delete login item "{LOGIN_NAME}"')


def _warm_input_sources() -> None:
    """Read the keyboard layout (Text Input Sources) here, on the main thread, and hand that to pynput.

    macOS asserts that Text Input Sources are used on the main thread; pynput's key listeners read them on their own
    thread when they start, which crashed Samantha once the Swift app was her parent process. The layout is read
    once at start (switching keyboard layouts needs a restart to change what the shortcut keys map to)."""
    try:
        import contextlib

        import pynput._util.darwin as pd
        import pynput.keyboard._darwin as kd

        with pd.keycode_context() as ctx:
            cached = ctx

        @contextlib.contextmanager
        def keycode_context():
            yield cached

        pd.keycode_context = keycode_context
        kd.keycode_context = keycode_context
    except Exception as e:  # noqa: BLE001
        print(f"[keys] couldn't read the keyboard layout: {e!r}", flush=True)


class SamanthaApp(rumps.App):
    def __init__(self):
        super().__init__("Samantha", title="", quit_button=None)
        self.state = "loading"
        self._icon_key = None
        self._phase = 0.0
        self.task_manager = None
        self._ui: queue.Queue = queue.Queue()
        self.cfg = config_mod.load()
        # Who draws: the native Swift UI (Samantha.app itself, samantha/swift_ui.py) or this process (PyObjC).
        from . import ui_bridge

        self.swift = ui_bridge.available() and ui_bridge.start(
            str((self.cfg.get("ui") or {}).get("engine", "python")).lower())
        uitiming.IMPL[0] = "swift" if self.swift else "python"
        _warm_input_sources()
        if ui_bridge.available():
            print(f"[ui] drawn by {'Swift' if self.swift else 'Python'}", flush=True)
        if self.cfg["trigger"]["mode"] == "enter":  # no terminal in a menu bar app
            self.cfg["trigger"]["mode"] = "always"
        quiet_startup(self.cfg)
        self.trigger = None
        from .trigger import SHORTCUT_PRESETS

        tc = self.cfg["trigger"]
        push = tc.get("mode") == "push"
        hk = tc.get("shortcut", "<cmd_r>") if push else tc.get("hotkey")
        key = SHORTCUT_PRESETS.get(hk, hk)
        self.state_item = rumps.MenuItem(LABELS["loading"])
        self.talk_item = rumps.MenuItem(f"Talk now  (or tap {key})", callback=self.talk)
        self.type_item = rumps.MenuItem("Type to Samantha…  (\u2318\u21e7Space)" if tc.get("type_shortcut", "<cmd>+<shift>+<space>")
                                        == "<cmd>+<shift>+<space>" else "Type to Samantha…", callback=self.open_type_box)
        self._asking = ""
        self.pause_item = rumps.MenuItem("Pause the shortcut" if push else "Pause listening for her name",
                                         callback=self.toggle_pause)
        self.wake_item = rumps.MenuItem("Listen for \u201cHey Samantha\u201d", callback=self.toggle_voice_wake)
        self.wake_item.state = bool(tc.get("voice_wake", True)) and push
        self.wake_pause_item = rumps.MenuItem("Pause listening for 1 hour", callback=self.pause_voice_wake)
        self.login_item = rumps.MenuItem("Start at login", callback=self.toggle_login)
        self.spotify_item = rumps.MenuItem("Connect Spotify…", callback=self.connect_spotify)
        self.garmin_item = rumps.MenuItem("Connect Garmin…", callback=self.connect_garmin)
        self.imap_mail_item = rumps.MenuItem("Connect mail…", callback=self.connect_imap_mail)
        self.shortcut_item = rumps.MenuItem(f"Shortcut: {key}")
        presets = dict(SHORTCUT_PRESETS)
        if hk and hk not in presets:
            presets[hk] = hk
        for value, label in presets.items():
            item = rumps.MenuItem(label, callback=lambda it, v=value: self.set_shortcut(v))
            item.state = value == hk
            self.shortcut_item.add(item)
        self.tasks_item = rumps.MenuItem("Tasks: none")
        from .live import LiveFeed

        show_live = bool((self.cfg.get("ui") or {}).get("live_window", True))
        if self.swift:
            self.live = LiveFeed(on_change=lambda st: self._live_panel().show(st, uitiming.live_event(st)),
                                 enabled=show_live)
        else:
            self.live = LiveFeed(on_change=lambda st: self.ui(lambda: self._live_panel().show(st),
                                                              uitiming.live_event(st)), enabled=show_live)
        self.live_item = rumps.MenuItem("Show live window", callback=self.toggle_live)
        self.live_item.state = show_live
        from . import soul

        acfg = self.cfg.get("agent") or {}
        self.soul_item = None
        if soul.enabled(acfg):  # the personality menu only exists once agent.soul is on
            self.soul_item = rumps.MenuItem(f"Personality: {soul.mode(acfg).title()}")
            for m in soul.MODES:
                it = rumps.MenuItem(m.title(), callback=lambda it, v=m: self.set_personality(v))
                it.state = m == soul.mode(acfg)
                self.soul_item.add(it)
        from . import sensitivity
        from .mic_menu import MicMenu

        sensitivity.configure(self.cfg["stt"], self.cfg.get("trigger"))
        self.mic_menu = MicMenu(on_change=self.set_sensitivity, on_open=self._meter)
        self.mic_item = rumps.MenuItem("Mic sensitivity")
        self.mic_item._menuitem.setView_(self.mic_menu.view)
        self.mic_auto_item = rumps.MenuItem("Auto mic sensitivity (learns your voice)",
                                            callback=lambda it: self.set_sensitivity("auto" if not it.state else "manual"))
        self.mic_auto_item.state = sensitivity.SENS.auto
        self._meter_stream = None
        mode_now = str(acfg.get("ui_mode") or "background")
        self.ui_mode_item = rumps.MenuItem("Working in apps")
        for m, title in (("background", "In the background"), ("watch", "Show me (apps come forward)"),
                         ("guide", "Guide (only point, never click or type)")):
            it = rumps.MenuItem(title, callback=lambda it, v=m: self.set_ui_mode(v))
            it.state = m == mode_now
            self.ui_mode_item.add(it)
        from . import companion

        companion.ENABLED[0] = bool((self.cfg.get("ui") or {}).get("companion", True))
        self.companion_item = rumps.MenuItem("Show companion (where she works)", callback=self.toggle_companion)
        self.companion_item.state = companion.ENABLED[0]
        self.ui_mode_item.add(self.companion_item)
        self.privacy_item = rumps.MenuItem("Privacy")
        self.secrets_item = rumps.MenuItem("Hide secrets from Claude (keys, passwords, codes)",
                                           callback=lambda it: self.set_flag(it, "hide_secrets"))
        self.secrets_item.state = bool(acfg.get("hide_secrets", True))
        self.learn_item = rumps.MenuItem("Learn about me on her own", callback=lambda it: self.set_flag(it, "learn"))
        self.learn_item.state = bool(acfg.get("learn", True))
        self.privacy_item.add(self.secrets_item)
        self.privacy_item.add(self.learn_item)
        self.privacy_item.add(rumps.MenuItem("What she learned about you…", callback=self.open_learned_facts))
        self.privacy_item.add(rumps.MenuItem("What she learned from mistakes…", callback=self.open_learning_review))
        self.privacy_item.add(rumps.MenuItem("Undo the last thing she learned", callback=self.undo_learning))
        self.follow_item = rumps.MenuItem("Keep listening after she replies", callback=self.toggle_follow)
        self.follow_item.state = str(tc.get("follow_up", "always")) != "off"
        self.task_lines: list[str] = []
        self._tasks_dirty = False
        self.menu = [self.state_item, None, self.talk_item, self.type_item, self.wake_item, self.wake_pause_item, self.pause_item, self.shortcut_item, self.live_item] + ([self.soul_item] if self.soul_item else []) + [self.ui_mode_item, self.privacy_item, self.follow_item, None, self.mic_item, self.mic_auto_item, None, self.tasks_item, None,
                     self.spotify_item, self.garmin_item, self.imap_mail_item, self.login_item, "Set up permissions…", "Open transcript", "Open log", "Edit vocabulary…", "Refresh vocabulary now", "Learned rules…", None, "Quit Samantha"]
        threading.Thread(target=self._spotify_status, daemon=True).start()
        threading.Thread(target=self._garmin_status, daemon=True).start()
        threading.Thread(target=self._imap_mail_status, daemon=True).start()
        from . import vocab_auto
        vocab_auto.run_daily(log=lambda m: print(m, flush=True))  # names from Contacts, Slack... once a day
        from . import routing
        found = {k: bool(routing.profile_dir(k)[0]) for k in routing.area_emails()}
        print(f"[routing] Chrome profiles: {len(routing.chrome_profiles())} found, matched {found}", flush=True)
        if os.path.exists(APP_PATH):
            threading.Thread(target=lambda: (lambda on: self.ui(lambda: setattr(self.login_item, "state", on)))(
                login_item_enabled()), daemon=True).start()
        threading.Thread(target=self._run, daemon=True).start()
        if os.environ.pop("SAMANTHA_SETUP_PERMISSIONS", "") == "1":
            threading.Thread(target=self._setup_permissions, daemon=True).start()
        rumps.Timer(self._refresh_tasks, 2).start()
        rumps.Timer(self._drain_ui, 0.1).start()
        rumps.Timer(self._draw_icon, 0.12).start()
        if self.swift:
            self._start_swift()

    # -- the Swift UI (samantha/swift_ui.py) ------------------------------------------------------------------
    def _start_swift(self) -> None:
        from PyObjCTools import AppHelper

        from . import swift_ui, ui_bridge

        self.mic_item._swift_view = "mic"
        self._menu_open = False
        self._live_panel()
        self._panel()
        self.menu_sync = swift_ui.MenuSync(self)
        rumps.Timer(lambda _: self.menu_sync.check(), 0.25).start()
        ui_bridge.on("drawn", lambda m: uitiming.record_wall(m.get("event", ""), m["at"], m["start"], m["done"]))
        ui_bridge.on("menu_open", lambda m: (setattr(self, "_menu_open", bool(m.get("on"))),
                                             AppHelper.callAfter(self._meter, bool(m.get("on")))))
        ui_bridge.on("mic_step", lambda m: AppHelper.callAfter(self.set_sensitivity, int(m.get("v", 3))))
        from . import pill

        ui_bridge.on("pill_answer", lambda m: AppHelper.callAfter(pill.swift_answer, m))
        self._level_pump = swift_ui.LevelPump(lambda: self.state == "listening" or self._menu_open,
                                              mic=lambda: self._menu_open)

    def ui(self, fn, event: str = "") -> None:
        """AppKit may only be touched on the main thread (doing it elsewhere crashed Samantha): queue it.
        A named event is timed into logs/ui_latency.csv (samantha/uitiming.py)."""
        self._ui.put((fn, event, time.perf_counter()))

    def _drain_ui(self, _):
        while True:
            try:
                fn, event, asked = self._ui.get_nowait()
            except queue.Empty:
                return
            started = time.perf_counter()
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                print(f"[menu] {e!r}", flush=True)
            if event:
                uitiming.record(event, asked, started, time.perf_counter())

    def set_shortcut(self, value: str) -> None:
        """Menu: pick a shortcut. Saved to config.yaml and used right away."""

        from .trigger import SHORTCUT_PRESETS

        config_mod.save_value("trigger", "shortcut", value)
        self.cfg["trigger"]["shortcut"] = value
        name = SHORTCUT_PRESETS.get(value, value)
        for item in self.shortcut_item.values():
            item.state = item.title == name
        self.shortcut_item.title = f"Shortcut: {name}"
        self.talk_item.title = f"Talk now  (or tap {name})"
        ok = self.trigger.set_hotkey(value) if hasattr(self.trigger, "set_hotkey") else False
        print(f"Shortcut set to {name}" + ("" if ok else " (key listener not running: check permissions)"), flush=True)

    def _draw_icon(self, _):
        """Menu bar icon: still bars when idle, bars moving with your voice while listening, a slow ripple while
        thinking, a peach dot when Samantha needs your OK. Only redrawn when something changes."""
        item = getattr(getattr(self, "_nsapp", None), "nsstatusitem", None)
        if item is None:
            return
        if self.swift:
            if item.isVisible():
                item.setVisible_(False)  # Samantha.app shows the icon
            if self.state == "thinking":
                self._tool_title(getattr(getattr(self, "live", None), "state", None))
            return
        from . import brand, stt

        lp = getattr(self, "live_panel", None)
        if lp is not None:
            lp.tick(stt.LEVEL[0])
        s = self.state
        if s == "listening":
            self._phase += 0.5
            lvl = min(1.0, (stt.LEVEL[0] * 9) ** 0.6)
            key = ("l", round(lvl, 1), round(self._phase, 1))
            img = lambda: brand.menubar_image(level=max(0.08, lvl), phase=self._phase)  # noqa: E731
        elif s in ("thinking", "speaking"):
            live = getattr(getattr(self, "live", None), "state", None)
            effort = getattr(live, "effort", "easy") if s == "thinking" else "easy"
            self._phase += {"easy": 0.25, "normal": 0.4, "hard": 0.6}.get(effort, 0.25)  # busier work, faster ripple
            level = {"easy": 0.35, "normal": 0.5, "hard": 0.7}.get(effort, 0.35) if s == "thinking" else 0.6
            key = ("t", round(self._phase, 1), effort)
            img = lambda: brand.menubar_image(level=level, phase=self._phase)  # noqa: E731
            self._tool_title(live if s == "thinking" else None)
        elif s == "waiting":
            key, img = ("w",), lambda: brand.menubar_image(dot="waiting")
        else:
            key, img = (s,), lambda: brand.menubar_image()  # the state too: loading is dimmed, ready isn't
        if key == self._icon_key:
            return
        self._icon_key = key
        button = item.button()
        button.setImage_(img())
        button.setAlphaValue_(0.45 if s in ("paused", "loading") else 1.0)
        if self.title:
            self.title = ""

    def _on_tasks(self, manager):
        """Called from the agents thread: remember the lines, the timer draws them on the main thread."""
        self.task_manager = manager
        lines = []
        for t in list(manager.tasks.values())[-8:]:
            icon = {"starting": "…", "running": "⏳", "done": "✓", "failed": "✗", "cancelled": "–"}.get(t.status, "?")
            detail = t.last_update if t.status == "running" else (t.result or t.error or t.status)
            lines.append(f"{icon} {t.name} ({t.age()}): {detail}"[:90])
        self.task_lines = lines
        self._tasks_dirty = True

    def _refresh_tasks(self, _):
        # Take the flag before reading the tasks: a task that finishes while the panel is being drawn sets it
        # again, so its "done" is picked up next tick (clearing it afterwards lost that, and the card stayed on
        # "Working" forever).
        dirty, self._tasks_dirty = self._tasks_dirty, False
        m = self.task_manager
        panel = getattr(self, "panel", None)
        showing = bool(panel is not None and panel.tasks)
        if m is not None and (dirty or showing or m.running()):
            from .panel import task_rows

            rows = task_rows(m)  # the real task list: rows that aren't running any more leave the panel
            if showing or any(r["status"] in ("starting", "running") for r in rows):
                self._panel().set_tasks(rows)
        if not dirty:
            return
        running = sum(1 for line in self.task_lines if line.startswith(("⏳", "…")))
        self.tasks_item.title = f"Tasks: {running} running" if running else (
            "Tasks" if self.task_lines else "Tasks: none")
        if self.tasks_item._menu is not None:
            self.tasks_item.clear()
        for line in reversed(self.task_lines):
            self.tasks_item.add(rumps.MenuItem(line))

    def _run(self):
        try:
            v2 = self.cfg.get("brain", "claude") == "claude"
            if not v2:
                self.ui(lambda: setattr(self.state_item, "title", "Starting Ollama…"))
                if not ensure_ollama(self.cfg["llm"]["host"]):
                    raise RuntimeError("Ollama is not running. Run: brew services start ollama")
            perms = request_shortcut_permissions()
            print(f"Shortcut permissions: {perms}", flush=True)
            try:
                from . import permissions
                print(f"Permissions: {permissions.status()}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"Permissions: unknown ({e})", flush=True)
            if perms.get("accessibility") is not True or perms.get("input_monitoring") is not True:
                print("The shortcut needs Accessibility and Input Monitoring for Samantha (System Settings > "
                      "Privacy & Security). Until then use the menu's \"Talk now\". Samantha picks the permission "
                      "up by itself once it's on.", flush=True)
                threading.Thread(target=self._wait_for_permissions, daemon=True).start()
            if v2:
                from .assistant import run_voice as run_voice_v2

                run_voice_v2(self.cfg, status=self.set_state, on_ready=self._ready, on_tasks=self._on_tasks,
                             on_question=self._on_question, on_details=self._on_details, live=self.live,
                             on_mode=self.set_personality)
            else:
                run_voice(self.cfg, status=self.set_state, on_ready=self._ready)
            rumps.quit_application()  # "goodbye Samantha"
        except BaseException as e:  # show the problem instead of dying silently
            print(f"Samantha stopped: {e!r}", flush=True)
            msg = str(e)
            self.state = "paused"
            self.ui(lambda: (setattr(self.state_item, "title", f"Stopped: {msg}"[:80]),
                             rumps.notification("Samantha stopped", "", msg[:200])))

    def _wait_for_permissions(self):
        """When Accessibility is switched on, restart the key listener so the shortcut works without a relaunch."""
        try:
            from ApplicationServices import AXIsProcessTrusted
        except Exception:
            return
        while not AXIsProcessTrusted():
            time.sleep(3)
        time.sleep(1)
        if self.trigger is not None and hasattr(self.trigger, "set_hotkey"):
            ok = self.trigger.set_hotkey(self.trigger.hotkey)
            print(f"Accessibility allowed: shortcut listener restarted ({'ok' if ok else self.trigger.error}).",
                  flush=True)
            self.ui(lambda: rumps.notification("Samantha", "", "The shortcut works now."))

    def _ready(self, trigger):
        self.trigger = trigger
        if hasattr(trigger, "on_type"):
            if self.swift:  # Swift draws: no main-thread queue in between
                trigger.on_type = lambda: self.open_type_box(None)
            else:
                trigger.on_type = lambda: self.ui(lambda: self.open_type_box(None), "type_box")

    def open_type_box(self, _):
        """Menu or Cmd+Shift+Space: type to her in the live window (numbers, names she didn't catch, a yes/no).
        Pressing it again while typing cancels."""
        lp = self._live_panel()
        if lp.typing:
            lp.stop_typing()
        else:
            lp.start_typing(self._typed)

    def _typed(self, text: str) -> None:
        from . import typed

        typed.submit(text)

    def _panel(self):
        if getattr(self, "panel", None) is None:
            if self.swift:
                from .swift_ui import SwiftPanel as Panel
            else:
                from .panel import Panel

            self.panel = Panel()
        return self.panel

    def _live_panel(self):
        if getattr(self, "live_panel", None) is None:
            if self.swift:
                from .swift_ui import SwiftLivePanel as LivePanel
            else:
                from .live_panel import LivePanel

            self.live_panel = LivePanel(on_open=lambda text: self._panel().info("Samantha", text) if text else None)
        return self.live_panel

    def _now_or_queued(self, fn, event: str = "") -> None:
        """The Swift UI takes updates from any thread right away; the Python UI needs the main-thread queue."""
        if self.swift:
            fn()
        else:
            self.ui(fn, event)

    def set_personality(self, m: str, save: bool = True) -> None:
        """Menu (or voice, via on_mode): Playful / Balanced / Serious. Saved as agent.personality."""
        from . import soul

        acfg = self.cfg.setdefault("agent", {})
        soul.set_mode(acfg, m)
        if save:
            self._save_personality(m)
        if self.soul_item is not None:
            def tick():
                self.soul_item.title = f"Personality: {m.title()}"
                for it in self.soul_item.values():
                    it.state = it.title.lower() == m
            self.ui(tick)

    def set_ui_mode(self, m: str) -> None:
        """Menu: work in apps in the background, or bring them forward with a click marker. Saved as agent.ui_mode."""
        from . import uiax

        uiax.set_mode(m)
        self.cfg.setdefault("agent", {})["ui_mode"] = m
        config_mod.save_value("agent", "ui_mode", m)

        def tick():
            for it in self.ui_mode_item.values():
                if it.title.startswith("Show companion"):
                    continue
                it.state = it.title.lower().startswith({"background": "in the background", "watch": "show me",
                                                        "guide": "guide"}.get(m, m))
        self.ui(tick)

    def toggle_companion(self, item):
        """Menu: the small mark that shows what she's doing and where (saved as ui.companion)."""
        from . import companion

        on = not item.state
        item.state = on
        companion.enable(on)
        config_mod.save_value("ui", "companion", "true" if on else "false")
        self.cfg.setdefault("ui", {})["companion"] = on

    def _save_personality(self, m: str) -> None:
        config_mod.save_value("agent", "personality", m)

    def toggle_follow(self, item):
        """Menu: after she replies, listen on by herself (Esc stops), or only on "Hey Samantha"/the shortcut."""

        on = not item.state
        item.state = on
        self.cfg["trigger"]["follow_up"] = "always" if on else "off"  # the voice loop reads this each time
        config_mod.save_value("trigger", "follow_up", "always" if on else "off")

    def set_sensitivity(self, setting) -> None:
        """Menu slider (1-5) or Auto. Used right away, saved as stt.sensitivity in config.yaml."""
        from . import sensitivity

        sensitivity.SENS.set(sensitivity.SENS.step if setting == "manual" else setting)
        self.mic_auto_item.state = sensitivity.SENS.auto
        self.mic_menu.refresh()
        try:
            config_mod.save_value("stt", "sensitivity", "auto" if str(sensitivity.SENS.setting) == "auto" else int(sensitivity.SENS.setting))
        except Exception as e:  # noqa: BLE001
            print(f"[menu] couldn't save the sensitivity: {e}", flush=True)
        self.cfg["stt"]["sensitivity"] = sensitivity.SENS.setting
        print(f"[stt] mic sensitivity: {sensitivity.SENS.profile().label}", flush=True)

    def _meter(self, on: bool) -> None:
        """The menu opened: make sure the meter has sound to show (the mic only, while the menu is open)."""
        from . import sensitivity

        if not on:
            s, self._meter_stream = self._meter_stream, None
            if s is not None:
                s.stop()
                s.close()
            return
        vw = self._voice_wake()
        if vw is not None and getattr(vw, "_stream", None) is not None or self._meter_stream is not None:
            return  # "Hey Samantha" is listening already and feeds the meter
        cb = lambda d, n, t, st: sensitivity.SENS.observe(d[:, 0])  # noqa: E731
        if sensitivity.METER_SOURCE is not None:
            s = sensitivity.METER_SOURCE(cb)
        else:
            import sounddevice as sd

            s = sd.InputStream(samplerate=16000, channels=1, dtype="float32", blocksize=512, callback=cb,
                               device=self.cfg["stt"].get("input_device"))
        s.start()
        self._meter_stream = s

    def _voice_wake(self):
        return getattr(self.trigger, "voice_wake", None) if self.trigger is not None else None

    def toggle_voice_wake(self, item):
        """Menu: "Hey Samantha" on/off (saved in config.yaml). Off closes the mic; the shortcut keeps working."""

        on = not item.state
        vw = self._voice_wake()
        if vw is None and on:
            rumps.notification("Samantha", "", "\u201cHey Samantha\u201d needs the shortcut mode and its model.")
            return
        item.state = on
        if vw is not None:
            vw.set_enabled(on)
        self.wake_pause_item.title = "Pause listening for 1 hour"
        config_mod.save_value("trigger", "voice_wake", "true" if on else "false")
        self.cfg["trigger"]["voice_wake"] = on

    def pause_voice_wake(self, item):
        """Menu: close the mic for an hour (or resume now)."""
        vw = self._voice_wake()
        if vw is None or not vw.enabled:
            return
        if vw.active:
            vw.pause(3600)
            until = time.strftime("%H:%M", time.localtime(time.time() + 3600))
            item.title = f"Resume listening (paused until {until})"
            threading.Timer(3600, lambda: self.ui(lambda: setattr(item, "title", "Pause listening for 1 hour"))).start()
        else:
            vw.pause(0)
            item.title = "Pause listening for 1 hour"

    def toggle_live(self, item):
        """Menu: the live window on/off (saved in config.yaml)."""

        on = not item.state
        item.state = on
        self.live.enabled = on
        if not on and getattr(self, "live_panel", None) is not None:
            self.live_panel.show(type(self.live.state)())
        config_mod.save_value("ui", "live_window", "true" if on else "false")
        self.cfg.setdefault("ui", {})["live_window"] = on

    def _on_question(self, q):
        """From the voice thread: show (or hide, q=None) the details of a yes/no question with buttons."""
        from . import pill

        if q is None:
            self._asking = ""
            pill.hide()  # answered any way (voice, card, pill, Esc): the pill at the control goes too
            self._now_or_queued(lambda: self._panel().hide())
            return
        self._asking = q.text
        from .conversation import Conversation

        def answer(yes: bool):
            if not q.done.is_set():
                Conversation.resolve(q, "yes" if yes else "")
                print(f"You (button): {'Yes' if yes else 'No'}", flush=True)
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", q.explain or "") if x and not re.search(
            r"Say yes or no|in the (Samantha|Samantha) window|details are", x)]
        sentence = " ".join(sentences[:2]) if (q.explain or "") != q.text else ""
        if self.swift:
            self._panel().ask(q.text, q.details, answer, sentence=sentence, event="card:ask")
        else:
            self.ui(lambda: self._panel().ask(q.text, q.details, answer, sentence=sentence), "card:ask")
        if getattr(q, "target", None):  # a UI step: also a small "Press Send  Cancel  Yes" right at the control
            pill.show(q.target, q.action or "Press this", answer)

    def _on_details(self, title: str, text: str):
        if self.swift:
            self._panel().info(title, text, event="card:info")
        else:
            self.ui(lambda: self._panel().info(title, text), "card:info")

    def _tool_title(self, live) -> None:
        """The menu's first line names what she's doing: 'Samantha · Checking your mail'."""
        title = LABELS["thinking"]
        if live is not None and live.tool and live.status:
            title = f"Samantha · {live.status.rstrip('…')}"
        if self.state_item.title != title:
            self.state_item.title = title

    def set_state(self, state: str):
        if state == "ready" and getattr(self.trigger, "paused", False):
            state = "paused"
        self.state = state
        from . import companion

        if (cs := companion.menu_state(state)) is not None:
            companion.set_state(cs)
        label = LABELS.get(state, state)
        if self.swift:
            from . import ui_bridge

            ui_bridge.send({"t": "state", "state": state, "event": f"state:{state}"})
        self.ui(lambda: setattr(self.state_item, "title", label))

    def talk(self, _):
        if self.trigger is not None and hasattr(self.trigger, "fire"):
            self.trigger.fire()

    def toggle_pause(self, item):
        if self.trigger is None or not hasattr(self.trigger, "paused"):
            return
        self.trigger.paused = not self.trigger.paused
        item.state = self.trigger.paused
        self.set_state("ready")

    def toggle_login(self, item):
        if not os.path.exists(APP_PATH):
            rumps.alert("Samantha.app not found", f"Run scripts/build_app.sh first ({APP_PATH}).")
            return
        set_login_item(not item.state)
        item.state = login_item_enabled()

    def _spotify_status(self):
        from . import spotify

        try:
            spotify.client()
            title = "Spotify connected ✓ (reconnect…)"
        except Exception:
            title = "Connect Spotify…"
        self.ui(lambda: setattr(self.spotify_item, "title", title))

    def connect_spotify(self, _):
        """Run the one-time Spotify login (opens the browser) without a terminal."""
        def run():
            self.ui(lambda: setattr(self.spotify_item, "title", "Connecting Spotify… (finish in the browser)"))
            proc = subprocess.run([sys.executable, "-m", "samantha.spotify_auth"], cwd=str(config_mod.ROOT),
                                  capture_output=True, text=True)
            print(proc.stdout + proc.stderr, flush=True)
            ok = proc.returncode == 0
            note = "Connected to Samantha." if ok else (proc.stdout.strip().splitlines() or ["Login failed."])[-1][:200]
            self.ui(lambda: rumps.notification("Spotify", "", note))
            self._spotify_status()
        threading.Thread(target=run, daemon=True).start()

    def _garmin_status(self):
        from . import garmin

        title = "Garmin connected ✓ (reconnect…)" if garmin.connected() else "Connect Garmin…"
        self.ui(lambda: setattr(self.garmin_item, "title", title))

    def connect_imap_mail(self, _):
        """The IMAP mail account: a native form (own process) takes the login, tests it, keeps it in the Keychain."""
        def run():
            from . import imap_mail

            label = imap_mail.label()
            self.ui(lambda: setattr(self.imap_mail_item, "title", f"Connecting {label}… (finish in the window)"))
            proc = subprocess.run([sys.executable, "-m", "samantha.imap_mail_login"], cwd=str(config_mod.ROOT),
                                  capture_output=True, text=True)
            line = (proc.stdout.strip().splitlines() or ["CANCEL"])[-1]
            print(f"[mail] {line[:200]}", flush=True)
            self._imap_mail_status()

        threading.Thread(target=run, daemon=True).start()

    def _imap_mail_status(self):
        from . import imap_mail

        s = imap_mail.load()
        label = imap_mail.label()
        title = f"{label}: {s.get('email') or s.get('username')} ✓ (reconnect…)" if s else f"Connect {label}…"
        self.ui(lambda: setattr(self.imap_mail_item, "title", title))

    def connect_garmin(self, _):
        """The sign-in window runs as its own small process; only the tokens come back (via the Keychain)."""
        def run():
            from . import garmin

            self.ui(lambda: setattr(self.garmin_item, "title", "Connecting Garmin… (finish in the window)"))
            proc = subprocess.run([sys.executable, "-m", "samantha.garmin_login"], cwd=str(config_mod.ROOT),
                                  capture_output=True, text=True)
            print(f"[garmin] {(proc.stdout.strip().splitlines() or ['closed'])[-1]}", flush=True)
            garmin.reset()
            if proc.returncode == 0:
                self.ui(lambda: rumps.notification("Garmin", "", "Connected to Samantha."))
            self._garmin_status()
        threading.Thread(target=run, daemon=True).start()

    @rumps.clicked("Set up permissions…")
    def setup_permissions(self, _):
        threading.Thread(target=self._setup_permissions, daemon=True).start()

    def _setup_permissions(self):
        """Ask for each missing permission in turn, then reopen Samantha so all of them take effect."""
        from . import permissions

        if getattr(self, "_perm_running", False):
            return
        self._perm_running = True
        try:
            before = permissions.status()
            print(f"Permissions before setup: {before}", flush=True)
            after = permissions.run_setup(
                notify=lambda t, m: self.ui(lambda: rumps.notification("Samantha", t, m)))
            if after != before:
                print("Permissions changed: reopening Samantha.", flush=True)
                subprocess.Popen(["/bin/sh", "-c", f'sleep 3; open "{APP_PATH}"'], start_new_session=True)
                self.ui(rumps.quit_application)
        finally:
            self._perm_running = False

    @rumps.clicked("Open transcript")
    def open_transcript(self, _):
        path = config_mod.logs_dir(self.cfg) / "transcript.log"
        path.touch(exist_ok=True)
        subprocess.run(["open", "-a", "Console", str(path)])

    def set_flag(self, item, key: str) -> None:
        """Privacy menu: hide_secrets / learn on or off, saved in your config."""
        from . import hidden, learn

        on = not item.state
        item.state = on
        {"hide_secrets": hidden.ENABLED, "learn": learn.ENABLED}[key][0] = on
        if key == "hide_secrets" and not on:
            hidden.clear()
        self.cfg.setdefault("agent", {})[key] = on
        config_mod.save_value("agent", key, on)

    def open_learned_facts(self, _):
        from . import learn

        p = learn.path()
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# What Samantha picked up about you on her own\n# Delete any line you don't want her to "
                         "keep. What you ask her to remember is in memory.md.\n\n")
        subprocess.run(["open", "-e", str(p)])

    def open_learning_review(self, _):
        from . import lessons

        subprocess.run(["open", "-e", str(lessons.write_review())])

    def undo_learning(self, _):
        from . import lessons

        rumps.notification("Samantha", "Undo", lessons.undo_last())

    @rumps.clicked("Learned rules…")
    def open_learned(self, _):
        from . import routing

        if not routing.LEARNED.exists():
            routing.LEARNED.write_text("# What Samantha learned from your corrections\n\n")
        subprocess.run(["open", "-e", str(routing.LEARNED), str(routing.ROUTING)])

    @rumps.clicked("Refresh vocabulary now")
    def refresh_vocabulary(self, _):
        """Re-read names from Contacts, Slack, apps, tools and playlists (in the background)."""
        def run():
            from . import vocab_auto

            counts = vocab_auto.refresh(log=lambda m: print(m, flush=True))
            note = ", ".join(f"{n} {k}" for k, n in counts.items() if n)
            self.ui(lambda: rumps.notification("Vocabulary", "", f"Updated: {note}."))
        threading.Thread(target=run, daemon=True).start()

    @rumps.clicked("Edit vocabulary…")
    def edit_vocabulary(self, _):
        from . import vocabulary

        subprocess.run(["open", "-e", str(vocabulary.PATH)])

    @rumps.clicked("Open log")
    def open_log(self, _):
        subprocess.run(["open", "-a", "Console", str(config_mod.logs_dir(self.cfg) / "samantha.log")])

    @rumps.clicked("Quit Samantha")
    def quit(self, _):
        rumps.quit_application()


def main() -> None:
    from .main import clean_inherited_env
    from . import profile

    clean_inherited_env()
    profile.ensure()  # create or migrate the owner's folder before anything reads it
    from . import episodes

    episodes.backfill()  # once: the old guard.csv becomes the first episodes, so the scoreboard has a history
    try:
        sys.stdout.reconfigure(line_buffering=True)  # the log keeps the order things happened in
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass
    lock = single_instance(_run_dir() / "samantha.lock")
    if lock is None:
        print("Samantha is already running.", flush=True)
        rumps.notification("Samantha", "", "Samantha is already running (see the bars in the menu bar).")
        sys.exit(0)
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon
    SamanthaApp().run()


if __name__ == "__main__":
    main()
