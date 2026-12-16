"""Samantha uses any Mac app herself: read its window through the Accessibility tree, then click, fill in,
type, press keys, use menus and scroll. Runs inside Samantha.app, so it uses her Accessibility permission.

The model sees a compact list of the window's controls with ids (ui_look), then acts on an id. Safety lives here,
not in the prompt:
  - clicks on Send / Delete / Pay / Submit-type controls and sending keys (Cmd+Return, Return in a chat app)
    need a yes with a read-back (risk() -> the question the Gate asks);
  - password fields are never typed into;
  - Right Command or a double Esc stops a running sequence (abort()), also mid-stroke while drawing (draw()).

Two ways to work (set_mode, the menu, or "show me" / "do it in the background" by voice):
  - background (the default): she acts through Accessibility (press, focus, insert text, menu items) and sends keys
    to that app alone (CGEventPostToPid). The app is never brought forward and the mouse never moves, so the user
    keeps working. Where an app won't take that, the step brings it forward and says so (take_notes()).
  - watch: the app comes to the front and a marker shows each click, like a person working.
  - guide: she only shows (guide.py, guide_overlay.py): every step that would click, type, press keys, use a menu,
    scroll or draw is refused here (GuideOnly), whatever the prompt says. guide_request() turns it on for one
    request's steps ("how do I...", "show me where...", "guide me") without changing the mode.
Whenever she drives the real mouse and keyboard (watch mode, or a background step that had to come forward), the
user touching either pauses her (a listen-only event tap; her own events carry a tag).
"""

from __future__ import annotations

import math
import re
import subprocess
import threading
import time
from dataclasses import dataclass

MAX_ITEMS = 160          # controls listed per look
MAX_VISIT = 4000         # elements walked per look
LOOK_TIMEOUT_S = 3.0

INTERACTIVE = {
    "AXButton", "AXTextField", "AXTextArea", "AXSecureTextField", "AXCheckBox", "AXRadioButton", "AXPopUpButton",
    "AXMenuButton", "AXComboBox", "AXLink", "AXSlider", "AXIncrementor", "AXDisclosureTriangle", "AXTabGroup",
    "AXSearchField", "AXRow", "AXCell", "AXMenuItem", "AXSegmentedControl", "AXColorWell", "AXDateField",
    "AXStepper", "AXSwitch", "AXToggle", "AXOutlineRow",
}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXDateField"}
SHORT_ROLE = {"AXButton": "button", "AXTextField": "field", "AXTextArea": "textarea", "AXSecureTextField": "password",
              "AXCheckBox": "checkbox", "AXRadioButton": "radio", "AXPopUpButton": "popup", "AXMenuButton": "menubutton",
              "AXComboBox": "combobox", "AXLink": "link", "AXSlider": "slider", "AXStaticText": "text",
              "AXRow": "row", "AXCell": "cell", "AXMenuItem": "menuitem", "AXTabGroup": "tabs",
              "AXSearchField": "search", "AXDisclosureTriangle": "disclosure", "AXOutlineRow": "row",
              "AXSegmentedControl": "segments", "AXIncrementor": "stepper", "AXHeading": "heading"}

# Controls whose effect leaves the Mac or can't be undone: always a yes with a read-back.
RISKY_LABEL = re.compile(  # only these ask first (the user's list): send, delete, pay/buy, submit/post, sign in
    r"\b(send|send now|reply all|forward|post|publish|tweet|submit|delete|remove|trash|erase|discard|empty trash|"
    r"pay|pay now|buy|buy now|purchase|order|place order|checkout|check out|transfer|donate|book now|"
    r"sign in|log in|login|share|install|installer|del med|"
    r"sende|send inn|svar alle|videresend|publiser|slett|fjern|forkast|tøm|betal|kjøp|bestill|overfør|logg inn)\b",
    re.I)
CHAT_APPS = {"Slack", "Microsoft Teams", "Messages", "Discord", "WhatsApp", "Telegram", "Signal", "Messenger"}
RISKY_KEYS = re.compile(r"^(cmd\+(return|enter)|cmd\+shift\+d|cmd\+(delete|backspace)|cmd\+option\+(delete|backspace)|"
                        r"shift\+cmd\+(delete|backspace)|ctrl\+return)$", re.I)


@dataclass
class Item:
    id: int
    el: object
    role: str
    label: str
    value: str
    app: str


_items: dict[int, Item] = {}
_last_app = [""]
_abort_until = [0.0]
_lock = threading.Lock()


class Stopped(RuntimeError):
    pass


_last_post = [0.0]
_last_action = [-1e9]   # when Samantha last sent a key herself (her own Esc must not stop her)


def abort(seconds: float = 4.0) -> bool:
    """Right Command or Esc: stop the UI action running now and refuse new ones for a moment."""
    now = time.monotonic()
    if now - _last_post[0] < 0.5 or now - _last_action[0] > 15:  # her own key, or no UI work going on
        return False
    _abort_until[0] = time.monotonic() + seconds
    return True


def _check_abort() -> None:
    now = time.monotonic()
    if now < _abort_until[0]:
        _last_action[0] = now
        raise Stopped(_stop_msg[0])
    if _mode[0] == "watch" and not guiding():  # guide mode never drives the mouse or keyboard
        _drive(now)
    if now < _drive_until[0] and _touched[0] > _since[0]:
        _since[0] = now  # one pause per touch
        _last_action[0] = now
        _stop(PAUSED, 3.0)
        try:
            from . import companion

            companion.set_state("paused", "You took over")
        except Exception:
            pass
        raise Stopped(PAUSED)
    _last_action[0] = now


STOPPED = "Stopped: the user pressed Esc twice or the shortcut. Don't continue; say you stopped."
PAUSED = ("Paused: the user took the mouse or keyboard while I was working in the app. Don't continue; say you "
          "paused because they took over, and ask if they want you to carry on.")
_stop_msg = [STOPPED]


def _stop(msg: str, seconds: float) -> None:
    _stop_msg[0] = msg
    _abort_until[0] = time.monotonic() + seconds


def stop_key(esc: bool) -> bool:
    """A stop key was pressed (Esc, or the shortcut). The shortcut stops a running UI action at once; Esc only
    when pressed twice within a second, so the user's own Esc in another app doesn't stop her."""
    now = time.monotonic()
    if esc:
        double = now - _esc_at[0] < 1.0
        _esc_at[0] = now
        if not double:
            return False
    return abort()


# -- background or watch ------------------------------------------------------------------------------------------
MODES = ("background", "watch", "guide")
_mode = ["background"]
MAGIC = 0x53414D41      # "SAMA" in kCGEventSourceUserData: Samantha's own events (the touch watch skips them)
_notes: list[str] = []
_touched = [0.0]        # when the user last used the mouse or keyboard (seen only while she drives them)
_since = [0.0]          # touches after this pause her
_drive_until = [0.0]    # she drives the real mouse/keyboard until then (watch mode, or a step that came forward)
_esc_at = [0.0]
_tap: list = []


def set_mode(m: str) -> str:
    m = {"show": "watch", "show me": "watch", "front": "watch", "visible": "watch", "bg": "background",
         "hidden": "background", "behind": "background", "guide me": "guide", "just show me": "guide",
         "point": "guide"}.get(str(m).lower().strip(), str(m).lower().strip())
    if m not in MODES:
        return f"Unknown mode {m!r}: background, watch or guide."
    _mode[0] = m
    if m == "watch":
        _start_touch_watch()
    return {"watch": "Watch mode: apps come to the front and a marker shows each click.",
            "guide": "Guide mode: I show where things are on screen and don't click or type anything.",
            }.get(m, "Background mode: I work in apps without bringing them forward or moving the mouse.")


GUIDE_REFUSED = ("Guide mode: I only show where things are; I don't click, type, press keys, use menus or scroll. "
                 "Point at it with ui_guide and tell the user what to do.")
_tl = threading.local()
REQUEST_GUIDE = [False]  # the request being answered is a guide request (set by the assistant per request)


class GuideOnly(RuntimeError):
    """An acting step in Guide mode."""

    def __init__(self, msg: str = GUIDE_REFUSED):
        super().__init__(msg)


def guiding() -> bool:
    """Guide mode is on (the menu), or this thread is doing a guide request's steps."""
    return _mode[0] == "guide" or bool(getattr(_tl, "guide", False))


class guide_request:
    """with guide_request(on): this thread's UI steps only show, for one request ("how do I...")."""

    def __init__(self, on: bool = True):
        self.on = bool(on)

    def __enter__(self):
        self.before = getattr(_tl, "guide", False)
        _tl.guide = self.before or self.on
        return self

    def __exit__(self, *exc):
        _tl.guide = self.before
        return False


def _no_acting() -> None:
    """Every step that sends input calls this first: in Guide mode it refuses (enforced here, not in a prompt)."""
    if guiding():
        raise GuideOnly()


def mode() -> str:
    return _mode[0]


def background() -> bool:
    return _mode[0] == "background"


def _note(msg: str) -> None:
    if msg not in _notes:
        _notes.append(msg)


def take_notes() -> str:
    """What the user should hear about the last action (an app that had to come forward), once."""
    out = " ".join(_notes)
    _notes.clear()
    return out


