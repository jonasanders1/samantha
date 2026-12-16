"""Hand mode: use your hand in front of the camera as a mouse. Off unless the user turns it on (by voice or the
menu), and it turns itself off after a few minutes without seeing a hand. Everything stays on the Mac: Apple's
Vision framework finds the hand's joints in each camera frame; no picture is kept or sent.

  open hand    moves the pointer, nothing else (like moving a mouse without pressing it)
  close it     presses the mouse button where the pointer is
  move it      drags (windows by the title bar, window edges and corners, sliders, files...)
  open it      lets go of the button; a quick close and open is a click, two are a double click

The pointer works like a mouse, not a touch screen: it moves by how far the hand moves (slow moves are precise,
fast ones cover the screen), and stays put when the hand leaves the picture. A filter takes out the camera's
jitter, small wobbles don't move it at all, and it stops while the hand closes or opens so small targets like a
window's red and green buttons can be hit. The button is always let go when the hand is lost, hand mode turns
off or Orbit quits.

Resizing: every window's corners and edges have big grab zones (about 50 px around a corner). On one, the pointer
slows down and the corner or edge lights up orange; closing the hand there grabs it, and moving resizes the
window through Accessibility (from the corner the hand closed on, the opposite side stays put) until the hand
opens. No exact hit on the few-pixel border is needed.

Windows partly off the screen keep their grips on the part you can see (a side cut off by the screen's edge
grabs from the edge, with a wider zone). One that's only a sliver on screen lights up its top bar: close the
hand on what shows of its title bar or toolbar, or just next to it, to pull it back. No hand move or title bar
drag leaves a window with less than 200 x 120 points on a screen. Holding the hand near the camera picture's edge keeps pushing the pointer
that way, so the screen's edges and corners are always reachable.

Like a mouse, a window only moves when grabbed by its top (title bar or toolbar) and only resizes from its
corners and edges; closing the hand over its content is an ordinary press there (a click, or a drag that
selects), never a move. The same goes for its top bar: a quick close and open on a tab, a tab's close button or
a link is a click right there, and closing and moving drags whatever is there (a tab to reorder it, or the
window by its title bar). A click stays a click: the pointer stops while the hand closes and opens, and for a
moment after the press only a clear move starts a drag. Two quick closes in a row are a double click, and on a file
or folder in Finder or on the Desktop one quick close and open already is one, so it opens (never after a
drag: holding closed and moving drags the file). Windows always move by a real title bar drag (mouse down, dragged, up), also a sliver's
(from a spot on its title bar that drags, found through Accessibility), so dragging one to the screen's edge or
a corner shows macOS's own tiling outlines and opening the hand there snaps it. At the edge the tiling wins: the
keep-on-screen check waits a second and then only pulls a window back that really was left too far out.

Pointer and button go out as real mouse events (Quartz, tagged as Orbit's). The camera needs
NSCameraUsageDescription in Orbit.app's Info.plist (scripts/build_app.sh) and the Camera permission.
"""

from __future__ import annotations

import atexit
import math
import os
import signal
import threading
import time
from dataclasses import dataclass, field

FINGERS = ("Index", "Middle", "Ring", "Little")
# Hand shape: fingertips' distance to the wrist / the palm's length. A fist is ~1.0, an open hand ~1.9.
CLOSED_BELOW = 1.30      # this closed (for PRESS_FRAMES frames in a row) presses the button
OPEN_ABOVE = 1.60        # this open (for RELEASE_FRAMES frames in a row) lets go; in between nothing changes
CLOSING_BELOW = 1.50     # an open hand this closed has started to close: the pointer stops so it can't slip
OPENING_ABOVE = 1.40     # a closed hand this open has started to open: the pointer stops, so it lets go in place
PRESS_FRAMES = 3
RELEASE_FRAMES = 3
SHAPE_SMOOTH = 0.6       # how much of each new openness reading counts (the rest is the previous value)
FREEZE_MAX_S = 0.5       # a hand held half closed gets the pointer back after this long
SETTLE_S = 0.15          # the pointer stays still this long after a press or a release
DRAG_START = 12.0        # points the hand must move while closed before it drags (so a click stays a click)
DRAG_HOLD_S = 0.25       # ... and for this long after the press only a clear move (DRAG_FAST) drags: the wobble
DRAG_FAST = 40.0         #     of a quick close and open is a click, never a drag
# Pointer: a One Euro filter on the hand's position (calm when slow, little lag when fast), then mouse-like
# relative motion with acceleration. Picture units are camera picture widths; speeds are per second.
FILTER_MIN_CUTOFF = 0.5  # Hz: lower = steadier when the hand is nearly still
FILTER_BETA = 3.0        # how quickly the filter opens up as the hand speeds up
FILTER_D_CUTOFF = 1.0
DEAD_ZONE = 0.012        # a resting hand must move this far before the pointer moves at all
STILL_SPEED = 0.04       # slower than this for STILL_S: the hand is resting again (the dead zone comes back)
STILL_S = 0.15
GAIN_SLOW = 0.35         # screen widths per picture width when moving slowly (precise)
GAIN_FAST = 1.8          # ... and when moving fast (across the screen with a short move)
SPEED_SLOW = 0.08
SPEED_FAST = 1.0
NEAR_GAIN = 0.5          # slower still on a window's corner or edge, so the pointer stays on it
# Grabbing a window's corner or edge to resize it: big zones around them (screen points), so the hand doesn't
# have to hit the few-pixel border macOS uses. Top corners reach only a little inside, so the title bar and the
# red, yellow and green buttons stay clickable.
CORNER_OUT = 56          # how far outside a corner still grabs it
CORNER_IN = 30           # ... and inside (bottom corners)
TOP_CORNER_IN = 4
EDGE_OUT = 24            # the same for the edges
EDGE_IN = 8
TOP_EDGE_IN = 0          # the top edge grabs only from outside: tabs sit right at a window's top
STICKY = 16              # a grip being shown holds on this much further out (no flicker at the zone's border)
MIN_W, MIN_H = 240, 160  # a resize never makes a window smaller than this
WINS_EVERY_S = 0.4       # how often the window list is read again for grips
# Windows partly off the screen: grips sit on the part you can see, a side cut off by the screen's edge reaches
# further in, and a window that's only a sliver on screen can be grabbed by what shows of its top bar (and a bit
# around it, not its content) to
# pull it back. No drag or drop leaves a window with less than KEEP_W x KEEP_H on a screen, title bar included.
CLIPPED_IN = 24          # extra inward reach for a side cut off by the screen's edge
SLIVER_W, SLIVER_H = 160, 100   # less than this showing (of a bigger window): a sliver
SLIVER_PAD = 40          # a sliver's top bar grab zone reaches this far around it (not down into the content)
TOP_BAR_H = 52           # a window's top this tall is its title bar and toolbar: the only part that moves it
KEEP_W, KEEP_H = 200, 120
# Native edge tiling: macOS shows its half/quarter/full outlines and snaps the window only for a real title bar
# drag (mouse down, dragged, up), so the hand always moves windows that way when it can, also a sliver's (from a
# spot on its title bar that drags). Let go at the screen's edge and the tiling wins: the keep-on-screen check
# waits until it's done and then only acts if the window really was left too far out.
EDGE_TOL = 2.0           # points from the screen's edge that count as "at the edge"
TILE_WAIT_S = 1.0        # how long the keep-on-screen check waits after a release at the edge
TITLE_YS = (6.0, 12.0)   # points below a window's top to try: its title bar or toolbar (6 misses most buttons)
TITLE_SKIP = 76.0        # points from its left side: past the red, yellow and green buttons
TITLE_STEP = 24.0
DRAGGABLE_ROLES = {"AXWindow", "AXToolbar", "AXStaticText", "AXUnknown"}
# Reaching the screen's edges: the hand near the camera picture's edge keeps pushing the pointer that way (like
# a joystick), faster the closer it is, so the edges and corners are reachable however far the pointer is.
PUSH_ZONE_X = 0.12       # picture widths from the left and right edges
PUSH_ZONE_Y = 0.10       # ... and the top and bottom
PUSH_SPEED = 0.6         # screen widths a second at the picture's very edge
PICTURE_ASPECT = 0.75    # the camera picture is 4:3, so a picture unit up is 3/4 of one across
# Clicks: a quick close and open is a click (clickState 1); a second one soon after on the same spot a double click
# (clickState 2), with more time and room than a mouse gets, since a hand is slower. On a file or folder in
# Finder or on the Desktop, which only open with a double click, one quick close and open already sends the
# double click (down, up, down, up with clickState 2), so the item opens; never after a drag.
HAND_DOUBLE_S = 1.0      # a second press within this long (or the system's double click time if longer) ...
HAND_DOUBLE_PX = 12.0    # ... and this close counts as a double click
OPEN_MAX_HOLD_S = 1.0    # a close held longer than this is a long press: it doesn't open the file
FILE_VIEWS = {"ListView", "IconView", "ColumnView", "GalleryView"}   # Finder's file views (AXIdentifier)
ITEM_ROLES = {"AXRow", "AXGroup"}                                     # a file or folder in them
LOST_RELEASE_S = 0.4     # a pressed button is let go this long after the hand leaves the picture
LOST_RESET_S = 0.3       # a hand that comes back after this long starts fresh (like lifting a mouse)
IDLE_OFF_S = 180         # no hand for this long: the camera turns off


