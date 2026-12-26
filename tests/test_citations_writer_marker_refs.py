"""Direct unit tests for essay_writer.citations.writer_marker_refs."""

from __future__ import annotations

import time

import pytest

from essay_writer.citations import writer_marker_refs, writer_markers


class TestNormalizeRefLine:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("  Smith, A. (2020). Title.  ", "Smith, A. (2020). Title."),
            ("1. Smith, A. (2020). *Book Title*. Press.", "Smith, A. (2020). Book Title. Press."),
            ("[12] **Jones, B.** (2019). __Report__. Org.", "Jones, B. (2019). Report. Org."),
            (
                "- *Brown, C.* (2021). _Study_. City: Press.",
                "Brown, C. (2021). Study. City: Press.",
            ),
            ("> (3) Smith, A. (2020). Title.", "Smith, A. (2020). Title."),
            ("• Smith, A. (2020). Title.", "Smith, A. (2020). Title."),
            ("   ", ""),
        ],
    )
    def test_strips_prefixes_quotes_and_emphasis(self, raw: str, expected: str) -> None:
        assert writer_marker_refs.normalize_ref_line(raw) == expected


class TestClassifyRefAuthor:
    @pytest.mark.parametrize(
        ("lead", "expected"),
        [
            ("Smith, A.", "initials"),
            ("Smith, A. B.", "initials"),
            ("Leeder, SR", "initials"),
            ("Smith, A., & Jones, B.", "initials"),
            ("van der Berg, J. K.", "initials"),
            ("World Health Organization", "org"),
            ("World Health Organization (WHO)", "org"),
            ("Department of Health and Ageing", "org"),
            ("Australian Bureau of Statistics (ABS)", "org"),
            ("Smith, A. (ed.)", "initials"),
            ("Brown, J. and Green, T. (eds.)", "initials"),
            ("the World Bank", "org"),
        ],
    )
    def test_accepts_initials_and_org_leads(self, lead: str, expected: str) -> None:
        assert writer_marker_refs.classify_ref_author(lead) == expected

    @pytest.mark.parametrize(
        "lead",
        [
            "",
            "   ",
            "In 2020 the report",
            "However, Smith",
            "Figure 1 shows",
            "the",
            "the report",
            "Report",
            "Smith: A study",
            "Smith? No",
            "Organization (some explanatory note)",
            " ".join(["Word"] * 15),
            "A" * 261,
            "the policy framework",
            "lowercase start here",
        ],
    )
    def test_rejects_prose_and_invalid_leads(self, lead: str) -> None:
        assert writer_marker_refs.classify_ref_author(lead) is None


class TestPlaceAndPublisherPhrases:
    @pytest.mark.parametrize(
        "place",
        [
            "London",
            "New York, NY",
            "Cambridge, MA",
            "Sydney, NSW",
            "Frankfurt am Main",
            "Stratford upon Avon",
        ],
    )
    def test_valid_places(self, place: str) -> None:
        assert writer_marker_refs.is_place_phrase(place) is True

    @pytest.mark.parametrize(
        "place",
        [
            "",
            "london",
            "Note",
            "Source",
            "Available",
            "One Two Three Four Five",
            "London, one",
            "London, A B C D",
            "London, ",
        ],
    )
    def test_invalid_places(self, place: str) -> None:
        assert writer_marker_refs.is_place_phrase(place) is False

    @pytest.mark.parametrize(
        "publisher",
        [
            "Oxford University Press",
            "Routledge.",
            "MIT Press",
            "3M Publishing",
            "Taylor and Francis",
            "Allen & Unwin",
            "John Wiley & Sons",
        ],
    )
    def test_valid_publishers(self, publisher: str) -> None:
        assert writer_marker_refs.is_publisher_phrase(publisher) is True

    @pytest.mark.parametrize(
        "publisher",
        [
            "",
            "lowercase press",
            "2020",
            "Word " * 11,
            "Press with bad words",
        ],
    )
    def test_invalid_publishers(self, publisher: str) -> None:
        assert writer_marker_refs.is_publisher_phrase(publisher) is False


