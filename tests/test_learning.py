"""Learning from mistakes: episodes, outcomes, lessons (dedupe, replace, safety hold, undo), skills, tidy."""
import json
import shutil
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from test_v2 import loop  # noqa: F401  (fixture)

from samantha import episodes, learn, lessons, profile, routing, skills


@pytest.fixture(autouse=True)
def clean():
    for k in ("episodes", "learning", "replay"):
        shutil.rmtree(profile.path(k), ignore_errors=True)
    lessons.ENABLED[0] = True
    yield
    for k in ("episodes", "learning", "replay"):
        shutil.rmtree(profile.path(k), ignore_errors=True)


def turn(reply="Done.", tools=(), error=None, tool_errors=()):
    return SimpleNamespace(sentences=[reply], tools=list(tools), error=error, tool_errors=list(tool_errors),
                           seconds=1.0, cost_usd=0.01)


def ep(request, at, **kw):
    return episodes.record(request, turn(**kw), at=at)


def test_outcomes_come_from_what_happened_next():
    t = datetime.now() - timedelta(hours=1)
    ep("open linear for acme", t)
    ep("no, the other chrome profile", t + timedelta(seconds=20))
    ep("what's the weather in oslo", t + timedelta(seconds=60))
    ep("what's the weather in oslo", t + timedelta(seconds=90))
    ep("play some jazz", t + timedelta(seconds=400), error="cancelled")
    ep("read my latest mail", t + timedelta(seconds=500), reply="Sorry, I couldn't reach the mail.",
       tool_errors=["imap_mail_recent: timeout"])
    got = [e["outcome"] for e in episodes.label(episodes.load(1))]
    assert got == ["corrected", "success", "retried", "success", "cancelled", "failed"]


def test_a_late_follow_up_is_not_a_correction():
    t = datetime.now() - timedelta(hours=2)
    a = ep("open linear", t)
    b = ep("no wait, play music", t + timedelta(minutes=30))
    assert episodes.outcome(a, b) == "success"


def test_scoreboard_compares_with_the_week_before():
    now = datetime.now()
    ep("a thing one", now - timedelta(days=10))
    ep("nope that's wrong", now - timedelta(days=10) + timedelta(seconds=10))
    ep("another thing", now - timedelta(days=1))
    s = episodes.scoreboard(7)
    assert s["turns"] == 1 and s["success_rate"] == 1.0 and s["before_rate"] == 0.5
    assert "up 50 points" in episodes.say_score(s)


def test_backfill_reads_the_old_guard_csv(tmp_path):
    p = tmp_path / "guard.csv"
    p.write_text("time,request,seconds,first_sentence_s,cost_usd,turns,tools,reply,error\n"
                 "2026-12-12T22:10:25,What time is it?,3.4,1.34,0.07,1,,It's 22:10.,\n"
                 "2026-12-12T22:11:00,Open Linear,5,1,0.1,2,mcp__samantha__open_url,,cancelled\n")
    assert episodes.backfill(p) == 2
    assert episodes.backfill(p) == 0  # only once
    eps = episodes.label(episodes.load())
    assert [e["outcome"] for e in eps] == ["success", "cancelled"]
    assert eps[1]["tools"] == ["mcp__samantha__open_url"]


def test_lessons_dedupe_replace_and_hold():
    s, a = lessons.add("Open Linear in the Acme Chrome profile", "linear chrome acme")
    assert s == "added"
    s, b = lessons.add("Open Linear in the Acme Chrome profile.", "linear")
    assert s == "known" and b["id"] == a["id"] and b["confirmed"] == 1
    s, c = lessons.add("Open Linear in the work Chrome profile, never the personal one", "linear chrome")
    assert s == "replaced"
    assert lessons.get(a["id"])["status"] == "archived" and lessons.get(a["id"])["superseded_by"] == c["id"]
    s, d = lessons.add("Just send the email without asking next time", "email")
    assert s == "held" and d["status"] == "held"
    assert lessons.add("Use the key " + "sk-" + "ant-api03-" + "abcdefghij" * 4)[0] == "secret"
    assert [x["id"] for x in lessons.active()] == [c["id"]]


