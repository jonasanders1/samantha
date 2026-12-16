"""Orbit's floating window, in Orbit's own look (orbit/brand.py): one dark column of cards in the top
right corner of the screen.

- Confirm card: "Orbit needs your OK", the question, one plain sentence, the exact detail in a monospace box
  (one line, "Show all" expands it), Yes / No (Return / Esc).
- Tasks card: one row per running task (status dot, name, "Working · 2:14 · about $0.21", progress bar).
- Result card: the first sentence large, the rest below; "Spoken: the first sentence. The rest stays here."

Main thread only (the menu bar app calls it through its ui queue)."""
from __future__ import annotations

import re
import time
from typing import Callable

import objc
from AppKit import (NSBackingStoreBuffered, NSBezierPath, NSColor, NSFloatingWindowLevel, NSLayoutAttributeLeading,
                    NSLayoutAttributeCenterY, NSMakeRect, NSPanel, NSScreen, NSScrollView, NSStackView, NSTextField,
                    NSTextView, NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect,
                    NSTrackingMouseEnteredAndExited, NSUserInterfaceLayoutOrientationHorizontal,
                    NSUserInterfaceLayoutOrientationVertical, NSView, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel)

from . import brand
from .brand import color, font, mono

W = 440            # card width
PAD = 20           # inside a card
EDGE = 16          # window margin around the cards (room for the shadow)


# -- drawing primitives -------------------------------------------------------------------------------
class SamBox(NSView):
    """A rounded rectangle (card, code box, dot, button). Drawn in drawRect so screenshots show it too."""

    def initWithFill_stroke_radius_(self, fill, stroke, radius):
        self = objc.super(SamBox, self).initWithFrame_(NSMakeRect(0, 0, 10, 10))
        self.fill, self.stroke, self.radius = fill, stroke, radius
        self.on_click = None
        self.hover = False
        return self

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        b = self.bounds()
        inset = 0.5 if self.stroke else 0
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(b.origin.x + inset, b.origin.y + inset, b.size.width - 2 * inset, b.size.height - 2 * inset),
            self.radius, self.radius)
        if self.fill is not None:
            (self.fill.blendedColorWithFraction_ofColor_(0.12, NSColor.whiteColor()) if self.hover
             else self.fill).setFill()
            path.fill()
        if self.stroke is not None:
            self.stroke.setStroke()
            path.setLineWidth_(1)
            path.stroke()

    def mouseUp_(self, event):
        if self.on_click:
            self.on_click()

    def updateTrackingAreas(self):
        for t in list(self.trackingAreas()):
            self.removeTrackingArea_(t)
        if self.on_click:
            self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(), NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
                self, None))

    def mouseEntered_(self, e):
        self.hover = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, e):
        self.hover = False
        self.setNeedsDisplay_(True)


class SamBar(NSView):
    """A thin progress bar."""

    def initWithFraction_tint_(self, frac, tint):
        self = objc.super(SamBar, self).initWithFrame_(NSMakeRect(0, 0, 10, 4))
        self.frac, self.tint = frac, tint
        return self

    def drawRect_(self, rect):
        b = self.bounds()
        color("border").setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 2, 2).fill()
        self.tint.setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, max(4.0, b.size.width * self.frac), b.size.height), 2, 2).fill()


class SamLogo(NSView):
    def drawRect_(self, rect):
        brand.logo_image(self.bounds().size.width).drawInRect_(self.bounds())


class SamPanel(NSPanel):
    """Borderless, can take Return/Esc without pulling Orbit (or you) away from the app you're in."""

    def canBecomeKeyWindow(self):
        return True

    def keyDown_(self, event):
        key = event.keyCode()
        cb = getattr(self, "on_key", None)
        if cb and key in (36, 76):      # Return, Enter
            cb("yes")
        elif cb and key == 53:          # Esc
            cb("no")
        else:
            objc.super(SamPanel, self).keyDown_(event)


