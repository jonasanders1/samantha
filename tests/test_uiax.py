"""Samantha using apps: which UI steps need a yes, password fields, the stop key, key names."""
import time

import pytest

from samantha import uiax
from samantha.agent_core import Gate


def put(items):
    uiax._items.clear()
    for i, (role, label, value) in enumerate(items, 1):
        uiax._items[i] = uiax.Item(i, object(), role, label, value, "Microsoft Outlook")
    uiax._last_app[0] = "Microsoft Outlook"


@pytest.fixture(autouse=True)
def no_live_ax(monkeypatch):
    monkeypatch.setattr(uiax, "running_app", lambda name=None: (None, name or "Microsoft Outlook"))
    monkeypatch.setattr(uiax, "_front_name", lambda: "Microsoft Outlook")


@pytest.mark.parametrize("label,risky", [
    ("Send", True), ("Delete", True), ("Move to Trash", True), ("Pay now", True), ("Submit", True),
    ("Place order", True), ("Post", True), ("Sign in", True),
    ("New Message", False), ("Subject", False), ("Bold", False), ("Attach File", False), ("Inbox", False),
])
def test_click_risk_by_label(label, risky):
    put([("AXTextField", "To", "alex@example.com"), ("AXTextField", "Subject", "Lunch"), ("AXButton", label, "")])
    q = uiax.risk("ui_click", {"id": 3})
    assert (q is not None) is risky
    if risky:
        assert label in q and "alex@example.com" in q and 'Subject: "Lunch"' in q


def test_sending_keys_and_menus():
    put([])
    assert uiax.risk("ui_key", {"keys": "cmd+return"})
    assert uiax.risk("ui_key", {"keys": "Command + Enter"})
    assert uiax.risk("ui_key", {"keys": "return", "app": "Slack"})
    assert uiax.risk("ui_key", {"keys": "return", "app": "TextEdit"}) is None
    assert uiax.risk("ui_key", {"keys": "cmd+n"}) is None
    assert uiax.risk("ui_menu", {"path": "Message > Send"})
    assert uiax.risk("ui_menu", {"path": "File > New > Message"}) is None


def test_gate_lets_ordinary_ui_steps_through_and_asks_for_send():
    put([("AXButton", "New Message", ""), ("AXButton", "Send", "")])
    asked = []
    g = Gate(confirm=lambda q: asked.append(str(q)) or False)
    assert g.auto("mcp__samantha__ui_click", {"id": 1})
    assert g.auto("mcp__samantha__ui_type", {"text": "hello"})
    assert not g.auto("mcp__samantha__ui_click", {"id": 2})
    assert g.scope("mcp__samantha__ui_click", {"id": 2}) is None  # a yes covers one press only
    assert '"Send"' in g.question("mcp__samantha__ui_click", {"id": 2})


def test_password_fields_are_refused():
    put([("AXSecureTextField", "Password", "")])
    uiax._items[1].el = "secure"
    orig = uiax._is_secure
    uiax._is_secure = lambda el: el == "secure"
    try:
        assert "password" in uiax.set_value(1, "hunter2").lower()
    finally:
        uiax._is_secure = orig


def test_stop_key_only_during_ui_work_and_not_for_her_own_keys():
    uiax._abort_until[0] = 0
    uiax._last_action[0] = -1e9
    assert not uiax.abort()                     # nothing running: Right Command is just "talk"
    uiax._last_action[0] = time.monotonic()
    uiax._last_post[0] = time.monotonic()
    assert not uiax.abort()                     # her own Esc
    uiax._last_post[0] = 0
    assert uiax.abort()
    with pytest.raises(uiax.Stopped):
        uiax._check_abort()
    uiax._abort_until[0] = 0


def test_key_names():
    assert uiax._norm_combo("Shift+Cmd+4") == "cmd+shift+4"
    assert uiax._norm_combo("command return") == "cmd+return"
    assert uiax._norm_combo("esc") == "esc"


def test_readback_puts_recipient_first_and_reads_address_tokens(monkeypatch):
    put([("AXTextField", "Subject", "Lunch"), ("AXTextArea", "", "See you at 12"),
         ("AXTextField", "To Recipients", "x"), ("AXButton", "Send", "")])
    monkeypatch.setattr(uiax, "field_text", lambda el: "")  # nothing live: falls back to what the look saw
    q = uiax.risk("ui_click", {"id": 4})
    assert q.startswith("Send the email to x?")  # read aloud: recipient, subject, then the text
    assert q.index("x?") < q.index("Subject") < q.index("See you at 12")


def test_field_text_swaps_address_tokens_for_names(monkeypatch):
    class El:
        def __init__(self, **a):
            self.a = a
    tok = El(AXValue="alex@example.com")
    field = El(AXValue="￼", AXChildren=[tok])
    monkeypatch.setattr(uiax, "_attr", lambda el, name: el.a.get(name))
    assert uiax.field_text(field) == "alex@example.com"


