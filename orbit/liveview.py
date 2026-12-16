"""Live view: a small camera window of the user (mirrored, like a selfie) with things drawn on it that follow
them in real time: their name above their head, a finger counter beside a hand, a party hat, sunglasses...

Nothing is hard-wired: the model writes a small spec (a list of elements) and changes it by voice ("add a
counter", "remove the hat"). Each element has a kind, an anchor it follows and an optional offset and style:

    {"id": "name", "kind": "text", "anchor": "face_top", "text": "Kari · {finger_count} fingers"}
    {"id": "hat", "kind": "prop", "prop": "party_hat"}
    {"id": "count", "kind": "text", "anchor": "right_hand_top", "text": "{right_fingers}",
     "style": {"size": 40, "color": "yellow"}, "visible_if": "right_hand_visible"}
    {"id": "ring", "kind": "shape", "shape": "circle", "anchor": "any_hand", "style": {"color": "green"}}

kind      text (needs text), prop (needs prop: PROPS), shape (shape: box, circle, dot)
anchor    face_top, face_center, face_bottom, face_eyes, left_hand, right_hand, any_hand, left_hand_top,
          right_hand_top, any_hand_top, a fixed spot (top_left, top, top_right, left, center, right, bottom_left,
          bottom, bottom_right) or a point {"x": 0.5, "y": 0.1} / [0.5, 0.1] as fractions of the view (0,0 top left)
offset    [dx, dy] as fractions of the view, y down ([0, -0.05] is a bit higher)
style     size (points at the default window size), color, background (a color or "none"), bold
text      a template: {variable}, and {condition ? this : that} where condition is `var`, `!var` or
          `var <op> value` (op: == != > >= < <=); the branches can hold {variables} too. {{ is a plain {.
visible_if  a condition like the ones in templates: the element only shows while it holds

Left and right always mean the user's own hands. The picture is mirrored like a mirror, so their right hand is
on the right of the window too; labels are drawn on top unmirrored. An element whose face or hand isn't in the
picture isn't drawn.

Everything here is pure (tested without a camera); liveview_mac.py is the camera, Vision and the window. Frames
stay inside that module: nothing here or in the model ever sees a picture, only the numbers below (VARIABLES).
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field

from .guide import COLORS
from .hands import CLOSED_BELOW, FINGERS, OPEN_ABOVE, OneEuro, openness

KINDS = ("text", "prop", "shape")
PROPS = ("party_hat", "top_hat", "crown", "halo", "sunglasses", "glasses", "mustache", "clown_nose")
SHAPES = ("box", "circle", "dot")
FACE_ANCHORS = ("face_top", "face_center", "face_bottom", "face_eyes")
HAND_ANCHORS = ("left_hand", "right_hand", "any_hand", "left_hand_top", "right_hand_top", "any_hand_top")
FIXED = {"top_left": (0.08, 0.08), "top": (0.5, 0.08), "top_right": (0.92, 0.08), "left": (0.08, 0.5),
         "center": (0.5, 0.5), "right": (0.92, 0.5), "bottom_left": (0.08, 0.92), "bottom": (0.5, 0.92),
         "bottom_right": (0.92, 0.92)}
ANCHORS = FACE_ANCHORS + HAND_ANCHORS + tuple(FIXED)
ANCHOR_ALIASES = {"head": "face_top", "above_head": "face_top", "over_head": "face_top", "top_of_head": "face_top",
                  "face": "face_center", "chin": "face_bottom", "eyes": "face_eyes", "hand": "any_hand",
                  "either_hand": "any_hand", "hand_top": "any_hand_top", "above_hand": "any_hand_top"}
PROP_ALIASES = {"hat": "party_hat", "silly_hat": "party_hat", "tophat": "top_hat", "shades": "sunglasses",
                "moustache": "mustache", "nose": "clown_nose"}
VARIABLES = {
    "finger_count": "fingers held up, both hands together",
    "left_fingers": "fingers up on the user's left hand (0 when it isn't seen)",
    "right_fingers": "fingers up on the user's right hand (0 when it isn't seen)",
    "hands_visible": "how many hands are in the picture (0-2)",
    "left_hand_visible": "the left hand is in the picture (yes/no)",
    "right_hand_visible": "the right hand is in the picture (yes/no)",
    "hand_state": "open, closed or none: the right hand, else the left",
    "left_hand_state": "open, closed or none", "right_hand_state": "open, closed or none",
    "face_visible": "a face is in the picture (yes/no)",
    "face_x": "the face's centre across the view, 0 (left) to 1", "face_y": "its centre down the view, 0 to 1",
    "time": "the time now, HH:MM",
}
MAX_ELEMENTS = 20
MAX_TEXT = 120
DEFAULT_SIZE = 22.0
FPS = 15.0                # Vision runs at most this often
LOST_S = 0.4              # a face or hand missing this long is gone (shorter gaps keep the last place)
COUNT_WINDOW = 7          # finger counts: the last few frames ...
COUNT_NEED = 5            # ... and how many of them must agree before the number shown changes
IDLE_OFF_S = 120.0        # nobody in the picture this long: the camera turns off
MAX_ON_S = 30 * 60.0      # and at the latest this long after the last change by voice


class SpecError(ValueError):
    """The spec has problems; str() lists each one so the model can fix them."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


