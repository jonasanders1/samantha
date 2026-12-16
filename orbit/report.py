"""A background task's final report, split for the screen: what was said aloud (not shown again), a headline,
the body (markdown), and the sources (shown small at the bottom).

Workers are asked to write "<spoken sentences>\\nDetails:\\n**headline**\\n- bullets...\\nSources:\\n- links", but a
report may come flattened into one paragraph (inline "Spoken summary:", "Details:", "Sources" and "Label: ..."
parts). Both become the same structure, so every result card looks the same."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Report:
    spoken: str = ""
    headline: str = ""
    body: str = ""                  # markdown
    sources: list[str] = field(default_factory=list)


_SPOKEN = re.compile(r"(?i)\**spoken(?: summary)?:?\**\s*:?\s*")
_DETAILS = re.compile(r"(?im)^\s*\**details\s*:?\**\s*$|\n\s*\**details\s*:\**\s*|(?<=[.!?])\s+\**details\s*:\**\s+")
_SOURCES = re.compile(r"(?im)^\s*(?:#+\s*)?\**sources?\s*:?\**\s*$|(?<=[.!?)])\s+\**sources?\b\**\s*:?\s+")
# "Fiken errors (Dec 12 and 13, orders X and Y): Both come from..." -> a labelled bullet
_LABEL = re.compile(r"(?<=[.!?])\s+(?=(?:[A-Z][^.:!?]{2,90}?):\s)")


def _first_sentence(t: str) -> tuple[str, str]:
    m = re.search(r"(?<=[.!?])\s+(?=[A-Z0-9\"“*])", t)
    return (t[:m.start()].strip(), t[m.end():].strip()) if m else (t.strip(), "")


_BLOCK = re.compile(r"^\s*(?:\||::|[-*•]\s|\d+[.)]\s|#{1,6}\s|```)")


def _lead(t: str) -> tuple[str, str]:
    """(opening line, the rest) for a report without "Details:". A short first paragraph followed by structure
    (a table, a chart, bullets, a heading) is the headline; else the first sentence, but never past a line break,
    so a table or a list can't end up inside the headline."""
    m = re.search(r"\n\s*\n", t)
    if m and "\n" not in t[:m.start()].strip() and _BLOCK.match(t[m.end():]):
        return t[:m.start()].strip(), t[m.end():].strip()
    first, rest = _first_sentence(t)
    if "\n" in first:
        lines = first.split("\n", 1)
        if _BLOCK.match(lines[0]):  # it opens with the table or list itself
            return "", t
        first, rest = lines[0].strip(), (lines[1].strip() + ("\n" + rest if rest else "")).strip()
    return first, rest


def _bulletize(flat: str) -> str:
    """One long paragraph -> an opening line, then a bullet per "Label: text" part (label in bold)."""
    parts = _LABEL.split(flat.strip())
    if len(parts) == 1:
        sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])", flat.strip()) if s]
        if len(sentences) <= 2:
            return flat.strip()
        return "\n".join(f"- {s}" for s in sentences)
    intro = parts[0].strip()
    sentences = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])", intro) if x]
    out = ([f"- {x}" for x in sentences] if len(sentences) > 2 else [intro]) if intro else []
    for p in parts[1:]:
        label, _, rest = p.partition(": ")
        out.append(f"- **{label.strip()}:** {rest.strip()}")
    return "\n".join(out[:1] + [""] + out[1:]) if out and not out[0].startswith("- ") else "\n".join(out)


def _sources(text: str) -> list[str]:
    lines = [l.strip().lstrip("-*• ").strip() for l in text.strip().splitlines() if l.strip()]
    if len(lines) == 1 and "](" not in lines[0]:  # "Mail search, Acme mailbox (x@y)"
        lines = [x.strip() for x in re.split(r",\s+(?![^()]*\))", lines[0]) if x.strip()]
    return lines[:8]


def parse(text: str) -> Report:
    t = (text or "").strip()
    r = Report()
    m = _SOURCES.search(t)
    if m:
        r.sources, t = _sources(t[m.end():]), t[:m.start()].rstrip()
    m = _DETAILS.search(t)
    if m:
        spoken, details = t[:m.start()].strip(), t[m.end():].strip()
    else:
        spoken, details = _lead(t)
    # "Headline. Spoken summary: what was said." -> the headline stays, the spoken part isn't repeated
    sm = _SPOKEN.search(spoken)
    if sm:
        lead, said = spoken[:sm.start()].strip(), spoken[sm.end():].strip()
        r.spoken = said or lead
        r.headline = _first_sentence(lead)[0] if lead else ""
    else:
        r.spoken = spoken
    bold = re.match(r"\s*\*\*(.+?)\*\*\s*\n?", details)
    if bold:  # the worker's own one-line answer
        r.headline, details = bold.group(1).strip(), details[bold.end():].strip()
    if not r.headline:
        r.headline = _first_sentence(r.spoken)[0]
    if details and "\n" not in details and len(details) > 160:
        details = _bulletize(details)
    r.body = details.strip()
    return r