class TestTailsAndAvailability:
    def test_place_publisher_tail_detection(self) -> None:
        assert (
            writer_marker_refs.has_place_publisher_tail(
                "Urban housing policy. London: Oxford University Press."
            )
            is True
        )
        assert (
            writer_marker_refs.has_place_publisher_tail(
                "Policy. New York, NY: Routledge. Available at: https://example.com"
            )
            is True
        )
        assert writer_marker_refs.has_place_publisher_tail("Note: this is ordinary prose.") is False
        assert writer_marker_refs.has_place_publisher_tail("Title without a colon.") is False

    def test_place_publisher_tail_bounded_on_repeated_colons(self) -> None:
        t0 = time.process_time()
        assert writer_marker_refs.has_place_publisher_tail("Title " + "A:" * 400 + "A") is False
        assert time.process_time() - t0 < 2.0

    def test_available_ref_entry_detection(self) -> None:
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. (2020) Report. Available at: https://example.com/r"
            )
            is True
        )
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. (2020). Report. Retrieved from https://example.com/r"
            )
            is True
        )
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. (2020). Report. Retrieved 12 January 2024, from https://example.com"
            )
            is True
        )
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. 2020, Report, accessed 12 May 2024, https://example.com"
            )
            is True
        )
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. (2020). Report. doi:10.1000/abc (Accessed: 12 May 2024)."
            )
            is True
        )
        assert (
            writer_marker_refs.has_available_ref_entry(
                "Smith, A. (2020). Report. (Accessed: 12 May 2024)."
            )
            is False
        )

    def test_publisher_only_and_unsw_tails(self) -> None:
        assert (
            writer_marker_refs.has_publisher_only_tail(
                "Urban housing policy. Routledge.", "initials", "Smith, A."
            )
            is True
        )
        assert (
            writer_marker_refs.has_publisher_only_tail(
                "Urban housing policy. World Health Organization.",
                "org",
                "World Health Organization",
            )
            is True
        )
        assert (
            writer_marker_refs.has_publisher_only_tail(
                "Urban housing policy. Random Label.",
                "org",
                "Some Other Org",
            )
            is False
        )
        assert (
            writer_marker_refs.has_unsw_publisher_place_tail(
                "Urban housing, Allen & Unwin, Sydney.", "initials", "Smith, JA"
            )
            is True
        )
        assert (
            writer_marker_refs.has_unsw_publisher_place_tail(
                "Health report, Department of Health, Canberra.",
                "org",
                "Department of Health",
            )
            is True
        )
        assert (
            writer_marker_refs.has_unsw_publisher_place_tail(
                "Health report, Plain Name, Canberra.",
                "org",
                "Other Body",
            )
            is False
        )

    def test_has_reference_tail_quoted_and_media_forms(self) -> None:
        assert (
            writer_marker_refs.has_reference_tail(
                "motion picture, NSWFC, Sydney.",
                "org",
                "My Brilliant Career",
                unsw_comma_year=True,
            )
            is True
        )
        assert (
            writer_marker_refs.has_reference_tail(
                "'Article title', Journal of Studies, vol. 4, pp. 10-20.",
                "initials",
                "Smith, A.",
            )
            is True
        )
        assert writer_marker_refs.has_reference_tail("", "initials", "Smith, A.") is False
        assert (
            writer_marker_refs.has_reference_tail("lowercase prose tail.", "initials", "Smith, A.")
            is False
        )


