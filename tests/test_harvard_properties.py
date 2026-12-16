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
@example(text="Smith and Smith and Smith and et al.")
@example(text="Ada Smith and et al.")
@example(text="Smith and Smith and Smith and")
@example(text="Smith and others and others Smith")
@example(text="María & Müller & van der BERG & et al.")
@example(text="PATEL and Ahmet and Muhammad Amad and Muhammad Amad")
@example(text="İNAN; Karcıoğlu; International Energy Agency")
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


# ---------------------------------------------------------------------------
# Tier 2 safeguard: edge-case formatter-to-verifier round-trip & regressions
# ---------------------------------------------------------------------------


_EDGE_AUTHORS = st.sampled_from(
    [
        {"author": "Alice Smith, Bob Jones and Carol Lee"},
        {
            "author": "Alice Smith, Bob Jones and Carol Lee",
            "authors": [
                {"family": "Smith", "given": "Alice"},
                {"family": "Jones", "given": "Bob"},
                {"family": "Lee", "given": "Carol"},
            ],
        },
        {"author": "Ann van der Berg, Jan Willem de Vries and Carol Lee"},
        {"author": "World Health Organization (WHO)"},
        {"author": "Intergovernmental Panel on Climate Change (IPCC)", "organisation": True},
        {"author": "Smith, J. (ed.)"},
        {"author": "Smith, J. and Jones, K. (eds.)"},
        {"author": "Li et. al."},
        {"author": "Wei Li et. al."},
    ]
)

_EDGE_PAGES = st.sampled_from(
    [
        "13621-13627",
        "pp. 10001-10025",
        "S12-S20",
        "pp. S1-S15",
        "A10-A24",
    ]
)


@_FAST
@example(
    author_fields={"author": "Alice Smith, Bob Jones and Carol Lee"},
    pages="13621-13627",
    is_journal=True,
)
@example(
    author_fields={"author": "World Health Organization (WHO)"},
    pages="S12-S20",
    is_journal=False,
)
@example(
    author_fields={"author": "Smith, J. (ed.)"},
    pages="S12-S20",
    is_journal=False,
)
@example(
    author_fields={"author": "Smith, J. and Jones, K. (eds.)"},
    pages="13621-13627",
    is_journal=True,
)
@example(
    author_fields={"author": "Li et. al."},
    pages="S12-S20",
    is_journal=True,
)
@given(
    author_fields=_EDGE_AUTHORS,
    pages=_EDGE_PAGES,
    is_journal=st.booleans(),
)
def test_roundtrip_edge_ranges_org_acronyms_editors_and_three_author_bylines(
    author_fields: dict[str, Any],
    pages: str,
    is_journal: bool,
) -> None:
    """format_reference output for 5-digit/supplement ranges, (WHO), (ed.)/(eds.), et. al., and 3-author bylines passes verify."""
    source: dict[str, Any] = {
        "source_id": "doi:10.1000/edge.1",
        "short_id": "S1",
        "title": "Resilient infrastructure evaluation",
        "year": "2021",
        "doi": "10.1000/edge.1",
        **author_fields,
    }
    if is_journal:
        source["container"] = "Urban Studies"
        source["volume"] = "58"
        source["issue"] = "4"
        source["pages"] = pages
    else:
        source["place"] = "London"
        source["publisher"] = "Harbour Press"

    catalog = HarvardCatalog.from_sources([source])
    styled = format_reference(source)
    entries = catalog.reference_entries()
    assert len(entries) == 1
    assert "al., L.E." not in styled.text
    assert "al., L.E." not in entries[0].text
    if is_journal:
        assert "pp. " in styled.text
    for rendered in ([styled], entries):
        doc = ReferenceDocument.from_entries(
            rendered,
            body_paragraphs=["Evidence supports this finding [@S1]."],
        )
        report = catalog.verify(doc)
        assert report.ok is True, (
            f"Misses: {report.misses}\nLine: {rendered[0].text}\nSource: {source}"
        )


def test_sources_three_author_byline_and_short_id_rejection() -> None:
    """3-author English bylines split into 3 authors while inverted compound surnames stay intact; S# IDs are rejected."""
    assert sources_mod.structured_authors("Alice Smith, Bob Jones and Carol Lee") == [
        {"family": "Smith", "given": "Alice"},
        {"family": "Jones", "given": "Bob"},
        {"family": "Lee", "given": "Carol"},
    ]
    assert (
        sources_mod.short_form({"author": "Alice Smith, Bob Jones and Carol Lee", "year": "2024"})
        == "(Smith, Jones and Lee, 2024)"
    )
    assert sources_mod.structured_authors("García Márquez, Gabriel") == [
        {"family": "García Márquez", "given": "Gabriel"}
    ]
    assert sources_mod.structured_authors("van der Berg, Jan Willem") == [
        {"family": "van der Berg", "given": "Jan Willem"}
    ]
    assert sources_mod.structured_authors("Li et. al.") == [{"family": "Li", "et_al": True}]
    assert format_harvard_author("Li et. al.") == "Li et al."
    assert format_harvard_author("Wei Li et. al.") == "Li, W. et al."

    for short_token in ("S1", "S2", "S12", "S999"):
        assert sources_mod.valid_source_id(short_token) == ""
    assert (
        sources_mod.mint_source_id(
            {
                "id": "S1",
                "doi": "10.1000/abc",
                "title": "Paper",
                "author": "Smith, J.",
                "year": "2020",
            }
        )
        == "doi:10.1000/abc"
    )
    assert sources_mod.mint_source_id(
        {"id": "S2", "title": "Paper", "author": "Smith, J.", "year": "2020"}
    ).startswith("work:")
    assert (
        sources_mod.mint_source_id({"id": "S3", "locator": "uploads/MOD1004AA/paper.pdf"})
        == "loc:uploads/mod1004aa/paper.pdf"
    )
    assert sources_mod.valid_source_id("src-1") == "src-1"


