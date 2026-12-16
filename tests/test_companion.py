"""The companion: its states over time, the flight and trail, the shake, Reduce Motion, where it rests."""
import pytest

from samantha import companion as C

SCREEN = (0.0, 0.0, 1440.0, 900.0)


def test_hidden_when_idle_and_by_the_pointer_when_listening():
    m = C.Model()
    assert not m.frame(0)["visible"]
    m.set_state("listening", 0.0, pointer=(500, 400), screen=SCREEN)
    f = m.frame(0.0)
    assert f["visible"] and f["point"] == (518, 420) and f["animating"]  # the bars move while she listens


def test_rest_stays_on_screen_and_goes_left_at_the_right_edge():
    x, y = C.rest((1435, 895), SCREEN)
    assert x < 1435 and y <= 900 - C.SIZE / 2


def test_working_flies_to_the_target_with_a_trail_then_lands():
    m = C.Model()
    m.set_state("thinking", 0.0, pointer=(100, 100), screen=SCREEN)
    m.work_at((900, 500), 1.0)
    mid = m.frame(1.0 + m.flight.duration / 2)
    assert mid["state"] == "working" and mid["trail"] and mid["animating"]
    assert mid["point"][1] < 500 and mid["point"] != (900, 500)
    end = m.frame(1.0 + m.flight.duration + 0.01)
    assert end["point"] == (900, 500) and end["trail"] == [] and not end["animating"]


def test_the_flight_arcs_up_the_screen():
    f = C.Flight.plan((0, 500), (800, 500), 0.0)
    assert f.control[1] < 500
    assert f.at(0.0) == (0, 500) and f.at(f.duration) == (800, 500)
    assert 0.22 <= f.duration <= 0.7


def test_trail_dots_fade_and_shrink():
    f = C.Flight.plan((0, 0), (1000, 0), 0.0)
    dots = f.trail(f.duration * 0.6)
    assert len(dots) > 3
    assert all(a[1] >= b[1] and a[2] >= b[2] for a, b in zip(dots, dots[1:]))


def test_reduce_motion_jumps_without_trail_or_shake():
    m = C.Model(reduce_motion=True)
    m.set_state("thinking", 0.0, pointer=(100, 100), screen=SCREEN)
    m.work_at((900, 500), 1.0)
    f = m.frame(1.01)
    assert f["point"] == (900, 500) and f["trail"] == []
    m.set_state("error", 2.0, text="That didn't work")
    assert m.frame(2.05)["point"] == (900, 500)


def test_error_shakes_once_and_shows_its_words():
    m = C.Model()
    m.work_at((300, 300), 0.0)
    m.set_state("error", 1.0, text="That step didn't work")
    xs = [m.frame(1.0 + t)["point"][0] for t in (0.03, 0.09, 0.15)]
    assert any(x != 300 for x in xs)
    assert m.frame(1.0 + C.SHAKE_S + 0.01)["point"] == (300, 300)
    assert m.frame(1.1)["text"] == "That step didn't work"
    assert not m.frame(1.0 + C.ERROR_S + 0.1)["visible"]


def test_paused_and_done():
    m = C.Model()
    m.work_at((300, 300), 0.0)
    m.set_state("paused", 1.0, text="You took over")
    assert m.frame(1.5)["state"] == "paused"
    m.work_at((320, 300), 1.8)
    m.set_state("done", 2.0)
    assert m.frame(2.5)["state"] == "done"
    assert not m.frame(2.0 + C.DONE_S + 0.1)["visible"]


def test_ready_after_only_listening_is_not_done():
    m = C.Model()
    m.set_state("listening", 0.0, pointer=(10, 10), screen=SCREEN)
    m.set_state("done", 1.0)
    assert m.state == "idle" and not m.frame(1.1)["visible"]


def test_unknown_state_and_long_text():
    with pytest.raises(ValueError):
        C.Model().set_state("dancing", 0.0)
    assert len(C.short("x" * 100)) == C.MAX_TEXT


def test_menu_states_map_to_companion_states():
    assert C.menu_state("listening") == "listening"
    assert C.menu_state("thinking") == "thinking"
    assert C.menu_state("ready") == "done"
    assert C.menu_state("speaking") is None


def test_without_a_main_loop_calls_do_nothing():
    C.set_state("thinking")
    C.work_at(1, 2)
    C.set_state("idle")


def test_uiax_marks_where_it_acts_even_in_background(monkeypatch):
    from samantha import uiax

    seen = []
    monkeypatch.setattr(C, "work_at", lambda x, y: seen.append((x, y)))
    monkeypatch.setattr(uiax, "background", lambda: True)
    uiax._show(None, pt=(120.0, 80.0))
    assert seen == [(120.0, 80.0)]
