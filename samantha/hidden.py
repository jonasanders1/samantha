"""Hide secrets before anything reaches Claude: API keys, tokens, private keys, passwords, one-time codes, card
numbers and national ID numbers become placeholders like [SECRET_1].

The real values stay in this process's memory only (cleared after TTL_S and on restart). Nothing puts them back
into what Claude sends anywhere: Samantha never types passwords or codes. The one way back is her voice, which
is local: a one-time code is read out loud when she says its placeholder. Logs and the transcript are masked too.

Where it runs: the <mac> snapshot (clipboard, browser page) and your request (guard.py), every MCP tool result
and Bash output in the guard and the workers (a PostToolUse hook), the guard log and the transcript.
Not covered: screenshots (Claude sees the pixels) and Claude Code's own file tools (Read, Grep) in workers.
"""
from __future__ import annotations

import re
import threading
import time

TTL_S = 600
ENABLED = [True]
_lock = threading.Lock()
_vault: dict[str, tuple[str, str, float]] = {}  # placeholder -> (value, kind, when)
_by_value: dict[str, str] = {}
_n = [0]
PLACEHOLDER = re.compile(r"\[SECRET_(\d+)\]")
SPOKEN = {"code": None, "password": "a hidden password", "key": "a hidden key", "card": "a hidden card number",
          "id": "a hidden ID number"}

_KEYS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"\b(?:sk|rk|pk)-(?:ant-|proj-|live_|test_)?[A-Za-z0-9_-]{16,}",
    r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}",
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}",
    r"\bglpat-[A-Za-z0-9_-]{20,}", r"\bnvapi-[A-Za-z0-9_-]{20,}", r"\bAKIA[0-9A-Z]{16}\b",
    r"\bAIza[0-9A-Za-z_-]{35}\b", r"\bxox[abprs]-[A-Za-z0-9-]{10,}", r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}",
    r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    r"(?<=Bearer )[A-Za-z0-9_\-.=]{20,}",
]
KEY = re.compile("|".join(f"(?:{p})" for p in _KEYS), re.S)
# "password: hunter2", "passord = ...", "api_key: ..." -> only the value is hidden
LABELLED = re.compile(
    r"(?P<label>\b(?:password|passord|passwd|pwd|passcode|pin(?:kode)?|secret|api[_ -]?key|access[_ -]?token|"
    r"auth[_ -]?token|client[_ -]?secret|token)\b\s*(?:is|er)?\s*[:=]\s*)(?P<value>[^\s,;\"'<>]{4,})", re.I)
# a 4-8 digit code within a few words after a word that says it's a code
CODE = re.compile(
    r"(?P<label>\b(?:code|kode|codes|verification|verifisering\w*|engangskode|sikkerhetskode|otp|2fa|passcode|"
    r"one[- ]time|pin)\b[^\d\n]{0,40}?)(?P<value>\b(?:G-)?\d{3}[ -]?\d{3}\b|\b\d{4,8}\b)", re.I)
CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
NATIONAL_ID = re.compile(r"\b\d{6}[ ]?\d{5}\b")  # Norwegian fødselsnummer (checked with its control digits)


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def _fnr(digits: str) -> bool:
    d = [int(c) for c in digits]
    if not (1 <= d[0] * 10 + d[1] <= 71 and 1 <= (d[2] * 10 + d[3]) % 40 <= 12):
        return False
    k1 = 11 - sum(a * b for a, b in zip([3, 7, 6, 1, 8, 9, 4, 5, 2], d)) % 11
    k2 = 11 - sum(a * b for a, b in zip([5, 4, 3, 2, 7, 6, 5, 4, 3, 2], d)) % 11
    return (k1 % 11 if k1 != 11 else 0) == d[9] and (k2 % 11 if k2 != 11 else 0) == d[10] and k1 != 10 and k2 != 10


def _expire() -> None:
    now = time.time()
    for ph, (value, _, when) in list(_vault.items()):
        if now - when > TTL_S:
            _vault.pop(ph, None)
            _by_value.pop(value, None)


def _put(value: str, kind: str) -> str:
    with _lock:
        ph = _by_value.get(value)
        if ph and ph in _vault:
            _vault[ph] = (value, kind, time.time())
            return ph
        _n[0] += 1
        ph = f"[SECRET_{_n[0]}]"
        _vault[ph] = (value, kind, time.time())
        _by_value[value] = ph
        return ph


