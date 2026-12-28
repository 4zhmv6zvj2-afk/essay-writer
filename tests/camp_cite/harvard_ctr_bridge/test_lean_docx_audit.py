"""End-to-end Lean-only UK Cite Them Right .docx compilation and OOXML audit test."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import (
    CitationCluster,
    CitationItem,
    Locator,
    SecondaryRef,
    SourceCard,
    check,
    mapping_to_source_card,
    source_card_to_mapping,
)
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive
from essay_writer.word.render import render_word

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "camp_cite" / "messy_essay_bibliography.json"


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


def _load_main_fixture() -> tuple[tuple[SourceCard, ...], tuple[CitationCluster, ...]]:
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    cards: list[SourceCard] = []
    for raw in data["sources"]:
        card = mapping_to_source_card(raw)
        if raw.get("has_et_al") is True and not card.has_et_al:
            card = replace(card, has_et_al=True)
        cards.append(card)
    clusters = tuple(_parse_cluster_dict(cl) for cl in data["clusters"])
    return tuple(cards), clusters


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


def test_messy_essay_lean_docx_ooxml_and_camp_cite_audit(tmp_path: Path) -> None:
    cards, clusters = _load_main_fixture()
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
    assert italic_count > 0

    report = check(docx_path, style_id="harvard_ctr")
    assert report.verdict == "ready", (report.verdict, report.issues)
    assert report.coverage.references_scanned == len(cards)
    assert report.coverage.body_paragraphs_scanned > 0