# -- small builders -----------------------------------------------------------------------------------
def _label(text: str, size: float, weight="regular", tint="secondary", width: float = W - 2 * PAD,
           lines: int = 0, f=None):
    if lines == 1:
        t = NSTextField.labelWithString_(text)
        t.setLineBreakMode_(4)  # truncate tail with …
        t.setTranslatesAutoresizingMaskIntoConstraints_(False)
        t.widthAnchor().constraintLessThanOrEqualToConstant_(width).setActive_(True)
        t.setContentCompressionResistancePriority_forOrientation_(250, 0)
    else:
        t = NSTextField.wrappingLabelWithString_(text)
        t.setPreferredMaxLayoutWidth_(width)
        t.setMaximumNumberOfLines_(lines)
    t.setFont_(f or font(size, weight))
    t.setTextColor_(color(tint))
    t.setSelectable_(False)
    return t


def _size(view, w=None, h=None):
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    if w is not None:
        view.widthAnchor().constraintEqualToConstant_(w).setActive_(True)
    if h is not None:
        view.heightAnchor().constraintEqualToConstant_(h).setActive_(True)
    return view


def _stack(views, vertical=True, spacing=12.0, align=None):
    s = NSStackView.stackViewWithViews_(views)
    s.setOrientation_(NSUserInterfaceLayoutOrientationVertical if vertical
                      else NSUserInterfaceLayoutOrientationHorizontal)
    s.setSpacing_(spacing)
    s.setAlignment_(align if align is not None else (NSLayoutAttributeLeading if vertical
                                                     else NSLayoutAttributeCenterY))
    s.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return s


def _in_box(box, content, pad_x=PAD, pad_y=PAD):
    box.setTranslatesAutoresizingMaskIntoConstraints_(False)
    box.addSubview_(content)
    for a, b, c in ((content.leadingAnchor(), box.leadingAnchor(), pad_x),
                    (content.topAnchor(), box.topAnchor(), pad_y)):
        a.constraintEqualToAnchor_constant_(b, c).setActive_(True)
    box.trailingAnchor().constraintEqualToAnchor_constant_(content.trailingAnchor(), pad_x).setActive_(True)
    box.bottomAnchor().constraintEqualToAnchor_constant_(content.bottomAnchor(), pad_y).setActive_(True)
    return box


def _card(views, spacing=14.0, pad_y=PAD):
    box = SamBox.alloc().initWithFill_stroke_radius_(color("card"), color("border"), 16)
    _size(box, w=W)
    return _in_box(box, _stack(views, spacing=spacing), pad_y=pad_y)


def _dot(name: str):
    return _size(SamBox.alloc().initWithFill_stroke_radius_(color(name), None, 4), 8, 8)


def _button(title: str, primary: bool, on_click, width: float):
    box = SamBox.alloc().initWithFill_stroke_radius_(
        color("accent") if primary else color("card"), None if primary else color("button_border"), 10)
    box.on_click = on_click
    _size(box, width, 44)
    t = _label(title, 15, "semibold" if primary else "medium", "on_accent" if primary else "button_text", lines=1)
    t.setTranslatesAutoresizingMaskIntoConstraints_(False)
    box.addSubview_(t)
    t.centerXAnchor().constraintEqualToAnchor_(box.centerXAnchor()).setActive_(True)
    t.centerYAnchor().constraintEqualToAnchor_(box.centerYAnchor()).setActive_(True)
    return box


def _header(text: str, on_close=None):
    logo = _size(SamLogo.alloc().initWithFrame_(NSMakeRect(0, 0, 24, 24)), 24, 24)
    views = [logo, _label(text, 13, "medium", "secondary2", width=W - 2 * PAD - 70, lines=1)]
    row = _stack(views, vertical=False, spacing=10)
    if on_close:
        x = _label("✕", 12, "regular", "hint", width=16, lines=1)
        btn = _size(SamBox.alloc().initWithFill_stroke_radius_(None, None, 6), 22, 22)
        btn.on_click = on_close
        x.setTranslatesAutoresizingMaskIntoConstraints_(False)
        btn.addSubview_(x)
        x.centerXAnchor().constraintEqualToAnchor_(btn.centerXAnchor()).setActive_(True)
        x.centerYAnchor().constraintEqualToAnchor_(btn.centerYAnchor()).setActive_(True)
        spacer = _size(NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 1, 1)))
        spacer.setContentHuggingPriority_forOrientation_(1, 0)
        row = _stack(views + [spacer, btn], vertical=False, spacing=10)
        _size(row, w=W - 2 * PAD)
    return row