def _mask_known(text: str) -> str:
    with _lock:
        _expire()
        known = sorted(_by_value.items(), key=lambda kv: -len(kv[0]))
    for value, ph in known:
        if len(value) >= 4 and value in text:
            text = text.replace(value, ph)
    return text


def hide(text: str) -> str:
    """Replace secrets in text with placeholders (values seen before keep their placeholder)."""
    if not ENABLED[0] or not text or not isinstance(text, str):
        return text
    text = _mask_known(text)
    text = KEY.sub(lambda m: _put(m.group(0), "key"), text)
    text = LABELLED.sub(lambda m: m.group("label") + (m.group("value") if PLACEHOLDER.fullmatch(m.group("value"))
                                                      else _put(m.group("value"), "password")), text)
    text = CODE.sub(lambda m: m.group("label") + _put(m.group("value"), "code"), text)

    def card(m):
        digits = re.sub(r"\D", "", m.group(0))
        return _put(m.group(0), "card") if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)

    def fnr(m):
        digits = m.group(0).replace(" ", "")
        return _put(m.group(0), "id") if _fnr(digits) else m.group(0)

    text = CARD.sub(card, text)
    return NATIONAL_ID.sub(fnr, text)


def looks_like_password(text: str) -> bool:
    """One copied word that looks generated: 10-128 chars, no spaces, three of upper/lower/digit/symbol, not a
    link or path. Typical of a password manager's copy button."""
    t = (text or "").strip()
    if not (10 <= len(t) <= 128) or re.search(r"\s", t) or re.match(r"^(https?://|www\.|/|~|[\w.+-]+@)", t):
        return False
    kinds = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    return kinds >= 3 and not re.fullmatch(r"[A-Za-z]+[-_.][A-Za-z0-9_.-]+", t)


def hide_clipboard(text: str) -> str:
    if ENABLED[0] and looks_like_password(text):
        return _put(text.strip(), "password")
    return hide(text)


def for_speech(text: str) -> str:
    """What she says out loud: one-time codes come back (spoken locally), other secrets are named, not read."""
    def back(m):
        with _lock:
            item = _vault.get(m.group(0))
        if not item:
            return "a hidden value"
        value, kind, _ = item
        return value if SPOKEN.get(kind) is None else SPOKEN[kind]
    return PLACEHOLDER.sub(back, text) if text else text


def refuse_typing(text: str) -> str | None:
    """A typing tool was given a placeholder: she never types secrets. Returns the reason, or None."""
    if text and PLACEHOLDER.search(str(text)):
        return ("That's a hidden secret (a password, key or code). I never type those: ask the user to type it "
                "themselves.")
    return None


def hide_deep(obj):
    """hide() every string in a tool result (lists, dicts, MCP content blocks). Returns (new, changed)."""
    if isinstance(obj, str):
        new = hide(obj)
        return new, new != obj
    if isinstance(obj, list):
        out, changed = [], False
        for x in obj:
            y, c = hide_deep(x)
            out.append(y)
            changed |= c
        return out, changed
    if isinstance(obj, dict):
        out, changed = {}, False
        for k, v in obj.items():
            if k in ("type", "mimeType", "data", "id", "tool_use_id", "name"):
                out[k] = v
                continue
            y, c = hide_deep(v)
            out[k] = y
            changed |= c
        return out, changed
    return obj, False


async def post_tool_hook(input_data, tool_use_id, context):
    """PostToolUse: hide secrets in MCP tool results and Bash output before the model reads them."""
    if not ENABLED[0]:
        return {}
    name = str(input_data.get("tool_name", ""))
    resp = input_data.get("tool_response")
    if name.startswith("mcp__"):
        new, changed = hide_deep(resp)
        if changed:
            return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedMCPToolOutput": new}}
    elif name == "Bash" and isinstance(resp, dict):
        new, changed = hide_deep({k: resp.get(k) for k in resp})
        if changed:
            return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": {**resp, **new}}}
    return {}


def clear() -> None:
    with _lock:
        _vault.clear()
        _by_value.clear()


PROMPT = ("Text like [SECRET_1] is a secret hidden from you on purpose (password, key, one-time code, card or ID "
          "number). Refer to it by its placeholder. Never type it, and never put it in a message, email, file or "
          "command; if it must be entered, ask the user to do it. To read a one-time code to the user, just say "
          "the placeholder: it's spoken correctly on the Mac.")
