"""Live view: the spec, templates, anchors and mirroring, finger counting, smoothing and the camera's lifecycle
(no camera: synthetic joints and a fake camera and window)."""

import math

import pytest

from orbit import liveview as L


# -- synthetic hands --------------------------------------------------------------------------------------------------
def hand(cx=0.3, cy=0.5, up=("Index", "Middle", "Ring", "Little"), thumb=True, size=0.1, angle=0.0):
    """Joints of a hand in Vision's picture coordinates (y up): the fingers in `up` straight, the rest curled
    into the palm; the thumb out or folded over the palm. angle turns the whole hand (radians)."""
    s = size
    pts = {"Wrist": (0.0, -s)}
    for i, f in enumerate(("Index", "Middle", "Ring", "Little")):
        x = (i - 1.5) * 0.2 * s
        pts[f"{f}MCP"] = (x, 0.0)
        if f in up:
            pts[f"{f}PIP"], pts[f"{f}DIP"], pts[f"{f}Tip"] = (x, 0.35 * s), (x, 0.6 * s), (x, 0.85 * s)
        else:
            pts[f"{f}PIP"], pts[f"{f}DIP"], pts[f"{f}Tip"] = (x, 0.3 * s), (x, 0.2 * s), (x, 0.05 * s)
    pts["ThumbCMC"], pts["ThumbMP"], pts["ThumbIP"] = (-0.25 * s, -0.75 * s), (-0.4 * s, -0.5 * s), (-0.55 * s, -0.3 * s)
    pts["ThumbTip"] = (-0.95 * s, 0.1 * s) if thumb else (0.1 * s, -0.3 * s)
    c, si = math.cos(angle), math.sin(angle)
    return {k: (cx + x * c - y * si, cy + x * si + y * c) for k, (x, y) in pts.items()}


FINGERS4 = ("Index", "Middle", "Ring", "Little")


def face(cx=0.5, cy=0.6, w=0.25, h=0.3):
    return L.FaceObs((cx - w / 2, cy - h / 2, w, h))


# -- finger counting ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("up,thumb,n", [
    ((), False, 0), (("Index",), False, 1), (("Index", "Middle"), False, 2), (("Index", "Middle", "Ring"), False, 3),
    (FINGERS4, False, 4), (FINGERS4, True, 5), ((), True, 1), (("Index", "Little"), True, 3),
])
def test_count_fingers(up, thumb, n):
    assert L.count_fingers(hand(up=up, thumb=thumb)) == n


@pytest.mark.parametrize("angle", [0.0, 0.5, -0.7, math.pi / 2, math.pi])
@pytest.mark.parametrize("size", [0.05, 0.2])
def test_count_fingers_any_size_or_turn(angle, size):
    assert L.count_fingers(hand(up=("Index", "Middle"), thumb=False, size=size, angle=angle)) == 2
    assert L.count_fingers(hand(up=FINGERS4, thumb=True, size=size, angle=angle)) == 5
    assert L.count_fingers(hand(up=(), thumb=False, size=size, angle=angle)) == 0


def test_count_fingers_needs_enough_joints():
    pts = hand()
    assert L.count_fingers({k: v for k, v in pts.items() if k != "Wrist"}) is None
    assert L.count_fingers({k: v for k, v in pts.items() if not k.endswith("PIP")}) is None
    no_thumb = {k: v for k, v in hand(thumb=True).items() if not k.startswith("Thumb")}
    assert L.count_fingers(no_thumb) == 4   # a thumb Vision didn't find doesn't count


def test_thumb_tucked_beside_a_fist_is_not_up():
    pts = hand(up=(), thumb=False)
    pts["ThumbTip"] = (0.3 - 0.02, 0.5 + 0.015)   # by the index knuckle
    assert L.count_fingers(pts) == 0


# -- smoothing -----------------------------------------------------------------------------------------------------------
def test_smoother_ignores_flicker_and_follows_a_real_change():
    s = L.CountSmoother()
    for _ in range(6):
        s(3)
    assert s.shown == 3
    for raw in (4, 3, 2, 3, 4, 3, 5, 3):   # one-frame misreads
        assert s(raw) == 3
    shown = [s(5) for _ in range(6)]
    assert shown[-1] == 5 and shown[0] == 3   # takes a few frames, then changes
    assert s(None) == 5                       # a frame without a reading keeps it


def test_smoother_starts_only_once_frames_agree():
    s = L.CountSmoother()
    assert [s(2) for _ in range(L.COUNT_NEED)][-2:] == [None, 2]
    s.reset()
    assert s.shown is None


