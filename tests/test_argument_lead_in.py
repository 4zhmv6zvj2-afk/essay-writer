"""Stage 5 and Word keep the student's sentences without stock lead-ins or rewrites."""

from helpers import open_sequence

import essay_writer.specialists.writer as writer
from essay_writer.specialists.writer import finish_first_draft
from essay_writer.word.word import word_manifest

CASES = (
    ("This article presents the author's development of a module.", "The article"),
    ("This paper argues that the policy failed.", "The paper"),
    ("This study compares two cohorts.", "The study"),
    ("It argues that the effect is small.", "The text"),
)


def test_a_source_keeps_the_noun_it_used_for_itself(workspace):
    """AC1. Stage 5 save and word_manifest keep each submitted sentence verbatim."""
    seq = open_sequence()
    for sentence, _noun in CASES:
        finished = finish_first_draft(seq, sentence)
        assert finished["text"] == sentence
        pack = {
            "essay_id": seq,
            "title": "Sources",
            "referencing": "harvard",
            "conclusion": "open",
            "sections": [{"heading": "Analysis", "body": sentence}],
        }
        prepared, _report = word_manifest(seq, pack)
        assert prepared["sections"][0]["body"] == sentence
        assert "gathered" not in prepared["sections"][0]["body"].casefold()


def test_plain_sentence_keeps_wording_with_no_stock_lead_in(workspace):
    """AC2. A plain submitted sentence keeps its exact wording with no stock lead-in."""
    seq = open_sequence()
    plain = "Demand rose sharply in 2019."
    finished = finish_first_draft(seq, plain)
    assert finished["text"] == plain
    assert "The text notes that" not in finished["text"]
    pack = {
        "essay_id": seq,
        "title": "Sources",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": [{"heading": "Analysis", "body": plain}],
    }
    prepared, _report = word_manifest(seq, pack)
    assert prepared["sections"][0]["body"] == plain
    assert "The text notes that" not in prepared["sections"][0]["body"]


def test_ac3_stretch_rewrite_helpers_are_absent_from_writer():
    """AC3. The stretch rewrite helpers are absent from writer."""
    assert not hasattr(writer, "_rewrite_supported")
    assert not hasattr(writer, "_REWRITE")
    assert not hasattr(writer, "recover_short_word_band")