def openness(pts: dict) -> float | None:
    """How open the hand is: mean fingertip-to-wrist distance over the palm's length (wrist to middle knuckle).
    pts: joint name -> (x, y) in the picture (0-1). None when the joints aren't there."""
    try:
        wx, wy = pts["Wrist"]
        mx, my = pts["MiddleMCP"]
    except KeyError:
        return None
    palm = math.hypot(mx - wx, my - wy)
    if palm < 1e-4:
        return None
    tips = [pts.get(f"{f}Tip") for f in FINGERS]
    tips = [t for t in tips if t is not None]
    if len(tips) < 3:
        return None
    return sum(math.hypot(x - wx, y - wy) for x, y in tips) / len(tips) / palm


def anchor(pts: dict) -> tuple[float, float] | None:
    """Where the hand is: the middle of the knuckles and the wrist (steady whether the hand is open or closed)."""
    keys = [k for k in ("Wrist", "IndexMCP", "MiddleMCP", "RingMCP", "LittleMCP") if k in pts]
    if len(keys) < 3:
        return None
    return sum(pts[k][0] for k in keys) / len(keys), sum(pts[k][1] for k in keys) / len(keys)


class OneEuro:
    """The One Euro filter (Casiez et al. 2012) for one coordinate: strong smoothing at low speed, less as the
    speed goes up, so a still hand is calm and a moving one doesn't lag."""

    def __init__(self, min_cutoff=FILTER_MIN_CUTOFF, beta=FILTER_BETA, d_cutoff=FILTER_D_CUTOFF):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x: float | None = None
        self.dx = 0.0
        self.t = 0.0

    @staticmethod
    def _alpha(dt: float, cutoff: float) -> float:
        return 1.0 / (1.0 + 1.0 / (2 * math.pi * cutoff * dt))

    def __call__(self, x: float, t: float) -> float:
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(t - self.t, 1e-3)
        self.dx += self._alpha(dt, self.d_cutoff) * ((x - self.x) / dt - self.dx)
        self.x += self._alpha(dt, self.min_cutoff + self.beta * abs(self.dx)) * (x - self.x)
        self.t = t
        return self.x


def gain(speed: float) -> float:
    """Screen widths per picture width at this hand speed (picture widths a second): mouse-like acceleration."""
    if speed <= SPEED_SLOW:
        return GAIN_SLOW
    if speed >= SPEED_FAST:
        return GAIN_FAST
    return GAIN_SLOW + (GAIN_FAST - GAIN_SLOW) * (speed - SPEED_SLOW) / (SPEED_FAST - SPEED_SLOW)


def edge_push(f: tuple[float, float], dt: float, screen_w: float) -> tuple[float, float]:
    """Pointer points to add this frame for a hand near the camera picture's edge (f: picture coordinates)."""
    def depth(v: float, zone: float) -> float:
        if v < zone:
            return (zone - v) / zone
        if v > 1 - zone:
            return -(v - (1 - zone)) / zone
        return 0.0
    k = PUSH_SPEED * dt * screen_w
    # mirrored: the picture's left (x near 0) is the user's right; Vision's y goes up, so a hand low in the
    # picture (y near 0) pushes the pointer down the screen and one high up pushes it up
    return depth(f[0], PUSH_ZONE_X) * k, depth(f[1], PUSH_ZONE_Y) * k