# -- templates ------------------------------------------------------------------------------------------------------------
V = {"finger_count": 3, "left_fingers": 0, "right_fingers": 3, "hands_visible": 1, "left_hand_visible": False,
     "right_hand_visible": True, "hand_state": "open", "left_hand_state": "none", "right_hand_state": "open",
     "face_visible": True, "face_x": 0.5, "face_y": 0.4, "time": "12:00"}


@pytest.mark.parametrize("tpl,out", [
    ("Kari · {finger_count} fingers", "Kari · 3 fingers"),
    ("{finger_count} finger{finger_count != 1 ? s}", "3 fingers"),
    ("{finger_count >= 5 ? High five! : {finger_count} up}", "3 up"),
    ("{hand_state == open ? ✋ open : ✊ closed}", "✋ open"),
    ("{left_hand_visible ? left: {left_fingers} : no left hand}", "no left hand"),
    ("{!left_hand_visible ? hide your left}", "hide your left"),
    ("{right_hand_visible}", "yes"),
    ("{{literal}} {face_x}", "{literal} 0.50"),
    ("plain", "plain"),
])
def test_templates(tpl, out):
    assert L.render(L.parse_template(tpl), V) == out


@pytest.mark.parametrize("tpl,why", [
    ("{fingers}", r"unknown variable '\{fingers\}'"), ("{finger_count", "without its }"), ("a } b", "without its {"),
    ("{finger_count > many ? x : y}", "needs a number"), ("{nope == 1 ? a : b}", "unknown variable 'nope'"),
])
def test_bad_templates_say_what_is_wrong(tpl, why):
    with pytest.raises(ValueError, match=why):
        L.parse_template(tpl)


def test_template_lists_the_known_variables():
    with pytest.raises(ValueError) as e:
        L.parse_template("{fingers}")
    assert "finger_count" in str(e.value)


# -- the spec --------------------------------------------------------------------------------------------------------------
def test_spec_parses_and_fills_in_ids_and_aliases():
    els = L.parse_elements([
        {"kind": "text", "anchor": "head", "text": "Kari"},
        {"kind": "prop", "prop": "hat"},
        {"kind": "shape", "shape": "ring", "anchor": "hand", "style": {"color": "green"}},
        {"id": "corner", "text": "{time}", "anchor": {"x": 0.1, "y": 0.9}, "offset": [0.01, -0.02]},
    ])
    assert [e.id for e in els] == ["el1", "el2", "el3", "corner"]
    assert els[0].anchor == "face_top" and els[1].prop == "party_hat" and els[1].anchor == "face_top"
    assert els[2].shape == "circle" and els[2].anchor == "any_hand" and els[2].color.startswith("#")
    assert els[3].kind == "text" and els[3].anchor == (0.1, 0.9) and els[3].offset == (0.01, -0.02)


def test_spec_accepts_a_json_string_or_an_elements_object():
    assert L.parse_elements('[{"kind": "prop", "prop": "crown"}]')[0].prop == "crown"
    assert L.parse_elements({"elements": [{"kind": "prop", "prop": "crown"}]})[0].prop == "crown"


def test_spec_errors_are_all_listed_with_the_choices():
    with pytest.raises(L.SpecError) as e:
        L.parse_elements([
            {"kind": "sticker"},
            {"id": "a", "kind": "text", "anchor": "elbow", "text": "{fingers}", "offset": [3, 0]},
            {"id": "a", "kind": "prop", "prop": "wig", "anchor": "top_left"},
            {"kind": "text", "text": "x", "style": {"color": "mauve", "font": "Comic"}, "colour": 1},
            {"kind": "shape", "shape": "star", "visible_if": "fingers > 2"},
        ])
    errs = e.value.errors
    text = " | ".join(errs)
    for want in ("kind 'sticker' isn't known (use text, prop, shape)", "anchor 'elbow' isn't known",
                 "face_top", "unknown variable '{fingers}'", "offset", "prop 'wig' isn't known", "party_hat",
                 "a prop sits on the face or a hand", "color 'mauve'", "unknown font", "unknown field(s) colour",
                 "shape 'star'", "visible_if: unknown variable 'fingers'", "ids must be unique: a"):
        assert want in text, want
    assert len(errs) >= 12


