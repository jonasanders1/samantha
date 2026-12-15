"""A mail account over IMAP and SMTP: find people, read past mail, save drafts, send the approved one.

No mail window is touched. Drafts are saved to the mailbox's Drafts folder, so they also show up in the mail app.
Sending goes out over SMTP and a copy is put in Sent. Sign-in once from Samantha's menu ("Connect … mail"):
username and password are kept only in the macOS Keychain (profile.yaml's mail.keychain_service), never in files
or logs. Which work area the account belongs to, and what it's called in the menu, come from profile.yaml (mail:).

Servers default to Domeneshop's (IMAP :993 SSL, SMTP :587 STARTTLS or 465 SSL); the login form can change them.
"""

from __future__ import annotations

import base64
import email
import email.policy
import html
import imaplib
import json
import re
import smtplib
import ssl
import subprocess
import time
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from typing import Callable

from . import profile

ACCOUNT = "imap"
DEFAULTS = {"imap_host": "imap.domeneshop.no", "imap_port": 993, "smtp_host": "smtp.domeneshop.no", "smtp_port": 587}


class MailError(Exception):
    pass


def label() -> str:
    """What the account is called ("Acme mail")."""
    return f"{profile.mail()['label']} mail"


def keychain_service() -> str:
    return str(profile.mail()["keychain_service"])


def account() -> str:
    return str(profile.mail().get("keychain_account") or ACCOUNT)


# -- settings + password: Keychain only -------------------------------------------------------------------------
def load(run: Callable = subprocess.run) -> dict | None:
    p = run(["security", "find-generic-password", "-s", keychain_service(), "-a", account(), "-w"],
            capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        return None
    try:
        return {**DEFAULTS, **json.loads(base64.b64decode(p.stdout.strip()))}
    except ValueError:
        return None


def save(settings: dict, run: Callable = subprocess.run) -> None:
    """Into the Keychain. The secret goes to `security` on stdin (interactive mode), never as a command-line
    argument other processes could see; base64 keeps it free of quotes and spaces."""
    data = base64.b64encode(json.dumps(settings).encode()).decode()
    p = run(["security", "-i"], input=f"add-generic-password -U -s {keychain_service()} -a {account()} -w {data}\n",
            capture_output=True, text=True)
    if p.returncode != 0 or load(run) is None:
        raise MailError("Couldn't save to the Keychain.")


def connected() -> bool:
    return load() is not None


def _settings(s: dict | None = None) -> dict:
    s = s or load()
    if not s:
        raise MailError(f"{label()} isn't connected yet. Use Samantha's menu: Connect {label()}…")
    return s


# -- IMAP / SMTP --------------------------------------------------------------------------------------------------
def imap(s: dict | None = None) -> imaplib.IMAP4_SSL:
    s = _settings(s)
    try:
        m = imaplib.IMAP4_SSL(s["imap_host"], int(s["imap_port"]), ssl_context=ssl.create_default_context(),
                              timeout=20)
        m.login(s["username"], s["password"])
        return m
    except (imaplib.IMAP4.error, OSError) as e:
        raise MailError(f"Couldn't sign in to {label()} (IMAP): {e}") from None


def smtp(s: dict | None = None) -> smtplib.SMTP:
    s = _settings(s)
    port = int(s["smtp_port"])
    try:
        if port == 465:
            c = smtplib.SMTP_SSL(s["smtp_host"], port, context=ssl.create_default_context(), timeout=20)
        else:
            c = smtplib.SMTP(s["smtp_host"], port, timeout=20)
            c.starttls(context=ssl.create_default_context())
        c.login(s["username"], s["password"])
        return c
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"Couldn't sign in to {label()} (SMTP): {e}") from None


def test_login(s: dict) -> str:
    """Sign in to both servers without sending anything. Returns a short OK line or raises MailError."""
    m = imap(s)
    folders = _folders(m)
    m.logout()
    smtp(s).quit()
    return f"Connected. Sent folder: {folders['sent']}, Drafts: {folders['drafts']}."


