"""Direct unit tests for pure leaf module ``essay_writer.domain.source_page_extract``."""

from __future__ import annotations

import pytest

from essay_writer.domain import source_page_extract as spe
from essay_writer.domain import source_relevance as sr


def test_regex_constants_exported_and_reexported_identically() -> None:
    assert spe.EXPLICIT_PAGE_HEADER_RE is sr._EXPLICIT_PAGE_HEADER_RE
    assert spe.PAGE_RANGE_SEP_RE is sr._PAGE_RANGE_SEP_RE
    assert spe.EXPLICIT_PAGE_OF_HINT_RE.search("Article Page 2 of 15") is not None
    assert spe.EXPLICIT_PAGE_OF_HINT_RE.search("3 of 10 survey items") is None
    assert spe.STANDALONE_ARABIC_PAGE_RE.match("  42  ") is not None
    assert spe.STANDALONE_ROMAN_PAGE_RE.match(" xiv ") is not None
    assert spe.PAGE_TOKEN_RE.findall("pp. xii-xv") == ["xii", "xv"]


def test_reexport_identity_on_source_relevance() -> None:
    assert sr.extract_full_page_text is spe.extract_full_page_text
    assert sr._extract_full_page_text is spe.extract_full_page_text_raw
    assert sr._parse_page_targets is spe.parse_page_targets
    assert sr._standalone_page_token is spe.standalone_page_token
    assert sr._looks_like_non_page_standalone_digit is spe.looks_like_non_page_standalone_digit


@pytest.mark.parametrize(
    ("spec", "expected_first", "expected_allowed"),
    [
        ("", None, frozenset()),
        ("   ", None, frozenset()),
        ("?", None, frozenset()),
        ("12", "12", frozenset({"12"})),
        ("p. 7", "7", frozenset({"7"})),
        ("10-12", "10", frozenset({"10", "11", "12"})),
        ("10–11", "10", frozenset({"10", "11"})),
        ("10—12", "10", frozenset({"10", "11", "12"})),
        ("10-30", "10", frozenset({"10", "30"})),
        ("15-10", "15", frozenset({"15", "10"})),
        ("iv", "iv", frozenset({"iv"})),
        ("ii-iv", "ii", frozenset({"ii", "iii", "iv"})),
        ("i-xv", "i", frozenset({"i", "xv"})),
        ("12, 14", "12", frozenset({"12"})),
        ("p. 3, p. 8", "3", frozenset({"3"})),
        ("IV-V", "iv", frozenset({"iv", "v"})),
    ],
)
def test_parse_page_targets_single_range_roman_and_comma(
    spec: str, expected_first: str | None, expected_allowed: frozenset[str]
) -> None:
    assert spe.parse_page_targets(spec) == (expected_first, expected_allowed)


def test_standalone_page_token_arabic_and_roman() -> None:
    assert spe.standalone_page_token("12") == "12"
    assert spe.standalone_page_token("  7  ") == "7"
    assert spe.standalone_page_token("iv") == "iv"
    assert spe.standalone_page_token("XIV") == "xiv"
    assert spe.standalone_page_token("123456") is None
    assert spe.standalone_page_token("notapage") is None
    assert spe.standalone_page_token("12.5") is None
    assert spe.standalone_page_token("12%") is None
    assert spe.standalone_page_token("") is None


def test_is_nearby_page_token() -> None:
    assert spe.is_nearby_page_token("12", "12") is False
    assert spe.is_nearby_page_token("13", "12") is True
    assert spe.is_nearby_page_token("17", "12") is True
    assert spe.is_nearby_page_token("18", "12") is False
    assert spe.is_nearby_page_token("iv", "iii") is True
    assert spe.is_nearby_page_token("x", "ii") is False
    assert spe.is_nearby_page_token("iv", "4") is False


def test_is_standalone_arabic_digit() -> None:
    assert spe.is_standalone_arabic_digit("1") is True
    assert spe.is_standalone_arabic_digit(" 2024 ") is True
    assert spe.is_standalone_arabic_digit("12345") is True
    assert spe.is_standalone_arabic_digit("123456") is False
    assert spe.is_standalone_arabic_digit("3.14") is False
    assert spe.is_standalone_arabic_digit("34%") is False
    assert spe.is_standalone_arabic_digit("iv") is False