def _drive(now: float | None = None) -> None:
    """She is about to use the real mouse or keyboard: from now on the user's touch pauses her."""
    now = now or time.monotonic()
    if now >= _drive_until[0]:
        _since[0] = now  # a new stretch: touches from before don't count
    _drive_until[0] = now + 15.0
    _start_touch_watch()


def _tag(e):
    import Quartz as Q

    Q.CGEventSetIntegerValueField(e, Q.kCGEventSourceUserData, MAGIC)
    return e


def _start_touch_watch() -> None:
    """A listen-only event tap: the user's own clicks, keys, scrolls and mouse moves (not hers: tagged)."""
    if _tap:
        return
    _tap.append(None)

    def run():
        try:
            import Quartz as Q

            def cb(proxy, kind, e, refcon):
                if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                    if _tap and _tap[0] is not None:
                        Q.CGEventTapEnable(_tap[0], True)
                    return e
                now = time.monotonic()
                if now < _drive_until[0] and Q.CGEventGetIntegerValueField(e, Q.kCGEventSourceUserData) != MAGIC \
                        and now - _last_post[0] > 0.15:
                    _touched[0] = now
                return e

            kinds = (Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown, Q.kCGEventKeyDown,
                     Q.kCGEventScrollWheel, Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged)
            mask = 0
            for k in kinds:
                mask |= Q.CGEventMaskBit(k)
            tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
                                     mask, cb, None)
            if tap is None:
                print("[ui] touch watch: no event tap (Input Monitoring permission?)", flush=True)
                return
            _tap[0] = tap
            src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
            Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), src, Q.kCFRunLoopCommonModes)
            Q.CGEventTapEnable(tap, True)
            Q.CFRunLoopRun()
        except Exception as ex:  # noqa: BLE001
            print(f"[ui] touch watch failed: {ex!r}", flush=True)

    threading.Thread(target=run, daemon=True, name="ui-touch").start()


def frontmost():
    """The app really in front (the user's), whatever the mode."""
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app, str(app.localizedName())


def _set_target(name: str | None) -> None:
    if name:
        _last_app[0] = name


def _target_name() -> str | None:
    """In background mode "the app" is the one she's working in, not the one in front."""
    if background() and _last_app[0] and time.monotonic() - _last_action[0] < 300:
        return _last_app[0]
    return None


def _come_forward(app, why: str) -> None:
    """Background control didn't work for this step: bring the app forward and say so."""
    if app is None:
        return
    if background() and not app.isActive():
        _note(f"{app.localizedName()} had to come to the front ({why}): background control doesn't work there. "
              "Tell the user that out loud in a few words.")
    _bring(app)
    _drive()


def _show(app, el=None, pt=None) -> None:
    """Show where she acts: the companion flies there (any mode; in background mode it's the only sign, the mouse
    doesn't move). Watch mode also brings the app forward (and shows the ring when the companion is off)."""
    if pt is None and el is not None:
        try:
            pt = _center(el)
        except Exception:
            pt = None
    if pt is not None:
        _mark(*pt)
    if background():
        return
    _bring(app)
    if pt is not None and not _companion_on():
        from . import marker

        marker.show(*pt)


def _companion_on() -> bool:
    from . import companion

    return companion.ENABLED[0]


def _mark(x: float, y: float) -> None:
    """The companion goes to (x, y), where she is about to act."""
    try:
        from . import companion

        companion.work_at(float(x), float(y))
    except Exception:
        pass


# -- AX basics ------------------------------------------------------------------------------------------------
def _ax():
    import ApplicationServices as AS

    return AS


def _attr(el, name: str):
    AS = _ax()
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def _names(el) -> list[str]:
    err, names = _ax().AXUIElementCopyAttributeNames(el, None)
    return list(names or []) if err == 0 else []


def _actions(el) -> list[str]:
    err, acts = _ax().AXUIElementCopyActionNames(el, None)
    return list(acts or []) if err == 0 else []


def _s(v, limit: int = 80) -> str:
    if v is None:
        return ""
    s = str(v).replace("\n", " ").strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _label(el, role: str) -> str:
    for a in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        v = _s(_attr(el, a))
        if v:
            return v
    t = _attr(el, "AXTitleUIElement")
    if t is not None:
        v = _s(_attr(t, "AXValue")) or _s(_attr(t, "AXTitle"))
        if v:
            return v
    if role in ("AXRow", "AXCell", "AXOutlineRow", "AXButton", "AXLink"):  # label from the text inside
        for c in (_attr(el, "AXChildren") or [])[:6]:
            v = _s(_attr(c, "AXValue")) or _s(_attr(c, "AXTitle")) or _s(_attr(c, "AXDescription"))
            if v:
                return v
    return _s(_attr(el, "AXIdentifier"))


def running_app(name: str | None = None):
    """(NSRunningApplication, name) for `name` (case-insensitive, prefix ok) or the frontmost app."""
    from AppKit import NSWorkspace

    ws = NSWorkspace.sharedWorkspace()
    if not name:
        t = _target_name()
        if t:
            found = running_app(t)
            if found[0] is not None and not found[0].isTerminated():
                return found
    if not name:
        app = ws.frontmostApplication()
        return app, str(app.localizedName())
    n = name.lower().strip()
    apps = [a for a in ws.runningApplications() if a.localizedName()]
    for test in (lambda x: x == n, lambda x: x.startswith(n), lambda x: n in x):
        for a in apps:
            if test(str(a.localizedName()).lower()):
                return a, str(a.localizedName())
    # NSWorkspace's list only updates on the main run loop: an app started a moment ago may be missing from it in
    # a worker thread. Ask the system for the process instead.
    try:
        from AppKit import NSRunningApplication

        r = subprocess.run(["pgrep", "-x", name.strip()], capture_output=True, text=True, timeout=3)
        for pid in r.stdout.split():
            a = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
            if a is not None and a.localizedName():
                return a, str(a.localizedName())
    except Exception:
        pass
    return None, name


def _app_el(app):
    AS = _ax()
    el = AS.AXUIElementCreateApplication(app.processIdentifier())
    AS.AXUIElementSetMessagingTimeout(el, 2.0)
    # Electron apps (Slack, Teams, VS Code...) only build their tree when asked to.
    AS.AXUIElementSetAttributeValue(el, "AXManualAccessibility", True)
    return el


def _window(app_el):
    for a in ("AXFocusedWindow", "AXMainWindow"):
        w = _attr(app_el, a)
        if w is not None:
            return w
    ws = _attr(app_el, "AXWindows") or []
    return ws[0] if ws else None


def _activate(app) -> None:
    """Watch mode: bring the app to the front. Background: only remember it as the app being worked in."""
    if background():
        if app is not None:
            _set_target(str(app.localizedName()))
        return
    _bring(app)


def _bring(app) -> None:
    from AppKit import NSApplicationActivateIgnoringOtherApps

    if app is not None:
        _set_target(str(app.localizedName()))
    if app is not None and not app.isActive():
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        for _ in range(20):
            if app.isActive():
                break
            time.sleep(0.05)
        else:  # macOS may refuse an activation asked from behind: Launch Services always brings it forward
            bid = app.bundleIdentifier()
            if bid:
                subprocess.run(["open", "-b", str(bid)], capture_output=True, timeout=5)
                for _ in range(20):
                    if app.isActive():
                        break
                    time.sleep(0.05)
        time.sleep(0.15)


# -- look -------------------------------------------------------------------------------------------------------
_warmed: set = set()


