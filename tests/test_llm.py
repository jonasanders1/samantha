"""The brain, tested against a fake Ollama client that replays scripted streams."""

import pytest

from samantha.llm import Brain, SentenceStream, clean_for_speech, looks_multi_action, parse_text_tool_calls
from samantha.tools import ToolCall, macos

CFG = {"model": "nemotron-3-nano:4b", "temperature": 0.6, "think": False, "keep_alive": -1,
       "max_tool_rounds": 3, "history_turns": 2, "direct_tool_replies": True}


def chunk(content="", tool_calls=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in tool_calls]
    return {"message": msg, "done": False}


class FakeClient:
    def __init__(self, *responses, reject_think=False):
        self.responses = list(responses)
        self.calls = []
        self.reject_think = reject_think

    def chat(self, **kw):
        self.calls.append(kw)
        if self.reject_think and "think" in kw:
            raise RuntimeError('"nemotron" does not support thinking')
        return iter(self.responses.pop(0))


@pytest.fixture(autouse=True)
def dry_run(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", True)
    macos.EXECUTED.clear()


def test_plain_answer_streams_sentences():
    client = FakeClient([chunk("Why did the "), chunk("Mac cross the road? "), chunk("To get to the **other** side.")])
    spoken = []
    res = Brain(CFG, client).respond("tell me a joke", on_sentence=spoken.append)
    assert spoken == ["Why did the Mac cross the road?", "To get to the other side."]
    assert res.reply == "Why did the Mac cross the road? To get to the other side."
    assert res.tool_calls == []
    kw = client.calls[0]
    assert kw["options"]["temperature"] == 0.6 and kw["think"] is False and kw["keep_alive"] == -1
    assert kw["messages"][0]["role"] == "system" and len(kw["tools"]) >= 8


def test_tool_call_with_direct_reply():
    client = FakeClient([chunk(tool_calls=[("set_volume", {"level": 30})])])
    spoken = []
    Brain(CFG, client).respond("volume 30", on_sentence=spoken.append)
    assert len(client.calls) == 1  # no second model call
    assert spoken == ["Volume set to 30."]
    assert macos.EXECUTED[0][2].startswith("set volume output volume 30")


def test_tool_error_goes_back_to_model():
    client = FakeClient(
        [chunk(tool_calls=[("set_volume", {"level": 300})])],
        [chunk("Sorry, the volume only goes up to 100.")],
    )
    res = Brain(CFG, client).respond("volume 300")
    assert len(client.calls) == 2
    tool_msg = client.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and "at most 100" in tool_msg["content"]
    assert res.reply == "Sorry, the volume only goes up to 100."


def test_without_direct_replies_model_phrases_result():
    client = FakeClient([chunk(tool_calls=[("get_time_or_date", {})])], [chunk("It's ten past three.")])
    res = Brain({**CFG, "direct_tool_replies": False}, client).respond("time?")
    assert res.reply == "It's ten past three." and len(client.calls) == 2


def test_text_tool_call_fallback_is_not_spoken():
    raw = '<tool_call>{"name": "open_url", "arguments": {"url": "youtube.com"}}</tool_call>'
    client = FakeClient([chunk(raw[:20]), chunk(raw[20:])])
    spoken = []
    res = Brain(CFG, client).respond("open youtube", on_sentence=spoken.append)
    assert res.tool_calls[0].name == "open_url"
    assert spoken == ["Opened youtube.com."]
    assert macos.EXECUTED == [["open", "https://youtube.com"]]


def test_confirmation_denied(monkeypatch):
    import samantha.tools.apps as apps

    monkeypatch.setattr(apps, "installed_apps", lambda: {"spotify": "Spotify"})
    client = FakeClient([chunk(tool_calls=[("quit_app", {"name": "spotify"})])])
    asked = []
    res = Brain(CFG, client).respond("quit spotify", confirm=lambda q: asked.append(q) or False)
    assert asked == ["Do you want me to quit Spotify?"]
    assert macos.EXECUTED == []
    assert "cancelled" in res.reply


def test_confirmation_accepted(monkeypatch):
    import samantha.tools.apps as apps

    monkeypatch.setattr(apps, "installed_apps", lambda: {"spotify": "Spotify"})
    client = FakeClient([chunk(tool_calls=[("quit_app", {"name": "spotify"})])])
    res = Brain(CFG, client).respond("quit spotify", confirm=lambda q: True)
    assert res.reply == "Quit Spotify." and len(macos.EXECUTED) == 1


def test_think_param_fallback():
    client = FakeClient([chunk("Hello.")], reject_think=True)
    brain = Brain(CFG, client)
    assert brain.respond("hi").reply == "Hello."
    assert "think" not in client.calls[-1]
    client.responses.append([chunk("Again.")])
    brain.respond("hi")
    assert "think" not in client.calls[-1]  # remembered


def test_history_is_bounded():
    client = FakeClient(*[[chunk(f"Reply {i}.")] for i in range(5)])
    brain = Brain(CFG, client)
    for i in range(5):
        brain.respond(f"msg {i}")
    users = [m for m in brain.history if m["role"] == "user"]
    assert 1 <= len(users) <= 2  # history_turns: 2, trimmed back to half when exceeded
    assert brain.history[-2]["content"] == "msg 4"


def test_tool_loop_is_capped():
    looping = [[chunk(tool_calls=[("set_volume", {"level": 990 + i})])] for i in range(4)]  # invalid, all different
    client = FakeClient(*looping)
    res = Brain({**CFG, "max_tool_rounds": 3}, client).respond("loop")
    assert len(client.calls) == 4 and res.reply


def test_empty_reply_gets_fallback():
    spoken = []
    res = Brain(CFG, FakeClient([chunk("")])).respond("...", on_sentence=spoken.append)
    assert res.reply == spoken[0] == "Sorry, I didn't catch that."


def test_ollama_object_chunks():
    """The real ollama client yields pydantic objects, not dicts."""
    from ollama import ChatResponse, Message

    tc = Message.ToolCall(function=Message.ToolCall.Function(name="get_time_or_date", arguments={}))
    stream = [ChatResponse(model="m", message=Message(role="assistant", content="", tool_calls=[tc]))]
    res = Brain(CFG, FakeClient(stream)).respond("time")
    assert res.tool_calls[0].name == "get_time_or_date" and res.reply.startswith("It is")


def test_clean_for_speech():
    assert clean_for_speech("**Bold** and `code` and [link](http://x) <think>hmm</think>") == "Bold and code and link"


def test_sentence_stream_holds_json():
    out = []
    s = SentenceStream(out.append)
    for t in ['{"name": "x". ', "More. "]:
        s.feed(t)
    s.flush()
    assert out == []


def test_parse_text_tool_calls_plain_json():
    calls = parse_text_tool_calls('{"name": "set_volume", "parameters": {"level": 5}}')
    assert calls[0].name == "set_volume" and calls[0].arguments == {"level": 5}
    assert parse_text_tool_calls("just words") == []


def test_history_keeps_tool_calls():
    """Without the tool call in history the model learns to answer actions in plain text."""
    client = FakeClient([chunk(tool_calls=[("set_volume", {"level": 30})])], [chunk("Hi.")])
    brain = Brain(CFG, client)
    brain.respond("volume 30")
    roles = [m["role"] for m in brain.history]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert brain.history[1]["tool_calls"][0]["function"]["name"] == "set_volume"
    brain.respond("hello")
    sent = client.calls[-1]["messages"]
    assert any(m.get("tool_calls") for m in sent)  # earlier tool call is sent back to the model



# -- multi-action commands ---------------------------------------------------
def test_multi_action_runs_both_tools():
    client = FakeClient(
        [chunk(tool_calls=[("open_app", {"name": "Safari"})])],
        [chunk(tool_calls=[("open_url", {"url": "youtube.com"})])],
        [chunk("I opened Safari and YouTube.")],  # wrap-up text is not spoken
    )
    spoken = []
    res = Brain(CFG, client).respond("open safari and go to youtube.com", on_sentence=spoken.append)
    assert [c.name for c in res.tool_calls] == ["open_app", "open_url"]
    assert len(macos.EXECUTED) == 2
    assert res.reply == "Opened Safari. Opened youtube.com."
    assert spoken == ["Opened Safari.", "Opened youtube.com."]
    assert len(client.calls) == 3


def test_parallel_tool_calls_in_one_round():
    client = FakeClient(
        [chunk(tool_calls=[("set_volume", {"level": 20}), ("toggle_dark_mode", {"mode": "on"})])],
        [chunk("Done.")],
    )
    res = Brain(CFG, client).respond("set the volume to 20 and turn on dark mode")
    assert [c.name for c in res.tool_calls] == ["set_volume", "toggle_dark_mode"]
    assert res.reply == "Volume set to 20. Dark mode changed."


def test_single_action_makes_one_model_call():
    client = FakeClient([chunk(tool_calls=[("set_volume", {"level": 30})])])
    res = Brain(CFG, client).respond("set the volume to 30")
    assert len(client.calls) == 1 and res.reply == "Volume set to 30."


@pytest.mark.parametrize("text,calls,multi", [
    ("search for salt and pepper", [ToolCall("search_web", {"query": "salt and pepper"})], False),
    ("make a note called groceries with milk and eggs",
     [ToolCall("create_note", {"title": "groceries", "body": "milk and eggs"})], False),
    ("play simon and garfunkel", [ToolCall("spotify_control", {"action": "play", "query": "simon and garfunkel"})], False),
    ("open safari and then go to youtube.com", [ToolCall("open_app", {"name": "Safari"})], True),
    ("pause the music, and make a note called call mom", [ToolCall("spotify_control", {"action": "pause"})], True),
    ("set the volume to 30", [ToolCall("set_volume", {"level": 30})], False),
])
def test_looks_multi_action(text, calls, multi):
    assert looks_multi_action(text, calls) is multi


def test_search_with_and_is_single_call():
    client = FakeClient([chunk(tool_calls=[("search_web", {"query": "salt and pepper"})])])
    Brain(CFG, client).respond("search for salt and pepper")
    assert len(client.calls) == 1


def test_identical_call_is_not_run_twice():
    same = [chunk(tool_calls=[("open_app", {"name": "Safari"})])]
    client = FakeClient(same, same, same, same)
    res = Brain(CFG, client).respond("open safari and open safari")
    assert len(macos.EXECUTED) == 1 and len(res.tool_calls) == 1
    assert len(client.calls) == 2  # stops as soon as the model only repeats itself


def test_keep_warm_only_when_idle():
    calls = []

    class C:
        def chat(self, **kw):
            calls.append(kw["messages"][-1]["content"])
            return iter(())

    b = Brain(CFG, C())
    assert not b.keep_warm(90)  # just used
    b.last_used -= 100
    assert b.keep_warm(90) and calls == ["hi", "hello there"]
    assert not b.keep_warm(90)
