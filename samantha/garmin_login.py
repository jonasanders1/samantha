"""The "Connect Garmin…" window: you type your Garmin email and password (and a code if Garmin asks for one).
Only the tokens Garmin hands back are kept, in the Keychain ("samantha-garmin"). The password stays in this
window's memory until the sign-in finishes and is never written anywhere or logged.

Run: python -m samantha.garmin_login   (the menu bar item does this). Exit code 0 = connected.
"""
from __future__ import annotations

import sys
import threading

import objc
from AppKit import (NSApp, NSApplication, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSButton,
                    NSFloatingWindowLevel, NSMakeRect, NSSecureTextField, NSTextField, NSWindow,
                    NSWindowStyleMaskClosable, NSWindowStyleMaskTitled)
from Foundation import NSObject
from PyObjCTools import AppHelper

from . import garmin
from .brand import color, font

W, H = 380, 330


def _label(text, x, y, w, h, size=13, weight="regular", tint="secondary"):
    f = NSTextField.labelWithString_(text)
    f.setFrame_(NSMakeRect(x, y, w, h))
    f.setFont_(font(size, weight))
    f.setTextColor_(color(tint))
    f.setLineBreakMode_(0)
    f.cell().setWraps_(True)
    return f


def _field(cls, x, y, w, placeholder):
    f = cls.alloc().initWithFrame_(NSMakeRect(x, y, w, 28))
    f.setPlaceholderString_(placeholder)
    f.setFont_(font(14))
    f.setBezelStyle_(1)
    return f


class Login(NSObject):
    def init(self):
        self = objc.super(Login, self).init()
        self.state = None
        self.ok = False
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, H), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable, NSBackingStoreBuffered, False)
        win.setTitle_("Connect Garmin")
        win.setBackgroundColor_(color("bg"))
        win.setLevel_(NSFloatingWindowLevel)
        win.setDelegate_(self)
        v = win.contentView()
        pad, fw = 28, W - 56
        v.addSubview_(_label("Connect Garmin", pad, H - 58, fw, 26, 20, "semibold", "text"))
        v.addSubview_(_label("Samantha reads your sleep, Body Battery, HRV, stress and workouts. Read-only. "
                             "Only Garmin's login tokens are kept, in your Keychain, never your password.",
                             pad, H - 120, fw, 54, 12, tint="hint"))
        self.email = _field(NSTextField, pad, H - 160, fw, "Garmin email")
        self.password = _field(NSSecureTextField, pad, H - 198, fw, "Password")
        self.code = _field(NSTextField, pad, H - 236, fw, "Code from Garmin (email or app)")
        self.code.setHidden_(True)
        self.status = _label("", pad, 58, fw, 34, 12, tint="secondary2")
        for f in (self.email, self.password, self.code, self.status):
            v.addSubview_(f)
        self.button = NSButton.buttonWithTitle_target_action_("Connect", self, "connect:")
        self.button.setFrame_(NSMakeRect(W - pad - 110, 18, 110, 32))
        self.button.setKeyEquivalent_("\r")
        cancel = NSButton.buttonWithTitle_target_action_("Cancel", self, "cancel:")
        cancel.setFrame_(NSMakeRect(W - pad - 220, 18, 100, 32))
        cancel.setKeyEquivalent_("\x1b")
        v.addSubview_(self.button)
        v.addSubview_(cancel)
        self.email.setNextKeyView_(self.password)
        self.win = win
        win.center()
        win.makeKeyAndOrderFront_(None)
        win.makeFirstResponder_(self.email)
        return self

    # -- actions -------------------------------------------------------------------------------------------------
    def connect_(self, _):
        self.button.setEnabled_(False)
        if self.state is not None:
            code = self.code.stringValue().strip()
            if not code:
                return self.say("Type the code Garmin sent you.", enable=True)
            self.say("Checking the code…")
            threading.Thread(target=self._finish, args=(code,), daemon=True).start()
            return
        email, pw = self.email.stringValue().strip(), self.password.stringValue()
        if not email or not pw:
            return self.say("Type your Garmin email and password.", enable=True)
        self.say("Signing in to Garmin…")
        threading.Thread(target=self._login, args=(email, pw), daemon=True).start()

    def cancel_(self, _):
        self.win.close()

    def windowWillClose_(self, _):
        AppHelper.stopEventLoop()

    # -- background ----------------------------------------------------------------------------------------------
    @objc.python_method
    def _login(self, email, pw):
        from garminconnect import Garmin

        try:
            self.api = Garmin(email=email, password=pw, return_on_mfa=True)
            status, state = self.api.login()
            self.api.password = None
            if status == "needs_mfa":
                self.state = state
                AppHelper.callAfter(self._ask_code)
                return
            self._done()
        except Exception as e:
            self._fail(e)

    @objc.python_method
    def _finish(self, code):
        try:
            self.api.resume_login(self.state, code)
            self._done()
        except Exception as e:
            self._fail(e, code=True)

    @objc.python_method
    def _done(self):
        garmin.keychain_set(self.api.client.dumps())
        name = getattr(self.api, "full_name", None) or getattr(self.api, "display_name", None) or ""
        self.ok = True

        def ui():
            self.password.setStringValue_("")
            self.say(f"Connected{(' as ' + name) if name else ''}. You can close this window and ask Samantha "
                     "how you slept.")
            self.button.setTitle_("Done")
            self.button.setAction_("cancel:")
            self.button.setEnabled_(True)
        AppHelper.callAfter(ui)

    @objc.python_method
    def _fail(self, e, code=False):
        name = type(e).__name__
        if "Authentication" in name:
            msg = "That code didn't work. Try again." if code else "Garmin didn't accept that email and password."
        elif "TooManyRequests" in name:
            msg = "Garmin says too many attempts. Wait a few minutes and try again."
        else:
            msg = f"Couldn't sign in ({name}). Check your connection and try again."
        AppHelper.callAfter(lambda: self.say(msg, enable=True))

    @objc.python_method
    def _ask_code(self):
        self.code.setHidden_(False)
        self.win.makeFirstResponder_(self.code)
        self.say("Garmin sent you a code. Type it here.", enable=True)

    @objc.python_method
    def say(self, text, enable=False):
        self.status.setStringValue_(text)
        if enable:
            self.button.setEnabled_(True)


def _edit_menu(app):
    """Without a menu bar, Cmd+V (paste from a password manager) does nothing in the fields."""
    from AppKit import NSMenu, NSMenuItem

    bar, app_item, edit_item = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenuItem.alloc().init()
    bar.addItem_(app_item)
    bar.addItem_(edit_item)
    app_menu = NSMenu.alloc().init()
    app_menu.addItemWithTitle_action_keyEquivalent_("Close", "performClose:", "w")
    app_item.setSubmenu_(app_menu)
    edit = NSMenu.alloc().initWithTitle_("Edit")
    for title, action, key in (("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                               ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
        edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
    edit_item.setSubmenu_(edit)
    app.setMainMenu_(bar)


def main() -> int:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    _edit_menu(app)
    w = Login.alloc().init()
    NSApp.activateIgnoringOtherApps_(True)
    AppHelper.runEventLoop()
    print("Connected." if w.ok else "Not connected.", flush=True)
    return 0 if w.ok else 1


if __name__ == "__main__":
    sys.exit(main())
