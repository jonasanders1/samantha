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
    companies = _fiken("/companies", token) or []
    if not companies:
        return "The Fiken key works but sees no company."
    co = companies[0]
    slug, name = co.get("slug"), co.get("name", "")
    if what == "company":
        return "Fiken sees: " + ", ".join(c.get("name", "?") for c in companies)
    today = date.today().isoformat()
    lines = []
    if what in ("unpaid", "invoices"):
        params = {"settled": "false"} if what == "unpaid" else {"pageSize": 15, "sortBy": "issueDate desc"}
        rows = _fiken(f"/companies/{slug}/invoices", token, **params) or []
        if search:
            rows = [r for r in rows if search.lower() in json.dumps(r, ensure_ascii=False).lower()]
        rows.sort(key=lambda r: r.get("dueDate") or "")
        title = "Unpaid customer invoices" if what == "unpaid" else "Latest customer invoices"
        lines.append(f"{title} in {name} ({len(rows)}):")
        for r in rows[:15]:
            late = " OVERDUE" if what == "unpaid" and (r.get("dueDate") or "9") < today else ""
            cust = (r.get("customer") or {}).get("name", "?")
            paid = "" if what == "unpaid" else (" paid" if r.get("settled") else " unpaid")
            lines.append(f"- #{r.get('invoiceNumber', '?')} {cust}: {_kr(r.get('gross'))}, due "
                         f"{r.get('dueDate', '?')}{late}{paid}")
    elif what == "bills":
        rows = _fiken(f"/companies/{slug}/purchases", token, settled="false") or []
        rows.sort(key=lambda r: r.get("dueDate") or "")
        lines.append(f"Unpaid supplier bills in {name} ({len(rows)}):")
        for r in rows[:15]:
            sup = (r.get("supplier") or {}).get("name") or r.get("identifier") or "?"
            gross = sum(int(l.get("grossAmount") or l.get("gross") or 0) for l in r.get("lines") or [])
            late = " OVERDUE" if (r.get("dueDate") or "9") < today else ""
            lines.append(f"- {sup}: {_kr(gross)}, due {r.get('dueDate', '?')}{late}")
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
            ev = (p.get("eventSet") or [{}])[0]
            where = ", ".join(x for x in (ev.get("city"), ev.get("country")) if x)
            out.append(f"Package {p.get('packageNumber', '?')} ({p.get('productName', 'Bring')}): "
                       f"{ev.get('description', p.get('statusDescription', '?'))}"
                       f"{' in ' + where if where else ''}, {(ev.get('dateIso') or '')[:16].replace('T', ' ')}")
            for e in (p.get("eventSet") or [])[1:4]:
                out.append(f"  earlier: {e.get('description', '')} ({(e.get('dateIso') or '')[:10]})")
    return "\n".join(out) or f"Bring has nothing for {q!r}."
