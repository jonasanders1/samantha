"""Hand mode: use your hand in front of the camera as a mouse. Off unless the user turns it on (by voice or the
menu), and it turns itself off after a few minutes without seeing a hand. Everything stays on the Mac: Apple's
Vision framework finds the hand's joints in each camera frame; no picture is kept or sent.

  open hand    moves the pointer, nothing else (like moving a mouse without pressing it)
  close it     presses the mouse button where the pointer is
  move it      drags (windows by the title bar, window edges and corners, sliders, files...)
  open it      lets go of the button; a quick close and open is a click, two are a double click

The pointer works like a mouse, not a touch screen: it moves by how far the hand moves (slow moves are precise,
fast ones cover the screen), and stays put when the hand leaves the picture. A filter takes out the camera's
jitter, small wobbles don't move it at all, and it stops while the hand closes or opens so small targets like a
window's red and green buttons can be hit. The button is always let go when the hand is lost, hand mode turns
off or Samantha quits.

Resizing: every window's corners and edges have big grab zones (about 50 px around a corner). On one, the pointer
slows down and the corner or edge lights up orange; closing the hand there grabs it, and moving resizes the
window through Accessibility (from the corner the hand closed on, the opposite side stays put) until the hand
opens. No exact hit on the few-pixel border is needed.

Pointer and button go out as real mouse events (Quartz, tagged as Samantha's). The camera needs
NSCameraUsageDescription in Samantha.app's Info.plist (scripts/build_app.sh) and the Camera permission.
"""

from __future__ import annotations

import atexit
import math
import os
import signal
import threading
import time
from dataclasses import dataclass, field

FINGERS = ("Index", "Middle", "Ring", "Little")
# Hand shape: fingertips' distance to the wrist / the palm's length. A fist is ~1.0, an open hand ~1.9.
CLOSED_BELOW = 1.30      # this closed (for PRESS_FRAMES frames in a row) presses the button
OPEN_ABOVE = 1.60        # this open (for RELEASE_FRAMES frames in a row) lets go; in between nothing changes
CLOSING_BELOW = 1.50     # an open hand this closed has started to close: the pointer stops so it can't slip
OPENING_ABOVE = 1.40     # a closed hand this open has started to open: the pointer stops, so it lets go in place
PRESS_FRAMES = 3
RELEASE_FRAMES = 3
SHAPE_SMOOTH = 0.6       # how much of each new openness reading counts (the rest is the previous value)
FREEZE_MAX_S = 0.5       # a hand held half closed gets the pointer back after this long
SETTLE_S = 0.15          # the pointer stays still this long after a press or a release
DRAG_START = 10.0        # pixels the hand must move while closed before it drags (so a click stays a click)
# Pointer: a One Euro filter on the hand's position (calm when slow, little lag when fast), then mouse-like
# relative motion with acceleration. Picture units are camera picture widths; speeds are per second.
FILTER_MIN_CUTOFF = 0.5  # Hz: lower = steadier when the hand is nearly still
FILTER_BETA = 3.0        # how quickly the filter opens up as the hand speeds up
FILTER_D_CUTOFF = 1.0
DEAD_ZONE = 0.012        # a resting hand must move this far before the pointer moves at all
STILL_SPEED = 0.04       # slower than this for STILL_S: the hand is resting again (the dead zone comes back)
STILL_S = 0.15
GAIN_SLOW = 0.35         # screen widths per picture width when moving slowly (precise)
GAIN_FAST = 1.8          # ... and when moving fast (across the screen with a short move)
SPEED_SLOW = 0.08
SPEED_FAST = 1.0
NEAR_GAIN = 0.5          # slower still on a window's corner or edge, so the pointer stays on it
# Grabbing a window's corner or edge to resize it: big zones around them (screen points), so the hand doesn't
# have to hit the few-pixel border macOS uses. Top corners reach only a little inside, so the title bar and the
# red, yellow and green buttons stay clickable.
CORNER_OUT = 56          # how far outside a corner still grabs it
CORNER_IN = 30           # ... and inside (bottom corners)
TOP_CORNER_IN = 8
EDGE_OUT = 24            # the same for the edges
EDGE_IN = 8
TOP_EDGE_IN = 3
STICKY = 16              # a grip being shown holds on this much further out (no flicker at the zone's border)
MIN_W, MIN_H = 240, 160  # a resize never makes a window smaller than this
WINS_EVERY_S = 0.4       # how often the window list is read again for grips
PICTURE_ASPECT = 0.75    # the camera picture is 4:3, so a picture unit up is 3/4 of one across
LOST_RELEASE_S = 0.4     # a pressed button is let go this long after the hand leaves the picture
LOST_RESET_S = 0.3       # a hand that comes back after this long starts fresh (like lifting a mouse)
IDLE_OFF_S = 180         # no hand for this long: the camera turns off