def test_spec_rejects_a_text_without_text_and_a_point_off_the_view():
    with pytest.raises(L.SpecError, match="needs text"):
        L.parse_elements([{"kind": "text"}])
    with pytest.raises(L.SpecError, match="outside the view"):
        L.parse_elements([{"kind": "text", "text": "x", "anchor": [1.5, 0.2]}])


# -- anchors and mirroring ---------------------------------------------------------------------------------------------
def test_to_view_mirrors_like_a_selfie_and_flips_y():
    assert L.to_view(0.2, 0.9) == (0.8, pytest.approx(0.1))
    assert L.to_view(0.2, 0.9, mirror=False) == (0.2, pytest.approx(0.1))
    x, y, w, h = L.rect_to_view((0.1, 0.5, 0.2, 0.3))
    assert (x, y, w, h) == (pytest.approx(0.7), pytest.approx(0.2), pytest.approx(0.2), pytest.approx(0.3))


def test_the_users_right_hand_is_on_the_picture_left_and_shows_on_the_view_right():
    right_hand = L.HandObs(hand(cx=0.2))     # the camera sees the user's right hand on its left
    left_hand = L.HandObs(hand(cx=0.8))
    s = L.sides([left_hand, right_hand], face_x=0.5)
    assert s["right"] is right_hand and s["left"] is left_hand
    assert L.sides([right_hand], face_x=0.5) == {"right": right_hand}
    assert L.sides([left_hand]) == {"left": left_hand}
    t = L.Tracker()
    t.update(L.Frame(faces=[face()], hands=[right_hand]), 0.0)
    (x, _), _ = t.target("right_hand")
    assert x > 0.5                            # mirrored: on the right of the window, like a mirror
    assert t.target("left_hand") is None


def test_vision_chirality_settles_a_hand_in_front_of_the_face():
    h = L.HandObs(hand(cx=0.51), chirality="left")
    assert L.sides([h], face_x=0.5) == {"left": h}
    h2 = L.HandObs(hand(cx=0.1), chirality="left")   # clearly on the right side of the face: place wins
    assert L.sides([h2], face_x=0.5) == {"right": h2}


def test_layout_puts_a_label_above_the_head_and_a_counter_by_the_right_hand():
    t = L.Tracker()
    els = L.parse_elements([
        {"id": "name", "kind": "text", "anchor": "face_top", "text": "Kari · {finger_count} fingers"},
        {"id": "count", "kind": "text", "anchor": "right_hand_top", "text": "{right_fingers}"},
        {"id": "left", "kind": "text", "anchor": "left_hand", "text": "L"},
        {"id": "hat", "kind": "prop", "prop": "party_hat"},
        {"id": "corner", "kind": "text", "anchor": "top_left", "text": "{hands_visible} hand(s)"},
    ])
    for i in range(L.COUNT_NEED):
        t.update(L.Frame(faces=[face(cx=0.5, cy=0.6)], hands=[L.HandObs(hand(cx=0.2, up=("Index", "Middle"),
                                                                             thumb=False))]), i / 15)
    d = {x.id: x for x in L.layout(els, t)}
    assert d["name"].text == "Kari · 2 fingers" and d["name"].align == "above"
    assert d["name"].x == pytest.approx(0.5, abs=0.01)
    assert d["name"].y == pytest.approx(0.25 - 0.25 * 4 / 3, abs=0.01)   # above the head, and above the hat on it
    assert d["count"].text == "2" and d["count"].x > 0.7 and d["count"].align == "above"
    assert "left" not in d                    # that hand isn't in the picture
    assert d["hat"].box == pytest.approx((0.375, 0.25, 0.25, 0.3), abs=0.01)
    assert (d["corner"].x, d["corner"].y, d["corner"].text) == (0.08, 0.08, "1 hand(s)")


def test_a_name_without_a_hat_sits_right_above_the_head():
    t = L.Tracker()
    t.update(L.Frame(faces=[face(cx=0.5, cy=0.6)]), 0.0)
    (name,) = L.layout(L.parse_elements([{"text": "Kari", "anchor": "face_top"}]), t)
    assert name.y == pytest.approx(0.25, abs=0.01) and name.align == "above"


def test_layout_offset_and_visible_if():
    t = L.Tracker()
    t.update(L.Frame(faces=[face()]), 0.0)
    els = L.parse_elements([{"id": "a", "text": "hi", "anchor": "face_center", "offset": [0.1, -0.05]},
                            {"id": "b", "text": "wave!", "visible_if": "hands_visible > 0"}])
    d = {x.id: x for x in L.layout(els, t)}
    assert d["a"].x == pytest.approx(0.6) and d["a"].y == pytest.approx(0.35)
    assert "b" not in d


