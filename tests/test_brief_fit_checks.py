"""Word-count clash and referencing-conflict checks on assignment briefs."""

from essay_writer.brief.brief_checks import stated_word_totals, word_total_clash
from essay_writer.brief.referencing_detect import detect_referencing_styles

CLASH_BRIEF = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Word count: 2,000 words.\n"
    "The rubric expects 1,800 words.\n"
)
ONE_TOTAL = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Word count: 2,000 words, excluding references.\n"
)


def test_ac7_two_stated_totals_are_named_and_not_chosen():
    """AC7. Two whole-piece totals are named in a clash notice, not silently chosen."""
    clash = word_total_clash(CLASH_BRIEF)
    assert clash is not None
    assert "2,000 and 1,800" in clash
    assert stated_word_totals(CLASH_BRIEF) == [2000, 1800]


def test_ac8_one_total_and_a_per_entry_length_are_not_a_clash():
    """AC8. A per-entry or per-section length is not a second total."""
    brief = ONE_TOTAL + "Each entry is about 500 words.\n"
    assert word_total_clash(brief) is None
    assert stated_word_totals(brief) == [2000]


def test_ac9_a_printed_range_is_not_a_clash():
    """AC9. A range next to the total is the band, not a second total."""
    brief = "Genre: report\nThe essay is 2,000 words (1,800 to 2,200).\n"
    assert word_total_clash(brief) is None
    assert stated_word_totals(brief) == [2000]


PARTS_BRIEF = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Word count: 2,000 words.\n"
    "Abstract: 150 words.\n"
    "References: 500 words.\n"
    "Bibliography 300 words.\n"
)


def test_a_part_word_count_is_not_a_whole_piece_total():
    """AC11. Abstract, references, and bibliography lengths do not make a clash."""
    assert word_total_clash(PARTS_BRIEF) is None
    assert stated_word_totals(PARTS_BRIEF) == [2000]


def test_a_real_second_total_is_still_caught_beside_part_lines():
    """AC12. The polish does not hide a second whole-piece total."""
    brief = PARTS_BRIEF + "The rubric expects 1,800 words.\n"
    clash = word_total_clash(brief)
    assert clash is not None
    assert "2,000 and 1,800" in clash
    assert stated_word_totals(brief) == [2000, 1800]


PROSE_PARTS = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Word count: 2,000 words.\n"
    "The abstract is limited to 150 words.\n"
    "References should be about 500 words.\n"
    "The bibliography is capped at 300 words.\n"
    "Executive summary is limited to 200 words.\n"
)


def test_a_sentence_part_limit_is_not_a_whole_piece_total():
    """AC13. "The abstract is limited to 150 words" is the part, not the total."""
    assert word_total_clash(PROSE_PARTS) is None
    assert stated_word_totals(PROSE_PARTS) == [2000]


def test_a_real_second_total_still_notices_beside_prose_limits():
    """AC14. The prose polish does not hide a second whole-piece total."""
    brief = PROSE_PARTS + "The rubric expects 1,800 words.\n"
    clash = word_total_clash(brief)
    assert clash is not None
    assert "2,000 and 1,800" in clash
    assert stated_word_totals(brief) == [2000, 1800]


def test_a_total_that_counts_the_part_still_counts():
    """AC15. A sentence about the whole piece, mentioning a part, keeps its total."""
    for sentence in (
        "Word count: 2,000 words, including references.",
        "The total, including references, is 2,000 words.",
        "The references are not counted in the 2,000 words.",
    ):
        assert stated_word_totals(sentence) == [2000], sentence
        assert word_total_clash(sentence + "\nThe tutor may allow 2,200 words.\n")


REF_LIST = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Word count: 2,000 words.\n"
    "Reference list should be about 500 words.\n"
    "The reference list is limited to 600 words.\n"
)


def test_reference_list_is_the_two_word_subject():
    """AC16. "Reference list" is read before bare "references", so its count is the part's."""
    assert word_total_clash(REF_LIST) is None
    assert stated_word_totals(REF_LIST) == [2000]
    labeled = "Word count: 2,000 words.\nReference list: 500 words.\n"
    assert stated_word_totals(labeled) == [2000]
    inclusive = "The total, including references, is 2,000 words.\n"
    assert stated_word_totals(inclusive) == [2000]


def test_a_real_second_total_still_notices_beside_the_reference_list():
    """AC17. The two-word subject does not hide a second whole-piece total."""
    brief = REF_LIST + "The rubric expects 1,800 words.\n"
    clash = word_total_clash(brief)
    assert clash is not None
    assert "2,000 and 1,800" in clash
    assert stated_word_totals(brief) == [2000, 1800]