class TestAnonymousAndEntryDetection:
    @pytest.mark.parametrize(
        "line",
        [
            "Housing futures. (2022). Oxford University Press.",
            "Policy review. (2021, March). London: Routledge.",
            "Annual report. (2020). https://example.com/report",
        ],
    )
    def test_anonymous_apa_reference_entries(self, line: str) -> None:
        assert writer_marker_refs.is_anonymous_apa_reference_entry(line) is True
        assert writer_marker_refs.is_reference_entry(line) is True

    @pytest.mark.parametrize(
        "line",
        [
            "Housing futures? (2022). Oxford University Press.",
            "Two sentences. Here. (2022). Oxford University Press.",
            "lowercase title. (2022). Oxford University Press.",
            "[@S1] title. (2022). Oxford University Press.",
            "Housing futures. (2022).",
            "A sentence with no anonymous pattern at all.",
        ],
    )
    def test_non_anonymous_apa_entries(self, line: str) -> None:
        assert writer_marker_refs.is_anonymous_apa_reference_entry(line) is False

    @pytest.mark.parametrize(
        "line",
        [
            "Smith, A. (2020). Urban housing. London: Routledge.",
            "Smith, A. (2020). 'Urban housing', Journal of Policy, 12(3), 45-67.",
            "Smith, A., 2020. Urban housing. London: Routledge.",
            "Smith, A 2020, Urban housing policy, Melbourne University Press.",
            "World Health Organization (2021). Global report. Geneva: WHO.",
            "Housing futures. (2022). Oxford University Press.",
        ],
    )
    def test_is_reference_entry_and_line_positive(self, line: str) -> None:
        assert writer_marker_refs.is_reference_entry(line) is True
        assert writer_marker_refs.is_reference_line(line) is True

    @pytest.mark.parametrize(
        "line",
        [
            "",
            "   ",
            "In 1979, motion picture technology changed rapidly.",
            "The manual (2022) describes policy.",
            "The book is currently in press and forthcoming next spring.",
            "Smith (2020) argues that corridor capacity fell.",
        ],
    )
    def test_is_reference_line_negative(self, line: str) -> None:
        assert writer_marker_refs.is_reference_line(line) is False

    def test_is_reference_line_rejects_non_string(self) -> None:
        assert writer_marker_refs.is_reference_line(None) is False  # type: ignore[arg-type]


class TestReferenceHits:
    def test_detects_headings_inline_labels_and_entries(self) -> None:
        text = (
            "Normal paragraph with no year.\n"
            "## References\n"
            "References: Smith, A. (2020). Urban housing. London: Routledge.\n"
            "1. *Jones, B.* (2019). Study. Available at: https://example.com/study\n"
            "Works Cited\n"
        )
        hits = writer_marker_refs.reference_hits(text)
        assert hits == [
            "## References",
            "References: Smith, A. (2020). Urban housing. London: Routledge.",
            "1. *Jones, B.* (2019). Study. Available at: https://example.com/study",
            "Works Cited",
        ]

    def test_returns_empty_for_clean_prose(self) -> None:
        assert writer_marker_refs.reference_hits("Plain prose without dates or headings.") == []
        assert writer_marker_refs.reference_hits("The manual (2022) describes policy.") == []


class TestWriterMarkersReexportIdentity:
    def test_reexported_functions_and_constants_are_identical(self) -> None:
        assert writer_markers.is_reference_line is writer_marker_refs.is_reference_line
        assert writer_markers._reference_hits is writer_marker_refs.reference_hits
        assert writer_markers._has_available_ref_entry is writer_marker_refs.has_available_ref_entry
        assert (
            writer_markers._has_place_publisher_tail is writer_marker_refs.has_place_publisher_tail
        )
        assert writer_markers._REF_HEADING is writer_marker_refs.REF_HEADING
        assert writer_markers._YEAR_OR_ND is writer_marker_refs.YEAR_OR_ND
        assert writer_markers._MONTHS is writer_marker_refs.MONTHS
        assert writer_markers._NAME_WORD is writer_marker_refs.NAME_WORD
        assert writer_markers._SURNAME_EXPR is writer_marker_refs.SURNAME_EXPR
        assert writer_markers._DOTTED_INITIALS is writer_marker_refs.DOTTED_INITIALS
        assert writer_markers._PAREN_SPAN is writer_marker_refs.PAREN_SPAN
        assert writer_markers._ORG_CONNECTOR_WORDS is writer_marker_refs.ORG_CONNECTOR_WORDS
        assert writer_markers._NON_AUTHOR_WORDS is writer_marker_refs.NON_AUTHOR_WORDS