def look(app_name: str | None = None, query: str = "", include_text: bool = True) -> str:
    """The front window of an app as a numbered list of controls (and some visible text for context)."""
    _check_abort()
    app, name = running_app(app_name)
    if app is None:
        return f"{app_name} isn't running. Open it first (ui_open)."
    pid = app.processIdentifier()
    from . import uiwatch

    uiwatch.track(pid)
    key = (pid, query.lower().strip(), include_text)
    ver = uiwatch.version(pid)
    hit = _cache.get(key)
    if hit and ver is not None and hit[0] == ver and time.monotonic() - hit[1] < CACHE_S:
        with _lock:  # nothing changed since that look: its ids and text still hold
            _items.clear()
            _items.update(hit[3])
            _last_app[0] = name
        return hit[2]
    if pid not in _warmed:
        # Chrome, Electron and other web views build their tree only after the first request (AXManualAccessibility
        # in _app_el): the first look would show only the toolbar. Ask, give it a moment, then look.
        _warmed.add(pid)
        _app_el(app)
        time.sleep(0.8)
    app_el = _app_el(app)
    win = _window(app_el)
    if win is None:
        return f"{name} has no open window."
    focused = _attr(app_el, "AXFocusedUIElement")
    q = query.lower().strip()
    lines: list[str] = []
    texts: list[str] = []
    unlabeled = [0]
    with _lock:
        _items.clear()
        _last_app[0] = name
        start = time.monotonic()
        stack = [win]
        # The part of the window you're working in first (e.g. the message being written, not the mailbox list),
        # then sheets and dialogs on top: they're what needs attention.
        near = None
        path: list = []
        if focused is not None and not q:
            el, up = focused, 0
            path.append(focused)
            while up < 2:
                par = _attr(el, "AXParent")
                if par is None or _s(_attr(par, "AXRole")) in ("AXWindow", "AXApplication"):
                    break
                el, up = par, up + 1
                path.append(el)
            if el != focused:
                near = el
                stack.append(near)
        for s in reversed(_attr(win, "AXSheets") or []):
            stack.append(s)
        seen: set = set()
        visited = 0
        while stack and visited < MAX_VISIT and len(_items) < MAX_ITEMS:
            if time.monotonic() - start > LOOK_TIMEOUT_S:
                lines.append("(stopped early: the window is very large; use query= to narrow it)")
                break
            el = stack.pop()
            if el in seen:
                continue
            seen.add(el)
            visited += 1
            role = _s(_attr(el, "AXRole"))
            if role in ("AXMenuBar",):
                continue
            sub = _s(_attr(el, "AXSubrole"))
            if sub == "AXSecureTextField":
                role = "AXSecureTextField"
            if role in INTERACTIVE or (sub == "AXSearchField"):
                label = _label(el, role)
                value = "" if role == "AXSecureTextField" else _s(field_text(el), 60)
                prev = _items[len(_items)] if _items else None
                if _attr(el, "AXHidden") is True or (_attr(el, "AXEnabled") is False and not label):
                    pass
                elif not label and not value and role in ("AXButton", "AXMenuButton") and \
                        not (focused is not None and el == focused):
                    unlabeled[0] += 1  # icon buttons with no name: counted, not listed
                elif not label and not value and role in ("AXRow", "AXCell", "AXOutlineRow"):
                    pass  # an empty row/cell: its button or text inside is listed instead
                elif prev is not None and label and prev.label == label and \
                        {prev.role, role} <= {"AXRow", "AXCell", "AXOutlineRow", "AXButton", "AXStaticText"}:
                    pass  # the same entry again (cell + its button)
                elif not q or q in label.lower() or q in value.lower():
                    i = len(_items) + 1
                    _items[i] = Item(i, el, role, label, value, name)
                    flag = " (focused)" if focused is not None and el == focused else ""
                    dis = " (disabled)" if _attr(el, "AXEnabled") is False else ""
                    val = f' = "{value}"' if value and role not in ("AXButton",) else ""
                    lines.append(f'{i} {SHORT_ROLE.get(role, role[2:].lower())} "{label}"{val}{flag}{dis}')
                if role in ("AXButton", "AXTextField", "AXSecureTextField", "AXCheckBox", "AXRadioButton",
                            "AXSlider", "AXLink", "AXPopUpButton", "AXComboBox"):
                    continue  # their children add nothing
            elif include_text and role in ("AXStaticText", "AXHeading") and len(texts) < 25:
                v = _s(_attr(el, "AXValue"), 100) or _s(_attr(el, "AXTitle"), 100)
                if v and (not q or q in v.lower()):
                    texts.append(v)
            kids = list(_attr(el, "AXChildren") or [])
            if near is not None and el == near:  # around the cursor: its own branch, then single controls, then big groups
                big = ("AXGroup", "AXScrollArea", "AXSplitGroup", "AXTable", "AXOutline", "AXList", "AXWebArea")
                kids.sort(key=lambda k: 0 if k in path else (2 if _s(_attr(k, "AXRole")) in big else 1))
            stack.extend(reversed(kids))
    title = _s(_attr(win, "AXTitle"))
    out = [f'{name} — window "{title}"' + (f' (matching "{query}")' if q else "")]
    others = [t for w in (_attr(app_el, "AXWindows") or []) if (t := _s(_attr(w, "AXTitle"), 60)) and w != win]
    if others:
        out.append("other windows: " + " | ".join(others[:5]) + " (ui_open with window= to switch)")
    out += lines or ["(no controls found: try ui_menu, keys, or a screenshot)"]
    if unlabeled[0]:
        out.append(f"(+{unlabeled[0]} unnamed icon buttons; use a screenshot + ui_click_xy if you need one)")
    if texts:
        out.append("visible text: " + " | ".join(dict.fromkeys(texts)))
    text = "\n".join(out)
    if ver is not None and uiwatch.version(pid) == ver:  # nothing moved while reading: safe to reuse
        _cache[key] = (ver, time.monotonic(), text, dict(_items))
    return text


CACHE_S = 8.0   # short: some web pages change text without telling anyone
_cache: dict = {}   # (pid, query, include_text) -> (watch version, when, text, items)


def prime(app_name: str | None = None) -> str:
    """Get an app ready before it's needed (the wake word): its tree built, watched, and read once into the cache.
    The ids a running task is using are left as they were (and nothing happens while UI work is going on)."""
    if time.monotonic() - _last_action[0] < 20:
        return ""
    with _lock:
        items, last, acted = dict(_items), _last_app[0], _last_action[0]
    try:
        return look(app_name)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"
    finally:
        with _lock:
            _items.clear()
            _items.update(items)
            _last_app[0] = last
            _last_action[0] = acted  # a look made ahead isn't UI work (Esc must not think something is running)


def _item(i) -> Item:
    try:
        it = _items[int(i)]
    except (KeyError, ValueError, TypeError):
        raise ValueError(f"No control {i} in the last ui_look. Look again first.")
    return it


def describe(i) -> str:
    try:
        it = _item(i)
    except ValueError:
        return f"control {i}"
    return f'the {SHORT_ROLE.get(it.role, "control")} "{it.label}" in {it.app}'


# -- risk (used by the Gate) -------------------------------------------------------------------------------------
def field_text(el) -> str:
    """A field's text as a person reads it. Address fields (Outlook, Mail) hold each recipient as an attachment
    character (U+FFFC) with the name in a child element: those are swapped for the names."""
    v = _s(_attr(el, "AXValue"), 10**6)
    if "\ufffc" in v:
        names = [_s(_attr(c, "AXValue")) or _s(_attr(c, "AXTitle")) or _s(_attr(c, "AXDescription"))
                 for c in (_attr(el, "AXChildren") or [])]
        names = [n for n in names if n and n != "\ufffc"]
        typed = v.replace("\ufffc", "").strip()
        v = ", ".join(names + ([typed] if typed else []))
        addrs = list(dict.fromkeys(a.lower() for a in EMAIL.findall(v)))
        if addrs:  # Outlook's chip reads "name 1, address": say each address once
            v = ", ".join(addrs)
    return v


def _text_fields(root, limit: int = 1500) -> list:
    out, stack, n = [], [root], 0
    while stack and n < limit:
        e = stack.pop(0)
        n += 1
        r = _s(_attr(e, "AXRole"))
        if r in TEXT_ROLES:
            out.append(e)
            continue
        if r in ("AXRow", "AXOutline", "AXTable", "AXList"):  # mailbox and message lists aren't the draft
            continue
        stack.extend(_attr(e, "AXChildren") or [])
    return out


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _ends(v: str, n: int = 400) -> str:
    """Long text for a read-back: its start and its end (where the tag and the sign-off are)."""
    v = re.sub(r"\s+", " ", v or "").strip()
    return v if len(v) <= n else v[: n - 120].rstrip() + " … " + v[-110:].lstrip()


def _fields_summary(app_name: str, near=None) -> str:
    """What's filled in right now (To, Subject, message...) for the read-back, read live from the screen.

    near: the Send button. The fields read are those of the smallest container around it that has filled-in
    fields (the compose form), so a mailbox list or a search box elsewhere in the window isn't read out."""
    fields, form = [], None
    e, levels = near, 0
    while e is not None and levels < 14:
        e = _attr(e, "AXParent")
        levels += 1
        if e is None or _s(_attr(e, "AXRole")) == "AXApplication":
            break
        found = [f for f in _text_fields(e) if field_text(f).strip()]
        # the whole form, not just the box the cursor is in: at least two filled fields (or a folded recipients
        # line like Gmail's), or the window
        if len(found) >= 2 or (found and EMAIL.search(_all_text(e, 800))) or _s(_attr(e, "AXRole")) == "AXWindow":
            fields = found
            form = e
            break
    pairs = []
    for f in fields:
        if not _is_secure(f):
            r = _s(_attr(f, "AXRole"))
            pairs.append((_label(f, r) or "text", _ends(field_text(f))))
    if not pairs:  # no live form around the button: what the last look saw, read again where possible
        for it in _items.values():
            if it.role in TEXT_ROLES and it.app == app_name and not _is_secure(it.el):
                pairs.append((it.label or "text", _s(field_text(it.el), 400) or it.value))
    if form is not None and not any(EMAIL.search(v or "") for _, v in pairs):
        # recipients shown as chips or a folded line (Gmail) aren't in any field's value: name them from the form
        addrs = list(dict.fromkeys(EMAIL.findall(_all_text(form, 1500))))
        if addrs:
            pairs.insert(0, ("To", ", ".join(addrs[:6])))
    parts, seen = [], set()
    for label, v in pairs:
        if v and v not in seen:
            seen.add(v)
            parts.append(f'{label}: "{v}"')
    def order(p: str) -> int:
        k = p.split(":")[0].lower()
        return 0 if k.startswith(("to", "til", "recipient", "mottaker", "message to")) else 1 \
            if k.startswith(("cc", "bcc", "kopi", "blindkopi")) else 2 if ("subject" in k or "emne" in k) else 3
    return "; ".join(sorted(parts, key=order)[:6])


