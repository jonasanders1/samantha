"""Guide mode: the drawing grammar, where shapes go, and that acting steps are refused in uiax itself."""
import threading

import pytest

from samantha import guide, uiax
from samantha.guide import Bad, parse, place

SCREEN = [(0.0, 0.0, 1440.0, 900.0)]


@pytest.mark.parametrize("line,kind,el,nums,text,extra", [
    ('box #3 "Wi-Fi"', "box", 3, (), "Wi-Fi", {}),
    ("highlight 10 20 30 40", "box", None, (10, 20, 30, 40), "", {}),
    ("circle 100 200 30", "circle", None, (100, 200, 30), "", {}),
    ('arrow #5 "Click here" keep', "arrow", 5, (), "Click here", {"keep": True}),
    ('point 300 400 "Here"', "arrow_at", None, (300, 400), "Here", {}),
    ('step 2 #4 "Open Settings"', "step", 4, (), "Open Settings", {"n": 2}),
    ("label #3 Wi-Fi", "label", 3, (), "Wi-Fi", {}),
    ('card "Turn it on.\\nThen close."', "card", None, (), "Turn it on.\nThen close.", {}),
    ("box #2 color=green", "box", 2, (), "", {"color": "green"}),
])
def test_grammar(line, kind, el, nums, text, extra):
    s = parse(line)
    assert (s.kind, s.element, s.nums, s.text) == (kind, el, tuple(float(n) for n in nums), text)
    for k, v in extra.items():
        assert getattr(s, k) == v


@pytest.mark.parametrize("line", [
    "box 1 2 3", "circle", "label #3", "card", "step #4", "step 120 #4", "wiggle #3", "box #3 color=plaid",
    'card "Please enter your password here"', 'label #2 "type the verification code"',
])
def test_bad_lines_say_why(line):
    with pytest.raises(Bad):
        parse(line)


def test_dict_form():
    s = guide.from_dict({"shape": "step", "id": 4, "n": 3, "text": "Then this"})
    assert (s.kind, s.element, s.n, s.text) == ("step", 4, 3, "Then this")
    assert guide.from_dict({"shape": "arrow", "x": 5, "y": 6}).kind == "arrow_at"
    assert guide.from_dict({"shape": "box", "control": "Bluetooth"}).control == "Bluetooth"


def test_box_pads_the_control_and_its_label_goes_beside_it():
    p = place(parse('box #3 "Wi-Fi"'), (100, 200, 80, 30), SCREEN)
    assert p.rect == (94, 194, 92, 42)
    lx, ly, lw, lh = p.label.rect
    assert lx > 94 + 92 and abs((ly + lh / 2) - 215) < 1


def test_label_flips_left_at_the_right_edge():
    p = place(parse('box #3 "A long label here"'), (1380, 200, 50, 30), SCREEN)
    assert p.label.rect[0] + p.label.rect[2] < 1380


def test_arrow_points_at_the_control_from_the_screen_middle_side():
    p = place(parse('arrow #1 "Here"'), (1300, 80, 60, 24), SCREEN)
    (sx, sy), (tx, ty) = p.start, p.tip
    assert sx < tx and sy > ty                       # comes from lower left, toward the middle
    assert 1294 <= tx <= 1366 and 72 <= ty <= 108     # the tip is on the control's (padded) edge
    assert p.label is not None and p.label.text == "Here"
    for x, y in (p.start,):
        assert 0 <= x <= 1440 and 0 <= y <= 900


def test_edge_point():
    assert guide.edge_point((0, 0, 100, 50), (200, 25)) == (100, 25)
    assert guide.edge_point((0, 0, 100, 50), (50, -100)) == (50, 0)


def test_step_badge_sits_on_the_controls_left_edge():
    p = place(parse('step 1 #4 "Open Settings"'), (400, 300, 120, 30), SCREEN)
    assert p.center == (398, 315) and p.n == 1 and p.radius == guide.STEP_R
    assert p.label.rect[0] > 400 + 120        # its tag beside the control, not over its words


def test_circle_around_a_control_and_by_numbers():
    p = place(parse("circle #2"), (100, 100, 40, 20), SCREEN)
    assert p.center == (120, 110) and p.radius == 28
    p = place(parse("circle 50 60 30"), None, SCREEN)
    assert p.center == (50, 60) and p.radius == 30


def test_card_goes_under_its_anchor_or_bottom_right():
    p = place(parse('card "Use the toggle."'), None, SCREEN)
    x, y, w, h = p.rect
    assert x + w <= 1440 and y + h <= 900 and x > 700 and y > 500
    p = place(parse('card #3 "Use the toggle."'), (500, 100, 100, 30), SCREEN)
    assert p.rect[1] > 130


