"""Guide mode: Orbit shows the user where things are instead of doing them.

"How do I turn on Bluetooth?", "show me where the export button is", "guide me": it answers out loud and points
at the spot on screen (a box, a circle, an arrow with a label, numbered steps, a short answer card) while every step
that would act (click, type, keys, menu, scroll, instant commands) is refused by uiax itself.

One drawing per line (a subset of Freefall's drawing grammar, src/freefall/draw.py,
https://github.com/walidboulanouar/freefall, MIT License, Copyright (c) 2026 Freefall contributors):

    box #N ["label"]           box X Y W H ["label"]         (highlight is the same)
    circle #N ["label"]        circle X Y R ["label"]
    arrow #N ["label"]         arrow X1 Y1 X2 Y2 ["label"]   (point is the same: an arrow at it with a label)
    step K #N ["label"]        step K X Y ["label"]          (numbered badge 1-99)
    label #N "text"            label X Y "text"
    card "text"                card #N "text"                card X Y "text"   (the short answer, \\n for lines)
    clear

#N is a control from the last ui_look (its frame is read when it is drawn): always the first choice. X Y are
screen points (from a screenshot) only when the controls list has nothing for it. Options after the rest:
`keep` (stays until your next request, Esc, or 90 s; else it fades after a few seconds), `color=red|orange|yellow|green|blue|violet|pink` (default: the accent).

Everything here is pure (parsing and geometry, tested); guide_overlay.py draws it. Coordinates are Accessibility
points: origin top-left of the main screen, y down.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import brand as _brand

SHAPES = {"box", "circle", "arrow", "step", "label", "card", "clear"}
ALIASES = {"highlight": "box", "rect": "box", "rectangle": "box", "point": "arrow", "pointer": "arrow",
           "badge": "step", "callout": "card", "answer": "card", "oval": "circle", "ring": "circle"}
COLORS = {"accent": _brand.COLORS["accent"], "violet": "#a89bff", "purple": "#a89bff", "red": "#e5847a",
          "orange": "#f0a77e", "yellow": "#f2d06b", "green": "#7cc49a", "blue": "#7fb0f2", "pink": "#f29bd1", "white": "#ffffff"}
DEFAULT_COLOR = "accent"
MAX_LABEL = 80
MAX_CARD = 400
MAX_SHAPES = 24
FADE_S = 6.0          # a drawing without keep fades after this
KEEP_S = 90.0         # a kept drawing goes after this at the latest (or at the next request, or Esc)
PAD = 6.0             # around a control's frame
REACH = 90.0          # an arrow's length outside its target
STEP_R = 13.0         # a step badge's radius
LABEL_H = 26.0
CARD_W = 300.0
MARGIN = 8.0

# Text that asks for a password or a code: never shown (it could pass for a system prompt). From Freefall.
_ASKS_SECRET = re.compile(
    r"\b(?:enter|type|give|send|share|tell|provide|paste|input|write|re-?enter|confirm|submit|say|read out|"
    r"what(?:'s| is))\b[^.\n]{0,30}?\b(?:password|passcode|passphrase|pin|"
    r"(?:verification|security|one[- ]time|2fa|login|sms|authentication) code)s?\b", re.I)
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,"\']+')


class Bad(ValueError):
    """A drawing line that can't be drawn; the message says why (for the model to fix)."""


@dataclass
class Shape:
    kind: str                                  # box | circle | arrow | step | label | card | clear
    element: int | None = None                 # #N from the last ui_look
    nums: tuple = ()                           # the numbers written after the verb (screen points)
    text: str = ""
    n: int = 0                                 # step number
    keep: bool = False
    color: str = DEFAULT_COLOR
    control: str = ""                          # a control's name (the tool's dict form): found with a fresh look


@dataclass
class Placed:
    """A shape on screen, ready to draw (all Accessibility points)."""
    kind: str
    rect: tuple | None = None                  # box, label, card: (x, y, w, h)
    center: tuple | None = None                # circle, step: (x, y)
    radius: float = 0.0
    start: tuple | None = None                 # arrow
    tip: tuple | None = None
    text: str = ""
    n: int = 0
    keep: bool = False
    color: str = COLORS[DEFAULT_COLOR]
    label: "Placed | None" = None              # the tag next to a box, circle, arrow or step
    extra: dict = field(default_factory=dict)


