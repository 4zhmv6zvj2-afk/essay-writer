"""Pure leaf bridge between ManuscriptIR gates, word-count rendering, visuals, and cover checks."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from essay_writer.brief.cover_spec import blocked_identity_keys_from_record
from essay_writer.domain.ir import (
    MAX_CHART_ROWS,
    MAX_CHART_SERIES,
    CoverSpec,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    SectionIR,
    VisualBlock,
    parse_chart_numeric_cell,
)
from essay_writer.domain.manuscript_codec import (
    collect_visual_anchors,
    manuscript_to_pack,
    strip_citation_markers,
)
from essay_writer.domain.stylometry_cleaning import contains_folded_email
from essay_writer.word.render import count_rendered_word_breakdown

WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*")
EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9])"
)
_COVER_KEY_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[\s_\-]+")
_IDENTITY_NAME_KEYS: Final[frozenset[str]] = frozenset(
    {
        "student name",
        "name",
        "full name",
        "author",
        "author name",
        "student",
        "writer",
        "writer name",
        "candidate name",
    }
)
_IDENTITY_NUMBER_KEYS: Final[frozenset[str]] = frozenset(
    {
        "student number",
        "student no",
        "student id",
        "registration number",
        "registration no",
        "candidate number",
        "matriculation number",
        "enrolment number",
        "enrollment number",
    }
)
_IDENTITY_EMAIL_KEYS: Final[frozenset[str]] = frozenset(
    {"email", "e mail", "student email", "email address"}
)
_VISUAL_REF_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(table|figure|fig\.?)\s+(\d+[A-Za-z]?)\b",
    re.IGNORECASE,
)
_VISUAL_LABEL_STRIP_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:table|figure|fig\.?)\s+\d+[A-Za-z]?\s*+[.:–—-]?\s*+",
    re.IGNORECASE,
)
_VISUAL_STOPWORDS: Final[frozenset[str]] = frozenset(
    (
        "about across after before between chart comparison data during figure from graph "
        "into over overview results summary table that their these this those under with"
    ).split()
)
_WORD_SOURCE_SCALAR_FIELDS: Final[tuple[str, ...]] = tuple(
    (
        "published_date journal container_title_short subtitle volume issue pages article_number "
        "publisher place institution edition genre report_number organisation_abbreviation url "
        "accessed source_type doi isbn issn pmid arxiv_id version archive original_date "
        "original_title short_title handle translated_title part_label jurisdiction legal_citation "
        "court archive_id conference_name conference_location conference_date locator title_casing"
    ).split()
)
_WORD_SOURCE_ALIASES: Final[dict[str, str]] = {
    "journal": "container",
    "report_number": "number",
    "source_type": "type",
}
_WORD_SOURCE_LIST_FIELDS: Final[tuple[str, ...]] = (
    "editors",
    "translators",
    "descriptors",
    "printed_pages",
)
_WORD_SOURCE_FLAG_FIELDS: Final[tuple[str, ...]] = ("is_dynamic_web", "retracted")


def pack_to_render_draft(
    manuscript: ManuscriptIR,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    pack = manuscript_to_pack(manuscript, referencing_style=referencing_style)
    sections_out: list[dict[str, Any]] = []
    for sec in pack["sections"]:
        body = str(sec.get("body") or "")
        paras = [block.strip() for block in body.split("\n\n") if block.strip()]
        sec_entry: dict[str, Any] = {
            "heading": str(sec.get("heading") or ""),
            "paragraphs": paras,
        }
        sec_id = str(sec.get("section_id") or "").strip()
        if sec_id:
            sec_entry["section_id"] = sec_id
        sections_out.append(sec_entry)

    draft: dict[str, Any] = {
        "title": str(pack.get("title") or manuscript.sequence_id),
        "sections": sections_out,
    }
    if pack.get("referencing_style"):
        draft["referencing_style"] = pack["referencing_style"]
    if pack.get("tables"):
        draft["tables"] = pack["tables"]
    if pack.get("figures"):
        draft["figures"] = pack["figures"]
    return draft


def evidence_to_word_sources(evidence: EvidenceCatalog | None) -> list[dict[str, Any]]:
    if evidence is None:
        return []
    rows: list[dict[str, Any]] = []
    for rec in evidence.records:
        author_text = "; ".join(rec.authors) if rec.authors else ""
        entry: dict[str, Any] = {
            "short_id": rec.source_id,
            "id": rec.source_id,
            "source_id": rec.source_id,
            "title": rec.title,
            "author": author_text,
            "authors": list(rec.authors),
            "year": rec.year,
        }
        for field in _WORD_SOURCE_SCALAR_FIELDS:
            val = getattr(rec, field)
            if val and not (field == "title_casing" and val == "raw"):
                entry[field] = val
                alias = _WORD_SOURCE_ALIASES.get(field)
                if alias:
                    entry[alias] = val
        for field in _WORD_SOURCE_LIST_FIELDS:
            val = getattr(rec, field)
            if val:
                entry[field] = list(val)
        for field in _WORD_SOURCE_FLAG_FIELDS:
            if getattr(rec, field):
                entry[field] = True
        if rec.other_contributors:
            entry["other_contributors"] = [
                {"name": name, "role": role} for name, role in rec.other_contributors
            ]
        rows.append(entry)
    return rows


def count_manuscript_word_breakdown(
    manuscript: ManuscriptIR,
    *,
    evidence: EvidenceCatalog | None = None,
    referencing_style: str = "harvard_ctr",
    exclude_in_text_citations: bool = False,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> tuple[int, dict[str, int]]:
    """Canonical rendered body word count and per-section breakdown for ManuscriptIR."""
    if not manuscript.sections:
        return 0, {}
    draft_record = pack_to_render_draft(manuscript, referencing_style=referencing_style)
    word_sources = evidence_to_word_sources(evidence)
    req: dict[str, Any] = {
        "referencing_style": referencing_style,
        "exclude_in_text_citations": exclude_in_text_citations,
    }
    if manual_citations:
        req["manual_citations"] = manual_citations
    return count_rendered_word_breakdown(draft_record, word_sources, req)


def count_manuscript_words(
    manuscript: ManuscriptIR,
    *,
    evidence: EvidenceCatalog | None = None,
    referencing_style: str = "harvard_ctr",
    exclude_in_text_citations: bool = False,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> int:
    """Canonical rendered body word counter for ManuscriptIR (excludes title and headings)."""
    return count_manuscript_word_breakdown(
        manuscript,
        evidence=evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_in_text_citations,
        manual_citations=manual_citations,
    )[0]


def validate_visual_grid(
    section: SectionIR,
    visual: VisualBlock,
    *,
    sec_prose: str | None = None,
    prose_stems_cache: list[frozenset[str] | None] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if visual.kind == "table":
        if not visual.headers and not visual.rows:
            findings.append(
                GateFinding(
                    code="contract-invalid-visual-grid",
                    severity="blocker",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=f"Table {visual.visual_id!r} has neither headers nor rows.",
                    excerpt=visual.label[:180],
                    remediation="Populate table headers and matching data rows, or remove the empty table.",
                )
            )
            return findings
        expected = len(visual.headers) if visual.headers else len(visual.rows[0])
        for idx, row in enumerate(visual.rows):
            if len(row) != expected:
                findings.append(
                    GateFinding(
                        code="contract-invalid-visual-grid",
                        severity="blocker",
                        gate_group="contract",
                        section_id=section.section_id,
                        message=(
                            f"Table {visual.visual_id!r} row {idx + 1} has {len(row)} columns, "
                            f"expected {expected}."
                        ),
                        excerpt=visual.label[:180],
                        remediation="Ensure every table row matches the header column count.",
                    )
                )
    elif visual.kind == "figure" and visual.chart_type:
        issues: list[str] = []
        if len(visual.headers) < 2:
            issues.append("at least 2 column headers (category + one or more numeric series)")
        elif len(visual.headers) - 1 > MAX_CHART_SERIES:
            issues.append(
                f"at most {MAX_CHART_SERIES} numeric series (got {len(visual.headers) - 1})"
            )
        if len(visual.rows) < 2:
            issues.append("at least 2 data rows")
        elif len(visual.rows) > MAX_CHART_ROWS:
            issues.append(f"at most {MAX_CHART_ROWS} data rows (got {len(visual.rows)})")
        bad_cells: list[str] = []
        for r_idx, row in enumerate(visual.rows, start=1):
            if len(row) < 2:
                bad_cells.append(f"row {r_idx} missing data value")
                continue
            for c_idx, cell in enumerate(row[1:], start=2):
                if parse_chart_numeric_cell(cell) is None:
                    bad_cells.append(f"row {r_idx} col {c_idx} ({cell!r})")
        if bad_cells:
            shown = ", ".join(bad_cells[:3])
            issues.append(f"finite numeric values in every series cell (invalid: {shown})")
        if not collect_visual_anchors(visual, include_axes=False):
            issues.append(
                "at least one @S# citation anchor in label, caption, source_note, or cells"
            )
        if issues:
            findings.append(
                GateFinding(
                    code="visual-chart-invalid-data",
                    severity="blocker",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=(
                        f"Chart {visual.visual_id!r} ({visual.chart_type}) requires "
                        + "; ".join(issues)
                        + "."
                    ),
                    excerpt=visual.label[:180],
                    remediation=(
                        "Provide 2 to 13 headers (1 category + up to 12 numeric series), "
                        "2 to 100 rows with finite numeric values, and at least one verified "
                        "@S# citation in the label, caption, source_note, or cells."
                    ),
                )
            )

    if visual.label.strip() and visual.caption.strip():
        cap_low = visual.caption.strip().casefold()
        norm_label = " ".join(visual.label.split()).strip(" .:").casefold()
        norm_cap = " ".join(visual.caption.split()).strip(" .:").casefold()
        mismatch_reason = ""
        if visual.kind == "figure" and cap_low.startswith("table "):
            mismatch_reason = "caption starts with 'Table ' on a figure"
        elif visual.kind == "table" and (
            cap_low.startswith("figure ") or cap_low.startswith("fig. ")
        ):
            mismatch_reason = "caption starts with 'Figure ' on a table"
        elif norm_cap == norm_label:
            mismatch_reason = "caption duplicates the visual label verbatim"
        if mismatch_reason:
            findings.append(
                GateFinding(
                    code="visual-figure-title-mismatch",
                    severity="advisory",
                    gate_group="contract",
                    section_id=section.section_id,
                    message=f"Visual {visual.visual_id!r} has a title/caption conflict ({mismatch_reason}).",
                    excerpt=f"{visual.label} | {visual.caption}"[:180],
                    remediation="Give the caption a concise explanatory note that matches the visual kind without repeating the label.",
                )
            )

    if sec_prose is None:
        sec_prose = " ".join(
            unit.text.strip() for para in section.paragraphs for unit in para if unit.text.strip()
        )
    prefix_match = _VISUAL_REF_PREFIX_RE.match(visual.label)
    referenced = False
    if prefix_match is not None and sec_prose:
        kind_word = prefix_match.group(1).casefold()
        num_token = re.escape(prefix_match.group(2))
        if kind_word.startswith("tab"):
            ref_re = re.compile(rf"\btable\s+{num_token}\b", re.IGNORECASE)
        else:
            ref_re = re.compile(rf"\b(?:figure|fig\.?)\s+{num_token}\b", re.IGNORECASE)
        if ref_re.search(sec_prose) is not None:
            referenced = True
    if not referenced:
        stripped_label = strip_citation_markers(_VISUAL_LABEL_STRIP_RE.sub("", visual.label))
        label_stems = {
            w.lower()[:5]
            for w in WORD_RE.findall(stripped_label)
            if len(w) >= 4 and w.lower() not in _VISUAL_STOPWORDS
        }
        if label_stems and sec_prose:
            if prose_stems_cache is not None and prose_stems_cache[0] is not None:
                prose_stems = prose_stems_cache[0]
            else:
                prose_stems = frozenset(
                    w.lower()[:5]
                    for w in WORD_RE.findall(strip_citation_markers(sec_prose))
                    if len(w) >= 4
                )
                if prose_stems_cache is not None:
                    prose_stems_cache[0] = prose_stems
            overlap = len(label_stems & prose_stems)
            needed = 1 if len(label_stems) <= 2 else 2
            if overlap >= needed:
                referenced = True
        elif not label_stems and prefix_match is None:
            referenced = True
    if not referenced:
        findings.append(
            GateFinding(
                code="visual-not-referenced-in-prose",
                severity="advisory",
                gate_group="contract",
                section_id=section.section_id,
                message=(
                    f"Visual {visual.label!r} in section {section.section_id} is not referenced "
                    "in that section's prose."
                ),
                excerpt=visual.label[:180],
                remediation="Reference the table or figure explicitly in the surrounding section prose and explain what it shows.",
            )
        )
    return findings


def normalize_cover_key(key: str) -> str:
    cleaned = key.strip().rstrip(":").strip()
    return _COVER_KEY_SEP_RE.sub(" ", cleaned).casefold()


def blocked_cover_field_keys(cover: CoverSpec) -> list[str]:
    """Return raw cover field keys that violate anonymous marking rules."""
    if not cover.anonymous_marking or not cover.field_values:
        return []
    record: dict[str, Any] = {
        "mapped": True,
        "title_page": {
            "name": "banned",
            "registration": cover.registration_required,
        },
    }
    blocked: list[str] = []
    for raw_key, raw_val in cover.field_values:
        if not raw_val.strip():
            continue
        norm = normalize_cover_key(raw_key)
        if norm in _IDENTITY_EMAIL_KEYS or contains_folded_email(raw_val, EMAIL_RE):
            blocked.append(raw_key)
            continue
        mapped_pack: dict[str, Any] = {}
        if norm in _IDENTITY_NAME_KEYS:
            mapped_pack["student_name"] = raw_val
        elif norm in _IDENTITY_NUMBER_KEYS:
            mapped_pack["registration_number"] = raw_val
        if mapped_pack and blocked_identity_keys_from_record(record, mapped_pack):
            blocked.append(raw_key)
    return blocked


_DOTTED_ANY_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\b(?:e\.\s+g|i\.\s+e)\.")
_DOTTED_PAIR: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?i)\be\.\s+g\."), "e.g."),
    (re.compile(r"(?i)\bi\.\s+e\."), "i.e."),
)
_FRAGMENT_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:[a-z]\.|e\.g\.|i\.e\.|etc\.|et\s+al\.|cf\.|vs\.)$"
)
_NON_LETTER_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z]+")


def inside_quote(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(left <= start and end <= right for left, right in spans)


def wrapped_in_quotes(body: str, start: int, end: int) -> bool:
    if start < 1 or end >= len(body):
        return False
    return body[start - 1] in '"“' and body[end] in '"”'


def rejoin_dotted(text: str) -> str:
    if ("e." not in text and "E." not in text and "i." not in text and "I." not in text) or (
        _DOTTED_ANY_RE.search(text) is None
    ):
        return text
    for pat, repl in _DOTTED_PAIR:
        text = pat.sub(repl, text)
    return text


def is_fragment_sentence(sentence: str) -> bool:
    text = sentence.strip()
    if _FRAGMENT_SENTENCE_RE.fullmatch(text):
        return True
    letters = _NON_LETTER_RE.sub("", text)
    return len(letters) <= 1


def short_mid_token(body: str, start: int, end: int) -> bool:
    if end - start > 4:
        return False
    if start > 0 and (body[start - 1].isalnum() or body[start - 1] == "."):
        return True
    return end < len(body) and body[end].isalnum()