def spoken_send(app: str, filled: str, verb: str = "Send") -> str:
    """'To Recipients: "a@b.no"; Subject: "ID"; text: "Hi..."' -> a question that sounds right read aloud."""
    f = dict(re.findall(r'([A-Za-z ]+?):\s*"([^"]*)"', filled or ""))
    to = next((v for k, v in f.items() if k.strip().lower().startswith(("to", "recipient"))), "")
    subj = next((v for k, v in f.items() if k.strip().lower().startswith("subject")), "")
    body = next((v for k, v in f.items() if k.strip().lower() in ("text", "message body", "body", "message")), "")
    if not (to or body):
        return f"Send this from {app}? {filled}."
    what = "email" if subj else "message"
    q = f"{verb.strip().capitalize()} the {what}" + (f" to {to}" if to else "") + "?"
    if subj:
        q += f' Subject: "{subj}".'
    if body:
        from .language import spoken

        q += f" It's {spoken(body)}"
    return q


def risk(tool: str, inp: dict) -> str | None:
    """The yes/no question for a UI step that sends, deletes, pays or submits; None if it's an ordinary step."""
    inp = inp or {}
    if tool == "ui_click":
        try:
            it = _item(inp.get("id"))
        except ValueError:
            return None
        if RISKY_LABEL.search(it.label or ""):
            filled = _fields_summary(it.app, it.el)
            if re.fullmatch(r"(?i)\s*(send|post)\s*", it.label or "") and filled:
                return spoken_send(it.app, filled, it.label)
            return f'Press "{it.label}" in {it.app}' + (f" ({filled})" if filled else "") + "?"
        return None
    if tool == "ui_click_xy":
        label = label_at(inp.get("x"), inp.get("y"))
        if label and RISKY_LABEL.search(label):
            return f'Click "{label}" in {_last_app[0] or "the app"}?'
        return None
    if tool == "ui_draw":  # a stroke pressed down on a Send/Delete button is a click on it
        try:
            starts = [s[0] for s in draw_points(inp.get("strokes"), _draw_rect(inp.get("id"), inp.get("rect")))]
        except Exception:
            return None
        for x, y in starts[:MAX_STROKES]:
            label = label_at(x, y)
            if label and RISKY_LABEL.search(label):
                return f'Draw starting on "{label}" in {inp.get("app") or _last_app[0] or "the app"}?'
        return None
    if tool == "ui_menu":
        path = str(inp.get("path", ""))
        last = path.split(">")[-1]
        if RISKY_LABEL.search(last):
            return f'Choose "{path.strip()}" in {inp.get("app") or _last_app[0] or "the app"}?'
        return None
    if tool == "ui_key":
        combo = _norm_combo(str(inp.get("keys", "")))
        app = inp.get("app") or _front_name()
        if RISKY_KEYS.match(combo) or (combo in ("return", "enter") and app in CHAT_APPS):
            filled = _fields_summary(app, _focused_el(app))
            if filled and (combo in ("return", "enter") or "return" in combo or "enter" in combo):
                return spoken_send(app, filled)
            return f"Press {combo} in {app}, which sends or deletes" + (f" ({filled})" if filled else "") + "?"
        return None
    return None


def risk_target(tool: str, inp: dict):
    """((x, y, w, h) on screen, label) of what a risky step would press, for the confirmation pill; (None, "")
    when there's no one place (a menu item, a key with no field focused)."""
    inp = inp or {}
    try:
        if tool == "ui_click":
            it = _item(inp.get("id"))
            return _rect(it.el), it.label or ""
        if tool == "ui_click_xy":
            x, y = float(inp.get("x")), float(inp.get("y"))
            return (x, y, 0.0, 0.0), label_at(x, y)
        if tool == "ui_draw":
            pts = draw_points(inp.get("strokes"), _draw_rect(inp.get("id"), inp.get("rect")))
            if pts:
                x, y = pts[0][0]
                return (x, y, 0.0, 0.0), label_at(x, y)
        if tool == "ui_key":
            el = _focused_el(inp.get("app") or _front_name())
            return (_rect(el) if el is not None else None), ""
    except Exception:
        pass
    return None, ""


def _focused_el(app_name: str):
    try:
        app, _ = running_app(app_name)
        return _attr(_app_el(app), "AXFocusedUIElement")
    except Exception:
        return None


def _front_name() -> str:
    try:
        return running_app(None)[1]
    except Exception:
        return ""


# -- actions -----------------------------------------------------------------------------------------------------
def _center(el) -> tuple[float, float] | None:
    AS = _ax()
    pos, size = _attr(el, "AXPosition"), _attr(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
    ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    if not (ok1 and ok2):
        return None
    return p.x + s.width / 2, p.y + s.height / 2


def _mouse_click(x: float, y: float, double: bool = False) -> None:
    _no_acting()
    import Quartz as Q

    _drive()
    pt = Q.CGPointMake(x, y)
    for n in (1, 2) if double else (1,):
        for kind in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
            e = Q.CGEventCreateMouseEvent(None, kind, pt, Q.kCGMouseButtonLeft)
            Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventClickState, n)
            _last_post[0] = time.monotonic()
            Q.CGEventPost(Q.kCGHIDEventTap, _tag(e))
            time.sleep(0.02)


def click(i, double: bool = False) -> str:
    _no_acting()
    _check_abort()
    it = _item(i)
    app, _ = running_app(it.app)
    acts = _actions(it.el)
    _set_target(it.app)
    if not double:
        for a in ("AXPress", "AXConfirm", "AXPick", "AXOpen"):
            if a in acts:
                _show(app, it.el)
                if _ax().AXUIElementPerformAction(it.el, a) == 0:
                    return f"Pressed {describe(i)}."
    c = _center(it.el)
    if c is None:
        return f"Couldn't press {describe(i)} (no position). Try a menu, keys or ui_click_xy."
    _come_forward(app, "that control only takes a real click") if background() else _show(app, pt=c)
    _mouse_click(*c, double=double)
    return f"Clicked {describe(i)} at {int(c[0])},{int(c[1])}."


def click_xy(x, y, double: bool = False) -> str:
    _no_acting()
    _check_abort()
    _mark(float(x), float(y))
    if not background() and not _companion_on():
        from . import marker

        marker.show(float(x), float(y))
    _mouse_click(float(x), float(y), double)
    label = label_at(x, y)
    return f"Clicked at {int(float(x))},{int(float(y))}" + (f' ("{label}").' if label else ".")


# -- drawing with the mouse (a signature, a sketch) ---------------------------------------------------------------
DRAW_STEP = 2.0          # points between mouse events along a stroke
DRAW_DELAY = 0.006       # seconds between them: smooth like a hand, ~330 points a second
MAX_STROKES = 200
MAX_EVENTS = 20000


def _rect(el) -> tuple[float, float, float, float] | None:
    AS = _ax()
    pos, size = _attr(el, "AXPosition"), _attr(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
    ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else None


def draw_points(strokes, rect=None) -> list[list[tuple[float, float]]]:
    """The strokes as screen points. With rect (x, y, w, h) each [x, y] is a fraction 0-1 of that rect (0,0 top
    left), else screen points. Strokes may come as JSON text."""
    if isinstance(strokes, str):
        import json

        strokes = json.loads(strokes)
    out = []
    for s in strokes or []:
        pts = []
        for p in s or []:
            x, y = float(p[0]), float(p[1])
            if rect is not None:
                x, y = rect[0] + x * rect[2], rect[1] + y * rect[3]
            pts.append((x, y))
        if pts:
            out.append(pts)
    return out


def smooth(pts: list[tuple[float, float]], step: float = DRAW_STEP) -> list[tuple[float, float]]:
    """A Catmull-Rom curve through the points, sampled every ~step points: a hand's stroke, not a polyline."""
    if len(pts) < 2:
        return list(pts)
    ext = [pts[0], *pts, pts[-1]]
    out = [pts[0]]
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        n = max(1, int(math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / step))
        for k in range(1, n + 1):
            t = k / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                                    + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3) for j in (0, 1)))
    return out


def _draw_rect(i=None, rect=None):
    if i is not None:
        r = _rect(_item(i).el)
        if r is None:
            raise ValueError(f"{describe(i)} has no position")
        return r
    if rect:
        r = tuple(float(v) for v in rect)
        if len(r) != 4:
            raise ValueError("rect is [x, y, width, height]")
        return r
    return None


def _owner_at(x: float, y: float) -> tuple[int | None, str]:
    """(pid, app name) of the window at screen point x,y; (None, "") if nothing can be read there."""
    try:
        AS = _ax()
        err, el = AS.AXUIElementCopyElementAtPosition(AS.AXUIElementCreateSystemWide(), float(x), float(y), None)
        if err != 0 or el is None:
            return None, ""
        err, pid = AS.AXUIElementGetPid(el, None)
        if err != 0:
            return None, ""
        from AppKit import NSRunningApplication

        a = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return int(pid), str(a.localizedName()) if a is not None else ""
    except Exception:
        return None, ""


