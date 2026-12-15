"""Hand mode: move windows with your hand in front of the camera. Off unless the user turns it on (by voice or
the menu), and it turns itself off after a few minutes without seeing a hand. Everything stays on the Mac:
Apple's Vision framework finds the hand's joints in each camera frame; no picture is kept or sent.

  open hand    the pointer follows the hand (the camera picture is mirrored, so moving right moves right)
  close it     grabs the window under the pointer
  move it      the window follows
  open it      drops the window where it is

Windows move through Accessibility like samantha.windows. The camera needs NSCameraUsageDescription in
Samantha.app's Info.plist (scripts/build_app.sh) and the Camera permission.
"""

from __future__ import annotations

import math
import os
import threading
import time
from dataclasses import dataclass, field

FINGERS = ("Index", "Middle", "Ring", "Little")
CLOSED_BELOW = 1.30      # fingertips' distance to the wrist / the palm's length: a fist is ~1.0, an open hand ~1.9
OPEN_ABOVE = 1.60        # between the two: no change (so a half-open hand doesn't flicker)
STEADY_FRAMES = 3        # frames a new hand shape must last before it counts
MARGIN = 0.15            # the camera picture's outer 15% maps to the screen edge: no stretching to reach corners
SMOOTH = 0.35            # how far the pointer moves toward the hand each frame (lower = steadier, slower)
LOST_DROP_S = 0.6        # a grabbed window is dropped this long after the hand leaves the picture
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


def to_screen(nx: float, ny: float, area: tuple[float, float, float, float], margin: float = MARGIN):
    """A point in the camera picture (Vision: 0-1, origin bottom left, as the camera sees it) -> a screen point
    (top left origin). Mirrored, so it moves like the user's own hand in a mirror."""
    x, y, w, h = area
    fx = (1 - nx - margin) / (1 - 2 * margin)
    fy = (1 - ny - margin) / (1 - 2 * margin)
    fx, fy = min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)
    return x + fx * (w - 1), y + fy * (h - 1)


@dataclass
class Gesture:
    """Hand shapes over time -> pointer and grab events. Pure: fed with joints, returns what to do."""
    area: tuple[float, float, float, float]
    closed: bool = False
    grabbing: bool = False
    pos: tuple[float, float] | None = None
    _pending: bool | None = None
    _count: int = 0
    _last_seen: float = 0.0
    events: list = field(default_factory=list)

    def feed(self, pts: dict | None, now: float) -> list[tuple]:
        out: list[tuple] = []
        a = anchor(pts) if pts else None
        o = openness(pts) if pts else None
        if a is None or o is None:
            if self.grabbing and now - self._last_seen > LOST_DROP_S:
                self.grabbing = self.closed = False
                out.append(("drop",) + tuple(self.pos or (0, 0)))
            return out
        self._last_seen = now
        target = to_screen(a[0], a[1], self.area)
        if self.pos is None:
            self.pos = target
        else:
            self.pos = (self.pos[0] + (target[0] - self.pos[0]) * SMOOTH,
                        self.pos[1] + (target[1] - self.pos[1]) * SMOOTH)
        shape = True if o < CLOSED_BELOW else False if o > OPEN_ABOVE else self.closed
        if shape != self.closed:
            if self._pending == shape:
                self._count += 1
            else:
                self._pending, self._count = shape, 1
            if self._count >= STEADY_FRAMES:
                self.closed, self._pending, self._count = shape, None, 0
                if shape:
                    self.grabbing = True
                    out.append(("grab",) + self.pos)
                elif self.grabbing:
                    self.grabbing = False
                    out.append(("drop",) + self.pos)
        else:
            self._pending, self._count = None, 0
        out.append(("drag" if self.grabbing else "move",) + self.pos)
        return out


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


def _window_at(x: float, y: float):
    """(window element, pid, app name) under a screen point, skipping Samantha's own and the desktop."""
    import ApplicationServices as AS
    from AppKit import NSRunningApplication

    from . import windows

    err, el = AS.AXUIElementCopyElementAtPosition(AS.AXUIElementCreateSystemWide(), float(x), float(y), None)
    if err != 0 or el is None:
        return None
    err, pid = AS.AXUIElementGetPid(el, None)
    if err != 0 or pid == os.getpid():
        return None
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    name = str(app.localizedName()) if app is not None else ""
    if name in windows.SKIP_APPS:
        return None
    win = el if windows._attr(el, "AXRole") == "AXWindow" else windows._attr(el, "AXWindow")
    if win is None or windows._attr(win, "AXSubrole") not in ("AXStandardWindow", "AXDialog", None):
        return None
    if windows._attr(win, "AXFullScreen"):
        return None
    return win, int(pid), name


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


class HandMode:
    """The camera loop. start() and stop() from any thread; on_note(text) tells the user things out loud."""

    def __init__(self, on_note=None):
        self.on_note = on_note or (lambda s: None)
        self.session = None
        self._delegate = None
        self._queue = None
        self._busy = False
        self._gesture: Gesture | None = None
        self._held = None          # (window, offset_x, offset_y, app name) while grabbed
        self._last_hand = 0.0
        self._last_move = 0.0
        self.moved: list[str] = []

    @property
    def on(self) -> bool:
        return self.session is not None

    def start(self) -> str:
        if self.on:
            return "Hand mode is already on: close your hand over a window to grab it, open it to let go."
        why = camera_ready()
        if why:
            return why
        import AVFoundation as AV
        import dispatch
        from AppKit import NSScreen

        f = NSScreen.screens()[0].frame()  # the whole main display, menu bar included
        self._gesture = Gesture((0.0, 0.0, float(f.size.width), float(f.size.height)))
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
        self.session = s
        self._last_hand = time.monotonic()
        s.startRunning()
        threading.Thread(target=self._watch_idle, daemon=True).start()
        return ("Hand mode is on. Hold your open hand up to the camera to move the pointer, close it over a "
                "window to grab it, move, and open your hand to drop it.")

    def stop(self, why: str = "") -> str:
        s, self.session = self.session, None
        if s is None:
            return "Hand mode is off."
        self._release()
        try:
            s.stopRunning()
        except Exception:
            pass
        n = len(self.moved)
        self.moved = []
        return "Hand mode is off" + (f" ({why})" if why else "") + (f"; you moved {n} window(s)." if n else ".")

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
            now = time.monotonic()
            if pts:
                self._last_hand = now
            for ev in self._gesture.feed(pts, now) if self._gesture else []:
                self._act(ev)
        except Exception:
            pass
        finally:
            self._busy = False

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

    def _act(self, ev) -> None:
        import Quartz as Q

        from . import uiax, windows

        kind, x, y = ev[0], float(ev[1]), float(ev[2])
        now = time.monotonic()
        if kind in ("move", "drag"):
            if now - self._last_move < 1 / 40:
                return
            self._last_move = now
            e = Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, Q.CGPointMake(x, y), Q.kCGMouseButtonLeft)
            Q.CGEventPost(Q.kCGHIDEventTap, uiax._tag(e))
            if kind == "drag" and self._held is not None:
                w, dx, dy, _ = self._held
                windows.move_to(w, x - dx, y - dy)
        elif kind == "grab":
            hit = _window_at(x, y)
            if hit is None:
                return
            w, pid, name = hit
            r = windows._frame(w)
            if r is None:
                return
            self._held = (w, x - r[0], y - r[1], name)
            from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication

            windows._ax().AXUIElementPerformAction(w, "AXRaise")
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None:
                app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        elif kind == "drop":
            self._release()

    def _release(self) -> None:
        if self._held is not None:
            self.moved.append(self._held[3])
        self._held = None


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