def asks_for_secret(text: str) -> bool:
    return bool(_ASKS_SECRET.search(text or ""))


def _unquote(tok: str) -> str:
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
        return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1), tok[1:-1])
    return tok


def parse(line: str) -> Shape:
    """One drawing line -> Shape, or Bad."""
    toks = _TOKEN.findall(str(line or "").strip())
    if not toks:
        raise Bad("empty line")
    verb = toks[0].lower()
    verb = ALIASES.get(verb, verb)
    if verb not in SHAPES:
        raise Bad(f'unknown drawing "{toks[0]}" (use {", ".join(sorted(SHAPES))})')
    s = Shape(verb)
    if verb == "clear":
        return s
    nums, texts = [], []
    rest = toks[1:]
    if verb == "step":
        if not rest or not rest[0].isdigit() or not 1 <= int(rest[0]) <= 99:
            raise Bad("step needs a number 1-99 first: step 1 #4 \"Open Settings\"")
        s.n = int(rest[0])
        rest = rest[1:]
    for t in rest:
        low = t.lower()
        if t[0] in "\"'":
            texts.append(_unquote(t))
        elif re.fullmatch(r"#\d{1,5}", t):
            s.element = int(t[1:])
        elif re.fullmatch(r"-?\d+(?:\.\d+)?", t):
            nums.append(float(t))
        elif low == "keep":
            s.keep = True
        elif low.startswith("color="):
            c = low[6:]
            if c not in COLORS and not re.fullmatch(r"#[0-9a-f]{6}", c):
                raise Bad(f"unknown color {c}")
            s.color = c
        elif low in COLORS:
            s.color = low
        else:
            texts.append(t)  # unquoted words: part of the text ("label #3 Wi-Fi")
    s.text = " ".join(texts).strip()
    s.nums = tuple(nums)
    _check(s)
    return s


_NEED = {"box": 4, "circle": 3, "arrow": 4, "step": 2, "label": 2, "card": 2}


def _check(s: Shape) -> None:
    if s.kind in ("arrow", "box", "circle") and s.element is None and not s.control and len(s.nums) == 2:
        s.kind = "arrow_at"  # just a point: an arrow at it (with its label)
    if s.kind in ("label",) and not s.text:
        raise Bad('label needs a text: label #3 "Wi-Fi"')
    if s.kind == "card" and not s.text:
        raise Bad('card needs a text: card "Turn it on under Bluetooth."')
    if s.element is None and not s.control and s.kind not in ("card", "arrow_at"):
        if len(s.nums) != _NEED[s.kind]:
            raise Bad(f"{s.kind} needs #N (a control from ui_look) or {_NEED[s.kind]} numbers")
    if s.kind == "card" and s.element is None and s.nums and len(s.nums) != 2:
        raise Bad("card takes #N or X Y before its text")
    limit = MAX_CARD if s.kind == "card" else MAX_LABEL
    if len(s.text) > limit:
        raise Bad(f"{s.kind} text is longer than {limit} characters")
    if asks_for_secret(s.text):
        raise Bad("I never ask for passwords or codes on screen")


def from_dict(d: dict) -> Shape:
    """The tool's object form: {shape, id?, control?, x?, y?, w?, h?, r?, text?, n?, keep?, color?}."""
    kind = ALIASES.get(str(d.get("shape") or d.get("do") or "").lower(), str(d.get("shape") or "").lower())
    if kind not in SHAPES:
        raise Bad(f'unknown shape "{d.get("shape")}"')
    s = Shape(kind, keep=bool(d.get("keep")), text=str(d.get("text") or d.get("label") or "").strip(),
              control=str(d.get("control") or "").strip())
    if kind == "clear":
        return s
    if d.get("color"):
        c = str(d["color"]).lower()
        s.color = c if c in COLORS or re.fullmatch(r"#[0-9a-f]{6}", c) else DEFAULT_COLOR
    if d.get("id") is not None:
        s.element = int(d["id"])
    if kind == "step":
        s.n = int(d.get("n") or d.get("number") or 1)
        if not 1 <= s.n <= 99:
            raise Bad("step number is 1-99")
    keys = {"box": ("x", "y", "w", "h"), "circle": ("x", "y", "r"), "arrow": ("x1", "y1", "x2", "y2"),
            "step": ("x", "y"), "label": ("x", "y"), "card": ("x", "y")}[kind]
    if all(d.get(k) is not None for k in keys):
        s.nums = tuple(float(d[k]) for k in keys)
    elif kind in ("arrow", "box", "circle") and d.get("x") is not None and d.get("y") is not None:
        s.nums = (float(d["x"]), float(d["y"]))  # a point to aim at
    _check(s)
    return s


