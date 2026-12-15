"""The type box: a small card in Samantha's look for typing to her instead of talking (menu "Type to Samantha…"
or Cmd+Shift+Space). Return sends, Esc closes. Typed text is exact, so it's the easy way to give her a number, a
name she didn't catch, or a yes/no answer without speaking.

Main thread only (the menu bar app calls it through its ui queue)."""
from __future__ import annotations

from typing import Callable

import objc
from AppKit import (NSBackingStoreBuffered, NSColor, NSFloatingWindowLevel, NSFocusRingTypeNone, NSMakeRect,
                    NSMutableAttributedString, NSPanel, NSScreen, NSTextField, NSView, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel)
from Foundation import NSObject


from .brand import color, font
from .panel import EDGE, PAD, SamBox, SamLogo, _in_box, _label, _size, _stack

W = 560


class TypePanel(NSPanel):
    def canBecomeKeyWindow(self):
        return True

    def cancelOperation_(self, sender):  # Esc
        cb = getattr(self, "on_escape", None)
        if cb:
            cb()


class _Target(NSObject):
    def send_(self, sender):
        if self.on_send:
            self.on_send()


def _placeholder(text: str):
    s = NSMutableAttributedString.alloc().initWithString_(text)
    from AppKit import NSFontAttributeName, NSForegroundColorAttributeName

    s.addAttributes_range_({NSFontAttributeName: font(17), NSForegroundColorAttributeName: color("hint")},
                           (0, len(text)))
    return s


class TypeBox:
    def __init__(self, on_send: Callable[[str], None]):
        self.on_send = on_send
        self.hint = ""
        self.previous = None
        self.win = TypePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W + 2 * EDGE, 160), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        self.win.setOpaque_(False)
        self.win.setBackgroundColor_(NSColor.clearColor())
        self.win.setHasShadow_(True)
        self.win.setLevel_(NSFloatingWindowLevel)
        self.win.setHidesOnDeactivate_(False)
        self.win.setReleasedWhenClosed_(False)
        self.win.setMovableByWindowBackground_(True)
        self.win.on_escape = self.hide
        self.target = _Target.alloc().init()
        self.target.on_send = self._send
        self.field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD - 28, 26))
        self.field.setBezeled_(False)
        self.field.setDrawsBackground_(False)
        self.field.setFocusRingType_(NSFocusRingTypeNone)
        self.field.setFont_(font(17))
        self.field.setTextColor_(color("text"))
        self.field.setPlaceholderAttributedString_(_placeholder("Type to Samantha…"))
        self.field.setTarget_(self.target)
        self.field.setAction_("send:")
        self.field.cell().setScrollable_(True)
        self.field.cell().setWraps_(False)

    @property
    def visible(self) -> bool:
        return bool(self.win.isVisible())

    def show(self, hint: str = "") -> None:
        """hint: what she's waiting for, e.g. the yes/no question on screen."""
        self.hint = hint
        self._build()
        # She has no Dock icon and the box is a non-activating panel: it takes the keyboard with makeKeyWindow
        # (activating the app first does not work from the background), and the app in front gets it back after.
        import os

        from AppKit import NSApplication, NSWorkspace

        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and front.processIdentifier() != os.getpid():
            self.previous = front
        self.win.setFloatingPanel_(True)
        self.win.setBecomesKeyOnlyIfNeeded_(False)
        self.win.orderFrontRegardless()
        self.win.makeKeyWindow()
        self.win.makeFirstResponder_(self.field)
        print(f"[type] box open (key window: {bool(self.win.isKeyWindow())}, Samantha active: "
              f"{bool(NSApplication.sharedApplication().isActive())})", flush=True)
        editor = self.field.currentEditor()
        if editor is not None:
            editor.setInsertionPointColor_(color("accent"))

    def hide(self) -> None:
        self.field.setStringValue_("")
        self.win.orderOut_(None)
        prev, self.previous = getattr(self, "previous", None), None
        if prev is not None:
            prev.activateWithOptions_(0)

    def _send(self) -> None:
        text = str(self.field.stringValue() or "").strip()
        if not text:
            self.hide()
            return
        self.hide()
        self.on_send(text)

    def _build(self) -> None:
        logo = _size(SamLogo.alloc().initWithFrame_(NSMakeRect(0, 0, 22, 22)), 22, 22)
        row = _stack([logo, _size(self.field, W - 2 * PAD - 34, 26)], vertical=False, spacing=12)
        well = SamBox.alloc().initWithFill_stroke_radius_(color("code_bg"), color("border"), 12)
        _in_box(well, row, 14, 12)
        foot = "Return to send · Esc to close · names and numbers come through exactly as you type them"
        views = []
        if self.hint:
            views.append(_label(self.hint, 13, "medium", "waiting", width=W - 2 * PAD, lines=2))
        views += [_size(well, W - 2 * PAD), _label(foot, 12, tint="hint", width=W - 2 * PAD, lines=1)]
        card = SamBox.alloc().initWithFill_stroke_radius_(color("card"), color("border"), 18)
        _in_box(card, _stack(views, spacing=10), PAD, 16)
        root = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, W + 2 * EDGE, 100))
        _in_box(root, card, EDGE, EDGE)
        root.setTranslatesAutoresizingMaskIntoConstraints_(True)
        size = root.fittingSize()
        self.win.setContentView_(root)
        vf = NSScreen.mainScreen().visibleFrame()
        self.win.setFrame_display_(NSMakeRect(vf.origin.x + (vf.size.width - size.width) / 2,
                                              vf.origin.y + vf.size.height * 0.72 - size.height / 2,
                                              size.width, size.height), True)

    def snapshot(self, path) -> None:
        from .panel import Panel

        Panel.snapshot(self, path)


