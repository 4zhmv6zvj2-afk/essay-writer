from __future__ import annotations

import string

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import camp_cite
from camp_cite.model import (
    CitationCluster,
    CitationForm,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
)
from camp_cite.names import fold_sort_text

STYLES: tuple[str, ...] = ("harvard_ctr", "harvard_au", "apa7")
DIRECTED_STYLE_PAIRS: tuple[tuple[str, str], ...] = tuple(
    (src, dst) for src in STYLES for dst in STYLES if src != dst
)
PROP_SETTINGS = settings(max_examples=50, deadline=None, database=None)

_GIVENS = st.sampled_from(
    [
        "Ada",
        "Alice",
        "Benjamin",
        "Clara",
        "David",
        "Elena",
        "Hannah",
        "James",
        "Jean-Luc",
        "Lucas",
        "María",
        "Maya",
        "Noah",
        "Priya",
        "Rachel",
        "Samuel",
    ]
)

_SURNAMES = st.sampled_from(
    [
        "Adams",
        "Baker",
        "Brown",
        "Chen",
        "Clark",
        "Davis",
        "de la Cruz",
        "du Bois",
        "Evans",
        "Foster",
        "García-Lamarca",
        "Green",
        "Harris",
        "Jones",
        "Khan",
        "Lee",
        "Miller",
        "Müller",
        "O'Connor",
        "Patel",
        "Reed",
        "Smith",
        "Sørensen",
        "Taylor",
        "Turner",
        "van der Berg",
        "von Neumann",
        "Wilson",
    ]
)

_ORGANISATIONS = st.sampled_from(
    [
        "World Health Organization",
        "Department for Education",
        "European Commission",
        "Australian Bureau of Statistics",
        "International Energy Agency",
        "United Nations",
    ]
)

_TITLES = st.sampled_from(
    [
        "Urban transport policy outcomes",
        "Coastal flood resilience planning",
        "Energy grid storage integration",
        "Public housing supply dynamics",
        "Regional rail accessibility review",
        "Primary care workforce retention",
        "Watershed allocation frameworks",
        "Thermal comfort retrofit trials",
        "Municipal waste diversion rates",
        "Digital literacy assessment trends",
    ]
)

_CONTAINERS = st.sampled_from(
    [
        "Transport Policy",
        "Urban Studies",
        "Energy Policy",
        "Water Resources Research",
        "Health Economics",
        "Journal of Mobility",
    ]
)

_PUBLISHERS = st.sampled_from(
    [
        "Oxford University Press",
        "Routledge",
        "Harbour Press",
        "Policy Books",
    ]
)

_PLACES = st.sampled_from(["London", "Oxford", "Sydney", "Melbourne", "Bristol"])
_YEARS = st.integers(min_value=1995, max_value=2025)
_MONTHS = st.integers(min_value=1, max_value=12)
_DAYS = st.integers(min_value=1, max_value=28)


@st.composite
def _page_range_strategy(draw: st.DrawFn) -> str:
    start = draw(st.integers(min_value=1, max_value=400))
    span = draw(st.integers(min_value=2, max_value=40))
    return f"{start}-{start + span}"


@st.composite
def _doi_strategy(draw: st.DrawFn) -> str:
    registrant = draw(st.integers(min_value=1000, max_value=9999))
    suffix = draw(
        st.text(
            alphabet=string.ascii_lowercase + string.digits,
            min_size=4,
            max_size=10,
        )
    )
    return f"10.{registrant}/cc.{suffix}"


@st.composite
def _authors_strategy(draw: st.DrawFn) -> tuple[Contributor, ...]:
    is_org = draw(st.booleans())
    if is_org:
        org = draw(_ORGANISATIONS)
        return (Contributor(literal=org, is_organisation=True),)
    count = draw(st.integers(min_value=1, max_value=5))
    surnames = draw(st.lists(_SURNAMES, min_size=count, max_size=count, unique=True))
    givens = draw(st.lists(_GIVENS, min_size=count, max_size=count))
    return tuple(
        Contributor(family=surname, given=given)
        for surname, given in zip(surnames, givens, strict=True)
    )


