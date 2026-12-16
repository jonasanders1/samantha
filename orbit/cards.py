"""Result-card content as native views: a one-row table becomes stat tiles, a wider table a tidy grid that never
breaks a word (it scrolls sideways when it doesn't fit), "::stages Deep=1h 32m; Light=4h 41m" a stacked bar, and
everything else the usual Markdown text. Main thread only (AppKit).

The parsing (blocks, tiles, short dates) is plain Python and tested; the views use panel.py's builders."""
from __future__ import annotations

import re
from datetime import date

from . import brand as _brand

# -- plain Python -----------------------------------------------------------------------------------------
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def blocks(md: str) -> list[tuple[str, object]]:
    """[("table", (head, rows)) | ("stages", [(label, value)]) | ("md", text)] in order."""
    lines = str(md or "").replace("\r", "").split("\n")
    out: list[tuple[str, object]] = []
    buf: list[str] = []

    def flush():
        text = "\n".join(buf).strip()
        if text:
            out.append(("md", text))
        buf.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" in line and i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            flush()
            head, rows = _cells(line), []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            out.append(("table", (head, rows)))
            continue
        m = re.match(r"^\s*::stages\s+(.*)$", line)
        if m:
            flush()
            parts = [p.split("=", 1) for p in m.group(1).split(";") if "=" in p]
            out.append(("stages", [(a.strip(), b.strip()) for a, b in parts]))
            i += 1
            continue
        buf.append(line)
        i += 1
    flush()
    return out


def short_date(text: str, today: date | None = None) -> str:
    """'2026-12-14' -> 'Sun 14 Dec'; '2026-12-14 07:30' -> 'Sun 14 Dec 07:30'; other years keep the year."""
    s = str(text or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2})(?::\d{2})?)?", s)
    if not m:
        return s
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return s
    today = today or date.today()
    out = f"{d:%a} {d.day} {d:%b}" + ("" if d.year == today.year else f" {d.year}")
    return out + (f" {m.group(4)}" if m.group(4) else "")


def is_tiles(head: list[str], rows: list[list[str]]) -> bool:
    """One row of values (label row = header) -> tiles; a two-column "label | value" table too."""
    if len(rows) == 1 and len(head) >= 2:
        return True
    return len(head) == 2 and not head[0].strip() and 1 <= len(rows) <= 8


def tiles(head: list[str], rows: list[list[str]]) -> list[tuple[str, str, str]]:
    """[(label, value, sub)]: '90 · excellent' or '90 (excellent)' -> value '90', sub 'excellent'."""
    pairs = list(zip(head, rows[0])) if len(rows) == 1 and head[0].strip() else [(r[0], r[1]) for r in rows
                                                                               if len(r) >= 2]
    out = []
    for label, val in pairs:
        val = short_date(val)
        m = re.fullmatch(r"(.+?)\s*(?:·\s*|\()(.+?)\)?", val)
        value, sub = (m.group(1), m.group(2)) if m and len(m.group(1)) <= 12 else (val, "")
        out.append((re.sub(r"\*\*", "", label), value, sub))
    return out


def tile_columns(n: int) -> int:
    return n if n <= 4 else (3 if n in (5, 6, 9) else 4)


# -- views (AppKit) ---------------------------------------------------------------------------------------
_FLIPPED = []


def _flipped_class():
    """One flipped NSView subclass for scroll documents (Objective-C class names are global: define it once)."""
    if not _FLIPPED:
        from AppKit import NSView

        class SamFlippedDoc(NSView):
            def isFlipped(self):
                return True

        _FLIPPED.append(SamFlippedDoc)
    return _FLIPPED[0]


STAGE_SHADES = ["#c4560b", _brand.COLORS["accent"], "#ffd3b0", "#4a4752"]  # deep, light, REM, awake: shades of the accent


def _minutes(v: str) -> float:
    h = re.search(r"(\d+)\s*h", v)
    m = re.search(r"(\d+)\s*m", v)
    return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0)


def build(md: str, width: float, max_h: float = 460.0):
    """The card's details as one view (scrolls when taller than max_h)."""
    from AppKit import NSMakeRect, NSScrollView

    from . import panel as P

    views = []
    for kind, data in blocks(md):
        if kind == "table":
            head, rows = data
            if not rows:
                continue
            views.append(_tiles_view(tiles(head, rows), width) if is_tiles(head, rows) else _grid(head, rows, width))
        elif kind == "stages":
            views.append(_stages_view(data, width))
        else:
            views.append(P._markdown_view(data, width, 10_000))
    if not views:
        return None
    col = P._stack(views, spacing=14)
    col.layoutSubtreeIfNeeded()
    h = col.fittingSize().height
    if h <= max_h:
        return col

    doc = _flipped_class().alloc().initWithFrame_(NSMakeRect(0, 0, width, h))
    doc.addSubview_(col)
    col.leadingAnchor().constraintEqualToAnchor_(doc.leadingAnchor()).setActive_(True)
    col.topAnchor().constraintEqualToAnchor_(doc.topAnchor()).setActive_(True)
    col.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
    sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, width, max_h))
    sv.setDrawsBackground_(False)
    sv.setHasVerticalScroller_(True)
    sv.setAutohidesScrollers_(True)
    sv.setDocumentView_(doc)
    return P._size(sv, width, max_h)


