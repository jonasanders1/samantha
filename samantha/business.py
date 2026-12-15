"""Read-only access to a company's own accounts: Fiken (bookkeeping) and Bring (parcel tracking).

Each key belongs to one company context: it lives in the macOS Keychain under service "samantha-fiken" or
"samantha-bring" with the context's name as the account (e.g. account "acme"). The tools are tagged to that
context in its context.yaml (tools: samantha_fiken / samantha_bring), so the Gate blocks them in other
companies' work. Only GET requests are made: nothing is created, changed or sent.
"""
from __future__ import annotations

import json
import subprocess
import urllib.parse
import urllib.request
from datetime import date
from typing import Callable

FIKEN = "https://api.fiken.no/api/v2"
BRING_TRACK = "https://api.bring.com/tracking/api/v2/tracking.json"


def keychain(service: str, account: str, run: Callable = subprocess.run) -> str | None:
    p = run(["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True, text=True)
    return p.stdout.strip() or None if p.returncode == 0 else None


def owner(kind: str) -> str:
    """The context whose account this is (from context.yaml tools), '' if none is set up."""
    from .routing import owners

    return owners().get(f"samantha_{kind}", "")


def _get(url: str, headers: dict) -> object:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers}, method="GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def _setup_hint(kind: str, ctx: str) -> str:
    acct = ctx or "<company>"
    if kind == "fiken":
        return (f"Fiken isn't connected{' for ' + ctx.capitalize() if ctx else ''}. In Fiken: click your name (top right) "
                "> Rediger konto > API > create a personal API key (the company needs the API module on: Innstillinger "
                "og abonnement > Abonnement og tillegg). Then in Terminal: security "
                f"add-generic-password -s samantha-fiken -a {acct} -w '<the key>'")
    return (f"Bring isn't connected{' for ' + ctx.capitalize() if ctx else ''}. In Mybring: your profile menu > "
            "Profile and settings > API access > generate a key. Then in Terminal: security add-generic-password -s samantha-bring "
            f"-a {acct} -w '<your Mybring login email> <the key>'")


# ---------------------------------------------------------------- Fiken

def _fiken(path: str, token: str, **params) -> object:
    q = ("?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})) if params else ""
    return _get(f"{FIKEN}{path}{q}", {"Authorization": f"Bearer {token}"})


def _fiken_all(path: str, token: str, max_pages: int = 20, **params) -> list:
    """Every page of a Fiken list (100 per page)."""
    out = []
    for page in range(max_pages):
        rows = _fiken(path, token, pageSize=100, page=page, **params) or []
        out += rows
        if len(rows) < 100:
            break
    return out


def _kr(ore) -> str:
    try:
        return f"{int(ore) / 100:,.0f} kr".replace(",", " ")
    except (TypeError, ValueError):
        return "?"


def fiken(what: str = "unpaid", search: str = "") -> str:
    """what: 'unpaid' (customer invoices not paid, overdue first), 'bills' (supplier bills not paid),
    'invoices' (latest customer invoices), 'company' (which company the key sees)."""
    ctx = owner("fiken")
    token = keychain("samantha-fiken", ctx) if ctx else None
    if not token:
        return _setup_hint("fiken", ctx)
    token, _, want = token.partition(" ")   # "<token> <company slug>": a key can see several companies
    companies = _fiken("/companies", token) or []
    if not companies:
        return "The Fiken key works but sees no company."
    co = next((c for c in companies if c.get("slug") == want), companies[0])
    slug, name = co.get("slug"), co.get("name", "")
    if what == "company":
        return "Fiken sees: " + ", ".join(c.get("name", "?") for c in companies)
    from datetime import timedelta

    today = date.today().isoformat()
    lines = []
    if what == "unpaid":
        rows = _fiken_all(f"/companies/{slug}/invoices", token, settled="false")
        rows = [r for r in rows if not (r.get("sale") or {}).get("settled")]
        if search:
            rows = [r for r in rows if search.lower() in json.dumps(r, ensure_ascii=False).lower()]
        cut = (date.today() - timedelta(days=365)).isoformat()
        recent = sorted([r for r in rows if (r.get("dueDate") or "") >= cut], key=lambda r: r.get("dueDate") or "")
        old = [r for r in rows if (r.get("dueDate") or "") < cut]
        lines.append(f"Unpaid customer invoices in {name}, due in the last year or later ({len(recent)}):")
        for r in recent[:20]:
            late = " OVERDUE" if (r.get("dueDate") or "9") < today else ""
            lines.append(f"- #{r.get('invoiceNumber', '?')} {(r.get('customer') or {}).get('name', '?')}: "
                         f"{_kr(r.get('gross'))}, due {r.get('dueDate', '?')}{late}")
        if old:
            lines.append(f"Plus {len(old)} older unpaid invoices (due {min(r.get('dueDate') or '' for r in old)[:4]}"
                         f" to {max(r.get('dueDate') or '' for r in old)[:4]}), {_kr(sum(int(r.get('gross') or 0) for r in old))}"
                         " in total: probably never collected or not marked paid.")
    elif what == "invoices":
        since = (date.today() - timedelta(days=60)).isoformat()
        rows = _fiken_all(f"/companies/{slug}/invoices", token, issueDateGe=since)
        if search:
            rows = [r for r in rows if search.lower() in json.dumps(r, ensure_ascii=False).lower()]
        rows.sort(key=lambda r: (r.get("issueDate") or "", r.get("invoiceNumber") or 0), reverse=True)
        lines.append(f"Customer invoices in {name} since {since} ({len(rows)}):")
        for r in rows[:15]:
            paid = "paid" if (r.get("sale") or {}).get("settled") else "unpaid"
            lines.append(f"- #{r.get('invoiceNumber', '?')} {r.get('issueDate', '?')} "
                         f"{(r.get('customer') or {}).get('name', '?')}: {_kr(r.get('gross'))}, {paid}")
    elif what == "bills":
        since = (date.today() - timedelta(days=180)).isoformat()
        rows = [r for r in _fiken_all(f"/companies/{slug}/purchases", token, dateGe=since)
                if not r.get("paid") and not r.get("deleted")]
        rows.sort(key=lambda r: r.get("dueDate") or r.get("date") or "")
        lines.append(f"Unpaid supplier bills in {name} from the last 6 months ({len(rows)}):")
        for r in rows[:15]:
            sup = (r.get("supplier") or {}).get("name") or "?"
            gross = sum(int(l.get("netPrice") or 0) + int(l.get("vat") or 0) for l in r.get("lines") or [])
            due = r.get("dueDate") or r.get("date") or "?"
            late = " OVERDUE" if r.get("dueDate") and r["dueDate"] < today else ""
            lines.append(f"- {sup}: {_kr(gross)}, {'due' if r.get('dueDate') else 'dated'} {due}{late}")
    else:
        return "Ask for unpaid, bills, invoices or company."
    if len(lines) == 1:
        lines.append("- none")
    return "\n".join(lines)


# ---------------------------------------------------------------- Bring

def bring(query: str) -> str:
    """Where a parcel is: by shipment number, package number or reference (e.g. an order number)."""
    ctx = owner("bring")
    cred = keychain("samantha-bring", ctx) if ctx else None
    if not cred or " " not in cred:
        return _setup_hint("bring", ctx)
    uid, key = cred.split(" ", 1)
    q = (query or "").strip()
    if not q:
        return "Give me a tracking number or order reference."
    d = _get(f"{BRING_TRACK}?q={urllib.parse.quote(q)}", {"X-Mybring-API-Uid": uid, "X-Mybring-API-Key": key,
                                                            "X-Bring-Client-URL": "https://github.com/samantha"})
    out = []
    for c in (d or {}).get("consignmentSet") or []:
        if c.get("error"):
            out.append(f"{q}: {c['error'].get('message', 'not found')}")
            continue
        for p in c.get("packageSet") or []:
            events = [e for e in p.get("eventSet") or [] if "notification" not in (e.get("description") or "").lower()
                      and "varsel" not in (e.get("description") or "").lower()] or p.get("eventSet") or [{}]
            ev = events[0]
            where = ", ".join(x for x in (ev.get("city"), ev.get("country")) if x)
            out.append(f"Package {p.get('packageNumber', '?')} ({p.get('productName', 'Bring')}): "
                       f"{ev.get('description', p.get('statusDescription', '?'))}"
                       f"{' in ' + where if where else ''}, {(ev.get('dateIso') or '')[:16].replace('T', ' ')}")
            for e in events[1:4]:
                out.append(f"  earlier: {e.get('description', '')} ({(e.get('dateIso') or '')[:10]})")
    return "\n".join(out) or f"Bring has nothing for {q!r}."
