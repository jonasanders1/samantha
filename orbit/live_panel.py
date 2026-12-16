"""The live window (bottom centre): your words while you speak, then Orbit's status and its reply as it
says it. Floats over everything on every Space and never takes focus, except while you type to it
(Cmd+Shift+Space turns the "You" line into a text field). Main thread only; `show(state)` on every change and
`tick()` ~8x a second (timer, bars, fade)."""
from __future__ import annotations

import math
import time
from typing import Callable

import objc
from Foundation import NSObject
from AppKit import (NSAttributedString, NSBackingStoreBuffered, NSBezierPath, NSColor, NSEvent,
                    NSFloatingWindowLevel, NSFontAttributeName, NSForegroundColorAttributeName,
                    NSMakeRect, NSMutableAttributedString, NSPanel, NSScreen, NSTextField, NSView,
                    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel)

from . import brand
from .brand import color, font
from .live import LiveState

W = 520
PAD_X, PAD_TOP, PAD_BOTTOM = 20, 18, 14
EDGE = 18           # transparent margin around the card (shadow)
TEXT_W = W - 2 * PAD_X
LINGER_S = 90.0  # a finished answer stays this long (or until you act: a new request, Esc)
MAX_CHARS = 280     # ~6 lines: older words scroll off the top
# The "You" line, spoken or typed, in every state: one size and line height, so nothing jumps when you switch
# between talking and typing, or when what you said is sent.
YOU_SIZE = 15.0
YOU_LINE_H = 20.0
YOU_MAX_LINES = 6   # a long typed message scrolls inside the field beyond this


class SamLiveCard(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(SamLiveCard, self).initWithFrame_(frame)
        self.on_click = None
        return self

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        b = self.bounds()
        r = NSMakeRect(EDGE + 0.5, EDGE + 0.5, b.size.width - 2 * EDGE - 1, b.size.height - 2 * EDGE - 1)
        p = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 20, 20)
        color("card").setFill()
        p.fill()
        color("border").setStroke()
        p.setLineWidth_(1)
        p.stroke()

    def mouseUp_(self, e):
        if self.on_click:
            self.on_click()


class SamLiveBars(NSView):
    """12 small bars: follow the mic while listening, a slow grey ripple while thinking, a lively orange
    pattern while speaking."""

    def initWithFrame_(self, frame):
        self = objc.super(SamLiveBars, self).initWithFrame_(frame)
        self.mode, self.level, self.phase, self.effort = "listening", 0.0, 0.0, "easy"
        self.history = [0.0] * 12
        return self

    def isFlipped(self):
        return True

    @objc.python_method
    def step(self, mode: str, level: float) -> None:
        speed = {"easy": 0.18, "normal": 0.32, "hard": 0.5}.get(self.effort, 0.18)  # harder work, faster ripple
        self.mode, self.phase = mode, self.phase + (speed if mode == "thinking" else 0.6)
        if mode == "listening":
            self.history = self.history[1:] + [min(1.0, (level * 9) ** 0.6)]
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        h = self.bounds().size.height
        for i in range(12):
            if self.mode == "listening":
                k = 0.18 + 0.82 * self.history[i]
                c = color("accent")
            elif self.mode == "thinking":
                amp = {"easy": 0.2, "normal": 0.35, "hard": 0.55}.get(self.effort, 0.2)
                k = 0.25 + amp * (1 + math.sin(self.phase - i * 0.5)) / 2
                c = color("accent" if self.effort == "hard" else "idle")
            else:
                k = 0.3 + 0.6 * (0.5 + 0.5 * math.sin(self.phase * 0.9 + i * 1.7)) * (0.6 + 0.4 * math.sin(i))
                c = color("accent")
            bh = max(4.0, h * min(1.0, abs(k)))
            c.setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(i * 7, (h - bh) / 2, 4, bh), 2, 2).fill()


class SamLiveLogo(NSView):
    def drawRect_(self, rect):
        brand.draw_bars(self.bounds().size.width, color("accent"))