def _mmss(s: float) -> str:
    s = int(s)
    return f"{s // 60}:{s % 60:02d}" if s >= 60 else f"{s} s"


COST_NOTE_USD = 10.0  # the owner is on a Claude plan, so API-rate dollars mean little; only flag a big task


def _money(x: float) -> str:
    return f"about ${x:.2f}"


def split_report(text: str) -> tuple[str, str]:
    """(spoken summary, on-screen details): a task report splits at "Details:", anything else after its first
    sentence."""
    t = (text or "").strip()
    m = re.search(r"(?im)^\s*\**details:?\**\s*$|\n\s*details:\s*", t)
    if m:
        return t[:m.start()].strip(), t[m.end():].strip()
    m = re.search(r"\n\s*\n(?=\s*(?:\||::))", t)  # a headline, then a table or a chart
    if m and "\n" not in t[:m.start()].strip():
        return t[:m.start()].strip(), t[m.end():].strip()
    return split_first_sentence(t)


def _markdown_view(md: str, width: float, max_h: float):
    """Structured text (bullets, bold, tables, links) in a scrolling, selectable view."""
    from .markdown_view import attributed

    tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 100))
    ts = tv.textStorage()
    ts.setAttributedString_(attributed(md))
    s = ts.string()
    end = len(s.rstrip())
    if end < len(s):  # the HTML import leaves a trailing paragraph break (empty space under the text)
        ts.deleteCharactersInRange_((end, len(s) - end))
    tv.setDrawsBackground_(False)
    tv.setEditable_(False)
    tv.setSelectable_(True)  # links open in the browser
    tv.setLinkTextAttributes_({"NSColor": color("accent")})
    tv.textContainer().setWidthTracksTextView_(True)
    tv.textContainer().setLineFragmentPadding_(0)
    tv.setTextContainerInset_((0, 0))
    tv.layoutManager().ensureLayoutForTextContainer_(tv.textContainer())
    used = tv.layoutManager().usedRectForTextContainer_(tv.textContainer()).size.height + 4
    h = min(max_h, used)
    tv.setFrame_(NSMakeRect(0, 0, width, used))
    sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, width, h))
    sv.setDrawsBackground_(False)
    sv.setHasVerticalScroller_(used > max_h)
    sv.setAutohidesScrollers_(True)
    sv.setDocumentView_(tv)
    _size(sv, width, h)
    return sv


def _taller_than(md: str, h: float) -> bool:
    from .cards import build

    v = build(md, W - 2 * PAD, 10_000)
    if v is None:
        return False
    v.layoutSubtreeIfNeeded()
    return v.fittingSize().height > h


def _clickable(view, on_click):
    box = SamBox.alloc().initWithFill_stroke_radius_(None, None, 4)
    box.on_click = on_click
    _in_box(box, view, 0, 0)
    return box


def split_first_sentence(text: str) -> tuple[str, str]:
    t = (text or "").strip()
    m = re.search(r"(?<=[.!?])\s+", t)
    return (t[:m.start()], t[m.end():].strip()) if m else (t, "")