Rect = tuple[float, float, float, float]


def handle_at(x: float, y: float, r: Rect, extra: float = 0.0, wide: str = "") -> str | None:
    """Which part of window r (x, y, w, h; top left origin) the point grabs for a resize: a corner ("tl", "tr",
    "bl", "br"), an edge ("l", "r", "t", "b") or None. extra widens every zone (for the grip already shown);
    the sides in wide (cut off by the screen's edge) reach CLIPPED_IN further inside."""
    wx, wy, ww, wh = r
    d = {"l": x - wx, "r": wx + ww - x, "t": y - wy, "b": wy + wh - y}   # distance to each side, > 0 inside

    def inside(side: str, base: float) -> float:
        return base + extra + (CLIPPED_IN if side in wide else 0.0)

    co = CORNER_OUT + extra
    best = None
    for v in "tb":
        cin = TOP_CORNER_IN if v == "t" else CORNER_IN
        if not -co <= d[v] <= inside(v, cin):
            continue
        for hz in "lr":
            if -co <= d[hz] <= inside(hz, cin):
                dist = abs(d[v]) + abs(d[hz])
                if best is None or dist < best[0]:
                    best = (dist, v + hz)
    if best:
        return best[1]
    eo = EDGE_OUT + extra
    if -extra <= d["t"] and -extra <= d["b"]:
        for hz in sorted("lr", key=lambda s: abs(d[s])):
            if -eo <= d[hz] <= inside(hz, EDGE_IN):
                return hz
    if -extra <= d["l"] and -extra <= d["r"]:
        for v in sorted("bt", key=lambda s: abs(d[s])):
            if -eo <= d[v] <= inside(v, TOP_EDGE_IN if v == "t" else EDGE_IN):
                return v
    return None


def clip(r: Rect, area: Rect) -> Rect | None:
    """The part of r inside area (None: nothing)."""
    x0, y0 = max(r[0], area[0]), max(r[1], area[1])
    x1, y1 = min(r[0] + r[2], area[0] + area[2]), min(r[1] + r[3], area[1] + area[3])
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def cut_sides(r: Rect, vis: Rect) -> str:
    """The sides of r the screen's edge cuts off (the visible part's side isn't the window's)."""
    return "".join(s for s, cut in (("l", vis[0] > r[0]), ("t", vis[1] > r[1]),
                                    ("r", vis[0] + vis[2] < r[0] + r[2]),
                                    ("b", vis[1] + vis[3] < r[1] + r[3])) if cut)


def top_bar(r: Rect, vis: Rect) -> Rect | None:
    """The visible part of a window's title bar and toolbar (its top TOP_BAR_H points), or None."""
    return clip((r[0], r[1], r[2], min(TOP_BAR_H, r[3])), vis)


def is_sliver(r: Rect, vis: Rect) -> bool:
    return vis != r and ((vis[2] < SLIVER_W and r[2] > vis[2]) or (vis[3] < SLIVER_H and r[3] > vis[3]))


def grip_at(x: float, y: float, wins: list, current: tuple | None = None, area: Rect | None = None) -> tuple | None:
    """The grip under the point: (key, rect, handle, visible part) of the frontmost window whose corner or edge
    zone it is in; handle "move" (the visible part being its top bar) for a window that's only a sliver on
    screen, grabbed by what shows of its title bar or toolbar to pull it back.
    wins: [(key, rect)] front to back; area: the screen the pointer is on. A window the point is inside (not on
    its border) hides those behind it."""
    for key, r in wins:
        vis = clip(r, area) if area is not None else r
        if vis is None:
            continue
        extra = STICKY if current is not None and current[0] == key else 0.0
        if is_sliver(r, vis):
            top = top_bar(r, vis)
            if top is not None:
                pad = SLIVER_PAD + extra   # around the top bar, but never down into the content
                if top[0] - pad <= x <= top[0] + top[2] + pad and top[1] - pad <= y <= top[1] + top[3]:
                    return key, r, "move", top
            if vis[0] <= x < vis[0] + vis[2] and vis[1] <= y < vis[1] + vis[3]:
                return None        # its content: an ordinary press, and it hides what's behind
            continue
        h = handle_at(x, y, vis, extra, cut_sides(r, vis))
        if h:
            return key, r, h, vis
        if vis[0] <= x < vis[0] + vis[2] and vis[1] <= y < vis[1] + vis[3]:
            return None
    return None


def at_edge(x: float, y: float, area: Rect, tol: float = EDGE_TOL) -> bool:
    """Is the point on the screen's edge (where macOS offers to tile a dragged window)?"""
    ax, ay, w, h = area
    return x <= ax + tol or x >= ax + w - 1 - tol or y <= ay + tol or y >= ay + h - 1 - tol


def title_candidates(r: Rect, vis: Rect) -> list[tuple[float, float]]:
    """Spots on the visible part of a window's title bar to try for a drag: from the middle outwards, never on
    the red, yellow and green buttons. Empty when the title bar isn't on screen."""
    lo, hi = max(vis[0] + 6, r[0] + TITLE_SKIP), vis[0] + vis[2] - 6
    out = []
    for y in (r[1] + dy for dy in TITLE_YS):
        if not vis[1] <= y < vis[1] + vis[3] or hi < lo:
            continue
        mid = (lo + hi) / 2
        out.append((mid, y))
        i = 1
        while True:
            more = [(x, y) for x in (mid - i * TITLE_STEP, mid + i * TITLE_STEP) if lo <= x <= hi]
            if not more:
                break
            out += more
            i += 1
    return out


def _shows_enough(r: Rect, s: Rect) -> bool:
    x, y, w, h = r
    kw, kh = min(KEEP_W, w), min(KEEP_H, h)
    return x <= s[0] + s[2] - kw and x + w >= s[0] + kw and s[1] <= y <= s[1] + s[3] - kh


def keep_visible(r: Rect, screens: list) -> Rect:
    """r moved (never resized) so at least KEEP_W x KEEP_H of it, title bar included, is on a screen; unchanged
    when it already is. It goes to the screen it overlaps most (or the nearest one)."""
    if not screens or any(_shows_enough(r, s) for s in screens):
        return r
    x, y, w, h = r

    def score(s):
        c = clip(r, s)
        if c is not None:
            return -c[2] * c[3]
        return math.hypot(x + w / 2 - (s[0] + s[2] / 2), y + h / 2 - (s[1] + s[3] / 2))

    s = min(screens, key=score)
    kw, kh = min(KEEP_W, w), min(KEEP_H, h)
    return (min(max(x, s[0] + kw - w), s[0] + s[2] - kw), min(max(y, s[1]), s[1] + s[3] - kh), w, h)