# -- geometry ---------------------------------------------------------------------------------------------------
def text_width(text: str, size: float = 13.0) -> float:
    """A fair guess of the width of text in Inter/SF at `size` (placement only; drawing measures it)."""
    return max(1, len(text)) * size * 0.62  # a little wide: better a gap than text off the screen


def _clamp_rect(x, y, w, h, screen, window=None) -> tuple:
    """Inside the window the shape points into (when known) and on its screen."""
    from . import fit

    return fit.clamp(x, y, w, h, screen, window, MARGIN)


def screen_for(point, screens) -> tuple:
    """The screen (x, y, w, h) a point is on, else the first one."""
    px, py = point
    for s in screens:
        if s[0] <= px < s[0] + s[2] and s[1] <= py < s[1] + s[3]:
            return s
    return screens[0] if screens else (0.0, 0.0, 1e5, 1e5)


def pad(rect, p: float = PAD) -> tuple:
    x, y, w, h = rect
    return x - p, y - p, w + 2 * p, h + 2 * p


def edge_point(rect, toward) -> tuple:
    """Where the line from rect's centre toward a point leaves the rect."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    tx = (w / 2) / abs(dx) if dx else math.inf
    ty = (h / 2) / abs(dy) if dy else math.inf
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def arrow_to(rect, screen, reach: float = REACH, window=None) -> tuple[tuple, tuple]:
    """(start, tip) of an arrow pointing at rect from the side toward the middle of its window (else its screen), so
    it stays inside them."""
    from . import fit

    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    al, at, ar, ab = fit.area(screen, window, MARGIN)
    mx, my = (al + ar) / 2, (at + ab) / 2
    dx, dy = mx - cx, my - cy
    d = math.hypot(dx, dy)
    if d < 1:
        dx, dy, d = -1.0, -1.0, math.sqrt(2)
    ux, uy = dx / d, dy / d
    # come in at a slant, never straight along an edge
    if abs(ux) < 0.35:
        ux = math.copysign(0.35, ux or -1)
    if abs(uy) < 0.35:
        uy = math.copysign(0.35, uy or -1)
    n = math.hypot(ux, uy)
    ux, uy = ux / n, uy / n
    far = (cx + ux * 1e4, cy + uy * 1e4)
    tip = edge_point(pad(rect, 4), far) if w or h else (cx, cy)
    start = (tip[0] + ux * reach, tip[1] + uy * reach)
    start = (min(max(start[0], al), ar), min(max(start[1], at), ab))
    return start, tip


def label_beside(anchor, text: str, screen, size: float = 13.0, window=None) -> tuple:
    """A tag's rect next to anchor (x, y, w, h): to the right, else left, else below, else above; inside the window
    (when known) and on screen."""
    from . import fit

    w, h = text_width(text, size) + 36, LABEL_H
    x, y, aw, ah = anchor
    left, top, right, bottom = fit.area(screen, window, MARGIN)
    cy = y + ah / 2 - h / 2
    if x + aw + 10 + w <= right:
        return _clamp_rect(x + aw + 10, cy, w, h, screen, window)
    if x - 10 - w >= left:
        return _clamp_rect(x - 10 - w, cy, w, h, screen, window)
    if y + ah + 10 + h > bottom and y - 10 - h >= top:
        return _clamp_rect(x + aw / 2 - w / 2, y - 10 - h, w, h, screen, window)
    return _clamp_rect(x + aw / 2 - w / 2, y + ah + 10, w, h, screen, window)


def label_at_point(point, text: str, screen, size: float = 13.0, window=None) -> tuple:
    """A tag's rect centred on point (an arrow's tail), inside the window (when known) and on screen."""
    w, h = text_width(text, size) + 36, LABEL_H
    return _clamp_rect(point[0] - w / 2, point[1] - h / 2, w, h, screen, window)


def card_rect(text: str, anchor, screen, window=None) -> tuple:
    """The answer card: below its anchor, or above it when there's no room below, inside the anchor's window (when
    known) and on screen; with no anchor, the screen's lower right."""
    from . import fit

    lines = sum(max(1, math.ceil(text_width(ln, 13) / (CARD_W - 32))) for ln in text.split("\n"))
    h = 28 + lines * 19
    w = CARD_W
    sx, sy, sw, sh = screen
    if anchor is None:
        return _clamp_rect(sx + sw - w - 24, sy + sh - h - 48, w, h, screen)
    x, y, aw, ah = anchor
    left = x + aw / 2 - w / 2
    _, top, _, bottom = fit.area(screen, window, MARGIN)
    if y + ah + 14 + h <= bottom:
        return _clamp_rect(left, y + ah + 14, w, h, screen, window)
    if y - 14 - h >= top:
        return _clamp_rect(left, y - 14 - h, w, h, screen, window)
    below = y + ah + 14 + h <= screen[1] + screen[3] - MARGIN  # no room in the window either way: on the screen
    return _clamp_rect(left, y + ah + 14 if below else y - 14 - h, w, h, screen, None)