@st.composite
def _source_card_strategy(
    draw: st.DrawFn,
    *,
    source_id: str = "S1",
    require_doi: bool | None = None,
) -> SourceCard:
    source_type = draw(
        st.sampled_from(
            [
                SourceType.JOURNAL_ARTICLE,
                SourceType.BOOK,
                SourceType.WEBPAGE,
            ]
        )
    )
    authors = draw(_authors_strategy())
    year = draw(_YEARS)
    title = draw(_TITLES)
    include_doi = draw(st.booleans()) if require_doi is None else require_doi
    doi = draw(_doi_strategy()) if include_doi else ""

    if source_type == SourceType.JOURNAL_ARTICLE:
        return SourceCard(
            source_id=source_id,
            source_type=source_type,
            authors=authors,
            published_date=PartialDate(year=year),
            title=title,
            container_title=draw(_CONTAINERS),
            volume=str(draw(st.integers(min_value=1, max_value=95))),
            issue=str(draw(st.integers(min_value=1, max_value=12))),
            pages=draw(_page_range_strategy()),
            doi=doi,
        )

    if source_type == SourceType.BOOK:
        return SourceCard(
            source_id=source_id,
            source_type=source_type,
            authors=authors,
            published_date=PartialDate(year=year),
            title=title,
            publisher=draw(_PUBLISHERS),
            publisher_place=draw(_PLACES),
            doi=doi,
        )

    return SourceCard(
        source_id=source_id,
        source_type=source_type,
        authors=authors,
        published_date=PartialDate(year=year),
        accessed_date=PartialDate(
            year=2026,
            month=draw(_MONTHS),
            day=draw(_DAYS),
        ),
        title=title,
        container_title="Policy Evidence Hub",
        url=f"https://example.org/docs/{source_id.lower()}",
        doi=doi,
    )


@st.composite
def _catalog_strategy(draw: st.DrawFn) -> list[SourceCard]:
    count = draw(st.integers(min_value=1, max_value=4))
    cards: list[SourceCard] = []
    seen_titles: set[str] = set()
    for idx in range(count):
        card = draw(_source_card_strategy(source_id=f"S{idx + 1}"))
        unique_title = card.title
        suffix = 2
        while unique_title in seen_titles:
            unique_title = f"{card.title} phase {suffix}"
            suffix += 1
        seen_titles.add(unique_title)
        if unique_title != card.title:
            card = SourceCard(**{**card.__dict__, "title": unique_title})
        cards.append(card)
    return cards


def _primary_author_key(card: SourceCard) -> str:
    first = card.authors[0]
    return fold_sort_text(first.literal if first.is_organisation else first.family)


def _all_author_keys(card: SourceCard) -> tuple[str, ...]:
    return tuple(
        fold_sort_text(author.literal if author.is_organisation else author.family)
        for author in card.authors
    )


def _locator_strategy() -> st.SearchStrategy[Locator]:
    return st.one_of(
        st.builds(
            lambda p: Locator(kind="page", value=str(p)),
            st.integers(min_value=1, max_value=400),
        ),
        st.builds(
            lambda p, d: Locator(kind="page_range", value=str(p), end_value=str(p + d)),
            st.integers(min_value=1, max_value=350),
            st.integers(min_value=1, max_value=20),
        ),
    )


@pytest.mark.parametrize("style_id", STYLES)
@PROP_SETTINGS
@given(cards=_catalog_strategy())
def test_generate_check_self_consistency(style_id: str, cards: list[SourceCard]) -> None:
    generated = camp_cite.generate(cards, style_id=style_id)
    assert len(generated.entries) == len(cards)
    assert len(generated.citations) == len(cards)

    body = " ".join(
        (
            f"Prior research supports this claim {cit.parenthetical}."
            if idx % 2 == 0
            else f"As {cit.narrative} reported, prior research supports this claim."
        )
        for idx, cit in enumerate(generated.citations)
    )
    references = "\n".join(entry.text for entry in generated.entries)

    report = camp_cite.check(
        camp_cite.TextDraftInput(body=body, references=references),
        style_id=style_id,
    )
    blocking_errors = [issue for issue in report.issues if issue.severity == "error"]
    assert blocking_errors == [], (
        f"style={style_id} errors={blocking_errors}\nbody={body}\nrefs={references}"
    )


