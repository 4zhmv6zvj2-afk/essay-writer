"""Conversion between legacy essay-writer pack mappings and typed ManuscriptIR."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeGuard

from essay_writer.domain.ir import (
    CitationAnchor,
    ManuscriptIR,
    StudentSeedNote,
    VisualBlock,
    VisualKind,
    normalize_referencing_style,
)
from essay_writer.domain.manuscript_citations import extract_citation_anchors
from essay_writer.domain.manuscript_sentences import parse_section_markdown


@dataclass
class _SectionSpec:
    section_id: str
    heading: str
    body: str
    heading_locked: bool
    visuals: list[VisualBlock] = field(default_factory=list)


def _is_non_text_sequence(value: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _resolve_visual_label(
    item: Mapping[str, Any],
    *,
    kind: VisualKind,
    index: int,
) -> str:
    raw_label = item.get("label")
    if isinstance(raw_label, str) and raw_label.strip():
        return raw_label.strip()
    prefix = "Table" if kind == "table" else "Figure"
    raw_title = item.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        number = item.get("number", index)
        return f"{prefix} {number}. {raw_title.strip()}"
    return f"{prefix} {index}"


def _coerce_label_citations(
    item: Mapping[str, Any],
    *,
    label: str,
) -> tuple[CitationAnchor, ...]:
    raw_label_cites = item.get("label_citations")
    if _is_non_text_sequence(raw_label_cites):
        return tuple(
            c if isinstance(c, CitationAnchor) else CitationAnchor.from_dict(c)
            for c in raw_label_cites
        )
    return extract_citation_anchors(label)


def _coerce_visual_grid(
    item: Mapping[str, Any],
) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    raw_headers = item.get("headers") or ()
    headers = tuple(str(h) for h in raw_headers) if _is_non_text_sequence(raw_headers) else ()
    raw_rows = item.get("rows") or ()
    rows = (
        tuple(tuple(str(cell) for cell in row) for row in raw_rows)
        if _is_non_text_sequence(raw_rows)
        else ()
    )
    return headers, rows


def _coerce_visual_block(
    item: Mapping[str, Any],
    *,
    default_kind: VisualKind,
    index: int,
) -> VisualBlock:
    raw_kind = item.get("kind")
    kind: VisualKind = raw_kind if raw_kind in ("table", "figure") else default_kind
    label = _resolve_visual_label(item, kind=kind, index=index)
    visual_id = str(item.get("visual_id") or f"{kind}-{index}")
    label_citations = _coerce_label_citations(item, label=label)
    headers, rows = _coerce_visual_grid(item)
    raw_chart_type = item.get("chart_type")
    chart_type: Any = raw_chart_type.strip() if isinstance(raw_chart_type, str) else ""
    return VisualBlock(
        visual_id=visual_id,
        kind=kind,
        label=label,
        label_citations=label_citations,
        headers=headers,
        rows=rows,
        chart_type=chart_type,
        x_label=str(item.get("x_label") or ""),
        y_label=str(item.get("y_label") or ""),
        caption=str(item.get("caption") or ""),
        source_note=str(item.get("source_note") or ""),
    )


def _extract_pack_title(pack: Mapping[str, Any]) -> str:
    raw_title = pack.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        return raw_title.strip()
    raw_assessment = pack.get("assessment")
    return raw_assessment.strip() if isinstance(raw_assessment, str) else ""


def _extract_pack_seed_notes(
    pack: Mapping[str, Any],
    seed_notes: Sequence[StudentSeedNote],
) -> list[StudentSeedNote]:
    parsed = list(seed_notes)
    if parsed:
        return parsed
    raw_pack_seeds = pack.get("seed_notes")
    if not _is_non_text_sequence(raw_pack_seeds):
        return parsed
    for item in raw_pack_seeds:
        if isinstance(item, StudentSeedNote):
            parsed.append(item)
        elif isinstance(item, Mapping):
            parsed.append(StudentSeedNote.from_dict(item))
    return parsed


def _coerce_section_visuals(raw_sec: Mapping[str, Any]) -> list[VisualBlock]:
    visuals: list[VisualBlock] = []
    raw_sec_visuals = raw_sec.get("visuals")
    if not _is_non_text_sequence(raw_sec_visuals):
        return visuals
    for v_idx, v_item in enumerate(raw_sec_visuals, start=1):
        if isinstance(v_item, VisualBlock):
            visuals.append(v_item)
        elif isinstance(v_item, Mapping):
            visuals.append(_coerce_visual_block(v_item, default_kind="table", index=v_idx))
    return visuals


def _collect_section_specs(
    pack: Mapping[str, Any],
) -> tuple[list[_SectionSpec], dict[str, int], dict[str, int]]:
    raw_sections = pack.get("sections") or ()
    if not _is_non_text_sequence(raw_sections):
        raise TypeError("pack['sections'] must be a sequence")

    specs: list[_SectionSpec] = []
    index_by_id: dict[str, int] = {}
    index_by_heading: dict[str, int] = {}
    for idx, raw_sec in enumerate(raw_sections, start=1):
        if not isinstance(raw_sec, Mapping):
            raise TypeError(f"pack['sections'][{idx - 1}] must be a mapping")
        sec_id = str(raw_sec.get("section_id") or f"sec-{idx}")
        heading = str(raw_sec.get("heading") or "")
        spec = _SectionSpec(
            section_id=sec_id,
            heading=heading,
            body=str(raw_sec.get("body") or ""),
            heading_locked=bool(raw_sec.get("heading_locked_by_outline", False)),
            visuals=_coerce_section_visuals(raw_sec),
        )
        index_by_id[sec_id] = len(specs)
        if heading.strip():
            index_by_heading[heading.strip().casefold()] = len(specs)
        specs.append(spec)
    return specs, index_by_id, index_by_heading


def _resolve_visual_target_index(
    item: Mapping[str, Any],
    *,
    specs: list[_SectionSpec],
    index_by_id: Mapping[str, int],
    index_by_heading: Mapping[str, int],
) -> int:
    raw_target_id = item.get("section_id")
    if isinstance(raw_target_id, str) and raw_target_id in index_by_id:
        return index_by_id[raw_target_id]
    raw_after = item.get("after_section") or item.get("section")
    if isinstance(raw_after, str):
        hit = index_by_heading.get(raw_after.strip().casefold())
        if hit is not None:
            return hit
    if not specs:
        specs.append(_SectionSpec(section_id="sec-1", heading="", body="", heading_locked=False))
    return len(specs) - 1


def _attach_top_level_visuals(
    pack: Mapping[str, Any],
    specs: list[_SectionSpec],
    index_by_id: Mapping[str, int],
    index_by_heading: Mapping[str, int],
) -> None:
    seen_visual_ids = {v.visual_id for spec in specs for v in spec.visuals}
    visual_groups: tuple[tuple[str, VisualKind], ...] = (("tables", "table"), ("figures", "figure"))
    for key, default_kind in visual_groups:
        raw_items = pack.get(key)
        if not _is_non_text_sequence(raw_items):
            continue
        for idx, item in enumerate(raw_items, start=1):
            if not isinstance(item, Mapping):
                continue
            visual = _coerce_visual_block(item, default_kind=default_kind, index=idx)
            if visual.visual_id in seen_visual_ids:
                continue
            seen_visual_ids.add(visual.visual_id)
            target_idx = _resolve_visual_target_index(
                item,
                specs=specs,
                index_by_id=index_by_id,
                index_by_heading=index_by_heading,
            )
            specs[target_idx].visuals.append(visual)


def pack_to_manuscript(
    sequence_id: str,
    pack: Mapping[str, Any],
    *,
    contract_sha256: str = "",
    evidence_sha256: str = "",
    revision: int = 1,
    seed_notes: Sequence[StudentSeedNote] = (),
) -> ManuscriptIR:
    """Convert an existing essay-writer pack dict into a typed ManuscriptIR."""
    if not isinstance(pack, Mapping):
        raise TypeError(f"pack must be a mapping, got {type(pack).__name__}")

    title = _extract_pack_title(pack)
    parsed_seeds = _extract_pack_seed_notes(pack, seed_notes)
    specs, index_by_id, index_by_heading = _collect_section_specs(pack)
    _attach_top_level_visuals(pack, specs, index_by_id, index_by_heading)

    sections = tuple(
        parse_section_markdown(
            spec.section_id,
            spec.heading,
            spec.body,
            heading_locked=spec.heading_locked,
            seed_notes=[s for s in parsed_seeds if s.section_id == spec.section_id],
            visuals=spec.visuals,
        )
        for spec in specs
    )
    raw_rejected = pack.get("rejected_source_ids") or ()
    rejected_ids = tuple(str(sid) for sid in raw_rejected)

    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=revision,
        contract_sha256=contract_sha256,
        evidence_sha256=evidence_sha256,
        title=title,
        sections=sections,
        rejected_source_ids=rejected_ids,
        seed_notes=tuple(parsed_seeds),
    )


def _visual_to_pack_entry(section_id: str, visual: VisualBlock) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "visual_id": visual.visual_id,
        "section_id": section_id,
        "kind": visual.kind,
        "label": visual.label,
        "title": visual.label,
        "label_citations": [c.to_dict() for c in visual.label_citations],
    }
    if visual.headers:
        entry["headers"] = list(visual.headers)
    if visual.rows:
        entry["rows"] = [list(r) for r in visual.rows]
    if visual.chart_type:
        entry["chart_type"] = visual.chart_type
    if visual.x_label:
        entry["x_label"] = visual.x_label
    if visual.y_label:
        entry["y_label"] = visual.y_label
    if visual.caption:
        entry["caption"] = visual.caption
    if visual.source_note:
        entry["source_note"] = visual.source_note
    return entry


def manuscript_to_pack(
    manuscript: ManuscriptIR,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    """Convert a ManuscriptIR back into a legacy-compatible essay-writer pack dict."""
    sections_out: list[dict[str, Any]] = []
    tables_out: list[dict[str, Any]] = []
    figures_out: list[dict[str, Any]] = []

    for sec in manuscript.sections:
        body = "\n\n".join(
            " ".join(unit.text.strip() for unit in para if unit.text.strip())
            for para in sec.paragraphs
            if para
        )
        sections_out.append(
            {
                "section_id": sec.section_id,
                "heading": sec.heading,
                "heading_locked_by_outline": sec.heading_locked_by_outline,
                "body": body,
                "visuals": [v.to_dict() for v in sec.visuals],
            }
        )
        for visual in sec.visuals:
            entry = _visual_to_pack_entry(sec.section_id, visual)
            if visual.kind == "table":
                tables_out.append(entry)
            else:
                figures_out.append(entry)

    pack: dict[str, Any] = {
        "sequence_id": manuscript.sequence_id,
        "revision": manuscript.revision,
        "ir_sha256": manuscript.ir_sha256,
        "title": manuscript.title,
        "sections": sections_out,
        "tables": tables_out,
        "figures": figures_out,
        "rejected_source_ids": list(manuscript.rejected_source_ids),
        "seed_notes": [seed.to_dict() for seed in manuscript.seed_notes],
    }
    if referencing_style is not None:
        pack["referencing_style"] = normalize_referencing_style(referencing_style)
    return pack
