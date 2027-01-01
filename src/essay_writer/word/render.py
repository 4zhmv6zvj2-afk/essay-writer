"""Pure, deterministic Word (.docx) rendering from a marker draft record.

Zero imports from legacy 10-stage workflow modules (``stages.*``, ``tools``,
``tool_reply``, ``word.validate``, ``word.gates``, ``word.review``, ``word.revise``,
``word.review_state``, ``word.saved_draft``, ``word.draft_record``,
``workspace.confirm``, or ``workspace.state``).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from docx import Document

from essay_writer.word.citation_fields import CitationFieldRead as CitationFieldRead
from essay_writer.word.citation_fields import MatchedField as MatchedField
from essay_writer.word.citation_fields import PlainCitation as PlainCitation
from essay_writer.word.citation_fields import UnmatchedField as UnmatchedField
from essay_writer.word.citation_fields import clean_text as _clean_text
from essay_writer.word.citation_fields import (
    find_plain_citations as _find_plain_citations,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.citation_fields import (
    format_citation_marker as _format_citation_marker,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.citation_fields import is_seq as _is_seq
from essay_writer.word.citation_fields import paragraph_segments as paragraph_segments
from essay_writer.word.citation_fields import (
    parse_citation_instruction as _parse_citation_instruction,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.citation_fields import read_citation_fields as read_citation_fields
from essay_writer.word.citation_fields import sanitize_citation_page as sanitize_citation_page
from essay_writer.word.document_layout import (
    CoverBreakLatch,
    add_cover_paragraphs,
    apply_essay_document_layout,
    resolve_document_layout,
)
from essay_writer.word.docx_primitives import (
    WORD_TITLE_SPARE,
    EmptyFooter,
    document_title,
    drop_stale_styles_with_effects,
)
from essay_writer.word.markdown_runs import create_block_paragraph
from essay_writer.word.ooxml_charts import ChartEmbedState
from essay_writer.word.render_model import PreparedRender as PreparedRender
from essay_writer.word.render_model import RenderedCitation as RenderedCitation
from essay_writer.word.render_model import (
    RenderedCitation as _RenderedCitation,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.render_model import RenderParagraph as RenderParagraph
from essay_writer.word.render_model import RenderSection as RenderSection
from essay_writer.word.render_model import (
    count_rendered_word_breakdown as count_rendered_word_breakdown,
)
from essay_writer.word.render_model import cover_without_opening as cover_without_opening
from essay_writer.word.render_model import first_essay_paragraph as first_essay_paragraph
from essay_writer.word.render_model import footer_has_page as footer_has_page
from essay_writer.word.render_model import partition_visuals_by_section, resolve_exclude_citations
from essay_writer.word.render_model import (
    prepare_render_draft as _prepare_render_draft,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.render_model import prepare_render_draft as prepare_render_draft
from essay_writer.word.render_ooxml import render_cover_lines as render_cover_lines
from essay_writer.word.render_ooxml import render_references_section as _render_references_section
from essay_writer.word.render_ooxml import render_span_text as _render_span_text
from essay_writer.word.render_ooxml import render_visual_block
from essay_writer.word.render_references import (
    extract_manual_citations_opt as _extract_manual_citations_opt,
)
from essay_writer.word.render_references import (
    style_explicit_reference_lines as _style_explicit_reference_lines,  # noqa: F401  # backward-compatible test/caller re-export
)
from essay_writer.word.render_validate import validate_draft
from essay_writer.word.render_validate import validate_table_grid as validate_table_grid

if TYPE_CHECKING:
    from docx.document import Document as DocumentType


def _resolve_cover_lines(
    title: str,
    sections: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
    counted: int,
) -> list[str]:
    explicit_cover = requirements.get("cover_lines")
    if _is_seq(explicit_cover):
        sec_dicts = [
            {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
            for s in sections
        ]
        return cover_without_opening([str(item) for item in explicit_cover], sec_dicts)
    return render_cover_lines(title, sections, requirements, counted)


def _resolve_document_title(
    title: str,
    sections: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
) -> str:
    explicit_title = requirements.get("document_title")
    if isinstance(explicit_title, str) and explicit_title.strip():
        return explicit_title
    first = next((p for s in sections for p in s["paragraphs"] if p.strip()), "")
    q_txt = _clean_text(requirements.get("question"))
    mod_fb = _clean_text(requirements.get("module_code")) or _clean_text(requirements.get("module"))
    return document_title(title, q_txt, mod_fb, opening=first, fallback=WORD_TITLE_SPARE)


def render_word_document(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
    *,
    strict_body_markers: bool = True,
    footer_check: Callable[[DocumentType], bool] | None = None,
) -> tuple[bytes, int]:
    """Build an essay .docx in memory and return ``(docx_bytes, counted_words)``."""
    if not isinstance(requirements, Mapping):
        raise ValueError("Requirements must be an object.")
    title, sections, visuals = validate_draft(draft)

    raw_style = (
        requirements.get("referencing_style") or draft.get("referencing_style") or "harvard_ctr"
    )
    prepared = prepare_render_draft(
        sections,
        sources=sources,
        visuals=visuals,
        exclude_citations=resolve_exclude_citations(requirements),
        referencing_style=str(raw_style),
        manual_citations=_extract_manual_citations_opt(requirements),
    )
    if strict_body_markers:
        prepared = prepared.require_renderable()
    counted = prepared.word_count

    raw_layout = requirements.get("page_layout")
    resolved_layout = resolve_document_layout(
        prepared.plugin.metadata.document_layout,
        raw_layout if isinstance(raw_layout, Mapping) else None,
    )
    cover = _resolve_cover_lines(title, sections, requirements, counted)
    document = Document()
    apply_essay_document_layout(document, resolved_layout, different_first_page=bool(cover))
    if not (footer_check or footer_has_page)(document):
        raise EmptyFooter()

    document.core_properties.title = _resolve_document_title(title, sections, requirements)
    add_cover_paragraphs(document, cover, resolved_layout)
    cover_break = CoverBreakLatch(bool(cover))

    visuals_by_sec_idx, trailing_visuals = partition_visuals_by_section(sections, visuals)
    chart_state = ChartEmbedState()

    for sec_idx, sec in enumerate(prepared.sections):
        if sec.heading_surface.strip():
            hpara = document.add_heading("", level=sec.heading_level)
            cover_break.apply(hpara)
            hpara.paragraph_format.line_spacing = resolved_layout.line_spacing
            _render_span_text(
                hpara,
                sec.heading_surface,
                prepared,
                scan=sec.heading_surface_scan,
                strict_markers=strict_body_markers,
            )
        for para_block in sec.paragraphs:
            if para_block.kind == "empty":
                continue
            para = create_block_paragraph(
                document,
                para_block.kind,
                heading_level=para_block.heading_level,
                line_spacing=resolved_layout.line_spacing,
                justify=resolved_layout.justify,
                cover_break=cover_break,
            )
            _render_span_text(
                para,
                para_block.surface_text,
                prepared,
                scan=para_block.surface_scan,
                strict_markers=strict_body_markers,
            )
        for visual in visuals_by_sec_idx.get(sec_idx, ()):
            render_visual_block(
                document,
                visual,
                prepared=prepared,
                resolved_layout=resolved_layout,
                cover_break=cover_break,
                chart_state=chart_state,
            )

    for visual in trailing_visuals:
        render_visual_block(
            document,
            visual,
            prepared=prepared,
            resolved_layout=resolved_layout,
            cover_break=cover_break,
            chart_state=chart_state,
        )

    _render_references_section(
        document,
        prepared,
        draft,
        requirements,
        resolved_layout=resolved_layout,
        cover_break=cover_break,
    )

    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue(), counted


def render_word(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
) -> bytes:
    """Render an essay .docx from a marker draft record, sources, and requirements."""
    docx_bytes, _counted = render_word_document(
        draft,
        sources,
        requirements,
        strict_body_markers=True,
    )
    return docx_bytes
