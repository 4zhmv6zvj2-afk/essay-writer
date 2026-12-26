"""Hypothesis property tests for writer_markers: false-positive freedom, invariants, and ReDoS guards."""

from __future__ import annotations

import re
import time

from hypothesis import example, given, settings
from hypothesis import strategies as st

from essay_writer.citations.writer_markers import (
    MarkerIssue,
    MarkerScan,
    check_writer,
    check_writer_text,
    has_markers,
    marker_ids,
    mask_markers,
    parse_markers,
)

_FAST = settings(database=None, max_examples=80, deadline=None)
_BOUNDED = settings(database=None, max_examples=30, deadline=None)

_KNOWN_SOURCES: tuple[dict[str, str], ...] = (
    {"short_id": "S1", "author": "Mosepele, K.", "year": "2009"},
    {"short_id": "S2", "author": "Siems, E.", "year": "2022"},
    {"short_id": "S3", "author": "Ngugi, T.", "year": "2014"},
)

_SHORT_ID_RE = re.compile(r"^S[1-9][0-9]*$")

_YEAR = st.integers(min_value=1700, max_value=2035)

_ORDINARY_YEAR_PAREN = st.one_of(
    _YEAR.map(lambda y: f"({y})"),
    st.tuples(
        st.sampled_from(["in", "since", "from", "by", "around", "circa", "c.", "before", "after"]),
        _YEAR,
    ).map(lambda pair: f"({pair[0]} {pair[1]})"),
    st.tuples(
        st.sampled_from(["April", "May", "June", "October", "Spring", "Winter"]),
        _YEAR,
    ).map(lambda pair: f"({pair[0]} {pair[1]})"),
    st.tuples(
        st.sampled_from(["April", "May", "June", "October"]),
        st.integers(min_value=1, max_value=28),
        _YEAR,
    ).map(lambda t: f"({t[0]} {t[1]}, {t[2]})"),
    st.tuples(
        st.sampled_from(["Q1", "Q2", "Q3", "Q4", "H1", "H2", "FY"]),
        _YEAR,
    ).map(lambda pair: f"({pair[0]} {pair[1]})"),
)

_DATE_RANGE_PAREN = st.tuples(
    st.integers(min_value=1900, max_value=2019),
    st.integers(min_value=1, max_value=10),
    st.sampled_from(["-", "\u2013", "\u2014", " to ", " and ", "/"]),
).map(lambda t: f"({t[0]}{t[2]}{t[0] + t[1]})")

_ACRONYM_PAREN = st.sampled_from(["(UK)", "(EU)", "(GDP)", "(US)", "(UN)", "(IMF)", "(CPI)"])

_PERCENTAGE = st.one_of(
    st.integers(min_value=0, max_value=100).map(lambda n: f"{n}%"),
    st.tuples(st.integers(min_value=0, max_value=99), st.integers(min_value=1, max_value=9)).map(
        lambda pair: f"{pair[0]}.{pair[1]}%"
    ),
    st.integers(min_value=1, max_value=50).map(lambda n: f"({n}%)"),
)

_CURRENCY = st.one_of(
    st.tuples(
        st.sampled_from(["$", "£", "€"]),
        st.integers(min_value=1, max_value=999),
        st.sampled_from(["", "m", "bn", "k"]),
    ).map(lambda t: f"{t[0]}{t[1]}{t[2]}"),
    st.tuples(
        st.sampled_from(["$", "£", "€"]),
        st.integers(min_value=1, max_value=500),
        st.sampled_from(["", "m", "bn"]),
    ).map(lambda t: f"({t[0]}{t[1]}{t[2]})"),
)

_VALID_MARKER = st.one_of(
    st.sampled_from(["[@S1]", "[@S2]", "[@S3]"]),
    st.tuples(
        st.sampled_from(["S1", "S2", "S3"]),
        st.integers(min_value=1, max_value=300),
    ).map(lambda pair: f"[@{pair[0]}, p. {pair[1]}]"),
    st.tuples(
        st.sampled_from(["S1", "S2", "S3"]),
        st.integers(min_value=1, max_value=100),
        st.integers(min_value=1, max_value=20),
        st.sampled_from(["-", "\u2013"]),
    ).map(lambda t: f"[@{t[0]}, pp. {t[1]}{t[3]}{t[1] + t[2]}]"),
    st.sampled_from(["[@S1; @S2]", "[@S1, p. 12; @S2]", "[@S2; @S3, pp. 4-6]"]),
)

