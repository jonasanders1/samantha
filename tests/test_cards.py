"""Result cards: tables become tiles or tidy grids, stage bars parse, dates are short, headlines split off."""
from datetime import date

from samantha import cards
from samantha.panel import split_report


def test_blocks_find_tables_stages_and_text():
    md = "Intro text.\n\n::stages Deep=1h 32m; Light=4h 41m\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\nAfter."
    kinds = [k for k, _ in cards.blocks(md)]
    assert kinds == ["md", "stages", "table", "md"]
    assert cards.blocks(md)[1][1] == [("Deep", "1h 32m"), ("Light", "4h 41m")]
    assert cards.blocks(md)[2][1] == (["A", "B"], [["1", "2"]])


def test_one_row_tables_and_label_value_tables_become_tiles():
    assert cards.is_tiles(["Score", "Total"], [["90 · excellent", "8h 17m"]])
    assert cards.is_tiles(["", "Value"], [["VO2 max", "52.1"], ["Training status", "productive"]])
    assert not cards.is_tiles(["Night", "Score"], [["a", "1"], ["b", "2"]])
    assert cards.tiles(["Score", "Total"], [["90 · excellent", "8h 17m"]]) == [
        ("Score", "90", "excellent"), ("Total", "8h 17m", "")]
    assert cards.tiles(["", "Value"], [["Training readiness", "71 (moderate)"]]) == [
        ("Training readiness", "71", "moderate")]


def test_short_dates():
    t = date(2026, 12, 14)
    assert cards.short_date("2026-12-14", t) == "Mon 14 Dec"
    assert cards.short_date("2026-12-13 07:30:00", t) == "Sun 13 Dec 07:30"
    assert cards.short_date("2025-01-02", t) == "Thu 2 Jan 2025"
    assert cards.short_date("not a date", t) == "not a date"


def test_headline_splits_from_a_table_or_chart():
    assert split_report("Slept 8h 17m · score 90\n\n::stages Deep=1h") == ("Slept 8h 17m · score 90", "::stages Deep=1h")
    assert split_report("7 open issues\n\n| A |\n|---|\n| 1 |")[0] == "7 open issues"
    assert split_report("Done. The rest here.") == ("Done.", "The rest here.")


def test_cards_render_without_errors():
    from samantha import panel

    p = panel.Panel()
    p.info("Garmin · Sleep", "Slept 8h 17m · score 90, excellent\n\n::stages Deep=1h 32m; Light=4h 41m; REM=1h 49m; "
           "Awake=15m\n\n| Sleep score | Total sleep |\n|---|---|\n| 90 · excellent | 8h 17m |")
    p.info("Linear", "3 issues.\n\n| ID | Title | State | Priority | Assignee | Updated | Estimate |\n"
           "|---|---|---|---|---|---|---|\n| SKR-142 | Word export drops footnotes | In Progress | Urgent | Alex | "
           "2026-12-13 | 3 |")
    p.win.orderOut_(None)
