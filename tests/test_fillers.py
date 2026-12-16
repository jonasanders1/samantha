import asyncio

from orbit import fillers
from orbit.claude_bridge import spoken

CHUCKLE = fillers.VOICED["chuckle"]


def test_tags_never_reach_the_screen():
    assert fillers.plain("[chuckle] fair enough.") == "Fair enough."
    assert fillers.plain("That's on me [laugh] honestly.") == "That's on me honestly."
    assert fillers.plain("Done [sigh].") == "Done."
    assert fillers.plain("[Clear  Throat], right.") == "Right."
    assert fillers.plain(f"{CHUCKLE} fair enough.") == "Fair enough."
    md = "**Done**\n\n- one [chuckle] item\n- two"
    assert fillers.plain(md) == "**Done**\n\n- one item\n- two"  # markdown on the card keeps its lines
    assert fillers.plain("A list [1] and [note] stay.") == "A list [1] and [note] stay."


def test_spoken_drops_tags_or_keeps_them_as_markers():
    assert spoken("[chuckle] Fair enough.") == "Fair enough."  # was "chuckle Fair enough."
    assert spoken("[chuckle] Fair enough.", keep_tags=True) == f"{CHUCKLE} Fair enough."
    assert spoken("[sigh] Fine.", keep_tags=True) == "Fine."  # tags that don't render well are dropped


def test_each_voice_gets_what_it_can_say():
    s = f"{CHUCKLE} fair enough."
    assert fillers.for_voice(s, tags=True) == "[chuckle] fair enough."
    assert fillers.for_voice(s, tags=False) == "Fair enough."  # Kokoro, the system voice, `say`
    assert fillers.for_voice("Hm, fair enough.", tags=False) == "Hm, fair enough."  # fillers read fine anywhere
    # a tag typed in someone's message is read as a word, never performed
    assert fillers.for_voice("Send to Ola: that was funny [laugh].", tags=True) == "Send to Ola: that was funny laugh."


def test_at_most_one_per_answer():
    v = fillers.Limiter()
    assert v.voice("Hm, that's a bold pick.") == "Hm, that's a bold pick."
    assert v.voice(f"Honestly {CHUCKLE} I like it.") == "Honestly I like it."
    assert v.voice("Hmm, maybe.") == "Maybe."
    v = fillers.Limiter()
    assert v.voice(f"Hm, {CHUCKLE} that's a bold pick {CHUCKLE} wow.") == f"Hm, that's a bold pick wow."


def test_ordinary_words_are_not_fillers():
    v = fillers.Limiter()
    assert v.voice("Oh, nice.") == "Oh, nice."
    assert v.voice("Well, sure.") == "Well, sure."
    assert not v.used
    assert v.voice("Hm, fair.") == "Hm, fair."


def test_no_fillers_in_serious_sentences():
    cases = ["Hm, you have 3 meetings tomorrow.", f"{CHUCKLE} that didn't work, sorry.",
             "Hm, should I send it to Ola?", f"{CHUCKLE} I'll delete the old branch.",
             'Hm, it says "running late".', "Um, it's two degrees and windy.", "Hm, the error is in the login."]
    for s in cases:
        out = fillers.Limiter().voice(s)
        assert CHUCKLE not in out and not out.lower().startswith(("hm", "um")), out
        assert out[0].isupper()


def test_a_number_word_in_casual_talk_is_fine():
    assert fillers.Limiter().voice("Hm, that playlist is three breakups.") == "Hm, that playlist is three breakups."


def test_serious_mode_keeps_none():
    v = fillers.Limiter(allowed=False)
    assert v.voice("Hm, nice pick.") == "Nice pick."
    assert v.voice(f"{CHUCKLE} nice pick.") == "Nice pick."


def test_a_lone_tag_is_dropped_and_does_not_use_the_one():
    v = fillers.Limiter()
    assert v.voice(CHUCKLE) == ""
    assert not v.used


class _Client:
    def __init__(self, text):
        self.text = text

    async def query(self, prompt):
        pass

    async def receive_response(self):
        from claude_agent_sdk import AssistantMessage, TextBlock

        yield AssistantMessage(content=[TextBlock(self.text)], model="x")


def test_stream_turn_voices_one_and_shows_none():
    from orbit.agent_core import stream_turn

    said = []
    res = asyncio.run(stream_turn(_Client("[chuckle] Bold choice. Hm, very bold [laugh]."), "hi", on_sentence=said.append))
    assert said == [f"{CHUCKLE} Bold choice.", "Very bold."]
    assert res.sentences == ["Bold choice.", "Very bold."]
    assert "[" not in res.raw and "[" not in res.text and CHUCKLE not in res.raw
    said.clear()
    asyncio.run(stream_turn(_Client("[chuckle] Bold choice."), "hi", on_sentence=said.append, extras=False))
    assert said == ["Bold choice."]


def _speaker(engine, model):
    import threading

    from orbit.tts import Speaker

    sp = Speaker.__new__(Speaker)
    sp.cfg, sp.engine = {"model": model}, engine
    sp.history, sp._gen, sp._pending = [], 0, 0
    sp._lock, sp._idle = threading.Lock(), threading.Event()
    sp.queued = []
    sp._text_q = type("Q", (), {"put": lambda self, x: sp.queued.append(x)})()
    return sp


def test_speaker_keeps_tags_for_chatterbox_turbo_only(tmp_path):
    from orbit import transcript

    transcript.setup(tmp_path / "t.log")
    try:
        turbo = _speaker("mlx", "mlx-community/chatterbox-turbo-8bit")
        turbo.speak(f"{CHUCKLE} fair enough.")
        assert turbo.queued == [(0, "[chuckle] fair enough.", "Fair enough.")]  # (gen, voice gets, screen shows)
        assert turbo.history[-1][1] == "Fair enough."
        for engine, model in (("kokoro", "mlx-community/Kokoro-82M-bf16"), ("system", None), ("say", None),
                              ("mlx", "mlx-community/chatterbox-8bit")):
            sp = _speaker(engine, model)
            sp.speak(f"{CHUCKLE} fair enough.")
            assert sp.queued == [(0, "Fair enough.", "Fair enough.")], engine
        sp = _speaker("mlx", "mlx-community/chatterbox-turbo-8bit")
        sp.speak(CHUCKLE)
        assert sp.queued == []
    finally:
        transcript.setup(None)
    log = (tmp_path / "t.log").read_text()
    assert "Orbit: Fair enough." in log and "chuckle" not in log and CHUCKLE not in log
