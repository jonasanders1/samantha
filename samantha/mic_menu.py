"""The "Mic sensitivity" item in Samantha's menu: a 5-step slider and a live level meter.

The meter shows what the mic hears right now (the bar), the room's background (the grey part) and the line a
voice has to reach at the chosen sensitivity. Talk normally and look: your voice should go well past the line,
the TV or the room should stay under it. Main thread only.
"""

from __future__ import annotations

from typing import Callable

import objc
from AppKit import (NSBezierPath, NSColor, NSFont, NSMakeRect, NSRunLoop, NSRunLoopCommonModes, NSSlider,
                    NSTextField, NSTimer, NSView)
from Foundation import NSObject

from .sensitivity import SENS, STEPS

W, H = 300, 116
LO, HI = -75.0, -10.0  # meter range, dBFS


def _x(v: float, w: float) -> float:
    return max(0.0, min(1.0, (v - LO) / (HI - LO))) * w


class SamMicMeter(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(SamMicMeter, self).initWithFrame_(frame)
        self.shown = -90.0
        return self

    def drawRect_(self, rect):
        b = self.bounds()
        w, h = b.size.width, b.size.height
        NSColor.quaternaryLabelColor().setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, w, h), 3, 3).fill()
        lv = SENS.level
        self.shown = lv if lv > self.shown else self.shown - 1.5  # quick up, smooth down
        line = SENS.bar()
        over = line > -90 and self.shown >= line or line <= -90 and self.shown > SENS.floor + 6
        (NSColor.systemGreenColor() if over else NSColor.secondaryLabelColor()).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, _x(self.shown, w), h), 3, 3).fill()
        NSColor.tertiaryLabelColor().setFill()  # the background level
        NSBezierPath.fillRect_(NSMakeRect(_x(SENS.floor, w) - 1, 0, 2, h))
        if line > -90:
            NSColor.systemRedColor().setFill()
            NSBezierPath.fillRect_(NSMakeRect(_x(line, w) - 1.5, -2, 3, h + 4))


class SamMicTarget(NSObject):
    def initWithCallback_(self, cb):
        self = objc.super(SamMicTarget, self).init()
        self.cb = cb
        return self

    def changed_(self, sender):
        self.cb(int(round(sender.doubleValue())))

    def tick_(self, timer):
        self.cb(None)


class SamMicView(NSView):
    def isFlipped(self):
        return True

    def viewDidMoveToWindow(self):
        on = self.window() is not None  # the menu opened (or closed)
        if self.on_open:
            try:
                self.on_open(on)
            except Exception as e:  # noqa: BLE001
                print(f"[menu] meter: {e}", flush=True)


def _label(text: str, size: float, frame, grey: bool = False):
    t = NSTextField.labelWithString_(text)
    t.setFont_(NSFont.systemFontOfSize_(size))
    if grey:
        t.setTextColor_(NSColor.secondaryLabelColor())
    t.setFrame_(frame)
    return t


class MicMenu:
    """menu_view(): the NSView for an NSMenuItem. on_change(step) when the slider moves (1-5).
    on_open(bool): the menu opened/closed (open a mic stream for the meter if nothing is listening)."""

    def __init__(self, on_change: Callable[[int], None], on_open: Callable[[bool], None] | None = None):
        self.on_change = on_change
        self.target = SamMicTarget.alloc().initWithCallback_(self._event)
        v = SamMicView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        v.on_open = on_open
        self.title = _label("", 13, NSMakeRect(18, 4, W - 30, 18))
        s = NSSlider.alloc().initWithFrame_(NSMakeRect(16, 26, W - 32, 24))
        s.setMinValue_(1)
        s.setMaxValue_(5)
        s.setNumberOfTickMarks_(5)
        s.setAllowsTickMarkValuesOnly_(True)
        s.setContinuous_(True)
        s.setTarget_(self.target)
        s.setAction_("changed:")
        self.slider = s
        ends = _label("More sensitive", 10, NSMakeRect(18, 50, 120, 14), grey=True)
        right = _label("Close voice only", 10, NSMakeRect(W - 118, 50, 100, 14), grey=True)
        right.setAlignment_(2)  # right
        self.meter = SamMicMeter.alloc().initWithFrame_(NSMakeRect(18, 70, W - 36, 8))
        self.caption = _label("", 10, NSMakeRect(18, 82, W - 30, 30), grey=True)
        self.caption.setMaximumNumberOfLines_(2)
        for x in (self.title, s, ends, right, self.meter, self.caption):
            v.addSubview_(x)
        self.view = v
        self.refresh()
        t = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.08, self.target, "tick:", None, True)
        NSRunLoop.currentRunLoop().addTimer_forMode_(t, NSRunLoopCommonModes)  # also while the menu is open
        self.timer = t

    def _event(self, step: int | None) -> None:
        if step is not None:
            if SENS.auto or step != SENS.step:
                self.on_change(step)
            self.refresh()
        elif self.view.window() is not None:
            self.meter.setNeedsDisplay_(True)
            self._caption()

    def refresh(self) -> None:
        self.slider.setDoubleValue_(SENS.step)
        self.slider.setEnabled_(not SENS.auto)
        p = SENS.profile()
        self.title.setStringValue_(f"Mic sensitivity: {p.label}")
        self._caption()

    def _caption(self) -> None:
        line = SENS.bar()
        if line > -90:
            text = f"Now {SENS.level:.0f} dB · room {SENS.floor:.0f} dB\nYour voice has to pass the red line ({line:.0f} dB)"
        else:
            text = f"Now {SENS.level:.0f} dB · room {SENS.floor:.0f} dB\nNo level limit at this step"
        self.caption.setStringValue_(text)


def labels() -> list[str]:
    return [STEPS[i][0] for i in sorted(STEPS)]