def _tiles_view(items: list[tuple[str, str, str]], width: float):
    from . import panel as P
    from .brand import color

    from .brand import font

    gap = 8.0

    def fits(cols: int, size: float) -> bool:
        tw = (width - gap * (cols - 1)) / cols - 24
        return all(_text_width(v, font(size, "semibold")) <= tw and _text_width(l, font(11.5, "medium")) <= tw
                   and _text_width(s, font(12)) <= tw for l, v, s in items)

    cols = tile_columns(len(items))
    while cols > 2 and not fits(cols, 18):  # fewer, wider tiles before smaller numbers
        cols -= 1
    tw = (width - gap * (cols - 1)) / cols
    vsize = next((s for s in (22, 20, 18, 16, 14) if fits(cols, s)), 13)
    rows = []
    for r in range(0, len(items), cols):
        row = []
        for label, value, sub in items[r:r + cols]:
            parts = [P._label(label, 11.5, "medium", "hint", width=tw - 24, lines=1),
                     P._label(value, vsize, "semibold", "text", width=tw - 24, lines=1)]
            if sub:
                parts.append(P._label(sub, 12, "regular", "secondary2", width=tw - 24, lines=1))
            box = P._in_box(P.SamBox.alloc().initWithFill_stroke_radius_(color("strip"), None, 10),
                            P._stack(parts, spacing=3), 12, 10)
            P._size(box, w=tw)
            row.append(box)
        rows.append(P._stack(row, vertical=False, spacing=gap, align=3))  # top-aligned
    return P._stack(rows, spacing=gap)


def _text_width(text: str, f) -> float:
    from AppKit import NSAttributedString, NSFontAttributeName

    return NSAttributedString.alloc().initWithString_attributes_(text, {NSFontAttributeName: f}).size().width


def _grid(head: list[str], rows: list[list[str]], width: float):
    """Columns as wide as their longest cell (never a broken word); sideways scrolling when too wide."""
    from AppKit import NSMakeRect, NSScrollView

    from . import panel as P
    from .brand import font

    rows = [[short_date(c) for c in r] + [""] * (len(head) - len(r)) for r in rows]
    hf, cf, bf = font(11.5, "medium"), font(13), font(13, "medium")
    widths = []
    for j, h in enumerate(head):
        w = max([_text_width(h, hf)] + [_text_width(re.sub(r"\*\*", "", r[j]), bf if j == 0 else cf) for r in rows])
        widths.append(min(220.0, w + 2))
    gap = 16.0
    total = sum(widths) + gap * (len(widths) - 1)
    if total > width:  # tighter columns before scrolling
        gap = max(8.0, (width - sum(widths)) / max(1, len(widths) - 1))
        total = sum(widths) + gap * (len(widths) - 1)

    def line(cells, header=False):
        labels = []
        for j, (c, w) in enumerate(zip(cells, widths)):
            c = re.sub(r"\*\*", "", c)
            t = P._label(c, 11.5 if header else 13, "medium" if header or j == 0 else "regular",
                         "hint" if header else ("text" if j == 0 else "secondary"), width=w, lines=1)
            labels.append(P._size(t, w=w))
        return P._stack(labels, vertical=False, spacing=gap)

    def rule():
        from .brand import color

        return P._size(P.SamBox.alloc().initWithFill_stroke_radius_(color("border"), None, 0), max(total, 1), 1)

    parts = [line(head, True), rule()]
    for r in rows:
        parts += [line(r), rule()]
    grid = P._stack(parts, spacing=6)
    if total <= width:
        return grid
    grid.layoutSubtreeIfNeeded()
    h = grid.fittingSize().height

    doc = _flipped_class().alloc().initWithFrame_(NSMakeRect(0, 0, total, h))
    doc.addSubview_(grid)
    grid.leadingAnchor().constraintEqualToAnchor_(doc.leadingAnchor()).setActive_(True)
    grid.topAnchor().constraintEqualToAnchor_(doc.topAnchor()).setActive_(True)
    sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, width, h + 12))
    sv.setDrawsBackground_(False)
    sv.setHasHorizontalScroller_(True)
    sv.setAutohidesScrollers_(False)
    sv.setDocumentView_(doc)
    hint = P._label("Scroll sideways for more →", 11, tint="hint", lines=1)
    return P._stack([P._size(sv, width, h + 12), hint], spacing=4)


_BAR = []


def _bar_class():
    """A rounded bar split into parts [(amount, hex colour)], drawn in drawRect (so snapshots show it)."""
    if not _BAR:
        from AppKit import NSBezierPath, NSMakeRect, NSView

        from .brand import color

        class SamStackedBar(NSView):
            def drawRect_(self, rect):
                b = self.bounds()
                parts = getattr(self, "parts", None) or []
                total = sum(m for m, _ in parts) or 1.0
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 5, 5).addClip()
                x = 0.0
                for m, shade in parts:
                    w = b.size.width * m / total
                    color(shade).setFill()
                    NSBezierPath.fillRect_(NSMakeRect(x, 0, w + 0.5, b.size.height))
                    x += w

        _BAR.append(SamStackedBar)
    return _BAR[0]


def _stages_view(stages: list[tuple[str, str]], width: float):
    from AppKit import NSMakeRect

    from . import panel as P
    from .brand import color

    mins = [max(0.0, _minutes(v)) for _, v in stages]
    shades = [STAGE_SHADES[i % len(STAGE_SHADES)] for i in range(len(stages))]

    bar_view = _bar_class().alloc().initWithFrame_(NSMakeRect(0, 0, width, 12))
    bar_view.parts = list(zip(mins, shades))
    bar = P._size(bar_view, width, 12)

    legend = []
    for (label, value), shade in zip(stages, shades):
        dot = P._size(P.SamBox.alloc().initWithFill_stroke_radius_(color(shade), None, 4), 8, 8)
        legend.append(P._stack([dot, P._label(label, 12, "regular", "hint", lines=1, width=60),
                                P._label(value, 12.5, "medium", "text2", lines=1, width=70)],
                               vertical=False, spacing=5))
    return P._stack([P._label("Sleep stages", 11.5, "medium", "hint", lines=1), bar,
                     P._stack(legend, vertical=False, spacing=14)], spacing=8)
