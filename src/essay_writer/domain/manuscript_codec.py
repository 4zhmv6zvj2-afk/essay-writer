"""Pure deterministic bridge between Markdown / legacy pack dicts and ManuscriptIR."""

from __future__ import annotations

from essay_writer.domain.ir import (
    CitationAnchor,
    ManuscriptIR,
    VisualBlock,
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
from essay_writer.domain.manuscript_pack import (
    manuscript_to_pack as manuscript_to_pack,
)
from essay_writer.domain.manuscript_pack import (
    pack_to_manuscript as pack_to_manuscript,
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
