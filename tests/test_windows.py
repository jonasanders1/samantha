"""Tidying the screen: layout math (no overlap, inside the screen, even gaps), spoken places, picking windows,
tab sorting order."""
import itertools

import pytest

from samantha import tabs, windows
from samantha.windows import Win, fraction_rect, layout_rects, overlaps, pick, place_fraction

AREA = (0, 33, 1470, 923)


def inside(r, area=AREA):
    return r[0] >= area[0] and r[1] >= area[1] and r[0] + r[2] <= area[0] + area[2] + 0.01 \
        and r[1] + r[3] <= area[1] + area[3] + 0.01


@pytest.mark.parametrize("layout", ["auto", "columns", "rows", "grid", "main"])
@pytest.mark.parametrize("n", range(1, 10))
def test_tiles_never_overlap_and_stay_on_screen(layout, n):
    rs = layout_rects(layout, n, AREA)
    assert len(rs) == n
    assert all(inside(r) for r in rs)
    if layout != "auto" or n > 1:
        assert not any(overlaps(a, b) for a, b in itertools.combinations(rs, 2))


def test_side_by_side_halves_with_even_gaps():
    a, b = layout_rects("side by side", 2, AREA, gap=10)
    assert a == (10, 43, 720, 903) and b == (740, 43, 720, 903)


def test_main_layout_and_auto_choices():
    m, s1, s2 = layout_rects("main", 3, AREA, gap=10, ratio=0.6)
    assert m[2] > s1[2] and s1[0] == s2[0] and s1[1] < s2[1]
    assert layout_rects("auto", 1, AREA) == layout_rects("full", 1, AREA)
    assert layout_rects("auto", 3, AREA) == layout_rects("main", 3, AREA)
    four = layout_rects("auto", 4, AREA)
    assert len({r[1] for r in four}) == 2  # 2x2
    five = layout_rects("grid", 5, AREA)
    assert all(r[0] + r[2] > 1400 for r in five if r[0] + r[2] == max(x[0] + x[2] for x in five))


def test_unknown_layout():
    with pytest.raises(ValueError):
        layout_rects("spiral", 2, AREA)


@pytest.mark.parametrize("spoken,frac", [
    ("left half", (0, 0, 0.5, 1)), ("right half", (0.5, 0, 0.5, 1)), ("left", (0, 0, 0.5, 1)),
    ("right third", (2 / 3, 0, 1 / 3, 1)), ("left two thirds", (0, 0, 2 / 3, 1)),
    ("middle third", (1 / 3, 0, 1 / 3, 1)), ("top half", (0, 0, 1, 0.5)), ("bottom half", (0, 0.5, 1, 0.5)),
    ("top left", (0, 0, 0.5, 0.5)), ("bottom right corner", (0.5, 0.5, 0.5, 0.5)), ("full", (0, 0, 1, 1)),
    ("maximize", (0, 0, 1, 1)), ([0.1, 0.1, 0.5, 0.5], (0.1, 0.1, 0.5, 0.5)),
    ("the left side of the screen", (0, 0, 0.5, 1)),
])
def test_spoken_places(spoken, frac):
    assert place_fraction(spoken) == pytest.approx(frac)


def test_two_halves_leave_one_gap():
    left = fraction_rect(place_fraction("left half"), AREA, 10)
    right = fraction_rect(place_fraction("right half"), AREA, 10)
    assert not overlaps(left, right)
    assert right[0] - (left[0] + left[2]) == pytest.approx(10)
    assert left[0] == 10 and right[0] + right[2] == pytest.approx(1460)


def test_unknown_place():
    with pytest.raises(ValueError):
        place_fraction("on the ceiling")


def W(n, app, title=""):
    return Win(n, app, n, title, None, 0, 0, 500, 400)


def test_pick_by_app_title_number_and_repeats():
    ws = [W(1, "Google Chrome", "Gmail"), W(2, "Slack", "general"), W(3, "Google Chrome", "GitHub"),
          W(4, "Code", "samantha")]
    got, missing = pick(ws, ["chrome", "Slack"])
    assert [w.n for w in got] == [1, 2] and not missing
    got, _ = pick(ws, ["Chrome", "chrome"])
    assert [w.n for w in got] == [1, 3]
    got, _ = pick(ws, ["github", "4"])
    assert [w.n for w in got] == [3, 4]
    got, _ = pick(ws, ["all chrome", "vs code"])
    assert [w.n for w in got] == [1, 3, 4]
    got, missing = pick(ws, ["Spotify"])
    assert not got and missing == ["Spotify"]


def test_screens_by_words():
    s = [windows.Screen(1, "Built-in Retina Display", 0, 33, 1470, 923, True),
         windows.Screen(2, "LG HDR 4K", 1470, 0, 2560, 1415)]
    assert windows.find_screen("other", s, s[0]).n == 2
    assert windows.find_screen("external", s, s[0]).n == 2
    assert windows.find_screen("laptop", s, s[1]).n == 1
    assert windows.find_screen("", s, s[1]).n == 2
    assert windows.screen_of((1600, 100, 800, 600), s).n == 2