def openness(pts: dict) -> float | None:
    """How open the hand is: mean fingertip-to-wrist distance over the palm's length (wrist to middle knuckle).
    pts: joint name -> (x, y) in the picture (0-1). None when the joints aren't there."""
    try:
        wx, wy = pts["Wrist"]
        mx, my = pts["MiddleMCP"]
    except KeyError:
        return None
    palm = math.hypot(mx - wx, my - wy)
    if palm < 1e-4:
        return None
    tips = [pts.get(f"{f}Tip") for f in FINGERS]
    tips = [t for t in tips if t is not None]
    if len(tips) < 3:
        return None
    return sum(math.hypot(x - wx, y - wy) for x, y in tips) / len(tips) / palm


def anchor(pts: dict) -> tuple[float, float] | None:
    """Where the hand is: the middle of the knuckles and the wrist (steady whether the hand is open or closed)."""
    keys = [k for k in ("Wrist", "IndexMCP", "MiddleMCP", "RingMCP", "LittleMCP") if k in pts]
    if len(keys) < 3:
        return None
    return sum(pts[k][0] for k in keys) / len(keys), sum(pts[k][1] for k in keys) / len(keys)


class OneEuro:
    """The One Euro filter (Casiez et al. 2012) for one coordinate: strong smoothing at low speed, less as the
    speed goes up, so a still hand is calm and a moving one doesn't lag."""

    def __init__(self, min_cutoff=FILTER_MIN_CUTOFF, beta=FILTER_BETA, d_cutoff=FILTER_D_CUTOFF):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x: float | None = None
        self.dx = 0.0
        self.t = 0.0

    @staticmethod
    def _alpha(dt: float, cutoff: float) -> float:
        return 1.0 / (1.0 + 1.0 / (2 * math.pi * cutoff * dt))

    def __call__(self, x: float, t: float) -> float:
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(t - self.t, 1e-3)
        self.dx += self._alpha(dt, self.d_cutoff) * ((x - self.x) / dt - self.dx)
        self.x += self._alpha(dt, self.min_cutoff + self.beta * abs(self.dx)) * (x - self.x)
        self.t = t
        return self.x


def gain(speed: float) -> float:
    """Screen widths per picture width at this hand speed (picture widths a second): mouse-like acceleration."""
    if speed <= SPEED_SLOW:
        return GAIN_SLOW
    if speed >= SPEED_FAST:
        return GAIN_FAST
    return GAIN_SLOW + (GAIN_FAST - GAIN_SLOW) * (speed - SPEED_SLOW) / (SPEED_FAST - SPEED_SLOW)


Rect = tuple[float, float, float, float]


