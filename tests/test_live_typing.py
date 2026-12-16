"""Typing to her looks exactly like talking to her: same font, size, line height and wrapping, no layout shift."""
import time

import pytest

AppKit = pytest.importorskip("AppKit")

from samantha import live_panel as L  # noqa: E402
from samantha.live import LiveFeed  # noqa: E402

SHORT = "Ring Per på 41 22 33 44"
LONG = ("Okay so for the Acme deck I want the cover to be black with the logo in the middle, then a slide about "
        "the team, then one about the market where we compare the three biggest competitors")


@pytest.fixture(scope="module", autouse=True)
def app():
    AppKit.NSApplication.sharedApplication()


def _panel():
    lp = L.LivePanel()
    lp._fade = lambda show: None
    lp.visible = True
    return lp


def _speaking(text):
    lp = _panel()
    feed = LiveFeed(on_change=lp.show)
    feed.listening()
    feed.state.started = time.time()
    feed.partial(text)
    lp.show(feed.state)
    return lp


def _typing(text):
    lp = _panel()
    lp.typing = lp.win.typing = True
    lp.input.setStringValue_(text)
    lp._layout()
    return lp


def _font(attr_string):
    return attr_string.attribute_atIndex_effectiveRange_(AppKit.NSFontAttributeName, 0, None)[0]


def test_one_style_for_spoken_and_typed_words():
    lp = _typing(SHORT)
    assert lp.input.font().pointSize() == L.YOU_SIZE
    assert lp.input.font().fontName() == L.font(L.YOU_SIZE).fontName()
    assert _font(lp.input.placeholderAttributedString()).pointSize() == L.YOU_SIZE
    feed = LiveFeed()
    feed.listening()
    feed.partial(SHORT)
    assert _font(L.you_text(feed.state)).pointSize() == L.YOU_SIZE
    feed.heard(SHORT)                    # sent: still the same size, nothing jumps
    assert _font(L.you_text(feed.state)).pointSize() == L.YOU_SIZE


def test_the_type_box_wraps_instead_of_scrolling_sideways():
    f = L._input_field()
    assert f.cell().wraps() and not f.cell().isScrollable() and not f.cell().usesSingleLineMode()


def test_height_grows_a_line_at_a_time_and_stops_at_the_max():
    one = L.you_height(SHORT)
    assert one == L.YOU_LINE_H
    assert L.you_height(LONG) >= 2 * L.YOU_LINE_H and L.you_height(LONG) % L.YOU_LINE_H == 0
    assert L.you_height(LONG * 5, L.YOU_MAX_LINES) == L.YOU_MAX_LINES * L.YOU_LINE_H


@pytest.mark.parametrize("text", [SHORT, LONG])
def test_no_layout_shift_between_talking_and_typing(text):
    spoken, typed = _speaking(text), _typing(text)
    sf, tf = spoken.you.frame(), typed.input.frame()
    assert (tf.origin.x, tf.origin.y, tf.size.width) == (sf.origin.x, sf.origin.y, sf.size.width)
    # the spoken line carries a caret while listening; the same words take the same lines
    assert tf.size.height == L.you_height(text)
    assert typed.win.frame().size.height == spoken.win.frame().size.height


def test_the_live_window_shows_one_status_line_and_a_quiet_footer():
    lp = _panel()
    feed = LiveFeed(on_change=lp.show)
    feed.listening()
    feed.heard("Make the Acme deck")
    feed.tool("mcp__paper__get_deck")
    feed.tool("mcp__paper__add_slide")
    assert str(lp.her.stringValue()) == "Making it in Paper…"
    assert str(lp.status.stringValue()) == "Working"            # no "· step 2"
