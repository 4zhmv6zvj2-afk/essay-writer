"""End-to-end Lean-only UK Cite Them Right .docx audit, fixture hygiene, and edge-case tests."""

from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import (
    CitationCluster,
    CitationItem,
    Locator,
    SecondaryRef,
    SourceCard,
    SourceType,
    check,
    mapping_to_source_card,
    source_card_to_mapping,
)
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive
from essay_writer.word.render import render_word

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "camp_cite" / "messy_essay_bibliography.json"
ALLOWED_URL_HOSTS = frozenset({"example.org", "example.com", "www.example.org", "www.example.com"})
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
MACHINE_PATH_RE = re.compile(r"/(?:Users|Volumes|home)/|[A-Za-z]:\\Users\\")


def _parse_locator_dict(raw: Mapping[str, Any] | None) -> Locator | None:
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("kind") or "page")
    value = str(raw.get("value") or "")
    end_raw = raw.get("end_value")
    end_value = str(end_raw) if end_raw is not None else None
    raw_str = str(raw.get("raw") or "")
    return Locator(kind=kind, value=value, end_value=end_value, raw=raw_str)  # type: ignore[arg-type]


def _parse_cluster_dict(raw: Mapping[str, Any]) -> CitationCluster:
    items: list[CitationItem] = []
    for raw_item in raw.get("items") or ():
        sec_raw = raw_item.get("secondary_of")
        secondary = (
            SecondaryRef(
                author=str(sec_raw.get("author") or ""),
                year=str(sec_raw.get("year") or ""),
                locator=_parse_locator_dict(sec_raw.get("locator")),
                title=str(sec_raw.get("title") or ""),
            )
            if isinstance(sec_raw, Mapping)
            else None
        )
        items.append(
            CitationItem(
                source_id=str(raw_item["source_id"]),
                locator=_parse_locator_dict(raw_item.get("locator")),
                prefix=str(raw_item.get("prefix") or ""),
                suffix=str(raw_item.get("suffix") or ""),
                secondary_of=secondary,
            )
        )
    return CitationCluster(
        occurrence_id=str(raw["occurrence_id"]),
        form=str(raw.get("form") or "parenthetical"),  # type: ignore[arg-type]
        items=tuple(items),
        position_index=int(raw.get("position_index") or 0),
        suppress_author=bool(raw.get("suppress_author") is True),
    )


def _card_from_fixture_mapping(raw: Mapping[str, Any]) -> SourceCard:
    card = mapping_to_source_card(raw)
    if raw.get("has_et_al") is True and not card.has_et_al:
        card = replace(card, has_et_al=True)
    return card


def _load_fixture_cases() -> tuple[
    tuple[SourceCard, ...],
    tuple[CitationCluster, ...],
    list[tuple[str, tuple[SourceCard, ...], tuple[CitationCluster, ...], bool]],
]:
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    main_cards = tuple(_card_from_fixture_mapping(raw) for raw in data["sources"])
    main_clusters = tuple(_parse_cluster_dict(cl) for cl in data["clusters"])
    edges: list[tuple[str, tuple[SourceCard, ...], tuple[CitationCluster, ...], bool]] = []
    for edge in data.get("edge_cases") or ():
        edge_cards = tuple(_card_from_fixture_mapping(src) for src in edge["sources"])
        edge_clusters = tuple(_parse_cluster_dict(cl) for cl in edge["clusters"])
        edges.append(
            (
                str(edge["case_id"]),
                edge_cards,
                edge_clusters,
                bool(edge.get("expected_refusal") is True),
            )
        )
    return main_cards, main_clusters, edges