def T(i, title, url):
    return tabs.Tab(1, i, 100 + i, title, url)


def test_tab_sort_keeps_sites_together_in_first_seen_order():
    ts = [T(1, "Inbox", "https://mail.google.com/a"), T(2, "PR 1", "https://github.com/x/1"),
          T(3, "Docs", "https://docs.python.org"), T(4, "PR 2", "https://www.github.com/x/2"),
          T(5, "Sent", "https://mail.google.com/b")]
    assert tabs.sorted_ids(ts, "site") == [101, 105, 102, 104, 103]
    assert tabs.sorted_ids(ts, "title") == [103, 101, 102, 104, 105]
    assert tabs.find_tab(ts, "github").index == 2
    assert tabs.find_tab(ts, "3").title == "Docs"
    with pytest.raises(ValueError):
        tabs.find_tab(ts, "spotify")


def test_layout_tools_are_auto_allowed():
    from samantha.agent_core import Gate

    g = Gate(confirm=lambda q: False)
    for name in ("ui_windows", "ui_arrange", "ui_place", "ui_restore", "ui_tabs"):
        assert g.auto(f"mcp__samantha__{name}", {"layout": "columns"})


# -- hand mode: the gesture logic (no camera) -------------------------------------------------------------------
from samantha import hands  # noqa: E402


def hand(cx, cy, open_=True, size=0.1):
    """Joints of a right hand at (cx, cy) in Vision's picture coordinates: fingers up, open or a fist."""
    pts = {"Wrist": (cx, cy - size)}
    for i, f in enumerate(hands.FINGERS):
        x = cx + (i - 1.5) * size * 0.3
        pts[f"{f}MCP"] = (x, cy)
        pts[f"{f}Tip"] = (x, cy + size * 0.9) if open_ else (x, cy - size * 0.05)
    return pts


def test_openness_tells_a_fist_from_an_open_hand():
    assert hands.openness(hand(0.5, 0.5, True)) > hands.OPEN_ABOVE
    assert hands.openness(hand(0.5, 0.5, False)) < hands.CLOSED_BELOW
    assert hands.openness({"Wrist": (0, 0)}) is None


class Feeder:
    """Feeds a Gesture at 30 frames a second and keeps every event."""

    def __init__(self, g=None):
        self.g = g or hands.Gesture((0, 0, 1000, 1000), pos=(500.0, 500.0))
        self.t = 0.0
        self.events = []

    def __call__(self, pts, n=1):
        for _ in range(n):
            self.t += 1 / 30
            self.events.extend(self.g.feed(pts, self.t))
        return self

    def kinds(self):
        return [e[0] for e in self.events]


def test_a_still_hand_with_camera_jitter_keeps_the_pointer_still():
    import random

    rnd = random.Random(1)
    f = Feeder()
    for _ in range(90):
        f(hand(0.5 + rnd.uniform(-0.003, 0.003), 0.5 + rnd.uniform(-0.003, 0.003), True))
    assert f.g.pos == (500.0, 500.0) and "down" not in f.kinds()


def test_jitter_on_the_edge_of_closed_never_presses():
    """A half-closed hand whose openness flickers around the thresholds doesn't press or click."""
    f = Feeder()
    open_, closed = hand(0.5, 0.5, True), hand(0.5, 0.5, False)
    for i in range(60):
        f(closed if i % 3 == 0 else open_)   # one closed frame now and then: noise
    assert "down" not in f.kinds()


def test_open_hand_only_moves_the_pointer_mirrored_and_with_acceleration():
    slow, fast = Feeder(), Feeder()
    slow(hand(0.5, 0.5, True), 5)
    fast(hand(0.5, 0.5, True), 5)
    for i in range(30):   # the same 0.15 picture widths, slowly and quickly
        slow(hand(0.5 - i * 0.005, 0.5, True))
    for i in range(6):
        fast(hand(0.5 - i * 0.025, 0.5, True))
    slow(hand(0.355, 0.5, True), 15)
    fast(hand(0.375, 0.5, True), 15)
    assert set(slow.kinds()) == {"move"} and set(fast.kinds()) == {"move"}
    assert slow.g.pos[0] > 520                        # the hand went to the picture's left = the user's right
    assert fast.g.pos[0] - 500 > 1.5 * (slow.g.pos[0] - 500)   # faster moves go further
    assert slow.g.pos[0] - 500 < 150                  # slow moves are precise, not the whole screen


def test_quick_close_and_open_is_a_click_in_place():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    start = f.g.pos
    # the hand drifts a little while it closes and opens: the click still lands where the pointer was
    for i in range(6):
        f(hand(0.5 + i * 0.002, 0.5 + i * 0.002, False))
    for i in range(6):
        f(hand(0.512, 0.512, True))
    downs = [e for e in f.events if e[0] == "down"]
    ups = [e for e in f.events if e[0] == "up"]
    assert len(downs) == 1 and len(ups) == 1
    assert downs[0][1:] == start and ups[0][1:] == start
    assert "drag" not in f.kinds()
    assert f.kinds().index("down") < f.kinds().index("up")


