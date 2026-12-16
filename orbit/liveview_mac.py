"""Live view on the Mac: the camera, Apple's Vision and the window (orbit/liveview.py has the logic and tests).

Why its own window and not drawings on FaceTime's preview: another app's preview can be any size, moved,
cropped, mirrored or not, and covered at any time, so lining up with it would be guesswork. Our own small
always-on-top window shows the same camera through AVCaptureVideoPreviewLayer (drawn by the GPU, no frame
copies) mirrored like a selfie, with an unmirrored overlay view on top, so a label is exactly where the
numbers say and reads the right way round.

Privacy: frames go from the camera to Vision on this Mac and are dropped right after; none is kept, written,
logged or sent. Only the derived numbers (liveview.Frame: face box, hand joints) leave this module. Vision runs
at most liveview.FPS times a second on 640x480 frames, and the window only redraws when something moved.
The camera needs NSCameraUsageDescription in Orbit.app's Info.plist (scripts/build_app.sh) and the Camera
permission, like hand mode.
"""

from __future__ import annotations

import threading
import time

from . import liveview as L
from .hands import FINGERS

_JOINTS = {"Wrist": "VNHumanHandPoseObservationJointNameWrist"}
for _t in ("CMC", "MP", "IP", "Tip"):
    _JOINTS[f"Thumb{_t}"] = f"VNHumanHandPoseObservationJointNameThumb{_t}"
for _f in FINGERS:
    for _t in ("MCP", "PIP", "DIP", "Tip"):
        _JOINTS[f"{_f}{_t}"] = f"VNHumanHandPoseObservationJointName{_f}{_t}"

WIN_W, WIN_H = 480.0, 360.0   # the camera picture is 4:3 (640x480): the window keeps that shape


def camera_ready() -> str:
    from .hands import camera_ready as ready

    return ready("live view")


def _main(fn, wait: float = 3.0):
    """Run fn on the main thread (AppKit) and return what it returns."""
    from Foundation import NSThread

    if NSThread.isMainThread():
        return fn()
    from PyObjCTools import AppHelper

    box: dict = {}
    done = threading.Event()

    def go():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e
        done.set()

    AppHelper.callAfter(go)
    if not done.wait(wait):
        raise RuntimeError("Orbit's window loop didn't answer (is Orbit running as the menu bar app?)")
    if "e" in box:
        raise box["e"]
    return box.get("v")


# -- the camera ---------------------------------------------------------------------------------------------------
_cls: list = []


def _frames_class():
    if not _cls:
        import AVFoundation  # noqa: F401  (registers the delegate protocol)
        import objc
        from Foundation import NSObject

        proto = objc.protocolNamed("AVCaptureVideoDataOutputSampleBufferDelegate")

        class OrbitLiveFrames(NSObject, protocols=[proto]):
            owner = None

            def captureOutput_didOutputSampleBuffer_fromConnection_(self, out, buf, conn):
                if self.owner is not None:
                    self.owner._frame(buf)

        _cls.append(OrbitLiveFrames)
    return _cls[0]


class Camera:
    """The camera at 640x480; each frame (at most FPS a second) goes through Vision and on as a liveview.Frame."""

    def __init__(self, on_frame, window=None, fps: float = L.FPS):
        import AVFoundation as AV
        import dispatch

        self.on_frame = on_frame
        self.every = 1.0 / fps
        self._last = 0.0
        self._busy = False
        dev = AV.AVCaptureDevice.defaultDeviceWithMediaType_(AV.AVMediaTypeVideo)
        if dev is None:
            raise RuntimeError("I can't find a camera")
        inp, err = AV.AVCaptureDeviceInput.deviceInputWithDevice_error_(dev, None)
        if inp is None:
            raise RuntimeError(str(err))
        s = AV.AVCaptureSession.alloc().init()
        s.setSessionPreset_(AV.AVCaptureSessionPreset640x480)
        s.addInput_(inp)
        out = AV.AVCaptureVideoDataOutput.alloc().init()
        out.setAlwaysDiscardsLateVideoFrames_(True)
        self._delegate = _frames_class().alloc().init()
        self._delegate.owner = self
        self._queue = dispatch.dispatch_queue_create(b"orbit.liveview", None)
        out.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        s.addOutput_(out)
        self.session = s
        if window is not None:
            window.attach(s)
        s.startRunning()

    def stop(self) -> None:
        s, self.session = self.session, None
        if self._delegate is not None:
            self._delegate.owner = None
        if s is not None:
            s.stopRunning()

    def _frame(self, buf) -> None:
        now = time.monotonic()
        if self._busy or self.session is None or now - self._last < self.every:
            return
        self._busy, self._last = True, now
        try:
            frame = analyse(buf)
            if frame is not None:
                self.on_frame(frame, now)
        except Exception as e:  # noqa: BLE001
            print(f"[liveview] frame: {e!r}", flush=True)   # never the frame itself
        finally:
            self._busy = False