def _covered(app, paths) -> str:
    """Where a stroke would land on another app's window (moved or covered): its name, else ""."""
    if app is None:
        return ""
    pid = app.processIdentifier()
    for path in paths:
        for x, y in (path[0], path[len(path) // 2], path[-1]):
            owner, name = _owner_at(x, y)
            if owner is not None and owner != pid:
                return name or "another app"
    return ""


def _post_mouse(Q, kind, x: float, y: float) -> None:
    _no_acting()
    e = Q.CGEventCreateMouseEvent(None, kind, Q.CGPointMake(x, y), Q.kCGMouseButtonLeft)
    if kind in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGEventLeftMouseDragged):
        Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventClickState, 1)
    # Not _last_post: a stroke posts every few ms, and abort() ignores Esc within 0.5 s of her last post (her own
    # key), so the user's Esc could never stop a drawing. The touch watch knows these events by their tag.
    Q.CGEventPost(Q.kCGHIDEventTap, _tag(e))


def draw(app_name: str | None, strokes, i=None, rect=None, speed: float = 1.0) -> str:
    """Draw with the mouse: for each stroke press at its first point, drag smoothly through the rest, release.
    Points are screen points, or fractions 0-1 of control id i (from ui_look) or of rect [x, y, w, h]. Needs the
    real mouse, so in background mode the app comes forward. Esc / the user's touch stops it (the button is
    released first)."""
    _no_acting()
    import Quartz as Q

    _check_abort()
    r = _draw_rect(i, rect)
    paths = [smooth(s) for s in draw_points(strokes, r)]
    if not paths:
        return "Error: no strokes to draw (strokes: [[[x, y], [x, y], ...], ...])."
    if len(paths) > MAX_STROKES or sum(map(len, paths)) > MAX_EVENTS:
        return f"Error: too much to draw at once (max {MAX_STROKES} strokes, {MAX_EVENTS} points): split it."
    name = (_item(i).app if i is not None else None) or app_name or _target_name()
    app, real = running_app(name)
    if app is not None:
        _set_target(real)
        if background():
            _come_forward(app, "drawing needs the real mouse")
        else:
            _show(app, pt=paths[0][0])
        other = _covered(app, paths)
        if other:
            return (f"Couldn't draw: {other} is on top where the strokes would go, not {real} (the window moved, "
                    "closed or is covered). Look or take a screenshot again for the drawing area's position.")
    _drive()
    delay = DRAW_DELAY / max(0.2, min(float(speed or 1.0), 5.0))
    drawn = 0
    for path in paths:
        _check_abort()
        x, y = path[0]
        _post_mouse(Q, Q.kCGEventMouseMoved, x, y)
        time.sleep(0.03)
        _post_mouse(Q, Q.kCGEventLeftMouseDown, x, y)
        try:
            time.sleep(0.03)
            for n, (x, y) in enumerate(path[1:], 1):
                if n % 25 == 0:
                    _check_abort()
                _post_mouse(Q, Q.kCGEventLeftMouseDragged, x, y)
                time.sleep(delay)
        finally:
            _post_mouse(Q, Q.kCGEventLeftMouseUp, x, y)  # never leave the button held down
        drawn += 1
        time.sleep(0.05)
    where = f" in {real}" if app is not None else ""
    return f"Drew {drawn} stroke{'s' if drawn != 1 else ''}{where} ({sum(map(len, paths))} mouse points). " \
           "Check it with a screenshot."


def label_at(x, y) -> str:
    try:
        AS = _ax()
        err, el = AS.AXUIElementCopyElementAtPosition(AS.AXUIElementCreateSystemWide(), float(x), float(y), None)
        if err != 0 or el is None:
            return ""
        return _label(el, _s(_attr(el, "AXRole")))
    except Exception:
        return ""


def _is_secure(el) -> bool:
    return _s(_attr(el, "AXRole")) == "AXSecureTextField" or _s(_attr(el, "AXSubrole")) == "AXSecureTextField"


def focus(i) -> str:
    _no_acting()
    it = _item(i)
    app, _ = running_app(it.app)
    _activate(app)
    _show(app, it.el)
    if _ax().AXUIElementSetAttributeValue(it.el, "AXFocused", True) != 0:
        c = _center(it.el)
        if c:
            if background():
                _come_forward(app, "its field only takes the cursor from a click")
            _mouse_click(*c)
    time.sleep(0.1)
    return f"Focused {describe(i)}."


FIELD_WORDS = {  # what a field is called in English and Norwegian apps
    "to": ["to", "til", "recipients", "recipient", "mottakere", "mottaker", "to recipients", "til-mottakere"],
    "cc": ["cc", "kopi"], "bcc": ["bcc", "blindkopi"],
    "subject": ["subject", "emne", "tittel", "title"],
    "body": ["message body", "meldingstekst", "body", "message", "melding", "brødtekst", "editor", "compose"],
}
ADDRESS_FIELDS = ("to", "cc", "bcc")
FILLABLE = TEXT_ROLES | {"AXWebArea"}


def _norm(t: str) -> str:
    t = t.replace("\ufffc", " ").translate(str.maketrans("’‘“”", "''\"\""))  # apps curl quotes as you type
    return re.sub(r"\s+", " ", t).strip().lower()


def _all_text(el, limit: int = 300) -> str:
    """Every value, title and description under el (a recipient chip's address lives in a child)."""
    out, stack, n = [], [el], 0
    while stack and n < limit:
        e = stack.pop()
        n += 1
        for a in ("AXValue", "AXTitle", "AXDescription"):
            v = _s(_attr(e, a), 500)
            if v:
                out.append(v)
        stack.extend(_attr(e, "AXChildren") or [])
    return " ".join(out)


def _fields_in(win, limit: int = 4000) -> list:
    out, stack, n = [], [win], 0
    while stack and n < limit:
        e = stack.pop()
        n += 1
        r = _s(_attr(e, "AXRole"))
        editable = r in TEXT_ROLES or (r in ("AXGroup", "AXWebArea") and _attr(e, "AXEditableAncestor") == e)
        if editable and not _is_secure(e) and _attr(e, "AXHidden") is not True:
            out.append((e, r))
        if r in ("AXTextField", "AXSearchField"):
            continue
        stack.extend(reversed(_attr(e, "AXChildren") or []))
    return out


def find_field(app_name: str | None, field: str):
    """The text field in the front window whose name best matches field ("To", "Subject", "Message body", or an
    exact label). Returns (element, label, kind) or (None, "", "")."""
    app, _ = running_app(app_name)
    win = _window(_app_el(app)) if app else None
    if win is None:
        return None, "", ""
    want = _norm(field)
    kind = next((k for k, words in FIELD_WORDS.items() if want in words or want == k), "")
    words = FIELD_WORDS.get(kind, []) + [want]
    best, best_score = None, 0
    for e, r in _fields_in(win):
        label = _norm(_label(e, r) or _s(_attr(e, "AXPlaceholderValue")))
        if not label:
            continue
        score = 0
        for w in words:
            if label == w:
                score = max(score, 3)
            elif label.startswith(w) or re.search(rf"\b{re.escape(w)}\b", label):
                score = max(score, 2)
        if kind == "body" and r == "AXTextArea":
            score += 0.5
        if score > best_score:
            best, best_score = (e, _label(e, r), kind or ("to" if "recipient" in label else "")), score
    if best is None and kind == "body":
        # an unnamed message body (Outlook's editor): the biggest text area in the window
        size = 0
        for e, r in _fields_in(win):
            if r in ("AXTextArea", "AXGroup", "AXWebArea"):
                sz = _attr(e, "AXSize")
                try:
                    ok, v = _ax().AXValueGetValue(sz, _ax().kAXValueCGSizeType, None)
                    area = v.width * v.height if ok else 0
                except Exception:
                    area = 0
                if area > size:
                    best, size = (e, _label(e, r) or "message body", "body"), area
    return best if best else (None, "", "")


def _focus_el(el) -> bool:
    """Put the cursor in el and check it's really there (a click if setting focus didn't take)."""
    AS = _ax()

    def there() -> bool:
        e = _attr(_app_of(el), "AXFocusedUIElement")
        for _ in range(6):  # the cursor may sit in a child of the field (a contenteditable's paragraph)
            if e is None:
                return False
            if e == el:
                return True
            e = _attr(e, "AXParent")
        return False

    AS.AXUIElementSetAttributeValue(el, "AXFocused", True)
    time.sleep(0.15)
    if there():
        return True
    c = _center(el)
    if c:
        if background():
            try:
                from AppKit import NSRunningApplication

                _come_forward(NSRunningApplication.runningApplicationWithProcessIdentifier_(_ax().AXUIElementGetPid(
                    el, None)[1]), "its field only takes the cursor from a click")
            except Exception:
                pass
        _mouse_click(*c)
        time.sleep(0.25)
    return there()


def _app_of(el):
    AS = _ax()
    err, pid = AS.AXUIElementGetPid(el, None)
    return AS.AXUIElementCreateApplication(pid) if err == 0 else None


