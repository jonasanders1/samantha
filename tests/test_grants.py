"""Standing permissions: a yes is remembered for the kind of step, except sending, deleting and paying."""
import asyncio

from samantha import grants
from samantha.agent_core import Gate


def run(gate, tool, inp):
    return asyncio.run(gate.decide(tool, inp))[0]


def test_a_yes_is_remembered_across_gates_and_restarts():
    asked = []
    g = Gate(confirm=lambda q: asked.append(q) or True)
    cmd = {"command": "osascript -e 'tell application \"Finder\" to activate'"}
    assert run(g, "Bash", cmd) and len(asked) == 1
    g2 = Gate(confirm=lambda q: asked.append(q) or True)  # a new session, or after a restart
    assert run(g2, "Bash", {"command": "osascript -e 'tell application \"Notes\" to activate'"})
    assert len(asked) == 1
    assert "Bash: osascript" in grants.load()


def test_sends_deletes_and_money_always_ask():
    asked = []
    cases = [("Bash", {"command": "osascript -e 'tell application \"Messages\" to send \"hi\" to buddy \"x\"'"}),
             ("Bash", {"command": "rm old.txt"}),
             ("Bash", {"command": "curl -X POST https://hooks.example/x -d '{}'"}),
             ("mcp__claude_ai_Gmail__send_message", {"to": "a@b.c", "body": "hi"}),
             ("mcp__shop__create_order", {"item": "x"}),
             ("mcp__drive__trash_file", {"id": "1"})]
    for tool, inp in cases:
        for _ in range(2):  # a fresh gate each time: the same call within 30 s counts as one question
            run(Gate(confirm=lambda q: asked.append(q) or True), tool, inp)
    assert len(asked) == 2 * len(cases)
    assert grants.load() == {}


def test_a_no_is_not_remembered_and_revoke_works():
    g = Gate(confirm=lambda q: False)
    assert not run(g, "Bash", {"command": "brew install jq"})
    assert grants.load() == {}
    g = Gate(confirm=lambda q: True)
    assert run(g, "Bash", {"command": "brew install jq"})
    assert "Bash: brew install" in grants.load()
    assert "brew" in grants.describe()
    assert "ask again" in grants.revoke("brew install")
    assert grants.load() == {}


def test_kinds_of_steps():
    assert grants.key("Edit", {"file_path": "/a/b/c.py"}) == "Edit in /a/b"
    assert grants.key("Bash", {"command": "cd /x && git commit -m hi"}) == "Bash: git commit"
    assert grants.key("Bash", {"command": "FOO=1 ls -la"}) == "Bash: ls"
    assert grants.key("mcp__samantha__ui_click", {}, 'Press "Save" in Notes (title: x)?') == 'In apps: Press "Save" in Notes'
    assert grants.always_asks("mcp__samantha__ui_click", {}, 'Press "Send" in Slack?')
    assert grants.always_asks("mcp__samantha__ui_click", {}, 'Press "Slett" in Mail?')
    assert not grants.always_asks("mcp__samantha__ui_click", {}, 'Press "Save" in Notes?')


def test_norwegian_drafts_are_read_back_in_english():
    from samantha import language
    from samantha.agent_core import readback

    assert language.is_norwegian("Hei pappa, jeg kommer hjem på fredag. Ses!")
    assert not language.is_norwegian("Hi Dad, I'll be home on Friday. See you!")
    q = readback("mcp__claude_ai_Slack__send_message", {"channel": "Kjetil", "text": "Hei pappa, jeg kommer på fredag"})
    assert "in Norwegian" in q and "Hei pappa" not in q
    said = language.spoken("Hei pappa, jeg kommer på fredag", translate=lambda t: "Hi Dad, I'm coming on Friday")
    assert said == 'in Norwegian. In English it says: "Hi Dad, I\'m coming on Friday"'
    assert language.spoken("See you at 5") == 'word for word: "See you at 5"'
