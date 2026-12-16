"""Light Markdown -> HTML (pure Python, tested) -> NSAttributedString in Samantha's colours, for the result card.
Handles what reports use: headings, bullet and numbered lists (one level of nesting), **bold**, `code`,
links and bare URLs (shown as the site name), small tables, and "Label: value" lines."""
from __future__ import annotations

import html
import re

from . import brand as _brand

URL = re.compile(r"(?<![\"'=(>])(https?://[^\s<>)\]]+[^\s<>)\].,;:!?'\"])")


def _site(url: str) -> str:
    m = re.match(r"https?://(?:www\.)?([^/?#]+)", url)
    return m.group(1) if m else url


def inline(text: str) -> str:
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', t)
    t = URL.sub(lambda m: f'<a href="{m.group(1)}">{_site(m.group(1))}</a>', t)
    return t


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def to_html(md: str) -> str:
    lines = str(md or "").replace("\r", "").split("\n")
    out: list[str] = []
    stack: list[tuple[str, int]] = []  # (ul|ol, indent)
    i = 0

    def close_lists(to_indent: int = -1):
        while stack and stack[-1][1] > to_indent:
            out.append(f"</{stack.pop()[0]}>")

    while i < len(lines):
        line = lines[i]
        # tables: a header row, a |---| row, then rows
        if "|" in line and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            close_lists()
            head = _cells(line)
            out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr>")
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in _cells(lines[i])) + "</tr>")
                i += 1
            out.append("</table>")
            continue
        m = re.match(r"^(\s*)([-*•]|\d+[.)])\s+(.*)", line)
        if m:
            indent, kind = len(m.group(1).expandtabs(4)), ("ol" if m.group(2)[0].isdigit() else "ul")
            if stack and indent < stack[-1][1]:
                close_lists(indent)
            if not stack or indent > stack[-1][1] or stack[-1][0] != kind:
                if stack and indent == stack[-1][1]:
                    out.append(f"</{stack.pop()[0]}>")
                out.append(f"<{kind}>")
                stack.append((kind, indent))
            out.append(f"<li>{inline(m.group(3))}</li>")
            i += 1
            continue
        if not line.strip() and stack:  # a blank line inside a list keeps the list (and its numbering) going
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and re.match(r"^\s*([-*•]|\d+[.)])\s+", lines[j]):
                i = j
                continue
        close_lists()
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        if h:
            out.append(f"<h{min(4, len(h.group(1)) + 1)}>{inline(h.group(2))}</h{min(4, len(h.group(1)) + 1)}>")
        elif re.match(r"^\s*([A-Z][\w ()/-]{1,30}):\s*$", line):  # "Not checked:" on its own line = a heading
            out.append(f"<h4>{inline(line.strip().rstrip(':'))}</h4>")
        elif line.strip():
            lv = re.match(r"^([A-Z][\w ()/-]{1,24}):\s+(.+)$", line.strip())  # "Price: 1999 NOK"
            out.append(f"<p><b>{inline(lv.group(1))}:</b> {inline(lv.group(2))}</p>" if lv
                       else f"<p>{inline(line.strip())}</p>")
        i += 1
    close_lists()
    return "".join(out)


CSS = """
body { font-family: 'Inter', -apple-system, 'SF Pro Text'; font-size: 13.5px; color: #c9c5be; line-height: 1.35; }
p { margin: 0 0 6px 0; }
b { color: #ffffff; font-weight: 600; }
h2, h3 { color: #ffffff; font-size: 15px; font-weight: 600; margin: 10px 0 4px 0; }
h4 { color: #a29e97; font-size: 11.5px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase;
     margin: 10px 0 4px 0; }
ul, ol { margin: 0 0 6px 0; padding-left: 18px; }
li { margin: 0 0 3px 0; }
a { color: ACCENT; text-decoration: none; }
code { font-family: 'SF Mono', Menlo; font-size: 12px; color: CODE; }
table { border-collapse: collapse; margin: 4px 0 8px 0; }
th { color: #a29e97; font-weight: 600; font-size: 12px; text-align: left; padding: 3px 10px 3px 0;
     border-bottom: 1px solid #2d2c34; }
td { padding: 3px 10px 3px 0; border-bottom: 1px solid #26252b; }
"""
CSS = CSS.replace("ACCENT", _brand.COLORS["accent"]).replace("CODE", _brand.COLORS["code"])  # the brand's, one place


def attributed(md: str):
    """NSAttributedString for an NSTextView (main thread only: AppKit's HTML import)."""
    from AppKit import NSAttributedString
    from Foundation import NSData

    doc = f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{to_html(md)}</body></html>"
    data = NSData.dataWithBytes_length_(doc.encode("utf-8"), len(doc.encode("utf-8")))
    s, _ = NSAttributedString.alloc().initWithHTML_documentAttributes_(data, None)
    return s