def fill(app_name: str | None, field: str, text: str) -> str:
    """Fill the field called `field` (To, Subject, Message body, or its label) with text: find it by name, put the
    cursor in it and check that, type, then read it back. Addresses become recipient chips one by one."""
    _no_acting()
    _check_abort()
    app, real = running_app(app_name)
    if app is None:
        return f"{app_name} isn't running."
    _activate(app)
    el, label, kind = find_field(real, field)
    if el is None:
        return f'No field called "{field}" in {real}\'s front window. ui_look to see the fields.'
    if _is_secure(el):
        return "That's a password field: I never type into those."
    _show(app, el)
    if not _focus_el(el):
        return f'Couldn\'t put the cursor in "{label}". Click it with ui_click, then ui_type.'
    if kind in ADDRESS_FIELDS:
        # The chips may live next to the box, and Gmail folds them into one line when the cursor leaves: the
        # check is on the whole form (the smallest container holding this field and another one).
        form, e = el, el
        for _ in range(8):
            e = _attr(e, "AXParent")
            if e is None or _s(_attr(e, "AXRole")) in ("AXWindow", "AXWebArea"):
                break
            form = e
            if len(_fields_in(e, 600)) >= 2:
                break
        missing = []
        for addr in [a.strip() for a in re.split(r"[,;]", text) if a.strip()]:
            type_text(addr)
            time.sleep(0.3)
            type_keys("return")  # turns the address into a chip (Tab would jump to another field)
            time.sleep(0.5)
            if addr.lower() not in _all_text(form, 1500).lower():
                missing.append(addr)
        got = _s(field_text(el), 200) or _all_text(form, 400)[:200]
        if missing:
            return f'"{label}" doesn\'t show {", ".join(missing)} (it has: "{got}"). Check with ui_look.'
        return f'Filled "{label}" with {text} (checked: each address is a recipient).'
    lab = _norm(label)
    if kind == "body" or re.match(r"(message|melding|reply|svar|write a message|skriv en melding)\b", lab):
        from . import signoff  # messages end with the user's tag

        email = kind == "body" and real not in CHAT_APPS and not re.match(r"(message|melding)\b", lab)
        text = signoff.add(text, email=email)
    want = _norm(text)
    for attempt in (1, 2):
        before = _norm(field_text(el))
        if kind == "body" and attempt == 1 and before and want not in before:
            type_keys("cmd+up")  # a body with only a signature: write above it, keep the signature
            type_text(text + "\n\n")
        elif kind == "body" and want and want in before:
            return f'"{label}" already reads "{_s(text, 80)}".'
        else:
            type_keys("cmd+a")
            if text:
                type_text(text)
            else:
                type_keys("delete")
        time.sleep(0.25)
        got = _norm(field_text(el) or _all_text(el, 200))
        if (want in got) if want else not got:
            return f'Filled "{label}" (checked: it reads "{_s(text, 80)}").'
        if attempt == 1 and not _focus_el(el):
            break
    return f'"{label}" reads "{_s(field_text(el) or _all_text(el, 200), 120)}" instead of what I typed. Look and fix it.'


def set_value(i, text: str) -> str:
    """Put text into a field (replacing what's there) by typing it, like a person would.

    Typing goes through the app's own input handling, so the app saves it. Setting AXValue directly can change
    what's shown without the app noticing (Outlook then saved a draft with "No subject"): that's only the fallback.
    """
    _no_acting()
    _check_abort()
    it = _item(i)
    if _is_secure(it.el):
        return "That's a password field: I never type into those. Ask the user to fill it in."
    want = text.replace("\n", " ").strip()
    focus(i)
    type_keys("cmd+a")
    if text:
        type_text(text)
    else:
        type_keys("delete")
    time.sleep(0.1)
    now = _s(_attr(it.el, "AXValue"), 10**6).replace("\n", " ").strip()
    if it.role in TEXT_ROLES and want and want not in now:
        if _ax().AXUIElementSetAttributeValue(it.el, "AXValue", text) == 0:
            it.value = _s(text, 60)
            return f"Filled {describe(i)} (set directly: check it stuck)."
    it.value = _s(text, 60)
    return f"Filled {describe(i)}."


def _focused_secure() -> bool:
    try:
        app, _ = running_app(None)  # in background mode: the app she's working in
        f = _attr(_app_el(app), "AXFocusedUIElement")
        return f is not None and _is_secure(f)
    except Exception:
        return False


def _wait_for_text_focus(timeout: float = 2.0) -> bool:
    """Right after Cmd+N or a click the new field may not have the cursor yet: typing then would go nowhere."""
    end = time.monotonic() + timeout
    last, stable = None, 0
    while time.monotonic() < end:
        try:
            app, _ = running_app(None)
            f = _attr(_app_el(app), "AXFocusedUIElement")
            ok = f is not None and (_s(_attr(f, "AXRole")) in TEXT_ROLES | {"AXSecureTextField", "AXWebArea"}
                                    or _attr(f, "AXSelectedTextRange") is not None)
            stable = stable + 1 if ok and f == last else 0
            last = f
            if stable >= 3:  # the same field has had the cursor for ~0.3 s: the window is ready for keys
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def type_text(text: str, app_name: str | None = None) -> str:
    """Type at the cursor of the frontmost (or given) app. New lines are Shift+Return, so chat apps don't send."""
    _no_acting()
    import Quartz as Q

    _check_abort()
    if app_name:
        app, _ = running_app(app_name)
        _activate(app)
    _wait_for_text_focus()
    if _focused_secure():
        return "The cursor is in a password field: I never type into those."
    if background():
        res = _type_background(str(text))
        if res:
            return res
    lines = str(text).split("\n")
    for n, line in enumerate(lines):
        for k in range(0, len(line), 16):
            _check_abort()
            chunk = line[k:k + 16]
            _last_post[0] = time.monotonic()
            for down in (True, False):
                e = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventSetFlags(e, 0)  # no leftover Cmd from a shortcut just before (Cmd+A would select all)
                Q.CGEventKeyboardSetUnicodeString(e, len(chunk), chunk)
                Q.CGEventPost(Q.kCGHIDEventTap, _tag(e))
            time.sleep(0.012)
        if n < len(lines) - 1:
            _press(["shift"], "return")
    where = ""
    try:
        f = _focused_el(app_name) if app_name else _attr(_app_el(running_app(None)[0]), "AXFocusedUIElement")
        if f is not None:
            r = _s(_attr(f, "AXRole"))
            where = f' into the {SHORT_ROLE.get(r, "control")} "{_label(f, r)}"'
    except Exception:
        pass
    return f"Typed {len(text)} characters{where}."


def _where(f) -> str:
    try:
        r = _s(_attr(f, "AXRole"))
        return f' into the {SHORT_ROLE.get(r, "control")} "{_label(f, r)}"'
    except Exception:
        return ""


def _readback(f) -> str:
    return _norm(field_text(f) or _all_text(f, 400))


def _type_background(text: str) -> str:
    """Type into the app she's working in without bringing it forward: insert the text through Accessibility (the
    app's own text input), else send the keys to that app alone. Each way is checked by reading the field back.
    "" means neither worked: the caller brings the app forward and types for real (and says so)."""
    _no_acting()
    import Quartz as Q

    app, name = running_app(None)
    if app is None:
        return ""
    f = _attr(_app_el(app), "AXFocusedUIElement")
    if f is None:
        _come_forward(app, "no field had the cursor")
        return ""
    if _is_secure(f):
        return "The cursor is in a password field: I never type into those."
    want = _norm(text)[-40:]
    before = _readback(f)
    # Chat apps: a new line must be Shift+Return (a plain one could send), so text goes in line by line.
    parts = text.split("\n") if name in CHAT_APPS else [text]
    ok = True
    for n, part in enumerate(parts):
        _check_abort()
        if part and _ax().AXUIElementSetAttributeValue(f, "AXSelectedText", part) != 0:
            ok = False
            break
        if n < len(parts) - 1:
            _press(["shift"], "return")
    time.sleep(0.05)
    got = _readback(f)
    if ok and got != before and (not want or want in got):
        return f"Typed {len(text)} characters{_where(f)} (in the background)."
    if got == before:  # nothing went in: try the keys, sent to that app only
        pid = app.processIdentifier()
        lines = text.split("\n")
        for n, line in enumerate(lines):
            for k in range(0, len(line), 16):
                _check_abort()
                chunk = line[k:k + 16]
                for down in (True, False):
                    e = Q.CGEventCreateKeyboardEvent(None, 0, down)
                    Q.CGEventSetFlags(e, 0)
                    Q.CGEventKeyboardSetUnicodeString(e, len(chunk), chunk)
                    Q.CGEventPostToPid(pid, _tag(e))
                time.sleep(0.012)
            if n < len(lines) - 1:
                _press(["shift"], "return")
        time.sleep(0.15)
        got = _readback(f)
        if got != before and (not want or want in got):
            return f"Typed {len(text)} characters{_where(f)} (in the background)."
        if got == before:
            _come_forward(app, "it doesn't take typing from behind")
            return ""
    return (f'Typed into {name} in the background, but the field now reads "{_s(field_text(f) or _all_text(f, 200), 120)}". '
            "Check it and fix it.")


KEYCODES = {
    "return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "left": 123, "right": 124,
    "down": 125, "up": 126, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
}
_MODS = {"cmd": "cmd", "command": "cmd", "⌘": "cmd", "shift": "shift", "option": "option", "alt": "option",
         "opt": "option", "ctrl": "ctrl", "control": "ctrl", "fn": "fn"}


def _norm_combo(keys: str) -> str:
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", keys.strip()) if p.strip()]
    mods = sorted({_MODS[p] for p in parts if p in _MODS}, key=["cmd", "shift", "option", "ctrl", "fn"].index)
    rest = [p for p in parts if p not in _MODS]
    return "+".join(mods + rest)