def analyse(buf) -> L.Frame | None:
    """Faces and hands in one camera frame, as numbers (the frame itself isn't kept)."""
    import CoreMedia as CM
    import Vision as V

    pix = CM.CMSampleBufferGetImageBuffer(buf)
    if pix is None:
        return None
    hands_req = V.VNDetectHumanHandPoseRequest.alloc().init()
    hands_req.setMaximumHandCount_(2)
    face_req = V.VNDetectFaceRectanglesRequest.alloc().init()
    handler = V.VNImageRequestHandler.alloc().initWithCVPixelBuffer_options_(pix, None)
    ok, _ = handler.performRequests_error_([hands_req, face_req], None)
    if not ok:
        return None
    frame = L.Frame()
    for obs in face_req.results() or []:
        b = obs.boundingBox()
        roll = obs.roll() if hasattr(obs, "roll") else None
        frame.faces.append(L.FaceObs((float(b.origin.x), float(b.origin.y), float(b.size.width),
                                      float(b.size.height)), float(roll) if roll is not None else None))
    for obs in hands_req.results() or []:
        pts = {}
        for key, jn in _JOINTS.items():
            try:
                p, _ = obs.recognizedPointForJointName_error_(getattr(V, jn), None)
            except Exception:  # a joint Vision didn't find
                continue
            if p is not None and p.confidence() > 0.3:
                loc = p.location()
                pts[key] = (float(loc.x), float(loc.y))
        try:
            chi = {-1: "left", 1: "right"}.get(int(obs.chirality()))
        except Exception:
            chi = None
        if pts:
            frame.hands.append(L.HandObs(pts, chi))
    return frame


# -- the window -----------------------------------------------------------------------------------------------------
_view_cls: list = []


def _classes():
    if not _view_cls:
        from AppKit import NSPanel, NSView
        from Foundation import NSObject

        class OrbitLiveOverlay(NSView):
            items: list = []

            def isFlipped(self):
                return True

            def drawRect_(self, rect):
                b = self.bounds()
                try:
                    draw_all(list(self.items), b.size.width, b.size.height)
                except Exception as e:  # noqa: BLE001
                    print(f"[liveview] draw: {e!r}", flush=True)

        class OrbitLivePanel(NSPanel):
            def cancelOperation_(self, sender):  # Esc while the window has the keyboard
                self.performClose_(sender)

        class OrbitLiveWindowDelegate(NSObject):
            on_close = None

            def windowWillClose_(self, note):
                cb, self.on_close = self.on_close, None
                if cb is not None:
                    threading.Thread(target=cb, daemon=True).start()   # stops the camera off the main thread

        _view_cls.extend([OrbitLiveOverlay, OrbitLivePanel, OrbitLiveWindowDelegate])
    return _view_cls


