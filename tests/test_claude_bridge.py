"""Claude Code bridge, tested with a fake SDK client (no Claude Code process is started)."""

import asyncio
import csv

import pytest

pytest.importorskip("claude_agent_sdk")

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock  # noqa: E402

from samantha import claude_bridge as cb  # noqa: E402
from samantha.llm import Brain, direct_claude_request  # noqa: E402
from samantha.tools import ToolCall, dispatch, macos  # noqa: E402
from samantha.tools import claude as claude_tool  # noqa: E402
from samantha.tools.macos import ActionError  # noqa: E402
from samantha.tools.media import spotify_uri  # noqa: E402


@pytest.fixture(autouse=True)
def dry_run(monkeypatch):
    monkeypatch.setattr(macos, "DRY_RUN", True)
    macos.EXECUTED.clear()


class FakeSDKClient:
    """Scripted ClaudeSDKClient. tool_uses are pushed through the bridge's permission hook."""

    def __init__(self, bridge_ref, tool_uses=(), result="Done.", cost=0.0123):
        self.bridge_ref, self.tool_uses, self.result, self.cost = bridge_ref, list(tool_uses), result, cost
        self.queries, self.decisions, self.interrupted = [], [], False

    async def connect(self):
        pass

    async def query(self, text):
        self.queries.append(text)

    async def receive_response(self):
        bridge = self.bridge_ref[0]
        for name, args in self.tool_uses:
            out = await bridge._pre_tool_hook({"tool_name": name, "tool_input": args}, "tu_1", None)
            self.decisions.append((name, out["hookSpecificOutput"]["permissionDecision"]))
        yield AssistantMessage(content=[TextBlock("Working on it.")], model="fake")
        yield ResultMessage(subtype="success", duration_ms=10, duration_api_ms=5, is_error=False, num_turns=2,
                            session_id="s1", total_cost_usd=self.cost, result=self.result)

    async def interrupt(self):
        self.interrupted = True


def make_bridge(tmp_path, **fake):
    ref = []
    client = None

    def factory(_):
        nonlocal client
        client = FakeSDKClient(ref, **fake)
        return client

    bridge = cb.ClaudeBridge({"timeout_s": 10}, log_dir=tmp_path, client_factory=factory)
    ref.append(bridge)
    return bridge, (lambda: client)


# -- permissions ----------------------------------------------------------------
@pytest.mark.parametrize("name,ok", [
    ("Read", True), ("WebSearch", True), ("WebFetch", True),
    ("mcp__claude_ai_Slack__slack_read_channel", True),
    ("mcp__claude_ai_Slack__slack_search_users", True),
    ("mcp__claude_ai_Google_Calendar__list_events", True),
    ("mcp__claude_ai_Slack__slack_send_message", False),
    ("mcp__claude_ai_Gmail__send_email", False),
    ("mcp__superset__sessions_send", False),
    ("mcp__claude_ai_Linear__save_issue", False),
    ("Bash", False), ("Edit", False), ("Write", False),
    ("mcp__samantha__set_volume", True), ("mcp__samantha__spotify_play_uri", True),
    ("mcp__samantha__list_claude_sessions", True),
    ("mcp__samantha__quit_app", False), ("mcp__samantha__message_claude_session", False),
])
def test_is_read_only(name, ok):
    assert cb.is_read_only(name) is ok


def test_describe_action_reads_back_recipient_and_text():
    q = cb.describe_action("mcp__claude_ai_Slack__slack_send_message",
                           {"channel_id": "D123 Ola", "text": "I'm running ten minutes late"})
    assert q == 'Slack: send message, to D123 Ola: "I\'m running ten minutes late". Should I do it?'


def test_read_only_tool_runs_without_asking(tmp_path):
    asked = []
    bridge, client = make_bridge(tmp_path, tool_uses=[("WebSearch", {"query": "weather oslo"})])
    reply = bridge.ask("weather in oslo", confirm=lambda q: asked.append(q) or True)
    assert asked == [] and client().decisions == [("WebSearch", "allow")]
    assert reply.text == "Done." and reply.tools == ["WebSearch"]