_NARRATIVE_CLAUSE = st.tuples(
    st.sampled_from(["@S1", "@S2", "@S3"]),
    st.sampled_from(
        [
            "highlights a steady rise",
            "records a gradual decline",
            "examines regional output",
            "documents trade shifts",
        ]
    ),
).map(lambda pair: f"{pair[0]} {pair[1]}")

_PROSE_LEAD = st.sampled_from(
    [
        "the policy",
        "regional output",
        "annual exports",
        "the agreement",
        "the review",
        "public spending",
        "the budget",
        "market prices",
        "household income",
        "industrial capacity",
    ]
)

_SENTENCE_OPENER = st.sampled_from(
    [
        "In",
        "Since",
        "During",
        "After",
        "Before",
        "By",
        "From",
        "Until",
        "However",
        "The",
    ]
)

_PROSE_TOKEN = st.one_of(
    _ORDINARY_YEAR_PAREN,
    _DATE_RANGE_PAREN,
    _ACRONYM_PAREN,
    _PERCENTAGE,
    _CURRENCY,
    _VALID_MARKER,
    st.sampled_from(
        [
            "rose by",
            "fell by",
            "remained near",
            "reached",
            "averaged",
            "in the UK",
            "across the EU",
            "relative to GDP",
            "for the period",
            "and",
            "while",
        ]
    ),
)

_CLEAN_SENTENCE = st.one_of(
    st.tuples(
        _SENTENCE_OPENER,
        st.sampled_from(["the trend", "output", "trade", "growth", "the treaty"]),
        st.lists(_PROSE_TOKEN, min_size=1, max_size=6),
    ).map(lambda t: f"{t[0]} {t[1]} {' '.join(t[2])}."),
    st.tuples(
        _SENTENCE_OPENER,
        st.one_of(_ORDINARY_YEAR_PAREN, _DATE_RANGE_PAREN),
        _PROSE_LEAD,
        st.lists(_PROSE_TOKEN, min_size=1, max_size=4),
    ).map(lambda t: f"{t[0]} {t[1]}, {t[2]} {' '.join(t[3])}."),
    st.tuples(
        _NARRATIVE_CLAUSE,
        st.lists(_PROSE_TOKEN, min_size=1, max_size=5),
    ).map(lambda t: f"{t[0]} {' '.join(t[1])}."),
    st.tuples(
        st.sampled_from(["The UK", "The EU", "GDP", "The US"]),
        st.one_of(_ORDINARY_YEAR_PAREN, _DATE_RANGE_PAREN),
        st.sampled_from(["budget", "output", "growth", "exports", "share"]),
        st.lists(_PROSE_TOKEN, min_size=1, max_size=4),
    ).map(lambda t: f"{t[0]} {t[1]} {t[2]} {' '.join(t[3])}."),
)

_CLEAN_PROSE = st.lists(_CLEAN_SENTENCE, min_size=1, max_size=4).map(lambda sents: "\n".join(sents))


@_FAST
@example(text="In (1922), output rose by 15% ($50m) across the EU (EU) [@S1, p. 12].")
@example(text="Since (2020), UK GDP (2015\u20132020) rose by 4.5% to £2.1bn [@S1; @S2].")
@example(text="In the UK (1922), costs were £50 [@S1].")
@example(text="The UK (2020) budget reached €100m (UK) [@S1].")
@example(text="GDP (2020) growth reached 3.1% ($40bn) [@S1].")
@example(text="The agreement (April 12, 2020) took effect [@S1].")
@example(text="Quarterly output (Q4 2020) rose 1.5% in (FY 2020) [@S1].")
@example(text="@S1 highlights a steady rise (in 2020) of 12% (2015-2020) [@S2].")
@given(text=_CLEAN_PROSE)
def test_clean_prose_with_dates_acronyms_numbers_and_markers_never_blocks(text: str) -> None:
    issue = check_writer_text(text, _KNOWN_SOURCES)
    assert issue is None, (text, issue)