def test_props_tilt_with_the_head_the_mirrored_way():
    t = L.Tracker()
    f = face()
    f.roll = 0.3
    t.update(L.Frame(faces=[f]), 0.0)
    (hat,) = L.layout(L.parse_elements([{"kind": "prop", "prop": "crown"}]), t)
    assert hat.roll == pytest.approx(-0.3)


def test_tracker_counts_both_hands_and_forgets_a_lost_one():
    t = L.Tracker()
    two = [L.HandObs(hand(cx=0.2, up=FINGERS4, thumb=True)), L.HandObs(hand(cx=0.8, up=("Index",), thumb=False))]
    for i in range(L.COUNT_NEED):
        t.update(L.Frame(faces=[face()], hands=two), i / 15)
    v = t.variables()
    assert (v["finger_count"], v["right_fingers"], v["left_fingers"], v["hands_visible"]) == (6, 5, 1, 2)
    assert v["right_hand_state"] == "open" and v["face_visible"] is True
    t.update(L.Frame(faces=[face()], hands=two[:1]), 0.40)       # a short gap: the left hand is kept
    assert t.variables()["left_fingers"] == 1
    t.update(L.Frame(faces=[face()], hands=two[:1]), 1.0)        # gone for longer: forgotten
    v = t.variables()
    assert (v["finger_count"], v["left_hand_visible"], v["left_hand_state"]) == (5, False, "none")


def test_hand_state_open_and_closed():
    t = L.Tracker()
    t.update(L.Frame(hands=[L.HandObs(hand(cx=0.2, up=(), thumb=False))]), 0.0)
    assert t.variables()["hand_state"] == "closed"
    t.update(L.Frame(hands=[L.HandObs(hand(cx=0.2))]), 0.1)
    assert t.variables()["hand_state"] == "open"


# -- lifecycle -------------------------------------------------------------------------------------------------------------
class FakeCam:
    made: list = []

    def __init__(self, on_frame, window=None):
        self.on_frame, self.window, self.stopped = on_frame, window, 0
        FakeCam.made.append(self)

    def stop(self):
        self.stopped += 1


class FakeWin:
    def __init__(self, on_close=None):
        self.on_close, self.closed, self.shown = on_close, 0, []

    def show(self, drawn):
        self.shown.append(drawn)

    def close(self):
        self.closed += 1


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def lv():
    FakeCam.made = []
    clock = Clock()
    v = L.LiveView(camera=FakeCam, window=FakeWin, ready=lambda: "", clock=clock, watch=False)
    v.clock_ = clock
    yield v
    v.stop()


NAME = [{"id": "name", "kind": "text", "anchor": "face_top", "text": "Kari · {finger_count}"}]


def test_start_update_stop(lv):
    assert "Live view is on" in lv.start(NAME)
    cam, win = lv.camera, lv.window
    assert cam.window is win
    res = lv.update([{"id": "hat", "kind": "prop", "prop": "top_hat"},
                     {"id": "name", "kind": "text", "text": "Kari", "anchor": "face_top"}])
    assert [e.id for e in lv.elements] == ["name", "hat"] and "hat: top_hat" in res
    assert "removed hat" in lv.update(remove=["top_hat"])     # by the prop's name ("remove the hat")
    assert [e.id for e in lv.elements] == ["name"]
    assert "Live view is off" in lv.stop() and cam.stopped == 1 and win.closed == 1
    assert lv.camera is None and lv.stop() == "Live view is off."   # again: nothing to do, nothing breaks


def test_starting_again_replaces_the_elements_without_a_second_camera(lv):
    lv.start(NAME)
    lv.start([{"kind": "prop", "prop": "crown"}])
    assert len(FakeCam.made) == 1 and [e.prop for e in lv.elements] == ["crown"]


def test_a_bad_spec_changes_nothing_and_opens_no_camera(lv):
    with pytest.raises(L.SpecError):
        lv.start([{"kind": "prop", "prop": "wig"}])
    assert not lv.on and FakeCam.made == []
    lv.start(NAME)
    with pytest.raises(L.SpecError, match="no element 'hat'"):
        lv.update(remove=["hat"])
    with pytest.raises(L.SpecError):
        lv.update([{"id": "name", "kind": "text"}])
    assert [e.id for e in lv.elements] == ["name"] and lv.elements[0].source["text"] == "Kari · {finger_count}"


