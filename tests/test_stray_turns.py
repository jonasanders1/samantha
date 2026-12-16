"""A turn nobody asked for (a background subagent reporting back) must not become the answer to the next request."""
import asyncio

import anyio
import pytest

from orbit.agent_core import Gate, drain_stale, stream_turn


def _assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "model": "m",
                                             "content": [{"type": "text", "text": text}]}}


def _result():
    return {"type": "result", "subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False,
            "num_turns": 1, "session_id": "s", "total_cost_usd": 0.0}


class FakeQuery:
    def __init__(self):
        self.send, self._message_receive = anyio.create_memory_object_stream(100)


class FakeClient:
    """Stands in for ClaudeSDKClient with its real message stream; each query gets one queued reply."""

    def __init__(self, replies):
        self._query = FakeQuery()
        self.replies = list(replies)
        self.interrupted = 0

    def push(self, *msgs):
        for m in msgs:
            self._query.send.send_nowait(m)

    async def query(self, prompt):
        self.push(_assistant(self.replies.pop(0)), _result())

    async def interrupt(self):
        self.interrupted += 1
        self.push(_result())

    async def receive_response(self):
        from claude_agent_sdk._internal.message_parser import parse_message
        from claude_agent_sdk import ResultMessage

        async for data in self._query._message_receive:
            m = parse_message(data)
            yield m
            if isinstance(m, ResultMessage):
                return


def test_a_finished_stray_turn_is_dropped_before_the_next_request():
    async def go():
        c = FakeClient(["It's you, as a kid."])
        c.push(_assistant("Still nothing in the recycle bin."), _result())  # the subagent's report, answered
        logs = []
        assert await drain_stale(c, log=logs.append) == 2
        assert "recycle bin" in logs[0]
        res = await stream_turn(c, "who is this?")
        return res, c
    res, c = asyncio.run(go())
    assert res.text == "It's you, as a kid."
    assert c.interrupted == 0


def test_a_stray_turn_still_running_is_stopped():
    async def go():
        c = FakeClient(["Called it."])
        c.push(_assistant("Checking the recycle bin now."))  # no result yet: it's still going
        res = await stream_turn(c, "its me")
        return res, c
    res, c = asyncio.run(go())
    assert res.text == "Called it."
    assert c.interrupted == 1


def test_no_stray_messages_means_nothing_is_dropped():
    async def go():
        return await drain_stale(FakeClient([]), log=lambda m: None)
    assert asyncio.run(go()) == 0


@pytest.mark.parametrize("who,ok", [("", False), ("Task Research", True)])
def test_background_runs_are_refused_in_the_conversation_only(who, ok):
    g = Gate(confirm=lambda q: True, who=who)
    allowed, why = asyncio.run(g.decide("Agent", {"prompt": "x", "run_in_background": True}))
    assert allowed is ok
    if not ok:
        assert "start_task" in why

