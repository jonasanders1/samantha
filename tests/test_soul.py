from samantha import soul
from samantha.guard import guard_system_prompt


def test_spoken_modes():
    assert soul.spoken_mode("Be serious") == "serious"
    assert soul.spoken_mode("Samantha, have fun.") == "playful"
    assert soul.spoken_mode("okay, back to normal") == "balanced"
    assert soul.spoken_mode("be serious about the budget numbers") is None
    assert soul.spoken_mode("what's normal for a cat to eat") is None


def test_mode_sticks_and_defaults():
    acfg = {}
    soul._STATE["mode"] = None
    assert soul.mode(acfg) == "balanced"
    soul.set_mode(acfg, "serious")
    assert soul.mode(acfg) == "serious" and soul.mode_line(acfg) == "<personality>serious</personality>"
    soul._STATE["mode"] = None


def test_soul_is_off_unless_enabled():
    assert not soul.enabled({})
    assert "Read the room" not in guard_system_prompt()
    assert "Read the room" in guard_system_prompt(True)


def test_soul_stays_small():
    assert len(soul.text().split()) < 400
