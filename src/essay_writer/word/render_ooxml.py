"""Imperative python-docx OOXML element builders for Word rendering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from camp_cite import TextRun
from essay_writer.brief.cover_spec import cover_stored_title
from essay_writer.citations.writer_markers import MarkerScan, parse_markers
from essay_writer.domain.text_norm import strip_control_and_bidi
from essay_writer.student_voice import prose_for_surface, scrub_local_paths_preserving_urls
from essay_writer.word.document_layout import (
    CoverBreakLatch,
    ResolvedDocumentLayout,
    add_styled_run,
    style_visual_table,
)
from essay_writer.word.docx_primitives import hanging_paragraph
from essay_writer.word.markdown_runs import emit_markdown_runs, parse_markdown_segments
from essay_writer.word.ooxml_charts import ChartEmbedState, add_native_chart
from essay_writer.word.render_model import (
    PreparedRender,
    RenderedCitation,
    cover_without_opening,
)
from essay_writer.word.render_references import (
    extract_reference_lines as _extract_reference_lines,
)
from essay_writer.word.render_references import (
    style_explicit_reference_lines as _style_explicit_reference_lines,
)
from essay_writer.word.render_validate import clean_text as _clean_text

if TYPE_CHECKING:
    from docx.document import Document as DocumentType


@dataclass(frozen=True)
class _ReferencesLayoutConfig:
    line_spacing: float
    heading_align: WD_ALIGN_PARAGRAPH
    heading_bold: bool
    page_break_before: bool
    hanging_indent_in: float
    space_after_pt: float


def _quote_field_arg(raw: str) -> str:
    return strip_control_and_bidi(raw).replace("\\", "\\\\").replace('"', '\\"')


def _append_citation_field(
    para: Any,
    citation: RenderedCitation,
    *,
    bold: bool,
    italic: bool,
) -> None:
    items = citation.field_items
    parts = [f'CITATION "{_quote_field_arg(items[0][0])}" \\p "{_quote_field_arg(items[0][1])}"']
    parts.extend(
        f'\\m "{_quote_field_arg(sid)}" \\p "{_quote_field_arg(pg)}"' for sid, pg in items[1:]
    )
    for kind, node in (
        ("begin", None),
        (None, " " + " ".join(parts) + " "),
        ("separate", None),
    ):
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
        if kind == "begin":
            el.set(qn("w:fldLock"), "true")
        if node is not None:
            el.text = node
        para.add_run()._r.append(el)
    for run_spec in citation.inline_runs:
        add_styled_run(
            para,
            run_spec.text,
            bold=bold or run_spec.bold,
            italic=italic or run_spec.italic,
            superscript=run_spec.superscript,
            small_caps=run_spec.small_caps,
        )
    end_el = OxmlElement("w:fldChar")
    end_el.set(qn("w:fldCharType"), "end")
    para.add_run()._r.append(end_el)


def render_span_text(
    para: Any,
    text: str,
    prepared: PreparedRender,
    *,
    bold: bool = False,
    scan: MarkerScan | None = None,
    strict_markers: bool = True,
) -> None:
    active_scan = scan if scan is not None else parse_markers(text)
    if active_scan.broken:
        if strict_markers:
            raise ValueError(f"Unreadable citation marker: {active_scan.broken[0]}")
        emit_markdown_runs(para, text, bold=bold)
        return

    citation_spans = [(span.start, span.end) for span in active_scan.spans]
    segments = parse_markdown_segments(text, citation_spans=citation_spans)
    preceding_plain: list[str] = []
    for seg in segments:
        if seg.span_index is None:
            add_styled_run(para, seg.text, bold=bold or seg.bold, italic=seg.italic)
            preceding_plain.append(seg.text)
            continue
        span = active_scan.spans[seg.span_index]
        try:
            citation = prepared.render_span(span, preceding_text="".join(preceding_plain))
        except ValueError:
            if strict_markers:
                raise
            add_styled_run(para, seg.text, bold=bold or seg.bold, italic=seg.italic)
            preceding_plain.append(seg.text)
            continue
        _append_citation_field(para, citation, bold=bold or seg.bold, italic=seg.italic)
        preceding_plain.append(citation.visible)


def render_visual_table(
    document: DocumentType,
    headers: Sequence[str] | None,
    rows: Sequence[Sequence[str]] | None,
    layout: ResolvedDocumentLayout,
    *,
    prepared: PreparedRender | None = None,
    strict_markers: bool = True,
) -> None:
    """Render a styled python-docx table with optional bold header row and cell citation support."""
    cols = len(headers or (rows[0] if rows else ()))
    total_rows = (1 if headers else 0) + (len(rows) if rows else 0)
    if cols <= 0 or total_rows <= 0:
        return
    table = document.add_table(rows=total_rows, cols=cols)
    style_visual_table(document, table, layout, has_header=bool(headers))

    def _fill_row(doc_row: Any, values: Sequence[str], *, bold: bool) -> None:
        for col_idx, raw_value in enumerate(values[:cols]):
            cell = doc_row.cells[col_idx]
            para = cell.paragraphs[0]
            para.alignment = WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.15
            cleaned = strip_control_and_bidi(prose_for_surface(raw_value, "word"))
            if not cleaned:
                continue
            if prepared is not None:
                render_span_text(
                    para,
                    cleaned,
                    prepared,
                    bold=bold,
                    strict_markers=strict_markers,
                )
            else:
                emit_markdown_runs(para, cleaned, bold=bold)

    row_offset = 0
    if headers:
        _fill_row(table.rows[0], headers, bold=True)
        row_offset = 1
    if rows:
        for idx, data_row in enumerate(rows):
            _fill_row(table.rows[row_offset + idx], data_row, bold=False)


def _append_visual_paragraph(
    document: DocumentType,
    raw_text: str,
    *,
    prepared: PreparedRender,
    line_spacing: float,
    cover_break: CoverBreakLatch,
    bold: bool = False,
    keep_with_next: bool = False,
    allow_citations: bool = True,
) -> None:
    cleaned = strip_control_and_bidi(prose_for_surface(raw_text, "word"))
    if not cleaned or not cleaned.strip():
        return
    para = document.add_paragraph()
    cover_break.apply(para)
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = line_spacing
    if keep_with_next:
        para.paragraph_format.keep_with_next = True
    if allow_citations:
        render_span_text(para, cleaned, prepared, bold=bold, strict_markers=True)
    else:
        emit_markdown_runs(para, cleaned)


def render_visual_block(
    document: DocumentType,
    visual: Mapping[str, Any],
    *,
    prepared: PreparedRender,
    resolved_layout: ResolvedDocumentLayout,
    cover_break: CoverBreakLatch,
    chart_state: ChartEmbedState,
) -> None:
    line_spacing = resolved_layout.line_spacing
    _append_visual_paragraph(
        document,
        str(visual["label"]),
        prepared=prepared,
        line_spacing=line_spacing,
        cover_break=cover_break,
        bold=True,
        keep_with_next=True,
    )
    chart_type = visual.get("chart_type")
    if visual.get("kind") == "figure" and chart_type in ("column", "bar", "line"):
        add_native_chart(
            document,
            chart_type=chart_type,
            headers=visual.get("headers") or (),
            rows=visual.get("rows") or (),
            x_label=str(visual.get("x_label") or ""),
            y_label=str(visual.get("y_label") or ""),
            alt_text=str(visual["label"]),
            state=chart_state,
        )
    elif visual.get("headers") is not None or visual.get("rows") is not None:
        render_visual_table(
            document,
            visual.get("headers"),
            visual.get("rows"),
            resolved_layout,
            prepared=prepared,
            strict_markers=True,
        )
    if visual.get("caption"):
        _append_visual_paragraph(
            document,
            str(visual["caption"]),
            prepared=prepared,
            line_spacing=line_spacing,
            cover_break=cover_break,
        )
    if visual.get("source_note"):
        _append_visual_paragraph(
            document,
            str(visual["source_note"]),
            prepared=prepared,
            line_spacing=line_spacing,
            cover_break=cover_break,
        )
    elif visual.get("source_line"):
        _append_visual_paragraph(
            document,
            str(visual["source_line"]),
            prepared=prepared,
            line_spacing=line_spacing,
            cover_break=cover_break,
            allow_citations=False,
        )


def _resolve_cover_header_items(title: str, req: Mapping[str, Any]) -> list[str]:
    alts = (
        cover_stored_title(req.get(k)) or _clean_text(req.get(k))
        for k in ("title", "assignment_title", "question")
    )
    resolved = cover_stored_title(title) or next((v for v in alts if v), "") or _clean_text(title)
    programme_raw = _clean_text(req.get("programme"))
    programme = (
        programme_raw
        if not programme_raw or programme_raw.casefold().startswith("programme:")
        else f"Programme: {programme_raw}"
    )
    mod_base = _clean_text(req.get("module")) or _clean_text(req.get("module_code"))
    mod_title = _clean_text(req.get("module_title"))
    if mod_base and mod_title and mod_title.casefold() not in mod_base.casefold():
        mod = f"{mod_base} {mod_title}"
    else:
        mod = mod_base or mod_title
    return [item for item in dict.fromkeys((resolved, programme, mod)) if item]


def _append_title_page_fields(candidates: list[str], req: Mapping[str, Any]) -> None:
    tp = req.get("title_page")
    if not isinstance(tp, Mapping):
        return
    if tp.get("registration"):
        reg = _clean_text(req.get("registration_number")) or _clean_text(req.get("student_number"))
        if reg:
            candidates.append(f"Registration number: {reg}")
    if tp.get("name") == "required":
        candidates.append("Name:")
    raw_fields = req.get("title_page_fields")
    if not isinstance(raw_fields, Mapping):
        return
    by_lower = {
        str(k).strip().casefold(): _clean_text(v)
        for k, v in raw_fields.items()
        if isinstance(k, str)
    }
    for label in tp.get("labels") or ():
        if not isinstance(label, str) or not label.strip():
            continue
        val = by_lower.get(label.strip().rstrip(":").strip().casefold())
        if val and val not in candidates:
            candidates.append(val)


def render_cover_lines(
    title: str,
    sections: Sequence[Mapping[str, Any]],
    req: Mapping[str, Any],
    counted: int,
) -> list[str]:
    """Cover lines from requirements: title, programme, module, and counted words (never a student name)."""
    candidates = _resolve_cover_header_items(title, req)
    _append_title_page_fields(candidates, req)
    candidates.append(f"Word count: {counted}")
    sec_dicts = [
        {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
        for s in sections
    ]
    return cover_without_opening(candidates, sec_dicts)


def _collect_reference_rows(
    prepared: PreparedRender,
    draft: Mapping[str, Any],
    requirements: Mapping[str, Any],
) -> list[tuple[TextRun, ...]]:
    explicit_markdown = _extract_reference_lines(
        draft.get("references_markdown")
    ) or _extract_reference_lines(requirements.get("references_markdown"))
    listed_ids = prepared.listed_reference_ids()
    if explicit_markdown:
        return _style_explicit_reference_lines(explicit_markdown, prepared)
    if listed_ids:
        return prepared.render_bibliography_rows()
    if not prepared.cited_ids:
        fallback_lines = _extract_reference_lines(requirements.get("fallback_references"))
        if fallback_lines:
            return _style_explicit_reference_lines(fallback_lines, prepared)
    return []


def _resolve_references_layout(
    prepared: PreparedRender,
    requirements: Mapping[str, Any],
    resolved_layout: ResolvedDocumentLayout,
) -> _ReferencesLayoutConfig:
    bib_layout = prepared.plugin.metadata.bibliography_layout
    raw_ref_layout = requirements.get("references_layout")
    ref_layout = raw_ref_layout if isinstance(raw_ref_layout, Mapping) else {}

    line_spacing = (
        float(ref_layout["line_spacing"])
        if ref_layout.get("line_spacing") is not None
        else resolved_layout.line_spacing
    )
    heading_align_raw = str(
        ref_layout.get("heading_alignment") or bib_layout.heading_alignment
    ).casefold()
    if heading_align_raw == "center":
        heading_align = WD_ALIGN_PARAGRAPH.CENTER
    elif heading_align_raw == "right":
        heading_align = WD_ALIGN_PARAGRAPH.RIGHT
    else:
        heading_align = WD_ALIGN_PARAGRAPH.LEFT
    heading_bold = (
        bool(ref_layout["heading_bold"])
        if "heading_bold" in ref_layout
        else bool(bib_layout.heading_bold)
    )
    page_break_before = (
        bool(ref_layout["page_break_before"])
        if "page_break_before" in ref_layout
        else bool(bib_layout.page_break_before)
    )
    hanging_indent_in = (
        float(ref_layout["hanging_indent_inches"])
        if ref_layout.get("hanging_indent_inches") is not None
        else float(bib_layout.hanging_indent_inches)
    )
    raw_space_after = (
        ref_layout["space_after_pt"]
        if ref_layout.get("space_after_pt") is not None
        else bib_layout.space_after_pt
    )
    return _ReferencesLayoutConfig(
        line_spacing=line_spacing,
        heading_align=heading_align,
        heading_bold=heading_bold,
        page_break_before=page_break_before,
        hanging_indent_in=hanging_indent_in,
        space_after_pt=max(0.0, float(raw_space_after)),
    )


def render_references_section(
    document: DocumentType,
    prepared: PreparedRender,
    draft: Mapping[str, Any],
    requirements: Mapping[str, Any],
    *,
    resolved_layout: ResolvedDocumentLayout,
    cover_break: CoverBreakLatch,
) -> None:
    """Emit References from explicit markdown, cited markers, or marker-less fallback references.

    Respects the Layout Boundary: explicit brief overrides in ``references_layout`` or
    ``page_layout`` always win over the style plugin's ``BibliographyLayout`` defaults.
    """
    run_rows = _collect_reference_rows(prepared, draft, requirements)
    if not run_rows and requirements.get("include_empty_references_heading") is not True:
        return

    cfg = _resolve_references_layout(prepared, requirements, resolved_layout)
    ref_h = document.add_heading(prepared.plugin.metadata.default_heading or "References", level=1)
    cover_break.apply(ref_h)
    ref_h.alignment = cfg.heading_align
    ref_h.paragraph_format.line_spacing = cfg.line_spacing
    if cfg.page_break_before:
        ref_h.paragraph_format.page_break_before = True
    if not cfg.heading_bold:
        for run in ref_h.runs:
            run.bold = False
    for runs in run_rows:
        cleaned_runs = [
            (piece, run_spec)
            for run_spec in runs
            if (piece := scrub_local_paths_preserving_urls(strip_control_and_bidi(run_spec.text)))
        ]
        if not cleaned_runs:
            continue
        para = hanging_paragraph(document)
        para.paragraph_format.line_spacing = cfg.line_spacing
        para.paragraph_format.left_indent = Inches(cfg.hanging_indent_in)
        para.paragraph_format.first_line_indent = Inches(-cfg.hanging_indent_in)
        para.paragraph_format.space_after = Pt(cfg.space_after_pt)
        for piece, run_spec in cleaned_runs:
            add_styled_run(
                para,
                piece,
                bold=run_spec.bold,
                italic=run_spec.italic,
                superscript=run_spec.superscript,
                small_caps=run_spec.small_caps,
            )