@pytest.mark.parametrize("ask,expect", [
    ("To", "Til-mottakere"), ("subject", "Emne"), ("Message body", "Meldingstekst"), ("body", "Meldingstekst"),
    ("Emne", "Emne"), ("Cc", "Kopi-mottakere"),
])
def test_find_field_by_name_in_norwegian_gmail(monkeypatch, ask, expect):
    fields = [("search", "AXTextField", "Søk i e-post"), ("to", "AXComboBox", "Til-mottakere"),
              ("cc", "AXComboBox", "Kopi-mottakere"), ("subj", "AXTextField", "Emne"),
              ("body", "AXTextArea", "Meldingstekst")]
    monkeypatch.setattr(uiax, "running_app", lambda name=None: (object(), "Google Chrome"))
    monkeypatch.setattr(uiax, "_app_el", lambda app: "app")
    monkeypatch.setattr(uiax, "_window", lambda el: "win")
    monkeypatch.setattr(uiax, "_fields_in", lambda win: [(f[0], f[1]) for f in fields])
    monkeypatch.setattr(uiax, "_label", lambda el, role: next(f[2] for f in fields if f[0] == el))
    monkeypatch.setattr(uiax, "_attr", lambda el, a: None)
    el, label, kind = uiax.find_field("Google Chrome", ask)
    assert label == expect
    assert (kind in uiax.ADDRESS_FIELDS) == (ask.lower() in ("to", "cc"))


# -- ui_do: several steps in one call ------------------------------------------------------------------------------
def _steps_env(monkeypatch, items):
    """run_steps with fake actions: each look re-lists `items`; actions are recorded, not done."""
    done = []
    monkeypatch.setattr(uiax, "look", lambda app=None, query="", include_text=True: put(items) or "a window")
    monkeypatch.setattr(uiax, "click", lambda i, double=False: done.append(("click", i)) or f"Pressed {i}.")
    monkeypatch.setattr(uiax, "fill", lambda app, f, t: done.append(("fill", f, t)) or f'Filled "{f}".')
    monkeypatch.setattr(uiax, "type_keys", lambda k, app=None: done.append(("key", k)) or f"Pressed {k}.")
    monkeypatch.setattr(uiax, "menu", lambda p, app=None: done.append(("menu", p)) or f"Chose {p}.")
    monkeypatch.setattr(uiax, "_pid", lambda app: None)
    monkeypatch.setattr(uiax, "after", lambda app, since, query="": "")
    return done


def test_ui_do_runs_steps_and_finds_controls_by_label(monkeypatch):
    done = _steps_env(monkeypatch, [("AXButton", "New Message", ""), ("AXTextField", "Subject", "")])
    out = uiax.run_steps("Microsoft Outlook", [
        {"do": "menu", "path": "File > New"}, {"do": "click", "label": "new message"},
        {"do": "fill", "field": "Subject", "text": "Lunch"}])
    assert done == [("menu", "File > New"), ("click", 1), ("fill", "Subject", "Lunch")]
    assert out.startswith("1. Chose File > New.") and "3. Filled" in out


def test_ui_do_stops_before_send_and_never_presses_it(monkeypatch):
    done = _steps_env(monkeypatch, [("AXTextField", "To", "a@b.no"), ("AXButton", "Send", "")])
    out = uiax.run_steps("Microsoft Outlook", [
        {"do": "fill", "field": "To", "text": "a@b.no"}, {"do": "click", "label": "Send"},
        {"do": "key", "keys": "escape"}])
    assert done == [("fill", "To", "a@b.no")]
    assert "2. not done: it needs the user's yes" in out and "ui_click" in out and "{'id': 2}" in out
    out = uiax.run_steps("Slack", [{"do": "key", "keys": "return"}])
    assert "not done" in out and ("key", "return") not in done


def test_ui_do_stops_at_the_first_failure(monkeypatch):
    done = _steps_env(monkeypatch, [("AXButton", "OK", "")])
    out = uiax.run_steps("TextEdit", [{"do": "click", "label": "Cancel"}, {"do": "key", "keys": "cmd+n"}])
    assert done == [] and 'no control called "Cancel"' in out
    out = uiax.run_steps("TextEdit", [{"do": "fly"}, {"do": "key", "keys": "cmd+n"}])
    assert "unknown step" in out and done == []


def test_ui_do_is_free_for_the_gate_and_api_first_still_applies():
    g = Gate(confirm=lambda q: False)
    assert g.auto("mcp__samantha__ui_do", {"app": "TextEdit", "steps": [{"do": "key", "keys": "cmd+n"}]})
    from samantha.api_first import better_tool

    assert better_tool("mcp__samantha__ui_do", {"app": "Microsoft Outlook", "steps": []})