def place(shape: Shape, element_rect, screens, window=None) -> Placed:
    """Where to draw a shape. element_rect: the frame of shape.element (or its control), read just now; window: the
    frame of the window it's in (tags and cards stay inside it)."""
    color = COLORS.get(shape.color, shape.color)
    base = dict(text=shape.text, keep=shape.keep, color=color)
    target = element_rect
    if target is None and shape.nums:
        nums = shape.nums
        if shape.kind == "box":
            target = tuple(nums)
        elif shape.kind == "circle":
            target = (nums[0] - nums[2], nums[1] - nums[2], 2 * nums[2], 2 * nums[2])
        elif shape.kind in ("step", "label", "card", "arrow_at"):
            target = (nums[0], nums[1], 0.0, 0.0)
    kind = "arrow" if shape.kind == "arrow_at" else shape.kind
    if shape.kind == "arrow" and target is None and len(shape.nums) == 4:
        x1, y1, x2, y2 = shape.nums
        scr = screen_for((x2, y2), screens)
        p = Placed("arrow", start=(x1, y1), tip=(x2, y2), **base)
        if shape.text:
            p.label = Placed("label", rect=label_at_point((x1, y1), shape.text, scr, window=window),
                             text=shape.text, color=color)
            p.text = ""
        return p
    if target is None:
        if kind == "card":
            return Placed("card", rect=card_rect(shape.text, None, screens[0] if screens else (0, 0, 1e5, 1e5)),
                          **base)
        raise Bad(f"{shape.kind}: no place to draw it")
    cx, cy = target[0] + target[2] / 2, target[1] + target[3] / 2
    scr = screen_for((cx, cy), screens)
    if kind == "box":
        p = Placed("box", rect=pad(target), **base)
        anchor = p.rect
    elif kind == "circle":
        r = (max(target[2], target[3]) / 2 + 8) if element_rect is not None else max(target[2], target[3]) / 2
        p = Placed("circle", center=(cx, cy), radius=max(r, 12.0), **base)
        anchor = (cx - p.radius, cy - p.radius, 2 * p.radius, 2 * p.radius)
    elif kind == "arrow":
        start, tip = arrow_to(target, scr, window=window)
        p = Placed("arrow", start=start, tip=tip, **base)
        if shape.text:
            p.label = Placed("label", rect=label_at_point(start, shape.text, scr, window=window), text=shape.text,
                             color=color)
        p.text = ""
        return p
    elif kind == "step":
        on_control = bool(target[2] or target[3])
        at = (target[0] - 2, cy) if on_control else (cx, cy)   # on the control's left edge, not over its text
        p = Placed("step", center=at, radius=STEP_R, n=shape.n, **base)
        # its tag beside the whole control, so the control's own words stay readable
        anchor = pad(target) if on_control else (at[0] - STEP_R, at[1] - STEP_R, 2 * STEP_R, 2 * STEP_R)
    elif kind == "label":
        rect = label_beside(pad(target), shape.text, scr, window=window) if target[2] or target[3] else \
            label_at_point((cx, cy), shape.text, scr, window=window)
        return Placed("label", rect=rect, **base)
    elif kind == "card":
        return Placed("card", rect=card_rect(shape.text, target if target[2] or target[3] else
                                            (cx, cy, 0, 0), scr, window), **base)
    else:
        raise Bad(f"can't place {shape.kind}")
    if shape.text:
        p.label = Placed("label", rect=label_beside(anchor, shape.text, scr, window=window), text=shape.text,
                         color=color)
        p.text = ""
    return p


