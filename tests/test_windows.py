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
