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


class FakeMode(hands.HandMode):
    def __init__(self):
        self.posted = []
        super().__init__(post=lambda kind, x, y, clicks=1: self.posted.append((kind, round(x), round(y), clicks)))
        self.session = object()     # "on" without a camera
        self._gesture = hands.Gesture((0, 0, 1000, 1000), pos=(500.0, 500.0))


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