class SamLivePanel(NSPanel):
    def canBecomeKeyWindow(self):
        return bool(getattr(self, "typing", False))  # only while you type to it

    def cancelOperation_(self, sender):  # Esc while typing
        cb = getattr(self, "on_escape", None)
        if cb:
            cb()


class _SendTarget(NSObject):
    def send_(self, sender):
        if self.on_send:
            self.on_send()

    def controlTextDidChange_(self, note):
        cb = getattr(self, "on_change", None)
        if cb:
            cb()


def you_paragraph():
    """The "You" line's paragraph style: fixed line height, wrapping at word boundaries."""
    from AppKit import NSLineBreakByWordWrapping, NSMutableParagraphStyle

    ps = NSMutableParagraphStyle.alloc().init()
    ps.setMinimumLineHeight_(YOU_LINE_H)
    ps.setMaximumLineHeight_(YOU_LINE_H)
    ps.setLineBreakMode_(NSLineBreakByWordWrapping)
    return ps


def you_attrs(tint: str = "text") -> dict:
    """Font, colour and paragraph of the "You" line: the same for spoken and typed words."""
    from AppKit import NSParagraphStyleAttributeName

    return {NSFontAttributeName: font(YOU_SIZE), NSForegroundColorAttributeName: color(tint),
            NSParagraphStyleAttributeName: you_paragraph()}


def you_height(text: str, max_lines: int | None = None) -> float:
    """Height of the "You" line for text wrapped at TEXT_W (at least one line, at most max_lines)."""
    from AppKit import NSStringDrawingUsesLineFragmentOrigin

    a = NSAttributedString.alloc().initWithString_attributes_(text or " ", you_attrs())
    h = a.boundingRectWithSize_options_((TEXT_W - 4, 1e5), NSStringDrawingUsesLineFragmentOrigin).size.height
    lines = max(1, round(h / YOU_LINE_H))
    if max_lines:
        lines = min(lines, max_lines)
    return lines * YOU_LINE_H


def _input_field():
    from AppKit import NSFocusRingTypeNone, NSLineBreakByWordWrapping

    f = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, TEXT_W, YOU_LINE_H))
    f.setBezeled_(False)
    f.setBordered_(False)
    f.setDrawsBackground_(False)
    f.setFocusRingType_(NSFocusRingTypeNone)
    f.setFont_(font(YOU_SIZE))
    f.setTextColor_(color("text"))
    f.setPlaceholderAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
        "Type to Orbit…", you_attrs("hint")))
    # wrap and grow line by line like the spoken line (Return still sends: it's the field's action)
    f.cell().setScrollable_(False)
    f.cell().setWraps_(True)
    f.cell().setLineBreakMode_(NSLineBreakByWordWrapping)
    f.cell().setUsesSingleLineMode_(False)
    f.setMaximumNumberOfLines_(0)
    f.setPreferredMaxLayoutWidth_(TEXT_W)
    return f


def _style_editor(editor) -> None:
    """The field editor types with the "You" line's font, colour and line height."""
    if editor is None:
        return
    attrs = you_attrs("text")
    try:
        editor.setDefaultParagraphStyle_(you_paragraph())
        editor.setTypingAttributes_(attrs)
        ts = editor.textStorage()
        if ts is not None and ts.length():
            ts.setAttributes_range_(attrs, (0, ts.length()))
    except Exception:
        pass


def _label(size=12, weight="regular", tint="secondary", lines=1, width=TEXT_W):
    t = NSTextField.wrappingLabelWithString_("") if lines != 1 else NSTextField.labelWithString_("")
    t.setFont_(font(size, weight))
    t.setTextColor_(color(tint))
    t.setSelectable_(False)
    if lines != 1:
        t.setPreferredMaxLayoutWidth_(width)
        t.setMaximumNumberOfLines_(lines)
    return t