def test_prime_keeps_a_running_tasks_ids(monkeypatch):
    put([("AXButton", "Send", "")])
    before = dict(uiax._items)
    monkeypatch.setattr(uiax, "look", lambda app=None, query="", include_text=True: put([("AXButton", "X", "")]))
    uiax._last_action[0] = -1e9
    uiax.prime(None)
    assert uiax._items == before
    uiax._last_action[0] = time.monotonic()  # UI work going on: no look at all
    called = []
    monkeypatch.setattr(uiax, "look", lambda *a, **k: called.append(1))
    uiax.prime(None)
    assert not called


def test_ui_do_takes_steps_written_as_text(monkeypatch):
    done = _steps_env(monkeypatch, [("AXButton", "Equals", ""), ("AXTextField", "Subject", "")])
    monkeypatch.setattr(uiax, "open_app", lambda a, w="": done.append(("open", a)) or f"{a} is open.")
    uiax.run_steps("Calculator", ["open", "click equals", "key cmd+n", "fill Subject: Lunch at 12", "menu File > New"])
    assert done == [("open", "Calculator"), ("click", 1), ("key", "cmd+n"), ("fill", "Subject", "Lunch at 12"),
                    ("menu", "File > New")]
    done.clear()
    uiax.run_steps("Calculator", '["click equals"]')
    assert done == [("click", 1)]


def test_draw_points_fractions_of_a_rect_and_screen_points():
    assert uiax.draw_points([[[0, 0], [1, 1]]], (100, 200, 50, 20)) == [[(100.0, 200.0), (150.0, 220.0)]]
    assert uiax.draw_points('[[[10, 20], [30, 40]], []]') == [[(10.0, 20.0), (30.0, 40.0)]]


def test_smooth_passes_through_the_points_in_small_steps():
    pts = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0)]
    out = uiax.smooth(pts)
    assert out[0] == pts[0] and out[-1] == pytest.approx(pts[-1])
    assert any(p == pytest.approx(pts[1]) for p in out)
    steps = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(out, out[1:])]
    assert max(steps) < 4 * uiax.DRAW_STEP


def test_draw_asks_only_when_a_stroke_starts_on_a_risky_button(monkeypatch):
    put([])
    monkeypatch.setattr(uiax, "label_at", lambda x, y: "Send" if x > 500 else "Signature")
    assert uiax.risk("ui_draw", {"strokes": [[[10, 10], [20, 20]]]}) is None
    assert "Send" in uiax.risk("ui_draw", {"strokes": [[[10, 10]], [[600, 10], [610, 10]]]})


def test_draw_releases_the_button_when_stopped_mid_stroke(monkeypatch):
    import sys
    import types

    posted = []
    Q = types.SimpleNamespace(kCGEventMouseMoved=5, kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2,
                              kCGEventLeftMouseDragged=6, kCGMouseButtonLeft=0, kCGMouseEventClickState=1,
                              kCGHIDEventTap=0, CGPointMake=lambda x, y: (x, y),
                              CGEventCreateMouseEvent=lambda s, kind, pt, b: [kind, pt],
                              CGEventSetIntegerValueField=lambda *a: None, CGEventPost=lambda tap, e: posted.append(e[0]))
    monkeypatch.setitem(sys.modules, "Quartz", Q)
    monkeypatch.setattr(uiax, "_tag", lambda e: e)
    monkeypatch.setattr(uiax, "_drive", lambda now=None: None)
    monkeypatch.setattr(uiax, "DRAW_DELAY", 0)
    monkeypatch.setattr(uiax.time, "sleep", lambda s: None)
    calls = [0]

    def check():
        calls[0] += 1
        if calls[0] > 2:
            raise uiax.Stopped(uiax.STOPPED)
    monkeypatch.setattr(uiax, "_check_abort", check)
    with pytest.raises(uiax.Stopped):
        uiax.draw(None, [[[0, 0], [200, 0]]])
    assert posted[0] == 5 and posted[1] == 1 and posted[-1] == 2  # moved, pressed ... released


def test_ui_draw_is_a_hands_tool_and_auto_allowed():
    from samantha import agent_tools

    assert "mcp__samantha__ui_draw" in agent_tools.HANDS_TOOLS
    put([])
    assert Gate(confirm=lambda q: False).auto("mcp__samantha__ui_draw", {"strokes": []})


def test_drawing_does_not_block_the_esc_stop(monkeypatch):
    import sys
    import types

    Q = types.SimpleNamespace(kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGEventLeftMouseDragged=6,
                              kCGMouseButtonLeft=0, kCGMouseEventClickState=1, kCGHIDEventTap=0,
                              CGPointMake=lambda x, y: (x, y), CGEventCreateMouseEvent=lambda *a: [a[1]],
                              CGEventSetIntegerValueField=lambda *a: None, CGEventPost=lambda tap, e: None)
    monkeypatch.setattr(uiax, "_tag", lambda e: e)
    uiax._last_post[0] = 0.0
    uiax._last_action[0] = time.monotonic()
    uiax._post_mouse(Q, Q.kCGEventLeftMouseDragged, 10, 10)  # a stroke in progress
    assert uiax.abort(0.01)
    uiax._abort_until[0] = 0.0
