from samantha.live import LiveFeed, friendly, stable_prefix


def feed():
    seen = []
    return LiveFeed(on_change=seen.append), seen


def test_stable_prefix():
    assert stable_prefix("make a play list", "make a playlist with") == 2
    assert stable_prefix("", "hello") == 0
    assert stable_prefix("Hello, there", "hello there you") == 2


def test_listening_partials_mark_new_words_unstable():
    f, seen = feed()
    f.listening()
    f.partial("make a play")
    f.partial("make a playlist with calm")
    assert f.state.mode == "listening" and f.state.you == "make a playlist with calm"
    assert f.state.stable_words == 2
    assert seen[-1] is f.state


def test_partial_ignored_after_listening():
    f, _ = feed()
    f.listening()
    f.heard("play some music")
    f.partial("something else")
    assert f.state.you == "play some music" and f.state.mode == "thinking"


def test_full_turn():
    f, _ = feed()
    f.listening()
    f.heard("play calm piano")
    assert f.state.status == "Thinking…"
    f.tool("mcp__spotify__spotify_playlist")
    assert f.state.status == "Making the playlist…"
    f.sentence("Done.")
    f.sentence("It's playing.")
    assert f.state.mode == "responding" and f.state.reply == ["Done.", "It's playing."]
    f.tool("Bash")  # tools after she started talking don't change the window
    assert f.state.mode == "responding"
    f.done()
    assert f.state.finished > 0


def test_news_while_idle_opens_the_window():
    f, _ = feed()
    f.sentence("Acme deck is done.")
    assert f.state.mode == "responding" and f.state.you == ""
    f.idle()
    assert f.state.finished > 0


def test_idle_does_not_end_a_turn():
    f, _ = feed()
    f.listening()
    f.heard("what's the weather")
    f.sentence("It's sunny.")
    f.idle()  # pause between sentences while the guard still works
    assert f.state.finished == 0


def test_question_keeps_the_request_and_resumes():
    f, _ = feed()
    f.listening()
    f.heard("send Per the notes")
    f.waiting("Should I send Per an email?")
    assert f.state.mode == "waiting" and f.state.you == "send Per the notes"
    f.sentence("Should I send Per an email?")  # the spoken question doesn't become a reply
    assert f.state.reply == []
    f.listening()  # the owner taps and says yes
    f.partial("yes")
    f.resume("Going ahead…")
    assert f.state.mode == "thinking" and f.state.you == "send Per the notes"


def test_disabled_feed_tracks_state_but_draws_nothing():
    seen = []
    f = LiveFeed(on_change=seen.append, enabled=False)
    f.listening()
    assert seen == [] and f.state.mode == "listening"


def test_friendly_fallback():
    assert friendly("mcp__x__do_something_odd") == "Using X…"
    assert friendly("mcp__1abe686d-dc13-4069-b050-048dda670cd6__exec") == "On it…"   # no raw ids
    assert friendly("mcp__claude_ai_Slack__slack_read_channel") == "Looking in Slack…"
    assert friendly("mcp__claude_ai_Slack__slack_send_message") == "Getting the message ready…"


def test_effort_and_tool_follow_the_turn():
    from samantha.live import LiveFeed, tool_label

    feed = LiveFeed()
    feed.heard("check my mail and calendar")
    assert feed.state.effort == "easy" and feed.state.steps == 0
    feed.tool("mcp__claude_ai_Gmail__search_threads")
    assert feed.state.effort == "normal" and feed.state.tool == "Gmail · search threads"
    feed.tool("mcp__claude_ai_Google_Calendar__list_events")
    feed.tool("mcp__samantha__ui_click")
    assert feed.state.effort == "hard" and feed.state.steps == 3 and feed.state.tool == "Mac · ui click"
    feed.sentence("Done.")
    feed.done()
    assert feed.state.tool == ""
    assert tool_label("WebSearch") == "Web search"


def test_background_question_after_a_turn_does_not_flash_and_fade():
    """A background task's yes/no question after the last turn ended: the window must not inherit that turn's
    old "finished" time (the panel faded it on the next tick), nor show the old request."""
    f, _ = feed()
    f.listening()
    f.heard("check my parcels in the background")
    f.sentence("I've started that.")
    f.done()
    assert f.state.finished
    f.waiting("The task parcels wants to run a command. Is that okay?")
    assert f.state.mode == "waiting" and f.state.finished == 0.0
    assert f.state.you == "" and f.state.reply == []
    f.resume("Going ahead…")
    assert f.state.mode == "thinking" and f.state.finished > 0  # lingers, then fades: no turn will end it


def test_question_during_a_turn_keeps_the_request():
    f, _ = feed()
    f.listening()
    f.heard("delete the test folder")
    f.waiting("I want to delete something. Is that okay?")
    assert f.state.you == "delete the test folder" and f.state.finished == 0.0
    f.resume("Going ahead…")
    assert f.state.mode == "thinking" and f.state.finished == 0.0


def test_news_after_a_finished_turn_starts_fresh():
    f, _ = feed()
    f.listening()
    f.heard("what's the weather")
    f.sentence("Sunny.")
    f.done()
    f.sentence("Parcels check is done.")
    assert f.state.you == "" and f.state.reply == ["Parcels check is done."] and f.state.finished == 0.0
    f.idle()
    assert f.state.finished > 0


import re  # noqa: E402

import pytest  # noqa: E402


@pytest.mark.parametrize("tool,text", [
    ("mcp__samantha__spotify_playlist", "Making the playlist…"),
    ("mcp__paper__add_slide", "Making it in Paper…"),
    ("mcp__paper__get_deck", "Looking in Paper…"),
    ("mcp__claude_ai_Gmail__search_threads", "Checking your mail…"),
    ("mcp__samantha__ui_click", "Working on your Mac…"),
    ("mcp__samantha__start_task", "Starting a background task…"),
])
def test_status_is_one_calm_line_without_tool_names(tool, text):
    s = friendly(tool)
    assert s == text
    assert "·" not in s and "_" not in s and "mcp" not in s.lower()
    words = re.findall(r"\w+", s.lower())
    assert len(words) == len(set(words))          # no repeated words


def test_status_belongs_to_the_current_request():
    feed = LiveFeed()
    feed.heard("make a playlist")
    feed.tool("mcp__samantha__spotify_playlist")
    feed.done()
    feed.listening()
    feed.heard("make the Acme deck")
    assert feed.state.status == "Thinking…" and feed.state.tool == "" and feed.state.steps == 0
    feed.tool("mcp__paper__add_slide")
    assert feed.state.status == "Making it in Paper…"
