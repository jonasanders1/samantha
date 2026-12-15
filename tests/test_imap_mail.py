"""Acme mail over IMAP/SMTP with a fake Domeneshop: drafts go to Drafts, only the approved draft is sent."""
import asyncio
from email.message import EmailMessage

import pytest

from samantha import imap_mail as cm
from samantha.agent_core import Gate
from samantha.routing import cross_project, owner_of


def mail(frm, to, subject, body, mid):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = frm, to, subject, mid
    m["Date"] = "Mon, 1 Dec 2026 10:00:00 +0100"
    m.set_content(body)
    return m.as_bytes()


class FakeIMAP:
    def __init__(self, store):
        self.store, self.cur = store, None

    def list(self):
        return "OK", [b'(\\HasNoChildren) "." INBOX', b'(\\HasNoChildren \\Sent) "." INBOX.Sent',
                      b'(\\HasNoChildren \\Drafts) "." INBOX.Drafts']

    def select(self, folder, readonly=False):
        self.cur = folder.strip('"')
        return ("OK", [b"1"]) if self.cur in self.store else ("NO", [])

    def uid(self, cmd, *args):
        box = self.store[self.cur]
        if cmd == "SEARCH":
            args = [a for a in args if a not in ("CHARSET", "UTF-8")]
            field, needle = (args[0], args[1].strip('"')) if args[0] != "HEADER" else (args[1], args[2].strip('"'))
            import email
            hits = [u for u, raw in box.items() if not raw.get("deleted") and
                    needle.lower() in str(email.message_from_bytes(raw["data"]).get(field, "")).lower()]
            return "OK", [" ".join(map(str, hits)).encode()]
        if cmd == "FETCH":
            return "OK", [(b"x", box[int(args[0])]["data"]), b")"]
        if cmd == "STORE":
            box[int(args[0])]["deleted"] = True
            return "OK", []

    def expunge(self):
        for box in self.store.values():
            for u in [u for u, r in box.items() if r.get("deleted")]:
                del box[u]

    def append(self, folder, flags, when, data):
        box = self.store[folder.strip('"')]
        box[max(box, default=0) + 1] = {"data": data}
        return "OK", []

    def logout(self):
        pass


class FakeSMTP:
    sent = []

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)

    def quit(self):
        pass


@pytest.fixture
def box(monkeypatch):
    store = {"INBOX": {1: {"data": mail("Per Larsen <per@larsen.example>", "alex@acme.example", "Banken", "Hei Alex", "<a@x>")}},
             "INBOX.Sent": {1: {"data": mail("alex@acme.example", "Per Larsen <per@larsen.example>", "Re: banken",
                                             "Hei Per,\n\nTakk!\n\n> gammelt sitat", "<b@x>")}},
             "INBOX.Drafts": {}}
    s = {**cm.DEFAULTS, "email": "alex@acme.example", "username": "u", "password": "p"}
    monkeypatch.setattr(cm, "load", lambda run=None: s)
    monkeypatch.setattr(cm, "imap", lambda s=None: FakeIMAP(store))
    monkeypatch.setattr(cm, "smtp", lambda s=None: FakeSMTP())
    FakeSMTP.sent = []
    return store


def test_find_person_from_a_misheard_name(box):
    assert "per@larsen.example" in cm.find_person("Peer Larsen")


def test_recent_mail_reads_both_ways_without_quotes(box):
    out = cm.recent_mail("per@larsen.example")
    assert "Hei Alex" in out and "Takk!" in out and "gammelt sitat" not in out


def test_draft_lands_in_drafts_with_the_tag_and_nothing_is_sent(box):
    out = cm.save_draft(["per@larsen.example"], "ID til banken", "Hei Per,\n\nKan du sende meg ID-en?\n\nHilsen Alex",
                        reply_to="<a@x>")
    assert len(box["INBOX.Drafts"]) == 1 and not FakeSMTP.sent
    assert "Sent by Samantha" in out and "Draft id: <" in out
    did = out.split("\n")[0].split(": ", 1)[1]
    cm.save_draft(["per@larsen.example"], "ID til banken", "Hei Per, ny tekst", draft_id=did)
    assert len(box["INBOX.Drafts"]) == 1  # replaced, not duplicated


def test_send_only_the_approved_draft(box):
    did = cm.save_draft(["per@larsen.example"], "ID til banken", "Kan du sende meg ID-en?").split("\n")[0].split(": ", 1)[1]
    with pytest.raises(cm.MailError):
        cm.send_draft(did, "someone@else.no", "ID til banken", "Kan du sende meg ID-en?")
    assert not FakeSMTP.sent
    assert cm.send_draft(did, "per@larsen.example", "ID til banken", "Kan du sende meg ID-en?").startswith("Sent")
    assert len(FakeSMTP.sent) == 1 and not box["INBOX.Drafts"] and len(box["INBOX.Sent"]) == 2


def test_send_question_is_one_plain_sentence_with_the_draft_on_screen(box):
    did = cm.save_draft(["Per Larsen <per@larsen.example>"], "ID til banken", "Kan du sende meg ID-en?").split("\n")[0][10:]
    gate = Gate(confirm=lambda q: False, who="Task Email to Per")
    q = gate.question("mcp__samantha__imap_mail_send", {"draft_id": did, "to": "per@larsen.example"})
    assert q == 'Task Email to Per: The email to Per Larsen, "ID til banken", is ready. Send it?'
    assert "Kan du sende meg ID-en?" in q.details


def test_reading_and_drafting_need_no_yes_sending_does():
    gate = Gate(confirm=lambda q: False, worker=True)
    run = lambda name: asyncio.run(gate.decide(name, {"to": ["x"], "subject": "s", "body": "b"}))[0]  # noqa: E731
    assert run("mcp__samantha__imap_mail_recent") and run("mcp__samantha__imap_mail_draft")
    assert not run("mcp__samantha__imap_mail_send")


def test_imap_mail_belongs_to_its_work_area_only():
    assert owner_of("mcp__samantha__imap_mail_draft") == "acme"
    assert cross_project("globex", "mcp__samantha__imap_mail_send")
    assert not cross_project("acme", "mcp__samantha__imap_mail_send")


def test_keychain_roundtrip_never_puts_the_secret_on_the_command_line():
    calls, kept = [], {}

    def run(cmd, input=None, **kw):
        calls.append((cmd, input))
        class P: returncode, stdout = 0, ""
        if cmd[:2] == ["security", "-i"]:
            kept["v"] = input.split(" -w ")[1].strip()
        elif "find-generic-password" in cmd:
            P.stdout = kept.get("v", "")
        return P
    cm.save({"username": "u", "password": "hemmelig \"pw\""}, run)
    assert all("hemmelig" not in " ".join(c) for c, _ in calls)
    assert cm.load(run)["password"] == 'hemmelig "pw"'


def test_non_ascii_names_are_searched_as_utf8_literals():
    class M:
        literal = None
        def uid(self, *a):
            self.args = a
            return "OK", [b"7"]
    m = M()
    assert cm._search(m, "FROM", cm._q("Håkon")) == [b"7"]
    assert m.literal == "Håkon".encode() and "Håkon" not in m.args