def test_verify_accepts_doi_org_url_flags_extra_fabricated_refs_and_runs_linear_on_quotes() -> None:
    """Verifier accepts https://doi.org/... links, flags extra fabricated refs, and avoids ReDoS on repeated quotes."""
    import time

    from essay_writer.citations.harvard._format import ReferenceParagraph

    source: dict[str, Any] = {
        "source_id": "doi:10.1000/stake",
        "short_id": "S1",
        "author": "Qin, Y.",
        "year": "2021",
        "title": "Stakeholder mapping",
        "container": "Journal of Practice",
        "volume": "8",
        "issue": "1",
        "pages": "13621-13627",
        "doi": "10.1000/stake",
    }
    catalog = HarvardCatalog.from_sources([source])
    doi_url_line = (
        "Qin, Y. (2021) 'Stakeholder mapping', Journal of Practice, 8(1), pp. 13621-13627. "
        "Available at: https://doi.org/10.1000/stake."
    )
    valid_para = ReferenceParagraph(
        text=doi_url_line,
        runs=(
            TextRun("Qin, Y. (2021) 'Stakeholder mapping', ", False),
            TextRun("Journal of Practice", True),
            TextRun(", 8(1), pp. 13621-13627. Available at: https://doi.org/10.1000/stake.", False),
        ),
    )
    ok_doc = ReferenceDocument(
        body_paragraphs=("Evidence [@S1].",),
        reference_paragraphs=(valid_para,),
        marker_keys=frozenset({"s1"}),
    )
    assert catalog.verify(ok_doc).ok is True

    fabricated_para = ReferenceParagraph(
        text="Phantom, Z. (2024) 'Invented study', Fake Journal, 1(1), pp. 1-9.",
        runs=(
            TextRun("Phantom, Z. (2024) 'Invented study', ", False),
            TextRun("Fake Journal", True),
            TextRun(", 1(1), pp. 1-9.", False),
        ),
    )
    extra_doc = ReferenceDocument(
        body_paragraphs=("Evidence [@S1].",),
        reference_paragraphs=(valid_para, fabricated_para),
        marker_keys=frozenset({"s1"}),
    )
    extra_report = catalog.verify(extra_doc)
    assert extra_report.ok is False
    assert any(miss.code == "extra-reference" for miss in extra_report.misses)

    # Repeated left single quotes must not trigger O(N^2) backtracking in _QUOTED_TITLE.
    hostile = "‘" * 8000
    t0 = time.monotonic()
    styled = style_reference_line(hostile)
    assert time.monotonic() - t0 < 0.25
    assert styled.text == hostile


def test_author_year_present_accepts_harvard_qualifiers_and_rejects_intervening_prose() -> None:
    """Negative-context guard: qualifiers match only immediately before (year) in author headers."""
    # Valid Harvard author/org qualifier forms must pass.
    valid_cases = (
        ("Smith (ed.) (2020) argues.", "Smith", "2020"),
        ("Smith, J. (ed.) (2019) Title.", "Smith", "2019"),
        ("Smith, J. and Jones, B. (eds.) (2019) Title.", "Smith", "2019"),
        ("World Health Organization (WHO) (2021) Report.", "Organization", "2021"),
        ("World Health Organization (WHO) (2021) Report.", "World Health Organization", "2021"),
        (
            "World Health Organization (WHO) (2021) Report.",
            "World Health Organization (WHO)",
            "2021",
        ),
        ("van der Berg, A. and de la Cruz, M. (eds.) (2021) Water governance.", "Berg", "2021"),
    )
    for body, family, year in valid_cases:
        assert sources_mod.author_year_present(body, family, year) is True, (body, family, year)

    # Intervening prose between qualifier and (year), or between family and another author's qualifier, must fail.
    negative_cases = (
        ("Smith (ed.) discussed the later report (2020).", "Smith", "2020"),
        ("Smith recommended Jones (ed.) (2020) for the course.", "Smith", "2020"),
        (
            "World Health Organization (WHO) reviewed the draft (2021).",
            "World Health Organization (WHO)",
            "2021",
        ),
        (
            "World Health Organization (WHO) reviewed the draft (2021).",
            "World Health Organization",
            "2021",
        ),
        ("World Health Organization (WHO) reviewed the draft (2021).", "Organization", "2021"),
        ("Earlier work cited Smith. Jones (ed.) (2020) confirmed this.", "Smith", "2020"),
        ("Smith, J. (2019) Title with (2020) inside.", "Smith", "2020"),
        ("Smith, J. (ed.) (2019) Title with (2020) inside.", "Smith", "2020"),
    )
    for body, family, year in negative_cases:
        assert sources_mod.author_year_present(body, family, year) is False, (body, family, year)