@pytest.mark.parametrize("style_id", STYLES)
@PROP_SETTINGS
@given(card=_source_card_strategy())
def test_generate_parse_regenerate_preservation(style_id: str, card: SourceCard) -> None:
    plugin = camp_cite.get_style(style_id)
    generated = camp_cite.generate([card], style_id=style_id)
    ref_text = generated.entries[0].text
    assert ref_text

    parsed = plugin.parse_references(ref_text)
    assert len(parsed) == 1
    candidate = parsed[0]
    assert candidate.confidence in {"high", "medium"}, (
        f"style={style_id} ref={ref_text!r} conf={candidate.confidence!r} warnings={candidate.warnings}"
    )
    assert candidate.card is not None
    assert candidate.card.authors, f"style={style_id} missing authors parsed from {ref_text!r}"
    assert candidate.card.published_date is not None
    assert card.published_date is not None
    assert candidate.card.published_date.year == card.published_date.year

    expected_primary = _primary_author_key(card)
    parsed_primary = _primary_author_key(candidate.card)
    assert parsed_primary == expected_primary, (
        f"style={style_id} expected={expected_primary!r} parsed={parsed_primary!r} ref={ref_text!r}"
    )

    regenerated = camp_cite.generate([candidate.card], style_id=style_id)
    regen_text = regenerated.entries[0].text
    assert expected_primary in fold_sort_text(regen_text)
    assert str(card.published_date.year) in regen_text


def _split_body_and_references(text: str) -> tuple[str, str]:
    marker = "\n\nReferences\n"
    assert marker in text, f"Expected References section in converted text: {text!r}"
    body_part, ref_part = text.split(marker, 1)
    return body_part, ref_part


def _assert_converted_preserves_metadata(
    converted_text: str,
    *,
    card: SourceCard,
    locator: Locator,
    src_style: str,
    dst_style: str,
) -> None:
    body_part, ref_part = _split_body_and_references(converted_text)
    body_folded = fold_sort_text(body_part)
    ref_folded = fold_sort_text(ref_part)

    assert card.published_date is not None and card.published_date.year is not None
    year_str = str(card.published_date.year)
    assert year_str in body_part, f"{src_style}->{dst_style} dropped year in body {body_part!r}"
    assert year_str in ref_part, f"{src_style}->{dst_style} dropped year in ref {ref_part!r}"

    lead_key = _primary_author_key(card)
    assert lead_key in body_folded, (
        f"{src_style}->{dst_style} dropped lead author {lead_key!r} in body {body_part!r}"
    )
    for surname_key in _all_author_keys(card):
        assert surname_key in ref_folded, (
            f"{src_style}->{dst_style} dropped author {surname_key!r} in ref {ref_part!r}"
        )

    if locator.kind == "page":
        assert locator.value in body_part, (
            f"{src_style}->{dst_style} dropped page {locator.value!r} in body {body_part!r}"
        )
    else:
        assert locator.end_value is not None
        assert locator.value in body_part and locator.end_value in body_part, (
            f"{src_style}->{dst_style} dropped page range {locator.value}-{locator.end_value} in body {body_part!r}"
        )

    if card.doi:
        assert card.doi.casefold() in ref_part.casefold(), (
            f"{src_style}->{dst_style} dropped DOI {card.doi!r} in ref {ref_part!r}"
        )


@pytest.mark.parametrize(("src_style", "dst_style"), DIRECTED_STYLE_PAIRS)
@PROP_SETTINGS
@given(
    card=_source_card_strategy(require_doi=None),
    locator=_locator_strategy(),
    form=st.sampled_from(["parenthetical", "narrative"]),
)
def test_directed_style_conversion_and_roundtrip(
    src_style: str,
    dst_style: str,
    card: SourceCard,
    locator: Locator,
    form: CitationForm,
) -> None:
    src_plugin = camp_cite.get_style(src_style)
    cluster = CitationCluster(
        occurrence_id="occ-1",
        form=form,
        items=(CitationItem(source_id=card.source_id, locator=locator),),
        position_index=0,
    )
    plan = src_plugin.plan_document([card], [cluster])
    rendered_cit = src_plugin.render_cluster(cluster, plan).inline_text
    rendered_ref = src_plugin.render_bibliography(plan)[0].text
    body_text = (
        f"Empirical findings support this view {rendered_cit}."
        if form == "parenthetical"
        else f"As {rendered_cit} demonstrated, empirical findings support this view."
    )
    draft = camp_cite.TextDraftInput(
        body=body_text,
        references=rendered_ref,
    )

    forward = camp_cite.convert(draft, source_style=src_style, target_style=dst_style)
    assert forward.verdict != "refused", (
        f"{src_style}->{dst_style} refused: {forward.issues}\ndraft={draft}"
    )
    assert forward.citations_converted == 1, (
        f"{src_style}->{dst_style} failed to convert citation: {forward.issues}\ndraft={draft}"
    )
    assert forward.references_converted == 1, (
        f"{src_style}->{dst_style} failed to convert reference: {forward.issues}\ndraft={draft}"
    )
    _assert_converted_preserves_metadata(
        forward.converted_text,
        card=card,
        locator=locator,
        src_style=src_style,
        dst_style=dst_style,
    )

    backward = camp_cite.convert(
        forward.converted_text,
        source_style=dst_style,
        target_style=src_style,
    )
    assert backward.verdict != "refused", (
        f"roundtrip {src_style}->{dst_style}->{src_style} refused: {backward.issues}\n"
        f"mid={forward.converted_text!r}"
    )
    assert backward.citations_converted == 1, (
        f"roundtrip {src_style}->{dst_style}->{src_style} failed to convert citation: "
        f"{backward.issues}\nmid={forward.converted_text!r}"
    )
    assert backward.references_converted == 1, (
        f"roundtrip {src_style}->{dst_style}->{src_style} failed to convert reference: "
        f"{backward.issues}\nmid={forward.converted_text!r}"
    )
    _assert_converted_preserves_metadata(
        backward.converted_text,
        card=card,
        locator=locator,
        src_style=dst_style,
        dst_style=src_style,
    )


