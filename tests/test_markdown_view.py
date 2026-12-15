from samantha.markdown_view import to_html
from samantha.panel import split_report


def test_lists_keep_numbering_across_blank_lines_and_nesting():
    h = to_html("1. One\n   - a\n\n2. Two\n   - b\n")
    assert h.count("<ol>") == 1 and h.count("<li>") == 4


def test_table_bold_links_and_labels():
    h = to_html("| Shoe | Price |\n|---|---|\n| **Solution** | 1 814 kr |\n\nShop: https://www.outnorth.com/no/x")
    assert "<table>" in h and "<b>Solution</b>" in h
    assert '<a href="https://www.outnorth.com/no/x">outnorth.com</a>' in h and "<b>Shop:</b>" in h


def test_headings_and_escaping():
    h = to_html("## Sizing\nNot checked:\n<script>")
    assert "<h3>Sizing</h3>" in h and "<h4>Not checked</h4>" in h and "&lt;script&gt;" in h


def test_split_report():
    assert split_report("Done. It works.\n\nDetails:\n- a") == ("Done. It works.", "- a")
    assert split_report("Done. It works.") == ("Done.", "It works.")
