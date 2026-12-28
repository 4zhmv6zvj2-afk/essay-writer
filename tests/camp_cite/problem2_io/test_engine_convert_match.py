"""Unit tests for Camp Cite convert citation matching, enrichment, and text-splitting helpers."""

from __future__ import annotations

import re

from camp_cite import Contributor, PartialDate, ReferenceEntry, SourceCard, SourceType, TextRun
from camp_cite._engine_convert_match import (
    apply_text_replacements,
    attach_narrative_possessive,
    enrich_missing_target_fields,
    match_item_to_references,
    strip_placeholder_entry,
)
from camp_cite.docx_io import DocxSpanReplacement
from camp_cite.engine import (
    _NON_REGISTRY_TITLE_TYPES,
    _PLACEHOLDER_RE,
    _merge_resolved_card,
    _split_plain_text_draft,
    _split_plain_text_preserving_appendix,
)
from camp_cite.registry import get_style


class _StubResolver:
    def __init__(
        self,
        *,
        doi_map: dict[str, SourceCard] | None = None,
        query_results: tuple[SourceCard, ...] = (),
    ) -> None:
        self.doi_map = doi_map or {}
        self.query_results = query_results
        self.doi_calls: list[str] = []
        self.query_calls: list[tuple[str, str, int | None]] = []

    def resolve_doi(self, doi: str) -> SourceCard | None:
        self.doi_calls.append(doi)
        return self.doi_map.get(doi)

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        self.query_calls.append((title, author, year))
        return self.query_results


def _person(family: str, given: str = "") -> Contributor:
    return Contributor(family=family, given=given)


def _org(literal: str, abbreviation: str = "") -> Contributor:
    return Contributor(
        literal=literal,
        is_organisation=True,
        organisation_abbreviation=abbreviation,
    )


def _card(
    source_id: str,
    *,
    authors: tuple[Contributor, ...] = (),
    editors: tuple[Contributor, ...] = (),
    title: str = "Sample study",
    year: int | None = 2020,
    source_type: SourceType = SourceType.JOURNAL_ARTICLE,
    doi: str = "",
    container_title: str = "",
    volume: str = "",
    issue: str = "",
    pages: str = "",
    publisher: str = "",
    has_et_al: bool = False,
) -> SourceCard:
    return SourceCard(
        source_id=source_id,
        source_type=source_type,
        title=title,
        authors=authors,
        editors=editors,
        published_date=PartialDate(year=year) if year is not None else None,
        doi=doi,
        container_title=container_title,
        volume=volume,
        issue=issue,
        pages=pages,
        publisher=publisher,
        has_et_al=has_et_al,
    )