class Window:
    """A small always-on-top window, top right of the main screen: the camera mirrored, the overlay on top. Its
    close button (and Esc in it) calls on_close, which turns the live view off."""

    def __init__(self, on_close=None):
        self.on_close = on_close
        self.win = None
        self.overlay = None
        self.preview = None
        self.delegate = None
        _main(self._make)

    def _make(self) -> None:
        from AppKit import (NSBackingStoreBuffered, NSFloatingWindowLevel, NSScreen, NSView,
                            NSViewHeightSizable, NSViewWidthSizable, NSWindowCollectionBehaviorCanJoinAllSpaces,
                            NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskClosable,
                            NSWindowStyleMaskNonactivatingPanel, NSWindowStyleMaskResizable,
                            NSWindowStyleMaskTitled, NSWindowStyleMaskUtilityWindow)
        from Foundation import NSMakeRect, NSMakeSize

        Overlay, Panel, Delegate = _classes()
        vis = NSScreen.mainScreen().visibleFrame()
        x = vis.origin.x + vis.size.width - WIN_W - 24
        y = vis.origin.y + vis.size.height - WIN_H - 24
        style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
                 | NSWindowStyleMaskUtilityWindow | NSWindowStyleMaskNonactivatingPanel)
        win = Panel.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(x, y, WIN_W, WIN_H), style,
                                                                       NSBackingStoreBuffered, False)
        win.setTitle_("Orbit live view · Esc to close")
        win.setLevel_(NSFloatingWindowLevel)
        win.setHidesOnDeactivate_(False)
        win.setReleasedWhenClosed_(False)
        win.setContentAspectRatio_(NSMakeSize(4, 3))
        win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                   | NSWindowCollectionBehaviorFullScreenAuxiliary)
        self.delegate = Delegate.alloc().init()
        self.delegate.on_close = self._closed
        win.setDelegate_(self.delegate)
        content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIN_W, WIN_H))
        content.setWantsLayer_(True)
        from Quartz import CGColorCreateGenericRGB

        content.layer().setBackgroundColor_(CGColorCreateGenericRGB(0.08, 0.08, 0.08, 1.0))
        overlay = Overlay.alloc().initWithFrame_(NSMakeRect(0, 0, WIN_W, WIN_H))
        overlay.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        overlay.setWantsLayer_(True)
        content.addSubview_(overlay)
        win.setContentView_(content)
        win.orderFrontRegardless()
        self.win, self.overlay = win, overlay

    def _closed(self) -> None:
        cb, self.on_close = self.on_close, None
        if cb is not None:
            cb()

    def attach(self, session) -> None:
        """Show this capture session's picture, mirrored like a selfie, under the overlay."""
        def go():
            import AVFoundation as AV
            from Quartz import kCALayerHeightSizable, kCALayerWidthSizable

            layer = AV.AVCaptureVideoPreviewLayer.layerWithSession_(session)
            layer.setVideoGravity_(AV.AVLayerVideoGravityResizeAspectFill)
            conn = layer.connection()
            if conn is not None and conn.isVideoMirroringSupported():
                conn.setAutomaticallyAdjustsVideoMirroring_(False)
                conn.setVideoMirrored_(True)
            content = self.win.contentView()
            layer.setFrame_(content.bounds())
            layer.setAutoresizingMask_(kCALayerWidthSizable | kCALayerHeightSizable)
            content.layer().insertSublayer_atIndex_(layer, 0)
            self.preview = layer
        _main(go)

    def show(self, drawn: list) -> None:
        from PyObjCTools import AppHelper

        def go():
            if self.overlay is not None:
                self.overlay.items = drawn
                self.overlay.setNeedsDisplay_(True)
        AppHelper.callAfter(go)

    def close(self) -> None:
        self.on_close = None   # closing it ourselves: the live view already knows

        def go():
            win, self.win = self.win, None
            if self.preview is not None:
                self.preview.setSession_(None)
                self.preview.removeFromSuperlayer()
                self.preview = None
            if self.delegate is not None:
                self.delegate.on_close = None
            if win is not None:
                win.setDelegate_(None)
                win.close()
        try:
            _main(go)
        except Exception:  # noqa: BLE001
            pass


# -- drawing (main thread, flipped view: y down) ---------------------------------------------------------------------
def _c(name_or_hex: str, alpha: float = 1.0, default: str = "text"):
    from . import brand
    from .guide import COLORS

    name = name_or_hex or default
    return brand.color(COLORS.get(name, name), alpha)


def draw_all(items: list, w: float, h: float) -> None:
    for d in items:
        if d.kind == "shape":
            _shape(d, w, h)
    for d in items:
        if d.kind == "prop":
            _prop(d, w, h)
    for d in items:   # text on top of everything
        if d.kind == "text" and d.text:
            _label(d, w, h)