@st.composite
def _same_author_same_year_cards_strategy(draw: st.DrawFn) -> tuple[list[SourceCard], int]:
    count = draw(st.integers(min_value=2, max_value=4))
    authors = draw(_authors_strategy())
    year = draw(_YEARS)
    titles = draw(st.lists(_TITLES, min_size=count, max_size=count, unique=True))
    order = draw(st.permutations(range(count)))
    cards: list[SourceCard] = []
    for pos in order:
        source_type = draw(
            st.sampled_from([SourceType.JOURNAL_ARTICLE, SourceType.BOOK, SourceType.WEBPAGE])
        )
        if source_type == SourceType.JOURNAL_ARTICLE:
            cards.append(
                SourceCard(
                    source_id=f"W{pos + 1}",
                    source_type=source_type,
                    authors=authors,
                    published_date=PartialDate(year=year),
                    title=titles[pos],
                    container_title="Policy Analysis Quarterly",
                    volume=str(10 + pos),
                    issue="1",
                    pages=f"{1 + pos * 10}-{8 + pos * 10}",
                )
            )
        elif source_type == SourceType.BOOK:
            cards.append(
                SourceCard(
                    source_id=f"W{pos + 1}",
                    source_type=source_type,
                    authors=authors,
                    published_date=PartialDate(year=year),
                    title=titles[pos],
                    publisher="Oxford University Press",
                    publisher_place="London",
                )
            )
        else:
            cards.append(
                SourceCard(
                    source_id=f"W{pos + 1}",
                    source_type=source_type,
                    authors=authors,
                    published_date=PartialDate(year=year),
                    accessed_date=PartialDate(year=2026, month=4, day=12),
                    title=titles[pos],
                    container_title="Policy Evidence Hub",
                    url=f"https://example.org/work-{pos + 1}",
                )
            )
    return cards, year


@pytest.mark.parametrize("style_id", STYLES)
@PROP_SETTINGS
@given(payload=_same_author_same_year_cards_strategy())
def test_same_author_same_year_suffixes_match_bibliography_order(
    style_id: str,
    payload: tuple[list[SourceCard], int],
) -> None:
    cards, year = payload
    plugin = camp_cite.get_style(style_id)
    plan = plugin.plan_document(cards)
    expected_letters = [chr(ord("a") + idx) for idx in range(len(cards))]
    actual_letters = [plan.year_suffixes.get(sid, "") for sid in plan.bibliography_order]
    assert actual_letters == expected_letters

    generated = camp_cite.generate(cards, style_id=style_id)
    assert [entry.source_id for entry in generated.entries] == list(plan.bibliography_order)
    for letter, entry, cit in zip(
        expected_letters, generated.entries, generated.citations, strict=True
    ):
        expected_year = f"{year}{letter}"
        assert entry.year_display == expected_year
        assert f"({expected_year})" in entry.text or f" {expected_year}," in entry.text
        assert expected_year in cit.parenthetical
        assert expected_year in cit.narrative

    reversed_plan = plugin.plan_document(list(reversed(cards)))
    assert reversed_plan.bibliography_order == plan.bibliography_order
    assert dict(reversed_plan.year_suffixes) == dict(plan.year_suffixes)

    body = " ".join(f"Finding confirmed {cit.parenthetical}." for cit in generated.citations)
    references = "\n".join(entry.text for entry in generated.entries)
    report = camp_cite.check(
        camp_cite.TextDraftInput(body=body, references=references),
        style_id=style_id,
    )
    blocking_errors = [issue for issue in report.issues if issue.severity == "error"]
    assert blocking_errors == [], (
        f"style={style_id} errors={blocking_errors}\nbody={body}\nrefs={references}"
    )