def _press(mods: list[str], key: str) -> None:
    _no_acting()
    import Quartz as Q

    flags = 0
    for m in mods:
        flags |= {"cmd": Q.kCGEventFlagMaskCommand, "shift": Q.kCGEventFlagMaskShift,
                  "option": Q.kCGEventFlagMaskAlternate, "ctrl": Q.kCGEventFlagMaskControl,
                  "fn": Q.kCGEventFlagMaskSecondaryFn}[m]
    code = KEYCODES.get(key)
    _last_post[0] = time.monotonic()
    if code is None:
        raise ValueError(f"Unknown key {key!r}")
    pid = None
    if background():
        app, _ = running_app(None)
        if app is not None and not app.isActive():
            if "cmd" in mods and _shortcut_background(app, mods, key):
                return
            if "cmd" in mods:  # a shortcut that isn't in the menus only works in front
                _come_forward(app, f"{'+'.join(mods + [key])} only works with the app in front")
            else:
                pid = app.processIdentifier()
    if pid is None:
        _drive()  # real keys: the user's touch pauses her
    for down in (True, False):
        e = _tag(Q.CGEventCreateKeyboardEvent(None, code, down))
        Q.CGEventSetFlags(e, flags)
        if pid is not None:
            Q.CGEventPostToPid(pid, e)
        else:
            Q.CGEventPost(Q.kCGHIDEventTap, e)
        time.sleep(0.015)


def _shortcut_background(app, mods: list[str], key: str) -> bool:
    """Cmd shortcuts reach an app behind others only through its menus: press the menu item with that key
    equivalent. A few text-editing ones are done on the field itself. False: couldn't."""
    AS = _ax()
    want = 0 | (1 if "shift" in mods else 0) | (2 if "option" in mods else 0) | (4 if "ctrl" in mods else 0)
    ch = {"return": "\r", "enter": "\x03", "delete": "\x08", "escape": "\x1b", "tab": "\t"}.get(key, key).upper()
    ae = _app_el(app)
    bar = _attr(ae, "AXMenuBar")
    stack = list(_attr(bar, "AXChildren") or []) if bar is not None else []
    seen = 0
    while stack and seen < 3000:
        el = stack.pop()
        seen += 1
        c = _attr(el, "AXMenuItemCmdChar")
        if c and str(c).upper() == ch and int(_attr(el, "AXMenuItemCmdModifiers") or 0) == want:
            if _attr(el, "AXEnabled") is False:
                continue
            return AS.AXUIElementPerformAction(el, "AXPress") == 0
        stack.extend(_attr(el, "AXChildren") or [])
    f = _attr(ae, "AXFocusedUIElement")  # text editing keys that aren't menu items
    if f is not None and mods == ["cmd"] and key in ("a", "up", "down", "home", "end"):
        n = len(_s(_attr(f, "AXValue"), 10**7))
        rng = {"a": (0, n), "up": (0, 0), "home": (0, 0)}.get(key, (n, 0))
        val = AS.AXValueCreate(AS.kAXValueCFRangeType, rng)
        return AS.AXUIElementSetAttributeValue(f, "AXSelectedTextRange", val) == 0
    return False


def type_keys(keys: str, app_name: str | None = None) -> str:
    """Press a key combination: "cmd+n", "tab", "escape", "shift+cmd+4"."""
    _no_acting()
    _check_abort()
    if app_name:
        app, _ = running_app(app_name)
        _activate(app)
    combo = _norm_combo(keys)
    parts = combo.split("+")
    mods = [p for p in parts if p in ("cmd", "shift", "option", "ctrl", "fn")]
    key = next((p for p in parts if p not in mods), "")
    before = _focus_signature()
    _press(mods, key)
    if mods:  # Cmd+N, Cmd+T...: wait for a new window or field to take the focus before anything is typed
        end = time.monotonic() + 1.5
        while time.monotonic() < end and _focus_signature() == before:
            time.sleep(0.05)
        time.sleep(0.25)
    else:
        time.sleep(0.1)
    return f"Pressed {combo}."


def _focus_signature():
    try:
        app, _ = running_app(None)
        ae = _app_el(app)
        return (app.processIdentifier(), _attr(ae, "AXFocusedWindow"), _attr(ae, "AXFocusedUIElement"))
    except Exception:
        return None


def menu(path: str, app_name: str | None = None) -> str:
    """Choose a menu item: "File > New Message" (each level matched by its start, case-insensitive)."""
    _no_acting()
    _check_abort()
    app, name = running_app(app_name)
    if app is None:
        return f"{app_name} isn't running."
    _activate(app)
    bar = _attr(_app_el(app), "AXMenuBar")
    if bar is None:
        return f"{name} has no menu bar."
    steps = [p.strip().lower() for p in path.split(">") if p.strip()]
    level = list(_attr(bar, "AXChildren") or [])
    chosen = []
    for depth, step in enumerate(steps):
        match = None
        for el in level:
            t = _s(_attr(el, "AXTitle")).lower()
            if t and (t == step or t.startswith(step)):
                match = el
                break
        if match is None:
            avail = [_s(_attr(e, "AXTitle")) for e in level if _s(_attr(e, "AXTitle"))]
            if depth and not background():
                _press([], "escape")
            return f'No menu item "{step}" after {" > ".join(chosen) or name}. There is: {", ".join(avail[:40])}'
        chosen.append(_s(_attr(match, "AXTitle")))
        if depth == len(steps) - 1:
            behind = background() and not app.isActive()
            if _attr(match, "AXEnabled") is False and behind:
                # Many items (Format > Bold...) are only enabled for the window that has the keyboard.
                _come_forward(app, f"{' > '.join(chosen)} only works with the app in front")
                behind = False
                time.sleep(0.3)
            if _attr(match, "AXEnabled") is False:
                if depth and not background():
                    _press([], "escape")
                return f'"{" > ".join(chosen)}" is greyed out right now.'
            _ax().AXUIElementPerformAction(match, "AXPress")
            return f'Chose {" > ".join(chosen)} in {name}' + (" (in the background)." if behind else ".")
        if not background():
            _ax().AXUIElementPerformAction(match, "AXPress")
            time.sleep(0.15)
        sub = (_attr(match, "AXChildren") or [])
        level = list(_attr(sub[0], "AXChildren") or []) if sub else []
    return "Nothing chosen."


def scroll(direction: str = "down", amount: int = 5, i=None, app_name: str | None = None) -> str:
    """Scroll the front window of the app being worked in (or app_name), or over control i."""
    _no_acting()
    import Quartz as Q

    _check_abort()
    dy = {"up": amount, "down": -amount}.get(direction, 0)
    dx = {"left": amount, "right": -amount}.get(direction, 0)
    c = _center(_item(i).el) if i is not None else None
    e = _tag(Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 2, dy, dx))
    if background():
        app, _ = running_app(_item(i).app if i is not None else app_name)
        if app is not None:
            if c is None:
                w = _window(_app_el(app))
                c = _center(w) if w is not None else None
            if c is not None:
                _mark(*c)
                Q.CGEventSetLocation(e, Q.CGPointMake(*c))  # over that spot, without moving the mouse
            Q.CGEventPostToPid(app.processIdentifier(), e)
            return f"Scrolled {direction} (in the background)."
    _drive()
    if c:
        m = Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, Q.CGPointMake(*c), 0)
        Q.CGEventPost(Q.kCGHIDEventTap, _tag(m))
    Q.CGEventPost(Q.kCGHIDEventTap, e)
    return f"Scrolled {direction}."


BROWSERS = {"Google Chrome", "Safari", "Arc", "Microsoft Edge", "Brave Browser"}


def _browser_tab(app: str, match: str) -> bool:
    """Bring the browser tab whose title or address contains match to the front (any window). Chrome-like and
    Safari both answer AppleScript; a tab isn't a window, so Accessibility can't switch to it."""
    m = match.replace("\\", "\\\\").replace('"', '\\"')
    if app == "Safari":
        script = f'''tell application "Safari"
  repeat with w in windows
    repeat with t in tabs of w
      if (name of t contains "{m}") or (URL of t contains "{m}") then
        set current tab of w to t
        set index of w to 1
        return "ok"
      end if
    end repeat
  end repeat
end tell'''
    else:
        script = f'''tell application "{app}"
  repeat with w in windows
    set i to 0
    repeat with t in tabs of w
      set i to i + 1
      if (title of t contains "{m}") or (URL of t contains "{m}") then
        set active tab index of w to i
        set index of w to 1
        return "ok"
      end if
    end repeat
  end repeat
end tell'''
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
    return r.stdout.strip() == "ok"


def _raise_window(app, match: str) -> bool:
    AS = _ax()
    for w in _attr(_app_el(app), "AXWindows") or []:
        if match.lower() in _s(_attr(w, "AXTitle")).lower():
            AS.AXUIElementPerformAction(w, "AXRaise")
            AS.AXUIElementSetAttributeValue(w, "AXMain", True)
            return True
    return False


