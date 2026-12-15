"""The user's tag on every message: "Sent by Samantha (Alex's assistant)"."""
import asyncio

from samantha import signoff, uiax
from samantha.agent_core import Gate, readback, tag_message

TAG = "Sent by Samantha (Alex's assistant)"


def setup_function():
    signoff.new_request("send Ola a message")


def test_tag_text_and_placement():
    assert signoff.TAG == TAG
    assert signoff.add("On my way") == f"On my way\n{TAG}"
    assert signoff.add("Hi Ola,\nSee you Friday.", email=True) == f"Hi Ola,\nSee you Friday.\n\n{TAG}"
    once = signoff.add("Hi")
    assert signoff.add(once) == once  # never twice
    assert signoff.add("Hi\nsent by Samantha (Alex’s assistant)") == "Hi\nsent by Samantha (Alex’s assistant)"


def test_no_tag_for_one_request():
    signoff.new_request("send Ola on my way, no tag")
    assert signoff.add("On my way") == "On my way"
    signoff.new_request("message Ola uten tag")
    assert signoff.skipped()
    signoff.new_request("message Ola on my way")
    assert not signoff.skipped()


def test_send_tools_get_the_tag_and_the_readback_says_it():
    inp = {"channel_id": "D123", "text": "Running late"}
    assert tag_message("mcp__claude_ai_Slack__slack_send_message", inp)
    assert inp["text"] == f"Running late\n{TAG}"
    assert TAG in readback("mcp__claude_ai_Slack__slack_send_message", inp)
    mail = {"to": ["ola@example.com"], "subject": "Friday", "body": "See you"}
    tag_message("mcp__gmail__send_message", mail)
    assert mail["body"] == f"See you\n\n{TAG}"
    agent = {"session_id": "x", "message": "run the tests"}
    assert not tag_message("mcp__samantha__message_claude_session", agent)  # not for coding agents
    assert agent["message"] == "run the tests"
    search = {"query": "lunch"}
    assert not tag_message("mcp__claude_ai_Slack__slack_search_public", search)


def test_gate_refuses_an_app_send_without_the_tag(monkeypatch):
    g = Gate(confirm=lambda q: True)
    monkeypatch.setattr(uiax, "risk", lambda tool, inp: 'Send this from Slack? Message to Ola: "On my way".')
    ok, why = asyncio.run(g.decide("mcp__samantha__ui_click", {"id": 3}))
    assert not ok and TAG in why
    monkeypatch.setattr(uiax, "risk", lambda tool, inp: f'Send this from Slack? Message to Ola: "On my way {TAG}".')
    ok, why = asyncio.run(g.decide("mcp__samantha__ui_click", {"id": 3}))
    assert ok  # confirm() said yes
    signoff.new_request("tell Ola on my way, no tag")
    monkeypatch.setattr(uiax, "risk", lambda tool, inp: 'Send this from Slack? Message to Ola: "On my way".')
    ok, _ = asyncio.run(g.decide("mcp__samantha__ui_click", {"id": 4}))
    assert ok