LEFT_EXPRESSIONS = (
    "A list of references should be about 500 words.",
    "List of references is limited to 500 words.",
    "Lists of references should be about 500 words.",
    "Reference lists should be about 500 words.",
    "References list is limited to 500 words.",
)
LEFT_LABELS = ("Reference lists: 500 words.", "List of references: 500 words.")


def test_reference_list_leftovers_are_the_part():
    """AC18. "list of references" and plural or reversed lists are the part's own length."""
    for sentence in LEFT_EXPRESSIONS:
        brief = f"Genre: report\nWord count: 2,000 words.\n{sentence}\n"
        assert word_total_clash(brief) is None, sentence
        assert stated_word_totals(brief) == [2000], sentence
    for sentence in LEFT_LABELS:
        brief = f"Genre: report\nWord count: 2,000 words.\n{sentence}\n"
        assert stated_word_totals(brief) == [2000], sentence


def test_inclusive_totals_and_a_real_second_total_still_work():
    """AC19. Inclusive and exclusion totals still count, and a second total still notices."""
    for sentence in (
        "The total, including references, is 2,000 words.",
        "Including the reference list, the total is 2,000 words.",
        "The paper is 3,000 words excluding references.",
    ):
        assert stated_word_totals(sentence) != [], sentence
    assert stated_word_totals("The paper is 3,000 words excluding references.") == [3000]
    assert stated_word_totals(
        "The references including footnotes are 500 words.\nWord count: 2,000 words.\n"
    ) == [500, 2000]

    brief = (
        "Genre: report\nWord count: 2,000 words.\n"
        "Reference lists should be about 500 words.\n"
        "The rubric expects 1,800 words.\n"
    )
    clash = word_total_clash(brief)
    assert clash is not None
    assert "2,000 and 1,800" in clash


def test_word_total_clash_catches_conflicting_caps_and_allows_compatible_bounds() -> None:
    conflicting = (
        "Assessment Summary: Word Limit 2,500 words (±10%, excluding references).\n"
        "Submission Policy: Submissions are capped at a maximum 3,000 words.\n"
    )
    assert stated_word_totals(conflicting) == [2500, 3000]
    assert word_total_clash(conflicting) is not None

    compatible = (
        "Word Limit: 2,500 words (±10%, excluding references).\n"
        "Maximum allowed submission length is 2,750 words.\n"
    )
    assert stated_word_totals(compatible) == [2500]
    assert word_total_clash(compatible) is None

    penalty = (
        "Word count: 2,500 words.\nFail: Under 1,200 words or -5% penalty per 100 words over.\n"
    )
    assert stated_word_totals(penalty) == [2500]
    assert word_total_clash(penalty) is None

    # Range-vs-single clash catches an out-of-range total and ignores an in-range total.
    range_clash = (
        "Length: 1,800–2,200 words (excluding references).\n"
        "Submission summary: Total essay length is 3,000 words.\n"
    )
    assert word_total_clash(range_clash) is not None

    range_compat = "Word count: 2,000 words (1,800–2,200 words, excluding references).\n"
    assert word_total_clash(range_compat) is None

    assert stated_word_totals("Word count: no fewer than 2,000 words.") == [2000]
    abstract_strict = (
        "Word count: 2,500 words.\nThe abstract has a strict maximum word limit of 150 words.\n"
    )
    assert stated_word_totals(abstract_strict) == [2500]
    assert word_total_clash(abstract_strict) is None


def test_referencing_style_conflicts_choices_and_linear_time() -> None:
    import time

    multiline_clash = (
        "Referencing: Harvard.\nFormatting Rules: All citations must follow APA 7th referencing.\n"
    )
    clash_det = detect_referencing_styles(multiline_clash)
    assert clash_det["style_conflict"] is True
    assert set(clash_det["supported_styles"]) >= {"harvard_ctr", "apa7"}

    choice = "Referencing: You may use either Harvard or APA 7th referencing."
    assert detect_referencing_styles(choice)["style_conflict"] is False

    assert (
        detect_referencing_styles("Use Harvard referencing; do not follow APA.")["style_conflict"]
        is False
    )
    assert (
        detect_referencing_styles(
            "Compare the Harvard Educational Review article with APA guidelines."
        )["style_conflict"]
        is False
    )

    start = time.process_time()
    assert detect_referencing_styles("harvard " * 25000)["style_conflict"] is False
    assert time.process_time() - start < 2.5