def test_close_move_open_is_press_drag_release():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    f(hand(0.5, 0.5, False), 8)
    assert f.kinds().count("down") == 1 and "up" not in f.kinds()
    for i in range(20):
        f(hand(0.5 - i * 0.01, 0.5, False))
    assert "drag" in f.kinds() and "move" not in f.kinds()[f.kinds().index("down"):]
    x_dragged = f.g.pos[0]
    assert x_dragged > 540
    f(hand(0.31, 0.5, True), 6)
    assert f.kinds().count("up") == 1
    up = [e for e in f.events if e[0] == "up"][0]
    assert up[1] == x_dragged           # let go where the drag ended, not where the opening moved it


def test_right_after_letting_go_nothing_is_dragged():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    f(hand(0.5, 0.5, False), 8)
    f(hand(0.5, 0.5, True), 8)
    for i in range(15):
        f(hand(0.5 - i * 0.01, 0.5, True))
    after = f.kinds()[f.kinds().index("up") + 1:]
    assert after and set(after) == {"move"}
    assert not f.g.pressed


def test_losing_the_hand_while_pressed_lets_go():
    f = Feeder()
    f(hand(0.5, 0.5, True), 5)
    f(hand(0.5, 0.5, False), 6)
    assert f.g.pressed
    f(None, 3)
    assert "up" not in f.kinds()    # a frame or two without a hand is normal
    f(None, 20)
    assert f.kinds().count("up") == 1 and not f.g.pressed


def test_a_hand_coming_back_does_not_jump_the_pointer():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    pos = f.g.pos
    f(None, 30)
    f(hand(0.2, 0.7, True), 10)     # back somewhere else in the picture, like lifting a mouse
    assert f.g.pos == pos


def test_a_slow_small_hand_move_is_a_small_pointer_move():
    """Moving the hand 2% of the picture slowly moves the pointer a few dozen points, not across the screen."""
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    for i in range(20):
        f(hand(0.5 - i * 0.001, 0.5, True))
    f(hand(0.481, 0.5, True), 10)
    assert 0 < f.g.pos[0] - 500 < 40


# -- hand mode: grabbing window corners and edges to resize ------------------------------------------------------
WIN = (200.0, 200.0, 400.0, 300.0)      # x, y, w, h: right edge at 600, bottom at 500


@pytest.mark.parametrize("x, y, handle", [
    (600, 500, "br"), (640, 540, "br"), (580, 480, "br"),     # on, well outside and inside the bottom right corner
    (200, 500, "bl"), (160, 520, "bl"), (600, 200, "tr"), (190, 190, "tl"),
    (615, 350, "r"), (400, 515, "b"), (185, 350, "l"), (400, 190, "t"),
    (400, 350, None),                                         # the middle of the window
    (220, 214, None),                                         # the red button: never a grip
    (680, 350, None), (400, 560, None),                       # too far away
])
def test_corners_and_edges_have_big_grab_zones(x, y, handle):
    assert hands.handle_at(x, y, WIN) == handle


def test_a_shown_grip_holds_on_a_little_further_out():
    assert hands.handle_at(670, 570, WIN) is None
    assert hands.handle_at(670, 570, WIN, extra=hands.STICKY) == "br"


def test_a_front_window_hides_the_corners_behind_it():
    back = ("back", (100.0, 100.0, 300.0, 300.0))      # bottom right corner at (400, 400)
    front = ("front", (300.0, 300.0, 500.0, 400.0))    # covers that corner
    assert hands.grip_at(400, 400, [front, back]) is None
    assert hands.grip_at(400, 400, [back]) == ("back", back[1], "br", back[1])
    assert hands.grip_at(290, 290, [front, back])[0] == "front"   # just outside front's top left corner


def test_resizing_keeps_the_opposite_side_and_a_minimum_size():
    assert hands.resized(WIN, "br", 50, 30) == (200, 200, 450, 330)
    assert hands.resized(WIN, "tl", -20, -10) == (180, 190, 420, 310)
    assert hands.resized(WIN, "r", 10, 99) == (200, 200, 410, 300)      # an edge only changes one side
    x, y, w, h = hands.resized(WIN, "tl", 1000, 1000)
    assert (w, h) == (hands.MIN_W, hands.MIN_H) and x + w == 600 and y + h == 500


def test_the_pointer_slows_down_on_a_grip():
    plain, near = Feeder(), Feeder(hands.Gesture((0, 0, 1000, 1000), pos=(500.0, 500.0), near=lambda x, y: True))
    for f in (plain, near):
        f(hand(0.5, 0.5, True), 10)
        for i in range(20):
            f(hand(0.5 - i * 0.004, 0.5, True))
        f(hand(0.424, 0.5, True), 10)
    assert 0 < near.g.pos[0] - 500 < 0.7 * (plain.g.pos[0] - 500)


class FakeResizer:
    def __init__(self):
        self.applied = []
        self.tp = None              # where a title bar drag would start (None: none found)

    def title_point(self, key, rect, vis):
        return self.tp

    def find(self, key, rect):
        return f"el:{key}"

    def apply(self, el, old, new):
        self.applied.append((el, tuple(round(v) for v in new)))


