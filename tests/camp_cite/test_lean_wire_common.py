"""Unit tests for shared style-blind Lean wire protocol plumbing."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
)
from camp_cite.styles._lean_wire_common import (
    WIRE_MAX_ELEMENTS,
    allocate_secondary_id,
    append_probe_clusters,
    build_wire_record_id_map,
    clean_field_text,
    maybe_warn_secondary_bce_date,
    normalize_affix_prefix,
    normalize_affix_suffix,
    ordered_probe_ids,
    probe_sort_key,
    promote_bare_family_mononym,
    safe_secondary_date,
    sanitize_clean_text,
)
from camp_cite.styles.apa7._lean_wire import encode_apa_document_for_lean
from camp_cite.styles.harvard_au._lean_wire import encode_harvard_au_document_for_lean
from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

_STYLES_DIR = Path(__file__).resolve().parents[2] / "src" / "camp_cite" / "styles"


def _card(
    source_id: str,
    *,
    family: str = "Smith",
    given: str = "Ada",
    year: int | None = 2024,
    title: str = "Example book",
    in_text_only: bool = False,
) -> SourceCard:
    return SourceCard(
        source_id=source_id,
        source_type=SourceType.BOOK,
        authors=(Contributor(family=family, given=given),) if family else (),
        published_date=PartialDate(year=year) if year is not None else None,
        title=title,
        publisher="Northbridge Press",
        publisher_place="London",
        in_text_only=in_text_only,
    )


def test_build_wire_record_id_map_round_trip_and_collision_rejection() -> None:
    raw_dirty = " src_1\u202e\t\x00 "
    raw_clean = "src_2"
    id_map = build_wire_record_id_map((raw_dirty, raw_clean, raw_dirty))
    assert id_map == {"src_1": raw_dirty, "src_2": raw_clean}

    with pytest.raises(ValueError, match="collide after sanitization"):
        build_wire_record_id_map(("src_1\u202e", "src_1"))


def test_sanitize_and_clean_field_text_strip_controls_and_normalize_nfc() -> None:
    decomposed = "Cafe\u0301\x00\u202e\x85\u200c\u200d"
    assert sanitize_clean_text(decomposed) == "Caf\u00e9\u200c\u200d"
    assert clean_field_text("  Cafe\u0301\n\t\u202e  House\x07  ") == "Caf\u00e9 House"
    assert sanitize_clean_text("") == ""
    assert clean_field_text("") == ""


def test_affix_normalization_strips_controls_and_formats_separators() -> None:
    assert normalize_affix_prefix("  see\u202e  also ") == "see also "
    assert normalize_affix_prefix("\x00\u202e   ") == ""
    assert normalize_affix_suffix("  for details\x07 ") == ", for details"
    assert normalize_affix_suffix("; emphasis added") == "; emphasis added"
    assert normalize_affix_suffix(": ch. 2") == ": ch. 2"
    assert normalize_affix_suffix(", note 1") == ", note 1"
    assert normalize_affix_suffix("") == ""


def test_probe_sort_key_and_ordered_probe_ids_respect_cluster_order_then_sort_key() -> None:
    c_zeta = _card("zeta", family="Zeta", year=2020, title="Zeta work")
    c_alpha_2022 = _card("a22", family="Alpha", year=2022, title="Later")
    c_alpha_2020 = _card("a20", family="Alpha", year=2020, title="Earlier")
    c_alpha_nd = _card("and", family="Alpha", year=None, title="Undated")
    c_title_only = _card("anon", family="", given="", year=2021, title="Anonymous title")
    card_map = {
        c.source_id: c for c in (c_zeta, c_alpha_2022, c_alpha_2020, c_alpha_nd, c_title_only)
    }

    def sort_fn(card: SourceCard) -> tuple[object, ...]:
        return probe_sort_key(card, initials_fn=lambda g: g[:1])

    cited = ("zeta", "a22", "and", "a20", "anon")
    assert ordered_probe_ids(cited, (), card_map, sort_key_fn=sort_fn) == [
        "a20",
        "a22",
        "and",
        "anon",
        "zeta",
    ]

    clusters = (
        CitationCluster(
            occurrence_id="c2",
            form="parenthetical",
            position_index=2,
            items=(CitationItem(source_id="a22"),),
        ),
        CitationCluster(
            occurrence_id="c1",
            form="parenthetical",
            position_index=1,
            items=(CitationItem(source_id="zeta"), CitationItem(source_id="a22")),
        ),
    )
    assert ordered_probe_ids(cited, clusters, card_map, sort_key_fn=sort_fn) == [
        "zeta",
        "a22",
        "a20",
        "and",
        "anon",
    ]


def test_append_probe_clusters_avoids_collisions_and_honors_wire_element_cap() -> None:
    wire_clusters: list[dict[str, object]] = []
    used = {"__probe_p_s1", "__probe_n_s1__1"}
    probe_map: dict[str, tuple[str, str]] = {}
    append_probe_clusters(wire_clusters, ("s1\u202e",), used, probe_map)

    assert [cl["id"] for cl in wire_clusters] == ["__probe_p_s1__2", "__probe_n_s1__2"]
    assert probe_map == {
        "__probe_p_s1__2": ("s1\u202e", "parenthetical"),
        "__probe_n_s1__2": ("s1\u202e", "narrative"),
    }
    assert wire_clusters[0]["items"] == [{"recordId": "s1"}]

    capped: list[dict[str, object]] = [{"id": f"c{i}"} for i in range(WIRE_MAX_ELEMENTS - 1)]
    capped_map: dict[str, tuple[str, str]] = {}
    append_probe_clusters(capped, ("s1",), set(), capped_map)
    assert len(capped) == WIRE_MAX_ELEMENTS - 1
    assert capped_map == {}


def test_secondary_helpers_allocate_ids_parse_dates_promote_mononyms_and_warn_bce() -> None:
    existing = {"__sec_0", "__sec_1"}
    counter = [0]
    assert allocate_secondary_id(existing, counter) == "__sec_2"
    assert counter == [3]
    assert "__sec_2" in existing

    parsed = safe_secondary_date(" 1998 ")
    assert parsed is not None
    assert parsed.year == 1998
    assert safe_secondary_date("") is None
    assert safe_secondary_date("1" * 121) is None

    bare = Contributor(family="Aristotle", given="")
    promoted = promote_bare_family_mononym(bare)
    assert promoted.is_mononym is True
    assert promoted.family == "Aristotle"

    org = Contributor(family="WHO", is_organisation=True)
    with_given = Contributor(family="Smith", given="Ada")
    static = Contributor(family="Mao", given="", static_ordering=True)
    assert promote_bare_family_mononym(org) is org
    assert promote_bare_family_mononym(with_given) is with_given
    assert promote_bare_family_mononym(static) is static

    diags: list[CheckIssue] = []
    maybe_warn_secondary_bce_date(diags, {"status": "no_date"}, None, "350 BCE", "host\u202e")
    assert len(diags) == 1
    assert diags[0].code == "UNSUPPORTED_BCE_DATE"
    assert diags[0].source_id == "host"
    assert "350 BCE" in diags[0].message

    maybe_warn_secondary_bce_date(diags, {"status": "published"}, None, "350 BCE", "host")
    assert len(diags) == 1


def test_style_specific_wire_envelopes_and_secondary_rules_stay_isolated() -> None:
    host = _card("host", family="Jones", given="Pat", year=2024, title="Modern commentary")
    in_text_card = _card(
        "pcomm",
        family="Lee",
        given="Sam",
        year=2023,
        title="Private note",
        in_text_only=True,
    )
    sec_cluster = CitationCluster(
        occurrence_id="sec_cl",
        form="parenthetical",
        position_index=0,
        items=(
            CitationItem(
                source_id="host",
                locator=Locator(kind="page", value="42"),
                secondary_of=SecondaryRef(
                    author="Smith et al.",
                    year="1984",
                    locator=Locator(kind="page", value="12"),
                ),
            ),
        ),
    )

    apa = encode_apa_document_for_lean((host, in_text_card), (sec_cluster,))
    au = encode_harvard_au_document_for_lean((host, in_text_card), (sec_cluster,))
    ctr = encode_document_for_lean((host, in_text_card), (sec_cluster,))

    assert apa.document["style"] == "apa7"
    assert au.document["style"] == "harvard_au"
    assert "style" not in ctr.document
    assert ctr.document["listAllAuthorsInRefs"] is True

    apa_item = apa.document["clusters"][0]["items"][0]
    au_item = au.document["clusters"][0]["items"][0]
    ctr_item = ctr.document["clusters"][0]["items"][0]
    assert "primaryLocator" not in apa_item
    assert "primaryLocator" in au_item
    assert "primaryLocator" not in ctr_item

    apa_sec = next(r for r in apa.document["records"] if r["id"] == "__sec_0")
    au_sec = next(r for r in au.document["records"] if r["id"] == "__sec_0")
    ctr_sec = next(r for r in ctr.document["records"] if r["id"] == "__sec_0")
    assert apa_sec["section"] == "10.2" and apa_sec["secondaryOnly"] is True
    assert apa_sec.get("hasEtAl") is True
    assert apa_sec["creators"][0].get("isMononym") is True
    assert au_sec["section"] == "unsw_book" and au_sec["secondaryOnly"] is True
    assert au_sec.get("hasEtAl") is True
    assert au_sec["creators"][0].get("isMononym") is True
    assert ctr_sec["section"] == "G1.1" and ctr_sec["inTextOnly"] is True
    assert ctr_sec["title"] == [{"kind": "plainWord", "text": "Primary"}]
    assert "hasEtAl" not in ctr_sec

    apa_only_in_text = encode_apa_document_for_lean((in_text_card,), ())
    au_only_in_text = encode_harvard_au_document_for_lean((in_text_card,), ())
    ctr_only_in_text = encode_document_for_lean((in_text_card,), ())
    assert apa_only_in_text.probe_cluster_map == {}
    assert au_only_in_text.probe_cluster_map == {}
    assert len(ctr_only_in_text.probe_cluster_map) == 2


def test_shared_lean_wire_modules_remain_style_blind() -> None:
    forbidden_tokens = ("apa7", "harvard_au", "harvard_ctr")
    checked_modules: list[str] = []
    leaked_imports: list[tuple[str, str]] = []
    leaked_literals: list[tuple[str, str]] = []
    for filename in ("_lean_wire_common.py", "_lean_wire_bounds.py"):
        source = (_STYLES_DIR / filename).read_text(encoding="utf-8")
        checked_modules.append(filename)
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if any(tok in node.module for tok in forbidden_tokens):
                    leaked_imports.append((filename, node.module))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in forbidden_tokens:
                    leaked_literals.append((filename, node.value))
    assert checked_modules == ["_lean_wire_common.py", "_lean_wire_bounds.py"]
    assert leaked_imports == []
    assert leaked_literals == []