def handle_at(x: float, y: float, r: Rect, extra: float = 0.0) -> str | None:
    """Which part of window r (x, y, w, h; top left origin) the point grabs for a resize: a corner ("tl", "tr",
    "bl", "br"), an edge ("l", "r", "t", "b") or None. extra widens every zone (for the grip already shown)."""
    wx, wy, ww, wh = r
    dl, dr, dt, db = x - wx, wx + ww - x, y - wy, wy + wh - y   # distance to each side, > 0 inside
    co = CORNER_OUT + extra
    best = None
    for v, dv in (("t", dt), ("b", db)):
        cin = (TOP_CORNER_IN if v == "t" else CORNER_IN) + extra
        if not -co <= dv <= cin:
            continue
        for hz, dh in (("l", dl), ("r", dr)):
            if -co <= dh <= cin:
                d = abs(dv) + abs(dh)
                if best is None or d < best[0]:
                    best = (d, v + hz)
    if best:
        return best[1]
    eo = EDGE_OUT + extra
    if -extra <= dt and -extra <= db:
        for hz, dh in sorted((("l", dl), ("r", dr)), key=lambda t: abs(t[1])):
            if -eo <= dh <= EDGE_IN + extra:
                return hz
    if -extra <= dl and -extra <= dr:
        for v, dv in sorted((("b", db), ("t", dt)), key=lambda t: abs(t[1])):
            if -eo <= dv <= (TOP_EDGE_IN if v == "t" else EDGE_IN) + extra:
                return v
    return None


def grip_at(x: float, y: float, wins: list, current: tuple | None = None) -> tuple | None:
    """The grip under the point: (key, rect, handle) of the frontmost window whose corner or edge zone it is in.
    wins: [(key, rect)] front to back. A window the point is inside (not on its border) hides those behind it."""
    for key, r in wins:
        extra = STICKY if current is not None and current[0] == key and current[2] is not None else 0.0
        h = handle_at(x, y, r, extra)
        if h:
            return key, r, h
        wx, wy, ww, wh = r
        if wx <= x < wx + ww and wy <= y < wy + wh:
            return None
    return None


def grip_point(r: Rect, handle: str, x: float, y: float) -> tuple[float, float]:
    """The point on the window's border a grip holds: the corner itself, or the nearest point of the edge."""
    wx, wy, ww, wh = r
    gx = wx if "l" in handle else wx + ww if "r" in handle else min(max(x, wx), wx + ww)
    gy = wy if "t" in handle else wy + wh if "b" in handle else min(max(y, wy), wy + wh)
    return gx, gy


def resized(r: Rect, handle: str, dx: float, dy: float) -> Rect:
    """Window r after dragging its handle by (dx, dy); the opposite side stays put, never below MIN_W x MIN_H."""
    x, y, w, h = r
    if "l" in handle:
        nx = min(x + dx, x + w - MIN_W)
        w, x = x + w - nx, nx
    if "r" in handle:
        w = max(w + dx, MIN_W)
    if "t" in handle:
        ny = min(y + dy, y + h - MIN_H)
        h, y = y + h - ny, ny
    if "b" in handle:
        h = max(h + dy, MIN_H)
    return x, y, w, h


