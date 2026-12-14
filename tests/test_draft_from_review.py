"""First draft authoring from critical-review markdowns (`word.draft_from_review`)."""

from essay_writer.word.draft_from_review import author_from_reviews

QUOTE = "The Strait handles a large share of flows."
COVERS = (
    "Smith, J. (2020) Chokepoints and crude.\n"
    f"{QUOTE}\n"
    "The review judges aim, method, and a single-corridor limit.\n"
)
GAP_MD = (
    "Smith, J. (2020) Chokepoints and crude.\n"
    "The review judges aim, method, and a single-corridor limit.\n"
)
GAP = "fuel-price threat left unmeasured"
PASSAGE = f"{QUOTE}\n"


def _review(markdown: str, paper_id: str = "src-1") -> dict:
    return {"paper_id": paper_id, "markdown": markdown}


def test_one_markdown_per_paper_and_quote_comes_from_it():
    result = author_from_reviews(
        [_review(COVERS)],
        [{"paper_id": "src-1", "quote": QUOTE}],
    )
    assert result["ok"] is True
    assert result["wrote"] is False
    assert result["stored"] is False
    assert result["sources"] == [{"paper_id": "src-1", "quote": QUOTE, "from": "critical-review"}]


def test_a_second_markdown_for_the_same_paper_is_refused():
    result = author_from_reviews(
        [_review(COVERS), _review(COVERS + "A second note.\n")],
        [{"paper_id": "src-1", "quote": QUOTE}],
    )
    assert result["ok"] is False
    assert result["wrote"] is False
    assert result["issues"][0]["code"] == "critical-review"
    assert "one markdown per paper" in result["issues"][0]["reason"].casefold()


def test_missing_markdown_for_a_cited_paper_is_refused():
    result = author_from_reviews(
        [_review(COVERS, "src-2")],
        [{"paper_id": "src-1", "quote": QUOTE}],
    )
    assert result["ok"] is False
    assert "src-1" in result["issues"][0]["reason"]


def test_quote_outside_the_markdown_needs_a_real_gap():
    covered = author_from_reviews(
        [_review(GAP_MD)],
        [{"paper_id": "src-1", "quote": QUOTE}],
    )
    assert covered["ok"] is False
    assert covered["issues"][0]["code"] == "critical-review"

    already = author_from_reviews(
        [_review(COVERS)],
        [{"paper_id": "src-1", "quote": QUOTE}],
        [{"paper_id": "src-1", "gap": QUOTE, "passage": PASSAGE}],
    )
    assert already["ok"] is False
    assert "already in the critical-review markdown" in already["issues"][0]["reason"]

    no_gap = author_from_reviews(
        [_review(GAP_MD)],
        [{"paper_id": "src-1", "quote": QUOTE}],
        [{"paper_id": "src-1", "gap": "  ", "passage": PASSAGE}],
    )
    assert no_gap["ok"] is False

    opened = author_from_reviews(
        [_review(GAP_MD)],
        [{"paper_id": "src-1", "quote": QUOTE}],
        [{"paper_id": "src-1", "gap": GAP, "passage": PASSAGE}],
    )
    assert opened["ok"] is True
    assert opened["sources"][0]["from"] == "reopen"
    assert opened["sources"][0]["gap"] == GAP


def test_a_quote_in_neither_text_is_invent_forbid():
    result = author_from_reviews(
        [_review(GAP_MD)],
        [{"paper_id": "src-1", "quote": "A sentence nobody gathered."}],
        [{"paper_id": "src-1", "gap": GAP, "passage": "Unrelated passage from the paper."}],
    )
    assert result["ok"] is False
    assert result["wrote"] is False
    assert result["issues"][0]["code"] == "not-in-sources"