def describe(placed: list[Placed]) -> str:
    """What was drawn, for the tool's answer."""
    names = []
    for p in placed:
        t = p.text or (p.label.text if p.label else "")
        names.append(p.kind + (f" {p.n}" if p.kind == "step" else "") + (f' "{t}"' if t else ""))
    return ", ".join(names)


# -- which requests are guide requests ---------------------------------------------------------------------------
GUIDE_REQUEST = re.compile(
    r"^\s*(?:(?:hey\s+)?orbit[,\s]+)?(?:please\s+|can you\s+|could you\s+)?"
    r"(?:guide me|just show me|show me where|show me how|where(?:'s| is| are| do i| can i)|"
    r"how (?:do|can|would|should) i|how to)\b", re.I)


GUARD_NOTE = ("[Guide request: if this is about something on the Mac (an app, a setting, a button), don't do it: "
              "answer out loud in a sentence or two and show the spot with ui_guide (ui_open and ui_look first, then "
              "box/arrow/numbered steps on the controls, and a short card). Steps that click or type are refused "
              "for this request. If it isn't about the screen, just answer.]\n")


def is_guide_request(text: str) -> bool:
    """'How do I...', 'where is...', 'show me where...', 'guide me', 'just show me': show, don't act."""
    return bool(GUIDE_REQUEST.search(text or ""))


# -- drawing what the model asked for (ui_guide) ------------------------------------------------------------------
def draw(shapes, app_name: str | None = None, replace: bool = True) -> str:
    """Parse, place on the controls (frames read now from the last ui_look, or found by name) and draw. Returns what
    was drawn, or why not. shapes: lines ("box #3 \"Wi-Fi\"") or objects ({shape, id|control|x,y..., text})."""
    from . import guide_overlay, uiax

    if isinstance(shapes, str):
        import json

        try:
            shapes = json.loads(shapes)
        except ValueError:
            shapes = [ln for ln in shapes.splitlines() if ln.strip()]
    if isinstance(shapes, dict):
        shapes = [shapes]
    shapes = list(shapes or [])[:MAX_SHAPES]
    if not shapes:
        return "Nothing to draw."
    screens = guide_overlay.screens()
    placed, problems = [], []
    for n, item in enumerate(shapes, 1):
        try:
            s = from_dict(item) if isinstance(item, dict) else parse(str(item))
            if s.kind == "clear":
                guide_overlay.clear()
                placed.clear()
                continue
            rect = None
            if s.element is None and s.control:
                s.element = uiax.find_label(app_name, s.control)
                if s.element is None:
                    raise Bad(f'no control called "{s.control}" in {app_name or "the app"}')
            if s.element is not None:
                rect = uiax._rect(uiax._item(s.element).el)
                if rect is None:
                    raise Bad(f"#{s.element} has no position on screen (look again)")
            win = None
            at = rect or ((s.nums[0], s.nums[1], 0, 0) if len(s.nums) >= 2 else None)
            if at is not None:
                from . import fit

                win = fit.window_at((at[0] + at[2] / 2, at[1] + at[3] / 2))
            placed.append(place(s, rect, screens, window=win))
        except (Bad, ValueError) as e:
            problems.append(f"{n}. {e}")
    if placed:
        guide_overlay.show(placed, replace=replace)
    out = ("Showing: " + describe(placed) + (" (fades in a few seconds)" if not all(p.keep for p in placed)
                                             else "")) if placed else "Nothing drawn."
    return out + ("\nNot drawn:\n" + "\n".join(problems) if problems else "")