def test_match_item_to_references_linked_and_orphan() -> None:
    smith = _card("s1", authors=(_person("Smith", "Alice"),), year=2020)
    who = _card(
        "s2",
        authors=(_org("World Health Organization", abbreviation="WHO"),),
        year=2021,
    )
    records = [(smith, "2020", ""), (who, "2021", "")]

    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2020", "author_text": "Smith"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "s1")

    assert match_item_to_references(
        {"lead_key": "who", "year_norm": "2021", "author_text": "WHO"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "s2")

    assert match_item_to_references(
        {"lead_key": "", "year_norm": "2020", "author_text": ""},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("orphan", "")

    assert match_item_to_references(
        {"lead_key": "jones", "year_norm": "2020", "author_text": "Jones"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("orphan", "")

    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2022", "author_text": "Smith"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("orphan", "")


def test_match_item_to_references_year_suffix_and_base_year_collisions() -> None:
    s20a = _card("s20a", authors=(_person("Smith", "Alice"),), year=2020)
    s20b = _card("s20b", authors=(_person("Smith", "Alice"),), year=2020)
    nda = _card("nda", authors=(_person("Adams", "Bob"),), year=None)
    ndb = _card("ndb", authors=(_person("Adams", "Bob"),), year=None)
    ipa = _card("ipa", authors=(_person("Clark", "Cara"),), year=None)
    ipb = _card("ipb", authors=(_person("Clark", "Cara"),), year=None)
    records = [
        (s20a, "2020a", "a"),
        (s20b, "2020b", "b"),
        (nda, "nda", "a"),
        (ndb, "ndb", "b"),
        (ipa, "inpressa", "a"),
        (ipb, "inpressb", "b"),
    ]

    assert match_item_to_references(
        {
            "lead_key": "smith",
            "year_norm": "2020a",
            "year_suffix": "a",
            "author_text": "Smith",
        },
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "s20a")

    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2020", "year_suffix": "", "author_text": "Smith"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("ambiguous", "")

    assert match_item_to_references(
        {"lead_key": "adams", "year_norm": "nd", "year_suffix": "", "author_text": "Adams"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("ambiguous", "")

    assert match_item_to_references(
        {"lead_key": "clark", "year_norm": "inpress", "year_suffix": "", "author_text": "Clark"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("ambiguous", "")


def test_match_item_to_references_ambiguous_et_al() -> None:
    elided = _card(
        "e1",
        authors=(_person("Brown", "Kate"),),
        year=2022,
        has_et_al=True,
    )
    records = [(elided, "2022", "")]

    assert match_item_to_references(
        {
            "lead_key": "brown",
            "year_norm": "2022",
            "author_text": "Brown et al.",
            "has_et_al": True,
        },
        records,
        source_et_al_from=3,
        target_et_al_from=4,
    ) == ("ambiguous-et-al", "e1")

    assert match_item_to_references(
        {
            "lead_key": "patel",
            "year_norm": "2022",
            "author_text": "Patel et al.",
            "has_et_al": True,
        },
        records,
        source_et_al_from=3,
        target_et_al_from=4,
    ) == ("ambiguous-et-al", "")


def test_match_item_to_references_initials_exact_and_prefix() -> None:
    smith_ak = _card("ak", authors=(_person("Smith", "AK"),), year=2021)
    smith_akm = _card("akm", authors=(_person("Smith", "Alice Kate Maria"),), year=2021)
    smith_b = _card("b", authors=(_person("Smith", "Ben"),), year=2021)
    records = [(smith_ak, "2021", ""), (smith_akm, "2021", ""), (smith_b, "2021", "")]

    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2021", "author_text": "Smith, A K"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "ak")

    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2021", "author_text": "A. K. M. Smith"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "akm")

    records_prefix = [(smith_akm, "2021", ""), (smith_b, "2021", "")]
    assert match_item_to_references(
        {"lead_key": "smith", "year_norm": "2021", "author_text": "A. K. Smith"},
        records_prefix,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "akm")


def test_match_item_to_references_multi_vs_single_author_disambiguation() -> None:
    single = _card("one", authors=(_person("Lee", "Mia"),), year=2020)
    pair = _card("two", authors=(_person("Lee", "Mia"), _person("Chen", "Dan")), year=2020)
    trio = _card(
        "three",
        authors=(_person("Lee", "Mia"), _person("Chen", "Dan"), _person("Ng", "Eve")),
        year=2020,
    )
    records = [(single, "2020", ""), (pair, "2020", ""), (trio, "2020", "")]

    assert match_item_to_references(
        {
            "lead_key": "lee",
            "year_norm": "2020",
            "author_text": "Lee and Chen",
            "has_et_al": False,
        },
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "two")

    assert match_item_to_references(
        {
            "lead_key": "lee",
            "year_norm": "2020",
            "author_text": "Lee et al.",
            "has_et_al": True,
        },
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "three")


def test_match_item_to_references_anonymous_title_and_statute_embedded_year() -> None:
    anon = _card("anon1", title="Annual Policy Report", year=2023)
    statute = _card(
        "stat1",
        title="Equality Act 2010",
        year=2010,
        source_type=SourceType.LEGISLATION,
    )
    statute_slash = _card(
        "stat2",
        title="Privacy Act 2020/12",
        year=2020,
        source_type=SourceType.LEGISLATION,
    )
    records = [(anon, "2023", ""), (statute, "2010", ""), (statute_slash, "2020", "")]

    assert match_item_to_references(
        {
            "lead_key": "annual policy report",
            "year_norm": "2023",
            "author_text": "Annual Policy Report",
        },
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "anon1")

    assert match_item_to_references(
        {"lead_key": "equality act", "year_norm": "2010", "author_text": "Equality Act"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "stat1")

    assert match_item_to_references(
        {"lead_key": "privacy act", "year_norm": "2020", "author_text": "Privacy Act"},
        records,
        source_et_al_from=3,
        target_et_al_from=3,
    ) == ("linked", "stat2")


def test_enrich_missing_target_fields_doi_and_query_paths() -> None:
    target_plugin = get_style("apa7")

    incomplete_doi = _card(
        "d1",
        authors=(_person("Smith", "Alice"),),
        title="Urban transit reform",
        year=2022,
        doi="10.1000/example.1",
    )
    matching_doi = _card(
        "r1",
        authors=(_person("Smith", "Alice"),),
        title="Urban transit reform",
        year=2022,
        doi="https://doi.org/10.1000/example.1",
        container_title="Transport Policy",
        volume="10",
        pages="1-12",
    )
    resolver = _StubResolver(doi_map={"10.1000/example.1": matching_doi})
    enriched, filled = enrich_missing_target_fields(
        incomplete_doi,
        target_plugin=target_plugin,
        resolver=resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert resolver.doi_calls == ["10.1000/example.1"]
    assert resolver.query_calls == []
    assert filled == 3
    assert enriched.container_title == "Transport Policy"
    assert enriched.volume == "10"
    assert enriched.pages == "1-12"

    mismatch_resolver = _StubResolver(
        doi_map={
            "10.1000/example.1": _card(
                "r2",
                authors=(_person("Smith", "Alice"),),
                title="Different paper",
                year=2022,
                doi="10.1000/example.999",
                container_title="Other Journal",
            )
        }
    )
    unchanged, zero = enrich_missing_target_fields(
        incomplete_doi,
        target_plugin=target_plugin,
        resolver=mismatch_resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert unchanged == incomplete_doi
    assert zero == 0

    incomplete_title = _card(
        "t1",
        authors=(_person("Lee", "Mia"),),
        title="Coastal flooding adaptation strategies",
        year=2021,
    )
    title_match = _card(
        "r3",
        authors=(_person("Lee", "Mia"),),
        title="Coastal flooding adaptation strategies",
        year=2021,
        container_title="Climate Review",
        doi="10.1000/example.2",
    )
    title_resolver = _StubResolver(query_results=(title_match,))
    enriched_t, filled_t = enrich_missing_target_fields(
        incomplete_title,
        target_plugin=target_plugin,
        resolver=title_resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert title_resolver.query_calls == [("Coastal flooding adaptation strategies", "Lee", 2021)]
    assert filled_t == 2
    assert enriched_t.doi == "10.1000/example.2"

    low_overlap_resolver = _StubResolver(
        query_results=(
            _card(
                "r4",
                title="Unrelated quantum chemistry topic",
                year=2021,
                container_title="Chem Journal",
            ),
        )
    )
    same_t, zero_t = enrich_missing_target_fields(
        incomplete_title,
        target_plugin=target_plugin,
        resolver=low_overlap_resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert same_t == incomplete_title
    assert zero_t == 0

    wrong_year_resolver = _StubResolver(
        query_results=(
            _card(
                "r5",
                title="Coastal flooding adaptation strategies",
                year=2019,
                container_title="Climate Review",
            ),
        )
    )
    same_yr, zero_yr = enrich_missing_target_fields(
        incomplete_title,
        target_plugin=target_plugin,
        resolver=wrong_year_resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert same_yr == incomplete_title
    assert zero_yr == 0

    statute = _card(
        "leg1",
        title="Climate Act 2021",
        year=2021,
        source_type=SourceType.LEGISLATION,
    )
    skip_resolver = _StubResolver(query_results=(title_match,))
    same_leg, zero_leg = enrich_missing_target_fields(
        statute,
        target_plugin=target_plugin,
        resolver=skip_resolver,
        merge_resolved_card=_merge_resolved_card,
        non_registry_title_types=_NON_REGISTRY_TITLE_TYPES,
    )
    assert skip_resolver.query_calls == []
    assert same_leg == statute
    assert zero_leg == 0


def test_apply_text_replacements_guards_and_prose_diff() -> None:
    text = "Intro (Smith and Jones, 2020) and (Lee, 2021) outro."
    assert apply_text_replacements(text, []) == (text, 0)

    good_first = DocxSpanReplacement(
        start=6,
        end=29,
        expected_text="(Smith and Jones, 2020)",
        replacement_runs=(TextRun("(Smith & Jones, 2020)"),),
    )
    overlapping = DocxSpanReplacement(
        start=20,
        end=34,
        expected_text="nes, 2020) and",
        replacement_runs=(TextRun("BAD"),),
    )
    mismatched = DocxSpanReplacement(
        start=34,
        end=45,
        expected_text="(Wrong, 99)",
        replacement_runs=(TextRun("BAD"),),
    )
    updated, diff = apply_text_replacements(text, [mismatched, overlapping, good_first])
    assert updated == "Intro (Smith & Jones, 2020) and (Lee, 2021) outro."
    assert diff == 0


def test_attach_narrative_possessive_roman_italic_and_noop() -> None:
    roman_runs = (TextRun("Smith (2020)"),)
    assert attach_narrative_possessive(roman_runs, "\u2019s") == (TextRun("Smith\u2019s (2020)"),)

    italic_runs = (TextRun("The Guardian (2020)", italic=True),)
    assert attach_narrative_possessive(italic_runs, "'s") == (
        TextRun("The Guardian", italic=True),
        TextRun("'s"),
        TextRun(" (2020)", italic=True),
    )

    no_paren = (TextRun("Smith 2020"),)
    assert attach_narrative_possessive(no_paren, "'s") == no_paren
    assert attach_narrative_possessive(roman_runs, "") == roman_runs
    assert attach_narrative_possessive((), "'s") == ()


def test_strip_placeholder_entry_strips_and_preserves() -> None:
    with_placeholder = ReferenceEntry(
        source_id="p1",
        text="Smith, A. (2020). Title. [missing publisher].",
        runs=(
            TextRun("Smith, A. (2020). Title. "),
            TextRun("[missing publisher]"),
            TextRun("."),
        ),
    )
    cleaned = strip_placeholder_entry(with_placeholder, placeholder_re=_PLACEHOLDER_RE)
    assert cleaned.text == "Smith, A. (2020). Title. ."
    assert len(cleaned.runs) == 2

    clean_entry = ReferenceEntry(
        source_id="p2",
        text="Lee, M. (2021). Study.",
        runs=(TextRun("Lee, M. (2021). Study."),),
    )
    assert (
        strip_placeholder_entry(clean_entry, placeholder_re=re.compile(r"\[missing[^\]]*\]"))
        == clean_entry
    )


def test_split_plain_text_draft_matches_preserving_appendix() -> None:
    draft = "\n".join(
        [
            "First body paragraph.",
            "",
            "Second body paragraph.",
            "References",
            "Smith, A. (2020). Paper.",
            "Appendix A: Notes",
            "Extra appendix line.",
        ]
    )
    body_a, refs_a, heading_a, post_ref = _split_plain_text_preserving_appendix(draft)
    body_b, refs_b, heading_b, app_count = _split_plain_text_draft(draft)

    assert body_b == body_a
    assert refs_b == refs_a
    assert heading_b == heading_a == "References"
    assert app_count == len(post_ref) == 2
    assert post_ref == ["Appendix A: Notes", "Extra appendix line."]