@st.composite
def _multi_author_collision_pair_strategy(draw: st.DrawFn) -> tuple[list[SourceCard], int]:
    year = draw(_YEARS)
    count = draw(st.integers(min_value=3, max_value=5))
    diff_pos = draw(st.integers(min_value=1, max_value=min(2, count - 1)))
    base_surnames = draw(st.lists(_SURNAMES, min_size=count + 1, max_size=count + 1, unique=True))
    givens = draw(st.lists(_GIVENS, min_size=count, max_size=count))
    first_authors = tuple(
        Contributor(family=base_surnames[i], given=givens[i]) for i in range(count)
    )
    second_surnames = list(base_surnames[:count])
    second_surnames[diff_pos] = base_surnames[count]
    second_authors = tuple(
        Contributor(family=second_surnames[i], given=givens[i]) for i in range(count)
    )
    titles = draw(st.lists(_TITLES, min_size=2, max_size=2, unique=True))
    return (
        [
            SourceCard(
                source_id="C1",
                source_type=SourceType.JOURNAL_ARTICLE,
                authors=first_authors,
                published_date=PartialDate(year=year),
                title=titles[0],
                container_title="Urban Studies",
                volume="14",
                issue="2",
                pages="1-12",
            ),
            SourceCard(
                source_id="C2",
                source_type=SourceType.JOURNAL_ARTICLE,
                authors=second_authors,
                published_date=PartialDate(year=year),
                title=titles[1],
                container_title="Urban Studies",
                volume="14",
                issue="3",
                pages="13-24",
            ),
        ],
        diff_pos,
    )


@pytest.mark.parametrize("style_id", STYLES)
@PROP_SETTINGS
@given(payload=_multi_author_collision_pair_strategy())
def test_multi_author_same_lead_year_citations_are_distinct(
    style_id: str,
    payload: tuple[list[SourceCard], int],
) -> None:
    cards, diff_pos = payload
    plugin = camp_cite.get_style(style_id)
    plan = plugin.plan_document(cards)
    rendered = [
        plugin.render_cluster(
            CitationCluster(
                occurrence_id=f"c-{idx}",
                form="parenthetical",
                items=(CitationItem(source_id=card.source_id),),
                position_index=idx,
            ),
            plan,
        ).inline_text
        for idx, card in enumerate(cards)
    ]
    assert rendered[0] != rendered[1], (
        f"style={style_id} produced colliding in-text citations: {rendered!r}"
    )

    if style_id == "apa7":
        assert not plan.year_suffixes, (
            f"apa7 should disambiguate distinct author lists by expanding authors, "
            f"got suffixes {dict(plan.year_suffixes)}"
        )
        assert fold_sort_text(cards[0].authors[diff_pos].family) in fold_sort_text(rendered[0])
        assert fold_sort_text(cards[1].authors[diff_pos].family) in fold_sort_text(rendered[1])
    elif len(cards[0].authors) >= plugin.metadata.capabilities.in_text_et_al_from:
        assert set(plan.year_suffixes.values()) == {"a", "b"}
    else:
        assert not plan.year_suffixes


