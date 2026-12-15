"""Result cards: a worker's report split into headline, body, sources (spoken part not repeated)."""
from samantha.report import parse

FLAT = ("The Acme inbox has nothing from customers in the last 3 days. Everything is test traffic. Spoken summary: "
        "Nothing real needs your attention. Everything is test orders. Details: No customer mail since Dec 12. "
        "I read the main mailbox. I didn't check the other addresses. Every mail is test traffic. "
        "Invoice errors (Dec 12, order A-1): Both come from test orders. They are not real. "
        "Order confirmations (Dec 13): These are automatic. Sources Acme mailbox, Globex CRM (export)")

STRUCTURED = """I checked the inbox: nothing needs you.
Details:
**Nothing from customers since Dec 12**
- Test traffic only
## Worth a look
- One enquiry from Dec 7
Sources:
- [Acme mailbox](https://mail.example.com)"""


def test_flattened_report_becomes_structure():
    r = parse(FLAT)
    assert r.headline == "The Acme inbox has nothing from customers in the last 3 days."
    assert r.spoken.startswith("Nothing real needs your attention")
    assert "Spoken summary" not in r.body and "Details" not in r.body
    assert "- **Invoice errors (Dec 12, order A-1):** Both come from test orders." in r.body
    assert "- **Order confirmations (Dec 13):** These are automatic." in r.body
    assert r.sources == ["Acme mailbox", "Globex CRM (export)"]


def test_structured_report():
    r = parse(STRUCTURED)
    assert r.spoken == "I checked the inbox: nothing needs you."
    assert r.headline == "Nothing from customers since Dec 12"
    assert r.body.startswith("- Test traffic only") and "## Worth a look" in r.body
    assert r.sources == ["[Acme mailbox](https://mail.example.com)"]


def test_short_answer_without_details():
    r = parse("It's 14:35. Nothing else to report.")
    assert r.headline == "It's 14:35."
    assert r.body == "Nothing else to report."
    assert r.sources == []


def test_spoken_summary_label_is_never_said():
    from samantha.tasks import speakable_summary

    said, more = speakable_summary("Spoken summary: All good. Details:\n- one")
    assert said == "All good." and more


def test_headline_then_table_without_details():
    from samantha.report import parse

    r = parse("1 activity · 8.5 km in 52m\n\n| When | km |\n|---|---|\n| Tue 15 Dec 20:45 | 8.47 |")
    assert r.headline == "1 activity · 8.5 km in 52m"
    assert r.body.startswith("| When | km |")


def test_a_table_or_list_never_lands_in_the_headline():
    from samantha.report import parse

    r = parse("| a | b |\n|---|---|\n| 1 | 2 |")
    assert r.headline == "" and r.body.startswith("| a | b |")
    r = parse("Here you go:\n- one\n- two")
    assert r.headline == "Here you go:" and r.body == "- one\n- two"