def _folders(m) -> dict:
    """Sent and Drafts by their special-use flags, else by the usual names (English and Norwegian)."""
    typ, lines = m.list()
    found = {"sent": None, "drafts": None}
    names = []
    for raw in lines or []:
        line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        mm = re.match(r'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line)
        if not mm:
            continue
        name = mm.group("name").strip()
        names.append(name)
        flags = mm.group("flags").lower()
        if "\\sent" in flags:
            found["sent"] = name
        if "\\drafts" in flags:
            found["drafts"] = name
    plain = lambda n: n.strip('"').split(".")[-1].split("/")[-1].lower()  # noqa: E731
    for key, wanted in (("sent", ("sent", "sent items", "sent messages", "sendte elementer", "sendt")),
                        ("drafts", ("drafts", "draft", "utkast"))):
        if not found[key]:
            found[key] = next((n for n in names if plain(n) in wanted), None)
    found["sent"] = found["sent"] or '"INBOX.Sent"'
    found["drafts"] = found["drafts"] or '"INBOX.Drafts"'
    return found


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _select(m, folder: str) -> bool:
    typ, _ = m.select(folder, readonly=False)
    return typ == "OK"


def _fetch(m, uids: list[bytes]) -> list[EmailMessage]:
    out = []
    for uid in uids:
        typ, data = m.uid("FETCH", uid, "(BODY.PEEK[])")
        for part in data or []:
            if isinstance(part, tuple):
                msg = email.message_from_bytes(part[1], policy=email.policy.default)
                msg["X-Samantha-UID"] = uid.decode() if isinstance(uid, bytes) else str(uid)
                out.append(msg)
    return out


def _search(m, *criteria: str) -> list[bytes]:
    *head, last = criteria
    raw = last.strip('"').replace('\\"', '"')
    if not raw.isascii():  # Håkon, Bjørn: the search word goes as a UTF-8 literal (imaplib can't send it inline)
        m.literal = raw.encode("utf-8")
        try:
            typ, data = m.uid("SEARCH", "CHARSET", "UTF-8", *head)
        except imaplib.IMAP4.error:
            typ, data = "NO", None
        return (data[0] or b"").split() if typ == "OK" and data else []
    typ, data = m.uid("SEARCH", "CHARSET", "UTF-8", *criteria)
    if typ != "OK":
        typ, data = m.uid("SEARCH", *criteria)
    return (data[0] or b"").split() if typ == "OK" and data else []


def _text_of(msg: EmailMessage, limit: int = 1500) -> str:
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    if body is not None and body.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = text.replace("\r", "")
    text = re.split(r"\n(?:On .* wrote:|Den .* skrev .*:|-----Original Message-----|From: .*\nSent: |Fra: .*\n"
                    r"Sendt: )", text)[0]
    text = "\n".join(line for line in text.split("\n") if not line.startswith(">"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]


def find_person(name: str) -> str:
    """People in the mail account (inbox and sent) whose name or address matches. Speech mishears names: parts of the
    name are tried too."""
    m = imap()
    folders = _folders(m)
    words = [w for w in re.findall(r"[\wæøåÆØÅ]+", name) if len(w) >= 3] or [name]
    fold = str.maketrans({"å": "a", "ø": "o", "æ": "ae", "Å": "A", "Ø": "O", "Æ": "Ae"})
    words += [w.translate(fold) for w in words if w.translate(fold) != w]  # Håkon -> Hakon in addresses
    found: dict[str, str] = {}
    try:
        for folder, fields in (("INBOX", ("FROM", "TO", "CC")), (folders["sent"], ("TO", "CC"))):
            if not _select(m, folder):
                continue
            for w in words:
                for f in fields:
                    uids = _search(m, f, _q(w))[-30:]
                    for msg in _fetch(m, uids):
                        for n, a in getaddresses([str(msg.get(h, "")) for h in ("From", "To", "Cc")]):
                            if a and any(x.lower()[:3] in (n + " " + a).lower() for x in words):
                                found.setdefault(a.lower(), n)
    finally:
        m.logout()
    if not found:
        return f"No one matching {name!r} in {label()} (inbox and sent)."
    return "\n".join(f"{n} <{a}>" if n else a for a, n in list(found.items())[:12])


def recent_mail(address: str, count: int = 8) -> str:
    """The latest mails to and from this address (inbox and sent), newest first, quoted history removed."""
    m = imap()
    folders = _folders(m)
    msgs = []
    try:
        for folder, crit in (("INBOX", ("FROM", _q(address))), (folders["sent"], ("TO", _q(address)))):
            if _select(m, folder):
                msgs += _fetch(m, _search(m, *crit)[-count:])
    finally:
        m.logout()
    def when(x):
        try:
            return parsedate_to_datetime(str(x.get("Date"))).timestamp()
        except (TypeError, ValueError):
            return 0.0
    msgs.sort(key=when, reverse=True)
    if not msgs:
        return f"No mail with {address} in {label()}."
    return "\n\n".join(
        f"--- {x.get('Date', '')} | from {x.get('From', '')} | to {x.get('To', '')}\n"
        f"Subject: {x.get('Subject', '')}\nMessage-ID: {x.get('Message-ID', '')}\n{_text_of(x)}"
        for x in msgs[:count])


def _with_tag(body: str) -> str:
    from . import signoff

    return signoff.add(body, email=True)  # the user's tag, above the signature


def _draft_in(m, drafts: str, draft_id: str):
    if not _select(m, drafts):
        return None, None
    uids = _search(m, "HEADER", "Message-ID", _q(draft_id))
    msgs = _fetch(m, uids[-1:]) if uids else []
    return (uids[-1], msgs[0]) if msgs else (None, None)


def _summary(msg: EmailMessage) -> str:
    text = msg.get_body(preferencelist=('plain',)).get_content().replace("\r\n", "\n").strip()
    return f"Draft id: {msg['Message-ID']}\nTo: {msg['To']}\nSubject: {msg['Subject']}\n\n{text}"


def _named(m, addresses: list[str]) -> list[str]:
    """'kn@acme.example' -> 'Kari Nordmann <kn@acme.example>' from the name on their mail, so read-backs say the name."""
    out = []
    for a in addresses:
        name, addr = parseaddr(a)
        if addr and not name and _select(m, "INBOX"):
            # a person's name, not the company's ("Acme AS" on a shared address): the most used one on their mail
            company = addr.split("@")[-1].split(".")[0].lower()
            names = [parseaddr(str(msg.get("From", "")))[0] for msg in _fetch(m, _search(m, "FROM", _q(addr))[-12:])]
            names = [n for n in names if n and "@" not in n and company not in n.lower()]
            name = max(set(names), key=names.count) if names else ""
        out.append(email.utils.formataddr((name, addr)) if name else (addr or a))
    return out


def save_draft(to: list[str] | str, subject: str, body: str, draft_id: str = "", reply_to: str = "") -> str:
    """Save a draft in the account's Drafts folder (it shows up in the mail app too). draft_id: replace that draft.
    reply_to: the Message-ID of the mail being answered (keeps the thread). Nothing is sent."""
    s = _settings()
    to = [to] if isinstance(to, str) else list(to or [])
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = s.get("email") or s["username"]
    msg["To"] = ", ".join(a.strip() for a in to if a.strip())
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(s.get("email") or "localhost").split("@")[-1])
    if reply_to:
        msg["In-Reply-To"] = reply_to
        msg["References"] = reply_to
    msg.set_content(_with_tag(body))
    m = imap(s)
    try:
        msg.replace_header("To", ", ".join(_named(m, [a for a in to if a.strip()])))
        drafts = _folders(m)["drafts"]
        if draft_id:  # replace Samantha's earlier version of this draft
            uid, old = _draft_in(m, drafts, draft_id)
            if uid is not None:
                m.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
                m.expunge()
        typ, _ = m.append(drafts, "(\\Draft \\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise MailError("The mail server didn't accept the draft.")
    finally:
        m.logout()
    return _summary(msg)


def get_draft(draft_id: str) -> EmailMessage | None:
    m = imap()
    try:
        return _draft_in(m, _folders(m)["drafts"], draft_id)[1]
    finally:
        m.logout()


def send_draft(draft_id: str, to: str = "", subject: str = "", body: str = "") -> str:
    """Send a saved draft over SMTP, only if it still matches what the user approved; then it moves to Sent."""
    s = _settings()
    m = imap(s)
    try:
        folders = _folders(m)
        uid, msg = _draft_in(m, folders["drafts"], draft_id)
        if msg is None:
            raise MailError("That draft isn't in Drafts any more (sent or deleted?).")
        have_to = {a.lower() for _, a in getaddresses([str(msg.get("To", ""))]) if a}
        want_to = {a.strip().lower() for a in re.split(r"[,;]", to or "") if a.strip()}
        norm = lambda t: re.sub(r"\s+", " ", (t or "").replace(profile.tag(), "")).strip()  # noqa: E731
        text = msg.get_body(preferencelist=("plain",)).get_content()
        if want_to and want_to != have_to or subject and norm(subject) != norm(str(msg["Subject"])) or \
                body and norm(body) not in norm(text):
            raise MailError("The draft changed since it was approved; not sent. Read it back again.")
        del msg["X-Samantha-UID"]
        msg.replace_header("Date", formatdate(localtime=True))
        c = smtp(s)
        try:
            c.send_message(msg)
        finally:
            c.quit()
        m.append(folders["sent"], "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        _select(m, folders["drafts"])
        m.uid("STORE", uid, "+FLAGS", "(\\Deleted)")  # the sent draft leaves Drafts, as in any mail app
        m.expunge()
    finally:
        m.logout()
    return f"Sent to {', '.join(sorted(have_to))}: {msg['Subject']}"


def describe_send(inp: dict) -> tuple[str, str]:
    """(spoken question, on-screen details): one plain sentence; the whole draft on screen."""
    to, subj = str(inp.get("to") or ""), str(inp.get("subject") or "")
    who = to
    try:
        msg = get_draft(str(inp.get("draft_id", "")))
        if msg is not None:
            names = [n or a for n, a in getaddresses([str(msg.get("To", ""))])]
            who = ", ".join(names) or to
            subj = str(msg["Subject"]) or subj
            details = _summary(msg).split("\n", 1)[1]
        else:
            raise MailError("no draft")
    except Exception:  # noqa: BLE001
        details = f"To: {to}\nSubject: {subj}\n\n{inp.get('body', '')}"
    return f'The email to {who}, "{subj}", is ready. Send it?', details


# -- tools for Claude ---------------------------------------------------------------------------------------------
def sdk_tools() -> list:
    import asyncio

    from claude_agent_sdk import tool

    def text(s: str) -> dict:
        return {"content": [{"type": "text", "text": s}]}

    async def safe(fn, *a):
        try:
            return text(await asyncio.to_thread(fn, *a))
        except MailError as e:
            return text(f"Error: {e}")

    @tool("imap_mail_find_person", "The IMAP mail account (see <routing> for which work area): find a person's email address by name in the "
          "inbox and sent mail. Speech mishears names, so parts and sound-alikes of the name are tried too.",
          {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
    async def find(args):
        return await safe(find_person, args.get("name", ""))

    @tool("imap_mail_recent", "IMAP mail: the latest mails to and from an address, with their text and Message-ID. "
          "Read these before writing to someone: language, tone, greeting, sign-off and what you've talked about.",
          {"type": "object", "properties": {"address": {"type": "string"}, "count": {"type": "integer"}},
           "required": ["address"]})
    async def recent(args):
        return await safe(recent_mail, args.get("address", ""), int(args.get("count") or 8))

    @tool("imap_mail_draft", "IMAP mail: save a draft in Drafts (shows up in the mail app too), or replace one "
          "(draft_id), or answer in a thread (reply_to = the Message-ID). Returns the draft with its id. "
          "Nothing is sent.",
          {"type": "object", "properties": {"to": {"type": "array", "items": {"type": "string"}},
                                            "subject": {"type": "string"}, "body": {"type": "string"},
                                            "draft_id": {"type": "string"}, "reply_to": {"type": "string"}},
           "required": ["to", "subject", "body"]})
    async def draft(args):
        return await safe(save_draft, args.get("to") or [], args.get("subject", ""), args.get("body", ""),
                          args.get("draft_id", ""), args.get("reply_to", ""))

    @tool("imap_mail_send", "IMAP mail: send a saved draft. Pass its draft_id and exact to, subject and body; the "
          "user sees the draft and is asked first, and a changed draft is refused.",
          {"type": "object", "properties": {"draft_id": {"type": "string"}, "to": {"type": "string"},
                                            "subject": {"type": "string"}, "body": {"type": "string"}},
           "required": ["draft_id", "to", "subject", "body"]})
    async def send(args):
        return await safe(send_draft, args.get("draft_id", ""), args.get("to", ""), args.get("subject", ""),
                          args.get("body", ""))

    return [find, recent, draft, send]