class FakeUI:
    def __init__(self):
        self.calls = []

    def show(self, rect, handle, point, active):
        self.calls.append(("show", handle, active))

    def hide(self):
        self.calls.append(("hide",))


class FakeMode(hands.HandMode):
    def __init__(self, wins=()):
        self.posted = []
        self.wins = list(wins)
        super().__init__(post=lambda kind, x, y, clicks=1: self.posted.append((kind, round(x), round(y), clicks)),
                         wins=lambda: list(self.wins), resizer=FakeResizer(), ui=FakeUI(),
                         screens=lambda: [(0.0, 0.0, 1000.0, 1000.0)], opener=lambda x, y: self.opens)
        self.opens = False           # is a file (opened by a double click) under the pointer?
        self.session = object()     # "on" without a camera
        self._gesture = hands.Gesture((0, 0, 1000, 1000), pos=(500.0, 500.0), near=self._near)

    def frames(self, pts, n, t=[0.0]):
        for _ in range(n):
            t[0] += 1 / 30
            self.handle(pts, t[0], pointer=lambda: None)


def test_closing_the_hand_on_a_lit_corner_resizes_that_window():
    # the pointer (500, 500) is 20 points off the window's bottom right corner (480, 480)
    m = FakeMode(wins=[("w1", (100.0, 100.0, 380.0, 380.0))])
    m.frames(hand(0.5, 0.5, True), 6)
    assert m._grip and m._grip[2] == "br" and ("show", "br", False) in m.ui.calls
    m.frames(hand(0.5, 0.5, False), 8)
    assert m._resize is not None and "down" not in [p[0] for p in m.posted]   # no mouse press: a resize
    assert m._gesture.pos == (480.0, 480.0)                                    # the pointer sits on the corner
    for i in range(20):
        m.frames(hand(0.5 - i * 0.01, 0.5 + i * 0.005, False), 1)          # right and up on the screen
    assert m.resizer.applied
    el, (x, y, w, h) = m.resizer.applied[-1]
    assert el == "el:w1" and (x, y) == (100, 100) and w > 400 and h < 380   # wider, shorter, top left in place
    m.frames(hand(0.31, 0.595, True), 6)
    assert m._resize is None and ("hide",) in m.ui.calls
    n = len(m.resizer.applied)
    m.frames(hand(0.2, 0.6, True), 10)
    assert len(m.resizer.applied) == n                                         # opening the hand stopped it


def test_losing_the_hand_or_turning_off_ends_a_resize():
    m = FakeMode(wins=[("w1", (100.0, 100.0, 380.0, 380.0))])
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    assert m._resize is not None
    m.frames(None, 30)
    assert m._resize is None and not m._gesture.pressed
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    assert m._resize is not None
    m.stop()
    assert m._resize is None and m.ui.calls[-1] == ("hide",)


def test_away_from_corners_a_close_is_still_a_mouse_press():
    m = FakeMode(wins=[("w1", (0.0, 0.0, 1000.0, 1000.0))])    # the pointer is in the middle of the window
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    assert m._grip is None and m._resize is None and "down" in [p[0] for p in m.posted]


def test_hand_mode_posts_real_mouse_events_and_counts_double_clicks():
    m = FakeMode()
    t = [0.0]
    def frames(pts, n):
        for _ in range(n):
            t[0] += 1 / 30
            m.handle(pts, t[0], pointer=lambda: None)
    frames(hand(0.5, 0.5, True), 5)
    for _ in range(2):
        frames(hand(0.5, 0.5, False), 5)
        frames(hand(0.5, 0.5, True), 4)
    kinds = [p[0] for p in m.posted]
    assert kinds == ["move", "down", "up", "move", "down", "up"]
    assert [p[3] for p in m.posted if p[0] == "down"] == [1, 2]


def test_turning_hand_mode_off_lets_go_of_the_button():
    m = FakeMode()
    t = [0.0]
    for i in range(12):
        t[0] += 1 / 30
        m.handle(hand(0.5, 0.5, i < 5), t[0], pointer=lambda: None)
    assert m.posted[-1][0] == "down"
    m.stop()
    assert m.posted[-1][0] == "up" and m._down is None
    m.release()                     # twice is harmless
    assert [p[0] for p in m.posted].count("up") == 1


def test_the_users_own_mouse_moves_are_followed():
    m = FakeMode()
    t = [0.0]
    for i in range(10):
        t[0] += 1 / 30
        m.handle(hand(0.5 - i * 0.01, 0.5, True), t[0], pointer=lambda: (100.0, 100.0))
    # the real pointer was at (100, 100), so the hand carried on from there
    assert m.posted and m.posted[-1][1] < 300 and m.posted[-1][2] < 300


# -- hand mode: windows mostly off the screen, and the screen's edges -------------------------------------------
SCREEN = (0.0, 0.0, 1000.0, 1000.0)