@_FAST
@given(
    heading=st.sampled_from(["Discussion", "Economic context", "Findings", "Overview"]),
    body=_CLEAN_PROSE,
    paragraphs=st.lists(_CLEAN_SENTENCE, min_size=1, max_size=3),
)
def test_clean_prose_pack_never_blocks(
    heading: str,
    body: str,
    paragraphs: list[str],
) -> None:
    pack = {
        "sections": [
            {"heading": heading, "body": body, "paragraphs": paragraphs},
        ]
    }
    issue = check_writer(pack, _KNOWN_SOURCES)
    assert issue is None, (pack, issue)


_MARKER_ALPHABET = list("abcS0123456789@[];,.-–—p \t\n()A")


@_FAST
@example(text="@S1@S2")
@example(text="[@S1][@S2]")
@example(text="[@S1, p. 12; @S2]")
@example(text="a@S1 @S2b [@S3, pp. 1-2]")
@example(text="[[@S1] @S2]")
@given(
    text=st.one_of(
        st.text(alphabet=st.sampled_from(_MARKER_ALPHABET), max_size=160),
        st.text(max_size=160),
    )
)
def test_parse_markers_and_mask_markers_invariants(text: str) -> None:
    scan = parse_markers(text)
    assert isinstance(scan, MarkerScan)
    assert isinstance(scan.spans, tuple)
    assert isinstance(scan.broken, tuple)

    prev_end = 0
    expected_ids: list[str] = []
    for span in scan.spans:
        assert 0 <= span.start < span.end <= len(text)
        assert span.start >= prev_end
        prev_end = span.end
        assert span.form in {"parenthetical", "narrative"}
        assert span.raw == text[span.start : span.end]
        assert len(span.items) >= 1
        assert "@S" in span.raw
        for item in span.items:
            assert _SHORT_ID_RE.fullmatch(item.source_id) is not None
            assert isinstance(item.page, str)
            if item.source_id not in expected_ids:
                expected_ids.append(item.source_id)

    assert scan.ids == tuple(expected_ids)
    assert marker_ids(text) == expected_ids
    assert scan.has_markers == bool(expected_ids)
    assert has_markers(text) == bool(expected_ids)

    masked = mask_markers(text)
    assert masked == scan.masked()
    assert len(masked) == len(text)
    assert marker_ids(masked) == []
    assert has_markers(masked) is False
    assert parse_markers(masked).spans == ()


@_FAST
@given(
    text=st.text(max_size=240),
    require_known_ids=st.booleans(),
    forbid_author_year=st.booleans(),
)
def test_check_writer_text_never_crashes_on_arbitrary_text(
    text: str,
    require_known_ids: bool,
    forbid_author_year: bool,
) -> None:
    issue = check_writer_text(
        text,
        _KNOWN_SOURCES,
        require_known_ids=require_known_ids,
        forbid_author_year=forbid_author_year,
    )
    if issue is not None:
        assert isinstance(issue, MarkerIssue)
        assert issue.code in {"references-from-model", "source-marker", "author-year"}
        assert isinstance(issue.reason, str) and issue.reason


_BUDGET_SECONDS = 2.0


@_BOUNDED
@example(unit="A, B, ", repeat=1200, tail="C (2020).")
@example(unit="A. ", repeat=2500, tail="(2020)")
@example(unit="Word ", repeat=3000, tail="x (2020)")
@example(unit="word (2020) ", repeat=1200, tail="end")
@example(unit="(2020) ", repeat=1200, tail="end")
@given(
    unit=st.sampled_from(["A, B, ", "A. ", "AA ", "Word ", "van der Berg, J. ", "word (2020) "]),
    repeat=st.integers(min_value=200, max_value=1500),
    tail=st.sampled_from(["C (2020).", "(2020)", "x (2020)", "and C (2020) argues."]),
)
def test_bounded_time_on_long_clauses_and_repeated_years(
    unit: str,
    repeat: int,
    tail: str,
) -> None:
    payload = "@S1 " + (unit * repeat) + tail
    start = time.process_time()
    result = check_writer_text(payload, _KNOWN_SOURCES)
    elapsed = time.process_time() - start
    assert elapsed < _BUDGET_SECONDS, f"took {elapsed:.3f}s on {len(payload)} chars"
    assert result is None or isinstance(result, MarkerIssue)


