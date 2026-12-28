from __future__ import annotations

import pytest

from camp_cite.model import Contributor, FieldProvenance, PartialDate, SourceCard, SourceType
from camp_cite.styles import _parse_common, _parse_dates_urls


def test_parse_common_reexports_moved_symbols() -> None:
    for name in (
        "_YEAR_CORE_RE",
        "_MONTH_MAP",
        "_DAY_MONTH_UK_RE",
        "find_double_quoted_spans",
        "is_strictly_inside_quotes",
        "normalize_year_token",
        "parse_date_paren_content",
        "parse_accessed_date",
        "url_hostname",
        "extract_doi_or_url",
        "is_preprint_url_or_repo",
        "tag_parsed_provenance",
        "strip_doi_and_urls_common",
        "base_year_key",
    ):
        assert getattr(_parse_common, name) is getattr(_parse_dates_urls, name)


def test_find_double_quoted_spans_and_membership() -> None:
    text = 'See "alpha (2020)" and \u201cbeta (2021)\u201d plus "unclosed\nnext (2022) word'
    spans = _parse_dates_urls.find_double_quoted_spans(text)
    assert [text[s:e] for s, e in spans] == ['"alpha (2020)"', "\u201cbeta (2021)\u201d"]

    alpha_start = text.index("alpha")
    alpha_end = alpha_start + len("alpha (2020)")
    assert _parse_dates_urls.is_strictly_inside_quotes(alpha_start, alpha_end, spans)
    assert not _parse_dates_urls.is_strictly_inside_quotes(spans[0][0], alpha_end, spans)
    assert not _parse_dates_urls.is_strictly_inside_quotes(0, 5, ())

    next_start = text.index("(2022)")
    assert not _parse_dates_urls.is_strictly_inside_quotes(next_start, next_start + 6, spans)


def test_find_double_quoted_spans_ignores_non_opening_straight_quotes() -> None:
    text = 'height 5" and (Smith 2020) "quoted" ok'
    spans = _parse_dates_urls.find_double_quoted_spans(text)
    assert [text[s:e] for s, e in spans] == ['"quoted"']


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2020", ("2020", "dated", 2020, "")),
        ("2020a", ("2020a", "dated", 2020, "a")),
        ("1984/2020", ("2020", "dated", 2020, "")),
        ("ca. 1859/2010b", ("2010b", "dated", 2010, "b")),
        ("n.d.", ("nd", "no_date", None, "")),
        ("n.d.-a", ("nda", "no_date", None, "a")),
        ("n.d. b", ("ndb", "no_date", None, "b")),
        ("no date c", ("ndc", "no_date", None, "c")),
        ("n.d.   ", ("nd", "no_date", None, "")),
        ("in press", ("inpress", "in_press", None, "")),
        ("in press-d", ("inpressd", "in_press", None, "d")),
        ("forthcoming", ("forthcoming", "forthcoming", None, "")),
        ("forthcoming e", ("forthcominge", "forthcoming", None, "e")),
        ("circa 1900", ("circa 1900", "dated", None, "")),
    ],
)
def test_normalize_year_token(raw: str, expected: tuple[str, str, int | None, str]) -> None:
    assert _parse_dates_urls.normalize_year_token(raw) == expected


def test_parse_date_paren_content() -> None:
    d_nd, suf, norm = _parse_dates_urls.parse_date_paren_content("n.d.-a")
    assert (d_nd.status, d_nd.raw, suf, norm) == ("no_date", "n.d.-a", "a", "nda")

    d_ip, suf, norm = _parse_dates_urls.parse_date_paren_content("in press-b")
    assert (d_ip.status, d_ip.raw, suf, norm) == ("in_press", "in press", "b", "inpressb")

    d_fc, suf, norm = _parse_dates_urls.parse_date_paren_content("forthcoming")
    assert (d_fc.status, d_fc.raw, suf, norm) == ("forthcoming", "forthcoming", "", "forthcoming")

    d_us, suf, norm = _parse_dates_urls.parse_date_paren_content("2023a", "May 14")
    assert (d_us.year, d_us.month, d_us.day, suf, norm) == (2023, 5, 14, "a", "2023a")

    d_uk, _, _ = _parse_dates_urls.parse_date_paren_content("2023", "14 Sept.")
    assert (d_uk.year, d_uk.month, d_uk.day) == (2023, 9, 14)

    d_mo, _, _ = _parse_dates_urls.parse_date_paren_content("2023", "Oct.")
    assert (d_mo.year, d_mo.month, d_mo.day) == (2023, 10, None)

    d_season, _, _ = _parse_dates_urls.parse_date_paren_content("2023", "Spring")
    assert (d_season.year, d_season.season) == (2023, "Spring")

    d_bad_day, _, _ = _parse_dates_urls.parse_date_paren_content("2023", "May 42")
    assert (d_bad_day.year, d_bad_day.month, d_bad_day.day) == (2023, 5, None)