def _caps(text: str, tint: str):
    t = _label(11, "semibold", tint)
    t.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font(11, "semibold"), NSForegroundColorAttributeName: color(tint),
               "NSKern": 0.9}))
    return t


def _tail(text: str, limit: int = MAX_CHARS) -> str:
    return text if len(text) <= limit else "…" + text[-limit:].split(" ", 1)[-1]


def you_text(state: LiveState, size: float = YOU_SIZE):
    """Settled words white, the newest words grey, an orange caret while listening. Long text keeps its end."""
    words = state.you.split()
    settled, fresh = words[:state.stable_words], words[state.stable_words:]
    limit = MAX_CHARS if state.mode == "listening" else 220
    cut = False
    while len(" ".join(settled + fresh)) > limit and (settled or fresh):
        (settled or fresh).pop(0)
        cut = True
    s = NSMutableAttributedString.alloc().init()

    def add(t, tint):
        a = you_attrs(tint)
        a[NSFontAttributeName] = font(size)
        s.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(t, a))
    if state.mode != "listening":
        add(("… " if cut else "") + " ".join(settled + fresh), "secondary2")
        return s
    add(("… " if cut else "") + " ".join(settled), "text")
    if fresh:
        add((" " if settled else "") + " ".join(fresh), "#8f8b85")
    add("▏" if not words else " ▏", "accent")
    return s