@pytest.mark.parametrize("style_id", STYLES)
@pytest.mark.parametrize(
    ("authors_a", "authors_b"),
    [
        pytest.param(
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Alice"),
            ),
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Benjamin"),
            ),
            id="3-author-trailing-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Brown", given="Alice"),
            ),
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Brown", given="Benjamin"),
            ),
            id="2-author-trailing-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Alice"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Benjamin"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="3-author-middle-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Alice"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="Adams", given="Benjamin"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="2-author-leading-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Alice"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="Adams", given="Benjamin"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="3-author-leading-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Alice"),
            ),
            (
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Jean-Luc"),
            ),
            id="3-author-trailing-hyphenated-initial",
        ),
        pytest.param(
            (
                Contributor(family="Adams", given="Alice"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="Adams", given="Jean-Luc"),
                Contributor(family="Baker", given="Ada"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="3-author-leading-hyphenated-initial",
        ),
        pytest.param(
            (
                Contributor(family="van der Berg", given="Alice"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="van der Berg", given="Benjamin"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="2-author-particle-leading-initial",
        ),
        pytest.param(
            (
                Contributor(family="O'Connor", given="Alice"),
                Contributor(family="Brown", given="Ada"),
            ),
            (
                Contributor(family="O'Connor", given="Benjamin"),
                Contributor(family="Brown", given="Ada"),
            ),
            id="2-author-apostrophe-leading-initial",
        ),
    ],
)
def test_disambiguated_multi_author_narrative_citations_self_consistent(
    style_id: str,
    authors_a: tuple[Contributor, ...],
    authors_b: tuple[Contributor, ...],
) -> None:
    cards = [
        SourceCard(
            source_id="S1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=authors_a,
            published_date=PartialDate(year=1995),
            title="Urban transport policy outcomes",
            container_title="Transport Policy",
            volume="1",
            issue="1",
            pages="1-3",
        ),
        SourceCard(
            source_id="S2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=authors_b,
            published_date=PartialDate(year=1995),
            title="Urban transport policy outcomes phase 2",
            container_title="Transport Policy",
            volume="1",
            issue="1",
            pages="1-3",
        ),
    ]
    generated = camp_cite.generate(cards, style_id=style_id)
    references = "\n".join(entry.text for entry in generated.entries)

    mixed_body = (
        f"Prior research supports this claim {generated.citations[0].parenthetical}. "
        f"As {generated.citations[1].narrative} reported, prior research supports this claim."
    )
    all_narrative_body = " ".join(
        f"As {cit.narrative} reported, prior research supports this claim."
        for cit in generated.citations
    )
    for body in (mixed_body, all_narrative_body):
        report = camp_cite.check(
            camp_cite.TextDraftInput(body=body, references=references),
            style_id=style_id,
        )
        blocking_errors = [issue for issue in report.issues if issue.severity == "error"]
        assert blocking_errors == [], (
            f"style={style_id} errors={blocking_errors}\nbody={body}\nrefs={references}"
        )


@pytest.mark.parametrize("style_id", STYLES)
@pytest.mark.parametrize(
    ("sentence", "expected_author", "expected_lead"),
    [
        (
            "As Adams, Baker and B. Brown (1995) reported.",
            "Adams, Baker and B. Brown",
            "adams",
        ),
        (
            "As Adams, Baker, and B. Brown (1995) reported.",
            "Adams, Baker, and B. Brown",
            "adams",
        ),
        (
            "As A. Adams and B. Brown (1995) reported.",
            "A. Adams and B. Brown",
            "adams",
        ),
        (
            "As A. Adams, B. Baker and C. Brown (1995) reported.",
            "A. Adams, B. Baker and C. Brown",
            "adams",
        ),
        (
            "As Adams, Baker and J.-L. Brown (1995) reported.",
            "Adams, Baker and J.-L. Brown",
            "adams",
        ),
        (
            "As A. B. Adams and C. D. Brown (1995) reported.",
            "A. B. Adams and C. D. Brown",
            "adams",
        ),
        (
            "As A Adams and B Brown (1995) reported.",
            "A Adams and B Brown",
            "adams",
        ),
        (
            "As A. Adams et al. (1995) reported.",
            "A. Adams et al.",
            "adams",
        ),
        (
            "As Adams, Baker and B. van der Berg (1995) reported.",
            "Adams, Baker and B. van der Berg",
            "adams",
        ),
        (
            "First sentence ends here. Adams (1995) argued.",
            "Adams",
            "adams",
        ),
        (
            "First sentence ends with U.S. Adams (1995) argued.",
            "Adams",
            "adams",
        ),
        (
            "Compare Option A. Adams, Baker and B. Brown (1995) showed.",
            "A. Adams, Baker and B. Brown",
            "adams",
        ),
    ],
)
def test_narrative_citation_parser_handles_disambiguated_initials_symmetrically(
    style_id: str,
    sentence: str,
    expected_author: str,
    expected_lead: str,
) -> None:
    plugin = camp_cite.get_style(style_id)
    cands = plugin.parse_citations(sentence)
    assert len(cands) == 1, f"style={style_id} sentence={sentence!r} cands={cands!r}"
    meta = cands[0].extra["parsed_items"][0]
    assert meta["author_text"] == expected_author
    assert meta["lead_key"] == expected_lead


def test_narrative_citation_parser_rejects_trailing_initial_dot_before_year() -> None:
    from camp_cite.styles._parse_common import extract_narrative_author_span

    text = "See Appendix B. (1995) for details."
    assert extract_narrative_author_span(text, text.index("(1995)")) is None
