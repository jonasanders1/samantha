"""The "Connect … mail" window: a small native macOS form (email, username, password, servers).
The password is typed by the user into a secure field, tested against the mail server right away and stored only in
the Keychain. This process prints just "OK <message>" or "CANCEL" for Samantha; never the password."""

from __future__ import annotations

import AppKit

from . import imap_mail


def _field(y, value="", secure=False, placeholder=""):
    cls = AppKit.NSSecureTextField if secure else AppKit.NSTextField
    f = cls.alloc().initWithFrame_(((130, y), (270, 24)))
    f.setStringValue_(value)
    f.setPlaceholderString_(placeholder)
    return f


def _label(y, text):
    lab = AppKit.NSTextField.labelWithString_(text)
    lab.setFrame_(((0, y + 3), (125, 20)))
    lab.setAlignment_(AppKit.NSTextAlignmentRight)
    return lab


def form(values: dict, error: str = "") -> dict | None:
    rows = [("email", "Email address", False, "you@…"),
            ("username", "Username", False, "from your mail host's control panel"),
            ("password", "Password", True, ""),
            ("imap_host", "IMAP server", False, ""), ("imap_port", "IMAP port", False, ""),
            ("smtp_host", "SMTP server", False, ""), ("smtp_port", "SMTP port", False, "")]
    view = AppKit.NSView.alloc().initWithFrame_(((0, 0), (400, 32 * len(rows))))
    fields = {}
    for i, (key, label, secure, ph) in enumerate(rows):
        y = 32 * (len(rows) - 1 - i)
        view.addSubview_(_label(y, label))
        fields[key] = _field(y, "" if secure else str(values.get(key, "")), secure, ph)
        view.addSubview_(fields[key])
    alert = AppKit.NSAlert.alloc().init()
    alert.setMessageText_(f"Connect {imap_mail.label()}")
    alert.setInformativeText_((f"{error}\n\n" if error else "") +
                              f"Samantha reads your {imap_mail.label()} and saves drafts over IMAP, and sends only drafts "
                              "you approve over SMTP. The password is kept only in your Mac's Keychain.")
    if error:
        alert.setAlertStyle_(AppKit.NSAlertStyleWarning)
    alert.setAccessoryView_(view)
    alert.addButtonWithTitle_("Connect")
    alert.addButtonWithTitle_("Cancel")
    alert.window().setInitialFirstResponder_(fields["email"] if not values.get("email") else fields["password"])
    AppKit.NSApp.activateIgnoringOtherApps_(True)
    if alert.runModal() != AppKit.NSAlertFirstButtonReturn:
        return None
    out = {k: str(f.stringValue()).strip() for k, f in fields.items()}
    out["username"] = out["username"] or out["email"]
    return out


def main() -> int:
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    old = imap_mail.load() or {}
    values = {**imap_mail.DEFAULTS, **{k: v for k, v in old.items() if k != "password"}}
    error = ""
    while True:
        s = form(values, error)
        if s is None:
            print("CANCEL", flush=True)
            return 1
        values = {k: v for k, v in s.items() if k != "password"}
        if not s["password"]:
            error = "Type the mailbox password."
            continue
        try:
            msg = imap_mail.test_login(s)
        except imap_mail.MailError as e:
            error = f"That didn't work: {e}"
            continue
        imap_mail.save(s)
        done = AppKit.NSAlert.alloc().init()
        done.setMessageText_(f"{imap_mail.label()} connected")
        done.setInformativeText_(msg)
        done.runModal()
        print(f"OK {s['email'] or s['username']}: {msg}", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
