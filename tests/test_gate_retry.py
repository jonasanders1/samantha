"""A retry of a terminal command the user just said yes to isn't asked again; sends and deletes always are."""
import asyncio

from samantha.agent_core import Gate

FIRST = '''osascript <<'EOF'
tell application "TextEdit"
	activate
	make new document with properties {text:"Weekend Heron" & linefeed & "oat milk"}
end tell
EOF'''
RETRY = '''open -a TextEdit; sleep 2; osascript <<'EOF'
tell application "TextEdit"
	activate
	make new document with properties {text:"Weekend Heron" & linefeed & "oat milk"}
	return text of front document
end tell
EOF'''


def run(gate, cmd):
    return asyncio.run(gate.decide("Bash", {"command": cmd}))[0]


def test_retry_of_an_approved_command_is_not_asked_again():
    asked = []
    g = Gate(confirm=lambda q: asked.append(q) or True)
    assert run(g, FIRST) and run(g, RETRY)
    assert len(asked) == 1


def test_a_different_command_is_asked():
    asked = []
    g = Gate(confirm=lambda q: asked.append(q) or True)
    run(g, FIRST)
    run(g, 'osascript -e \'tell application "Finder" to make new folder at desktop\'')
    assert len(asked) == 2


def test_sends_and_deletes_are_asked_every_time():
    send = 'osascript -e \'tell application "Messages" to send "hi" to participant "+4712345678"\''
    for cmd in (send, "rm notes.txt", "trash ~/Desktop/a.txt"):
        asked = []
        g = Gate(confirm=lambda q: asked.append(q) or True)
        run(g, cmd)
        run(g, cmd + " ")
        assert len(asked) == 2, cmd


def test_no_yes_means_no_cover():
    asked = []
    g = Gate(confirm=lambda q: asked.append(q) or False)
    assert not run(g, FIRST) and not run(g, RETRY)
    assert len(asked) == 2