def test_parse_accessed_date() -> None:
    assert _parse_dates_urls.parse_accessed_date("  . ") is None

    iso = _parse_dates_urls.parse_accessed_date("2024-05-14")
    assert iso == PartialDate(year=2024, month=5, day=14, status="published")

    uk = _parse_dates_urls.parse_accessed_date("14 May 2024.")
    assert uk == PartialDate(year=2024, month=5, day=14, status="published")

    us = _parse_dates_urls.parse_accessed_date("May 14, 2024")
    assert us == PartialDate(year=2024, month=5, day=14, status="published")

    my = _parse_dates_urls.parse_accessed_date("May 2024")
    assert my == PartialDate(year=2024, month=5, status="published")

    invalid = _parse_dates_urls.parse_accessed_date("2024-13-40")
    assert invalid == PartialDate(raw="2024-13-40", status="published")


def test_url_hostname() -> None:
    assert _parse_dates_urls.url_hostname("https://ArXiv.org/abs/2301.00001") == "arxiv.org"
    assert _parse_dates_urls.url_hostname("http://[::1") == ""
    assert _parse_dates_urls.url_hostname("") == ""


def test_extract_doi_or_url() -> None:
    assert _parse_dates_urls.extract_doi_or_url("  ") == ("", "", "")
    assert _parse_dates_urls.extract_doi_or_url("https://doi.org/10.1000/AbC.123.") == (
        "10.1000/AbC.123",
        "",
        "",
    )
    assert _parse_dates_urls.extract_doi_or_url("https://doi.org/") == ("", "https://doi.org/", "")
    assert _parse_dates_urls.extract_doi_or_url(
        "https://example.org/ref?next=https://doi.org/10.1000/fake"
    ) == ("", "https://example.org/ref?next=https://doi.org/10.1000/fake", "")
    assert _parse_dates_urls.extract_doi_or_url("doi: 10.1000/xyz456,") == (
        "10.1000/xyz456",
        "",
        "",
    )
    assert _parse_dates_urls.extract_doi_or_url("10.1000/bare789.") == ("10.1000/bare789", "", "")
    assert _parse_dates_urls.extract_doi_or_url("https://arxiv.org/abs/2301.12345v2") == (
        "",
        "https://arxiv.org/abs/2301.12345v2",
        "2301.12345v2",
    )
    assert _parse_dates_urls.extract_doi_or_url("https://example.org/paper?x=1") == (
        "",
        "https://example.org/paper?x=1",
        "",
    )
    assert _parse_dates_urls.extract_doi_or_url("not a locator") == ("", "", "")


def test_is_preprint_url_or_repo() -> None:
    assert _parse_dates_urls.is_preprint_url_or_repo("https://arxiv.org/abs/2301.00001", "")
    assert _parse_dates_urls.is_preprint_url_or_repo("https://papers.ssrn.com/sol3/123", "")
    assert _parse_dates_urls.is_preprint_url_or_repo("", "BioRxiv")
    assert not _parse_dates_urls.is_preprint_url_or_repo("https://example.org/journal", "Nature")


def test_tag_parsed_provenance() -> None:
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2022),
        title="Sample study",
        doi="10.1000/test",
        field_provenance={"note": FieldProvenance.USER_SUPPLIED},
    )
    tagged = _parse_dates_urls.tag_parsed_provenance(card)
    assert tagged.field_provenance["source_type"] == FieldProvenance.PARSED_REFERENCE
    assert tagged.field_provenance["authors"] == FieldProvenance.PARSED_REFERENCE
    assert tagged.field_provenance["published_date"] == FieldProvenance.PARSED_REFERENCE
    assert tagged.field_provenance["title"] == FieldProvenance.PARSED_REFERENCE
    assert tagged.field_provenance["doi"] == FieldProvenance.PARSED_REFERENCE
    assert tagged.field_provenance["note"] == FieldProvenance.USER_SUPPLIED
    assert "url" not in tagged.field_provenance
    assert "volume" not in tagged.field_provenance

    other_card = SourceCard(source_id="S2", source_type=SourceType.OTHER)
    assert _parse_dates_urls.tag_parsed_provenance(other_card).field_provenance == {}


def test_strip_doi_and_urls_common() -> None:
    rem, doi, url, ax, notes = _parse_dates_urls.strip_doi_and_urls_common(
        "Title <https://arxiv.org/abs/2301.00001> doi:10.1000/abc."
    )
    assert rem == "Title"
    assert doi == "10.1000/abc"
    assert url == "https://arxiv.org/abs/2301.00001"
    assert ax == "2301.00001"
    assert notes == []

    rem2, doi2, url2, ax2, _ = _parse_dates_urls.strip_doi_and_urls_common(
        "Title <https://doi.org/10.1000/angle> extra"
    )
    assert (rem2, doi2, url2, ax2) == ("Title extra", "10.1000/angle", "", "")

    rem3, doi3, url3, ax3, _ = _parse_dates_urls.strip_doi_and_urls_common(
        "Title https://example.org/doc."
    )
    assert (rem3, doi3, url3, ax3) == ("Title", "", "https://example.org/doc", "")


@pytest.mark.parametrize(
    ("year_norm", "expected"),
    [
        ("", ""),
        ("2020a", "2020"),
        ("2020", "2020"),
        ("nda", "nd"),
        ("nd", "nd"),
        ("inpressb", "inpress"),
        ("inpress", "inpress"),
        ("forthcomingc", "forthcoming"),
        ("forthcoming", "forthcoming"),
        ("other", "other"),
    ],
)
def test_base_year_key(year_norm: str, expected: str) -> None:
    assert _parse_dates_urls.base_year_key(year_norm) == expected
