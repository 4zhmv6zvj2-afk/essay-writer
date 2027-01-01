"""House cover title fallback when the draft title is a placeholder.

AC1: brief Title line prints on the cover when the draft title is Draft.
AC2: module code and word count still print (no regression).
"""

from helpers import ESSAY, pack

from essay_writer.brief.cover_spec import brief_title_line, cover_stored_title
from essay_writer.word.render_ooxml import render_cover_lines

MODULE = ESSAY
SEQ = f"{MODULE}-1"
TOPIC = "How should the firm manage corridor risk?"
BRIEF_TITLE = "How can a mid-size retailer manage supply risk?"
REPORT_BRIEF = f"Genre: report\nQuestion: {TOPIC}\nTitle: {BRIEF_TITLE}\n"


def _sections() -> list[dict]:
    return [
        {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in pack(SEQ)["sections"]
    ]


def _requirements() -> dict:
    return {
        "module": MODULE,
        "assignment_title": brief_title_line(REPORT_BRIEF),
        "title_page": {"fields": [], "labels": []},
    }


def test_house_cover_uses_brief_title_when_pack_is_body_only():
    """AC1. Placeholder Draft title falls back to the brief Title line on the cover."""
    assert cover_stored_title("Draft") == ""
    assert brief_title_line(REPORT_BRIEF) == BRIEF_TITLE

    lines = render_cover_lines("Draft", _sections(), _requirements(), 120)
    assert BRIEF_TITLE in lines


def test_house_cover_keeps_sequence_id_and_counted_words_with_body_only_pack():
    """AC2. Body-only recovery still prints module code and Word count on the cover."""
    lines = render_cover_lines("Draft", _sections(), _requirements(), 88)
    assert MODULE in lines
    assert "Word count: 88" in lines
    assert BRIEF_TITLE in lines
