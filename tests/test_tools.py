import pytest

from samantha.tools import TOOLS, ToolCall, dispatch, macos, schemas
from samantha.tools.apps import normalize_url, resolve_app
from samantha.tools.macos import ActionError, applescript_str


@pytest.fixture(autouse=True)
def dry_run(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", True)
    macos.EXECUTED.clear()
    yield


@pytest.fixture
def fake_apps(monkeypatch):
    apps = {n.lower(): n for n in ["Safari", "Notes", "Spotify", "System Settings", "Visual Studio Code",
                                   "Google Chrome", "Finder", "Calculator"]}
    import samantha.tools.apps as apps_mod

    monkeypatch.setattr(apps_mod, "installed_apps", lambda: apps)
    return apps


def test_tool_count_and_schema():
    assert 8 <= len(TOOLS) <= 20  # open_note/open_file/spotify_playlist, read_note/edit_note added for the guard
    for s in schemas():
        fn = s["function"]
        assert fn["description"] and "Example" in fn["description"]
        assert fn["parameters"]["type"] == "object"
        assert set(fn["parameters"]["required"]) <= set(fn["parameters"]["properties"])


def test_schemas_filter():
    assert [s["function"]["name"] for s in schemas(["open_app"])] == ["open_app"]


@pytest.mark.parametrize("spoken,real", [
    ("safari", "Safari"), ("Safari.", "Safari"), ("spotify app", "Spotify"), ("settings", "System Settings"),
    ("vs code", "Visual Studio Code"), ("visualstudiocode", "Visual Studio Code"), ("chrome", "Google Chrome"),
    ("calculater", "Calculator"),
])
def test_resolve_app(fake_apps, spoken, real):
    assert resolve_app(spoken) == real


def test_resolve_app_unknown(fake_apps):
    with pytest.raises(ActionError):
        resolve_app("photoshop")


def test_open_app_runs_open(fake_apps):
    out = dispatch(ToolCall("open_app", {"name": "spotify"}))
    assert out.ok and out.result == "Opened Spotify."
    assert macos.EXECUTED == [["open", "-a", "Spotify"]]


def test_open_unknown_app_is_error_not_exception(fake_apps):
    out = dispatch(ToolCall("open_app", {"name": "photoshop"}))
    assert not out.ok and "couldn't find" in out.result
    assert macos.EXECUTED == []


def test_quit_needs_confirmation(fake_apps):
    out = dispatch(ToolCall("quit_app", {"name": "safari"}))
    assert out.needs_confirmation == "Do you want me to quit Safari?"
    assert macos.EXECUTED == []
    out = dispatch(ToolCall("quit_app", {"name": "safari"}), confirmed=True)
    assert out.ok and macos.EXECUTED[0][:2] == ["osascript", "-e"]
    assert 'tell application "Safari" to quit' in macos.EXECUTED[0][2]


@pytest.mark.parametrize("raw,url", [
    ("youtube.com", "https://youtube.com"), ("github dot com", "https://github.com"),
    ("https://example.org/a?b=1", "https://example.org/a?b=1"), ("Wikipedia.org.", "https://Wikipedia.org"),
])
def test_normalize_url(raw, url):
    assert normalize_url(raw) == url


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "javascript:alert(1)", "hello", "rm -rf ~"])
def test_normalize_url_rejects(bad):
    with pytest.raises(ActionError):
        normalize_url(bad)


def test_search_web_encodes_query():
    from samantha import config

    config.load()
    dispatch(ToolCall("search_web", {"query": "pasta & wine; rm -rf"}))
    assert macos.EXECUTED == [["open", "https://duckduckgo.com/?q=pasta+%26+wine%3B+rm+-rf"]]


@pytest.mark.parametrize("args,ok", [
    ({"level": 30}, True), ({"level": "45"}, True), ({"level": 45.6}, True),
    ({"level": 101}, False), ({"level": -1}, False), ({"level": "loud"}, False), ({}, False), ({"level": True}, False),
])
def test_set_volume_validation(args, ok):
    out = dispatch(ToolCall("set_volume", args))
    assert out.ok is ok
    if ok:
        assert macos.EXECUTED[0][2].startswith("set volume output volume ")


def test_arguments_as_json_string():
    out = dispatch(ToolCall("set_volume", '{"level": 20}'))
    assert out.ok and "20" in macos.EXECUTED[0][2]


def test_unknown_tool():
    out = dispatch(ToolCall("rm_rf", {}))
    assert not out.ok and "Unknown tool" in out.result


def test_extra_argument_names_are_dropped():
    out = dispatch(ToolCall("get_time_or_date", {"format": "long"}))
    assert out.ok and out.result.startswith("It is ")