@dataclass
class Gesture:
    """Hand shapes over time -> mouse events. Pure: fed with joints, returns what to do:
    ("move", x, y) pointer only, ("down", x, y) press, ("drag", x, y) move while pressed, ("up", x, y) let go.
    Coordinates are screen points (top left origin) inside area."""
    area: tuple[float, float, float, float]
    pos: tuple[float, float] | None = None   # where the pointer is (set it to the real pointer to start there)
    pressed: bool = False
    near: object = None    # near(x, y) -> True on a window's corner or edge: the pointer slows down there
    _shape: float | None = None
    _count: int = 0
    _fx: OneEuro = field(default_factory=OneEuro)
    _fy: OneEuro = field(default_factory=OneEuro)
    _prev: tuple[float, float] | None = None  # the filtered hand position last frame
    _prev_t: float = 0.0
    _rest: tuple[float, float] | None = None  # where a resting hand is (None while it moves)
    _still_since: float | None = None
    _freeze_since: float | None = None
    _settle_until: float = 0.0
    _press_at: tuple[float, float] | None = None
    _dragging: bool = False
    _virtual: tuple[float, float] | None = None  # where a pressed pointer would be before the drag starts
    _last_seen: float | None = None

    def __post_init__(self):
        if self.pos is None:
            x, y, w, h = self.area
            self.pos = (x + w / 2, y + h / 2)

    def sync(self, x: float, y: float) -> None:
        """The real pointer moved (the user's own mouse or trackpad): carry on from there."""
        if not self.pressed:
            self.pos = self._clamp(x, y)

    def snap(self, x: float, y: float) -> None:
        """Put the pointer on (x, y) right after a press (a grabbed corner): the drag goes on from there."""
        self.pos = self._clamp(x, y)
        if self.pressed and not self._dragging:
            self._press_at = self._virtual = self.pos

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        ax, ay, w, h = self.area
        return min(max(x, ax), ax + w - 1), min(max(y, ay), ay + h - 1)

    def _reset_tracking(self) -> None:
        self._fx, self._fy = OneEuro(), OneEuro()
        self._prev = self._rest = None
        self._still_since = self._freeze_since = None
        self._shape = None
        self._count = 0

    def feed(self, pts: dict | None, now: float) -> list[tuple]:
        out: list[tuple] = []
        a = anchor(pts) if pts else None
        o = openness(pts) if pts else None
        if a is None or o is None:
            if self._last_seen is not None and now - self._last_seen > LOST_RELEASE_S and self.pressed:
                out.append(self._up(now))
            return out
        if self._last_seen is None or now - self._last_seen > LOST_RESET_S:
            self._reset_tracking()
        self._last_seen = now

        # 1. the hand's shape: smoothed, with hysteresis and a few steady frames before it counts
        self._shape = o if self._shape is None else self._shape + SHAPE_SMOOTH * (o - self._shape)
        o = self._shape
        changing = (not self.pressed and o < CLOSING_BELOW) or (self.pressed and o > OPENING_ABOVE)
        if changing:
            self._freeze_since = self._freeze_since if self._freeze_since is not None else now
        else:
            self._freeze_since = None
        flip = (o < CLOSED_BELOW) if not self.pressed else (o > OPEN_ABOVE)
        self._count = self._count + 1 if flip else 0

        # 2. the pointer: filtered, dead zone at rest, relative with acceleration
        f = (self._fx(a[0], now), self._fy(a[1], now))
        dx = dy = 0.0
        if self._prev is not None:
            dt = max(now - self._prev_t, 1e-3)
            speed = math.hypot(f[0] - self._prev[0], f[1] - self._prev[1]) / dt
            if self._rest is not None:
                if math.hypot(f[0] - self._rest[0], f[1] - self._rest[1]) >= DEAD_ZONE:
                    self._rest, self._still_since = None, None
                    dx, dy = f[0] - self._prev[0], f[1] - self._prev[1]
            else:
                dx, dy = f[0] - self._prev[0], f[1] - self._prev[1]
                if speed < STILL_SPEED:
                    self._still_since = self._still_since if self._still_since is not None else now
                    if now - self._still_since >= STILL_S:
                        self._rest, self._still_since = f, None
                else:
                    self._still_since = None
            g = gain(speed) * (self.area[2])
            if not self.pressed and self.near is not None and self.near(*self.pos):
                g *= NEAR_GAIN
            # mirrored like a mirror picture; Vision's y goes up, the screen's down
            dx, dy = -dx * g, -dy * g * PICTURE_ASPECT
        else:
            self._rest = f
        self._prev, self._prev_t = f, now

        frozen = now < self._settle_until or (
            self._freeze_since is not None and now - self._freeze_since < FREEZE_MAX_S)
        if self.pressed and self._count >= RELEASE_FRAMES:
            out.append(self._up(now))
            return out
        if not self.pressed and self._count >= PRESS_FRAMES:
            self.pressed, self._count = True, 0
            self._press_at, self._virtual, self._dragging = self.pos, self.pos, False
            self._settle_until = now + SETTLE_S
            self._freeze_since = None
            out.append(("down",) + self.pos)
            return out
        if frozen or (dx == 0 and dy == 0):
            return out
        if self.pressed and not self._dragging:
            self._virtual = self._clamp(self._virtual[0] + dx, self._virtual[1] + dy)
            if math.hypot(self._virtual[0] - self._press_at[0], self._virtual[1] - self._press_at[1]) < DRAG_START:
                return out
            self._dragging = True
            new = self._virtual
        else:
            new = self._clamp(self.pos[0] + dx, self.pos[1] + dy)
        if new == self.pos:
            return out
        self.pos = new
        out.append(("drag" if self.pressed else "move",) + self.pos)
        return out

    def _up(self, now: float) -> tuple:
        self.pressed, self._count, self._dragging = False, 0, False
        self._settle_until = now + SETTLE_S
        self._freeze_since = None
        return ("up",) + tuple(self.pos)


