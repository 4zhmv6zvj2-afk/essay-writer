"""Pure, deterministic Word (.docx) rendering from a marker draft record.

Zero imports from legacy 10-stage workflow modules (``stages.*``, ``tools``,
``tool_reply``, ``word.validate``, ``word.gates``, ``word.review``, ``word.revise``,
``word.review_state``, ``word.saved_draft``, ``word.draft_record``,
``workspace.confirm``, or ``workspace.state``).
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeGuard

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from camp_cite import (
    CitationCluster,
    DocumentCitationPlan,
    SourceCard,
    StylePlugin,
    TextRun,
)
from essay_writer.brief.cover_spec import cover_stored_title
from essay_writer.citations.camp_cite_adapter import (
    get_essay_style,
    marker_span_to_cluster,
    normalize_essay_style,
    source_mapping_to_card,
    style_saved_reference_line,
)
from essay_writer.citations.textutil import WORD, is_reference_heading
from essay_writer.citations.writer_markers import (
    MarkerScan,
    MarkerSpan,
    parse_markers,
    parse_secondary_citation_clause,
)
from essay_writer.domain.manuscript_codec import (
    NON_PAGE_LOCATOR_PAT,
    is_non_page_locator,
)
from essay_writer.research.sources import is_retracted_source
from essay_writer.student_voice import prose_for_surface, strip_word_labels
from essay_writer.word.docx_primitives import (
    HASH_HEADING,
    WORD_TITLE_LIMIT,
    WORD_TITLE_SPARE,
    EmptyFooter,
    document_title,
    docx_style_names,
    drop_stale_styles_with_effects,
    flat_title,
    font,
    hanging_paragraph,
    heading_parts,
    open_docx_safe,
    paragraph,
    paragraph_style_name,
    paragraph_text,
    strip_control_and_bidi,
    style_document,
)
from essay_writer.word.ooxml_charts import ChartEmbedState, add_native_chart

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

_BULLET_LINE = re.compile(r"^[ \t]*[-*•][ \t]+(\S.*)$")
_RULE_ONLY = re.compile(r"^[-*•\s]+$")
_NARRATIVE_YEAR_START = re.compile(
    r"^(?:\d{4}[a-z]?|no\s+date(?:\s+[a-z])?|n\.d\.(?:-?[a-z])?|in\s+press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?)(?=$|\s|,|;|:)",
    re.IGNORECASE,
)
_NARRATIVE_YEAR_TOKEN = re.compile(
    r"(?i)(?:\b\d{4}[a-z]?|\bno\s++date(?:\s++[a-z])?|\bn\.d\.(?:-?[a-z])?|"
    r"\bin\s++press(?:[-\s][a-z])?|\bforthcoming(?:[-\s][a-z])?)(?=\s*+(?:,|$))"
)
_INVERTED_LEAD_INITIALS_RE = re.compile(
    r"^([^,&]+),\s*([A-Z](?:[.\s\-]*[A-Z]\.?){0,4})(?=\s*(?:&|and|et\s+al\.?|$))"
)
_LEADING_DOTTED_INITIALS_RE = re.compile(r"^((?:[A-Z]\.(?:-[A-Z]\.)?\s++)+)(.+)$")
_POSSESSIVE_TAIL = re.compile(r"(?:['\u2019]s|['\u2019])$")
_BRACKET_ORG_ABBR_TAIL = re.compile(r"\s+\[([A-Z][A-Z0-9&.\-]{1,15})\]$")
_MD_ITALIC_SPAN = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


def _ends_with_author_boundary(prefix: str, candidate: str) -> bool:
    if not candidate or len(prefix) < len(candidate):
        return False
    if prefix[-len(candidate) :].casefold() != candidate.casefold():
        return False
    boundary_pos = len(prefix) - len(candidate)
    return boundary_pos == 0 or not prefix[boundary_pos - 1].isalnum()


def _split_author_and_year_tail(part: str) -> tuple[str, str, bool] | None:
    """Split a citation part like ``Smith, 2020, p. 12`` or ``Smith 2020, p. 12`` into ``(author, rest, had_comma)``."""
    match = _NARRATIVE_YEAR_TOKEN.search(part)
    if match is None or match.start() == 0:
        return None
    raw_prefix = part[: match.start()]
    if not (raw_prefix[-1].isspace() or raw_prefix[-1] == ","):
        return None
    trimmed_prefix = raw_prefix.rstrip()
    had_comma = trimmed_prefix.endswith(",")
    author = trimmed_prefix.rstrip(",").rstrip()
    rest = part[match.start() :].strip()
    if not author or not rest or _NARRATIVE_YEAR_START.match(rest) is None:
        return None
    return author, rest, had_comma


def _narrative_author_candidates(lead_author: str) -> list[str]:
    """Generate narrative surface forms matching ``lead_author`` (inverted initials, '&'/'and', Oxford comma)."""
    bases: list[str] = [lead_author]
    inv_m = _INVERTED_LEAD_INITIALS_RE.match(lead_author)
    if inv_m is not None:
        surname_part = inv_m.group(1).strip()
        inits_raw = inv_m.group(2).strip()
        tail = lead_author[inv_m.end() :]
        tokens = [ch for ch in inits_raw if ch.isalpha()]
        if tokens and surname_part:
            spaced = " ".join(tokens)
            dotted = " ".join(f"{t}." for t in tokens)
            stacked = "".join(tokens)
            for form in (spaced, dotted, stacked):
                bases.append(f"{form} {surname_part}{tail}")
    dot_m = _LEADING_DOTTED_INITIALS_RE.match(lead_author)
    if dot_m is not None:
        undotted = dot_m.group(1).replace(".", "")
        bases.append(f"{undotted}{dot_m.group(2)}")

    candidates: list[str] = []
    seen: set[str] = set()
    for base in bases:
        forms = [base]
        if " & " in base:
            forms.append(base.replace(" & ", " and "))
            if ", " in base and ", & " not in base:
                forms.append(base.replace(" & ", ", and "))
            if ", & " in base:
                forms.append(base.replace(", & ", " and "))
        elif " and " in base and ", " in base and ", and " not in base:
            forms.append(base.replace(" and ", ", and "))
        for form in forms:
            key = form.casefold()
            if key not in seen:
                seen.add(key)
                candidates.append(form)
    return candidates


def _strip_redundant_narrative_author(
    span: MarkerSpan,
    visible: str,
    preceding_text: str,
    *,
    full_org_name: str = "",
) -> str:
    """Drop duplicated author name in ``Author [@S1, p. 12]`` -> ``Author (2020, p. 12)``.

    Supports both comma-separated styles (CTR / APA 7th) and comma-free UNSW
    Australian Harvard, including group abbreviations in both styles.
    """
    if (
        span.form != "parenthetical"
        or not preceding_text
        or not preceding_text[-1].isspace()
        or not (visible.startswith("(") and visible.endswith(")"))
        or any(item.primary_author for item in span.items)
    ):
        return visible
    parts = [part.strip() for part in visible[1:-1].split(";")]
    if not parts:
        return visible
    lead_author = ""
    had_comma = True
    rests: list[str] = []
    for part in parts:
        split = _split_author_and_year_tail(part)
        if split is None:
            return visible
        author, rest, part_comma = split
        if not lead_author:
            lead_author = author
            had_comma = part_comma
        elif author.casefold() != lead_author.casefold():
            return visible
        rests.append(rest)
    prefix = _POSSESSIVE_TAIL.sub("", preceding_text.rstrip())
    for cand in _narrative_author_candidates(lead_author):
        if _ends_with_author_boundary(prefix, cand):
            return "(" + "; ".join(rests) + ")"
    abbr_match = _BRACKET_ORG_ABBR_TAIL.search(lead_author)
    if abbr_match is not None:
        base_author = lead_author[: abbr_match.start()].strip()
        abbr = abbr_match.group(1)
        if _ends_with_author_boundary(prefix, base_author):
            joiner = ", " if had_comma else " "
            return "(" + "; ".join(f"{abbr}{joiner}{r}" for r in rests) + ")"
    if full_org_name and _ends_with_author_boundary(prefix, full_org_name):
        return "(" + "; ".join(rests) + ")"
    return visible


def _preserve_runs_after_strip(
    original_runs: tuple[TextRun, ...],
    raw_visible: str,
    stripped_visible: str,
) -> tuple[TextRun, ...]:
    """Slice ``original_runs`` so italic/bold spans survive redundant-author stripping."""
    if not original_runs or not any(r.italic or r.bold for r in original_runs):
        return (TextRun(stripped_visible),)
    if stripped_visible == raw_visible:
        return original_runs
    # Build per-character style lookup from original_runs
    char_styles: list[tuple[bool, bool, bool, bool]] = []
    for run in original_runs:
        style_key = (run.italic, run.bold, run.superscript, run.small_caps)
        char_styles.extend([style_key] * len(run.text))
    if len(char_styles) != len(raw_visible):
        return (TextRun(stripped_visible),)

    out: list[TextRun] = []
    search_from = 0
    if stripped_visible.startswith("(") and stripped_visible.endswith(")"):
        out.append(TextRun("("))
        inner_parts = stripped_visible[1:-1].split("; ")
        for idx, part in enumerate(inner_parts):
            if idx > 0:
                out.append(TextRun("; "))
            pos = raw_visible.find(part, search_from)
            if pos >= 0:
                for offset, ch in enumerate(part):
                    it, bo, sup, sc = char_styles[pos + offset]
                    if out and (
                        out[-1].italic == it
                        and out[-1].bold == bo
                        and out[-1].superscript == sup
                        and out[-1].small_caps == sc
                    ):
                        out[-1] = TextRun(
                            out[-1].text + ch,
                            italic=it,
                            bold=bo,
                            superscript=sup,
                            small_caps=sc,
                        )
                    else:
                        out.append(TextRun(ch, italic=it, bold=bo, superscript=sup, small_caps=sc))
                search_from = pos + len(part)
            else:
                out.append(TextRun(part))
        out.append(TextRun(")"))
        return tuple(out)
    return (TextRun(stripped_visible),)


def _clean_text(value: object) -> str:
    return (
        str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    )


def _is_seq(value: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _bullet_item_text(text: str) -> str | None:
    match = _BULLET_LINE.match(text)
    if match is None:
        return None
    item = match.group(1)
    if _RULE_ONLY.fullmatch(item):
        return None
    return item


def validate_table_grid(
    raw_headers: object,
    raw_rows: object,
    *,
    allow_sequence: bool = False,
    table_index: int | None = None,
) -> tuple[list[str] | None, list[list[str]] | None, str | None]:
    """Validate optional structured table headers and rows."""
    if raw_headers is None and raw_rows is None:
        return None, None, None

    def _is_container(value: object) -> bool:
        if allow_sequence:
            return isinstance(value, Sequence) and not isinstance(value, (str, bytes))
        return isinstance(value, list)

    clean_headers: list[str] | None = None
    if raw_headers is not None:
        if (
            not _is_container(raw_headers)
            or not isinstance(raw_headers, Sequence)
            or not raw_headers
            or not all(isinstance(cell, str) for cell in raw_headers)
            or not any(cell.strip() for cell in raw_headers)
        ):
            msg = (
                f"tables[{table_index}].headers must be a non-empty list of text cells."
                if table_index is not None
                else "Draft table headers must be a non-empty list of text cells."
            )
            return None, None, msg
        clean_headers = [cell.strip() for cell in raw_headers]
    clean_rows: list[list[str]] | None = None
    if raw_rows is not None:
        if not _is_container(raw_rows) or not isinstance(raw_rows, Sequence) or not raw_rows:
            msg = (
                f"tables[{table_index}].rows must be a non-empty list of rows."
                if table_index is not None
                else "Draft table rows must be a non-empty list of rows."
            )
            return None, None, msg
        expected_cols = len(clean_headers) if clean_headers is not None else None
        clean_rows = []
        for row_idx, row in enumerate(raw_rows):
            if (
                not _is_container(row)
                or not isinstance(row, Sequence)
                or not row
                or not all(isinstance(cell, str) for cell in row)
            ):
                msg = (
                    f"tables[{table_index}].rows[{row_idx}] must be a non-empty list of text cells."
                    if table_index is not None
                    else "Each draft table row must be a non-empty list of text cells."
                )
                return None, None, msg
            if expected_cols is None:
                expected_cols = len(row)
            elif len(row) != expected_cols:
                msg = (
                    f"tables[{table_index}].rows[{row_idx}] has {len(row)} cells; expected {expected_cols}."
                    if table_index is not None
                    else "Draft table rows must match the table column count."
                )
                return None, None, msg
            clean_rows.append([cell.strip() for cell in row])
    return clean_headers, clean_rows, None


def footer_has_page(document: DocumentType) -> bool:
    """True when the first section footer carries a Word PAGE field."""
    xml = document.sections[0].footer._element.xml
    return "PAGE" in xml and "instrText" in xml


def first_essay_paragraph(sections: object) -> str:
    """The paragraph the essay body starts with.

    A short section heading is not that paragraph. A heading longer than
    the Word title limit is the opening paragraph itself.
    """
    if not isinstance(sections, list):
        return ""
    for section in sections:
        if not isinstance(section, dict):
            continue
        heading = flat_title(section.get("heading"))
        if is_reference_heading(heading):
            continue
        if len(heading) > WORD_TITLE_LIMIT:
            return heading
        body = section.get("body")
        if not isinstance(body, str):
            continue
        for line in body.splitlines():
            flat = flat_title(line)
            if flat:
                return flat
    return ""


def cover_without_opening(lines: list[str], sections: object) -> list[str]:
    """Leave the essay's first paragraph out of the cover.

    That paragraph stays in the essay, once. A short cover line that is not
    the same paragraph stays.
    """
    opening = first_essay_paragraph(sections)
    if not opening:
        return list(lines)
    kept: list[str] = []
    dropped = False
    for line in lines:
        if not dropped and flat_title(line) == opening:
            dropped = True
            continue
        kept.append(line)
    return kept


@dataclass(frozen=True)
class _RenderedCitation:
    visible: str
    inline_runs: tuple[TextRun, ...]
    field_items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _RenderParagraph:
    surface_text: str
    kind: Literal["body", "bullet", "heading", "empty"]
    heading_level: int
    surface_scan: MarkerScan


@dataclass(frozen=True)
class _RenderSection:
    heading_level: int
    heading_surface: str
    heading_surface_scan: MarkerScan
    paragraphs: tuple[_RenderParagraph, ...]
    section_id: str = ""
    word_count: int = 0


@dataclass(frozen=True)
class _PreparedRender:
    sources: tuple[dict[str, Any], ...]
    sections: tuple[_RenderSection, ...]
    cited_ids: tuple[str, ...]
    referencing_style: str
    plugin: StylePlugin
    plan: DocumentCitationPlan
    id_map: Mapping[str, str]
    span_occurrence_ids: Mapping[tuple[int, int], str]
    word_count: int
    by_lookup: Mapping[str, dict[str, Any]]
    duplicate_keys: frozenset[str]
    render_error: str | None

    def require_renderable(self) -> _PreparedRender:
        if self.render_error is not None:
            raise ValueError(self.render_error)
        return self

    def render_span(
        self,
        span: MarkerSpan,
        *,
        preceding_text: str = "",
        occurrence_id: str | None = None,
    ) -> _RenderedCitation:
        items: list[tuple[str, str]] = []
        for item in span.items:
            if item.source_id in self.duplicate_keys:
                raise ValueError(f"{item.source_id}: duplicate source id.")
            src = self.by_lookup.get(item.source_id)
            if src is None:
                raise ValueError(f"{item.source_id}: that source is not on the list.")
            if is_retracted_source(src):
                raise ValueError(
                    f"{item.source_id}: that source has been retracted and cannot be cited."
                )
            canon = _clean_text(src.get("source_id"))
            if not canon:
                raise ValueError(f"{item.source_id}: missing source id.")
            items.append((canon, item.page))
        occ = occurrence_id or self.span_occurrence_ids.get((id(span), span.start), "occ-ad-hoc")
        cluster = marker_span_to_cluster(
            span,
            occurrence_id=occ,
            position_index=0,
            id_map=self.id_map,
        )
        rendered = self.plugin.render_cluster(cluster, self.plan)
        raw_visible = rendered.inline_text
        full_org_name = _sole_org_name_for_cluster(cluster, self.plan)
        visible = _strip_redundant_narrative_author(
            span, raw_visible, preceding_text, full_org_name=full_org_name
        )
        if visible != raw_visible:
            inline_runs = _preserve_runs_after_strip(rendered.inline_runs, raw_visible, visible)
        else:
            inline_runs = rendered.inline_runs or (TextRun(visible),)
        return _RenderedCitation(visible=visible, inline_runs=inline_runs, field_items=tuple(items))

    def listed_reference_ids(self) -> tuple[str, ...]:
        omitted = {
            _clean_text(row.get("source_id"))
            for row in self.sources
            if row.get("omit_reference") is True
        }
        return tuple(cid for cid in self.cited_ids if cid not in omitted)

    def render_bibliography_rows(self) -> list[tuple[TextRun, ...]]:
        omitted = {
            _clean_text(row.get("source_id"))
            for row in self.sources
            if row.get("omit_reference") is True
        }
        filtered_order = tuple(sid for sid in self.plan.bibliography_order if sid not in omitted)
        if not filtered_order:
            return []
        bib_plan = replace(self.plan, bibliography_order=filtered_order)
        entries = self.plugin.render_bibliography(bib_plan)
        rows: list[tuple[TextRun, ...]] = []
        for entry in entries:
            if strip_word_labels(entry.text).strip():
                rows.append(entry.runs)
        return rows


def _index_render_sources(
    sources: Sequence[Mapping[str, Any]],
) -> tuple[
    tuple[dict[str, Any], ...],
    dict[str, dict[str, Any]],
    set[str],
    str | None,
]:
    if not _is_seq(sources):
        return (), {}, set(), "Sources must be a sequence."
    if any(not isinstance(item, Mapping) for item in sources):
        return (), {}, set(), "Each source must be an object."

    prepared: list[dict[str, Any]] = []
    by_lookup: dict[str, dict[str, Any]] = {}
    dups: set[str] = set()
    canons: set[str] = set()
    dup_canon_error: str | None = None

    for src in sources:
        row = dict(src)
        short_id = _clean_text(row.get("short_id"))
        canon = _clean_text(row.get("source_id")) or _clean_text(row.get("id")) or short_id
        if canon:
            if canon in canons:
                if dup_canon_error is None:
                    dup_canon_error = f"{canon}: two sources share one source id."
            else:
                canons.add(canon)
            row["source_id"] = canon
        prepared.append(row)
        key = short_id or canon
        if key in by_lookup:
            dups.add(key)
        elif key:
            by_lookup[key] = row

    return tuple(prepared), by_lookup, dups, dup_canon_error


def _single_visual_text_chunks(visual: Mapping[str, Any]) -> list[str]:
    chunks: list[str] = []
    label = visual.get("label")
    if isinstance(label, str) and label.strip():
        chunks.append(label)
    raw_headers = visual.get("headers")
    if _is_seq(raw_headers):
        chunks.extend(cell for cell in raw_headers if isinstance(cell, str))
    raw_rows = visual.get("rows")
    if _is_seq(raw_rows):
        for row in raw_rows:
            if _is_seq(row):
                chunks.extend(cell for cell in row if isinstance(cell, str))
    for field in ("caption", "source_note"):
        val = visual.get(field)
        if isinstance(val, str) and val.strip():
            chunks.append(val)
    return chunks


def _visual_text_chunks(visuals: Sequence[Mapping[str, Any]]) -> list[str]:
    chunks: list[str] = []
    for visual in visuals:
        raw_visual: object = visual
        if not isinstance(raw_visual, Mapping):
            continue
        chunks.extend(_single_visual_text_chunks(visual))
    return chunks


def _partition_visuals_by_section(
    sections: Sequence[Mapping[str, Any]],
    visuals: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, list[Mapping[str, Any]]], list[Mapping[str, Any]]]:
    sec_index_by_id: dict[str, int] = {}
    for idx, sec in enumerate(sections):
        raw_sid = sec.get("section_id")
        if isinstance(raw_sid, str) and raw_sid.strip() and raw_sid.strip() not in sec_index_by_id:
            sec_index_by_id[raw_sid.strip()] = idx
    by_section: dict[int, list[Mapping[str, Any]]] = {}
    trailing: list[Mapping[str, Any]] = []
    for visual in visuals:
        raw_target = visual.get("section_id")
        if isinstance(raw_target, str) and raw_target.strip() in sec_index_by_id:
            by_section.setdefault(sec_index_by_id[raw_target.strip()], []).append(visual)
        else:
            trailing.append(visual)
    return by_section, trailing


def _sole_org_name_for_cluster(cluster: CitationCluster, plan: DocumentCitationPlan) -> str:
    if not cluster.items:
        return ""
    shared_name = ""
    for item in cluster.items:
        card = plan.cards.get(item.source_id)
        if card is None or len(card.authors) != 1 or not card.authors[0].is_organisation:
            return ""
        name = (card.authors[0].literal or card.authors[0].family).strip()
        if not name:
            return ""
        if not shared_name:
            shared_name = name
        elif name.casefold() != shared_name.casefold():
            return ""
    return shared_name


def _render_surface_text(
    text: str,
    scan: MarkerScan,
    *,
    plugin: StylePlugin,
    plan: DocumentCitationPlan,
    id_map: Mapping[str, str],
    span_occurrence_ids: Mapping[tuple[int, int], str],
    by_lookup: Mapping[str, dict[str, Any]],
    duplicate_keys: frozenset[str],
    exclude_citations: bool,
) -> str:
    if not scan.spans:
        return text
    out = text
    for span in reversed(scan.spans):
        if exclude_citations:
            replacement = " "
        else:
            if any(
                item.source_id in duplicate_keys or item.source_id not in by_lookup
                for item in span.items
            ):
                continue
            occ = span_occurrence_ids.get((id(span), span.start), "occ-wc")
            cluster = marker_span_to_cluster(
                span,
                occurrence_id=occ,
                position_index=0,
                id_map=id_map,
            )
            rendered = plugin.render_cluster(cluster, plan)
            full_org_name = _sole_org_name_for_cluster(cluster, plan)
            replacement = _strip_redundant_narrative_author(
                span, rendered.inline_text, text[: span.start], full_org_name=full_org_name
            )
        out = out[: span.start] + replacement + out[span.end :]
    return out


def _prepare_render_draft(
    sections: Sequence[Mapping[str, Any]],
    *,
    sources: Sequence[Mapping[str, Any]],
    visuals: Sequence[Mapping[str, Any]],
    exclude_citations: bool,
    referencing_style: str = "harvard_ctr",
) -> _PreparedRender:
    canon_style = normalize_essay_style(referencing_style)
    plugin = get_essay_style(canon_style)
    prepared_sources, by_lookup, dups, source_error = _index_render_sources(sources)
    render_error: str | None = source_error
    id_map: dict[str, str] = {
        key: _clean_text(src.get("source_id"))
        for key, src in by_lookup.items()
        if _clean_text(src.get("source_id"))
    }

    cited_ids: list[str] = []
    seen_cited: set[str] = set()

    def _collect_scan(scan: MarkerScan) -> None:
        nonlocal render_error
        if scan.broken and render_error is None:
            render_error = f"Unreadable citation marker: {scan.broken[0]}"
        for span in scan.spans:
            for item in span.items:
                if item.source_id in dups:
                    if render_error is None:
                        render_error = f"{item.source_id}: duplicate source id."
                    continue
                src = by_lookup.get(item.source_id)
                if src is None:
                    if render_error is None:
                        render_error = f"{item.source_id}: that source is not on the list."
                    continue
                if is_retracted_source(src):
                    if render_error is None:
                        render_error = (
                            f"{item.source_id}: that source has been retracted and cannot be cited."
                        )
                    continue
                canon = _clean_text(src.get("source_id"))
                if not canon:
                    if render_error is None:
                        render_error = f"{item.source_id}: missing source id."
                    continue
                if canon not in seen_cited:
                    seen_cited.add(canon)
                    cited_ids.append(canon)

    def _scan_item_counts(scan: MarkerScan) -> Counter[tuple[str, str, str | None, str | None]]:
        return Counter(
            (item.source_id, item.page, item.primary_author, item.primary_year)
            for span in scan.spans
            for item in span.items
        )

    def _collect_post_surface_scan(raw_scan: MarkerScan, post_scan: MarkerScan) -> None:
        nonlocal render_error
        _collect_scan(post_scan)
        raw_counts = _scan_item_counts(raw_scan)
        post_counts = _scan_item_counts(post_scan)
        if any(count > raw_counts.get(key, 0) for key, count in post_counts.items()):
            if render_error is None:
                render_error = "A citation marker appeared only after text sanitization."

    staged_sections: list[
        tuple[
            int,
            str,
            MarkerScan,
            list[tuple[str, Literal["body", "bullet", "heading", "empty"], int, MarkerScan]],
            str,
            list[MarkerScan],
        ]
    ] = []

    visuals_by_sec_idx, trailing_visuals = _partition_visuals_by_section(sections, visuals)

    def _scan_visual_chunks(vis_list: Sequence[Mapping[str, Any]]) -> list[MarkerScan]:
        scans: list[MarkerScan] = []
        for chunk in _visual_text_chunks(vis_list):
            raw_chunk_scan = parse_markers(chunk)
            _collect_scan(raw_chunk_scan)
            cleaned_chunk = prose_for_surface(chunk, "word")
            if cleaned_chunk != chunk:
                surf_chunk_scan = parse_markers(cleaned_chunk)
                _collect_post_surface_scan(raw_chunk_scan, surf_chunk_scan)
                scans.append(surf_chunk_scan)
            else:
                scans.append(raw_chunk_scan)
        return scans

    for sec_idx, sec in enumerate(sections):
        sec_id = _clean_text(sec.get("section_id"))
        heading = str(sec["heading"])
        heading_scan = parse_markers(heading)
        _collect_scan(heading_scan)
        if heading.strip():
            h_level, h_text = heading_parts(heading)
            heading_surface = prose_for_surface(h_text, "word")
            heading_surface_scan = (
                heading_scan if heading_surface == heading else parse_markers(heading_surface)
            )
            if heading_surface_scan is not heading_scan:
                _collect_post_surface_scan(heading_scan, heading_surface_scan)
        else:
            h_level = 1
            heading_surface = ""
            heading_surface_scan = MarkerScan("", (), ())

        para_specs: list[
            tuple[str, Literal["body", "bullet", "heading", "empty"], int, MarkerScan]
        ] = []
        for raw_para in sec["paragraphs"]:
            raw_scan = parse_markers(raw_para)
            _collect_scan(raw_scan)
            if not raw_para.strip():
                para_specs.append(("", "empty", 0, MarkerScan("", (), ())))
                continue
            cleaned_para = prose_for_surface(raw_para, "word")
            if not cleaned_para.strip():
                para_specs.append(("", "empty", 0, MarkerScan("", (), ())))
                continue
            if HASH_HEADING.match(cleaned_para.strip()):
                p_level, p_htext = heading_parts(cleaned_para)
                surf_scan = parse_markers(p_htext)
                _collect_post_surface_scan(raw_scan, surf_scan)
                para_specs.append((p_htext, "heading", p_level, surf_scan))
                continue
            bullet = _bullet_item_text(cleaned_para)
            if bullet is not None:
                surf_scan = parse_markers(bullet)
                _collect_post_surface_scan(raw_scan, surf_scan)
                para_specs.append((bullet, "bullet", 0, surf_scan))
                continue
            surf_scan = raw_scan if cleaned_para == raw_para else parse_markers(cleaned_para)
            if surf_scan is not raw_scan:
                _collect_post_surface_scan(raw_scan, surf_scan)
            para_specs.append((cleaned_para, "body", 0, surf_scan))

        sec_visual_scans = _scan_visual_chunks(visuals_by_sec_idx.get(sec_idx, ()))
        staged_sections.append(
            (h_level, heading_surface, heading_surface_scan, para_specs, sec_id, sec_visual_scans)
        )

    trailing_visual_scans = _scan_visual_chunks(trailing_visuals)

    # Pass 1: Build universal SourceCards and ordered CitationClusters for two-pass planning.
    cards: list[SourceCard] = []
    seen_card_ids: set[str] = set()
    for row in prepared_sources:
        sid = _clean_text(row.get("source_id"))
        if not sid or sid in seen_card_ids:
            continue
        seen_card_ids.add(sid)
        cards.append(source_mapping_to_card(row, source_id=sid))

    clusters: list[CitationCluster] = []
    span_occurrence_ids: dict[tuple[int, int], str] = {}
    occ_counter = 0

    def _register_scan_clusters(scan: MarkerScan) -> None:
        nonlocal occ_counter
        for span in scan.spans:
            if any(
                item.source_id in dups
                or item.source_id not in by_lookup
                or _clean_text(by_lookup[item.source_id].get("source_id")) not in seen_card_ids
                for item in span.items
            ):
                continue
            occ_id = f"occ-{occ_counter}"
            span_occurrence_ids[(id(span), span.start)] = occ_id
            clusters.append(
                marker_span_to_cluster(
                    span,
                    occurrence_id=occ_id,
                    position_index=occ_counter,
                    id_map=id_map,
                )
            )
            occ_counter += 1

    for _h_level, _h_surf, h_scan, para_specs, _sec_id, sec_vis_scans in staged_sections:
        _register_scan_clusters(h_scan)
        for _surf_text, kind, _p_level, surf_scan in para_specs:
            if kind != "empty":
                _register_scan_clusters(surf_scan)
        for v_scan in sec_vis_scans:
            _register_scan_clusters(v_scan)
    for v_scan in trailing_visual_scans:
        _register_scan_clusters(v_scan)

    plan = plugin.plan_document(cards, clusters)
    frozen_dups = frozenset(dups)

    evaluated_sections: list[_RenderSection] = []
    total_words = 0
    for (
        h_level,
        heading_surface,
        heading_surface_scan,
        para_specs,
        sec_id,
        _sec_vis,
    ) in staged_sections:
        evaluated_paras: list[_RenderParagraph] = []
        sec_words = 0
        for surface_text, kind, p_level, surf_scan in para_specs:
            if kind == "empty":
                evaluated_paras.append(
                    _RenderParagraph(
                        surface_text="",
                        kind="empty",
                        heading_level=0,
                        surface_scan=surf_scan,
                    )
                )
                continue
            rendered = _render_surface_text(
                surface_text,
                surf_scan,
                plugin=plugin,
                plan=plan,
                id_map=id_map,
                span_occurrence_ids=span_occurrence_ids,
                by_lookup=by_lookup,
                duplicate_keys=frozen_dups,
                exclude_citations=exclude_citations,
            )
            if kind != "heading":
                para_words = len(WORD.findall(rendered))
                sec_words += para_words
                total_words += para_words
            evaluated_paras.append(
                _RenderParagraph(
                    surface_text=surface_text,
                    kind=kind,
                    heading_level=p_level,
                    surface_scan=surf_scan,
                )
            )
        evaluated_sections.append(
            _RenderSection(
                heading_level=h_level,
                heading_surface=heading_surface,
                heading_surface_scan=heading_surface_scan,
                paragraphs=tuple(evaluated_paras),
                section_id=sec_id,
                word_count=sec_words,
            )
        )

    return _PreparedRender(
        sources=prepared_sources,
        sections=tuple(evaluated_sections),
        cited_ids=tuple(cited_ids),
        referencing_style=canon_style,
        plugin=plugin,
        plan=plan,
        id_map=id_map,
        span_occurrence_ids=span_occurrence_ids,
        word_count=total_words,
        by_lookup=by_lookup,
        duplicate_keys=frozen_dups,
        render_error=render_error,
    )


def _validate_table_grid_strict(
    raw_headers: object,
    raw_rows: object,
    *,
    strict: bool = True,
) -> tuple[list[str] | None, list[list[str]] | None]:
    clean_headers, clean_rows, error = validate_table_grid(
        raw_headers, raw_rows, allow_sequence=True
    )
    if error is not None:
        if strict:
            raise ValueError(error)
        return None, None
    return clean_headers, clean_rows


def _style_table_header_row(row: Any) -> None:
    """Mark a table header row to repeat across pages and give it light neutral shading."""
    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:tblHeader")) is None:
        tr_pr.append(OxmlElement("w:tblHeader"))
    for cell in row.cells:
        tc_pr = cell._tc.get_or_add_tcPr()
        if tc_pr.find(qn("w:shd")) is None:
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), "EDEDED")
            tc_pr.append(shd)


def _render_span_text(
    para: Any,
    text: str,
    prepared: _PreparedRender,
    size: int,
    *,
    bold: bool = False,
    scan: MarkerScan | None = None,
    strict_markers: bool = True,
) -> None:
    active_scan = scan if scan is not None else parse_markers(text)
    if active_scan.broken:
        if strict_markers:
            raise ValueError(f"Unreadable citation marker: {active_scan.broken[0]}")
        font(para.add_run(text), size, bold=bold)
        return

    def _quote(raw: str) -> str:
        return raw.replace("\\", "\\\\").replace('"', '\\"')

    cursor = 0
    for span in active_scan.spans:
        if span.start > cursor:
            font(para.add_run(text[cursor : span.start]), size, bold=bold)
        try:
            citation = prepared.render_span(span, preceding_text=text[: span.start])
        except ValueError:
            if strict_markers:
                raise
            font(para.add_run(text[span.start : span.end]), size, bold=bold)
            cursor = span.end
            continue
        items = citation.field_items
        parts = [f'CITATION "{_quote(items[0][0])}" \\p "{_quote(items[0][1])}"']
        parts.extend(f'\\m "{_quote(sid)}" \\p "{_quote(pg)}"' for sid, pg in items[1:])
        for kind, node in (
            ("begin", None),
            (None, " " + " ".join(parts) + " "),
            ("separate", None),
        ):
            el = OxmlElement("w:fldChar" if kind else "w:instrText")
            el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
            if node is not None:
                el.text = node
            para.add_run()._r.append(el)
        for run_spec in citation.inline_runs:
            if not run_spec.text:
                continue
            w_run = para.add_run(run_spec.text)
            font(w_run, size, bold=bold or run_spec.bold, italic=run_spec.italic)
            if run_spec.superscript:
                w_run.font.superscript = True
            if run_spec.small_caps:
                w_run.font.small_caps = True
        end_el = OxmlElement("w:fldChar")
        end_el.set(qn("w:fldCharType"), "end")
        para.add_run()._r.append(end_el)
        cursor = span.end
    if cursor < len(text):
        font(para.add_run(text[cursor:]), size, bold=bold)


def _render_visual_table(
    document: DocumentType,
    headers: Sequence[str] | None,
    rows: Sequence[Sequence[str]] | None,
    body_pt: int,
    *,
    prepared: _PreparedRender | None = None,
    strict_markers: bool = True,
) -> None:
    """Render a styled python-docx table with optional bold header row and cell citation support."""
    cols = len(headers) if headers else (len(rows[0]) if rows else 0)
    total_rows = (1 if headers else 0) + (len(rows) if rows else 0)
    if cols <= 0 or total_rows <= 0:
        return
    table = document.add_table(rows=total_rows, cols=cols)
    if "Table Grid" in document.styles:
        table.style = "Table Grid"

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
                _render_span_text(
                    para,
                    cleaned,
                    prepared,
                    body_pt,
                    bold=bold,
                    strict_markers=strict_markers,
                )
            else:
                font(para.add_run(cleaned), body_pt, bold=bold)

    row_offset = 0
    if headers:
        _style_table_header_row(table.rows[0])
        _fill_row(table.rows[0], headers, bold=True)
        row_offset = 1
    if rows:
        for idx, data_row in enumerate(rows):
            _fill_row(table.rows[row_offset + idx], data_row, bold=False)


def _validate_draft(
    draft: object,
    *,
    strict_visuals: bool = True,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(draft, Mapping):
        raise ValueError("The draft record is not readable.")
    title, raw_sec = draft.get("title"), draft.get("sections")
    if not isinstance(title, str) or not _is_seq(raw_sec):
        raise ValueError("The draft record is not readable.")
    sections: list[dict[str, Any]] = []
    for sec in raw_sec:
        if not isinstance(sec, Mapping) or not isinstance(sec.get("heading"), str):
            raise ValueError("The draft record is not readable.")
        paras = sec.get("paragraphs")
        if not _is_seq(paras) or any(not isinstance(p, str) for p in paras):
            raise ValueError("The draft record is not readable.")
        sec_entry: dict[str, Any] = {"heading": sec["heading"], "paragraphs": list(paras)}
        sec_id = _clean_text(sec.get("section_id"))
        if sec_id:
            sec_entry["section_id"] = sec_id
        sections.append(sec_entry)
    visuals: list[dict[str, Any]] = []
    for kind in ("figures", "tables"):
        raw = draft.get(kind)
        if raw is None:
            continue
        if not _is_seq(raw):
            raise ValueError(f"Draft {kind} must be a sequence.")
        visual_kind = "figure" if kind == "figures" else "table"
        for item in raw:
            if not isinstance(item, Mapping):
                raise ValueError(f"Draft {kind} entries must be objects.")
            label = _clean_text(item.get("label"))
            if not label or not isinstance(item.get("label"), str):
                raise ValueError(f"Draft {kind} entry is invalid.")
            entry: dict[str, Any] = {"kind": visual_kind, "label": label}
            for opt_key in (
                "section_id",
                "source_line",
                "x_label",
                "y_label",
                "caption",
                "source_note",
            ):
                val = item.get(opt_key)
                if isinstance(val, str) and val.strip():
                    entry[opt_key] = val.strip()
            raw_chart_type = item.get("chart_type")
            if isinstance(raw_chart_type, str) and raw_chart_type.strip():
                ct = raw_chart_type.strip()
                if ct not in ("bar", "column", "line"):
                    raise ValueError(f"Unsupported chart_type: {ct!r}")
                if visual_kind != "figure":
                    raise ValueError(f"chart_type {ct!r} is only valid on figures.")
                entry["chart_type"] = ct
            if item.get("headers") is not None or item.get("rows") is not None:
                headers, rows = _validate_table_grid_strict(
                    item.get("headers"), item.get("rows"), strict=strict_visuals
                )
                if headers is not None:
                    entry["headers"] = headers
                if rows is not None:
                    entry["rows"] = rows
            visuals.append(entry)
    return title.strip(), sections, visuals


def render_cover_lines(
    title: str,
    sections: Sequence[Mapping[str, Any]],
    req: Mapping[str, Any],
    counted: int,
) -> list[str]:
    """Cover lines from requirements: title, programme, module, and counted words (never a student name)."""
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
    candidates = [item for item in dict.fromkeys((resolved, programme, mod)) if item]
    tp = req.get("title_page")
    if isinstance(tp, Mapping) and tp.get("registration"):
        reg = _clean_text(req.get("registration_number")) or _clean_text(req.get("student_number"))
        if reg:
            candidates.append(f"Registration number: {reg}")
    if isinstance(tp, Mapping) and tp.get("name") == "required":
        candidates.append("Name:")
    if isinstance(tp, Mapping):
        raw_fields = req.get("title_page_fields")
        if isinstance(raw_fields, Mapping):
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
    candidates.append(f"Word count: {counted}")
    sec_dicts = [
        {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
        for s in sections
    ]
    return cover_without_opening(candidates, sec_dicts)


def _extract_reference_lines(raw: object) -> list[str]:
    if isinstance(raw, str) and raw.strip():
        return [line.strip() for line in raw.splitlines() if line.strip()]
    if _is_seq(raw):
        return [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return []


def _parse_markdown_italic_runs(line: str) -> tuple[TextRun, ...]:
    runs: list[TextRun] = []
    cursor = 0
    for match in _MD_ITALIC_SPAN.finditer(line):
        if match.start() > cursor:
            runs.append(TextRun(line[cursor : match.start()]))
        inner = match.group(1)
        if inner:
            runs.append(TextRun(inner, italic=True))
        cursor = match.end()
    if cursor < len(line):
        runs.append(TextRun(line[cursor:]))
    return tuple(runs) if runs else (TextRun(line),)


def _style_explicit_reference_lines(
    raw_lines: Sequence[str],
    prepared: _PreparedRender,
) -> list[tuple[TextRun, ...]]:
    """Style explicit or fallback reference lines through the active style plugin."""
    exact_by_text: dict[str, tuple[TextRun, ...]] = {}
    if prepared.sources:
        cards: list[SourceCard] = []
        seen_ids: set[str] = set()
        for idx, row in enumerate(prepared.sources, start=1):
            sid = _clean_text(row.get("source_id")) or f"S{idx}"
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            cards.append(source_mapping_to_card(row, source_id=sid))
        if cards:
            full_plan = prepared.plugin.plan_document(cards)
            for entry in prepared.plugin.render_bibliography(full_plan):
                key = strip_word_labels(entry.text).strip()
                if key:
                    exact_by_text[key] = entry.runs
        for entry in prepared.plugin.render_bibliography(prepared.plan):
            key = strip_word_labels(entry.text).strip()
            if key and key not in exact_by_text:
                exact_by_text[key] = entry.runs

    run_rows: list[tuple[TextRun, ...]] = []
    for raw_line in raw_lines:
        cleaned = strip_word_labels(raw_line).strip()
        if not cleaned:
            continue
        exact_hit = exact_by_text.get(cleaned)
        if exact_hit is not None:
            run_rows.append(exact_hit)
            continue
        if "*" in cleaned and _MD_ITALIC_SPAN.search(cleaned) is not None:
            run_rows.append(_parse_markdown_italic_runs(cleaned))
            continue
        run_rows.append(
            style_saved_reference_line(
                cleaned,
                prepared.sources,
                referencing_style=prepared.referencing_style,
                exact_lookup=exact_by_text,
            )
        )
    return run_rows


def _render_references_section(
    document: DocumentType,
    prepared: _PreparedRender,
    draft: Mapping[str, Any],
    requirements: Mapping[str, Any],
    *,
    head_pt: int,
    body_pt: int,
) -> None:
    """Emit References from explicit markdown, cited markers, or marker-less fallback references.

    Respects the Layout Boundary: explicit brief overrides in ``references_layout`` or
    ``page_layout`` always win over the style plugin's ``BibliographyLayout`` defaults.
    """
    explicit_markdown = _extract_reference_lines(
        draft.get("references_markdown")
    ) or _extract_reference_lines(requirements.get("references_markdown"))
    listed_ids = prepared.listed_reference_ids()
    run_rows: list[tuple[TextRun, ...]] = []
    if explicit_markdown:
        run_rows.extend(_style_explicit_reference_lines(explicit_markdown, prepared))
    elif listed_ids:
        run_rows.extend(prepared.render_bibliography_rows())
    elif not prepared.cited_ids:
        fallback_lines = _extract_reference_lines(requirements.get("fallback_references"))
        if fallback_lines:
            run_rows.extend(_style_explicit_reference_lines(fallback_lines, prepared))
    if not run_rows and requirements.get("include_empty_references_heading") is not True:
        return

    bib_layout = prepared.plugin.metadata.bibliography_layout
    raw_page_layout = requirements.get("page_layout")
    page_layout = raw_page_layout if isinstance(raw_page_layout, Mapping) else {}
    raw_ref_layout = requirements.get("references_layout")
    ref_layout = raw_ref_layout if isinstance(raw_ref_layout, Mapping) else {}

    if ref_layout.get("line_spacing") is not None:
        line_spacing = float(ref_layout["line_spacing"])
    elif page_layout.get("line_spacing") is not None:
        line_spacing = float(page_layout["line_spacing"])
    else:
        line_spacing = float(bib_layout.line_spacing)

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
    explicit_space_after = (
        float(ref_layout["space_after_pt"])
        if ref_layout.get("space_after_pt") is not None
        else (0.0 if bib_layout.space_after_pt == 0.0 else None)
    )

    ref_h = document.add_heading(prepared.plugin.metadata.default_heading or "References", level=1)
    ref_h.alignment = heading_align
    ref_h.paragraph_format.line_spacing = line_spacing
    if page_break_before:
        ref_h.paragraph_format.page_break_before = True
    for run in ref_h.runs:
        font(run, head_pt, bold=heading_bold)
    for runs in run_rows:
        para = hanging_paragraph(document)
        para.paragraph_format.line_spacing = line_spacing
        para.paragraph_format.left_indent = Inches(hanging_indent_in)
        para.paragraph_format.first_line_indent = Inches(-hanging_indent_in)
        if explicit_space_after is not None:
            para.paragraph_format.space_after = Pt(explicit_space_after)
        for run_spec in runs:
            piece = strip_word_labels(run_spec.text)
            if piece:
                w_run = para.add_run(piece)
                font(w_run, body_pt, bold=run_spec.bold, italic=run_spec.italic)
                if run_spec.superscript:
                    w_run.font.superscript = True
                if run_spec.small_caps:
                    w_run.font.small_caps = True


def count_rendered_word_breakdown(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any] | None = None,
) -> tuple[int, dict[str, int]]:
    """Compute rendered body word count and per-section breakdown for ``draft``."""
    req = requirements if isinstance(requirements, Mapping) else {}
    _title, sections, visuals = _validate_draft(draft, strict_visuals=False)
    excl = req.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = req.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False
    raw_style = req.get("referencing_style") or draft.get("referencing_style") or "harvard_ctr"
    prepared = _prepare_render_draft(
        sections,
        sources=sources,
        visuals=visuals,
        exclude_citations=excl is True,
        referencing_style=str(raw_style),
    )
    return prepared.word_count, {
        sec.section_id: sec.word_count for sec in prepared.sections if sec.section_id
    }


def count_rendered_words(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any] | None = None,
) -> int:
    """Compute the exact rendered body word count for ``draft`` under ``referencing_style``."""
    return count_rendered_word_breakdown(draft, sources, requirements)[0]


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
    title, sections, visuals = _validate_draft(draft)

    excl = requirements.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = requirements.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False

    raw_style = (
        requirements.get("referencing_style") or draft.get("referencing_style") or "harvard_ctr"
    )
    prepared = _prepare_render_draft(
        sections,
        sources=sources,
        visuals=visuals,
        exclude_citations=excl is True,
        referencing_style=str(raw_style),
    )
    if strict_body_markers:
        prepared = prepared.require_renderable()
    counted = prepared.word_count

    raw_layout = requirements.get("page_layout")
    layout = dict(raw_layout) if isinstance(raw_layout, Mapping) else {}
    body_pt, head_pt = int(layout.get("body_pt") or 12), int(layout.get("heading_pt") or 14)
    justify = layout.get("justify") is True

    explicit_cover = requirements.get("cover_lines")
    if _is_seq(explicit_cover):
        sec_dicts = [
            {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
            for s in sections
        ]
        cover = cover_without_opening([str(item) for item in explicit_cover], sec_dicts)
    else:
        cover = render_cover_lines(title, sections, requirements, counted)
    document = Document()
    style_document(document, page_layout=layout, different_first_page=bool(cover))
    if not (footer_check or footer_has_page)(document):
        raise EmptyFooter()

    explicit_title = requirements.get("document_title")
    if isinstance(explicit_title, str) and explicit_title.strip():
        doc_t = explicit_title
    else:
        first = next((p for s in sections for p in s["paragraphs"] if p.strip()), "")
        q_txt = _clean_text(requirements.get("question"))
        mod_fb = _clean_text(requirements.get("module_code")) or _clean_text(
            requirements.get("module")
        )
        doc_t = document_title(title, q_txt, mod_fb, opening=first, fallback=WORD_TITLE_SPARE)
    document.core_properties.title = doc_t
    for idx, line in enumerate(cover):
        paragraph(document, line, center=True, size=16 if idx == 0 else 14, bold=True)
    if cover:
        document.add_page_break()

    visuals_by_sec_idx, trailing_visuals = _partition_visuals_by_section(sections, visuals)
    chart_state = ChartEmbedState()

    def _render_one_visual(visual: Mapping[str, Any]) -> None:
        label_text = strip_control_and_bidi(prose_for_surface(str(visual["label"]), "word"))
        if label_text and label_text.strip():
            vpara = document.add_paragraph()
            vpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
            vpara.paragraph_format.line_spacing = 1.5
            _render_span_text(
                vpara,
                label_text,
                prepared,
                body_pt,
                bold=True,
                strict_markers=True,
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
            _render_visual_table(
                document,
                visual.get("headers"),
                visual.get("rows"),
                body_pt,
                prepared=prepared,
                strict_markers=True,
            )
        if visual.get("caption"):
            cap_text = strip_control_and_bidi(prose_for_surface(str(visual["caption"]), "word"))
            if cap_text and cap_text.strip():
                cpara = document.add_paragraph()
                cpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
                cpara.paragraph_format.line_spacing = 1.5
                _render_span_text(
                    cpara,
                    cap_text,
                    prepared,
                    body_pt,
                    strict_markers=True,
                )
        if visual.get("source_note"):
            sn_text = strip_control_and_bidi(prose_for_surface(str(visual["source_note"]), "word"))
            if sn_text and sn_text.strip():
                sn_para = document.add_paragraph()
                sn_para.alignment = WD_ALIGN_PARAGRAPH.LEFT
                sn_para.paragraph_format.line_spacing = 1.5
                _render_span_text(
                    sn_para,
                    sn_text,
                    prepared,
                    body_pt,
                    strict_markers=True,
                )
        elif visual.get("source_line"):
            paragraph(
                document,
                strip_control_and_bidi(str(visual["source_line"])),
                size=body_pt,
            )

    for sec_idx, sec in enumerate(prepared.sections):
        if sec.heading_surface.strip():
            hpara = document.add_heading("", level=sec.heading_level)
            hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
            _render_span_text(
                hpara,
                sec.heading_surface,
                prepared,
                head_pt,
                bold=True,
                scan=sec.heading_surface_scan,
                strict_markers=strict_body_markers,
            )
        for para_block in sec.paragraphs:
            if para_block.kind == "empty":
                continue
            if para_block.kind == "heading":
                hpara = document.add_heading("", level=para_block.heading_level)
                hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
                _render_span_text(
                    hpara,
                    para_block.surface_text,
                    prepared,
                    head_pt,
                    bold=True,
                    scan=para_block.surface_scan,
                    strict_markers=strict_body_markers,
                )
                continue
            if para_block.kind == "bullet":
                bpara = document.add_paragraph(style="List Bullet")
                bpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
                bpara.paragraph_format.line_spacing = 1.5
                _render_span_text(
                    bpara,
                    para_block.surface_text,
                    prepared,
                    body_pt,
                    scan=para_block.surface_scan,
                    strict_markers=strict_body_markers,
                )
                continue
            para = document.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.5
            _render_span_text(
                para,
                para_block.surface_text,
                prepared,
                body_pt,
                scan=para_block.surface_scan,
                strict_markers=strict_body_markers,
            )
        for visual in visuals_by_sec_idx.get(sec_idx, ()):
            _render_one_visual(visual)

    for visual in trailing_visuals:
        _render_one_visual(visual)

    _render_references_section(
        document,
        prepared,
        draft,
        requirements,
        head_pt=head_pt,
        body_pt=body_pt,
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


_INSTR_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')
_PAGE_PREFIX = re.compile(r"^(?:pp?\.?\s*)", re.IGNORECASE)
_PAGE_RANGE_SEP = re.compile(r"[-–—]")


@dataclass(frozen=True)
class MatchedField:
    marker: str
    source_ids: tuple[str, ...]
    pages: tuple[str, ...]
    visible: str
    paragraph_index: int


@dataclass(frozen=True)
class UnmatchedField:
    source_id: str
    page: str
    visible: str
    paragraph_index: int


@dataclass(frozen=True)
class PlainCitation:
    text: str
    paragraph_index: int


@dataclass(frozen=True)
class CitationFieldRead:
    paragraphs: tuple[str, ...]
    markers: tuple[str, ...]
    matched: tuple[MatchedField, ...]
    unmatched: tuple[UnmatchedField, ...]
    plain_citations: tuple[PlainCitation, ...]


def _open_docx(docx: bytes | bytearray | Path | str | DocumentType) -> DocumentType:
    if isinstance(docx, (bytes, bytearray, Path, str)):
        return open_docx_safe(docx)
    if hasattr(docx, "paragraphs"):
        return docx
    raise ValueError("Word document must be bytes, a path, or a Document.")


def _index_saved_sources(sources: object) -> dict[str, str]:
    if not _is_seq(sources):
        raise ValueError("Sources must be a sequence.")
    rows: list[tuple[str, str]] = []
    sid_counts: dict[str, int] = {}
    short_counts: dict[str, int] = {}
    for src in sources:
        if not isinstance(src, Mapping):
            raise ValueError("Each source must be an object.")
        short_id = _clean_text(src.get("short_id"))
        canon = _clean_text(src.get("source_id")) or _clean_text(src.get("id")) or short_id
        if canon:
            sid_counts[canon] = sid_counts.get(canon, 0) + 1
        if short_id:
            short_counts[short_id] = short_counts.get(short_id, 0) + 1
        rows.append((canon, short_id))
    labels: dict[str, str] = {}
    for canon, short_id in rows:
        if not canon or sid_counts.get(canon, 0) != 1:
            continue
        label = short_id if short_id and short_counts.get(short_id, 0) == 1 else canon
        labels[canon] = label
    return labels


_MAX_CITATION_PAGE_LEN = 64
_LOCATOR_ATOM = r"(?:\d{1,6}(?:\.\d{1,4}){0,3}|[ivxlcdmIVXLCDM]{1,10})"
_LOCATOR_UNIT = (
    rf"(?:(?:pp?\.?\s+)?{_LOCATOR_ATOM}(?:\s*+[-–—]\s*+{_LOCATOR_ATOM})?"
    rf"|{NON_PAGE_LOCATOR_PAT})"
)
_SAFE_CITATION_PAGE_RE = re.compile(
    rf"^{_LOCATOR_UNIT}(?:\s*,\s*{_LOCATOR_UNIT}){{0,8}}$",
    re.IGNORECASE,
)


def sanitize_citation_page(raw_page: str) -> str | None:
    """Validate and normalize a Word CITATION ``\\p`` locator, returning None if unsafe."""
    raw_page_val: object = raw_page
    if not isinstance(raw_page_val, str):
        return None
    if len(raw_page) > _MAX_CITATION_PAGE_LEN:
        return None
    if strip_control_and_bidi(raw_page) != raw_page:
        return None
    if any(ch in "\r\n\t\"'@[]" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_page):
        return None
    cleaned = " ".join(raw_page.strip().split())
    if not cleaned:
        return ""
    if _SAFE_CITATION_PAGE_RE.fullmatch(cleaned) is None:
        return None
    return cleaned


def _parse_citation_instruction(instr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[bool, str]] = []
    for match in _INSTR_TOKEN.finditer(instr):
        if match.group(1) is not None:
            tokens.append((True, re.sub(r"\\(.)", r"\1", match.group(1))))
        else:
            tokens.append((False, match.group(2)))
    if len(tokens) < 2 or tokens[0][0] or tokens[0][1].casefold() != "citation":
        return []
    if not tokens[1][0] and tokens[1][1].startswith("\\"):
        return []
    items: list[list[str]] = [[tokens[1][1], ""]]
    idx = 2
    while idx < len(tokens):
        is_quoted, tok = tokens[idx]
        if is_quoted or not tok.startswith("\\"):
            return []
        flag = tok.casefold()
        has_arg = idx + 1 < len(tokens) and (
            tokens[idx + 1][0] or not tokens[idx + 1][1].startswith("\\")
        )
        if flag == "\\p":
            if has_arg:
                safe_page = sanitize_citation_page(tokens[idx + 1][1])
                if safe_page is None:
                    return []
                items[-1][1] = safe_page
                idx += 2
            else:
                idx += 1
        elif flag == "\\m":
            if has_arg:
                items.append([tokens[idx + 1][1], ""])
                idx += 2
            else:
                idx += 1
        elif flag in {"\\l", "\\f", "\\s"} and has_arg:
            idx += 2
        else:
            idx += 1
    return [(sid.strip(), pg.strip()) for sid, pg in items if sid.strip()]


def _format_citation_marker(items: Sequence[tuple[str, str]], *, visible: str = "") -> str:
    parts: list[str] = []
    for label, raw_page in items:
        safe_page = sanitize_citation_page(raw_page)
        if safe_page is None:
            raise ValueError(f"Invalid citation page locator: {raw_page!r}")
        if not safe_page:
            parts.append(f"@{label}")
            continue
        if is_non_page_locator(safe_page):
            parts.append(f"@{label}, {safe_page}")
            continue
        page = _PAGE_PREFIX.sub("", safe_page).strip()
        if not page:
            parts.append(f"@{label}")
        elif _PAGE_RANGE_SEP.search(page):
            parts.append(f"@{label}, pp. {page}")
        else:
            parts.append(f"@{label}, p. {page}")
    if len(parts) == 1:
        vis_clean = visible.strip()
        if vis_clean.startswith("(") and vis_clean.endswith(")"):
            secondary = parse_secondary_citation_clause(vis_clean[1:-1], include_locator=True)
            if secondary is not None:
                primary_author, primary_year, primary_locator, _ = secondary
                prim_tail = f", {primary_locator}" if primary_locator else ""
                return f"[{primary_author}, {primary_year}{prim_tail}, cited in {parts[0]}]"
    return "[" + "; ".join(parts) + "]"


def _run_visible_text(run: Any) -> str:
    parts: list[str] = []
    for child in run:
        if child.tag == qn("w:t") and child.text:
            parts.append(child.text)
        elif child.tag == qn("w:noBreakHyphen"):
            parts.append("-")
        elif child.tag == qn("w:tab"):
            parts.append("\t")
        elif child.tag in {qn("w:br"), qn("w:cr")}:
            parts.append("\n")
    return "".join(parts)


def _iter_para_children(element: Any) -> list[Any]:
    nodes: list[Any] = []
    for child in element:
        if child.tag in {qn("w:r"), qn("w:fldSimple")}:
            nodes.append(child)
        elif child.tag in {
            qn("w:hyperlink"),
            qn("w:ins"),
            qn("w:moveTo"),
            qn("w:sdt"),
            qn("w:sdtContent"),
            qn("w:smartTag"),
        }:
            nodes.extend(_iter_para_children(child))
    return nodes


def paragraph_segments(para: Any) -> list[tuple[str, Any]]:
    """Split a python-docx paragraph into plain text and Word CITATION field segments."""
    segments: list[tuple[str, Any]] = []
    plain_parts: list[str] = []
    instr_parts: list[str] = []
    vis_parts: list[str] = []
    depth = 0
    in_result = False

    def flush_plain() -> None:
        if plain_parts:
            segments.append(("text", "".join(plain_parts)))
            plain_parts.clear()

    for node in _iter_para_children(para._p):
        if node.tag == qn("w:fldSimple"):
            visible = "".join(_run_visible_text(r) for r in node.findall(".//" + qn("w:r")))
            items = _parse_citation_instruction(node.get(qn("w:instr")) or "")
            if depth == 0 and items:
                flush_plain()
                segments.append(("field", (items, visible)))
            elif depth > 0 and in_result:
                vis_parts.append(visible)
            elif depth == 0:
                plain_parts.append(visible)
            continue

        for child in node:
            if child.tag == qn("w:fldChar"):
                kind = child.get(qn("w:fldCharType"))
                if kind == "begin":
                    if depth == 0:
                        flush_plain()
                        instr_parts.clear()
                        vis_parts.clear()
                        in_result = False
                    depth += 1
                elif kind == "separate" and depth == 1:
                    in_result = True
                elif kind == "end" and depth > 0:
                    depth -= 1
                    if depth == 0:
                        items = _parse_citation_instruction("".join(instr_parts))
                        visible = "".join(vis_parts)
                        if items:
                            segments.append(("field", (items, visible)))
                        else:
                            plain_parts.append(visible)
                        instr_parts.clear()
                        vis_parts.clear()
                        in_result = False
            elif child.tag == qn("w:instrText"):
                if depth == 1 and not in_result and child.text:
                    instr_parts.append(child.text)
            else:
                text = ""
                if child.tag == qn("w:t") and child.text:
                    text = child.text
                elif child.tag == qn("w:noBreakHyphen"):
                    text = "-"
                elif child.tag == qn("w:tab"):
                    text = "\t"
                elif child.tag in {qn("w:br"), qn("w:cr")}:
                    text = "\n"
                if not text:
                    continue
                if depth > 0:
                    if in_result:
                        vis_parts.append(text)
                else:
                    plain_parts.append(text)

    if depth > 0 and vis_parts:
        plain_parts.extend(vis_parts)
    flush_plain()
    return segments


def _find_plain_citations(chunk: str) -> list[str]:
    if not chunk or not chunk.strip():
        return []
    return list(parse_markers(chunk).author_year_hits())


def read_citation_fields(
    docx: bytes | bytearray | Path | str | DocumentType,
    sources: Sequence[Mapping[str, Any]],
) -> CitationFieldRead:
    """Read Word CITATION fields back into markers when ids match saved sources."""
    document = _open_docx(docx)
    labels = _index_saved_sources(sources)

    paragraphs: list[str] = []
    markers: list[str] = []
    matched: list[MatchedField] = []
    unmatched: list[UnmatchedField] = []
    plain_citations: list[PlainCitation] = []

    style_names = docx_style_names(document)
    for para_idx, para in enumerate(document.paragraphs):
        style_name = paragraph_style_name(para, style_names)
        if style_name.startswith("Heading") and is_reference_heading(paragraph_text(para)):
            break

        rebuilt: list[str] = []
        for kind, payload in paragraph_segments(para):
            if kind == "text":
                clean_payload = strip_control_and_bidi(str(payload))
                rebuilt.append(clean_payload)
                for cite_text in _find_plain_citations(clean_payload):
                    plain_citations.append(PlainCitation(cite_text, para_idx))
                continue

            items, visible = payload
            clean_visible = strip_control_and_bidi(str(visible))
            if all(sid in labels and sanitize_citation_page(pg) is not None for sid, pg in items):
                marker = _format_citation_marker(
                    [(labels[sid], pg) for sid, pg in items],
                    visible=clean_visible,
                )
                rebuilt.append(marker)
                markers.append(marker)
                matched.append(
                    MatchedField(
                        marker=marker,
                        source_ids=tuple(sid for sid, _pg in items),
                        pages=tuple(pg for _sid, pg in items),
                        visible=clean_visible,
                        paragraph_index=para_idx,
                    )
                )
            else:
                rebuilt.append(clean_visible)
                for sid, pg in items:
                    if sid not in labels:
                        unmatched.append(
                            UnmatchedField(
                                source_id=sid,
                                page=sanitize_citation_page(pg) or "",
                                visible=clean_visible,
                                paragraph_index=para_idx,
                            )
                        )
        paragraphs.append("".join(rebuilt))

    return CitationFieldRead(
        paragraphs=tuple(paragraphs),
        markers=tuple(markers),
        matched=tuple(matched),
        unmatched=tuple(unmatched),
        plain_citations=tuple(plain_citations),
    )