def grip_point(r: Rect, handle: str, x: float, y: float) -> tuple[float, float]:
    """The point on the window's border a grip holds: the corner itself, or the nearest point of the edge."""
    wx, wy, ww, wh = r
    gx = wx if "l" in handle else wx + ww if "r" in handle else min(max(x, wx), wx + ww)
    gy = wy if "t" in handle else wy + wh if "b" in handle else min(max(y, wy), wy + wh)
    return gx, gy


def resized(r: Rect, handle: str, dx: float, dy: float) -> Rect:
    """Window r after dragging its handle by (dx, dy); the opposite side stays put, never below MIN_W x MIN_H."""
    x, y, w, h = r
    if "l" in handle:
        nx = min(x + dx, x + w - MIN_W)
        w, x = x + w - nx, nx
    if "r" in handle:
        w = max(w + dx, MIN_W)
    if "t" in handle:
        ny = min(y + dy, y + h - MIN_H)
        h, y = y + h - ny, ny
    if "b" in handle:
        h = max(h + dy, MIN_H)
    return x, y, w, h


@dataclass
class Gesture:
    """Hand shapes over time -> mouse events. Pure: fed with joints, returns what to do:
    ("move", x, y) pointer only, ("down", x, y) press, ("drag", x, y) move while pressed, ("up", x, y) let go.
    Coordinates are screen points (top left origin) inside area."""
    area: tuple[float, float, float, float]
    pos: tuple[float, float] | None = None   # where the pointer is (set it to the real pointer to start there)
    pressed: bool = False
    near: object = None    # near(x, y) -> True on a window's corner or edge: the pointer slows down there
    _shape: float | None = None
    _count: int = 0
    _fx: OneEuro = field(default_factory=OneEuro)
    _fy: OneEuro = field(default_factory=OneEuro)
    _prev: tuple[float, float] | None = None  # the filtered hand position last frame
    _prev_t: float = 0.0
    _rest: tuple[float, float] | None = None  # where a resting hand is (None while it moves)
    _still_since: float | None = None
    _freeze_since: float | None = None
    _settle_until: float = 0.0
    _press_at: tuple[float, float] | None = None
    _press_t: float = 0.0
    _dragging: bool = False
    _virtual: tuple[float, float] | None = None  # where a pressed pointer would be before the drag starts
    _last_seen: float | None = None

    def __post_init__(self):
        if self.pos is None:
            x, y, w, h = self.area
            self.pos = (x + w / 2, y + h / 2)

    def sync(self, x: float, y: float) -> None:
        """The real pointer moved (the user's own mouse or trackpad): carry on from there."""
        if not self.pressed:
            self.pos = self._clamp(x, y)

    def snap(self, x: float, y: float) -> None:
        """Put the pointer on (x, y) right after a press (a grabbed corner): the drag goes on from there."""
        self.pos = self._clamp(x, y)
        if self.pressed and not self._dragging:
            self._press_at = self._virtual = self.pos

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        ax, ay, w, h = self.area
        return min(max(x, ax), ax + w - 1), min(max(y, ay), ay + h - 1)

    def _reset_tracking(self) -> None:
        self._fx, self._fy = OneEuro(), OneEuro()
        self._prev = self._rest = None
        self._still_since = self._freeze_since = None
        self._shape = None
        self._count = 0

    def feed(self, pts: dict | None, now: float) -> list[tuple]:
        out: list[tuple] = []
        a = anchor(pts) if pts else None
        o = openness(pts) if pts else None
        if a is None or o is None:
            if self._last_seen is not None and now - self._last_seen > LOST_RELEASE_S and self.pressed:
                out.append(self._up(now) + ("lost",))   # let go because the hand is gone: not a click
            return out
        if self._last_seen is None or now - self._last_seen > LOST_RESET_S:
            self._reset_tracking()
        self._last_seen = now

        # 1. the hand's shape: smoothed, with hysteresis and a few steady frames before it counts
        self._shape = o if self._shape is None else self._shape + SHAPE_SMOOTH * (o - self._shape)
        o = self._shape
        changing = (not self.pressed and o < CLOSING_BELOW) or (self.pressed and o > OPENING_ABOVE)
        if changing:
            self._freeze_since = self._freeze_since if self._freeze_since is not None else now
        else:
            self._freeze_since = None
        flip = (o < CLOSED_BELOW) if not self.pressed else (o > OPEN_ABOVE)
        self._count = self._count + 1 if flip else 0

        # 2. the pointer: filtered, dead zone at rest, relative with acceleration
        f = (self._fx(a[0], now), self._fy(a[1], now))
        dx = dy = 0.0
        if self._prev is not None:
            dt = max(now - self._prev_t, 1e-3)
            speed = math.hypot(f[0] - self._prev[0], f[1] - self._prev[1]) / dt
            if self._rest is not None:
                if math.hypot(f[0] - self._rest[0], f[1] - self._rest[1]) >= DEAD_ZONE:
                    self._rest, self._still_since = None, None
                    dx, dy = f[0] - self._prev[0], f[1] - self._prev[1]
            else:
                dx, dy = f[0] - self._prev[0], f[1] - self._prev[1]
                if speed < STILL_SPEED:
                    self._still_since = self._still_since if self._still_since is not None else now
                    if now - self._still_since >= STILL_S:
                        self._rest, self._still_since = f, None
                else:
                    self._still_since = None
            g = gain(speed) * (self.area[2])
            if not self.pressed and self.near is not None and self.near(*self.pos):
                g *= NEAR_GAIN
            # mirrored like a mirror picture; Vision's y goes up, the screen's down
            dx, dy = -dx * g, -dy * g * PICTURE_ASPECT
            px, py = edge_push(f, min(dt, 0.1), self.area[2])
            dx, dy = dx + px, dy + py
        else:
            self._rest = f
        self._prev, self._prev_t = f, now

        frozen = now < self._settle_until or (
            self._freeze_since is not None and now - self._freeze_since < FREEZE_MAX_S)
        if self.pressed and self._count >= RELEASE_FRAMES:
            out.append(self._up(now))
            return out
        if not self.pressed and self._count >= PRESS_FRAMES:
            self.pressed, self._count = True, 0
            self._press_at, self._virtual, self._dragging = self.pos, self.pos, False
            self._press_t = now
            self._settle_until = now + SETTLE_S
            self._freeze_since = None
            out.append(("down",) + self.pos)
            return out
        if frozen or (dx == 0 and dy == 0):
            return out
        if self.pressed and not self._dragging:
            self._virtual = self._clamp(self._virtual[0] + dx, self._virtual[1] + dy)
            d = math.hypot(self._virtual[0] - self._press_at[0], self._virtual[1] - self._press_at[1])
            if d < DRAG_START or (now - self._press_t < DRAG_HOLD_S and d < DRAG_FAST):
                return out
            self._dragging = True
            new = self._virtual
        else:
            new = self._clamp(self.pos[0] + dx, self.pos[1] + dy)
        if new == self.pos:
            return out
        self.pos = new
        out.append(("drag" if self.pressed else "move",) + self.pos)
        return out

    def _up(self, now: float) -> tuple:
        self.pressed, self._count, self._dragging = False, 0, False
        self._settle_until = now + SETTLE_S
        self._freeze_since = None
        return ("up",) + tuple(self.pos)