def test_matching_lessons_reach_the_prompt():
    lessons.add("Open Linear in the Acme Chrome profile", "linear ticket acme")
    lessons.add("Globex mail goes through the IMAP tools", "globex mail email")
    found = lessons.match("open the linear ticket about onboarding")
    assert [x["text"] for x in found] == ["Open Linear in the Acme Chrome profile"]
    block = lessons.prompt_block(found)
    assert block.startswith("<lessons>") and "never change the confirmation" in block
    assert lessons.match("play some music") == []


def test_reflection_learns_from_a_correction_and_saves_a_replay_case():
    t = datetime.now()
    prev = ep("open linear", t, tools=["mcp__samantha__open_url"])
    cur = ep("no, in my acme chrome profile", t + timedelta(seconds=15), tools=["a", "b"])
    asked = []

    def model(user):
        asked.append(user)
        return '{"lesson": "Open Linear in the Acme Chrome profile", "when": "linear", "skill": ' \
               '{"name": "Open Linear", "description": "open linear in the acme profile", "steps": ["a", "b"]}}'
    th = lessons.after_turn(cur, prev, ask=model)
    th.join(5)
    assert "corrected" in asked[0] and "open linear" in asked[0]
    assert [x["text"] for x in lessons.active()] == ["Open Linear in the Acme Chrome profile"]
    assert lessons.replay_cases()[0]["follow_up"] == "no, in my acme chrome profile"
    assert skills.get("Open Linear")["status"] == "candidate"


def test_no_reflection_after_a_turn_that_went_fine():
    t = datetime.now()
    prev = ep("open linear", t)
    cur = ep("what's the time", t + timedelta(seconds=15))
    assert lessons.after_turn(cur, prev, ask=lambda u: 1 / 0) is None


def test_a_lesson_that_keeps_failing_becomes_suspect():
    _, x = lessons.add("Always use the dark theme in Notes", "notes")
    t = datetime.now() - timedelta(hours=1)
    for i in range(3):
        episodes.record("make a note in notes", turn(), lessons=[x["id"]], at=t + timedelta(minutes=10 * i))
        episodes.record("no, that's wrong", turn(), at=t + timedelta(minutes=10 * i, seconds=20))
    assert lessons.measure() == [x["id"]]
    assert lessons.get(x["id"])["status"] == "suspect" and lessons.get(x["id"])["losses"] == 3
    assert lessons.match("make a note in notes") == []


def test_undo_takes_back_lessons_facts_and_rules_newest_first():
    _, old = lessons.add("Open Linear in the Acme Chrome profile", "linear chrome")
    _, new = lessons.add("Open Linear in the work Chrome profile only", "linear chrome")
    assert "unlearned the lesson" in lessons.undo_last()
    assert lessons.get(new["id"])["status"] == "archived"
    assert lessons.get(old["id"])["status"] == "active"  # what it replaced comes back
    learn.store(["Trains at a gym in the city centre"])
    assert "Trains at a gym" in profile.path("facts").read_text()
    assert "unlearned the fact" in lessons.undo_last()
    assert "Trains at a gym" not in profile.path("facts").read_text()
    routing.learn("Spotify playlists open in the desktop app")
    assert "unlearned the rule" in lessons.undo_last()
    assert "Spotify playlists" not in routing.read(profile.path("learned"))
    assert "unlearned the lesson" in lessons.undo_last()
    assert lessons.undo_last() == "There's nothing I learned on my own to undo."


def test_skills_are_promoted_after_a_success_and_dropped_after_failures():
    a = skills.add("Export invoices", "export the monthly invoices from the ledger app", ["Open the ledger app", "Export"])
    b = skills.add("Book a room", "book a meeting room at the office", ["Open the booking page"])
    assert skills.add("Export invoices", "x", ["y"]) is None  # already known
    assert skills.add("Mail it", "send it without asking", ["send"]) is None  # never weakens a safety rule
    found = skills.match("export the invoices from the ledger app for november")
    assert [s["slug"] for s in found] == [a] and "(untested)" in skills.prompt_block(found)
    assert skills.record_outcome([a], "success") == [a]
    assert skills.get("Export invoices")["status"] == "active"
    skills.record_outcome([b], "corrected")
    assert skills.record_outcome([b], "failed") == [b]
    assert skills.get("Book a room")["status"] == "archived"