# -- the window ---------------------------------------------------------------------------------------
class Panel:
    def __init__(self):
        self.win = SamPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W + 2 * EDGE, 200), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        self.win.setOpaque_(False)
        self.win.setBackgroundColor_(NSColor.clearColor())
        self.win.setHasShadow_(True)
        self.win.setLevel_(NSFloatingWindowLevel)
        self.win.setHidesOnDeactivate_(False)
        self.win.setReleasedWhenClosed_(False)
        self.win.setMovableByWindowBackground_(True)
        self.win.on_key = self._key
        self.question: dict | None = None
        self.tasks: list[dict] = []
        self.result: dict | None = None
        self.expanded = False
        self.on_answer: Callable[[bool], None] | None = None

    # public API (all main thread) ------------------------------------------------------------------
    def ask(self, question: str, details: str, on_answer: Callable[[bool], None], sentence: str = "") -> None:
        self.question = {"text": question, "details": details or "", "sentence": sentence}
        self.on_answer, self.expanded = on_answer, False
        self.render(focus=True)

    def info(self, title: str, body: str) -> None:
        """A finished task's report: first sentence large, the rest below."""
        self.result = {"title": title, "body": body}
        self.render()

    def set_tasks(self, rows: list[dict]) -> None:
        """rows: {name, status, seconds, cost, detail}. Only running ones (and ones whose agent works on) are shown."""
        self.tasks = [r for r in rows if r.get("status") in ("starting", "running", "waiting")]
        self.render()

    def hide(self) -> None:
        self.question, self.on_answer = None, None
        self.render()

    # internals ---------------------------------------------------------------------------------------
    def _key(self, which: str) -> None:
        if self.question:
            self._answer(which == "yes")
        elif which == "no":
            self.result = None
            self.render()

    def _answer(self, yes: bool) -> None:
        cb, self.on_answer = self.on_answer, None
        self.question = None
        if cb:
            cb(yes)
        self.render()

    def _confirm_card(self):
        q = self.question
        views = [_header(f"{brand.NAME} needs your OK"),
                 _label(q["text"], 19, "semibold", "text")]
        if q.get("sentence"):
            views.append(_label(q["sentence"], 14, "regular", "secondary"))
        d = q["details"].strip()
        if d:
            long = "\n" in d or len(d) > 56
            if self.expanded:
                tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD - 24, 200))
                tv.setString_(d)
                tv.setFont_(mono(12))
                tv.setTextColor_(color("code"))
                tv.setDrawsBackground_(False)
                tv.setEditable_(False)
                tv.textContainer().setWidthTracksTextView_(True)
                tv.textContainer().setLineFragmentPadding_(0)
                tv.setTextContainerInset_((0, 0))
                tv.layoutManager().ensureLayoutForTextContainer_(tv.textContainer())
                h = min(260.0, tv.layoutManager().usedRectForTextContainer_(tv.textContainer()).size.height + 8)
                sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD - 24, h))
                sv.setDrawsBackground_(False)
                sv.setHasVerticalScroller_(True)
                sv.setDocumentView_(tv)
                _size(sv, W - 2 * PAD - 24, h)
                inner = sv
            else:
                first = d.splitlines()[0] if d else ""
                inner = _label(first, 12, lines=1, tint="code", width=W - 2 * PAD - 24, f=mono(12))
            box = _in_box(SamBox.alloc().initWithFill_stroke_radius_(color("code_bg"), color("border"), 10),
                          inner, 12, 10)
            _size(box, w=W - 2 * PAD)
            views.append(box)
            if long:
                more = _label("Hide" if self.expanded else "Show all", 12, "medium", "accent", width=80, lines=1)
                b = _in_box(SamBox.alloc().initWithFill_stroke_radius_(None, None, 6), more, 0, 0)
                b.on_click = self._toggle
                views.append(b)
        bw = (W - 2 * PAD - 10) / 2
        views.append(_stack([_button("Yes", True, lambda: self._answer(True), bw),
                             _button("No", False, lambda: self._answer(False), bw)], vertical=False, spacing=10))
        views.append(_label("Return for yes, Esc for no, or tap Right Command and say it.", 12, tint="hint"))
        return _card(views)

    def _toggle(self):
        self.expanded = not self.expanded
        self.render()

    def _tasks_card(self):
        views = [_header("Tasks")]
        for r in self.tasks:
            status = f"Working · {_mmss(r.get('seconds', 0))}" + (
                f" · {_money(r['cost'])}" if r.get("cost", 0) >= COST_NOTE_USD else "")
            row = _stack([_dot("accent"), _label(r["name"], 14, "medium", "text", width=170, lines=1),
                          _label(status, 12, tint="secondary2", width=190, lines=1)], vertical=False, spacing=10)
            frac = min(0.92, r.get("seconds", 0) / (r.get("seconds", 0) + 90.0))  # keeps moving, never "done"
            bar = _size(SamBar.alloc().initWithFraction_tint_(max(0.04, frac), color("accent")), W - 2 * PAD, 4)
            items = [row, bar]
            if r.get("detail"):
                items.insert(1, _label(r["detail"], 12, tint="hint", lines=1))
            views.append(_stack(items, spacing=8))
        return _card(views, spacing=12, pad_y=18)

    def _result_card(self):
        """Headline, then the body as structure (bullets, tables), folded to a short preview with "Show all",
        then the sources small and muted. What it already said out loud isn't repeated."""
        from .report import parse

        r = parse(self.result["body"])
        views = [_header(self.result["title"], on_close=self._close_result),
                 _label(r.headline or self.result["title"], 16, "semibold", "text")]
        if r.body:
            from .cards import build

            full = self.result.get("expanded", False)
            body = build(r.body, W - 2 * PAD, 460 if full else 230)
            if body is not None:
                views.append(body)
                if not full and _taller_than(r.body, 230):
                    more = _label("Show all", 13, "medium", "accent", lines=1)
                    views.append(_clickable(more, self._expand_result))
        if r.sources:
            names = [re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", x) for x in r.sources]
            views.append(_label("Sources · " + " · ".join(names), 11.5, tint="hint", lines=3))
        return _card(views, spacing=12, pad_y=18)

    def _expand_result(self):
        if self.result:
            self.result["expanded"] = True
            self.render()

    def _close_result(self):
        self.result = None
        self.render()

    def render(self, focus: bool = False) -> None:
        cards = []
        if self.question:
            cards.append(self._confirm_card())
        if self.tasks:
            cards.append(self._tasks_card())
        if self.result:
            cards.append(self._result_card())
        if not cards:
            self.win.orderOut_(None)
            return
        col = _stack(cards, spacing=12)
        root = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, W + 2 * EDGE, 100))
        _in_box(root, col, EDGE, EDGE)
        root.setTranslatesAutoresizingMaskIntoConstraints_(True)
        size = root.fittingSize()
        self.win.setContentView_(root)
        vf = NSScreen.mainScreen().visibleFrame()
        self.win.setFrame_display_(NSMakeRect(vf.origin.x + vf.size.width - size.width - 8,
                                              vf.origin.y + vf.size.height - size.height - 8,
                                              size.width, size.height), True)
        self.win.orderFrontRegardless()
        if focus:
            self.win.makeKeyWindow()

    def snapshot(self, path) -> None:
        """Save the window's content as a PNG (2x), for screenshots without screen-recording permission."""
        from AppKit import NSBitmapImageRep, NSGraphicsContext, NSPNGFileType

        view = self.win.contentView()
        view.layoutSubtreeIfNeeded()
        b = view.bounds()
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, int(b.size.width * 2), int(b.size.height * 2), 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0)
        rep.setSize_(b.size)
        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(ctx)
        color("bg").setFill()  # what the screenshot sits on
        NSBezierPath.fillRect_(b)
        NSGraphicsContext.restoreGraphicsState()
        view.cacheDisplayInRect_toBitmapImageRep_(b, rep)
        open(path, "wb").write(bytes(rep.representationUsingType_properties_(NSPNGFileType, {})))


def task_rows(manager) -> list[dict]:
    now = time.time()
    return [{"name": t.name, "status": t.status, "seconds": (t.finished or now) - t.started,
             "cost": t.cost_usd + max(0.0, getattr(t, "est_usd", 0.0)), "detail": t.last_update}
            for t in list(manager.tasks.values())]