# -- the Mac ----------------------------------------------------------------------------------------------------
_JOINTS = {"Wrist": "VNHumanHandPoseObservationJointNameWrist",
           "ThumbTip": "VNHumanHandPoseObservationJointNameThumbTip"}
for _f in FINGERS:
    _JOINTS[f"{_f}Tip"] = f"VNHumanHandPoseObservationJointName{_f}Tip"
    _JOINTS[f"{_f}MCP"] = f"VNHumanHandPoseObservationJointName{_f}MCP"


def camera_ready(what: str = "hand mode") -> str:
    """"" when the camera can be used; else why not (in words for the user). what: the feature that wants it."""
    from Foundation import NSBundle

    import plistlib
    from pathlib import Path

    # Orbit.app's launcher starts Python, so macOS asks on the app's behalf: its Info.plist has to say why.
    info = dict(NSBundle.mainBundle().infoDictionary() or {})
    app_plist = Path.home() / "Applications/Orbit.app/Contents/Info.plist"
    try:
        info.update(plistlib.loads(app_plist.read_bytes()))
    except Exception:
        pass
    if "NSCameraUsageDescription" not in info and os.environ.get("ORBIT_CAMERA_OK") != "1":
        return ("Orbit.app needs rebuilding to use the camera (scripts/build_app.sh adds the camera "
                "permission text), then a restart.")
    import AVFoundation as AV

    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo)
    if status in (1, 2):
        return "The camera is blocked for Orbit: turn it on in System Settings > Privacy & Security > Camera."
    if status == 0:
        done = threading.Event()
        AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(AV.AVMediaTypeVideo, lambda ok: done.set())
        done.wait(60)
        if AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo) != 3:
            return f"The camera permission wasn't given, so {what} stays off."
    return ""


_cls: list = []


def _frames_class():
    """The camera's frame callback (an Objective-C class can only be defined once per process)."""
    if not _cls:
        import AVFoundation  # noqa: F401  (registers the delegate protocol)
        import objc
        from Foundation import NSObject

        proto = objc.protocolNamed("AVCaptureVideoDataOutputSampleBufferDelegate")

        class OrbitHandFrames(NSObject, protocols=[proto]):
            owner = None

            def captureOutput_didOutputSampleBuffer_fromConnection_(self, out, buf, conn):
                if self.owner is not None:
                    self.owner._frame(buf)

        _cls.append(OrbitHandFrames)
    return _cls[0]


def _pointer() -> tuple[float, float] | None:
    """Where the real pointer is (screen points, top left origin)."""
    try:
        import Quartz as Q

        p = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return float(p.x), float(p.y)
    except Exception:
        return None


def _post(kind: str, x: float, y: float, clicks: int = 1) -> None:
    """One real mouse event: move, down, drag or up (left button), tagged as Orbit's own."""
    import Quartz as Q

    from . import uiax

    t = {"move": Q.kCGEventMouseMoved, "down": Q.kCGEventLeftMouseDown,
         "drag": Q.kCGEventLeftMouseDragged, "up": Q.kCGEventLeftMouseUp}[kind]
    e = Q.CGEventCreateMouseEvent(None, t, Q.CGPointMake(x, y), Q.kCGMouseButtonLeft)
    if kind in ("down", "up", "drag"):
        Q.CGEventSetIntegerValueField(e, Q.kCGMouseEventClickState, clicks)
    Q.CGEventPost(Q.kCGHIDEventTap, uiax._tag(e))


def _window_frames() -> list:
    """[((pid, window number), (x, y, w, h))] of the normal windows on screen, front to back (not Orbit's)."""
    import Quartz as Q

    from .windows import SKIP_APPS

    me = os.getpid()
    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    out = []
    for w in info:
        pid = int(w.get("kCGWindowOwnerPID", 0))
        if (w.get("kCGWindowLayer", 0) != 0 or pid == me or w.get("kCGWindowAlpha", 1) == 0
                or str(w.get("kCGWindowOwnerName") or "") in SKIP_APPS):
            continue
        b = w.get("kCGWindowBounds") or {}
        r = (float(b.get("X", 0)), float(b.get("Y", 0)), float(b.get("Width", 0)), float(b.get("Height", 0)))
        if r[2] >= 120 and r[3] >= 80:
            out.append(((pid, int(w.get("kCGWindowNumber", 0))), r))
    return out


def _screen_rects() -> list:
    """Every display's (x, y, w, h), top left origin."""
    from . import windows as W

    return [sc.rect for sc in W.screens()]