def _label(d, w: float, h: float) -> None:
    from AppKit import (NSBezierPath, NSFontAttributeName, NSForegroundColorAttributeName, NSMakeRect,
                        NSShadow, NSShadowAttributeName)
    from Foundation import NSString

    from . import brand

    k = w / WIN_W
    size = d.size * k
    attrs = {NSFontAttributeName: brand.font(size, "semibold" if d.bold else "regular"),
             NSForegroundColorAttributeName: _c(d.color)}
    plain = d.background == "none"
    if plain:   # no pill: a soft shadow keeps it readable on any background
        sh = NSShadow.alloc().init()
        sh.setShadowBlurRadius_(4 * k)
        sh.setShadowOffset_((0, -1))
        sh.setShadowColor_(_c("#000000", 0.8))
        attrs[NSShadowAttributeName] = sh
    t = NSString.stringWithString_(d.text)
    sz = t.sizeWithAttributes_(attrs)
    pad_x, pad_y, dot = size * 0.6, size * 0.25, (0 if plain else size * 0.45)
    bw, bh = sz.width + 2 * pad_x + dot, sz.height + 2 * pad_y
    x, y = d.x * w - bw / 2, d.y * h
    gap = 6 * k
    y = y - bh - gap if d.align == "above" else y + gap if d.align == "below" else y - bh / 2
    x, y = min(max(x, 4), w - bw - 4), min(max(y, 4), h - bh - 4)   # always fully in the window
    if not plain:
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, bw, bh), bh / 2, bh / 2)
        _c(d.background or "card", 0.88).setFill()
        path.fill()
        _c("accent").setFill()   # Orbit's mark, like every label it draws
        r = size * 0.3
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + pad_x * 0.8, y + bh / 2 - r / 2, r, r)).fill()
    t.drawAtPoint_withAttributes_((x + pad_x + dot, y + pad_y), attrs)


def _shape(d, w: float, h: float) -> None:
    from AppKit import NSBezierPath, NSMakeRect

    k = w / WIN_W
    col = d.color or "accent"
    if d.what == "dot" or d.box is None:
        r = max(4.0, d.size * k / 3) * d.scale
        _c(col).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(d.x * w - r, d.y * h - r, 2 * r, 2 * r)).fill()
        return
    bx, by, bw, bh = d.box[0] * w, d.box[1] * h, d.box[2] * w, d.box[3] * h
    grow = (d.scale - 1) / 2 + 0.08
    r = NSMakeRect(bx - bw * grow, by - bh * grow, bw * (1 + 2 * grow), bh * (1 + 2 * grow))
    path = (NSBezierPath.bezierPathWithOvalInRect_(r) if d.what == "circle"
            else NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 10 * k, 10 * k))
    path.setLineWidth_(3 * k)
    _c(col, 0.95).setStroke()
    path.stroke()


def _poly(pts, fill, stroke=None, width=0.0):
    from AppKit import NSBezierPath

    p = NSBezierPath.bezierPath()
    p.moveToPoint_(pts[0])
    for q in pts[1:]:
        p.lineToPoint_(q)
    p.closePath()
    fill.setFill()
    p.fill()
    if stroke is not None:
        p.setLineWidth_(width)
        stroke.setStroke()
        p.stroke()


def _oval(cx, cy, rx, ry, fill=None, stroke=None, width=0.0):
    from AppKit import NSBezierPath, NSMakeRect

    p = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - rx, cy - ry, 2 * rx, 2 * ry))
    if fill is not None:
        fill.setFill()
        p.fill()
    if stroke is not None:
        p.setLineWidth_(width)
        stroke.setStroke()
        p.stroke()


