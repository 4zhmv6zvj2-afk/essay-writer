"""Hypothesis property tests and parity guards for essay_writer.citations.harvard."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from essay_writer.citations import textutil
from essay_writer.citations.harvard import (
    HarvardCatalog,
    ReferenceDocument,
    TextRun,
    format_reference,
    load_style,
    style_reference_line,
)
from essay_writer.citations.harvard._authors import (
    cite_name,
    format_harvard_author,
    given_initials,
    join_authors,
    normalize_author,
    parse_authors,
    sort_name,
)
from essay_writer.research import sources as sources_mod

ROOT = Path(__file__).resolve().parents[1]

_FAST = settings(database=None, max_examples=80, deadline=None)
_CATALOG_SETTINGS = settings(database=None, max_examples=60, deadline=None)


# ---------------------------------------------------------------------------
# Contract & unit parity guards
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_family_name_is_reexported_from_research_sources() -> None:
    """textutil re-exports family_name from research.sources; harvard imports it directly."""
    assert textutil.family_name is sources_mod.family_name

    textutil_tree = ast.parse(
        (ROOT / "src" / "essay_writer" / "citations" / "textutil.py").read_text(encoding="utf-8")
    )
    textutil_defs = {
        node.name
        for node in textutil_tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "family_name" not in textutil_defs

    harvard_init_tree = ast.parse(
        (ROOT / "src" / "essay_writer" / "citations" / "harvard" / "__init__.py").read_text(
            encoding="utf-8"
        )
    )
    imported_from_sources = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "essay_writer.research.sources"
        and any(alias.name == "family_name" for alias in node.names)
        for node in harvard_init_tree.body
    )
    imported_from_textutil = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "essay_writer.citations.textutil"
        and any(alias.name == "family_name" for alias in node.names)
        for node in harvard_init_tree.body
    )
    assert imported_from_sources
    assert not imported_from_textutil


def test_and_others_matches_et_al_across_harvard_author_helpers() -> None:
    """Trailing 'and others' behaves identically to trailing 'et al.' across author helpers."""
    style = load_style()
    pairs = [
        ("Jane Smith and others", "Jane Smith et al."),
        ("Jane SMITH and others", "Jane SMITH et al."),
        ("SMITH, J. and others", "SMITH, J. et al."),
        ("SMITH, J., and others", "SMITH, J., et al."),
        ("Ann van der Berg and others", "Ann van der Berg et al."),
        ("Debaere and others", "Debaere et al."),
    ]
    for with_others, with_et_al in pairs:
        norm_others = normalize_author(with_others)
        norm_et_al = normalize_author(with_et_al)
        assert normalize_author(norm_others) == norm_others
        assert norm_others.endswith("et al.") or norm_others.endswith("and others")
        assert format_harvard_author(with_others) == format_harvard_author(with_et_al)
        assert format_harvard_author(with_others).endswith(" et al.")
        assert parse_authors(with_others) == parse_authors(with_et_al)
        assert "others" not in parse_authors(with_others)
        assert cite_name({"author": with_others}, style) == cite_name({"author": with_et_al}, style)
        assert sort_name({"author": with_others}) == sort_name({"author": with_et_al})
        assert cite_name({"authors": [with_others]}, style) == cite_name(
            {"authors": [with_et_al]}, style
        )
        assert sort_name({"authors": [with_others]}) == sort_name({"authors": [with_et_al]})
        assert norm_et_al.endswith("et al.")


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

_SIMPLE_GIVENS = st.sampled_from(
    [
        "Jane",
        "Ada",
        "Ahmet",
        "María",
        "Öztürk",
        "Wei",
        "Erik",
        "Patrick",
        "Muhammad Amad",
        "Stefan A.",
        "Jean-Luc",
        "Jens-Christian",
        "Georgios-Rafail",
    ]
)

_SIMPLE_SURNAMES = st.sampled_from(
    [
        "Smith",
        "Jones",
        "Patel",
        "Svenning",
        "Ünal",
        "Cüce",
        "İbrahim",
        "İnan",
        "Saraçoğlu",
        "Karcıoğlu",
        "Öztürk",
        "García-Lamarca",
        "O'Connor",
        "O’Donnell",
        "Müller",
        "Sørensen",
        "van der Berg",
        "de la Cruz",
        "von Neumann",
        "du Bois",
    ]
)

_ORGANISATIONS = st.sampled_from(
    [
        "World Bank",
        "World Health Organization",
        "United Nations",
        "Department for Education",
        "IPCC",
        "UN-Habitat",
        "European Commission",
        "International Energy Agency",
    ]
)

_DOI_PREFIXES = st.sampled_from(
    [
        "",
        "doi:",
        "DOI: ",
        "https://doi.org/",
        "http://dx.doi.org/",
        "doi.org/",
        "DOI: https://doi.org/",
    ]
)
_DOI_TRAILING = st.sampled_from(["", ".", ".."])

_YEARS = st.sampled_from(["", "2018", "2019", "2020", "2022", "2024", "2026"])

_CONTAINERS = st.sampled_from(
    [
        "Urban Studies",
        "Journal of Practice",
        "Water Resources Research",
        "Nature Cities",
        "Energy Policy",
        "Cities",
    ]
)

_PLACES = st.sampled_from(["", "London", "Bristol", "Oxford", "Washington, DC"])
_PUBLISHERS = st.sampled_from(["", "Harbour Press", "Oxford University Press", "Policy Books"])
_EDITIONS = st.sampled_from(["", "2nd", "3rd", "4th edn."])
_VOLUMES = st.sampled_from(["", "4", "12", "Vol. 56", "volume 8"])
_ISSUES = st.sampled_from(["", "1", "(2)", "no. 3", "issue 4"])
_PAGES = st.sampled_from(["", "32", "12-24", "pp. 100-118", "32, 34", "e12345", "104567"])
_ARTICLE_NUMBERS = st.sampled_from(
    ["", "e12345", "104567", "article 2471002", "article no. e12345", "article number: 2471002"]
)
_ACCESSED_DATES = st.sampled_from(["", "17 May 2022", "10 January 2025"])


def _upper_surname(surname: str) -> str:
    """Uppercase non-particle surname words while keeping lowercase particles and dotless ı intact."""
    parts: list[str] = []
    for word in surname.split():
        if sources_mod.is_surname_particle(word) or "ı" in word:
            parts.append(word)
        else:
            parts.append(word.upper())
    return " ".join(parts)


def _coalesce_runs(runs: tuple[TextRun, ...]) -> tuple[TextRun, ...]:
    merged: list[TextRun] = []
    for run in runs:
        if not run.text:
            continue
        if merged and merged[-1].italic == run.italic:
            merged[-1] = TextRun(merged[-1].text + run.text, run.italic)
        else:
            merged.append(run)
    return tuple(merged)


@st.composite
def _person_strategy(draw: st.DrawFn) -> tuple[str, str]:
    """Return a ``(family, given)`` pair covering diacritics, Turkish İ, particles, and hyphens."""
    family = draw(_SIMPLE_SURNAMES)
    given = draw(_SIMPLE_GIVENS)
    return family, given


@st.composite
def _author_payload(draw: st.DrawFn) -> dict[str, Any]:
    """Generate a realistic author payload (1-5 persons, orgs, string/structured, et al./and others)."""
    kind = draw(
        st.sampled_from(
            [
                "natural_string",
                "inverted_string",
                "all_caps_natural",
                "all_caps_inverted",
                "structured_dicts",
                "structured_strings",
                "org_string",
                "org_structured",
            ]
        )
    )
    if kind == "org_string":
        org = draw(_ORGANISATIONS)
        explicit = draw(st.booleans())
        payload: dict[str, Any] = {"author": org}
        if explicit:
            payload["organisation"] = True
        return payload
    if kind == "org_structured":
        orgs = draw(st.lists(_ORGANISATIONS, min_size=1, max_size=3, unique=True))
        return {"authors": [{"organisation": org} for org in orgs]}

    people = draw(st.lists(_person_strategy(), min_size=1, max_size=5))
    et_al_tail = draw(st.sampled_from(["", "", "", " et al.", " and others", ", and others"]))

    if kind == "natural_string":
        names = [f"{given} {family}" for family, given in people]
        text = " and ".join(names) + et_al_tail
        return {"author": text}

    if kind == "all_caps_natural":
        names = [f"{given} {_upper_surname(family)}" for family, given in people]
        text = " and ".join(names) + et_al_tail
        return {"author": text}

    if kind == "inverted_string":
        formatted = [f"{family}, {given_initials(given)}" for family, given in people]
        text = join_authors(formatted) + et_al_tail
        return {"author": text}

    if kind == "all_caps_inverted":
        formatted = [
            f"{_upper_surname(family)}, {given_initials(given)}" for family, given in people
        ]
        text = join_authors(formatted) + et_al_tail
        return {"author": text}

    if kind == "structured_dicts":
        all_caps = draw(st.booleans())
        records: list[dict[str, Any]] = [
            {"family": _upper_surname(family) if all_caps else family, "given": given}
            for family, given in people
        ]
        if et_al_tail:
            records[-1]["et_al"] = True
        return {"authors": records}

    # structured_strings
    use_inverted = draw(st.booleans())
    all_caps = draw(st.booleans())
    items: list[str] = []
    for family, given_name in people:
        fam = _upper_surname(family) if all_caps else family
        items.append(
            f"{fam}, {given_initials(given_name)}" if use_inverted else f"{given_name} {fam}"
        )
    if et_al_tail:
        items[-1] = items[-1] + et_al_tail
    return {"authors": items}


@st.composite
def _source_strategy(
    draw: st.DrawFn,
    *,
    index: int,
    author_override: dict[str, Any] | None = None,
    year_override: str | None = None,
) -> dict[str, Any]:
    shape = draw(st.sampled_from(["journal", "book", "web"]))
    author_fields = (
        dict(author_override) if author_override is not None else draw(_author_payload())
    )
    year = year_override if year_override is not None else draw(_YEARS)
    topic = draw(
        st.sampled_from(
            [
                "Urban canopy equity analysis",
                "Corridor flood governance framework",
                "Thermal comfort retrofit outcomes",
                "Supply chain resilience pathways",
                "Watershed allocation criteria",
                "Port infrastructure productivity",
            ]
        )
    )
    source: dict[str, Any] = {
        "source_id": f"src-{index}",
        "short_id": f"S{index + 1}",
        "title": f"{topic} study {index + 1}",
        **author_fields,
    }
    if year:
        source["year"] = year

    use_doi = draw(st.booleans())
    if use_doi:
        prefix = draw(_DOI_PREFIXES)
        trailing = draw(_DOI_TRAILING)
        source["doi"] = f"{prefix}10.1000/test.{index + 1}{trailing}"

    if shape == "journal":
        source["container"] = draw(_CONTAINERS)
        vol = draw(_VOLUMES)
        iss = draw(_ISSUES)
        pages = draw(_PAGES)
        article = draw(_ARTICLE_NUMBERS)
        if vol:
            source["volume"] = vol
        if iss:
            source["issue"] = iss
        if pages:
            source["pages"] = pages
        if article:
            source["article_number"] = article
    elif shape == "book":
        edition = draw(_EDITIONS)
        place = draw(_PLACES)
        publisher = draw(_PUBLISHERS)
        if edition:
            source["edition"] = edition
        if place:
            source["place"] = place
        if publisher:
            source["publisher"] = publisher
    else:
        source["url"] = f"https://example.org/work-{index + 1}"
        accessed = draw(_ACCESSED_DATES)
        if accessed:
            source["accessed"] = accessed
        place = draw(_PLACES)
        publisher = draw(_PUBLISHERS)
        if place:
            source["place"] = place
        if publisher:
            source["publisher"] = publisher
    return source


@st.composite
def _catalog_sources_strategy(draw: st.DrawFn) -> list[dict[str, Any]]:
    count = draw(st.integers(min_value=1, max_value=5))
    include_collision = draw(st.booleans())
    sources: list[dict[str, Any]] = []
    for idx in range(count):
        sources.append(draw(_source_strategy(index=idx)))
    if include_collision and sources:
        base = sources[0]
        author_copy: dict[str, Any] = {}
        for key in ("author", "authors", "organisation"):
            if key in base:
                author_copy[key] = base[key]
        same_year = str(base.get("year") or "")
        sources.append(
            draw(
                _source_strategy(
                    index=len(sources),
                    author_override=author_copy,
                    year_override=same_year,
                )
            )
        )
    return sources


@st.composite
def _author_string_strategy(draw: st.DrawFn) -> str:
    """Generate arbitrary + realistic author strings for idempotency checks."""
    mode = draw(st.sampled_from(["realistic", "arbitrary", "messy"]))
    if mode == "arbitrary":
        return draw(st.text(max_size=120))
    if mode == "messy":
        parts = draw(
            st.lists(
                st.one_of(
                    _SIMPLE_SURNAMES,
                    _SIMPLE_SURNAMES.map(_upper_surname),
                    _SIMPLE_GIVENS,
                    _ORGANISATIONS,
                    st.sampled_from(["J.", "J.-C.", "A. B.", "et al.", "and others", "II", "III"]),
                ),
                min_size=1,
                max_size=5,
            )
        )
        sep = draw(st.sampled_from([" ", ", ", " and ", " & ", "; ", "  "]))
        pad = draw(st.sampled_from(["", " ", "  "]))
        return pad + sep.join(parts) + pad
    payload = draw(_author_payload())
    if "author" in payload:
        return str(payload["author"])
    raw_items = payload.get("authors") or []
    rendered: list[str] = []
    for item in raw_items:
        if isinstance(item, str):
            rendered.append(item)
        elif isinstance(item, dict):
            if "organisation" in item:
                rendered.append(str(item["organisation"]))
            else:
                fam = str(item.get("family") or "")
                giv = str(item.get("given") or "")
                rendered.append(f"{giv} {fam}".strip())
    return " and ".join(rendered)


# ---------------------------------------------------------------------------
# Property Family 1: Renderer-to-verifier round-trip
# ---------------------------------------------------------------------------


@_CATALOG_SETTINGS
@example(
    sources=[
        {
            "source_id": "src-doi-web",
            "short_id": "S1",
            "title": "Urban canopy equity analysis study 1",
            "author": "Jane Smith",
            "doi": "10.1000/test.1",
            "url": "https://example.org/work-1",
            "accessed": "17 May 2022",
        }
    ]
)
@example(
    sources=[
        {
            "source_id": "src-article-pages",
            "short_id": "S1",
            "title": "Urban canopy equity analysis study 1",
            "author": "Jane Smith",
            "container": "Urban Studies",
            "pages": "e12345",
        }
    ]
)
@example(
    sources=[
        {
            "source_id": "src-turkish-i",
            "short_id": "S1",
            "title": "Urban canopy equity analysis study 1",
            "author": "Jane İbrahim",
            "year": "2024",
            "container": "Urban Studies",
        }
    ]
)
@example(
    sources=[
        {
            "source_id": "src-stacked-doi",
            "short_id": "S1",
            "title": "Urban canopy equity analysis study 1",
            "author": "İBRAHİM, A. and others",
            "year": "2024",
            "container": "Urban Studies",
            "article_number": "article no. e12345",
            "doi": "DOI: https://doi.org/10.1000/test.1..",
        }
    ]
)
@example(
    sources=[
        {
            "source_id": "src-coll-a",
            "short_id": "S1",
            "title": "Alpha corridor governance study",
            "author": "Ann van der Berg",
            "year": "2022",
            "container": "Urban Studies",
            "volume": "12",
            "issue": "3",
            "pages": "10-20",
        },
        {
            "source_id": "src-coll-b",
            "short_id": "S2",
            "title": "Beta corridor governance study",
            "author": "Ann van der Berg",
            "year": "2022",
            "container": "Urban Studies",
            "volume": "12",
            "issue": "4",
            "pages": "21-30",
        },
    ]
)
@given(sources=_catalog_sources_strategy())
def test_renderer_to_verifier_round_trip(sources: list[dict[str, Any]]) -> None:
    """Every catalog rendered by HarvardCatalog passes in-memory ReferenceDocument verification."""
    catalog = HarvardCatalog.from_sources(sources)
    entries = catalog.reference_entries()
    assert len(entries) == len(sources)

    body_markers = " ".join(f"[@{src['short_id']}]" for src in sources)
    body_cites = " ".join(catalog.cite({"source_id": src["source_id"]}) for src in sources)
    doc = ReferenceDocument.from_entries(
        entries,
        body_paragraphs=[f"Evidence across studies {body_markers} {body_cites}."],
    )
    report = catalog.verify(doc)
    assert report.ok is True, f"Misses: {report.misses}\nSources: {sources}\nEntries: {entries}"


# ---------------------------------------------------------------------------
# Property Family 2: Author idempotency & structured-vs-string parity
# ---------------------------------------------------------------------------


@_FAST
@example(text="; ;")
@example(text="SMITH, J. and others")
@example(text="İBRAHİM, A., and others")
@example(text="Ann van der BERG and Jens-Christian SVENNING")
@given(text=_author_string_strategy())
def test_normalize_and_format_author_are_idempotent(text: str) -> None:
    """normalize_author and format_harvard_author are idempotent across arbitrary and realistic inputs."""
    norm1 = normalize_author(text)
    assert normalize_author(norm1) == norm1

    surname1 = normalize_author(text, surname_only=True)
    assert normalize_author(surname1, surname_only=True) == surname1

    org1 = normalize_author(text, organisation=True)
    assert normalize_author(org1, organisation=True) == org1

    fmt1 = format_harvard_author(text)
    assert format_harvard_author(fmt1) == fmt1

    fmt_org1 = format_harvard_author(text, organisation=True)
    assert format_harvard_author(fmt_org1, organisation=True) == fmt_org1


@_FAST
@example(people=[("Smith", "Jane")], year="2022", with_et_al=False)
@example(people=[("İbrahim", "Ahmet")], year="2024", with_et_al=True)
@example(
    people=[("van der Berg", "Ann"), ("Svenning", "Jens-Christian")],
    year="",
    with_et_al=False,
)
@given(
    people=st.lists(_person_strategy(), min_size=1, max_size=5),
    year=st.sampled_from(["", "2022", "2024"]),
    with_et_al=st.booleans(),
)
def test_equivalent_author_representations_produce_identical_outputs(
    people: list[tuple[str, str]],
    year: str,
    with_et_al: bool,
) -> None:
    """Natural string, ALL-CAPS inverted string, and structured dicts agree on cite, sort, letters, and refs."""
    natural_names = [f"{given} {family}" for family, given in people]
    inverted_caps = [
        f"{_upper_surname(family)}, {given_initials(given)}" for family, given in people
    ]
    structured_dicts: list[dict[str, Any]] = [
        {"family": family, "given": given} for family, given in people
    ]
    if with_et_al:
        natural_str = " and ".join(natural_names) + " and others"
        inverted_str = join_authors(inverted_caps) + " et al."
        structured_dicts[-1]["et_al"] = True
    else:
        natural_str = " and ".join(natural_names)
        inverted_str = join_authors(inverted_caps)

    variants: list[dict[str, Any]] = [
        {"author": natural_str},
        {"author": inverted_str},
        {"authors": structured_dicts},
    ]

    snapshots: list[tuple[str, str, str, tuple[str, ...], tuple[str, ...]]] = []
    for variant in variants:
        first: dict[str, Any] = {
            "source_id": "w1",
            "title": "Alpha corridor analysis",
            "container": "Urban Studies",
            "volume": "12",
            "pages": "10-20",
            **variant,
        }
        second: dict[str, Any] = {
            "source_id": "w2",
            "title": "Beta corridor analysis",
            "container": "Urban Studies",
            "volume": "12",
            "pages": "21-30",
            **variant,
        }
        if year:
            first["year"] = year
            second["year"] = year

        catalog = HarvardCatalog.from_sources([second, first])
        entries = catalog.reference_entries()
        snapshots.append(
            (
                sort_name(first),
                catalog.cite({"source_id": "w1"}),
                catalog.cite({"source_id": "w2", "form": "narrative"}),
                tuple(entry.year_display for entry in entries),
                tuple(entry.text for entry in entries),
            )
        )

    assert snapshots[0] == snapshots[1] == snapshots[2]


@_FAST
@given(org=_ORGANISATIONS, year=st.sampled_from(["", "2023"]))
def test_organisation_string_and_structured_parity(org: str, year: str) -> None:
    """Flagged organisation string and structured organisation dict produce identical catalog outputs."""
    variants: list[dict[str, Any]] = [
        {"author": org, "organisation": True},
        {"authors": [{"organisation": org}]},
    ]
    snapshots: list[tuple[str, str, str, tuple[str, ...], tuple[str, ...]]] = []
    for variant in variants:
        first: dict[str, Any] = {"source_id": "o1", "title": "Annual briefing", **variant}
        second: dict[str, Any] = {"source_id": "o2", "title": "Policy outlook", **variant}
        if year:
            first["year"] = year
            second["year"] = year
        catalog = HarvardCatalog.from_sources([second, first])
        entries = catalog.reference_entries()
        snapshots.append(
            (
                sort_name(first),
                catalog.cite({"source_id": "o1"}),
                catalog.cite({"source_id": "o2", "form": "narrative"}),
                tuple(entry.year_display for entry in entries),
                tuple(entry.text for entry in entries),
            )
        )
    assert snapshots[0] == snapshots[1]


# ---------------------------------------------------------------------------
# Property Family 3: style_saved_line round-trip & text preservation
# ---------------------------------------------------------------------------


@_CATALOG_SETTINGS
@given(sources=_catalog_sources_strategy())
def test_style_saved_line_round_trips_formatted_references(sources: list[dict[str, Any]]) -> None:
    """Catalog style_saved_line recovers exact italic runs for every formatted reference."""
    catalog = HarvardCatalog.from_sources(sources)
    for entry in catalog.reference_entries():
        restyled = catalog.style_saved_line(entry.text)
        assert restyled.text == entry.text
        assert _coalesce_runs(restyled.runs) == _coalesce_runs(entry.runs)
        assert "".join(t for t, _ in restyled.runs) == entry.text

    for source in sources:
        styled = format_reference(source)
        restyled = catalog.style_saved_line(styled.text)
        assert restyled.text == styled.text
        assert _coalesce_runs(restyled.runs) == _coalesce_runs(styled.runs)
        assert "".join(t for t, _ in restyled.runs) == styled.text


@_FAST
@given(
    line=st.one_of(
        st.text(max_size=200),
        st.builds(
            lambda a, y, t, j: f"{a} ({y}) '{t}', {j}, 10(2), pp. 1-9.",
            _SIMPLE_SURNAMES,
            st.sampled_from(["2020", "2022a", "no date"]),
            st.text(max_size=40),
            _CONTAINERS,
        ),
    )
)
def test_style_saved_line_preserves_text_for_arbitrary_strings(line: str) -> None:
    """style_saved_line never crashes and always reconstructs line.strip() verbatim."""
    catalog = HarvardCatalog.from_sources([])
    styled = catalog.style_saved_line(line)
    expected = line.strip()
    assert styled.text == expected
    assert "".join(t for t, _ in styled.runs) == expected
    assert all(run.text and isinstance(run.italic, bool) for run in styled.runs)

    direct = style_reference_line(line)
    assert direct.text == expected
    assert "".join(t for t, _ in direct.runs) == expected