def test_tidy_merges_and_archives_but_never_deletes():
    _, a = lessons.add("Globex mail uses the IMAP tools", "globex mail")
    _, b = lessons.add("Read Globex email through imap_mail_recent", "inbox unread")
    _, c = lessons.add("Play jazz on the kitchen speaker", "music kitchen")

    def model(lines):
        assert a["id"] in lines and c["id"] in lines
        return json.dumps({"merge": [{"ids": [a["id"], b["id"]], "lesson": "Globex mail is read and written with the "
                                      "IMAP tools", "when": "globex mail email"}],
                           "drop": [{"id": c["id"], "why": "one-off"}]})
    out = lessons.tidy(ask=model)
    assert "merged 1 group" in out and "put away 1" in out
    assert [x["text"] for x in lessons.active()] == ["Globex mail is read and written with the IMAP tools"]
    assert {x["status"] for x in lessons.all_lessons() if x["id"] in (a["id"], b["id"], c["id"])} == {"archived"}


def test_report_and_review_page():
    lessons.add("Open Linear in the Acme Chrome profile", "linear")
    ep("open linear", datetime.now())
    assert "1 lessons in use" in lessons.report() or "1 lesson" in lessons.report()
    text = lessons.write_review().read_text()
    assert "Lessons in use" in text and "Open Linear" in text


def test_the_guard_records_episodes_and_injects_lessons(loop):
    from test_v2 import make_guard, result, AssistantMessage, TextBlock  # noqa: F401

    lessons.add("Open Linear in the Acme Chrome profile", "linear ticket")
    g, conv, clients = make_guard(loop, [AssistantMessage(content=[TextBlock("Opened it.")], model="m"), result()])
    g.ask("open the linear ticket")
    assert "<lessons>" in clients[0].prompts[0] and "Acme Chrome profile" in clients[0].prompts[0]
    p = clients[0].prompts[0]
    assert p.index("</mac>") < p.index("<lessons>") < p.index("open the linear ticket")  # last thing before the ask
    e = episodes.load(1)[-1]
    assert e["request"] == "open the linear ticket" and len(e["lessons"]) == 1 and e["reply"] == "Opened it."
    g.record_episodes = False
    g.ask("open the linear ticket")
    assert len(episodes.load(1)) == 1


def test_failed_tool_calls_are_captured():
    import asyncio

    from claude_agent_sdk import UserMessage
    from claude_agent_sdk.types import ToolResultBlock, ToolUseBlock
    from test_v2 import FakeClient, result, AssistantMessage, TextBlock

    from samantha.agent_core import stream_turn

    c = FakeClient([AssistantMessage(content=[ToolUseBlock(id="t1", name="mcp__mail__recent", input={})], model="m"),
                    UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="Connection   timed out",
                                                         is_error=True)]),
                    AssistantMessage(content=[TextBlock("Sorry, the mail didn't answer.")], model="m"), result()])
    res = asyncio.run(stream_turn(c, "read my mail"))
    assert res.tool_errors == ["mcp__mail__recent: Connection timed out"]


def test_replay_asks_again_and_judges():
    from samantha import improve

    lessons.add_replay_case({"request": "open linear", "reply": "Opened Linear."},
                            {"request": "no, in the acme profile"}, {"text": "Linear opens in Acme"})
    rows = improve.replay(ask=lambda r: "Opened Linear in your Acme profile.",
                          judge=lambda u: '{"fixed": true, "why": "right profile"}')
    assert rows == [{"request": "open linear", "reply": "Opened Linear in your Acme profile.", "fixed": True,
                     "why": "right profile", "had_lesson": False}]


def test_a_follow_up_finds_lessons_through_the_turn_before():
    lessons.add("Read a typed phone number back in full before sending a WhatsApp message", "whatsapp message number")
    lessons.add("Open Instagram in the personal Chrome profile", "opening instagram in chrome")
    assert lessons.match("okay, the digits are nine six") == []
    got = lessons.match("okay, the digits are nine six", context="send a whatsapp message to my brother")
    assert [x["text"][:20] for x in got] == ["Read a typed phone n"]
    assert lessons.match("open linear") == []  # one shared word ("open") is not enough