# -- the Mac ----------------------------------------------------------------------------------------------------
_JOINTS = {"Wrist": "VNHumanHandPoseObservationJointNameWrist",
           "ThumbTip": "VNHumanHandPoseObservationJointNameThumbTip"}
for _f in FINGERS:
    _JOINTS[f"{_f}Tip"] = f"VNHumanHandPoseObservationJointName{_f}Tip"
    _JOINTS[f"{_f}MCP"] = f"VNHumanHandPoseObservationJointName{_f}MCP"


def camera_ready() -> str:
    """"" when the camera can be used; else why not (in words for the user)."""
    from Foundation import NSBundle

    import plistlib
    from pathlib import Path

    # Samantha.app's launcher starts Python, so macOS asks on the app's behalf: its Info.plist has to say why.
    info = dict(NSBundle.mainBundle().infoDictionary() or {})
    app_plist = Path.home() / "Applications/Samantha.app/Contents/Info.plist"
    try:
        info.update(plistlib.loads(app_plist.read_bytes()))
    except Exception:
        pass
    if "NSCameraUsageDescription" not in info and os.environ.get("SAMANTHA_CAMERA_OK") != "1":
        return ("Samantha.app needs rebuilding to use the camera (scripts/build_app.sh adds the camera "
                "permission text), then a restart.")
    import AVFoundation as AV

    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo)
    if status in (1, 2):
        return "The camera is blocked for Samantha: turn it on in System Settings > Privacy & Security > Camera."
    if status == 0:
        done = threading.Event()
        AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(AV.AVMediaTypeVideo, lambda ok: done.set())
        done.wait(60)
        if AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo) != 3:
            return "The camera permission wasn't given, so hand mode stays off."
    return ""


_cls: list = []


def _frames_class():
    """The camera's frame callback (an Objective-C class can only be defined once per process)."""
    if not _cls:
        import AVFoundation  # noqa: F401  (registers the delegate protocol)
        import objc
        from Foundation import NSObject

        proto = objc.protocolNamed("AVCaptureVideoDataOutputSampleBufferDelegate")

        class SamanthaHandFrames(NSObject, protocols=[proto]):
            owner = None

            def captureOutput_didOutputSampleBuffer_fromConnection_(self, out, buf, conn):
                if self.owner is not None:
                    self.owner._frame(buf)

        _cls.append(SamanthaHandFrames)
    return _cls[0]


def _pointer() -> tuple[float, float] | None:
    """Where the real pointer is (screen points, top left origin)."""
    try:
        import Quartz as Q

        p = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return float(p.x), float(p.y)
    except Exception:
        return None


def _post(kind: str, x: float, y: float, clicks: int = 1) -> None:
    """One real mouse event: move, down, drag or up (left button), tagged as Samantha's own."""
    import Quartz as Q

    from . import uiax

    t = {"move": Q.kCGEventMouseMoved, "down": Q.kCGEventLeftMouseDown,
         "drag": Q.kCGEventLeftMouseDragged, "up": Q.kCGEventLeftMouseUp}[kind]
    e = Q.CGEventCreateMouseEvent(None, t, Q.CGPointMake(x, y), Q.kCGMouseButtonLeft)
    if kind in ("down", "up", "drag"):
        Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventClickState, clicks)
    Q.CGEventPost(Q.kCGHIDEventTap, uiax._tag(e))