# -- templates and conditions ----------------------------------------------------------------------------------
_COND = re.compile(r"^\s*(!?)\s*([a-z_]+)\s*(?:(==|!=|>=|<=|>|<)\s*(.+?))?\s*$")


@dataclass(frozen=True)
class Cond:
    neg: bool
    var: str
    op: str | None = None
    value: object = None

    def test(self, vars_: dict) -> bool:
        v = vars_.get(self.var)
        if self.op is None:
            ok = bool(v) and v not in ("none", "no")
        else:
            a, b = v, self.value
            if isinstance(b, float) and not isinstance(a, bool):
                try:
                    a = float(a)
                except (TypeError, ValueError):
                    return False
            elif isinstance(a, bool):
                a = "yes" if a else "no"
            else:
                a = str(a).lower()
            try:
                ok = {"==": a == b, "!=": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[self.op]
            except TypeError:
                ok = False
        return not ok if self.neg else ok


def parse_cond(text: str) -> Cond:
    m = _COND.match(str(text or ""))
    if not m:
        raise ValueError(f"'{text}' isn't a condition (use name, !name or name == value)")
    neg, var, op, raw = m.groups()
    if var not in VARIABLES:
        raise ValueError(f"unknown variable '{var}' (known: {', '.join(VARIABLES)})")
    value: object = None
    if op:
        raw = raw.strip().strip("'\"")
        try:
            value = float(raw)
        except ValueError:
            value = {"true": "yes", "false": "no"}.get(raw.lower(), raw.lower())
        if op in (">", ">=", "<", "<=") and not isinstance(value, float):
            raise ValueError(f"'{text}': {op} needs a number")
    return Cond(bool(neg), var, op, value)


def _split_top(s: str, ch: str) -> tuple[str, str] | None:
    """Split at the first `ch` outside braces. For ":" one with spaces round it wins, so a branch can say
    "Left: 2" ({left_hand_visible ? Left: {left_fingers} : no left hand})."""
    depth, first, spaced = 0, None, None
    for i, c in enumerate(s):
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == ch and depth == 0:
            if ch != ":":
                return s[:i], s[i + 1:]
            first = i if first is None else first
            if spaced is None and s[i - 1:i] == " " and s[i + 1:i + 2] == " ":
                spaced = i
    i = spaced if spaced is not None else first
    return None if i is None else (s[:i], s[i + 1:])


def parse_template(text: str) -> list:
    """A template as parts: str, ("var", name) or ("if", Cond, then_parts, else_parts). ValueError if bad."""
    parts: list = []
    buf, i, s = [], 0, str(text)
    while i < len(s):
        c = s[i]
        if c == "{" and s[i + 1:i + 2] == "{":
            buf.append("{")
            i += 2
            continue
        if c == "}" and s[i + 1:i + 2] == "}":
            buf.append("}")
            i += 2
            continue
        if c == "}":
            raise ValueError(f"'{text}': a }} without its {{ (write }}}} for a plain one)")
        if c != "{":
            buf.append(c)
            i += 1
            continue
        depth, j = 0, i
        while j < len(s):
            depth += {"{": 1, "}": -1}.get(s[j], 0)
            if depth == 0:
                break
            j += 1
        if depth:
            raise ValueError(f"'{text}': a {{ without its }} (write {{{{ for a plain one)")
        if buf:
            parts.append("".join(buf))
            buf = []
        inner = s[i + 1:j]
        q = _split_top(inner, "?")
        if q is None:
            name = inner.strip()
            if name not in VARIABLES:
                raise ValueError(f"unknown variable '{{{name}}}' (known: {', '.join(VARIABLES)})")
            parts.append(("var", name))
        else:
            branches = _split_top(q[1], ":") or (q[1], "")
            parts.append(("if", parse_cond(q[0]), parse_template(branches[0].strip()),
                          parse_template(branches[1].strip())))
        i = j + 1
    if buf:
        parts.append("".join(buf))
    return parts


def _show(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def render(parts: list, vars_: dict) -> str:
    out = []
    for p in parts:
        if isinstance(p, str):
            out.append(p)
        elif p[0] == "var":
            out.append(_show(vars_.get(p[1], "")))
        else:
            out.append(render(p[2] if p[1].test(vars_) else p[3], vars_))
    return "".join(out)


# -- the spec ----------------------------------------------------------------------------------------------------
@dataclass
class Element:
    id: str
    kind: str
    anchor: str | tuple[float, float]
    offset: tuple[float, float] = (0.0, 0.0)
    text: list = field(default_factory=list)     # parsed template (text)
    prop: str = ""
    shape: str = ""
    size: float = DEFAULT_SIZE
    color: str = ""
    background: str = ""
    bold: bool = True
    scale: float = 1.0
    visible_if: Cond | None = None
    source: dict = field(default_factory=dict)  # as the model wrote it (for describing and editing)


def _color(v, path: str, errors: list) -> str:
    if v is None or v == "":
        return ""
    s = str(v).strip().lower()
    if s in COLORS or s in ("none", "black", "dark"):
        return {"black": "#000000", "dark": "#1e1e1e"}.get(s, COLORS.get(s, s))
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s
    errors.append(f"{path}: color '{v}' isn't known (use {', '.join(COLORS)}, black, none or #rrggbb)")
    return ""


def _anchor(v, path: str, errors: list):
    if isinstance(v, dict) and "x" in v and "y" in v:
        v = [v["x"], v["y"]]
    if isinstance(v, (list, tuple)):
        try:
            x, y = float(v[0]), float(v[1])
        except (TypeError, ValueError, IndexError):
            errors.append(f"{path}: a point anchor is [x, y] with numbers from 0 to 1")
            return "center"
        if not (0 <= x <= 1 and 0 <= y <= 1):
            errors.append(f"{path}: the point ({x}, {y}) is outside the view (x and y go from 0 to 1)")
        return (min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0))
    s = str(v or "").strip().lower().replace(" ", "_").replace("-", "_")
    s = ANCHOR_ALIASES.get(s, s)
    if s not in ANCHORS:
        errors.append(f"{path}: anchor '{v}' isn't known (use one of {', '.join(ANCHORS)}, or {{\"x\": 0.5, "
                      f"\"y\": 0.1}} for a fixed point)")
        return "center"
    return s


def parse_element(raw, n: int, errors: list) -> Element | None:
    path = f"elements[{n}]"
    if not isinstance(raw, dict):
        errors.append(f"{path}: each element is an object like {{\"kind\": \"text\", \"anchor\": \"face_top\", "
                      f"\"text\": \"...\"}}")
        return None
    known = {"id", "kind", "anchor", "offset", "text", "prop", "shape", "style", "scale", "visible_if"}
    extra = sorted(set(raw) - known)
    if extra:
        errors.append(f"{path}: unknown field(s) {', '.join(extra)} (fields: {', '.join(sorted(known))})")
    kind = str(raw.get("kind") or ("text" if "text" in raw else "prop" if "prop" in raw else
                                    "shape" if "shape" in raw else "")).lower()
    eid = str(raw.get("id") or "").strip()
    path = f"{path} ({eid})" if eid else path
    if kind not in KINDS:
        errors.append(f"{path}: kind '{raw.get('kind')}' isn't known (use {', '.join(KINDS)})")
        return None
    el = Element(id=eid, kind=kind, anchor="face_top", source=dict(raw))
    if kind == "text":
        t = raw.get("text")
        if not isinstance(t, (str, int, float)) or str(t) == "":
            errors.append(f"{path}: a text element needs text")
        elif len(str(t)) > MAX_TEXT:
            errors.append(f"{path}: the text is longer than {MAX_TEXT} characters")
        else:
            try:
                el.text = parse_template(str(t))
            except ValueError as e:
                errors.append(f"{path}: {e}")
    elif kind == "prop":
        p = str(raw.get("prop") or "").strip().lower().replace(" ", "_").replace("-", "_")
        p = PROP_ALIASES.get(p, p)
        if p not in PROPS:
            errors.append(f"{path}: prop '{raw.get('prop')}' isn't known (use {', '.join(PROPS)})")
        el.prop = p
    else:
        sh = str(raw.get("shape") or "").strip().lower()
        sh = {"rect": "box", "rectangle": "box", "square": "box", "ring": "circle", "oval": "circle",
              "point": "dot"}.get(sh, sh)
        if sh not in SHAPES:
            errors.append(f"{path}: shape '{raw.get('shape')}' isn't known (use {', '.join(SHAPES)})")
        el.shape = sh
    default_anchor = {"text": "face_top", "prop": "face_top", "shape": "face_center"}[kind]
    el.anchor = _anchor(raw.get("anchor", default_anchor), f"{path}.anchor", errors)
    if kind == "prop" and el.anchor not in FACE_ANCHORS + HAND_ANCHORS:
        errors.append(f"{path}: a prop sits on the face or a hand (anchor face_top or a hand), not a fixed point")
    off = raw.get("offset", (0, 0))
    if isinstance(off, dict):
        off = [off.get("x", 0), off.get("y", 0)]
    try:
        dx, dy = float(off[0]), float(off[1])
        if abs(dx) > 1 or abs(dy) > 1:
            raise ValueError
        el.offset = (dx, dy)
    except (TypeError, ValueError, IndexError, KeyError):
        errors.append(f"{path}.offset: use [dx, dy], fractions of the view from -1 to 1 (y down)")
    style = raw.get("style") or {}
    if not isinstance(style, dict):
        errors.append(f"{path}.style: an object like {{\"size\": 28, \"color\": \"yellow\"}}")
        style = {}
    bad_style = sorted(set(style) - {"size", "color", "background", "bold"})
    if bad_style:
        errors.append(f"{path}.style: unknown {', '.join(bad_style)} (style has size, color, background, bold)")
    try:
        el.size = float(style.get("size", DEFAULT_SIZE))
        if not 6 <= el.size <= 120:
            raise ValueError
    except (TypeError, ValueError):
        errors.append(f"{path}.style.size: a number from 6 to 120 (points)")
    el.color = _color(style.get("color"), f"{path}.style", errors)
    el.background = _color(style.get("background"), f"{path}.style.background", errors)
    el.bold = bool(style.get("bold", True))
    try:
        el.scale = float(raw.get("scale", 1.0))
        if not 0.2 <= el.scale <= 5:
            raise ValueError
    except (TypeError, ValueError):
        errors.append(f"{path}.scale: a number from 0.2 to 5")
    if raw.get("visible_if"):
        try:
            el.visible_if = parse_cond(str(raw["visible_if"]))
        except ValueError as e:
            errors.append(f"{path}.visible_if: {e}")
    return el


def parse_elements(raws, existing: list[Element] = ()) -> list[Element]:
    """Elements from the model's list (or one element, or {"elements": [...]}). Raises SpecError listing every
    problem. Elements without an id get one (el1, el2...) not used by `existing` or each other."""
    if isinstance(raws, dict):
        raws = raws.get("elements", [raws])
    if isinstance(raws, str):
        import json

        try:
            raws = json.loads(raws)
            raws = raws.get("elements", [raws]) if isinstance(raws, dict) else raws
        except ValueError:
            raise SpecError(["elements: a JSON list of objects, e.g. [{\"kind\": \"text\", \"anchor\": "
                             "\"face_top\", \"text\": \"Hi\"}]"]) from None
    if not isinstance(raws, list):
        raise SpecError(["elements: a list of objects"])
    errors: list[str] = []
    out = [e for n, r in enumerate(raws) if (e := parse_element(r, n, errors)) is not None]
    ids = [e.id for e in out if e.id]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append(f"ids must be unique: {', '.join(dup)}")
    if errors:
        raise SpecError(errors)
    taken = set(ids) | {e.id for e in existing}
    n = 1
    for e in out:
        if not e.id:
            while f"el{n}" in taken:
                n += 1
            e.id = f"el{n}"
            taken.add(e.id)
    return out


def describe(el: Element) -> str:
    what = {"text": lambda: f"text \"{el.source.get('text', '')}\"", "prop": lambda: el.prop,
            "shape": lambda: el.shape}[el.kind]()
    where = el.anchor if isinstance(el.anchor, str) else f"point {el.anchor[0]:.2f},{el.anchor[1]:.2f}"
    return f"{el.id}: {what} at {where}"


# -- seeing: from Vision's joints to numbers ----------------------------------------------------------------------
def _d(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


FINGER_UP = 1.15     # a finger is up when its tip is this much further from the wrist than its middle joint
THUMB_OUT = 1.10     # the thumb: its tip this much further from the little finger's knuckle than its last joint
THUMB_AWAY = 0.5     # ... and its tip at least this far (palm lengths) from the index knuckle


def count_fingers(pts: dict) -> int | None:
    """Fingers held up on one hand, from its joints (picture coordinates; any scale or rotation). None when too
    few joints were found to tell. Fingers: tip further from the wrist than the middle joint (PIP). Thumb: its
    tip clearly out from the palm (further from the little finger's knuckle than its IP joint is, and away from
    the index knuckle), so a thumb folded over the palm or tucked beside the fist doesn't count."""
    w = pts.get("Wrist")
    if w is None:
        return None
    n, seen = 0, 0
    for f in FINGERS:
        tip, pip = pts.get(f"{f}Tip"), pts.get(f"{f}PIP")
        if tip is None or pip is None:
            continue
        seen += 1
        if _d(w, tip) > _d(w, pip) * FINGER_UP:
            n += 1
    if seen < 3:
        return None
    tip, ip, little, index, mid = (pts.get(k) for k in ("ThumbTip", "ThumbIP", "LittleMCP", "IndexMCP", "MiddleMCP"))
    if None not in (tip, ip, little, index, mid):
        palm = max(_d(w, mid), 1e-4)
        if _d(tip, little) > _d(ip, little) * THUMB_OUT and _d(tip, index) / palm > THUMB_AWAY:
            n += 1
    return n


class CountSmoother:
    """Keeps a finger count from flickering: the number shown only changes once most of the last few frames
    agree on a new one (COUNT_NEED of COUNT_WINDOW)."""

    def __init__(self, window: int = COUNT_WINDOW, need: int = COUNT_NEED):
        self.window, self.need = window, need
        self.recent: deque = deque(maxlen=window)
        self.shown: int | None = None

    def __call__(self, raw: int | None) -> int | None:
        if raw is not None:
            self.recent.append(raw)
        if self.recent:
            value, k = Counter(self.recent).most_common(1)[0]
            if value != self.shown and k >= min(self.need, self.window):
                self.shown = value
        return self.shown

    def reset(self) -> None:
        self.recent.clear()
        self.shown = None


@dataclass
class HandObs:
    pts: dict                    # joint -> (x, y) in Vision's picture coordinates (not mirrored, y up)
    chirality: str | None = None  # "left" / "right" as Vision tells it (the person's own hand), or None


@dataclass
class FaceObs:
    rect: tuple                  # (x, y, w, h) in Vision's picture coordinates (not mirrored, y up)
    roll: float | None = None    # radians, as Vision gives it


@dataclass
class Frame:
    faces: list = field(default_factory=list)
    hands: list = field(default_factory=list)


def to_view(x: float, y: float, mirror: bool = True) -> tuple[float, float]:
    """A point in Vision's picture coordinates (0-1, y up, as the camera sees) -> the window (0-1, y down). The
    window is mirrored like a selfie: the user's right hand, on the camera picture's left, shows on the right."""
    return (1.0 - x if mirror else x), 1.0 - y


def rect_to_view(r: tuple, mirror: bool = True) -> tuple[float, float, float, float]:
    x, y, w, h = r
    (ax, ay), (bx, by) = to_view(x, y, mirror), to_view(x + w, y + h, mirror)
    return min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)


SIDE_MARGIN = 0.04   # a hand this close to the face's middle (picture widths) is told apart by Vision instead


def sides(hands_: list[HandObs], face_x: float | None = None) -> dict[str, HandObs]:
    """Which seen hand is the user's left and which their right. The camera sees the user's right hand on the
    picture's left, so by place first: left or right of the face (when one is seen and the hand is clearly to
    one side), or of the other hand. Vision's chirality only settles a hand in front of the face (it guesses
    handedness from the hand's shape, which a palm or a back of the hand can fool)."""
    hs = [h for h in hands_ if h.pts.get("Wrist") is not None][:2]

    def by_face(h: HandObs) -> str | None:
        if face_x is None or abs(h.pts["Wrist"][0] - face_x) < SIDE_MARGIN:
            return None
        return "right" if h.pts["Wrist"][0] < face_x else "left"

    if len(hs) == 2:
        a, b = sorted(hs, key=lambda h: h.pts["Wrist"][0])
        if abs(a.pts["Wrist"][0] - b.pts["Wrist"][0]) < SIDE_MARGIN and a.chirality and b.chirality \
                and a.chirality != b.chirality:
            return {a.chirality: a, b.chirality: b}
        return {"right": a, "left": b}
    if len(hs) == 1:
        h = hs[0]
        side = by_face(h) or h.chirality or ("right" if h.pts["Wrist"][0] < (face_x if face_x is not None else 0.5)
                                             else "left")
        return {side: h}
    return {}


class _Smooth:
    """A smoothed box (x, y, w, h) that holds its place for a moment when it isn't seen."""

    def __init__(self):
        self.f = [OneEuro(min_cutoff=1.0, beta=4.0) for _ in range(4)]
        self.box: tuple | None = None
        self.seen = -1e9

    def __call__(self, box, now: float):
        if box is not None:
            if now - self.seen > LOST_S:
                self.f = [OneEuro(min_cutoff=1.0, beta=4.0) for _ in range(4)]
            self.box = tuple(f(v, now) for f, v in zip(self.f, box))
            self.seen = now
        elif now - self.seen > LOST_S:
            self.box = None
        return self.box


class _HandTrack:
    def __init__(self):
        self.box = _Smooth()
        self.count = CountSmoother()
        self.state = "none"
        self.pts_view: dict = {}
        self.top: tuple | None = None

    def __call__(self, h: HandObs | None, now: float, mirror: bool):
        if h is not None:
            pts = {k: to_view(x, y, mirror) for k, (x, y) in h.pts.items()}
            xs, ys = [p[0] for p in pts.values()], [p[1] for p in pts.values()]
            box = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
            self.count(count_fingers(h.pts))
            o = openness(h.pts)
            if o is not None:
                if o < CLOSED_BELOW:
                    self.state = "closed"
                elif o > OPEN_ABOVE or self.state == "none":
                    self.state = "open" if o > (CLOSED_BELOW + OPEN_ABOVE) / 2 else "closed"
        else:
            box = None
        if self.box(box, now) is None:
            self.count.reset()
            self.state = "none"

    @property
    def visible(self) -> bool:
        return self.box.box is not None

    @property
    def fingers(self) -> int:
        return (self.count.shown or 0) if self.visible else 0


class Tracker:
    """Frames in, a steady picture of the user out: where the face and each hand are (in the window's
    coordinates), and the numbers templates use (variables())."""

    def __init__(self, mirror: bool = True):
        self.mirror = mirror
        self.face = _Smooth()
        self.roll = 0.0
        self.hands = {"left": _HandTrack(), "right": _HandTrack()}
        self.last_seen = -1e9

    def update(self, frame: Frame, now: float) -> None:
        face = max(frame.faces, key=lambda f: f.rect[2] * f.rect[3], default=None)
        self.face(rect_to_view(face.rect, self.mirror) if face else None, now)
        if face is not None and face.roll is not None:
            self.roll = -face.roll if self.mirror else face.roll
        by_side = sides(frame.hands, face.rect[0] + face.rect[2] / 2 if face else None)
        for side, track in self.hands.items():
            track(by_side.get(side), now, self.mirror)
        if face is not None or by_side:
            self.last_seen = now

    def variables(self, now_s: float | None = None) -> dict:
        L, R = self.hands["left"], self.hands["right"]
        fb = self.face.box
        main = R if R.visible else L
        return {
            "finger_count": L.fingers + R.fingers, "left_fingers": L.fingers, "right_fingers": R.fingers,
            "hands_visible": int(L.visible) + int(R.visible), "left_hand_visible": L.visible,
            "right_hand_visible": R.visible, "hand_state": main.state, "left_hand_state": L.state,
            "right_hand_state": R.state, "face_visible": fb is not None,
            "face_x": round(fb[0] + fb[2] / 2, 2) if fb else 0.0, "face_y": round(fb[1] + fb[3] / 2, 2) if fb else 0.0,
            "time": time.strftime("%H:%M", time.localtime(now_s)),
        }

    def target(self, anchor) -> tuple[tuple[float, float], tuple | None] | None:
        """(point, box) an anchor is at now, in window fractions; None when what it follows isn't seen."""
        if isinstance(anchor, tuple):
            return anchor, None
        if anchor in FIXED:
            return FIXED[anchor], None
        if anchor in FACE_ANCHORS:
            b = self.face.box
            if b is None:
                return None
            x, y, w, h = b
            frac = {"face_top": 0.0, "face_center": 0.5, "face_bottom": 1.0, "face_eyes": 0.38}[anchor]
            return (x + w / 2, y + h * frac), b
        side, top = anchor.split("_")[0], anchor.endswith("_top")
        track = self.hands["right"] if side == "right" else self.hands["left"] if side == "left" else (
            self.hands["right"] if self.hands["right"].visible else self.hands["left"])
        b = track.box.box
        if b is None:
            return None
        x, y, w, h = b
        return ((x + w / 2, y) if top else (x + w / 2, y + h / 2)), b


# -- what to draw ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Drawn:
    """One thing to draw, in window fractions (0-1, y down). For text: at (x, y), with `align` saying which side
    of the point it sits (above, below, center). For props and shapes: box is what it fits."""
    id: str
    kind: str
    x: float
    y: float
    text: str = ""
    align: str = "center"
    box: tuple | None = None
    what: str = ""
    size: float = DEFAULT_SIZE
    color: str = ""
    background: str = ""
    bold: bool = True
    scale: float = 1.0
    roll: float = 0.0


HAT_TALL = {"party_hat": 1.0, "top_hat": 0.8, "crown": 0.45, "halo": 0.3}   # face widths above the head
ASPECT = 4 / 3       # the view's width over its height


def layout(elements: list[Element], tracker: Tracker, vars_: dict | None = None) -> list[Drawn]:
    vars_ = vars_ if vars_ is not None else tracker.variables()
    shown = [el for el in elements if el.visible_if is None or el.visible_if.test(vars_)]
    # A label above the head goes above a hat on it, so the two don't overlap.
    face = tracker.face.box
    lift = max((HAT_TALL.get(el.prop, 0) * el.scale * face[2] * ASPECT for el in shown
                if face and el.kind == "prop" and el.anchor == "face_top"), default=0.0)
    out = []
    for el in shown:
        t = tracker.target(el.anchor)
        if t is None:
            continue
        (x, y), box = t
        x, y = x + el.offset[0], y + el.offset[1] - (lift if el.kind == "text" and el.anchor == "face_top" else 0)
        if el.kind == "text":
            align = "above" if isinstance(el.anchor, str) and el.anchor.endswith("_top") else \
                "below" if el.anchor == "face_bottom" else "center"
            out.append(Drawn(el.id, "text", round(x, 3), round(y, 3), text=render(el.text, vars_), align=align,
                             size=el.size, color=el.color, background=el.background, bold=el.bold))
        else:
            if box is not None:
                box = (box[0] + el.offset[0], box[1] + el.offset[1], box[2], box[3])
            roll = tracker.roll if isinstance(el.anchor, str) and el.anchor in FACE_ANCHORS else 0.0
            out.append(Drawn(el.id, el.kind, round(x, 3), round(y, 3), box=tuple(round(v, 3) for v in box) if box
                             else None, what=el.prop or el.shape, size=el.size, color=el.color, scale=el.scale,
                             roll=round(roll, 2)))
    return out


# -- the controller ------------------------------------------------------------------------------------------------
class LiveView:
    """Starts and stops the camera and window, keeps the spec, and turns frames into drawings. The camera and
    window come from liveview_mac (or fakes in tests): camera(on_frame) -> obj with stop(); window(on_close) ->
    obj with show(drawn), close(). Every way out (stop, Esc, the window's close button, idle, quit, an error)
    goes through stop(), which always lets go of the camera."""

    def __init__(self, camera=None, window=None, ready=None, on_note=None, clock=time.monotonic,
                 idle_s: float = IDLE_OFF_S, max_s: float = MAX_ON_S, watch: bool = True):
        self.camera_factory = camera
        self.window_factory = window
        self.ready = ready
        self.on_note = on_note or (lambda s: None)
        self.clock = clock
        self.idle_s, self.max_s, self.watch = idle_s, max_s, watch
        self.elements: list[Element] = []
        self.tracker = Tracker()
        self.camera = None
        self.window = None
        self._lock = threading.RLock()
        self._last_drawn: list | None = None
        self._changed_at = 0.0
        self._run = 0

    @property
    def on(self) -> bool:
        return self.camera is not None

    def _mac(self):
        from . import liveview_mac

        return liveview_mac

    def start(self, raws) -> str:
        with self._lock:
            elements = parse_elements(raws if raws is not None else [])
            if self.on:
                self.elements = elements
                self._touch()
                return "Live view updated. " + self.summary()
            why = (self.ready or self._mac().camera_ready)()
            if why:
                return why
            self.elements = elements
            self.tracker = Tracker()
            self._last_drawn = None
            try:
                self.window = (self.window_factory or self._mac().Window)(on_close=lambda: self.stop("window closed"))
                self.camera = (self.camera_factory or self._mac().Camera)(on_frame=self.on_frame, window=self.window)
            except Exception as e:  # noqa: BLE001
                self.stop()
                return f"The camera wouldn't start: {e}"
            self._touch()
            self.tracker.last_seen = self.clock()
            self._run += 1
            _guard_exit()
            if self.watch:
                threading.Thread(target=self._watch_idle, args=(self._run,), daemon=True).start()
            return "Live view is on (the camera stays on this Mac). " + self.summary()

    def update(self, set_=None, remove=None, clear: bool = False) -> str:
        with self._lock:
            new = parse_elements(set_ or [], [] if clear else self.elements)
            current = [] if clear else list(self.elements)
            gone = []
            for rid in remove or []:
                rid = str(rid)
                hit = [e for e in current if e.id == rid] or [e for e in current if e.kind == "prop" and e.prop == rid]
                if not hit:
                    raise SpecError([f"remove: no element '{rid}' (there are: "
                                     f"{', '.join(e.id for e in current) or 'none'})"])
                gone += [e.id for e in hit]
                current = [e for e in current if e not in hit]
            for e in new:
                i = next((k for k, c in enumerate(current) if c.id == e.id), None)
                if i is None:
                    current.append(e)
                else:
                    current[i] = e
            if len(current) > MAX_ELEMENTS:
                raise SpecError([f"at most {MAX_ELEMENTS} elements"])
            self.elements = current
            if not self.on:
                return self.start([e.source | {"id": e.id} for e in current])
            self._touch()
            self._last_drawn = None
            return "Live view updated" + (f" (removed {', '.join(gone)})" if gone else "") + ". " + self.summary()

    def stop(self, why: str = "") -> str:
        with self._lock:
            cam, win = self.camera, self.window
            self.camera, self.window = None, None
            self._run += 1
        for thing in (cam, win):
            if thing is None:
                continue
            try:
                thing.stop() if thing is cam else thing.close()
            except Exception:  # noqa: BLE001
                pass
        if cam is None and win is None:
            return "Live view is off."
        return "Live view is off" + (f" ({why})" if why else "") + "; the camera is off."

    def summary(self) -> str:
        if not self.elements:
            return "Nothing is drawn yet."
        return "Showing " + "; ".join(describe(e) for e in self.elements) + "."

    def state(self) -> str:
        if not self.on:
            return "Live view is off."
        v = self.tracker.variables()
        return ", ".join(f"{k}={_show(v[k])}" for k in VARIABLES)

    def _touch(self) -> None:
        self._changed_at = self.clock()

    def on_frame(self, frame: Frame, now: float | None = None) -> list | None:
        """One analysed frame (the camera's queue): track, lay out, and redraw only if something moved."""
        now = self.clock() if now is None else now
        with self._lock:
            if not self.on:
                return None
            self.tracker.update(frame, now)
            drawn = layout(self.elements, self.tracker)
            if drawn == self._last_drawn:
                return None
            self._last_drawn = drawn
            win = self.window
        if win is not None:
            win.show(drawn)
        return drawn

    def check_idle(self) -> str | None:
        """Turn off when nobody was seen for idle_s, or max_s after the last change; returns what was said."""
        now = self.clock()
        if not self.on:
            return None
        if now - self.tracker.last_seen > self.idle_s:
            return self.stop("nobody in the picture for a while")
        if now - self._changed_at > self.max_s:
            return self.stop(f"it was on for {int(self.max_s // 60)} minutes")
        return None

    def _watch_idle(self, run: int) -> None:
        while self.on and run == self._run:
            time.sleep(2)
            if run == self._run:
                said = self.check_idle()
                if said:
                    self.on_note(said)


_view: list[LiveView | None] = [None]


def view(on_note=None) -> LiveView:
    if _view[0] is None:
        _view[0] = LiveView(on_note=on_note)
    if on_note is not None:
        _view[0].on_note = on_note
    return _view[0]


def stop_if_on(why: str = "") -> bool:
    """Esc and quitting: turn it off if it's on. True if it was on."""
    v = _view[0]
    if v is None or not v.on:
        return False
    v.stop(why)
    return True


_exit_guarded: list[bool] = []


def _guard_exit() -> None:
    if _exit_guarded:
        return
    _exit_guarded.append(True)
    import atexit

    atexit.register(lambda: stop_if_on("Orbit quit"))


# -- tools ----------------------------------------------------------------------------------------------------------
_ELEMENT_DOC = (
    "Each element: {id, kind: text|prop|shape, anchor, offset, style, text|prop|shape, visible_if}. anchor: "
    "face_top (above the head), face_center, face_eyes, face_bottom, left_hand, right_hand, any_hand, "
    "left_hand_top, right_hand_top, any_hand_top, a fixed spot (top_left, top, top_right, left, center, right, "
    "bottom_left, bottom, bottom_right) or {x, y} fractions of the view (0,0 top left). Left/right are the "
    "user's own hands. offset: [dx, dy] fractions of the view, y down. style: {size (points, default 22), "
    "color, background (color or none), bold}; colors: " + ", ".join(COLORS) + ", black, #rrggbb. prop: "
    + ", ".join(PROPS) + " (follows the face, tilts with it). shape: box or circle around the face/hand, dot at "
    "the anchor. text is a template: {variable} and {condition ? this : that}, condition = var, !var or var "
    "op value (== != > >= < <=). Variables: " + ", ".join(VARIABLES) + ". visible_if: a condition.")


def sdk_tools() -> list:
    """live_view, live_view_update, live_view_stop, live_view_state (mcp__orbit__)."""
    import asyncio

    from claude_agent_sdk import tool

    def text(s: str) -> dict:
        return {"content": [{"type": "text", "text": s}]}

    def note(s: str) -> None:
        from .tasks import notify_mac

        notify_mac("Orbit", s)

    async def run(fn, *a) -> dict:
        try:
            return text(await asyncio.to_thread(fn, *a))
        except SpecError as e:
            return text("The live view spec has problems, nothing changed. Fix these and call again: "
                        + " | ".join(e.errors))
        except Exception as e:  # noqa: BLE001
            return text(f"Error: {e}")

    elements = {"type": "array", "items": {"type": "object"}, "description": _ELEMENT_DOC}

    @tool("live_view", "Live camera view: a small always-on-top window showing the user (mirrored like a "
          "selfie) with things drawn on it that follow them in real time: their name above their head, a live "
          "finger counter by a hand, a hat, sunglasses, a box around a hand... Use it for anything LIVE about the "
          "user in the camera ('label me', 'show how many fingers I hold up', 'put a hat on me'), not screenshots "
          "or ui_guide. Starts the camera (only on the Mac; no picture is kept or sent) with these elements, or "
          "replaces all of them if it's on. Example: [{\"id\": \"name\", \"kind\": \"text\", \"anchor\": "
          "\"face_top\", \"text\": \"Kari · {finger_count} fingers\"}, {\"id\": \"hat\", \"kind\": \"prop\", "
          "\"prop\": \"party_hat\"}]. Esc or live_view_stop turns it off.",
          {"type": "object", "properties": {"elements": elements}, "required": ["elements"]})
    async def live_view(a):
        return await run(lambda: view(note).start(a.get("elements") or []))

    @tool("live_view_update", "Change the live view by element id, keeping the rest: set adds elements or "
          "replaces the ones with the same id ('add a counter', 'make the name bigger'); remove takes ids (or a "
          "prop's name: 'remove the hat'); clear: true removes everything first. Starts it if it's off.",
          {"type": "object", "properties": {"set": elements, "remove": {"type": "array", "items": {"type": "string"}},
                                            "clear": {"type": "boolean"}}})
    async def live_view_update(a):
        return await run(lambda: view(note).update(a.get("set") or [], a.get("remove") or [], bool(a.get("clear"))))

    @tool("live_view_stop", "Turn the live camera view off (closes its window, the camera goes off).",
          {"type": "object", "properties": {}})
    async def live_view_stop(a):
        return await run(lambda: view(note).stop())

    @tool("live_view_state", "What the live view sees right now, as numbers only (never a picture): "
          "finger_count, left/right fingers, hands visible, hand open/closed, face position. For questions like "
          "'how many fingers am I holding up?' while it's on.", {"type": "object", "properties": {}})
    async def live_view_state(a):
        return await run(lambda: view(note).state())

    return [live_view, live_view_update, live_view_stop, live_view_state]