@_BOUNDED
@example(inner_unit="A, ", repeat=2000, suffix="2020x")
@example(inner_unit=" ", repeat=5000, suffix="2020")
@example(inner_unit="A; ", repeat=2000, suffix="B")
@given(
    inner_unit=st.sampled_from(["A, ", " ", "A; ", "van der ", "1234 ", "A. "]),
    repeat=st.integers(min_value=300, max_value=2500),
    suffix=st.sampled_from(["2020", "2020x", "x", "p. 12", ""]),
)
def test_bounded_time_on_pathological_parentheticals(
    inner_unit: str,
    repeat: int,
    suffix: str,
) -> None:
    payload = f"The report ({inner_unit * repeat}{suffix}) stayed open [@S1]."
    start = time.process_time()
    result = check_writer_text(payload, _KNOWN_SOURCES)
    elapsed = time.process_time() - start
    assert elapsed < _BUDGET_SECONDS, f"took {elapsed:.3f}s on {len(payload)} chars"
    assert result is None or isinstance(result, MarkerIssue)


@_BOUNDED
@example(kind="spaces_tail", repeat=15000)
@example(kind="dots_tail", repeat=3000)
@example(kind="many_years_ref", repeat=1500)
@example(kind="many_years_ref", repeat=4000)
@example(kind="open_brackets", repeat=15000)
@given(
    kind=st.sampled_from(
        [
            "spaces_tail",
            "dots_tail",
            "many_years_ref",
            "emphasis_stars",
            "open_brackets",
        ]
    ),
    repeat=st.integers(min_value=500, max_value=4000),
)
def test_bounded_time_on_pathological_reference_and_bracket_lines(
    kind: str,
    repeat: int,
) -> None:
    if kind == "spaces_tail":
        payload = "Smith, J. (2020) A" + (" " * repeat) + "x"
    elif kind == "dots_tail":
        payload = "Smith, J. (2020) " + ("A. " * repeat) + "London: Press"
    elif kind == "many_years_ref":
        payload = ("(2020) " * repeat) + ("word " * repeat)
    elif kind == "emphasis_stars":
        payload = "Smith, J. (2020) " + ("*a" * repeat)
    else:
        payload = ("[" * repeat) + "plain"

    start = time.process_time()
    result = check_writer_text(payload, _KNOWN_SOURCES)
    elapsed = time.process_time() - start
    assert elapsed < _BUDGET_SECONDS, f"{kind} repeat={repeat} took {elapsed:.3f}s"
    assert result is None or isinstance(result, MarkerIssue)


def test_pinned_refusals_remain_enforced_alongside_clean_prose_fixes() -> None:
    for text in (
        "WHO (2019) reports that global water access remains uneven.",
        "According to WHO (2019), water access remains uneven.",
        "WHO (2019, p. 4) noted a shift.",
        "The route stayed open (WHO, 2019).",
        "Ngugi (2014) stayed open.",
        "World Health Organization (WHO) (2020) reports that access fell.",
        "As reported by World Health Organization (WHO)'s (2020) team, access fell.",
        "Smith, J. (ed.) (2020) argues that access fell.",
        "Smith, J. (eds.) (2020) argue that access fell.",
        "After (2019) Smith, J. (ed.) (2020) argued that access fell.",
        "After (2019) World Health Organization (WHO) (2020) reported a shift.",
    ):
        issue = check_writer_text(text, _KNOWN_SOURCES)
        assert issue is not None and issue.code == "author-year", (text, issue)

    for allowed in (
        "World Health Organization (WHO) (1948) was founded in Geneva [@S1].",
        ("(2020) " * 4000) + ("word " * 4000),
    ):
        assert check_writer_text(allowed, _KNOWN_SOURCES) is None, allowed

    glued = check_writer_text("@S1@S2 confirms this point.", _KNOWN_SOURCES)
    assert glued is not None and glued.code == "source-marker", glued