class LivePanel:
    def __init__(self, on_open: Callable[[str], None] | None = None):
        self.on_open = on_open or (lambda text: None)
        self.state = LiveState()
        self.win = SamLivePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W + 2 * EDGE, 200), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        self.win.setOpaque_(False)
        self.win.setBackgroundColor_(NSColor.clearColor())
        self.win.setHasShadow_(True)
        self.win.setLevel_(NSFloatingWindowLevel + 1)
        self.win.setHidesOnDeactivate_(False)
        self.win.setReleasedWhenClosed_(False)
        self.win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                        | NSWindowCollectionBehaviorFullScreenAuxiliary
                                        | NSWindowCollectionBehaviorStationary)
        self.win.setAlphaValue_(0.0)
        self.card = SamLiveCard.alloc().initWithFrame_(NSMakeRect(0, 0, W + 2 * EDGE, 200))
        self.card.on_click = lambda: self.on_open(" ".join(self.state.reply))
        self.win.setContentView_(self.card)
        self.you_label = _caps("YOU", "hint")
        self.you = _label(YOU_SIZE, lines=0)
        self.reply_label = _caps("ORBIT", "accent")
        self.reply = _label(17, lines=0)
        self.logo = SamLiveLogo.alloc().initWithFrame_(NSMakeRect(0, 0, 26, 26))
        self.bars = SamLiveBars.alloc().initWithFrame_(NSMakeRect(0, 0, 12 * 7, 26))
        self.dot = brand_dot()
        self.status = _label(12, tint="secondary")
        self.hint = _label(12, tint="hint")
        self.input = _input_field()
        self.input.setHidden_(True)
        self.target = _SendTarget.alloc().init()
        self.target.on_send = self._send
        self.target.on_change = self._typed
        self.input.setDelegate_(self.target)
        self.input.setTarget_(self.target)
        self.input.setAction_("send:")
        self.win.on_escape = self.stop_typing
        for v in (self.you_label, self.you, self.input, self.reply_label, self.reply, self.logo, self.bars, self.dot,
                  self.status, self.hint):
            self.card.addSubview_(v)
        self.visible = False
        self.typing = False
        self.on_send: Callable[[str], None] | None = None
        self.previous = None  # the app that had the keyboard before you started typing

    # -- typing to it ---------------------------------------------------------------------------------
    def start_typing(self, on_send: Callable[[str], None]) -> None:
        """Turn the "You" line into a text field and take the keyboard (given back on Return or Esc)."""
        import os

        from AppKit import NSWorkspace

        self.on_send, self.typing = on_send, True
        self.win.typing = True
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        self.previous = front if front is not None and front.processIdentifier() != os.getpid() else None
        self._layout()
        self.win.setAlphaValue_(1.0)
        self.visible = True
        # A non-activating panel takes the keyboard with makeKeyWindow; activating the app first doesn't work
        # from the background.
        self.win.setBecomesKeyOnlyIfNeeded_(False)
        self.win.orderFrontRegardless()
        self.win.makeKeyWindow()
        self.win.makeFirstResponder_(self.input)
        editor = self.input.currentEditor()
        if editor is not None:
            editor.setInsertionPointColor_(color("accent"))
            _style_editor(editor)
        print(f"[type] typing in the live window (has the keyboard: {bool(self.win.isKeyWindow())})", flush=True)

    def stop_typing(self) -> None:
        if not self.typing:
            return
        self.typing = False
        self.win.typing = False
        self.input.setStringValue_("")
        self.win.makeFirstResponder_(None)
        self.win.resignKeyWindow()
        prev, self.previous = self.previous, None
        if prev is not None:
            prev.activateWithOptions_(0)
        if self.state.mode == "hidden" or self.state.finished:
            self._fade(False)
        else:
            self._layout()

    def _typed(self) -> None:
        """A key typed: keep the editor's style and grow (or shrink) the field a line at a time."""
        _style_editor(self.input.currentEditor())
        self._layout()

    def _send(self) -> None:
        text = str(self.input.stringValue() or "").strip()
        cb = self.on_send
        self.stop_typing()
        if text and cb:
            cb(text)

    # -- updates ---------------------------------------------------------------------------------------
    def show(self, state: LiveState) -> None:
        self.state = state
        self.bars.effort = state.effort
        if state.mode == "hidden" and not self.typing:
            self._fade(False)
            return
        self._layout()
        self._fade(True)

    def tick(self, level: float = 0.0) -> None:
        s = self.state
        if not self.visible or s.mode == "hidden" or self.typing:
            return
        if s.finished and time.time() - s.finished > LINGER_S and not self._hovered() and not self.typing:
            self._fade(False)
            return
        if s.finished:
            mode = "done"
        else:
            mode = {"listening": "listening", "thinking": "thinking", "waiting": "thinking"}.get(s.mode, "speaking")
        if mode != "done":
            self.bars.step(mode, level)
        if s.mode == "listening":
            self.status.setStringValue_(f"Listening · {_clock(time.time() - s.started)}")

    # -- internals ---------------------------------------------------------------------------------------
    def _hovered(self) -> bool:
        p, f = NSEvent.mouseLocation(), self.win.frame()
        return f.origin.x <= p.x <= f.origin.x + f.size.width and f.origin.y <= p.y <= f.origin.y + f.size.height

    def _fade(self, show: bool) -> None:
        if show and not self.visible:
            self.visible = True
            self.win.orderFrontRegardless()
            self.win.animator().setAlphaValue_(1.0)
        elif not show and self.visible:
            self.visible = False
            self.win.animator().setAlphaValue_(0.0)

    def _layout(self) -> None:
        s = self.state
        y = EDGE + PAD_TOP
        x = EDGE + PAD_X
        typing = self.typing
        self.input.setHidden_(not typing)
        self.you_label.setHidden_(not typing and not s.you and s.mode != "listening")
        self.you.setHidden_(typing or (not s.you and s.mode != "listening"))
        if typing:  # the same place, size and wrapping as the spoken line below
            self.you_label.setFrame_(NSMakeRect(x, y, TEXT_W, 14))
            y += 14 + 6
            h = you_height(str(self.input.stringValue() or ""), YOU_MAX_LINES)
            self.input.setFrame_(NSMakeRect(x, y, TEXT_W, h))
            y += h + 10
        elif not self.you.isHidden():
            self.you_label.setFrame_(NSMakeRect(x, y, TEXT_W, 14))
            y += 14 + 6
            self.you.setAttributedStringValue_(you_text(s))
            h = you_height(str(self.you.stringValue() or ""))
            self.you.setFrame_(NSMakeRect(x, y, TEXT_W, h))
            y += h + 10
        shown = s.mode in ("thinking", "responding", "waiting") and not (typing and s.finished)
        self.reply_label.setHidden_(not shown)
        self.reply.setHidden_(not shown)
        if shown:
            self.reply_label.setFrame_(NSMakeRect(x, y, TEXT_W, 14))
            y += 14 + 6
            if s.mode == "responding":
                text, tint = _tail(" ".join(s.reply)), "text"
            elif s.mode == "waiting":
                text, tint = s.status, "text"
            else:
                text, tint = s.status or "Thinking…", "#8f8b85"  # one calm line, no tool names
            self.reply.setStringValue_(text)
            self.reply.setTextColor_(color(tint))
            h = self.reply.cell().cellSizeForBounds_(NSMakeRect(0, 0, TEXT_W, 10000)).height
            self.reply.setFrame_(NSMakeRect(x, y, TEXT_W, h))
            y += h + 10
        y += 4
        row = 26
        self.logo.setFrame_(NSMakeRect(x, y, 26, 26))
        self.bars.setFrame_(NSMakeRect(x + 26 + 12, y, 12 * 7, 26))
        dot_tint, label, hint = {
            "listening": ("accent", f"Listening · {_clock(time.time() - s.started)}", "Right ⌘ to send"),
            "thinking": ("idle", {"easy": "Thinking", "normal": "Working", "hard": "Working hard"}.get(s.effort,
                                                                                                    "Thinking"),
                         "Right ⌘ to cancel"),
            "waiting": ("waiting", "Needs your OK", "Yes / No on the card, or tap and say it"),
            "responding": ("done", "Done" if s.finished else "Speaking",
                           "Click for the full answer" if s.finished else "Right ⌘ to interrupt"),
        }.get(s.mode, ("accent", "", ""))
        if typing:
            dot_tint, label, hint = "accent", "Typing", "Return to send · Esc to cancel"
        self.dot.fill = color(dot_tint)
        self.dot.setNeedsDisplay_(True)
        sx = x + 26 + 12 + 12 * 7 + 14
        self.dot.setFrame_(NSMakeRect(sx, y + 9.5, 7, 7))
        self.status.setStringValue_(label)
        self.status.setFrame_(NSMakeRect(sx + 13, y + 5, 170, 16))
        self.hint.setStringValue_(hint)
        self.hint.sizeToFit()
        hw = self.hint.frame().size.width
        self.hint.setFrame_(NSMakeRect(EDGE + W - PAD_X - hw, y + 5, hw, 16))
        if typing:  # still: low orange bars, like a mic that's waiting
            self.bars.mode, self.bars.history = "listening", [0.0] * 12
            self.bars.setNeedsDisplay_(True)
        elif s.mode not in ("listening", "hidden"):
            self.bars.step({"thinking": "thinking", "waiting": "thinking"}.get(s.mode, "speaking"), 0)
        height = y + row + PAD_BOTTOM + EDGE
        vf = NSScreen.mainScreen().visibleFrame()
        self.win.setFrame_display_(NSMakeRect(vf.origin.x + (vf.size.width - (W + 2 * EDGE)) / 2,
                                              vf.origin.y + 40, W + 2 * EDGE, height), True)
        self.card.setFrame_(NSMakeRect(0, 0, W + 2 * EDGE, height))
        self.card.setNeedsDisplay_(True)


def _clock(s: float) -> str:
    s = int(max(0, s))
    return f"{s // 60}:{s % 60:02d}"


def brand_dot():
    from .panel import SamBox

    return SamBox.alloc().initWithFill_stroke_radius_(color("accent"), None, 3.5)


def _snapshot(self, path) -> None:
    from .panel import Panel

    Panel.snapshot(self, path)


LivePanel.snapshot = _snapshot