def test_update_when_off_starts_it(lv):
    assert "Live view is on" in lv.update([{"kind": "prop", "prop": "sunglasses"}])
    assert lv.on and lv.elements[0].prop == "sunglasses"


def test_no_camera_permission_opens_nothing():
    v = L.LiveView(camera=FakeCam, window=FakeWin, ready=lambda: "The camera is blocked.", watch=False)
    assert v.start(NAME) == "The camera is blocked." and not v.on and v.window is None


def test_a_camera_that_fails_to_start_closes_the_window():
    wins = []

    def win(on_close=None):
        wins.append(FakeWin(on_close))
        return wins[-1]

    def broken(on_frame, window=None):
        raise RuntimeError("busy")

    v = L.LiveView(camera=broken, window=win, ready=lambda: "", watch=False)
    assert v.start(NAME) == "The camera wouldn't start: busy"
    assert not v.on and wins[0].closed == 1


def test_esc_and_the_window_close_button_turn_it_off(lv, monkeypatch):
    monkeypatch.setattr(L, "_view", [lv])
    lv.start(NAME)
    cam = lv.camera
    assert L.stop_if_on("Esc") is True and cam.stopped == 1 and not lv.on
    assert L.stop_if_on("Esc") is False
    lv.start(NAME)
    cam, win = lv.camera, lv.window
    win.on_close()                            # the user closed the window
    assert cam.stopped == 1 and not lv.on


def test_idle_and_max_time_turn_the_camera_off(lv):
    lv.start(NAME)
    cam = lv.camera
    lv.clock_.t += L.IDLE_OFF_S - 1
    assert lv.check_idle() is None
    lv.clock_.t += 2
    assert "nobody in the picture" in lv.check_idle() and cam.stopped == 1
    lv.start(NAME)
    for _ in range(int(L.MAX_ON_S // 60) + 1):     # someone in view the whole time, but nobody asks anything
        lv.clock_.t += 60
        lv.on_frame(L.Frame(faces=[face()]))
    assert "on for 30 minutes" in lv.check_idle() and not lv.on


def test_frames_only_redraw_when_something_changed(lv):
    lv.start(NAME)
    win = lv.window
    f = L.Frame(faces=[face()])
    for i in range(5):
        lv.on_frame(f, 100 + i / 15)
    assert len(win.shown) == 1 and win.shown[0][0].text == "Kari · 0"
    lv.on_frame(L.Frame(faces=[face(cx=0.3)]), 101)
    assert len(win.shown) == 2
    lv.stop()
    assert lv.on_frame(f, 102) is None and len(win.shown) == 2    # off: frames are ignored


def test_state_reports_numbers_only(lv):
    assert lv.state() == "Live view is off."
    lv.start(NAME)
    for i in range(L.COUNT_NEED):
        lv.on_frame(L.Frame(hands=[L.HandObs(hand(cx=0.2, up=("Index",), thumb=False))]), 100 + i / 15)
    s = lv.state()
    assert "finger_count=1" in s and "right_fingers=1" in s and "hands_visible=1" in s


# -- wiring -----------------------------------------------------------------------------------------------------------------
def test_tools_are_registered_and_need_no_yes():
    from orbit.agent_core import ORBIT_AUTO
    from orbit.claude_bridge import orbit_mcp_tools

    names = {t.name for t in orbit_mcp_tools(None)}
    for n in ("live_view", "live_view_update", "live_view_stop", "live_view_state"):
        assert n in names and n in ORBIT_AUTO


def test_the_tools_report_spec_errors_to_the_model(monkeypatch):
    import asyncio

    v = L.LiveView(camera=FakeCam, window=FakeWin, ready=lambda: "", watch=False)
    monkeypatch.setattr(L, "_view", [v])
    tools = {t.name: t for t in L.sdk_tools()}
    out = asyncio.run(tools["live_view"].handler({"elements": [{"kind": "prop", "prop": "wig"}]}))
    assert "nothing changed" in out["content"][0]["text"] and "party_hat" in out["content"][0]["text"]
    out = asyncio.run(tools["live_view"].handler({"elements": NAME}))
    assert "Live view is on" in out["content"][0]["text"]
    out = asyncio.run(tools["live_view_stop"].handler({}))
    assert "camera is off" in out["content"][0]["text"] and not v.on


def test_the_guard_is_told_to_use_live_view_for_live_requests():
    from orbit.guard import GUARD_PROMPT

    assert "live_view" in GUARD_PROMPT and "never a screenshot + ui_guide" in GUARD_PROMPT
