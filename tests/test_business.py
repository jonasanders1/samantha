"""Fiken and Bring: a company's own key, read-only, blocked in other companies' work; Ruter via Entur."""
from datetime import timedelta as business_td

from samantha import business, routing


def test_tools_belong_to_their_company(monkeypatch):
    monkeypatch.setattr(routing, "owners", lambda: {"samantha_fiken": "acme", "samantha_bring": "acme"})
    monkeypatch.setattr(routing.profile, "projects", lambda: {"acme": {}, "globex": {}})
    assert routing.owner_of("mcp__samantha__fiken") == "acme"
    assert routing.cross_project("globex", "mcp__samantha__bring").startswith("Blocked")
    assert routing.cross_project("acme", "mcp__samantha__fiken") == ""


def test_no_key_gives_setup_steps(monkeypatch):
    monkeypatch.setattr(business, "owner", lambda kind: "acme")
    monkeypatch.setattr(business, "keychain", lambda s, a: None)
    assert "-s samantha-fiken -a acme" in business.fiken()
    assert "-s samantha-bring -a acme" in business.bring("370")


def test_only_get_requests(monkeypatch):
    seen = []
    monkeypatch.setattr(business, "owner", lambda kind: "acme")
    monkeypatch.setattr(business, "keychain", lambda s, a: "per@example.com k" if "bring" in s else "tok")

    class R:
        def __init__(self, b): self.b = b
        def read(self): return self.b
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def fake(req, timeout=0):
        seen.append(req.get_method())
        if "companies" in req.full_url and "/invoices" not in req.full_url:
            return R(b'[{"slug":"acme-as","name":"Acme AS"}]')
        if "invoices" in req.full_url:
            due = (business.date.today() - business_td(days=10)).isoformat()
            return R(('[{"invoiceNumber":7,"dueDate":"%s","gross":125000,"customer":{"name":"Globex"}}]' % due).encode())
        return R(b'{"consignmentSet":[{"packageSet":[{"packageNumber":"370","eventSet":[{"description":"Delivered","city":"OSLO","dateIso":"2026-12-14T10:00"}]}]}]}')

    monkeypatch.setattr(business.urllib.request, "urlopen", fake)
    out = business.fiken("unpaid")
    assert "#7 Globex: 1 250 kr" in out and "OVERDUE" in out
    assert "Delivered in OSLO" in business.bring("370")
    assert set(seen) == {"GET"}