def _prop(d, w: float, h: float) -> None:
    """A prop fitted to the face (or hand) box, tilted with the head."""
    from AppKit import NSAffineTransform, NSBezierPath, NSGraphicsContext, NSMakeRect

    if d.box is None:
        return
    fx, fy, fw, fh = d.box[0] * w, d.box[1] * h, d.box[2] * w, d.box[3] * h
    cx = fx + fw / 2
    s = d.scale
    ctx = NSGraphicsContext.currentContext()
    ctx.saveGraphicsState()
    if d.roll:
        t = NSAffineTransform.transform()
        t.translateXBy_yBy_(cx, fy + fh / 2)
        t.rotateByRadians_(d.roll)
        t.translateXBy_yBy_(-cx, -(fy + fh / 2))
        t.concat()
    k = fw * s
    what = d.what
    if what == "party_hat":
        base, top = fy + fh * 0.06, fy + fh * 0.06 - k * 0.95
        _poly([(cx - k * 0.34, base), (cx + k * 0.34, base), (cx, top)], _c(d.color or "accent"),
              _c("#ffffff", 0.9), 2.0)
        for i in (1, 2, 3):   # stripes
            f = i / 4
            yy = base + (top - base) * f
            half = k * 0.34 * (1 - f)
            _poly([(cx - half, yy), (cx + half, yy), (cx + half * 0.8, yy - k * 0.06),
                   (cx - half * 0.8, yy - k * 0.06)], _c("yellow", 0.9))
        _oval(cx, top, k * 0.07, k * 0.07, _c("#ffffff"))
    elif what == "top_hat":
        brim = fy + fh * 0.04
        _poly([(cx - k * 0.55, brim), (cx + k * 0.55, brim), (cx + k * 0.55, brim - k * 0.08),
               (cx - k * 0.55, brim - k * 0.08)], _c(d.color or "#111111"))
        _poly([(cx - k * 0.33, brim - k * 0.08), (cx + k * 0.33, brim - k * 0.08), (cx + k * 0.30, brim - k * 0.75),
               (cx - k * 0.30, brim - k * 0.75)], _c(d.color or "#111111"))
        _poly([(cx - k * 0.33, brim - k * 0.08), (cx + k * 0.33, brim - k * 0.08), (cx + k * 0.325, brim - k * 0.2),
               (cx - k * 0.325, brim - k * 0.2)], _c("red"))
    elif what == "crown":
        base, tall = fy + fh * 0.04, k * 0.42
        xs = [cx - k * 0.42 + i * k * 0.21 for i in range(5)]
        pts = [(xs[0], base)]
        for i, xx in enumerate(xs):
            pts.append((xx, base - (tall if i % 2 == 0 else tall * 0.55)))
        pts.append((xs[-1], base))
        _poly(pts, _c(d.color or "#f2c94c"), _c("#b8860b"), 2.0)
        for i, xx in enumerate(xs[1:-1]):
            _oval(xx, base - tall * 0.22, k * 0.035, k * 0.035, _c(("red", "blue", "green")[i % 3]))
    elif what == "halo":
        _oval(cx, fy - k * 0.18, k * 0.4, k * 0.09, None, _c(d.color or "yellow", 0.95), max(3.0, k * 0.05))
    elif what in ("sunglasses", "glasses"):
        ey, lw, lh = fy + fh * 0.4, k * 0.34, fh * 0.2 * s
        for side in (-1, 1):
            lx = cx + side * k * 0.2 - lw / 2
            p = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(lx, ey - lh / 2, lw, lh),
                                                                       lh * 0.35, lh * 0.35)
            if what == "sunglasses":
                _c(d.color or "#111111", 0.92).setFill()
                p.fill()
            p.setLineWidth_(max(2.0, k * 0.025))
            _c("#000000" if what == "sunglasses" else (d.color or "#222222")).setStroke()
            p.stroke()
        bridge = NSBezierPath.bezierPath()
        bridge.moveToPoint_((cx - k * 0.03, ey - lh * 0.15))
        bridge.lineToPoint_((cx + k * 0.03, ey - lh * 0.15))
        bridge.setLineWidth_(max(2.0, k * 0.025))
        _c("#000000").setStroke()
        bridge.stroke()
    elif what == "mustache":
        my, mw = fy + fh * 0.72, k * 0.22
        for side in (-1, 1):
            p = NSBezierPath.bezierPath()
            p.moveToPoint_((cx, my))
            p.curveToPoint_controlPoint1_controlPoint2_((cx + side * mw * 1.15, my - mw * 0.1),
                                                        (cx + side * mw * 0.3, my - mw * 0.45),
                                                        (cx + side * mw * 0.9, my - mw * 0.5))
            p.curveToPoint_controlPoint1_controlPoint2_((cx, my + mw * 0.12), (cx + side * mw * 0.8, my + mw * 0.3),
                                                        (cx + side * mw * 0.3, my + mw * 0.25))
            _c(d.color or "#3b2416").setFill()
            p.fill()
    elif what == "clown_nose":
        _oval(cx, fy + fh * 0.6, k * 0.09, k * 0.09, _c(d.color or "#e53935"))
        _oval(cx - k * 0.03, fy + fh * 0.6 - k * 0.03, k * 0.025, k * 0.025, _c("#ffffff", 0.7))
    ctx.restoreGraphicsState()
