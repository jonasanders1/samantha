"""Background and watch modes (samantha.uiax): switching, double Esc, the touch pause and the spoken note."""
import time

import pytest

from samantha import config as config_mod
from samantha import uiax


@pytest.fixture(autouse=True)
def _reset():
    yield
    uiax._mode[0] = "background"
    uiax._abort_until[0] = 0.0
    uiax._drive_until[0] = 0.0
    uiax._touched[0] = 0.0
    uiax._esc_at[0] = 0.0
    uiax._notes.clear()


def test_modes_switch_by_name_and_synonyms(monkeypatch):
    monkeypatch.setattr(uiax, "_start_touch_watch", lambda: None)
    assert uiax.mode() == "background"
    assert uiax.set_mode("show me").startswith("Watch mode")
    assert not uiax.background()
    assert uiax.set_mode("background").startswith("Background mode")
    assert uiax.set_mode("sideways").startswith("Unknown")
    assert uiax.mode() == "background"


def test_esc_stops_only_when_pressed_twice():
    uiax._last_action[0] = time.monotonic()  # a UI action is running
    uiax._last_post[0] = 0.0
    assert uiax.stop_key(esc=True) is False
    assert uiax.stop_key(esc=True) is True
    with pytest.raises(uiax.Stopped, match="Esc twice"):
        uiax._check_abort()


def test_shortcut_stops_at_once():
    uiax._last_action[0] = time.monotonic()
    uiax._last_post[0] = 0.0
    assert uiax.stop_key(esc=False) is True


def test_touch_pauses_her_while_she_drives_the_real_mouse(monkeypatch):
    monkeypatch.setattr(uiax, "_start_touch_watch", lambda: None)
    uiax._drive()
    uiax._check_abort()  # nothing touched yet
    uiax._touched[0] = time.monotonic() + 0.001
    with pytest.raises(uiax.Stopped, match="Paused"):
        uiax._check_abort()
    with pytest.raises(uiax.Stopped, match="Paused"):  # and right after, too (the model's next call)
        uiax._check_abort()


def test_touch_doesnt_pause_background_work(monkeypatch):
    monkeypatch.setattr(uiax, "_start_touch_watch", lambda: None)
    uiax._touched[0] = time.monotonic() + 1  # the user keeps working in their own app
    uiax._check_abort()


def test_touches_from_before_she_started_dont_count(monkeypatch):
    monkeypatch.setattr(uiax, "_start_touch_watch", lambda: None)
    uiax._touched[0] = time.monotonic()
    time.sleep(0.01)
    uiax.set_mode("watch")
    uiax._check_abort()


def test_a_note_is_said_once():
    uiax._note("TextEdit had to come to the front")
    uiax._note("TextEdit had to come to the front")
    assert uiax.take_notes() == "TextEdit had to come to the front"
    assert uiax.take_notes() == ""


def test_save_value_rewrites_one_setting(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("agent:\n  ui_model: haiku\n  ui_mode: background\nstt:\n  x: 1\n")
    monkeypatch.setattr(config_mod, "ROOT", tmp_path)
    config_mod.save_value("agent", "ui_mode", "watch")
    assert (tmp_path / "config.yaml").read_text() == "agent:\n  ui_model: haiku\n  ui_mode: watch\nstt:\n  x: 1\n"
    config_mod.save_value("stt", "y", 2)
    assert "stt:\n  y: 2\n  x: 1\n" in (tmp_path / "config.yaml").read_text()


def test_marker_sits_centred_on_the_point():
    from samantha import marker

    assert marker.cocoa_origin(100, 50, 1000) == (100 - marker.SIZE / 2, 950 - marker.SIZE / 2)