def test_a_window_mostly_off_screen_is_grabbed_by_what_shows_of_its_top_bar():
    right = ("w", (900.0, 100.0, 600.0, 400.0))     # only 100 points of it show at the right edge
    assert hands.grip_at(950, 120, [right], area=SCREEN)[2:] == ("move", (900.0, 100.0, 100.0, 52.0))
    assert hands.grip_at(870, 120, [right], area=SCREEN)[2] == "move"      # a little next to it is fine too
    assert hands.grip_at(950, 70, [right], area=SCREEN)[2] == "move"       # ... and a little above it
    assert hands.grip_at(840, 120, [right], area=SCREEN) is None
    assert hands.grip_at(950, 300, [right], area=SCREEN) is None           # its content: an ordinary press
    assert hands.grip_at(870, 300, [right], area=SCREEN) is None           # next to the content: nothing either
    below = ("w", (100.0, 960.0, 500.0, 400.0))     # only its title bar shows at the bottom
    assert hands.grip_at(300, 999, [below], area=SCREEN)[2] == "move"
    above = ("w", (900.0, -300.0, 600.0, 400.0))    # its top is off the screen: nothing moves it from here
    assert hands.grip_at(950, 50, [above], area=SCREEN) is None
    gone = ("w", (1200.0, 100.0, 600.0, 400.0))     # nothing of it on this screen
    assert hands.grip_at(999, 300, [gone], area=SCREEN) is None


def test_a_window_partly_off_screen_has_its_grips_on_the_visible_part():
    w = ("w", (700.0, 100.0, 600.0, 400.0))         # the right 300 points are off the screen
    assert hands.grip_at(999, 300, [w], area=SCREEN)[2] == "r"             # the screen's edge holds its right side
    assert hands.grip_at(972, 300, [w], area=SCREEN)[2] == "r"             # with a wider zone there
    assert hands.grip_at(990, 490, [w], area=SCREEN)[2] == "br"
    key, rect, handle, vis = hands.grip_at(990, 490, [w], area=SCREEN)
    assert hands.grip_point(vis, handle, 990, 490) == (1000.0, 500.0)      # the corner as seen on screen
    assert hands.resized(rect, "r", -50, 0) == (700, 100, 550, 400)        # but the real side moves
    assert hands.grip_at(960, 300, [w], area=SCREEN) is None               # inside: an ordinary click


@pytest.mark.parametrize("r, expect", [
    ((100.0, 100.0, 600.0, 400.0), (100.0, 100.0, 600.0, 400.0)),           # fully on screen: unchanged
    ((900.0, 100.0, 600.0, 400.0), (800.0, 100.0, 600.0, 400.0)),           # 100 points showing: back to 200
    ((980.0, 100.0, 600.0, 400.0), (800.0, 100.0, 600.0, 400.0)),
    ((-590.0, 100.0, 600.0, 400.0), (-400.0, 100.0, 600.0, 400.0)),
    ((100.0, 990.0, 600.0, 400.0), (100.0, 880.0, 600.0, 400.0)),           # title bar kept 120 points up
    ((100.0, -50.0, 600.0, 400.0), (100.0, 0.0, 600.0, 400.0)),             # title bar never above the screen
    ((3000.0, 3000.0, 600.0, 400.0), (800.0, 880.0, 600.0, 400.0)),         # far away: to the nearest screen
])
def test_keep_visible_leaves_enough_of_a_window_on_screen(r, expect):
    assert hands.keep_visible(r, [SCREEN]) == expect


def test_keep_visible_counts_every_screen():
    second = (1000.0, 0.0, 1200.0, 900.0)
    r = (1100.0, 100.0, 600.0, 400.0)
    assert hands.keep_visible(r, [SCREEN, second]) == r


def test_the_hand_near_the_pictures_edge_takes_the_pointer_to_the_screens_edge():
    right, top = Feeder(), Feeder()
    right(hand(0.03, 0.5, True), 90)      # the picture's left = the user's right
    top(hand(0.5, 0.96, True), 90)
    assert right.g.pos[0] == 999 and abs(right.g.pos[1] - 500) < 1
    assert top.g.pos[1] == 0 and abs(top.g.pos[0] - 500) < 1
    still = Feeder()
    still(hand(0.3, 0.3, True), 90)       # away from the picture's edge nothing drifts
    assert still.g.pos == (500.0, 500.0)


def test_closing_on_a_sliver_pulls_the_window_back_and_never_pushes_it_out_of_reach():
    m = FakeMode(wins=[("w1", (900.0, 100.0, 600.0, 400.0))])
    m._gesture.pos = (880.0, 120.0)       # next to its top bar, and no spot there drags: Accessibility moves it
    m.frames(hand(0.5, 0.5, True), 6)
    assert m._grip and m._grip[2] == "move" and ("show", "move", False) in m.ui.calls
    m.frames(hand(0.5, 0.5, False), 8)
    assert m._resize is not None and "down" not in [p[0] for p in m.posted]
    for i in range(20):                   # pull it left, onto the screen
        m.frames(hand(0.5 + i * 0.01, 0.5, False), 1)
    _, (x, y, w, h) = m.resizer.applied[-1]
    assert x < 850 and (y, w, h) == (100, 600, 400)
    for i in range(40):                   # then shove it far right again
        m.frames(hand(0.69 - i * 0.012, 0.5, False), 1)
    _, (x, y, w, h) = m.resizer.applied[-1]
    assert x == 800                       # stopped with 200 points still showing
    m.frames(hand(0.2, 0.5, True), 6)
    assert m._resize is None