def test_slack_send_asks_and_no_means_deny(tmp_path):
    asked = []
    send = ("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "Ola", "text": "late"})
    bridge, client = make_bridge(tmp_path, tool_uses=[send], result="Cancelled.")
    reply = bridge.ask("tell Ola I'm late", confirm=lambda q: asked.append(q) or False)
    assert len(asked) == 1 and "Slack" in asked[0] and "late" in asked[0]
    assert client().decisions == [("mcp__claude_ai_Slack__slack_send_message", "deny")]
    assert reply.denied == ["mcp__claude_ai_Slack__slack_send_message"]


def test_slack_send_yes_allows_and_is_not_asked_twice(tmp_path):
    asked = []
    send = ("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "Ola", "text": "late"})
    bridge, client = make_bridge(tmp_path, tool_uses=[send])
    bridge.ask("tell Ola I'm late", confirm=lambda q: asked.append(q) or True)
    assert client().decisions == [("mcp__claude_ai_Slack__slack_send_message", "allow")]
    # The SDK's permission callback for the same call doesn't ask again.
    res = asyncio.run_coroutine_threadsafe(bridge._can_use_tool(*send, None), bridge.loop).result(5)
    assert res.behavior == "allow" and len(asked) == 1


def test_dry_run_denies_writes_without_asking(tmp_path):
    asked = []
    bridge, client = make_bridge(tmp_path, tool_uses=[("Bash", {"command": "rm -rf ~/x"})])
    bridge.dry_run = True
    bridge.ask("delete x", confirm=lambda q: asked.append(q) or True)
    assert asked == [] and client().decisions == [("Bash", "deny")]


def test_cost_and_duration_are_logged(tmp_path):
    bridge, _ = make_bridge(tmp_path, result="It will be 3 degrees and cloudy.", cost=0.0421)
    reply = bridge.ask("weather in oslo tomorrow", confirm=lambda q: False)
    assert reply.cost_usd == pytest.approx(0.0421) and reply.turns == 2
    rows = list(csv.DictReader((tmp_path / "claude.csv").open()))
    assert rows[-1]["request"] == "weather in oslo tomorrow" and rows[-1]["cost_usd"] == "0.0421"
    assert rows[-1]["reply"] == "It will be 3 degrees and cloudy."


def test_slack_ids_are_spoken_as_words():
    q = cb.describe_action("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "U0BCDQMAZF1", "text": "hi"})
    assert q == 'Slack: send message, to a direct message: "hi". Should I do it?'
    q = cb.describe_action("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "C0123ABCD9", "text": "hi"})
    assert "to a Slack channel" in q


def test_spoken_strips_markdown_and_links():
    out = cb.spoken("**Done!** Sent it to [Ola](https://slack.com/x). See https://a.b/c\n- item")
    assert out == "Done! Sent it to Ola. See item"


# -- Spotify --------------------------------------------------------------------
@pytest.mark.parametrize("value,uri", [
    ("spotify:track:0VjIjW4GlUZAMYd2vXMi3b", "spotify:track:0VjIjW4GlUZAMYd2vXMi3b"),
    ("https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b?si=abc", "spotify:track:0VjIjW4GlUZAMYd2vXMi3b"),
    ("https://open.spotify.com/intl-de/album/4yP0hdKOZPNshxUOjY0cZj", "spotify:album:4yP0hdKOZPNshxUOjY0cZj"),
])
def test_spotify_uri_ok(value, uri):
    assert spotify_uri(value) == uri


@pytest.mark.parametrize("bad", ["spotify:track:short", "https://evil.com/track/0VjIjW4GlUZAMYd2vXMi3b",
                                 'spotify:track:0VjIjW4GlUZAMYd2vXMi3b" & do shell script "x', ""])
def test_spotify_uri_rejects(bad):
    with pytest.raises(ActionError):
        spotify_uri(bad)


def test_play_song_goes_to_claude(monkeypatch):
    seen = []
    monkeypatch.setattr(claude_tool, "HANDLER", lambda r: seen.append(r) or "Playing Blinding Lights.")
    out = dispatch(ToolCall("spotify_control", {"action": "play", "query": "Blinding Lights"}))
    assert out.result == "Playing Blinding Lights." and seen == ["Play Blinding Lights on Spotify"]


# -- routing --------------------------------------------------------------------
@pytest.mark.parametrize("text,rest", [
    ("Claude, summarize my unread Slack messages", "summarize my unread Slack messages"),
    ("ask Claude to check my calendar", "check my calendar"),
    ("claude what's new in globex", "what's new in globex"),
    ("open Claude", None), ("set the volume to 30", None),
])
def test_direct_claude_request(text, rest):
    assert direct_claude_request(text) == rest


def test_claude_prefix_skips_local_model(monkeypatch):
    from test_llm import CFG, FakeClient

    monkeypatch.setattr(claude_tool, "HANDLER", lambda r: f"Claude did: {r}")
    client = FakeClient()  # no scripted responses: any local model call would fail
    res = Brain(CFG, client).respond("Claude, check my calendar")
    assert client.calls == [] and res.reply == "Claude did: check my calendar"


def test_ask_claude_unconnected():
    assert "dry run" in dispatch(ToolCall("ask_claude", {"request": "x"})).result.lower()


# -- Claude Code sessions -------------------------------------------------------
SESSIONS = [
    {"id": "3908485f", "sessionId": "3908485f-d594", "kind": "background", "state": "blocked",
     "name": "Fix Rewardful affiliate tracking", "cwd": "/Users/x/.superset/worktrees/Globex/flossy-mandolin"},
    {"pid": 1, "sessionId": "62f68f9a-d85c", "kind": "interactive", "status": "idle",
     "name": "brainstorming", "cwd": "/Users/x/.paradev/worktrees/acme/brainstorm"},
]


def test_message_background_session_by_repo_name():
    ran = []
    out = cb.message_session("globex", "run the tests", SESSIONS, run=lambda *a, **k: ran.append((a, k)))
    assert ran[0][0][0][1:] == ["--bg", "--resume", "3908485f-d594", "run the tests"]
    assert ran[0][1]["cwd"].endswith("flossy-mandolin") and "Sent" in out


def test_interactive_session_is_not_messaged():
    ran = []
    out = cb.message_session("brainstorm", "hi", SESSIONS, run=lambda *a, **k: ran.append(a))
    assert ran == [] and "terminal" in out


def test_unknown_session_lists_options():
    out = cb.message_session("nope", "hi", SESSIONS, run=lambda *a, **k: None)
    assert "No single session" in out and "brainstorming" in out