def test_looks_like_non_page_standalone_digit_heuristics() -> None:
    # Out-of-bounds and non-numeric lines return False.
    assert spe.looks_like_non_page_standalone_digit(["2", "text"], -1) is False
    assert spe.looks_like_non_page_standalone_digit(["2", "text"], 5) is False
    assert spe.looks_like_non_page_standalone_digit(["iv", "https://example.org"], 0) is False
    # Decimals and percentages are not standalone Arabic digits, so the heuristic returns False.
    assert spe.looks_like_non_page_standalone_digit(["3.5", "4.2"], 0) is False
    assert spe.looks_like_non_page_standalone_digit(["42%", "58%"], 0) is False
    # Years or standalone digits adjacent to URLs/DOIs/notes/tables are flagged True.
    assert spe.looks_like_non_page_standalone_digit(["2024", "http://example.org/p"], 0) is True
    assert spe.looks_like_non_page_standalone_digit(["2024", "https://example.org/p"], 0) is True
    assert spe.looks_like_non_page_standalone_digit(["2", "www.example.org"], 0) is True
    assert spe.looks_like_non_page_standalone_digit(["3", "doi:10.1000/xyz"], 0) is True
    assert spe.looks_like_non_page_standalone_digit(["4", "Footnote text here."], 0) is True
    assert spe.looks_like_non_page_standalone_digit(["5", "Note: rounded."], 0) is True
    # Vertical table column of standalone digits.
    assert spe.looks_like_non_page_standalone_digit(["43", "1", "20", "41"], 0) is True
    # Dense footnote numbering with trailing prose.
    assert (
        spe.looks_like_non_page_standalone_digit(["2", "Footnote line.", "3", "More prose."], 0)
        is True
    )
    # Clean end-of-document footer is allowed.
    assert spe.looks_like_non_page_standalone_digit(["12", "Final sentence.", "13"], 0) is False


def test_extract_full_page_text_explicit_headers_and_clipping() -> None:
    src = (
        "--- Page 1 ---\n"
        "Opening remarks on urban tran-\n"
        "sit pricing.\n"
        "--- Page 2 ---\n"
        "Second page body.\n"
        "[p. 3] Inline header body.\n"
        "Continuation of page three.\n"
    )
    p1 = spe.extract_full_page_text(src, "1")
    assert p1 == "Opening remarks on urban transit pricing."
    p3 = spe.extract_full_page_text(src, "3")
    assert p3 == "Inline header body.\nContinuation of page three."

    raw, tok, clipped, explicit = spe.extract_full_page_text_raw(src, "1", max_page_chars=12)
    assert tok == "1"
    assert clipped is True
    assert explicit is True
    assert raw is not None and len(raw) == 12

    # Invalid/empty inputs return None.
    assert spe.extract_full_page_text("", "1") is None
    assert spe.extract_full_page_text(src, "") is None
    assert spe.extract_full_page_text(src, "1", max_page_chars=0) is None
    assert spe.extract_full_page_text(src, "???") is None


def test_extract_full_page_text_page_of_footer_and_header() -> None:
    pof_header = (
        "Journal Title (2024) Page 1 of 3\n"
        "Page one content.\n"
        "Journal Title (2024) Page 2 of 3\n"
        "Page two content.\n"
        "Journal Title (2024) Page 3 of 3\n"
        "Page three content.\n"
    )
    assert spe.extract_full_page_text(pof_header, "2") == "Page two content."
    assert spe.extract_full_page_text(pof_header, "2-3") == "Page two content.\nPage three content."

    pof_footer = "Alpha body.\nPage 1 of 2\nBeta body.\nPage 2 of 2\n"
    assert spe.extract_full_page_text(pof_footer, "1") == "Alpha body."
    assert spe.extract_full_page_text(pof_footer, "2") == "Beta body."


def test_extract_full_page_text_standalone_arabic_roman_and_inline_fallback() -> None:
    roman_src = "i\nPreface text.\nii\nAcknowledgements text.\niii\nContents.\n"
    assert spe.extract_full_page_text(roman_src, "ii") == "Acknowledgements text."

    footer_src = "First page body.\n1\nSecond page body.\n2\n"
    assert spe.extract_full_page_text(footer_src, "2") == "Second page body."

    # Running header with embedded folio.
    running_src = "14   J. Smith\nKey claim on page fourteen.\n15   J. Smith\nNext page.\n"
    assert spe.extract_full_page_text(running_src, "14") == "Key claim on page fourteen."

    # Inline "Page N" fallback when no standalone page markers exist.
    inline_src = "Intro line.\nSee Page 4 for panel regressions.\nAdditional detail here.\n"
    raw, tok, clipped, explicit = spe.extract_full_page_text_raw(
        inline_src, "4", max_page_chars=500
    )
    assert raw == "See Page 4 for panel regressions.\nAdditional detail here."
    assert tok == "4"
    assert clipped is False
    assert explicit is False
    # When standalone markers exist elsewhere, inline fallback is disabled.
    mixed_src = "1\nFirst page.\nSee Page 4 for details.\n"
    assert spe.extract_full_page_text(mixed_src, "4") is None