def test_a_title_bar_drag_that_ends_far_out_is_pulled_back():
    m = FakeMode(wins=[("w1", (300.0, 100.0, 600.0, 400.0))])
    m._gesture.pos = (500.0, 150.0)       # on the title bar, away from corners and edges
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    assert "down" in [p[0] for p in m.posted]
    for i in range(20):
        m.frames(hand(0.5 - i * 0.01, 0.5, False), 1)
    assert "drag" in [p[0] for p in m.posted]
    m.wins = [("w1", (950.0, 100.0, 600.0, 400.0))]   # where the app ended up after the drag
    m.frames(hand(0.31, 0.5, True), 6)
    assert m.resizer.applied[-1] == ("el:w1", (800, 100, 600, 400))


# -- hand mode: macOS's own edge tiling (needs a real title bar drag) --------------------------------------------
def test_title_bar_spots_skip_the_window_buttons_and_stay_on_screen():
    r = (900.0, 100.0, 600.0, 400.0)
    spots = hands.title_candidates(r, (900.0, 100.0, 100.0, 400.0))      # only 100 points showing
    assert spots and all(976 <= x <= 994 and y in (106, 112) for x, y in spots)  # past the buttons
    assert spots[0][1] == 106                                              # high in the title bar first
    full = hands.title_candidates((100.0, 100.0, 600.0, 400.0), (100.0, 100.0, 600.0, 400.0))
    assert full[0] == ((176 + 694) / 2, 106) and all(176 <= x <= 694 for x, _ in full) and len(full) > 20
    assert hands.title_candidates((100.0, -300.0, 600.0, 400.0), (100.0, 0.0, 600.0, 100.0)) == []


def test_at_the_screens_edge():
    assert hands.at_edge(0, 500, SCREEN) and hands.at_edge(999, 500, SCREEN) and hands.at_edge(500, 0, SCREEN)
    assert hands.at_edge(998, 998, SCREEN) and not hands.at_edge(500, 500, SCREEN)
    assert not hands.at_edge(990, 500, SCREEN)


def test_grabbing_a_sliver_with_a_title_bar_is_a_real_title_bar_drag():
    m = FakeMode(wins=[("w1", (900.0, 100.0, 600.0, 400.0))])
    m.resizer.tp = (992.0, 112.0)
    m._gesture.pos = (880.0, 120.0)       # just next to its top bar: jumps to a spot there that drags
    m.frames(hand(0.5, 0.5, True), 6)
    assert m._grip[2] == "move"
    m.frames(hand(0.5, 0.5, False), 8)
    assert ("move", 992, 112, 1) in m.posted and ("down", 992, 112, 1) in m.posted
    assert m._resize is None and m._press_win == "w1"
    for i in range(20):
        m.frames(hand(0.5 + i * 0.01, 0.5, False), 1)
    assert "drag" in [p[0] for p in m.posted] and not m.resizer.applied   # mouse events, not Accessibility


def drag_to_right_edge(m):
    """Grab the title bar, push the hand to the picture's edge until the pointer is on the screen's right edge,
    hold it there a moment, then open the hand."""
    m._gesture.pos = (500.0, 150.0)
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    for i in range(10):
        m.frames(hand(0.5 - i * 0.045, 0.5, False), 1)
    m.frames(hand(0.04, 0.5, False), 60)          # held at the edge: the pointer stays pinned there
    assert m._gesture.pos[0] == 999 and m.posted[-1][:2] == ("drag", 999)
    m.frames(hand(0.04, 0.5, True), 6)
    assert [p[0] for p in m.posted][-1] == "up" and m.posted[-1][1] == 999   # let go on the edge itself


def test_letting_go_at_the_edge_leaves_the_window_to_macos_tiling():
    m = FakeMode(wins=[("w1", (300.0, 100.0, 600.0, 400.0))])
    drag_to_right_edge(m)
    m.wins = [("w1", (500.0, 0.0, 500.0, 1000.0))]   # macOS tiled it to the right half
    assert m._keep_due is not None and not m.resizer.applied
    m.frames(hand(0.3, 0.5, True), 45)
    assert m._keep_due is None and not m.resizer.applied


def test_at_the_edge_without_tiling_the_window_is_still_kept_on_screen_afterwards():
    m = FakeMode(wins=[("w1", (300.0, 100.0, 600.0, 400.0))])
    drag_to_right_edge(m)
    m.wins = [("w1", (990.0, 100.0, 600.0, 400.0))]  # tiling off: the window hangs out past the edge
    m.frames(hand(0.3, 0.5, True), 10)
    assert not m.resizer.applied                     # not yet: tiling gets its time first
    m.frames(hand(0.3, 0.5, True), 30)
    assert m.resizer.applied[-1] == ("el:w1", (800, 100, 600, 400))