def test_everything_stays_on_screen():
    for line in ('box #1 "x"', 'arrow #1 "x"', 'step 9 #1 "x"', 'label #1 "x"', 'card #1 "x"'):
        for rect in ((0, 0, 10, 10), (1430, 890, 10, 10), (700, 0, 40, 10)):
            p = place(parse(line), rect, SCREEN)
            texts = [q for q in (p, p.label) if q is not None and q.kind in ("label", "card")]
            for r in [q.rect for q in texts]:  # a box may hug a control at the edge; text never leaves the screen
                assert r[0] >= 0 and r[1] >= 0 and r[0] + r[2] <= 1440 and r[1] + r[3] <= 900


@pytest.mark.parametrize("text,yes", [
    ("How do I turn on Bluetooth?", True), ("where is the export button", True), ("Show me where Wi-Fi is", True),
    ("guide me through making a new folder", True), ("just show me", True), ("Samantha, how can I mute Slack", True),
    ("show me", False), ("open Safari", False), ("send Ola a message", False), ("turn on Bluetooth", False),
])
def test_guide_requests(text, yes):
    assert guide.is_guide_request(text) is yes


# -- refusal: enforced in uiax -----------------------------------------------------------------------------------
@pytest.fixture
def guide_mode():
    before = uiax.mode()
    uiax.set_mode("guide")
    yield
    uiax.set_mode(before)


@pytest.mark.parametrize("call", [
    lambda: uiax.click(1), lambda: uiax.click_xy(10, 10), lambda: uiax.type_text("hi"),
    lambda: uiax.type_keys("cmd+t"), lambda: uiax.menu("File > New"), lambda: uiax.scroll("down"),
    lambda: uiax.fill(None, "To", "a"), lambda: uiax.set_value(1, "x"), lambda: uiax.focus(1),
    lambda: uiax.draw(None, [[[1, 1], [2, 2]]]), lambda: uiax._press([], "return"),
    lambda: uiax._mouse_click(1, 1),
])
def test_guide_mode_refuses_every_acting_step(guide_mode, call):
    with pytest.raises(uiax.GuideOnly):
        call()


def test_ui_do_stops_at_an_acting_step_in_guide_mode(guide_mode, monkeypatch):
    monkeypatch.setattr(uiax, "_pid", lambda app: None)
    monkeypatch.setattr(uiax, "after", lambda app, since, query="": "")
    res = uiax.run_steps(None, [{"do": "key", "keys": "cmd+n"}])
    assert "Guide mode" in res


def test_a_guide_request_refuses_only_in_its_own_thread():
    seen = {}

    def other():
        seen["other"] = uiax.guiding()

    with uiax.guide_request(True):
        assert uiax.guiding()
        with pytest.raises(uiax.GuideOnly):
            uiax.type_keys("return")
        t = threading.Thread(target=other)
        t.start()
        t.join()
    assert seen["other"] is False and not uiax.guiding()


def test_instant_commands_are_refused_while_guiding(monkeypatch):
    from samantha import instant

    monkeypatch.setattr(uiax, "frontmost", lambda: (object(), "Notes"))
    with uiax.guide_request(True):
        with pytest.raises(uiax.GuideOnly):
            instant.run_ui(instant.UiCall("ui_key", {"keys": "ctrl+tab"}))


def test_guard_tools_refuse_acting_for_a_guide_request_but_tasks_do_not(monkeypatch, tmp_path):
    import asyncio

    from samantha.agent_tools import ui_tools

    monkeypatch.setenv("SAMANTHA_ACTING_LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(uiax, "REQUEST_GUIDE", [True])
    monkeypatch.setattr(uiax, "_press", lambda mods, key: None)
    monkeypatch.setattr(uiax, "_focus_signature", lambda: None)
    monkeypatch.setattr(uiax, "window_version", lambda app: None)
    guard = {t.name: t for t in ui_tools(who="")}["ui_key"]
    task = {t.name: t for t in ui_tools(who="Task A")}["ui_key"]
    g = asyncio.run(guard.handler({"keys": "return"}))["content"][0]["text"]
    t = asyncio.run(task.handler({"keys": "return"}))["content"][0]["text"]
    assert g.startswith("Guide mode") and t.startswith("Pressed return")


def test_ui_guide_draws_on_controls_from_the_last_look(monkeypatch):
    from samantha import guide_overlay

    drawn = []
    monkeypatch.setattr(guide_overlay, "show", lambda placed, replace=True: drawn.extend(placed))
    monkeypatch.setattr(guide_overlay, "screens", lambda: SCREEN)
    monkeypatch.setattr(uiax, "_rect", lambda el: (300.0, 200.0, 100.0, 30.0))
    uiax._items.clear()
    uiax._items[4] = uiax.Item(4, object(), "AXButton", "Bluetooth", "", "System Settings")
    res = guide.draw(['step 1 #4 "Open Bluetooth"', 'card "Then turn it on."', "box #99"], "System Settings")
    assert res.startswith('Showing: step 1 "Open Bluetooth", card "Then turn it on."')
    assert "Not drawn" in res and "99" in res
    assert [p.kind for p in drawn] == ["step", "card"]