def _window_frames() -> list:
    """[((pid, window number), (x, y, w, h))] of the normal windows on screen, front to back (not Samantha's)."""
    import Quartz as Q

    from .windows import SKIP_APPS

    me = os.getpid()
    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    out = []
    for w in info:
        pid = int(w.get("kCGWindowOwnerPID", 0))
        if (w.get("kCGWindowLayer", 0) != 0 or pid == me or w.get("kCGWindowAlpha", 1) == 0
                or str(w.get("kCGWindowOwnerName") or "") in SKIP_APPS):
            continue
        b = w.get("kCGWindowBounds") or {}
        r = (float(b.get("X", 0)), float(b.get("Y", 0)), float(b.get("Width", 0)), float(b.get("Height", 0)))
        if r[2] >= 120 and r[3] >= 80:
            out.append(((pid, int(w.get("kCGWindowNumber", 0))), r))
    return out


class _AXResizer:
    """Resizes a window through Accessibility (like samantha.windows), so no exact hit on its border is needed."""

    def find(self, key, rect):
        from . import windows as W

        AS = W._ax()
        app = AS.AXUIElementCreateApplication(key[0])
        AS.AXUIElementSetMessagingTimeout(app, 0.5)
        for w in W._attr(app, "AXWindows") or []:
            r = W._frame(w)
            if r is not None and W._close(r, rect, 4):
                return w
        return None

    def apply(self, el, old: Rect, new: Rect) -> None:
        from . import windows as W

        if (round(new[0]), round(new[1])) != (round(old[0]), round(old[1])):
            W._set_frame(el, new)   # a left or top side moved: where and size
            return
        import Quartz as Q

        AS = W._ax()
        W._set(el, "AXSize", AS.AXValueCreate(AS.kAXValueCGSizeType, Q.CGSizeMake(round(new[2]), round(new[3]))))


class _GripUI:
    """The highlight on the corner or edge a closed hand would resize (samantha.marker draws it)."""

    def show(self, rect: Rect, handle: str, point: tuple[float, float], active: bool) -> None:
        from . import marker

        marker.show_grip(rect, handle, point, active)

    def hide(self) -> None:
        from . import marker

        marker.hide_grip()


def _double_click_s() -> float:
    try:
        from AppKit import NSEvent

        return float(NSEvent.doubleClickInterval())
    except Exception:
        return 0.5