# -- hand mode: like a mouse, only the top bar moves a window -----------------------------------------------------
def test_closing_on_a_slivers_content_is_an_ordinary_press_not_a_move():
    m = FakeMode(wins=[("w1", (900.0, 100.0, 600.0, 400.0))])
    m.resizer.tp = (992.0, 106.0)
    m._gesture.pos = (950.0, 300.0)
    m.frames(hand(0.5, 0.5, True), 6)
    assert m._grip is None and ("show", "move", False) not in m.ui.calls
    m.frames(hand(0.5, 0.5, False), 8)
    assert ("down", 950, 300, 1) in m.posted and m._resize is None     # pressed right there, not on the title bar
    for i in range(20):
        m.frames(hand(0.5 + i * 0.01, 0.5, False), 1)
    m.frames(hand(0.7, 0.5, True), 6)
    assert "drag" in [p[0] for p in m.posted] and not m.resizer.applied  # the app gets a drag; we move nothing


def test_closing_on_a_windows_content_never_moves_or_resizes_it():
    m = FakeMode(wins=[("w1", (100.0, 100.0, 800.0, 800.0))])
    m._gesture.pos = (500.0, 500.0)
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 8)
    for i in range(20):
        m.frames(hand(0.5 - i * 0.01, 0.5 + i * 0.005, False), 1)
    m.frames(hand(0.31, 0.6, True), 6)
    kinds = [p[0] for p in m.posted]
    assert kinds.count("down") == 1 and "drag" in kinds and kinds[-1] in ("up", "move")
    assert m._resize is None and not m.resizer.applied


def test_only_the_top_bar_and_the_border_grab_a_window():
    w = [("w", (100.0, 100.0, 800.0, 600.0))]
    assert hands.grip_at(500, 120, w, area=SCREEN) is None          # title bar: an ordinary press = a real drag
    assert hands.grip_at(500, 400, w, area=SCREEN) is None          # content: an ordinary press
    assert hands.grip_at(900, 700, w, area=SCREEN)[2] == "br"       # corners and edges resize
    assert hands.grip_at(905, 400, w, area=SCREEN)[2] == "r"


# -- hand mode: clicking like a mouse (tabs, their close buttons, links) ------------------------------------------
def test_a_quick_close_and_open_with_some_wobble_is_a_click_not_a_drag():
    import random

    rnd = random.Random(7)
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    start = f.g.pos
    for i in range(9):                # closing and holding ~0.3 s, the hand wobbling and drifting a bit
        f(hand(0.5 + i * 0.002 + rnd.uniform(-0.004, 0.004), 0.5 + rnd.uniform(-0.004, 0.004), False))
    for i in range(6):
        f(hand(0.52 + rnd.uniform(-0.004, 0.004), 0.5, True))
    assert f.kinds().count("down") == 1 and f.kinds().count("up") == 1 and "drag" not in f.kinds()
    assert [e[1:] for e in f.events if e[0] in ("down", "up")] == [start, start]


def test_a_small_move_right_after_closing_is_still_a_click():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    f(hand(0.5, 0.5, False), 6)       # pressed
    assert f.kinds().count("down") == 1
    for i in range(1, 4):             # then a quick flick (4.5% of the picture in 0.1 s) before it opens
        f(hand(0.5 - i * 0.015, 0.5, False))
    f(hand(0.455, 0.5, False))
    f(hand(0.455, 0.5, True), 6)
    assert "drag" not in f.kinds() and f.kinds().count("up") == 1
    assert [e[1:] for e in f.events if e[0] in ("down", "up")] == [(500.0, 500.0)] * 2


def test_holding_closed_and_moving_drags_like_reordering_a_tab():
    f = Feeder()
    f(hand(0.5, 0.5, True), 10)
    f(hand(0.5, 0.5, False), 18)      # pressed and held still for a moment
    for i in range(30):               # then moved slowly sideways
        f(hand(0.5 - i * 0.004, 0.5, False))
    kinds = f.kinds()
    assert kinds.count("down") == 1 and "drag" in kinds and "up" not in kinds
    assert f.g.pos[0] > 530 and abs(f.g.pos[1] - 500) < 5
    f(hand(0.38, 0.5, True), 6)
    assert f.kinds()[-1] == "up" and f.events[-1][1] == f.g.pos[0]


def test_the_top_edge_never_takes_a_press_meant_for_a_tab():
    w = (200.0, 200.0, 800.0, 600.0)
    assert hands.handle_at(400, 201, w) is None       # a tab right at the window's top
    assert hands.handle_at(400, 195, w) == "t"        # just above the window: resize
    assert hands.handle_at(212, 206, w) is None       # near the top left, where the window buttons are


def test_a_tab_on_a_slivers_top_bar_gets_the_click_where_the_pointer_is():
    m = FakeMode(wins=[("w1", (900.0, 100.0, 600.0, 400.0))])
    m.resizer.tp = (992.0, 106.0)     # a draggable spot elsewhere: not used, the press stays on the tab
    m._gesture.pos = (950.0, 115.0)
    m.frames(hand(0.5, 0.5, True), 6)
    assert m._grip and m._grip[2] == "move"
    m.frames(hand(0.5, 0.5, False), 8)
    m.frames(hand(0.5, 0.5, True), 6)
    presses = [p for p in m.posted if p[0] in ("down", "up")]
    assert presses == [("down", 950, 115, 1), ("up", 950, 115, 1)]
    assert m._resize is None and not m.resizer.applied