@pytest.mark.parametrize("mode,value", [("on", "true"), ("OFF", "false"), (None, "not dark mode")])
def test_dark_mode(mode, value):
    out = dispatch(ToolCall("toggle_dark_mode", {"mode": mode} if mode else {}))
    assert out.ok
    assert macos.EXECUTED[0][2].endswith(f"set dark mode to {value}")


def test_dark_mode_bad_enum():
    assert not dispatch(ToolCall("toggle_dark_mode", {"mode": "purple"})).ok


def test_applescript_escaping():
    assert applescript_str('a "quoted" \\ thing') == '"a \\"quoted\\" \\\\ thing"'


def test_create_note_escapes_injection():
    evil = 'x" & (do shell script "rm -rf ~") & "'
    out = dispatch(ToolCall("create_note", {"title": evil, "body": "<b>hi</b>\nline 2"}))
    assert out.ok
    script = macos.EXECUTED[0][2]
    # The quote is escaped for AppleScript and turned into an HTML entity, so it cannot end the string.
    assert '"rm -rf ~"' not in script
    assert "&quot;" in script and "&lt;b&gt;" in script and "<div>line 2</div>" in script


@pytest.mark.parametrize("args,cmd", [
    ({"action": "pause"}, ["osascript", "-e", 'tell application "Spotify" to pause']),
    ({"action": "next"}, ["osascript", "-e", 'tell application "Spotify" to next track']),
    ({"action": "search", "query": "miles davis"}, ["open", "spotify:search:miles%20davis"]),
    ({"action": "play", "query": "jazz"}, ["open", "spotify:search:jazz"]),
])
def test_spotify(args, cmd):
    assert dispatch(ToolCall("spotify_control", args)).ok
    assert macos.EXECUTED[0] == cmd


def test_spotify_search_needs_query():
    assert not dispatch(ToolCall("spotify_control", {"action": "search"})).ok


def test_run_shortcut():
    out = dispatch(ToolCall("run_shortcut", {"name": "Focus Mode"}))
    assert out.ok and macos.EXECUTED == [["shortcuts", "run", "Focus Mode"]]


def test_run_shortcut_checks_list(monkeypatch):
    import samantha.tools.media as media

    monkeypatch.setattr(macos, "DRY_RUN", False)
    monkeypatch.setattr(media, "list_shortcuts", lambda: ["Focus Mode"])
    ran = []
    monkeypatch.setattr(macos, "run", lambda cmd, timeout=10: ran.append(cmd) or "")
    assert dispatch(ToolCall("run_shortcut", {"name": "focus mode"})).ok
    assert ran == [["shortcuts", "run", "Focus Mode"]]
    assert not dispatch(ToolCall("run_shortcut", {"name": "delete everything"})).ok


@pytest.mark.parametrize("minutes,text", [(10, "10 minutes"), (1, "1 minute"), (0.5, "30 seconds"), ("2.5", "2.5 minutes")])
def test_set_timer(minutes, text):
    out = dispatch(ToolCall("set_timer", {"minutes": minutes, "label": "pasta"}))
    assert out.ok and text in out.result and "pasta" in out.result


def test_timer_fires(monkeypatch):
    import samantha.tools.system as system

    heard = []
    monkeypatch.setattr(system, "on_timer_done", heard.append)
    system._timer_fired("tea")
    assert heard == ["Your tea timer is done."]


def test_battery_parsing(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", False)
    sample = ("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1234)\t"
              "76%; discharging; 5:12 remaining present: true")
    monkeypatch.setattr(macos, "run", lambda cmd, timeout=10: sample)
    out = dispatch(ToolCall("get_battery", {}))
    assert out.ok and out.result == "Battery is at 76 percent, discharging, 5:12 remaining."


def test_non_mac_run_raises(monkeypatch):
    import sys

    monkeypatch.setattr(macos, "DRY_RUN", False)
    monkeypatch.setattr(sys, "platform", "linux")
    out = dispatch(ToolCall("set_volume", {"level": 10}))
    assert not out.ok and "macOS" in out.result


@pytest.mark.parametrize("label,said", [
    ("5 minutes", "Timer set for 5 minutes."),
    ("timer", "Timer set for 5 minutes."),
    ("five minute timer", "Timer set for 5 minutes."),
    ("the pasta", "Timer set for 5 minutes for the pasta."),
    ("pasta", "Timer set for 5 minutes for pasta."),
])
def test_timer_label_ignores_duration(label, said):
    out = dispatch(ToolCall("set_timer", {"minutes": 5, "label": label}))
    assert out.result == said