class HandMode:
    """The camera loop. start() and stop() from any thread; on_note(text) tells the user things out loud."""

    def __init__(self, on_note=None, post=_post, wins=_window_frames, resizer=None, ui=None):
        self.on_note = on_note or (lambda s: None)
        self.post = post
        self.wins_src = wins
        self.resizer = resizer or _AXResizer()
        self.ui = ui or _GripUI()
        self._wins: list = []
        self._wins_at = -1e9
        self._grip: tuple | None = None      # (key, rect, handle) the pointer is on now: closing resizes it
        self._resize: dict | None = None     # the resize in progress
        self.session = None
        self._delegate = None
        self._queue = None
        self._busy = False
        self._lock = threading.RLock()
        self._gesture: Gesture | None = None
        self._down: tuple[float, float] | None = None   # where the button is held down (None: it's up)
        self._posted: tuple[float, float] | None = None
        self._clicks = 0
        self._last_down = (0.0, 0.0, 0.0)                # time, x, y of the last press
        self._last_hand = 0.0
        self.clicks = 0

    @property
    def on(self) -> bool:
        return self.session is not None

    def start(self) -> str:
        if self.on:
            return "Hand mode is already on: open hand moves the pointer, close it to press, open it to let go."
        why = camera_ready()
        if why:
            return why
        import AVFoundation as AV
        import dispatch
        from AppKit import NSScreen

        f = NSScreen.screens()[0].frame()  # the whole main display, menu bar included
        self._gesture = Gesture((0.0, 0.0, float(f.size.width), float(f.size.height)), pos=_pointer(),
                                near=self._near)
        dev = AV.AVCaptureDevice.defaultDeviceWithMediaType_(AV.AVMediaTypeVideo)
        if dev is None:
            return "I can't find a camera."
        inp, err = AV.AVCaptureDeviceInput.deviceInputWithDevice_error_(dev, None)
        if inp is None:
            return f"The camera wouldn't start: {err}"
        s = AV.AVCaptureSession.alloc().init()
        s.setSessionPreset_(AV.AVCaptureSessionPreset640x480)
        s.addInput_(inp)
        out = AV.AVCaptureVideoDataOutput.alloc().init()
        out.setAlwaysDiscardsLateVideoFrames_(True)
        self._delegate = _frames_class().alloc().init()
        self._delegate.owner = self
        self._queue = dispatch.dispatch_queue_create(b"samantha.hands", None)
        out.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        s.addOutput_(out)
        _guard_exit()
        self.session = s
        self._last_hand = time.monotonic()
        s.startRunning()
        threading.Thread(target=self._watch_idle, daemon=True).start()
        return ("Hand mode is on. Your open hand moves the pointer; close it to press the mouse button, move to "
                "drag, and open it to let go. A quick close and open is a click. Near a window's corner or edge it "
                "lights up orange: close your hand there to resize the window.")

    def stop(self, why: str = "") -> str:
        with self._lock:
            s, self.session = self.session, None
            self.release()
        if s is None:
            return "Hand mode is off."
        try:
            s.stopRunning()
        except Exception:
            pass
        n, self.clicks = self.clicks, 0
        return "Hand mode is off" + (f" ({why})" if why else "") + (f"; you pressed {n} time(s)." if n else ".")

    def release(self) -> None:
        """Let go of the mouse button if hand mode holds it down. Safe to call any time, from any thread."""
        with self._lock:
            d, self._down = self._down, None
            self._resize, self._grip = None, None
            try:
                self.ui.hide()
            except Exception:
                pass
            if self._gesture is not None:
                self._gesture.pressed = False
            if d is not None:
                try:
                    self.post("up", d[0], d[1], self._clicks or 1)
                except Exception:
                    pass

    def _watch_idle(self) -> None:
        while self.on:
            time.sleep(5)
            if self.on and time.monotonic() - self._last_hand > IDLE_OFF_S:
                self.on_note(self.stop("no hand for a few minutes, so the camera is off again"))

    # -- per frame (the camera's queue) --
    def _frame(self, buf) -> None:
        if self._busy or not self.on:
            return
        self._busy = True
        try:
            pts = self._joints(buf)
            self.handle(pts, time.monotonic())
        except Exception:
            self.release()
        finally:
            self._busy = False

    def handle(self, pts: dict | None, now: float, pointer=_pointer) -> None:
        """One camera frame's joints (or None): update the gesture and post its mouse events."""
        with self._lock:
            g = self._gesture
            if not self.on or g is None:
                return
            if pts:
                self._last_hand = now
            if self._down is None and self._posted is not None:
                real = pointer()   # the user moved the real mouse or trackpad meanwhile: carry on from there
                if real is not None and math.hypot(real[0] - self._posted[0], real[1] - self._posted[1]) > 3:
                    g.sync(*real)
            if not g.pressed and pts and now - self._wins_at >= WINS_EVERY_S:
                self._wins_at = now
                try:
                    self._wins = list(self.wins_src() or [])
                except Exception:
                    self._wins = []
            for ev in g.feed(pts, now):
                self._act(ev, now)
            if not g.pressed and self._resize is None:
                self._show_grip(grip_at(*g.pos, self._wins, self._grip) if self._wins else None)

    def _near(self, x: float, y: float) -> bool:
        return bool(self._wins) and grip_at(x, y, self._wins, self._grip) is not None

    def _show_grip(self, grip: tuple | None) -> None:
        if grip == self._grip:
            return
        self._grip = grip
        try:
            if grip is None:
                self.ui.hide()
            else:
                self.ui.show(grip[1], grip[2], grip_point(grip[1], grip[2], *self._gesture.pos), False)
        except Exception:
            pass

    def _start_resize(self, x: float, y: float, now: float) -> bool:
        """Closing the hand on a lit corner or edge: resize that window instead of pressing the button."""
        key, rect, handle = self._grip
        try:
            el = self.resizer.find(key, rect)
        except Exception:
            el = None
        if el is None:
            return False
        px, py = grip_point(rect, handle, x, y)
        self._gesture.snap(px, py)
        self._resize = {"el": el, "start": rect, "rect": rect, "handle": handle, "at": (px, py)}
        self.post("move", px, py)
        self._posted = (px, py)
        self.clicks += 1
        try:
            self.ui.show(rect, handle, (px, py), True)
        except Exception:
            pass
        return True

    def _act(self, ev, now: float) -> None:
        kind, x, y = ev[0], float(ev[1]), float(ev[2])
        rs = self._resize
        if rs is not None:
            if kind == "drag":
                new = resized(rs["start"], rs["handle"], x - rs["at"][0], y - rs["at"][1])
                if new != rs["rect"]:
                    try:
                        self.resizer.apply(rs["el"], rs["rect"], new)
                    except Exception:
                        pass
                    rs["rect"] = new
                self.post("move", x, y)
                self._posted = (x, y)
                try:
                    self.ui.show(new, rs["handle"], grip_point(new, rs["handle"], x, y), True)
                except Exception:
                    pass
            elif kind == "up":
                self._resize, self._grip = None, None
                self._wins_at = -1e9   # read the windows again: this one has a new size
                try:
                    self.ui.hide()
                except Exception:
                    pass
            return
        if kind == "down" and self._grip is not None and self._start_resize(x, y, now):
            return
        if kind == "down":
            t, lx, ly = self._last_down
            self._clicks = self._clicks + 1 if (now - t < _double_click_s() and
                                                math.hypot(x - lx, y - ly) < 5) else 1
            self._last_down = (now, x, y)
            self.post("move", x, y)
            self.post("down", x, y, self._clicks)
            self._down = (x, y)
            self.clicks += 1
        elif kind == "up":
            if self._down is not None:
                self._down = None
                self.post("up", x, y, self._clicks or 1)
        elif kind == "drag":
            if self._down is None:   # never drag without a press (the button was let go elsewhere)
                return
            self._down = (x, y)
            self.post("drag", x, y, self._clicks or 1)
        else:
            self.post("move", x, y)
        self._posted = (x, y)

    def _joints(self, buf) -> dict | None:
        import CoreMedia as CM
        import Vision as V

        pix = CM.CMSampleBufferGetImageBuffer(buf)
        if pix is None:
            return None
        req = V.VNDetectHumanHandPoseRequest.alloc().init()
        req.setMaximumHandCount_(1)
        handler = V.VNImageRequestHandler.alloc().initWithCVPixelBuffer_options_(pix, None)  # {} raises
        ok, _ = handler.performRequests_error_([req], None)
        res = req.results() if ok else None
        if not res:
            return None
        obs = res[0]
        pts = {}
        for key, jn in _JOINTS.items():
            try:
                p, _ = obs.recognizedPointForJointName_error_(getattr(V, jn), None)
            except Exception:  # a joint Vision didn't find
                continue
            if p is not None and p.confidence() > 0.3:
                loc = p.location()
                pts[key] = (float(loc.x), float(loc.y))
        return pts


def _release_all() -> None:
    m = _mode[0]
    if m is not None:
        m.release()


_exit_guarded: list[bool] = []


def _guard_exit() -> None:
    """Let go of the button when Samantha exits: normally (atexit) or by SIGTERM/SIGHUP."""
    if _exit_guarded:
        return
    _exit_guarded.append(True)
    atexit.register(_release_all)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old = signal.getsignal(sig)

            def handler(signum, frame, old=old):
                _release_all()
                if callable(old):
                    old(signum, frame)
                elif old != signal.SIG_IGN:
                    signal.signal(signum, signal.SIG_DFL)
                    os.kill(os.getpid(), signum)

            signal.signal(sig, handler)
        except (ValueError, OSError):  # not the main thread: atexit still covers a normal exit
            pass


_mode: list[HandMode | None] = [None]


def toggle(on: bool | None, on_note=None) -> str:
    """Turn hand mode on or off (None: say which it is)."""
    if _mode[0] is None:
        _mode[0] = HandMode(on_note)
    m = _mode[0]
    if on_note is not None:
        m.on_note = on_note
    if on is None:
        return "Hand mode is on." if m.on else "Hand mode is off."
    return m.start() if on else m.stop()