class _AXResizer:
    """Resizes a window through Accessibility (like orbit.windows), so no exact hit on its border is needed."""

    def title_point(self, key, rect: Rect, vis: Rect) -> tuple[float, float] | None:
        """A spot on the window's visible title bar that drags it (what's there belongs to this window and isn't a
        button, tab or field), or None."""
        from . import windows as W

        AS = W._ax()
        sysw = AS.AXUIElementCreateSystemWide()
        for x, y in title_candidates(rect, vis)[:24]:
            try:
                err, el = AS.AXUIElementCopyElementAtPosition(sysw, x, y, None)
                if err != 0 or el is None:
                    continue
                err, pid = AS.AXUIElementGetPid(el, None)
                if err == 0 and pid == key[0] and W._attr(el, "AXRole") in DRAGGABLE_ROLES:
                    return x, y
            except Exception:
                continue
        return None

    def find(self, key, rect):
        from . import windows as W

        AS = W._ax()
        app = AS.AXUIElementCreateApplication(key[0])
        AS.AXUIElementSetMessagingTimeout(app, 0.5)
        for w in W._attr(app, "AXWindows") or []:
            r = W._frame(w)
            if r is not None and W._close(r, rect, 4):
                return w
        return None

    def apply(self, el, old: Rect, new: Rect) -> None:
        from . import windows as W

        moved = (round(new[0]), round(new[1])) != (round(old[0]), round(old[1]))
        if moved and (round(new[2]), round(new[3])) == (round(old[2]), round(old[3])):
            W.move_to(el, new[0], new[1])   # only where it sits
            return
        if moved:
            W._set_frame(el, new)   # a left or top side moved: where and size
            return
        import Quartz as Q

        AS = W._ax()
        W._set(el, "AXSize", AS.AXValueCreate(AS.kAXValueCGSizeType, Q.CGSizeMake(round(new[2]), round(new[3]))))


class _GripUI:
    """The highlight on the corner or edge a closed hand would resize (orbit.marker draws it)."""

    def show(self, rect: Rect, handle: str, point: tuple[float, float], active: bool) -> None:
        from . import marker

        marker.show_grip(rect, handle, point, active)

    def hide(self) -> None:
        from . import marker

        marker.hide_grip()


def opens_on_double(bundle: str, chain: list) -> bool:
    """Does a double click open what's under the pointer? chain: (role, subrole, identifier) of the element
    there and its parents, innermost first. True for a file or folder in a Finder window (list, icon, column or
    gallery view, not the sidebar or empty space) and an icon on the Desktop."""
    if bundle != "com.apple.finder" or not chain:
        return False
    if any(sub == "AXDesktop" for _, sub, _ in chain):
        return chain[0][1] != "AXDesktop"           # an icon (or its name), not the empty desktop
    for i, (role, sub, ident) in enumerate(chain):
        if ident in FILE_VIEWS:
            return any(r in ITEM_ROLES for r, _, _ in chain[:i])   # an item inside the view, not its background
    return False


def _opens_on_double_at(x: float, y: float) -> bool:
    """opens_on_double for what's on screen at (x, y), through an Accessibility hit test."""
    from AppKit import NSRunningApplication

    from . import windows as W

    AS = W._ax()
    err, el = AS.AXUIElementCopyElementAtPosition(AS.AXUIElementCreateSystemWide(), x, y, None)[:2]
    if err != 0 or el is None:
        return False
    err, pid = AS.AXUIElementGetPid(el, None)
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if err == 0 else None
    bundle = str(app.bundleIdentifier() or "") if app is not None else ""
    if bundle != "com.apple.finder":
        return False
    chain = []
    while el is not None and len(chain) < 12:
        chain.append((W._attr(el, "AXRole"), W._attr(el, "AXSubrole"), str(W._attr(el, "AXIdentifier") or "")))
        el = W._attr(el, "AXParent")
    return opens_on_double(bundle, chain)


def _double_click_s() -> float:
    try:
        from AppKit import NSEvent

        return float(NSEvent.doubleClickInterval())
    except Exception:
        return 0.5