def _marker_for_item(item: CitationItem, short_ids: Mapping[str, str]) -> str:
    short_id = short_ids[item.source_id]
    loc_str = ""
    if item.locator is not None:
        kind = item.locator.kind
        if kind == "page":
            loc_str = f", p. {item.locator.value}"
        elif kind == "page_range" and item.locator.end_value:
            loc_str = f", pp. {item.locator.value}-{item.locator.end_value}"
        elif kind == "paragraph":
            loc_str = f", para. {item.locator.value}"
        elif kind == "chapter":
            loc_str = f", ch. {item.locator.value}"
        elif kind == "statute_section":
            loc_str = f", s. {item.locator.value}"
    if item.secondary_of is not None:
        yr = f", {item.secondary_of.year}" if item.secondary_of.year else ""
        return f"{item.secondary_of.author}{yr}, cited in @{short_id}{loc_str}"
    return f"@{short_id}{loc_str}"


def _build_essay_inputs(
    cards: tuple[SourceCard, ...],
    clusters: tuple[CitationCluster, ...],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    short_ids: dict[str, str] = {}
    word_sources: list[dict[str, Any]] = []
    for idx, card in enumerate(cards, start=1):
        sid = f"S{idx}"
        short_ids[card.source_id] = sid
        row = source_card_to_mapping(card)
        row["short_id"] = sid
        row["source_id"] = card.source_id
        word_sources.append(row)

    section_titles = (
        "Introduction",
        "Governance and Infrastructure Policy",
        "Evidence Across Public Sources",
        "Conclusion",
    )
    grouped: list[list[str]] = [[] for _ in section_titles]
    for idx, cluster in enumerate(clusters):
        bucket_idx = min(idx // 4, len(section_titles) - 1)
        pieces = [_marker_for_item(item, short_ids) for item in cluster.items]
        if (
            cluster.form == "narrative"
            and len(cluster.items) == 1
            and cluster.items[0].secondary_of is None
            and not cluster.suppress_author
        ):
            short_id = short_ids[cluster.items[0].source_id]
            sentence = (
                f"Evidence reported by @{short_id} highlights regional capacity constraints "
                "across UK public networks."
            )
        else:
            joined = "; ".join(pieces)
            sentence = (
                "Comparative studies document shifting public transport demand and "
                f"regulatory obligations [{joined}]."
            )
        grouped[bucket_idx].append(sentence)

    sections = [
        {"heading": heading, "paragraphs": paras}
        for heading, paras in zip(section_titles, grouped, strict=True)
        if paras
    ]
    draft = {
        "title": "Public Transport Policy and Infrastructure Resilience in the UK",
        "sections": sections,
        "referencing_style": "harvard_ctr",
    }
    requirements = {
        "module": "MOD2040UK",
        "question": "Evaluate UK public transport infrastructure resilience across policy sources.",
        "referencing_style": "harvard_ctr",
        "title_page": {
            "required": True,
            "fields": ["Module", "Title", "Word count"],
        },
    }
    return draft, word_sources, requirements


def test_fixture_schema_coverage_and_ip_hygiene() -> None:
    assert FIXTURE_PATH.is_file()
    raw_text = FIXTURE_PATH.read_text(encoding="utf-8")
    assert "\u00b7" not in raw_text
    assert MACHINE_PATH_RE.search(raw_text) is None
    for match in EMAIL_RE.finditer(raw_text):
        assert match.group(1).casefold() in ALLOWED_URL_HOSTS, match.group(0)

    raw_data = json.loads(raw_text)
    assert isinstance(raw_data, dict)

    main_cards, main_clusters, edge_cases = _load_fixture_cases()
    assert len(edge_cases) >= 2

    all_cards: list[SourceCard] = list(main_cards)
    for _case_id, edge_cards, _edge_clusters, _expected_refusal in edge_cases:
        all_cards.extend(edge_cards)

    assert 25 <= len(all_cards) <= 45
    assert all(isinstance(card, SourceCard) for card in all_cards)
    assert all(isinstance(cluster, CitationCluster) for cluster in main_clusters)
    assert {card.source_type for card in all_cards} == set(SourceType)

    for card in all_cards:
        if card.url:
            host = (urlparse(card.url).hostname or "").casefold()
            assert host in ALLOWED_URL_HOSTS, f"{card.source_id}: non-RFC URL {card.url}"
        if card.doi:
            cleaned = card.doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/")
            assert cleaned.startswith("10.5555/example."), f"{card.source_id}: bad DOI {card.doi}"

    assert any(card.has_et_al and len(card.authors) < 4 for card in all_cards)
    assert any(card.extra.get("ctr_section") == "G99.99" for card in all_cards)
    assert any(
        card.published_date and card.published_date.status == "no_date" for card in all_cards
    )
    assert any(
        card.published_date and card.published_date.status == "in_press" for card in all_cards
    )
    assert any(card.url.endswith(".") for card in all_cards)
    assert any(card.publisher_place for card in all_cards)
    assert any(any(a.organisation_abbreviation for a in card.authors) for card in all_cards)
    assert any(any(a.non_dropping_particle for a in card.authors) for card in all_cards)
    assert any(card.translators for card in all_cards)
    assert any(card.article_number for card in all_cards)

    assert any(c.suppress_author for c in main_clusters)
    assert any(item.secondary_of is not None for c in main_clusters for item in c.items)
    assert any(
        c.form == "narrative" and any(item.secondary_of is not None for item in c.items)
        for c in main_clusters
    )
    assert any(item.prefix and item.suffix for c in main_clusters for item in c.items)
    locator_kinds = {
        item.locator.kind for c in main_clusters for item in c.items if item.locator is not None
    }
    assert {"page", "page_range", "paragraph", "chapter", "timestamp", "statute_section"} <= (
        locator_kinds
    )

    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document(main_cards, main_clusters)
    entries = plugin.render_bibliography(plan)
    assert len(entries) == len(main_cards)
    for cluster in main_clusters:
        assert plugin.render_cluster(cluster, plan).inline_text


def test_messy_essay_edge_cases_lean_verdicts() -> None:
    _main_cards, _main_clusters, edge_cases = _load_fixture_cases()
    by_id = {case_id: (cards, clusters) for case_id, cards, clusters, _ in edge_cases}
    plugin = HarvardCtrPlugin()

    partial_cards, partial_clusters = by_id["edge_partial_et_al_under_four"]
    partial_plan = plugin.plan_document(partial_cards, partial_clusters)
    partial_codes = {d.code for d in partial_plan.extra.get("lean_diagnostics", ())}
    assert partial_plan.extra.get("lean_verdict") in {"needs_input", "refused"}
    assert "PARTIAL_AUTHOR_LIST_ET_AL" in partial_codes

    unsup_cards, unsup_clusters = by_id["edge_unsupported_section_g99_99"]
    unsup_plan = plugin.plan_document(unsup_cards, unsup_clusters)
    unsup_codes = {d.code for d in unsup_plan.extra.get("lean_diagnostics", ())}
    assert unsup_plan.extra.get("lean_verdict") == "refused"
    assert "UNSUPPORTED_SECTION" in unsup_codes


def test_messy_essay_lean_docx_ooxml_and_camp_cite_audit(tmp_path: Path) -> None:
    cards, clusters, _edges = _load_fixture_cases()
    draft, word_sources, requirements = _build_essay_inputs(cards, clusters)

    docx_bytes = render_word(draft, word_sources, requirements)
    docx_path = tmp_path / "messy-essay-lean.docx"
    docx_path.write_bytes(docx_bytes)

    validate_docx_archive(docx_bytes)

    ooxml_result = OpenXmlValidator().validate(str(docx_path))
    assert ooxml_result.is_valid, tuple(str(err) for err in ooxml_result.errors)

    with zipfile.ZipFile(docx_path, "r") as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
        italic_count = len(root.findall(f".//{{{W_NS}}}i"))
        all_text = "\n".join("".join(para.itertext()) for para in root.findall(f".//{{{W_NS}}}p"))
    assert italic_count >= 10
    for expected in ("References", "Moreau", "et al.", "cited in"):
        assert expected in all_text, expected

    report = check(docx_path, style_id="harvard_ctr")
    assert report.verdict == "ready", (report.verdict, report.issues)
    assert report.coverage.references_scanned == len(cards)
    assert report.coverage.body_paragraphs_scanned > 0
