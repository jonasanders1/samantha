"""The instant lane in the app in front: scroll, again, tabs, zoom, press, type, open (no model, same risk gate)."""
import pytest

from samantha import instant, uiax
from samantha.agent_core import ui_ask
from samantha.instant import UiCall
from samantha.tools import ToolCall

APPS = {"safari": "Safari", "google chrome": "Google Chrome", "slack": "Slack", "visual studio code":
        "Visual Studio Code", "notes": "Notes", "system settings": "System Settings"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from samantha.tools import macos

    monkeypatch.setattr(macos, "DRY_RUN", False)  # another test may have left the dry run on
    instant._last_scroll[0] = None
    instant._apps_cache[:] = [1e18, APPS]  # never rescans the disk in tests
    yield
    instant._last_scroll[0] = None


@pytest.mark.parametrize("text,expected", [
    ("scroll down", UiCall("ui_scroll", {"direction": "down", "amount": 5})),
    ("Scroll up.", UiCall("ui_scroll", {"direction": "up", "amount": 5})),
    ("please scroll down a bit", UiCall("ui_scroll", {"direction": "down", "amount": 2})),
    ("scroll down a little bit", UiCall("ui_scroll", {"direction": "down", "amount": 2})),
    ("scroll up a lot", UiCall("ui_scroll", {"direction": "up", "amount": 15})),
    ("scroll down 4", UiCall("ui_scroll", {"direction": "down", "amount": 12})),
    ("scroll down three times", UiCall("ui_scroll", {"direction": "down", "amount": 9})),
    ("scroll down 10 lines", UiCall("ui_scroll", {"direction": "down", "amount": 10})),
    ("next tab", UiCall("ui_key", {"keys": "ctrl+tab"})),
    ("Go to the previous tab.", UiCall("ui_key", {"keys": "ctrl+shift+tab"})),
    ("zoom in", UiCall("ui_key", {"keys": "cmd+="})),
    ("zoom out please", UiCall("ui_key", {"keys": "cmd+-"})),
    ("press cmd+t", UiCall("ui_key", {"keys": "cmd+t"})),
    ("press command shift t", UiCall("ui_key", {"keys": "cmd+shift+t"})),
    ("press return", UiCall("ui_key", {"keys": "return"})),
    ("press enter", UiCall("ui_key", {"keys": "return"})),
    ("press the escape key", UiCall("ui_key", {"keys": "escape"})),
    ("press page down", UiCall("ui_key", {"keys": "pagedown"})),
    ("type hello", UiCall("ui_type", {"text": "hello"})),
    ('type "see you at 5, ok"', UiCall("ui_type", {"text": "see you at 5, ok"})),
    ("open Safari", UiCall("ui_open", {"app": "Safari"})),
    ("open the Slack app", UiCall("ui_open", {"app": "Slack"})),
    ("open chrome", UiCall("ui_open", {"app": "Google Chrome"})),
    ("open visualstudiocode", UiCall("ui_open", {"app": "Visual Studio Code"})),
    ("open github.com", ToolCall("open_url", {"url": "github.com"})),
    ("open https://github.com/trending", ToolCall("open_url", {"url": "https://github.com/trending"})),
    ("open youtube dot com", ToolCall("open_url", {"url": "youtube.com"})),
])
def test_matches(text, expected):
    assert instant.match(text) == expected


@pytest.mark.parametrize("text", [
    "open the Atlas deck and add a slide",   # a task: and
    "open the Atlas deck",                  # no app called that: Claude finds the deck
    "open my mail from Anna",
    "open a new window",
    "open Notes and write down milk",
    "open Safari, then search for flights",
    "type a reply to Anna",                # reads like a task
    "type hello to Anna",
    "type hello, world",                   # punctuation: quote it to type it
    "press send",                          # not a key: Claude finds the Send button (and asks)
    "press the button that says OK",
    "scroll down to the comments",
    "scroll down 99",
    "again",                               # no scroll just before
    "a little more",
    "zoom in on the chart",
    "next",                                # Spotify's next is an existing rule, not a tab
    "go to the last tab",
    "open file:///etc/passwd",
])
def test_normal_requests_do_not_match(text):
    assert not isinstance(instant.match(text), UiCall)
    assert not (isinstance(instant.match(text), ToolCall) and instant.match(text).name == "open_url")


def test_existing_rules_still_win_their_phrases():
    assert instant.match("next song") == ToolCall("spotify_control", {"action": "next"})
    assert instant.match("stop") == "stop"
    assert instant.match("pause") == ToolCall("spotify_control", {"action": "pause"})


def test_again_and_a_little_more_repeat_the_last_scroll_within_15_s():
    instant.remember_scroll("down", 6, now=100.0)
    assert instant.match("again", now=110.0) == UiCall("ui_scroll", {"direction": "down", "amount": 6})
    assert instant.match("a little more", now=110.0) == UiCall("ui_scroll", {"direction": "down", "amount": 3})
    assert instant.match("keep scrolling", now=114.0) == UiCall("ui_scroll", {"direction": "down", "amount": 6})
    assert instant.match("again", now=116.0) is None            # too late: Claude decides what "again" means
    instant.remember_scroll("up", 1, now=200.0)
    assert instant.match("a little bit more", now=201.0) == UiCall("ui_scroll", {"direction": "up", "amount": 1})


def test_installed_app_is_exact_never_a_near_match():
    assert instant.installed_app("safari", APPS) == "Safari"
    assert instant.installed_app("Safar", APPS) is None
    assert instant.installed_app("Atlas deck", APPS) is None


def test_run_ui_acts_in_the_app_in_front_and_remembers_scrolls(monkeypatch):
    done = []
    monkeypatch.setattr(uiax, "frontmost", lambda: (object(), "Google Chrome"))
    monkeypatch.setattr(uiax, "scroll", lambda d, n, i=None, app_name=None: done.append(("scroll", d, n, app_name))
                        or "Scrolled.")
    monkeypatch.setattr(uiax, "type_keys", lambda k, app=None: done.append(("key", k, app)) or f"Pressed {k}.")
    monkeypatch.setattr(uiax, "type_text", lambda t, app=None: done.append(("type", t, app)) or "Typed.")
    monkeypatch.setattr(uiax, "open_app", lambda a, w="": done.append(("open", a)) or f"{a} is open.")
    instant.run_ui(UiCall("ui_scroll", {"direction": "down", "amount": 5}))
    instant.run_ui(UiCall("ui_key", {"keys": "ctrl+tab"}))
    instant.run_ui(UiCall("ui_type", {"text": "hi"}))
    instant.run_ui(UiCall("ui_open", {"app": "Safari"}))
    assert done == [("scroll", "down", 5, "Google Chrome"), ("key", "ctrl+tab", "Google Chrome"),
                    ("type", "hi", "Google Chrome"), ("open", "Safari")]
    assert instant.match("again") == UiCall("ui_scroll", {"direction": "down", "amount": 5})


def test_run_ui_never_types_a_hidden_secret(monkeypatch):
    monkeypatch.setattr(uiax, "frontmost", lambda: (object(), "Notes"))
    monkeypatch.setattr(uiax, "type_text", lambda t, app=None: pytest.fail("typed a secret"))
    assert "never type" in instant.run_ui(UiCall("ui_type", {"text": "[SECRET_1]"}))


def test_return_in_a_chat_app_still_asks_and_elsewhere_does_not(monkeypatch):
    monkeypatch.setattr(uiax, "running_app", lambda name=None: (None, name or "Slack"))
    monkeypatch.setattr(uiax, "_fields_summary", lambda app, el: "")
    monkeypatch.setattr(uiax, "_focused_el", lambda app: None)
    assert ui_ask("ui_key", {"keys": "return", "app": "Slack"})
    assert ui_ask("ui_key", {"keys": "cmd+return", "app": "Microsoft Outlook"})
    assert ui_ask("ui_key", {"keys": "return", "app": "Notes"}) is None
    assert ui_ask("ui_key", {"keys": "ctrl+tab", "app": "Slack"}) is None


class FakeConv:
    def __init__(self, yes):
        self.yes, self.asked, self.said = yes, [], []

    def ask(self, q):
        self.asked.append(str(q))
        return self.yes

    def say(self, t):
        self.said.append(t)


@pytest.mark.parametrize("yes", [True, False])
def test_assistant_asks_before_a_risky_instant_step(monkeypatch, yes):
    import types

    from samantha import assistant as A

    done = []
    monkeypatch.setattr(uiax, "frontmost", lambda: (object(), "Slack"))
    monkeypatch.setattr(uiax, "running_app", lambda name=None: (None, name or "Slack"))
    monkeypatch.setattr(uiax, "_fields_summary", lambda app, el: "")
    monkeypatch.setattr(uiax, "_focused_el", lambda app: None)
    monkeypatch.setattr(uiax, "type_keys", lambda k, app=None: done.append((k, app)) or f"Pressed {k}.")
    fake = types.SimpleNamespace(conv=FakeConv(yes))
    A.Assistant.run_ui(fake, UiCall("ui_key", {"keys": "return"}))
    assert fake.conv.asked and "Slack" in fake.conv.asked[0]
    assert done == ([("return", "Slack")] if yes else [])


def test_assistant_does_an_ordinary_step_without_asking(monkeypatch):
    import types

    from samantha import assistant as A

    done = []
    monkeypatch.setattr(uiax, "frontmost", lambda: (object(), "Google Chrome"))
    monkeypatch.setattr(uiax, "type_keys", lambda k, app=None: done.append((k, app)) or f"Pressed {k}.")
    fake = types.SimpleNamespace(conv=FakeConv(False))
    A.Assistant.run_ui(fake, UiCall("ui_key", {"keys": "ctrl+tab"}))
    assert fake.conv.asked == [] and done == [("ctrl+tab", "Google Chrome")]
