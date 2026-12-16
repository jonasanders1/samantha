"""Remote workers: read-only, and a query can't run anything on the other machine."""
from orbit import remote_workers as rw


def test_label():
    assert rw._label("-home-u--paradev-worktrees-Acme-per-pt-1-fix") == "Acme per-pt-1-fix"


def test_query_is_quoted_for_the_remote_shell(monkeypatch):
    seen = {}

    def fake_run(cmd, timeout=40, stdin=None):
        seen["cmd"] = cmd
        return "[]"

    monkeypatch.setattr(rw, "_run", fake_run)
    rw._remote("vm", "read", "x; rm -rf ~")
    assert seen["cmd"][-1] == "python3 - read 'x; rm -rf ~' 24.0"


def test_remote_script_only_reads():
    import re

    for word in ("remove(", "unlink", "rmtree", "write(", ', "w"', '"push"', '"commit"', '"checkout"', '"reset"'):
        assert word not in rw.REMOTE
    assert set(re.findall(r'g\("([a-z-]+)"', rw.REMOTE)) == {"status", "log", "rev-parse"}


def test_messaging_a_vm_session_always_asks_and_reads_back():
    from orbit.agent_core import Gate, readback

    name = "mcp__orbit__message_remote_session"
    inp = {"session": "pt-1", "message": "Push when the tests pass"}
    assert not Gate(confirm=lambda q: True).auto(name, inp)
    said = readback(name, inp)
    assert "a Claude session on your VM" in said and "Push when the tests pass" in said


def test_resumed_turn_cannot_publish(monkeypatch):
    sent = {}
    monkeypatch.setattr(rw, "hosts", lambda: [{"id": "h", "name": "vm", "ssh": True}])
    monkeypatch.setattr(rw, "_remote", lambda *a, **k: [{"name": "x-worktrees-Acme-pt-1", "cwd": "/w", "branch": "b",
                                                          "session_id": "s1", "running": False}])
    monkeypatch.setattr(rw, "_run", lambda cmd, timeout=40, stdin=None: sent.setdefault("cmd", cmd) and "started")
    monkeypatch.setattr(rw, "_log_sent", lambda e: sent.setdefault("log", e))
    out = rw.send("pt-1", "hi; rm -rf ~")
    remote = sent["cmd"][-1]
    assert "--resume s1" in remote and "'hi; rm -rf ~'" in remote
    assert "'Bash(git push:*)'" in remote and "'Bash(gh pr merge:*)'" in remote
    assert sent["log"]["message"] == "hi; rm -rf ~" and out.startswith("Sent.")


def test_ambiguous_session_sends_nothing(monkeypatch):
    monkeypatch.setattr(rw, "hosts", lambda: [{"id": "h", "name": "vm", "ssh": True}])
    monkeypatch.setattr(rw, "_remote", lambda *a, **k: [{"name": "a-pt-1"}, {"name": "b-pt-1"}])
    monkeypatch.setattr(rw, "_run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    assert "nothing sent" in rw.send("pt-1", "hi")


def test_long_message_to_a_coding_session_is_summed_up_aloud(monkeypatch):
    from orbit import language
    from orbit.agent_core import Gate

    name = "mcp__plugin_paradev_paradev__terminals_send"
    body = ("The owner approved: all four laughs (7a-7d) sound great, keep all of them. Please finish: make sure "
            "everything is committed, fetch and rebase on origin/main if needed, run the full test suite and "
            "scripts/check_private.py --all, and if both pass, push with git push origin HEAD:main.")
    inp = {"text": body}
    monkeypatch.setattr(language, "gist", lambda text: "You approved all four laughs. Finish up and push to main")
    q = Gate(confirm=lambda q: True, who="Task filler").question(name, inp)
    assert q == "Task filler: To the session: You approved all four laughs. Finish up and push to main. Send it?"
    assert q.details == body                       # the exact text is on the card
    assert "word for word" in q.explain and body in q.explain  # and said in full on "what is it?"


def test_summary_falls_back_to_the_first_sentence_and_short_or_human_messages_stay_word_for_word():
    from orbit.agent_core import readback

    long = "Ship it now. " + "Then run every check you can find and report back. " * 5
    said = readback("mcp__plugin_paradev_paradev__terminals_send", {"text": long}, brief=True)
    assert said == "To the session: Ship it now. The rest is on screen. Send it?"
    short = readback("mcp__plugin_paradev_paradev__terminals_send", {"text": "Push when green"}, brief=True)
    assert 'word for word: "Push when green"' in short
    slack = readback("mcp__claude_ai_Slack__send_message", {"channel": "Ola", "text": long}, brief=True)
    assert "word for word" in slack