def open_app(name: str, window: str = "") -> str:
    """Open or bring an app to the front; window: part of a window title, or for a browser a tab's title or
    address ("Gmail", "mail.google.com"), to bring that one to the front."""
    bg = background()
    front = frontmost()[0] if bg else None
    r = subprocess.run(["open", "-g", "-a", name] if bg else ["open", "-a", name], capture_output=True, text=True)
    if r.returncode != 0:
        return f"Couldn't open {name}: {r.stderr.strip()[:200]}"
    where = "open in the background" if bg else "open and in front"
    for _ in range(40):
        app, real = running_app(name)
        if app is not None and _window(_app_el(app)) is not None:
            found = True
            if window:
                found = _browser_tab(real, window) if real in BROWSERS else False
                found = _raise_window(app, window) or found
            _activate(app)
            _set_target(real)
            if bg and front is not None and app.isActive() and front.processIdentifier() != app.processIdentifier():
                _bring(front)  # it pushed itself forward on launch: give the user their app back
                _set_target(real)
            if window and not found:
                return f"{real} is {where}, but no window or tab matches \"{window}\"."
            title = _s(_attr(_window(_app_el(app)), "AXTitle"), 80)
            return f"{real} is {where}" + (f' (window "{title}")' if title else "") + "."
        time.sleep(0.25)
    return f"{name} was started; its window isn't up yet."


# -- several steps in one go (ui_do) and the window after an action ---------------------------------------------
FAILED = re.compile(r"^(Error|No |Couldn't|Unknown|That's a password|The cursor is in a password|Stopped)|"
                    r"isn't running|has no (open )?window|has no menu bar|is greyed out|doesn't show|"
                    r"instead of what I typed|isn't up yet|no window or tab matches")
STEP_TOOL = {"open": "ui_open", "look": "ui_look", "click": "ui_click", "fill": "ui_fill", "set": "ui_set",
             "focus": "ui_focus", "type": "ui_type", "key": "ui_key", "menu": "ui_menu", "scroll": "ui_scroll",
             "click_xy": "ui_click_xy", "draw": "ui_draw", "wait": ""}


def _pid(app_name: str | None):
    try:
        app, _ = running_app(app_name)
        return app.processIdentifier() if app is not None else None
    except Exception:
        return None


def window_version(app_name: str | None):
    """The change count of an app's window (None: not watched), taken before an action."""
    from . import uiwatch

    pid = _pid(app_name)
    if pid is None:
        return None
    uiwatch.track(pid)
    return uiwatch.version(pid)


def after(app_name: str | None, since, query: str = "") -> str:
    """Once the app has settled after an action: its window as a fresh look, if anything changed (else "")."""
    from . import uiwatch

    pid = _pid(app_name)
    if pid is None:
        return ""
    uiwatch.settle(pid, since=since)
    now = uiwatch.version(pid)
    if since is not None and now == since:
        return ""
    try:
        return look(app_name, query)
    except Exception:
        return ""


def find_label(app_name: str | None, label: str) -> int | None:
    """The id of the control called label (exact name first, then one containing it) after a fresh look."""
    look(app_name, label, include_text=False)
    want = _norm(label)
    exact = [i for i, it in _items.items() if _norm(it.label) == want]
    if exact:
        return exact[0]
    part = [i for i, it in _items.items() if want in _norm(it.label) or want in _norm(it.value)]
    return part[0] if part else None


def _step_input(st: dict, app: str | None) -> tuple[str, dict]:
    do = str(st.get("do") or "").strip().lower()
    tool = STEP_TOOL.get(do)
    if tool is None:
        raise ValueError(f'unknown step "{do}" (use one of: {", ".join(STEP_TOOL)})')
    inp = {k: v for k, v in st.items() if k != "do"}
    if app and do in ("key", "menu", "fill", "type") and not inp.get("app"):
        inp["app"] = app
    return tool, inp


def parse_step(st, app: str | None = None) -> dict:
    """A step written as text ("click Equals", "key cmd+n", "type hello", "fill Subject: Lunch", "menu File > New",
    "open Calculator") as the object run_steps takes. Objects pass through."""
    if isinstance(st, dict):
        return st
    verb, _, rest = str(st).strip().partition(" ")
    verb, rest = verb.lower().rstrip(":"), rest.strip()
    verb = {"press": "key", "keys": "key", "choose": "menu", "write": "type", "launch": "open"}.get(verb, verb)
    if verb == "open":
        return {"do": "open", "app": rest or app or ""}
    if verb in ("click", "focus"):
        return {"do": verb, "label": rest}
    if verb == "key":
        return {"do": "key", "keys": rest}
    if verb == "type":
        return {"do": "type", "text": rest}
    if verb == "menu":
        return {"do": "menu", "path": rest}
    if verb in ("fill", "set"):
        field, _, text = rest.partition(":")
        return {"do": "fill", "field": field.strip(), "text": text.strip()} if verb == "fill" else \
            {"do": "set", "label": field.strip(), "text": text.strip()}
    if verb == "scroll":
        return {"do": "scroll", "direction": rest or "down"}
    if verb == "wait":
        try:
            return {"do": "wait", "seconds": float(rest)} if rest else {"do": "wait"}
        except ValueError:
            return {"do": "wait"}
    if verb == "look":
        return {"do": "look", "query": rest}
    return {"do": verb}


def run_steps(app_name: str | None, steps: list, show: bool = True) -> str:
    """Do several UI steps in a row without a model round trip between them, then show the window once.

    Each step is {"do": open|look|click|fill|set|focus|type|key|menu|scroll|click_xy|draw|wait, ...its arguments}.
    click/set/focus/scroll/draw take an id from the last look or a label ("label": "New Message"), found fresh. A step
    that would send, delete, pay or submit is never done here: the run stops before it and says to call that one
    step on its own, so the user is asked as always. The run also stops at the first step that fails."""
    done: list[str] = []
    app = app_name or None
    if isinstance(steps, str):  # the whole list sent as JSON text, or one step per line
        import json

        try:
            steps = json.loads(steps)
        except ValueError:
            steps = [ln for ln in steps.splitlines() if ln.strip()]
    steps = [parse_step(st, app) for st in (steps or [])]
    if app:
        _set_target(running_app(app)[1])
    for n, st in enumerate(steps, 1):
        _check_abort()
        try:
            tool, inp = _step_input(st, app)
            do = tool[3:] if tool else "wait"
            if do == "open":
                app = inp.get("app") or app
            if do in ("click", "set", "focus", "scroll", "draw") and inp.get("id") is None and inp.get("label"):
                i = find_label(inp.get("app") or app, str(inp["label"]))
                if i is None:
                    done.append(f'{n}. no control called "{inp["label"]}" in {inp.get("app") or app or "the app"}')
                    break
                inp["id"] = i
            q = risk(tool, inp) if tool else None
            if q:
                args = {k: v for k, v in inp.items() if k != "label"}
                done.append(f"{n}. not done: it needs the user's yes ({q}). Call {tool} with {args} on its own "
                            f"and the user is asked.")
                break
            if do == "wait":
                pid = _pid(app)
                from . import uiwatch

                if pid is not None and st.get("seconds") is None:
                    uiwatch.settle(pid, timeout=2.0)
                else:
                    time.sleep(min(float(st.get("seconds") or 0.5), 3.0))
                res = "Waited."
            elif do == "open":
                res = open_app(inp.get("app", ""), inp.get("window") or "")
            elif do == "look":
                res = look(inp.get("app") or app, inp.get("query") or "")
            elif do == "click":
                res = click(inp["id"], bool(inp.get("double")))
            elif do == "fill":
                res = fill(inp.get("app") or app, inp.get("field") or inp.get("name") or "",
                           inp.get("text") if inp.get("text") is not None else inp.get("value", ""))
            elif do == "set":
                res = set_value(inp["id"], inp.get("text") if inp.get("text") is not None else inp.get("value", ""))
            elif do == "focus":
                res = focus(inp["id"])
            elif do == "type":
                res = type_text(inp.get("text", ""), inp.get("app"))
            elif do == "key":
                res = type_keys(inp.get("keys") or inp.get("key") or "", inp.get("app"))
            elif do == "menu":
                res = menu(inp.get("path", ""), inp.get("app"))
            elif do == "scroll":
                res = scroll(inp.get("direction", "down"), int(inp.get("amount") or 5), inp.get("id"))
            elif do == "draw":
                res = draw(app, inp.get("strokes"), inp.get("id"), inp.get("rect"), float(inp.get("speed") or 1.0))
            else:  # click_xy
                res = click_xy(inp.get("x"), inp.get("y"), bool(inp.get("double")))
        except Stopped:
            raise
        except Exception as e:  # noqa: BLE001
            done.append(f"{n}. failed: {e}")
            break
        done.append(f"{n}. {res}")
        if FAILED.search(res.splitlines()[0] if res else ""):
            done.append("(stopped here: fix this step, then go on)")
            break
        if do in ("click", "key", "menu", "open", "click_xy", "draw"):
            pid = _pid(app)
            if pid is not None:
                from . import uiwatch

                uiwatch.track(pid)
                uiwatch.settle(pid, timeout=1.0)
    out = "\n".join(done) or "No steps."
    last_look = bool(steps) and str(steps[-1].get("do", "")).lower() == "look"
    if show and not last_look:
        w = after(app, None)
        if w:
            out += "\n\nWindow now:\n" + w
    return out
