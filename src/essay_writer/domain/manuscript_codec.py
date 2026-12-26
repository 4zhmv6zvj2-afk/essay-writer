"""Pure deterministic bridge between Markdown / legacy pack dicts and ManuscriptIR."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from essay_writer.domain.ir import (
    CitationAnchor,
    ManuscriptIR,
    StudentSeedNote,
    VisualBlock,
    VisualKind,
    normalize_referencing_style,
)
from essay_writer.domain.manuscript_citations import (
    NARRATIVE_CITE_PREFIX_CHARS as NARRATIVE_CITE_PREFIX_CHARS,
)
from essay_writer.domain.manuscript_citations import (
    NON_PAGE_LOCATOR_PAT as NON_PAGE_LOCATOR_PAT,
)
from essay_writer.domain.manuscript_citations import (
    STRICT_ROMAN_PAT as STRICT_ROMAN_PAT,
)
from essay_writer.domain.manuscript_citations import (
    extract_citation_anchors as extract_citation_anchors,
)
from essay_writer.domain.manuscript_citations import (
    is_non_page_locator as is_non_page_locator,
)
from essay_writer.domain.manuscript_citations import (
    is_valid_page_locator as is_valid_page_locator,
)
from essay_writer.domain.manuscript_citations import (
    mask_bracket_citations as mask_bracket_citations,
)
from essay_writer.domain.manuscript_citations import (
    missing_printed_pages as missing_printed_pages,
)
from essay_writer.domain.manuscript_citations import (
    parse_cjk_bracket_citation as parse_cjk_bracket_citation,
)
from essay_writer.domain.manuscript_citations import (
    replace_citation_markers_with_slots as replace_citation_markers_with_slots,
)
from essay_writer.domain.manuscript_citations import (
    strip_citation_markers as strip_citation_markers,
)
from essay_writer.domain.manuscript_quotes import (
    MARGIN_LINE_NUM_RE as MARGIN_LINE_NUM_RE,
)
from essay_writer.domain.manuscript_quotes import (
    quote_appears_in_normalized as quote_appears_in_normalized,
)
from essay_writer.domain.manuscript_quotes import (
    quote_appears_in_text as quote_appears_in_text,
)
from essay_writer.domain.manuscript_quotes import (
    quote_crosses_page_seam as quote_crosses_page_seam,
)
from essay_writer.domain.manuscript_sentences import (
    find_quote_spans as find_quote_spans,
)
from essay_writer.domain.manuscript_sentences import (
    is_direct_quote_sentence as _is_direct_quote_sentence,  # noqa: F401
)
from essay_writer.domain.manuscript_sentences import (
    parse_paragraphs_to_section as parse_paragraphs_to_section,
)
from essay_writer.domain.manuscript_sentences import (
    parse_section_markdown as parse_section_markdown,
)
from essay_writer.domain.manuscript_sentences import (
    split_sentences as split_sentences,
)
from essay_writer.domain.page_seam import (
    LINEBREAK_HYPHEN_RE as LINEBREAK_HYPHEN_RE,
)
from essay_writer.domain.page_seam import (
    ZERO_WIDTH_TRANS as ZERO_WIDTH_TRANS,
)
from essay_writer.domain.page_seam import (
    format_roman_page as format_roman_page,
)
from essay_writer.domain.page_seam import (
    is_page_of_footer_layout as is_page_of_footer_layout,
)
from essay_writer.domain.page_seam import (
    join_soft_hyphen_wraps as join_soft_hyphen_wraps,
)
from essay_writer.domain.page_seam import (
    normalize_quote_text as normalize_quote_text,
)
from essay_writer.domain.page_seam import (
    normalize_quote_text_with_hyphen_wraps as normalize_quote_text_with_hyphen_wraps,
)
from essay_writer.domain.page_seam import (
    parse_page_of_line as parse_page_of_line,
)
from essay_writer.domain.page_seam import (
    parse_roman_page as parse_roman_page,
)
from essay_writer.domain.page_seam import (
    strip_page_seam_boilerplate as strip_page_seam_boilerplate,
)
from essay_writer.domain.page_seam import (
    strip_page_seam_pair as strip_page_seam_pair,
)
from essay_writer.domain.page_seam import (
    strip_punctuation_footnote_superscripts as strip_punctuation_footnote_superscripts,
)


def collect_visual_anchors(
    visual: VisualBlock,
    *,
    include_axes: bool = True,
) -> tuple[CitationAnchor, ...]:
    """Collect deduplicated ``@S#`` anchors across a visual block's text surfaces."""
    candidates: list[CitationAnchor] = [
        *visual.label_citations,
        *extract_citation_anchors(visual.label),
    ]
    extra_texts = (
        (visual.caption, visual.source_note, visual.x_label, visual.y_label)
        if include_axes
        else (visual.caption, visual.source_note)
    )
    for extra_text in extra_texts:
        if extra_text:
            candidates.extend(extract_citation_anchors(extra_text))
    for cell in visual.headers:
        if cell:
            candidates.extend(extract_citation_anchors(cell))
    for row in visual.rows:
        for cell in row:
            if cell:
                candidates.extend(extract_citation_anchors(cell))
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    for anchor in candidates:
        key = (anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return tuple(merged)


def collect_manuscript_cited_source_ids(manuscript: ManuscriptIR) -> tuple[str, ...]:
    """Collect distinct cited ``source_id`` values across headings, prose, and visuals in manuscript order."""
    cited: list[str] = []
    seen: set[str] = set()

    def _add(source_id: str) -> None:
        if source_id not in seen:
            seen.add(source_id)
            cited.append(source_id)

    for section in manuscript.sections:
        if section.heading:
            for anchor in extract_citation_anchors(section.heading):
                _add(anchor.source_id)
        for para in section.paragraphs:
            for unit in para:
                for anchor in unit.locked_citations:
                    _add(anchor.source_id)
                for anchor in extract_citation_anchors(unit.text):
                    _add(anchor.source_id)
        for visual in section.visuals:
            for anchor in collect_visual_anchors(visual, include_axes=True):
                _add(anchor.source_id)
    return tuple(cited)


def _render_visual_markdown(visual: VisualBlock) -> str:
    lines = [f"**{visual.label}**"]
    if visual.headers:
        lines.append("| " + " | ".join(visual.headers) + " |")
        lines.append("| " + " | ".join("---" for _ in visual.headers) + " |")
    for row in visual.rows:
        lines.append("| " + " | ".join(row) + " |")
    if visual.caption.strip():
        lines.append(f"*{visual.caption.strip()}*")
    if visual.source_note.strip():
        lines.append(visual.source_note.strip())
    return "\n".join(lines)


def manuscript_to_markdown(manuscript: ManuscriptIR) -> str:
    """Render a ManuscriptIR cleanly to canonical Markdown."""
    blocks: list[str] = []
    if manuscript.title.strip():
        blocks.append(f"# {manuscript.title.strip()}")

    for section in manuscript.sections:
        if section.heading.strip():
            blocks.append(f"## {section.heading.strip()}")
        for para in section.paragraphs:
            rendered = " ".join(unit.text.strip() for unit in para if unit.text.strip())
            if rendered:
                blocks.append(rendered)
        for visual in section.visuals:
            blocks.append(_render_visual_markdown(visual))

    return "\n\n".join(blocks)


def _coerce_visual_block(
    item: Mapping[str, Any],
    *,
    default_kind: VisualKind,
    index: int,
) -> VisualBlock:
    raw_kind = item.get("kind")
    kind: VisualKind = raw_kind if raw_kind in ("table", "figure") else default_kind
    raw_label = item.get("label")
    raw_title = item.get("title")
    if isinstance(raw_label, str) and raw_label.strip():
        label = raw_label.strip()
    elif isinstance(raw_title, str) and raw_title.strip():
        prefix = "Table" if kind == "table" else "Figure"
        number = item.get("number", index)
        label = f"{prefix} {number}. {raw_title.strip()}"
    else:
        prefix = "Table" if kind == "table" else "Figure"
        label = f"{prefix} {index}"

    visual_id = str(item.get("visual_id") or f"{kind}-{index}")

    raw_label_cites = item.get("label_citations")
    if isinstance(raw_label_cites, Sequence) and not isinstance(raw_label_cites, (str, bytes)):
        label_citations = tuple(
            c if isinstance(c, CitationAnchor) else CitationAnchor.from_dict(c)
            for c in raw_label_cites
        )
    else:
        label_citations = extract_citation_anchors(label)

    raw_headers = item.get("headers") or ()
    headers = (
        tuple(str(h) for h in raw_headers)
        if isinstance(raw_headers, Sequence) and not isinstance(raw_headers, (str, bytes))
        else ()
    )
    raw_rows = item.get("rows") or ()
    rows = (
        tuple(tuple(str(cell) for cell in row) for row in raw_rows)
        if isinstance(raw_rows, Sequence) and not isinstance(raw_rows, (str, bytes))
        else ()
    )
    raw_chart_type = item.get("chart_type")
    chart_type: Any = raw_chart_type.strip() if isinstance(raw_chart_type, str) else ""
    x_label = str(item.get("x_label") or "")
    y_label = str(item.get("y_label") or "")
    caption = str(item.get("caption") or "")
    source_note = str(item.get("source_note") or "")
    return VisualBlock(
        visual_id=visual_id,
        kind=kind,
        label=label,
        label_citations=label_citations,
        headers=headers,
        rows=rows,
        chart_type=chart_type,
        x_label=x_label,
        y_label=y_label,
        caption=caption,
        source_note=source_note,
    )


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

    raw_title = pack.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        raw_assessment = pack.get("assessment")
        title = raw_assessment.strip() if isinstance(raw_assessment, str) else ""
    else:
        title = raw_title.strip()

    parsed_seeds: list[StudentSeedNote] = list(seed_notes)
    if not parsed_seeds:
        raw_pack_seeds = pack.get("seed_notes")
        if isinstance(raw_pack_seeds, Sequence) and not isinstance(raw_pack_seeds, (str, bytes)):
            for item in raw_pack_seeds:
                if isinstance(item, StudentSeedNote):
                    parsed_seeds.append(item)
                elif isinstance(item, Mapping):
                    parsed_seeds.append(StudentSeedNote.from_dict(item))

    raw_sections = pack.get("sections") or ()
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, (str, bytes)):
        raise TypeError("pack['sections'] must be a sequence")

    section_specs: list[tuple[str, str, str, bool, list[VisualBlock]]] = []
    section_index_by_id: dict[str, int] = {}
    section_index_by_heading: dict[str, int] = {}

    for idx, raw_sec in enumerate(raw_sections, start=1):
        if not isinstance(raw_sec, Mapping):
            raise TypeError(f"pack['sections'][{idx - 1}] must be a mapping")
        sec_id = str(raw_sec.get("section_id") or f"sec-{idx}")
        heading = str(raw_sec.get("heading") or "")
        body = str(raw_sec.get("body") or "")
        locked = bool(raw_sec.get("heading_locked_by_outline", False))
        sec_visuals: list[VisualBlock] = []
        raw_sec_visuals = raw_sec.get("visuals")
        if isinstance(raw_sec_visuals, Sequence) and not isinstance(raw_sec_visuals, (str, bytes)):
            for v_idx, v_item in enumerate(raw_sec_visuals, start=1):
                if isinstance(v_item, VisualBlock):
                    sec_visuals.append(v_item)
                elif isinstance(v_item, Mapping):
                    sec_visuals.append(
                        _coerce_visual_block(v_item, default_kind="table", index=v_idx)
                    )
        section_index_by_id[sec_id] = len(section_specs)
        if heading.strip():
            section_index_by_heading[heading.strip().casefold()] = len(section_specs)
        section_specs.append((sec_id, heading, body, locked, sec_visuals))

    seen_visual_ids = {v.visual_id for _, _, _, _, sec_vis in section_specs for v in sec_vis}
    visual_groups: tuple[tuple[str, VisualKind], ...] = (("tables", "table"), ("figures", "figure"))
    for key, default_kind in visual_groups:
        raw_items = pack.get(key)
        if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
            continue
        for idx, item in enumerate(raw_items, start=1):
            if not isinstance(item, Mapping):
                continue
            visual = _coerce_visual_block(item, default_kind=default_kind, index=idx)
            if visual.visual_id in seen_visual_ids:
                continue
            seen_visual_ids.add(visual.visual_id)
            target_idx: int | None = None
            raw_target_id = item.get("section_id")
            if isinstance(raw_target_id, str) and raw_target_id in section_index_by_id:
                target_idx = section_index_by_id[raw_target_id]
            else:
                raw_after = item.get("after_section") or item.get("section")
                if isinstance(raw_after, str):
                    target_idx = section_index_by_heading.get(raw_after.strip().casefold())
            if target_idx is None:
                if not section_specs:
                    section_specs.append(("sec-1", "", "", False, []))
                target_idx = len(section_specs) - 1
            section_specs[target_idx][4].append(visual)

    sections = tuple(
        parse_section_markdown(
            sec_id,
            heading,
            body,
            heading_locked=locked,
            seed_notes=[s for s in parsed_seeds if s.section_id == sec_id],
            visuals=sec_visuals,
        )
        for sec_id, heading, body, locked, sec_visuals in section_specs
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
        visuals_out = [v.to_dict() for v in sec.visuals]
        sections_out.append(
            {
                "section_id": sec.section_id,
                "heading": sec.heading,
                "heading_locked_by_outline": sec.heading_locked_by_outline,
                "body": body,
                "visuals": visuals_out,
            }
        )
        for visual in sec.visuals:
            entry: dict[str, Any] = {
                "visual_id": visual.visual_id,
                "section_id": sec.section_id,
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