class HandMode:
    """The camera loop. start() and stop() from any thread; on_note(text) tells the user things out loud."""

    def __init__(self, on_note=None, post=_post, wins=_window_frames, resizer=None, ui=None,
                 opener=_opens_on_double_at,
                 screens=_screen_rects):
        self.on_note = on_note or (lambda s: None)
        self.post = post
        self.wins_src = wins
        self.screens_src = screens
        self.opener = opener                  # opener(x, y): does a double click open what's there (a file)?
        self._open_here = False
        self._opened = (0.0, 0.0, 0.0)        # when and where a file was just opened (time, x, y)
        self._swallow = False                 # this press is the user's own second click of that: send nothing
        self._screens: list = []
        self._press_win = None                # the window a mouse press landed on (kept on screen after a drag)
        self._keep_due: tuple | None = None    # (window, when): check it's on screen once edge tiling is done
        self._dragged = False
        self.resizer = resizer or _AXResizer()
        self.ui = ui or _GripUI()
        self._wins: list = []
        self._wins_at = -1e9
        self._grip: tuple | None = None      # (key, rect, handle, visible part) under the pointer: closing grabs it
        self._resize: dict | None = None     # the resize in progress
        self.session = None
        self._delegate = None
        self._queue = None
        self._busy = False
        self._lock = threading.RLock()
        self._gesture: Gesture | None = None
        self._down: tuple[float, float] | None = None   # where the button is held down (None: it's up)
        self._posted: tuple[float, float] | None = None
        self._clicks = 0
        self._last_down = (0.0, 0.0, 0.0)                # time, x, y of the last press
        self._last_hand = 0.0
        self.clicks = 0

    @property
    def on(self) -> bool:
        return self.session is not None

    def start(self) -> str:
        if self.on:
            return "Hand mode is already on: open hand moves the pointer, close it to press, open it to let go."
        why = camera_ready()
        if why:
            return why
        import AVFoundation as AV
        import dispatch
        from AppKit import NSScreen

        f = NSScreen.screens()[0].frame()  # the whole main display, menu bar included
        self._gesture = Gesture((0.0, 0.0, float(f.size.width), float(f.size.height)), pos=_pointer(),
                                near=self._near)
        dev = AV.AVCaptureDevice.defaultDeviceWithMediaType_(AV.AVMediaTypeVideo)
        if dev is None:
            return "I can't find a camera."
        inp, err = AV.AVCaptureDeviceInput.deviceInputWithDevice_error_(dev, None)
        if inp is None:
            return f"The camera wouldn't start: {err}"
        s = AV.AVCaptureSession.alloc().init()
        s.setSessionPreset_(AV.AVCaptureSessionPreset640x480)
        s.addInput_(inp)
        out = AV.AVCaptureVideoDataOutput.alloc().init()
        out.setAlwaysDiscardsLateVideoFrames_(True)
        self._delegate = _frames_class().alloc().init()
        self._delegate.owner = self
        self._queue = dispatch.dispatch_queue_create(b"orbit.hands", None)
        out.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        s.addOutput_(out)
        _guard_exit()
        self.session = s
        self._last_hand = time.monotonic()
        s.startRunning()
        threading.Thread(target=self._watch_idle, daemon=True).start()
        return ("Hand mode is on. Your open hand moves the pointer; close it to press the mouse button, move to "
                "drag, and open it to let go. A quick close and open is a click. Near a window's corner or edge it "
                "lights up orange: close your hand there to resize the window.")

    def stop(self, why: str = "") -> str:
        with self._lock:
            s, self.session = self.session, None
            self.release()
        if s is None:
            return "Hand mode is off."
        try:
            s.stopRunning()
        except Exception:
            pass
        n, self.clicks = self.clicks, 0
        return "Hand mode is off" + (f" ({why})" if why else "") + (f"; you pressed {n} time(s)." if n else ".")

    def release(self) -> None:
        """Let go of the mouse button if hand mode holds it down. Safe to call any time, from any thread."""
        with self._lock:
            d, self._down = self._down, None
            self._resize, self._grip = None, None
            self._swallow = False
            try:
                self.ui.hide()
            except Exception:
                pass
            if self._gesture is not None:
                self._gesture.pressed = False
            if d is not None:
                try:
                    self.post("up", d[0], d[1], self._clicks or 1)
                except Exception:
                    pass

    def _watch_idle(self) -> None:
        while self.on:
            time.sleep(5)
            if self.on and time.monotonic() - self._last_hand > IDLE_OFF_S:
                self.on_note(self.stop("no hand for a few minutes, so the camera is off again"))

    # -- per frame (the camera's queue) --
    def _frame(self, buf) -> None:
        if self._busy or not self.on:
            return
        self._busy = True
        try:
            pts = self._joints(buf)
            self.handle(pts, time.monotonic())
        except Exception:
            self.release()
        finally:
            self._busy = False

    def handle(self, pts: dict | None, now: float, pointer=_pointer) -> None:
        """One camera frame's joints (or None): update the gesture and post its mouse events."""
        with self._lock:
            g = self._gesture
            if not self.on or g is None:
                return
            if pts:
                self._last_hand = now
            if self._down is None and self._posted is not None:
                real = pointer()   # the user moved the real mouse or trackpad meanwhile: carry on from there
                if real is not None and math.hypot(real[0] - self._posted[0], real[1] - self._posted[1]) > 3:
                    g.sync(*real)
            if self._keep_due is not None and now >= self._keep_due[1] and not g.pressed:
                key, self._keep_due = self._keep_due[0], None
                self._keep_on_screen(key, now)
            if not g.pressed and pts and now - self._wins_at >= WINS_EVERY_S:
                self._read_windows(now)
            for ev in g.feed(pts, now):
                self._act(ev, now)
            if not g.pressed and self._resize is None:
                self._show_grip(self._grip_at(*g.pos))

    def _read_windows(self, now: float) -> list:
        self._wins_at = now
        try:
            self._wins = list(self.wins_src() or [])
        except Exception:
            self._wins = []
        try:
            self._screens = list(self.screens_src() or []) or [self._gesture.area]
        except Exception:
            self._screens = [self._gesture.area]
        return self._wins

    def _grip_at(self, x: float, y: float) -> tuple | None:
        if not self._wins or self._gesture is None:
            return None
        return grip_at(x, y, self._wins, self._grip, self._gesture.area)

    def _near(self, x: float, y: float) -> bool:
        return self._grip_at(x, y) is not None

    def _vis(self, r: Rect) -> Rect:
        return clip(r, self._gesture.area) or r

    def _show_grip(self, grip: tuple | None) -> None:
        if grip == self._grip:
            return
        self._grip = grip
        try:
            if grip is None:
                self.ui.hide()
            else:
                self.ui.show(grip[3], grip[2], grip_point(grip[3], grip[2], *self._gesture.pos), False)
        except Exception:
            pass

    def _start_resize(self, x: float, y: float, now: float) -> bool:
        """Closing the hand on a lit corner, edge or sliver: resize (or for a sliver, move) that window through
        Accessibility instead of pressing the button."""
        key, rect, handle, vis = self._grip
        try:
            el = self.resizer.find(key, rect)
        except Exception:
            el = None
        if el is None:
            return False
        px, py = grip_point(vis, handle, x, y)   # on the visible part: a cut-off corner is held at the screen edge
        self._gesture.snap(px, py)
        px, py = self._gesture.pos
        self._resize = {"el": el, "start": rect, "rect": rect, "handle": handle, "at": (px, py)}
        self.post("move", px, py)
        self._posted = (px, py)
        self.clicks += 1
        try:
            self.ui.show(vis, handle, (px, py), True)
        except Exception:
            pass
        return True

    def _drag_window(self, rs: dict, x: float, y: float) -> None:
        dx, dy = x - rs["at"][0], y - rs["at"][1]
        if rs["handle"] == "move":
            sx, sy, w, h = rs["start"]
            new = keep_visible((sx + dx, sy + dy, w, h), self._screens)
        else:
            new = resized(rs["start"], rs["handle"], dx, dy)
        if new != rs["rect"]:
            try:
                self.resizer.apply(rs["el"], rs["rect"], new)
            except Exception:
                pass
            rs["rect"] = new
        self.post("move", x, y)
        self._posted = (x, y)
        vis = self._vis(new)
        try:
            self.ui.show(vis, rs["handle"], grip_point(vis, rs["handle"], x, y), True)
        except Exception:
            pass

    def _keep_on_screen(self, key, now: float) -> None:
        """After a drag with the mouse button (a title bar move): pull the window back if it went too far out."""
        for k, r in self._read_windows(now):
            if k != key:
                continue
            new = keep_visible(r, self._screens)
            if new != r:
                try:
                    el = self.resizer.find(k, r)
                    if el is not None:
                        self.resizer.apply(el, r, new)
                except Exception:
                    pass
                self._wins_at = -1e9
            return

    def _on_top_bar(self, x: float, y: float) -> bool:
        t = self._grip[3]
        return t[0] <= x < t[0] + t[2] and t[1] <= y < t[1] + t[3]

    def _title_point(self, grip: tuple):
        try:
            return self.resizer.title_point(grip[0], grip[1], grip[3])
        except Exception:
            return None

    def _window_under(self, x: float, y: float):
        """The window whose top bar the press is on (a drag from there moves it), or None: a press on content (or
        on nothing) moves no window, so the keep-on-screen check leaves it alone."""
        for k, r in self._wins:
            v = clip(r, self._gesture.area)
            if v is None or not (v[0] <= x < v[0] + v[2] and v[1] <= y < v[1] + v[3]):
                continue
            top = top_bar(r, v)
            return k if top is not None and top[0] <= x < top[0] + top[2] and top[1] <= y < top[1] + top[3] else None
        return None

    def _act(self, ev, now: float) -> None:
        kind, x, y = ev[0], float(ev[1]), float(ev[2])
        rs = self._resize
        if rs is not None:
            if kind == "drag":
                self._drag_window(rs, x, y)
            elif kind == "up":
                self._resize, self._grip = None, None
                self._wins_at = -1e9   # read the windows again: this one has a new size or place
                try:
                    self.ui.hide()
                except Exception:
                    pass
            return
        held = None
        if kind == "down" and self._grip is not None:
            if self._grip[2] == "move" and self._on_top_bar(x, y):
                held = self._grip[0]       # on the top bar itself: an ordinary press right there, like a mouse
                self._show_grip(None)
            elif self._grip[2] == "move":
                tp = self._title_point(self._grip)
                if tp is not None:   # a real title bar drag, so macOS can tile it at the screen's edge
                    held = self._grip[0]
                    self._gesture.snap(*tp)
                    x, y = self._gesture.pos
                    self._show_grip(None)
                elif self._start_resize(x, y, now):
                    return
            elif self._start_resize(x, y, now):
                return
        if self._swallow:          # the rest of a swallowed press: nothing goes out
            if kind == "up":
                self._swallow = False
            if kind != "move":
                return
        if kind == "down":
            t, ox, oy = self._opened
            if now - t < max(_double_click_s(), HAND_DOUBLE_S) and math.hypot(x - ox, y - oy) < HAND_DOUBLE_PX:
                # a second quick close on a file just opened: the user double clicked by habit, and the double
                # click already went out. Another one would land on whatever is there now (inside the folder).
                self._swallow, self._opened = True, (0.0, 0.0, 0.0)
                return
        if kind == "down":
            self._keep_due = None   # pressed again: whatever comes next decides
            t, lx, ly = self._last_down
            self._clicks = self._clicks + 1 if (now - t < max(_double_click_s(), HAND_DOUBLE_S) and
                                                math.hypot(x - lx, y - ly) < HAND_DOUBLE_PX) else 1
            try:   # looked at before the press changes anything (a selected row, a moved icon)
                self._open_here = self._clicks == 1 and bool(self.opener(x, y))
            except Exception:
                self._open_here = False
            self._last_down = (now, x, y)
            self.post("move", x, y)
            self.post("down", x, y, self._clicks)
            self._down = (x, y)
            self._press_win, self._dragged = held or self._window_under(x, y), False
            self.clicks += 1
        elif kind == "up":
            if self._down is not None:
                self._down = None
                self.post("up", x, y, self._clicks or 1)
                if (self._open_here and not self._dragged and len(ev) < 4
                        and now - self._last_down[0] <= OPEN_MAX_HOLD_S):   # a file: the double click that opens it
                    self.post("down", x, y, 2)
                    self.post("up", x, y, 2)
                    self._last_down = (0.0, 0.0, 0.0)       # a next press starts a new click, not a triple
                    self._opened = (now, x, y)
                self._open_here = False
                if self._dragged and self._press_win is not None:
                    if at_edge(x, y, self._gesture.area):   # macOS may be tiling it: look once that's done
                        self._keep_due = (self._press_win, now + TILE_WAIT_S)
                    else:
                        self._keep_on_screen(self._press_win, now)
                self._press_win, self._dragged = None, False
        elif kind == "drag":
            if self._down is None:   # never drag without a press (the button was let go elsewhere)
                return
            self._down = (x, y)
            self._dragged = True
            self.post("drag", x, y, self._clicks or 1)
        else:
            self.post("move", x, y)
        self._posted = (x, y)

    def _joints(self, buf) -> dict | None:
        import CoreMedia as CM
        import Vision as V

        pix = CM.CMSampleBufferGetImageBuffer(buf)
        if pix is None:
            return None
        req = V.VNDetectHumanHandPoseRequest.alloc().init()
        req.setMaximumHandCount_(1)
        handler = V.VNImageRequestHandler.alloc().initWithCVPixelBuffer_options_(pix, None)  # {} raises
        ok, _ = handler.performRequests_error_([req], None)
        res = req.results() if ok else None
        if not res:
            return None
        obs = res[0]
        pts = {}
        for key, jn in _JOINTS.items():
            try:
                p, _ = obs.recognizedPointForJointName_error_(getattr(V, jn), None)
            except Exception:  # a joint Vision didn't find
                continue
            if p is not None and p.confidence() > 0.3:
                loc = p.location()
                pts[key] = (float(loc.x), float(loc.y))
        return pts


def _release_all() -> None:
    m = _mode[0]
    if m is not None:
        m.release()


_exit_guarded: list[bool] = []


def _guard_exit() -> None:
    """Let go of the button when Orbit exits: normally (atexit) or by SIGTERM/SIGHUP."""
    if _exit_guarded:
        return
    _exit_guarded.append(True)
    atexit.register(_release_all)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old = signal.getsignal(sig)

            def handler(signum, frame, old=old):
                _release_all()
                if callable(old):
                    old(signum, frame)
                elif old != signal.SIG_IGN:
                    signal.signal(signum, signal.SIG_DFL)
                    os.kill(os.getpid(), signum)

            signal.signal(sig, handler)
        except (ValueError, OSError):  # not the main thread: atexit still covers a normal exit
            pass


_mode: list[HandMode | None] = [None]


def toggle(on: bool | None, on_note=None) -> str:
    """Turn hand mode on or off (None: say which it is)."""
    if _mode[0] is None:
        _mode[0] = HandMode(on_note)
    m = _mode[0]
    if on_note is not None:
        m.on_note = on_note
    if on is None:
        return "Hand mode is on." if m.on else "Hand mode is off."
    return m.start() if on else m.stop()
