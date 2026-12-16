"""The confirmation pill at the target: what it says, where it goes, which button a click is on."""
import pytest

from samantha import pill, uiax
from samantha.agent_core import ui_ask
from samantha.conversation import Conversation

SCREEN = [(0.0, 0.0, 1440.0, 900.0)]


@pytest.mark.parametrize("tool,inp,label,text", [
    ("ui_click", {"id": 3}, "Send", "Press Send"),
    ("ui_click", {"id": 3}, "", "Press this"),
    ("ui_key", {"keys": "return"}, "", "Press Return"),
    ("ui_key", {"keys": "cmd+return"}, "", "Press ⌘Return"),
    ("ui_key", {"keys": "shift+cmd+delete"}, "", "Press ⇧⌘Delete"),
    ("ui_click_xy", {"x": 1, "y": 2}, "Delete", "Click Delete"),
    ("ui_menu", {"path": "Message > Delete"}, "", "Choose Delete"),
    ("ui_click", {"id": 3}, "Send this very long message to everyone on the team now", None),
])
def test_summary(tool, inp, label, text):
    s = pill.summary(tool, inp, label)
    if text is None:
        assert len(s) <= pill.MAX_TEXT and s.endswith("…")
    else:
        assert s == text


def test_pill_sits_above_the_target_centred():
    x, y, above = pill.place((700, 400, 80, 30), 200, SCREEN)
    assert above and x == 640 and y == 400 - pill.GAP - pill.HEIGHT - pill.TAIL


def test_pill_goes_below_a_target_at_the_top_and_stays_on_screen():
    x, y, above = pill.place((1400, 10, 30, 20), 200, SCREEN)
    assert not above and y == 10 + 20 + pill.GAP
    assert x == 1440 - 200 - pill.MARGIN          # clamped at the right edge
    x, _, _ = pill.place((0, 500, 10, 10), 200, SCREEN)
    assert x == pill.MARGIN


def test_pill_uses_the_screen_the_target_is_on():
    screens = pill.screens_topleft([((0, 0), (1440, 900)), ((1440, -200), (1920, 1080))], 900)
    assert screens[1] == (1440, 20, 1920, 1080)
    x, y, above = pill.place((3300, 100, 40, 20), 200, screens)
    assert x == 1440 + 1920 - 200 - pill.MARGIN and above


def test_cocoa_frame_flips_y():
    assert pill.cocoa_frame(100, 50, 200, 900) == (100, 900 - 50 - pill.HEIGHT - pill.TAIL, 200,
                                                     pill.HEIGHT + pill.TAIL)


def test_buttons_are_where_the_clicks_land():
    lay = pill.layout(80)
    (cx, cy, cw, ch), (yx, yy, yw, yh) = lay["buttons"]["Cancel"], lay["buttons"]["Yes"]
    assert cx > lay["text_x"] + 80 and yx > cx + cw and lay["width"] > yx + yw
    assert pill.hit(lay, cx + cw / 2, cy + ch / 2) == "Cancel"
    assert pill.hit(lay, yx + yw / 2, yy + yh / 2) == "Yes"
    assert pill.hit(lay, lay["text_x"] + 5, pill.HEIGHT / 2) is None


def test_a_risky_click_asks_with_a_target_for_the_pill(monkeypatch):
    monkeypatch.setattr(uiax, "running_app", lambda name=None: (None, name or "Mail"))
    monkeypatch.setattr(uiax, "_fields_summary", lambda app, el: "")
    monkeypatch.setattr(uiax, "_rect", lambda el: (500.0, 300.0, 60.0, 24.0))
    uiax._items.clear()
    uiax._items[1] = uiax.Item(1, object(), "AXButton", "Send", "", "Mail")
    ask = ui_ask("ui_click", {"id": 1})
    assert ask and ask.target == (500.0, 300.0, 60.0, 24.0) and ask.action == "Press Send"
    uiax._items[2] = uiax.Item(2, object(), "AXButton", "Bold", "", "Mail")
    assert ui_ask("ui_click", {"id": 2}) is None   # ordinary steps: no question, no pill


def test_the_question_carries_the_target_to_the_screen(monkeypatch):
    import threading

    from samantha.agent_core import Ask

    conv = Conversation(speak=lambda t: None)
    got = []
    t = threading.Thread(target=lambda: got.append(conv.ask(Ask("Send it?", "", "", target=(1, 2, 3, 4),
                                                                action="Press Send"), timeout=5)))
    t.start()
    for _ in range(100):
        q = conv.next_question()
        if q:
            break
        threading.Event().wait(0.01)
    assert q.target == (1, 2, 3, 4) and q.action == "Press Send"
    Conversation.resolve(q, "yes")
    t.join()
    assert got == [True]


def test_without_a_main_loop_show_and_hide_do_nothing():
    pill.show((1, 2, 3, 4), "Press Send", lambda yes: None)
    pill.hide()