# -- hand mode: opening files like a mouse (a double click where one is needed) -----------------------------------
FINDER = "com.apple.finder"
LIST_ROW = [("AXTextField", None, ""), ("AXCell", None, ""), ("AXRow", "AXOutlineRow", ""),
            ("AXOutline", None, "ListView"), ("AXScrollArea", None, "_NS:188"), ("AXWindow", "AXStandardWindow", "")]
ICON = [("AXImage", None, ""), ("AXGroup", None, ""), ("AXList", "AXSectionList", ""),
        ("AXList", "AXCollectionList", "IconView"), ("AXScrollArea", None, "")]
COLUMN = [("AXTextField", None, ""), ("AXGroup", None, ""), ("AXList", None, ""), ("AXScrollArea", None, ""),
          ("AXBrowser", None, "ColumnView")]
SIDEBAR = [("AXStaticText", None, ""), ("AXCell", None, ""), ("AXRow", "AXOutlineRow", ""),
           ("AXOutline", None, "_NS:8"), ("AXScrollArea", None, "_NS:61")]
EMPTY_ICONS = [("AXList", "AXSectionList", ""), ("AXList", "AXCollectionList", "IconView")]
DESKTOP_ICON = [("AXImage", None, ""), ("AXGroup", "AXDesktop", ""), ("AXScrollArea", "AXDesktop", "")]
DESKTOP = [("AXGroup", "AXDesktop", ""), ("AXScrollArea", "AXDesktop", "")]


@pytest.mark.parametrize("bundle, chain, opens", [
    (FINDER, LIST_ROW, True), (FINDER, ICON, True), (FINDER, COLUMN, True), (FINDER, DESKTOP_ICON, True),
    (FINDER, SIDEBAR, False),           # the sidebar opens on a single click already
    (FINDER, EMPTY_ICONS, False),       # empty space in a folder
    (FINDER, DESKTOP, False),           # the empty desktop
    (FINDER, [("AXButton", None, "")], False),
    ("com.google.Chrome", LIST_ROW, False),   # other apps: a click stays a click
    (FINDER, [], False),
])
def test_what_opens_with_a_double_click(bundle, chain, opens):
    assert hands.opens_on_double(bundle, chain) is opens


def clicks_posted(m):
    return [(p[0], p[3]) for p in m.posted if p[0] in ("down", "up")]


def test_one_quick_close_and_open_on_a_file_opens_it_with_a_real_double_click():
    m = FakeMode()
    m.opens = True
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 6)
    m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m) == [("down", 1), ("up", 1), ("down", 2), ("up", 2)]
    assert len({(p[1], p[2]) for p in m.posted if p[0] in ("down", "up")}) == 1     # all on the file


def test_elsewhere_a_quick_close_and_open_is_one_single_click():
    m = FakeMode()
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 6)
    m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m) == [("down", 1), ("up", 1)]


def test_two_quick_closes_in_a_row_are_a_double_click_at_hand_speed():
    m = FakeMode()
    m.frames(hand(0.5, 0.5, True), 6)
    for _ in range(2):              # each close and open takes ~0.4 s: slower than a mouse, still a double click
        m.frames(hand(0.5, 0.5, False), 6)
        m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m) == [("down", 1), ("up", 1), ("down", 2), ("up", 2)]


def test_a_double_click_on_a_file_by_hand_is_not_sent_twice():
    """Two quick closes on a folder out of mouse habit: the first opens it, the second must not click (or open)
    whatever now sits under the pointer inside it."""
    m = FakeMode()
    m.opens = True
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 6)
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 6)
    m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m) == [("down", 1), ("up", 1), ("down", 2), ("up", 2)]
    m.frames(hand(0.5, 0.5, True), 40)    # later, a new close and open is a new click again
    m.frames(hand(0.5, 0.5, False), 6)
    m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m)[4:] == [("down", 1), ("up", 1), ("down", 2), ("up", 2)]


def test_dragging_a_file_never_opens_it():
    m = FakeMode()
    m.opens = True
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 18)
    for i in range(20):
        m.frames(hand(0.5 - i * 0.005, 0.5, False), 1)
    m.frames(hand(0.4, 0.5, True), 6)
    kinds = [p[0] for p in m.posted]
    assert "drag" in kinds and clicks_posted(m) == [("down", 1), ("up", 1)]


def test_a_long_press_or_a_lost_hand_on_a_file_does_not_open_it():
    m = FakeMode()
    m.opens = True
    m.frames(hand(0.5, 0.5, True), 6)
    m.frames(hand(0.5, 0.5, False), 45)   # held 1.5 s
    m.frames(hand(0.5, 0.5, True), 6)
    assert clicks_posted(m) == [("down", 1), ("up", 1)]
    m2 = FakeMode()
    m2.opens = True
    m2.frames(hand(0.5, 0.5, True), 6)
    m2.frames(hand(0.5, 0.5, False), 6)
    m2.frames(None, 20)                   # the hand left the picture while closed
    assert clicks_posted(m2) == [("down", 1), ("up", 1)]
