"""Unified draft evaluation, Harvard-backed word counting, and word-band verdict module.

A draft carries a title, sections, and paragraphs with strict 1-based `@S([1-9]\\d*)`
citation markers (`[@S3]`, `[@S3, p. 12]`, `[@S3, pp. 12-14]`, `[@S3; @S7]`, or `@S3`).

`prepare_draft` compiles `HarvardCatalog` once across sections and visuals, pre-scans
paragraphs into `EvaluatedSection`/`EvaluatedParagraph` blocks, and computes the exact
rendered body word count used by pack validation, mechanical gates 7–9, first-draft
checks, and `render_word`.

`evaluate_word_band` and `band_edges` own word-band evaluation and opened-Word baseline
waiver logic against the mark scheme and brief directly via `assignment_requirements`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeGuard

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.citations.cite_open import page_printed_for_id, source_by_short_id
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.citations.textutil import count_words
from essay_writer.citations.writer_markers import (
    MarkerScan,
    MarkerSpan,
    has_markers,
    parse_markers,
)
from essay_writer.student_voice import prose_for_surface
from essay_writer.word.docx_primitives import HASH_HEADING, heading_parts

_WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_HEADING_LINE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_BULLET_LINE = re.compile(r"^[ \t]*[-*•][ \t]+(\S.*)$")
_RULE_ONLY = re.compile(r"^[-*•\s]+$")

_FROZEN_SAVED_FIELDS = frozenset(
    {
        "id",
        "source_id",
        "short_id",
        "locator",
        "author",
        "authors",
        "year",
        "title",
        "container",
        "journal",
        "volume",
        "issue",
        "pages",
        "article_number",
        "publisher",
        "place",
        "edition",
        "doi",
        "url",
        "accessed",
        "in_text",
        "reference",
        "field_sources",
        "printed_pages",
        "conflict",
        "gap",
        "note",
        "usable",
        "withheld",
        "retracted",
        "retraction_doi",
    }
)


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_seq(value: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _clean_source_text(value: object) -> str:
    return (
        str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    )


def _key(value: str) -> str:
    return " ".join(value.split()).casefold()


def bullet_item_text(text: str) -> str | None:
    """Return stripped bullet text for a `- `, `* `, or `• ` paragraph, or None for ordinary prose."""
    match = _BULLET_LINE.match(text)
    if match is None:
        return None
    item = match.group(1)
    if _RULE_ONLY.fullmatch(item):
        return None
    return item


def paragraph_snippet(paragraph: str, limit: int = 72) -> str:
    """Short opening snippet of one paragraph for refusal messages."""
    collapsed = re.sub(r"\s+", " ", paragraph).strip()
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit].rsplit(" ", 1)[0].strip()
    if len(cut) < limit // 2:
        cut = collapsed[:limit].strip()
    return cut + "..."


def paragraph_label(heading: str, number: int, paragraph: str) -> str:
    """Human-readable paragraph locator with heading, number, and opening text."""
    snippet = paragraph_snippet(paragraph)
    if heading:
        return f'section {heading}, paragraph {number} ("{snippet}")'
    return f'paragraph {number} ("{snippet}")'


def band_edges(
    rules: Mapping[str, Any] | None,
    *,
    default_tolerance: float | None = None,
) -> tuple[int | None, int | None]:
    """Low and high edges for a word-band mapping. A missing pair returns `(None, None)`."""
    if not isinstance(rules, Mapping):
        return None, None
    low, high = rules.get("min"), rules.get("max")
    if _is_int(low) and _is_int(high):
        return low, high
    limit = rules.get("limit")
    tol = rules.get("tolerance")
    if not isinstance(tol, (int, float)) or isinstance(tol, bool):
        tol = default_tolerance
    if _is_int(limit) and isinstance(tol, (int, float)) and not isinstance(tol, bool) and limit > 0:
        span = float(tol)
        return round(limit * (1 - span)), round(limit * (1 + span))
    return None, None


def _document_band(essay_id: str) -> dict[str, Any]:
    if not essay_id:
        return {}
    from essay_writer.brief.assignment_gate import assignment_requirements

    band = assignment_requirements(essay_id).get("word_band")
    return dict(band) if isinstance(band, Mapping) else {}


def _baseline_path(essay_id: str) -> Path | None:
    from essay_writer.workspace.user_place import finished_word_copies

    try:
        copies = finished_word_copies(essay_id)
    except (OSError, ValueError):
        return None
    student = next((item for item in copies if item.get("role") == "student"), None)
    chosen = student or (copies[0] if copies else None)
    if not isinstance(chosen, dict):
        return None
    path = chosen.get("path")
    if not isinstance(path, Path) or not path.is_file():
        return None
    return path


def _known_headings(
    essay_id: str,
    sections: Sequence[Mapping[str, Any]] | None,
) -> set[str]:
    names: set[str] = set()
    for section in sections or ():
        if isinstance(section, Mapping):
            heading = section.get("heading") or section.get("name")
            if isinstance(heading, str) and heading.strip():
                names.add(_key(heading))
    try:
        from essay_writer.brief.assignment_gate import section_plan_for

        plan = section_plan_for(essay_id)
    except (OSError, ValueError):
        return names
    if isinstance(plan, dict):
        for row in plan.get("sections") or ():
            if isinstance(row, dict) and isinstance(row.get("name"), str):
                names.add(_key(row["name"]))
    return names


def _read_opened(
    essay_id: str,
    sections: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    """Student Word file on disk. None when that file is not opened."""
    path = _baseline_path(essay_id)
    if path is None:
        return None
    from essay_writer.word.docx_primitives import (
        DOCX_OPEN_ERRORS,
        extract_docx_body,
        open_docx_safe,
    )

    try:
        document = open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return None
    known = _known_headings(essay_id, sections)
    extracted = extract_docx_body(document, known_headings=known)
    return {
        "text": extracted.text,
        "text_no_citations": extracted.text_no_citations,
        "sections": list(extracted.sections),
    }


def _draft_section_counts(
    sections: Sequence[Mapping[str, Any]] | None,
    *,
    exclude_citations: bool,
) -> dict[str, int]:
    found: dict[str, int] = {}
    for section in sections or ():
        if not isinstance(section, Mapping):
            continue
        heading = section.get("heading") or section.get("name")
        if not isinstance(heading, str) or not heading.strip():
            continue
        counted = section.get("counted")
        if _is_int(counted):
            found[_key(heading)] = counted
            continue
        body = section.get("body")
        if isinstance(body, str):
            found[_key(heading)] = count_words(body, exclude_citations=exclude_citations)
    return found


def _baseline_section_counts(
    parsed: Sequence[Mapping[str, str]],
    *,
    exclude_citations: bool,
) -> dict[str, int]:
    found: dict[str, int] = {}
    for section in parsed:
        key = _key(section.get("heading") or "")
        if not key:
            continue
        body = (
            section.get("body_no_citations")
            if exclude_citations and isinstance(section.get("body_no_citations"), str)
            else section.get("body")
        ) or ""
        found[key] = found.get(key, 0) + count_words(
            body,
            exclude_citations=exclude_citations,
        )
    return found


def _waived_invented_sections(
    essay_id: str,
    sections: Sequence[Mapping[str, Any]] | None,
    baseline_sections: Sequence[Mapping[str, str]] | None,
    *,
    exclude_citations: bool,
) -> list[str]:
    """Invented per-section caps the opened Word section already exceeds."""
    if not essay_id or not baseline_sections:
        return []
    from essay_writer.brief.assignment_gate import section_plan_for

    plan = section_plan_for(essay_id)
    if not isinstance(plan, dict):
        return []
    draft = _draft_section_counts(sections, exclude_citations=exclude_citations)
    baseline = _baseline_section_counts(baseline_sections, exclude_citations=exclude_citations)
    waived: list[str] = []
    for row in plan.get("sections") or ():
        if not isinstance(row, dict) or row.get("from_brief") is not False:
            continue
        high = row.get("max")
        name = row.get("name")
        if not _is_int(high) or not isinstance(name, str) or not name.strip():
            continue
        key = _key(name)
        draft_count = draft.get(key)
        base_count = baseline.get(key)
        if draft_count is None or base_count is None:
            continue
        if draft_count > high and base_count > high:
            waived.append(name.strip())
    return waived


@dataclass(frozen=True)
class WordBandVerdict:
    counted: int
    low: int | None
    high: int | None
    inside: bool | None
    passed: bool
    acknowledged: bool
    waived: bool
    baseline: bool
    invented: bool
    document_still_fails: bool
    baseline_words: int | None
    waived_sections: tuple[str, ...]
    reason: str
    validate_reason: str
    document_reason: str


def evaluate_word_band(
    rules: Mapping[str, Any] | None,
    *,
    counted: int | None = None,
    essay_id: str = "",
    text: str = "",
    sections: Sequence[Mapping[str, Any]] | None = None,
    acknowledged: bool = False,
    exclude_citations: bool | None = None,
    default_tolerance: float | None = None,
) -> WordBandVerdict:
    """Evaluate a draft word count against a word band and any opened-Word baseline."""
    rule_map = dict(rules) if isinstance(rules, Mapping) else {}
    exclude = (
        bool(rule_map.get("exclude_in_text_citations"))
        if exclude_citations is None
        else bool(exclude_citations)
    )
    low, high = band_edges(rule_map, default_tolerance=default_tolerance)
    draft_words = (
        counted if _is_int(counted) else count_words(text or "", exclude_citations=exclude)
    )
    inside: bool | None = (
        (low <= draft_words <= high) if (low is not None and high is not None) else None
    )

    doc_low, doc_high = band_edges(_document_band(essay_id), default_tolerance=default_tolerance)
    invented_high: int | None = None
    if high is not None and (doc_high is None or high < doc_high):
        invented_high = high

    need_opened = bool(essay_id) and (
        sections is not None
        or (
            not acknowledged
            and high is not None
            and draft_words > high
            and invented_high is not None
        )
    )
    opened = _read_opened(essay_id, sections) if need_opened else None
    baseline_words: int | None = None
    if opened is not None:
        base_text = (
            opened["text_no_citations"]
            if exclude and isinstance(opened.get("text_no_citations"), str)
            else opened["text"]
        )
        baseline_words = count_words(base_text, exclude_citations=exclude)

    waive_word = False
    if invented_high is not None and baseline_words is not None and not acknowledged:
        waive_word = draft_words > invented_high and baseline_words > invented_high

    document_still_fails = False
    document_reason = ""
    if waive_word and doc_low is not None and doc_high is not None:
        if draft_words < doc_low or draft_words > doc_high:
            document_still_fails = True
            document_reason = (
                f"The body is outside the word band ({draft_words} counted, {doc_low}–{doc_high})."
            )

    waived = bool(waive_word and not document_still_fails)
    waived_sections = tuple(
        _waived_invented_sections(
            essay_id,
            sections,
            None if opened is None else opened["sections"],
            exclude_citations=exclude,
        )
    )

    if low is None or high is None:
        passed = True
        reason = "No word band is set on this draft."
        validate_reason = ""
    elif acknowledged:
        passed = True
        reason = "A person acknowledged the word count."
        validate_reason = (
            ""
            if inside
            else "Word count sits outside the declared band. A person acknowledged that."
        )
    elif inside:
        passed = True
        reason = f"The body is inside the word band ({low}–{high})."
        validate_reason = ""
    elif waived:
        passed = True
        reason = "The opened Word file already exceeds this invented band."
        validate_reason = reason
    elif waive_word and document_still_fails:
        passed = False
        reason = document_reason
        validate_reason = (
            f"This draft is {draft_words} words. The brief allows {low}–{high}. "
            "Shorten it, or tell me you accept this length."
        )
    else:
        passed = False
        reason = f"The body is outside the word band ({draft_words} counted, {low}–{high})."
        validate_reason = (
            f"This draft is {draft_words} words. The brief allows {low}–{high}. "
            "Shorten it, or tell me you accept this length."
        )

    return WordBandVerdict(
        counted=draft_words,
        low=low,
        high=high,
        inside=inside,
        passed=passed,
        acknowledged=acknowledged,
        waived=waived,
        baseline=opened is not None,
        invented=invented_high is not None,
        document_still_fails=document_still_fails,
        baseline_words=baseline_words,
        waived_sections=waived_sections,
        reason=reason,
        validate_reason=validate_reason,
        document_reason=document_reason,
    )


def record_from_pack(
    pack: Mapping[str, Any] | None = None, body: str | None = None
) -> dict[str, Any]:
    """Build a draft record from a pack or raw body text."""
    title = ""
    if isinstance(pack, Mapping):
        raw_title = pack.get("title")
        if isinstance(raw_title, str):
            title = raw_title.strip()
    if isinstance(body, str) and body.strip():
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        sections: list[dict[str, Any]] = []
        heading = ""
        paragraphs: list[str] = []
        started = False
        for line in lines:
            match = _HEADING_LINE.fullmatch(line)
            if match is not None:
                if started:
                    sections.append({"heading": heading, "paragraphs": paragraphs})
                heading = match.group(1).strip()
                paragraphs = []
                started = True
                continue
            paragraphs.append(line)
            started = True
        if started:
            sections.append({"heading": heading, "paragraphs": paragraphs})
        return {"title": title, "sections": sections}
    if not isinstance(pack, Mapping):
        return {"title": "", "sections": []}
    raw_sections = pack.get("sections")
    if not isinstance(raw_sections, list):
        return {"title": title, "sections": []}
    built: list[dict[str, Any]] = []
    for section in raw_sections:
        if not isinstance(section, Mapping):
            continue
        raw_heading = section.get("heading")
        sec_heading = raw_heading.strip() if isinstance(raw_heading, str) else ""
        raw_body = section.get("body")
        raw_paragraphs = section.get("paragraphs")
        if isinstance(raw_body, str) and raw_body.strip():
            sec_paragraphs = [line.strip() for line in raw_body.splitlines() if line.strip()]
        elif isinstance(raw_paragraphs, list):
            sec_paragraphs = [
                item.strip() for item in raw_paragraphs if isinstance(item, str) and item.strip()
            ]
        else:
            sec_paragraphs = []
        built.append({"heading": sec_heading, "paragraphs": sec_paragraphs})
    return {"title": title, "sections": built}


def _source_matches_entry(entry: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    from essay_writer.research.sources import same_source

    src_short = str(source.get("short_id") or "").strip()
    ent_short = str(entry.get("short_id") or "").strip()
    if src_short and ent_short and src_short != ent_short:
        return False
    src_id = str(source.get("source_id") or source.get("id") or "").strip()
    ent_id = str(entry.get("source_id") or entry.get("id") or "").strip()
    if src_id and ent_id and src_id != ent_id:
        return False
    src_loc = str(source.get("locator") or "").strip().replace("\\", "/").casefold()
    ent_loc = str(entry.get("locator") or "").strip().replace("\\", "/").casefold()
    if src_loc and ent_loc and src_loc != ent_loc:
        return False
    if src_short and ent_short and src_short == ent_short:
        return True
    if src_id and ent_id and src_id == ent_id:
        return True
    if src_loc and ent_loc and src_loc == ent_loc:
        return True
    return same_source(dict(entry), dict(source))


@dataclass
class WordHydration:
    """Per-request hydrated source/citation/text bundle threaded across word pipeline calls."""

    essay_id: str = ""
    written: bool | None = None
    saved_entries: list[dict[str, Any]] | None = None
    opened_citations: dict[tuple[str, str, str, str, str], dict[str, Any]] = field(
        default_factory=dict
    )
    source_texts: dict[str, str] = field(default_factory=dict)


_ACTIVE_HYDRATION: ContextVar[WordHydration | None] = ContextVar("_ACTIVE_HYDRATION", default=None)


def current_word_hydration(essay_id: str = "") -> WordHydration | None:
    """Return the active per-request WordHydration matching essay_id, if any."""
    active = _ACTIVE_HYDRATION.get()
    if active is None:
        return None
    if essay_id and active.essay_id and active.essay_id != essay_id:
        return None
    return active


@contextmanager
def word_hydration(
    essay_id: str = "",
    *,
    written: bool | None = None,
    hydration: WordHydration | None = None,
) -> Iterator[WordHydration]:
    """Scope a per-request WordHydration cache across nested word pipeline calls."""
    existing = current_word_hydration(essay_id)
    if hydration is None and existing is not None:
        if written is not None and existing.written is None:
            existing.written = written
        yield existing
        return
    bundle = (
        hydration if hydration is not None else WordHydration(essay_id=essay_id, written=written)
    )
    if essay_id and not bundle.essay_id:
        bundle.essay_id = essay_id
    if written is not None and bundle.written is None:
        bundle.written = written
    token = _ACTIVE_HYDRATION.set(bundle)
    try:
        yield bundle
    finally:
        _ACTIVE_HYDRATION.reset(token)


def _opened_citation_key(source: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    locator = str(source.get("locator") or "").strip().replace("\\", "/").casefold()
    author = _clean_source_text(source.get("author"))
    year = _clean_source_text(source.get("year"))
    pages = _clean_source_text(source.get("pages"))
    provenance = source.get("field_sources")
    prov_key = (
        ",".join(sorted(str(k) for k, v in provenance.items() if v == "lookup"))
        if isinstance(provenance, Mapping)
        else ""
    )
    return (locator, author, year, pages, prov_key)


def apply_opened_citation_cached(
    source: Mapping[str, Any],
    essay_id: str | None = None,
    *,
    hydration: WordHydration | None = None,
) -> dict[str, Any]:
    """Run apply_opened_citation once per distinct source locator/fields within a hydration bundle."""
    from essay_writer.citations.cite_open import apply_opened_citation

    active = hydration if hydration is not None else current_word_hydration(essay_id or "")
    if active is None:
        return dict(apply_opened_citation(dict(source), essay_id))
    key = _opened_citation_key(source)
    if key[0]:
        cached = active.opened_citations.get(key)
        if cached is not None:
            merged = dict(source)
            merged.update(cached)
            return merged
    opened = dict(apply_opened_citation(dict(source), essay_id))
    if key[0]:
        active.opened_citations[key] = dict(opened)
    return opened


def _sync_opened_pages(
    entry: dict[str, Any],
    essay_id: str,
    *,
    hydration: WordHydration | None = None,
) -> dict[str, Any]:
    """Sync opened-PDF page/article-number normalisation onto a saved source entry."""
    locator = entry.get("locator")
    if not isinstance(locator, str) or not locator.strip().lower().endswith(".pdf"):
        return entry
    opened = apply_opened_citation_cached(entry, essay_id, hydration=hydration)
    out = dict(entry)
    if opened.get("pages"):
        out["pages"] = opened["pages"]
    else:
        out.pop("pages", None)
    if opened.get("article_number"):
        out["article_number"] = opened["article_number"]
    return out


def resolve_saved_sources(
    essay_id: str,
    pack_sources: Sequence[Mapping[str, Any]] | None = None,
    *,
    preloaded_entries: Sequence[Mapping[str, Any]] | None = None,
    hydration: WordHydration | None = None,
) -> list[dict[str, Any]]:
    """Saved source entries for `essay_id`, filtered and enriched by `pack_sources` if given."""
    if pack_sources is not None and len(pack_sources) == 0:
        return []
    active = hydration if hydration is not None else current_word_hydration(essay_id)
    entries: list[dict[str, Any]] | None = None
    if preloaded_entries is not None:
        entries = [dict(entry) for entry in preloaded_entries if isinstance(entry, Mapping)]
    elif active is not None and active.saved_entries is not None:
        entries = [dict(entry) for entry in active.saved_entries]
    elif essay_id:
        from essay_writer.research.saved_sources import list_written, load_citation_list

        is_written = (
            active.written
            if active is not None and active.written is not None
            else list_written(essay_id)
        )
        if active is not None:
            active.written = is_written
        if is_written:
            entries = [
                _sync_opened_pages(dict(entry), essay_id, hydration=active)
                for entry in (load_citation_list(essay_id).get("entries") or ())
                if isinstance(entry, Mapping)
            ]
            if active is not None:
                active.saved_entries = [dict(item) for item in entries]
    if entries is not None:
        if pack_sources is None:
            return entries
        matched: list[dict[str, Any]] = []
        for source in pack_sources:
            if not isinstance(source, Mapping):
                continue
            found = next(
                (entry for entry in entries if _source_matches_entry(entry, source)),
                None,
            )
            if found is None:
                continue
            merged = dict(found)
            for key, value in source.items():
                if key in _FROZEN_SAVED_FIELDS:
                    continue
                if value not in (None, ""):
                    merged[key] = value
            if not merged.get("id") and found.get("source_id"):
                merged["id"] = found["source_id"]
            if not merged.get("short_id") and found.get("short_id"):
                merged["short_id"] = found["short_id"]
            matched.append(merged)
        return matched
    return [dict(source) for source in (pack_sources or ()) if isinstance(source, Mapping)]


def _parse_input_record(
    pack: object,
    body: str | None,
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Validate and normalise `(pack, body)` into `(readable, title, raw_sections)`."""
    if isinstance(body, str) and body.strip():
        rec = record_from_pack(pack if isinstance(pack, Mapping) else None, body)
        return True, rec["title"], rec["sections"]
    if pack is None:
        return True, "", []
    if not isinstance(pack, Mapping):
        return False, "", []
    raw_title = pack.get("title")
    if raw_title is not None and not isinstance(raw_title, str):
        return False, "", []
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    raw_sections = pack.get("sections")
    if raw_sections is None:
        return True, title, []
    if not _is_seq(raw_sections):
        return False, "", []
    built: list[dict[str, Any]] = []
    for section in raw_sections:
        if not isinstance(section, Mapping):
            return False, "", []
        raw_heading = section.get("heading")
        if raw_heading is not None and not isinstance(raw_heading, str):
            return False, "", []
        sec_heading = raw_heading.strip() if isinstance(raw_heading, str) else ""
        raw_body = section.get("body")
        raw_paragraphs = section.get("paragraphs")
        if raw_body is not None and not isinstance(raw_body, str):
            return False, "", []
        if raw_paragraphs is not None:
            if not _is_seq(raw_paragraphs) or any(not isinstance(p, str) for p in raw_paragraphs):
                return False, "", []
        if isinstance(raw_body, str) and raw_body.strip():
            sec_paragraphs = [line.strip() for line in raw_body.splitlines() if line.strip()]
        elif raw_paragraphs is not None:
            sec_paragraphs = [item.strip() for item in raw_paragraphs if item.strip()]
        else:
            sec_paragraphs = []
        built.append({"heading": sec_heading, "paragraphs": sec_paragraphs})
    return True, title, built


def _resolve_prepare_sources(
    pack: object,
    essay_id: str,
    sources: Sequence[Mapping[str, Any]] | None,
    *,
    sources_hydrated: bool = False,
    hydration: WordHydration | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    active = hydration if hydration is not None else current_word_hydration(essay_id)
    if sources is not None:
        if not _is_seq(sources):
            return [], "Sources must be a sequence."
        if any(not isinstance(item, Mapping) for item in sources):
            return (
                [dict(item) for item in sources if isinstance(item, Mapping)],
                "Each source must be an object.",
            )
        if sources_hydrated or not essay_id:
            return [dict(item) for item in sources], None
        return resolve_saved_sources(essay_id, sources, hydration=active), None

    if essay_id:
        from essay_writer.research.saved_sources import list_written

        is_written = (
            active.written
            if active is not None and active.written is not None
            else list_written(essay_id)
        )
        if active is not None:
            active.written = is_written
        if is_written:
            return resolve_saved_sources(essay_id, None, hydration=active), None
        if isinstance(pack, Mapping) and _is_seq(pack.get("sources")):
            return resolve_saved_sources(essay_id, pack.get("sources"), hydration=active), None
        return [], None

    if isinstance(pack, Mapping) and _is_seq(pack.get("sources")):
        return [dict(item) for item in pack["sources"] if isinstance(item, Mapping)], None
    return [], None


def _index_sources(
    resolved: Sequence[Mapping[str, Any]],
) -> tuple[
    tuple[dict[str, Any], ...],
    dict[str, dict[str, Any]],
    set[str],
    dict[str, int],
    dict[str, dict[str, Any]],
    str | None,
]:
    prepared: list[dict[str, Any]] = []
    by_lookup: dict[str, dict[str, Any]] = {}
    dups: set[str] = set()
    short_counts: dict[str, int] = {}
    canons: set[str] = set()
    dup_canon_error: str | None = None

    for src in resolved:
        row = dict(src)
        short_id = _clean_source_text(row.get("short_id"))
        canon = (
            _clean_source_text(row.get("source_id"))
            or _clean_source_text(row.get("id"))
            or short_id
        )
        if canon:
            if canon in canons:
                if dup_canon_error is None:
                    dup_canon_error = f"{canon}: two sources share one source id."
            else:
                canons.add(canon)
            row["source_id"] = canon
        prepared.append(row)
        if short_id:
            short_counts[short_id] = short_counts.get(short_id, 0) + 1
        key = short_id or canon
        if key in by_lookup:
            dups.add(key)
        elif key:
            by_lookup[key] = row

    by_short = {key: row for key, row in by_lookup.items() if short_counts.get(key, 0) == 1}
    return tuple(prepared), by_lookup, dups, short_counts, by_short, dup_canon_error


def _visual_text_chunks(visuals: Sequence[Mapping[str, Any]]) -> list[str]:
    chunks: list[str] = []
    for visual in visuals:
        if not isinstance(visual, Mapping):
            continue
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
    return chunks


def _minimum_and_maximum(
    essay_id: str,
    word_count: int,
    sources: Sequence[Mapping[str, Any]],
    has_markers_in_record: bool,
    *,
    minimum_sources: int | None = None,
    maximum_sources: int | None = None,
) -> tuple[int | None, int | None]:
    from essay_writer.research.min_sources import (
        assignment_floor,
        cap_for_words,
        load_gather,
        rate_for_words,
    )

    floor_info = (
        assignment_floor(essay_id)
        if essay_id
        else {"floor_from": "no_length", "floor": 8, "words": None}
    )
    floor_from = floor_info.get("floor_from")
    raw_floor = floor_info.get("floor")
    stated_floor = raw_floor if floor_from == "stated" and _is_int(raw_floor) else None
    if maximum_sources is not None:
        cap: int | None = maximum_sources
    elif essay_id and floor_from == "no_length":
        cap = None
    else:
        cap = cap_for_words(word_count) if word_count > 0 else None
        if stated_floor is not None and cap is not None and stated_floor > cap:
            cap = stated_floor

    minimum: int | None
    if minimum_sources is not None:
        minimum = minimum_sources
    elif stated_floor is not None:
        minimum = stated_floor
        gather = load_gather(essay_id) if essay_id else None
        if (
            isinstance(gather, dict)
            and gather.get("exhausted") is True
            and _is_int(gather.get("count"))
        ):
            minimum = min(minimum, gather["count"])
    elif floor_from == "word_rate" and word_count > 0:
        has_saved_short = any(
            isinstance(s.get("short_id"), str) and s["short_id"].strip() for s in sources
        )
        has_written_list = False
        if not has_markers_in_record and not has_saved_short and essay_id:
            from essay_writer.research.saved_sources import list_written

            has_written_list = list_written(essay_id)
        if not has_markers_in_record and not has_saved_short and not has_written_list:
            minimum = None
        else:
            brief_words = floor_info.get("words")
            band_low = (
                round(brief_words * 0.9) if _is_int(brief_words) and brief_words > 0 else None
            )
            if band_low is not None and word_count >= band_low and _is_int(raw_floor):
                minimum = raw_floor
            else:
                minimum = rate_for_words(word_count)
                if cap is not None:
                    minimum = min(minimum, cap)
            gather = load_gather(essay_id) if essay_id else None
            if (
                isinstance(gather, dict)
                and gather.get("exhausted") is True
                and _is_int(gather.get("count"))
            ):
                minimum = min(minimum, gather["count"])
    else:
        minimum = None
    return minimum, cap


@dataclass(frozen=True)
class RenderedCitation:
    visible: str
    field_items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class EvaluatedParagraph:
    raw: str
    surface_text: str
    kind: Literal["body", "bullet", "heading", "empty"]
    heading_level: int
    scan: MarkerScan
    surface_scan: MarkerScan
    rendered_text: str
    word_count: int


@dataclass(frozen=True)
class EvaluatedSection:
    heading: str
    heading_level: int
    heading_surface: str
    heading_scan: MarkerScan
    heading_surface_scan: MarkerScan
    paragraphs: tuple[EvaluatedParagraph, ...]
    rendered_body: str
    word_count: int


@dataclass(frozen=True)
class DraftIssue:
    code: str
    kind: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "kind": self.kind, "reason": self.reason}


@dataclass(frozen=True)
class DraftEvaluation:
    ok: bool
    issues: tuple[DraftIssue, ...]
    refusals: tuple[str, ...]
    distinct_ids: tuple[str, ...]
    all_marker_ids: tuple[str, ...]
    cited_paragraphs: tuple[str, ...]
    has_markers: bool
    word_count: int
    minimum: int | None
    maximum: int | None
    cap_exceeded: bool
    below_minimum: bool
    has_valid_cited_authors: bool
    word_band: WordBandVerdict | None = None


@dataclass(frozen=True)
class PreparedDraft:
    essay_id: str
    title: str
    readable: bool
    exclude_citations: bool
    sources: tuple[dict[str, Any], ...]
    sections: tuple[EvaluatedSection, ...]
    cited_ids: tuple[str, ...]
    catalog: HarvardCatalog
    word_count: int
    _by_lookup: Mapping[str, dict[str, Any]]
    _duplicate_keys: frozenset[str]
    _short_counts: Mapping[str, int]
    _by_short: Mapping[str, dict[str, Any]]
    _render_error: str | None

    def require_renderable(self) -> PreparedDraft:
        """Fail fast with ValueError if the draft, sources, or markers cannot be rendered."""
        if self._render_error is not None:
            raise ValueError(self._render_error)
        return self

    def render_span(self, span: MarkerSpan) -> RenderedCitation:
        """Render one MarkerSpan into visible Harvard text and Word CITATION field items."""
        items: list[tuple[str, str]] = []
        for item in span.items:
            if item.source_id in self._duplicate_keys:
                raise ValueError(f"{item.source_id}: duplicate source id.")
            src = self._by_lookup.get(item.source_id)
            if src is None:
                raise ValueError(f"{item.source_id}: that source is not on the list.")
            canon = _clean_source_text(src.get("source_id"))
            if not canon:
                raise ValueError(f"{item.source_id}: missing source id.")
            items.append((canon, item.page))
        visible = self.catalog.cite(span)
        return RenderedCitation(visible=visible, field_items=tuple(items))

    def listed_reference_ids(self) -> tuple[str, ...]:
        """Canonical source IDs to list in References (excluding `omit_reference=True`)."""
        omitted = {
            _clean_source_text(row.get("source_id"))
            for row in self.sources
            if row.get("omit_reference") is True
        }
        return tuple(cid for cid in self.cited_ids if cid not in omitted)

    @property
    def rendered_sections(self) -> list[dict[str, str]]:
        """Section dicts with Harvard-rendered (or citation-masked) body strings."""
        return [{"heading": sec.heading, "body": sec.rendered_body} for sec in self.sections]

    def to_record(self) -> dict[str, Any]:
        """Plain dict draft record `{title, sections}` matching `record_from_pack`."""
        return {
            "title": self.title,
            "sections": [
                {"heading": sec.heading, "paragraphs": [p.raw for p in sec.paragraphs]}
                for sec in self.sections
            ],
        }

    def evaluate(
        self,
        *,
        word_rules: Mapping[str, Any] | None = None,
        acknowledged: bool = False,
        opened_pages: Mapping[str, Sequence[object]] | None = None,
        minimum_sources: int | None = None,
        maximum_sources: int | None = None,
        check_floor: bool = True,
        check_cap: bool = True,
        default_tolerance: float | None = None,
    ) -> DraftEvaluation:
        """Evaluate citation integrity, source floor/cap, and optional word band."""
        word_band = (
            evaluate_word_band(
                word_rules,
                counted=self.word_count if self.readable else 0,
                essay_id=self.essay_id,
                acknowledged=acknowledged,
                exclude_citations=self.exclude_citations,
                default_tolerance=default_tolerance,
            )
            if word_rules is not None
            else None
        )
        if not self.readable:
            unreadable = DraftIssue(
                code="draft",
                kind="unreadable",
                reason="The draft record is not readable.",
            )
            return DraftEvaluation(
                ok=False,
                issues=(unreadable,),
                refusals=(unreadable.reason,),
                distinct_ids=(),
                all_marker_ids=(),
                cited_paragraphs=(),
                has_markers=False,
                word_count=0,
                minimum=None,
                maximum=None,
                cap_exceeded=False,
                below_minimum=False,
                has_valid_cited_authors=False,
                word_band=word_band,
            )

        from essay_writer.research.sources import is_retracted_source

        issues: list[DraftIssue] = []
        distinct_ids: list[str] = []
        distinct_seen: set[str] = set()
        all_marker_ids: list[str] = []
        all_seen: set[str] = set()
        cited_paragraphs: list[str] = []
        cited_seen: set[str] = set()
        has_markers_in_record = False

        for sec in self.sections:
            entries: list[tuple[str, MarkerScan]] = []
            if sec.heading.strip():
                entries.append((f"{sec.heading} heading", sec.heading_scan))
            for number, para in enumerate(sec.paragraphs, start=1):
                entries.append((paragraph_label(sec.heading, number, para.raw), para.scan))
            for label, scan in entries:
                if scan.spans or scan.broken:
                    has_markers_in_record = True
                    if label not in cited_seen:
                        cited_seen.add(label)
                        cited_paragraphs.append(label)
                for marker in scan.broken:
                    issues.append(
                        DraftIssue(
                            code="source-marker",
                            kind="broken",
                            reason=f"{label}, {marker}: that marker is not readable.",
                        )
                    )
                for span in scan.spans:
                    shown = span.raw
                    for item in span.items:
                        if item.source_id not in all_seen:
                            all_seen.add(item.source_id)
                            all_marker_ids.append(item.source_id)
                        count = self._short_counts.get(item.source_id, 0)
                        if count != 1:
                            reason = (
                                "that source id is on more than one source."
                                if count > 1
                                else "that source is not on the list."
                            )
                            issues.append(
                                DraftIssue(
                                    code="not-in-sources",
                                    kind="duplicate-source" if count > 1 else "unknown-source",
                                    reason=f"{label}, {shown}: {reason}",
                                )
                            )
                            continue
                        matched_source = self._by_short.get(item.source_id)
                        if matched_source is not None and is_retracted_source(matched_source):
                            issues.append(
                                DraftIssue(
                                    code="retracted-source",
                                    kind="retracted",
                                    reason=(
                                        f"{label}, {shown}: that source has been retracted and cannot be cited."
                                    ),
                                )
                            )
                            continue
                        if item.source_id not in distinct_seen:
                            distinct_seen.add(item.source_id)
                            distinct_ids.append(item.source_id)
                        if not item.page:
                            continue
                        if not page_printed_for_id(
                            item.source_id,
                            item.page,
                            self.sources,
                            self.essay_id or None,
                            opened_pages=opened_pages,
                        ):
                            issues.append(
                                DraftIssue(
                                    code="not-in-sources",
                                    kind="unprinted-page",
                                    reason=(
                                        f"{label}, {shown}: that page is not printed in the opened file."
                                    ),
                                )
                            )

        minimum, maximum = _minimum_and_maximum(
            self.essay_id,
            self.word_count,
            self.sources,
            has_markers_in_record,
            minimum_sources=minimum_sources,
            maximum_sources=maximum_sources,
        )

        cap_ids = distinct_ids if self.sources else all_marker_ids
        cap_exceeded = bool(check_cap and maximum is not None and len(cap_ids) > maximum)
        if cap_exceeded:
            where = "; ".join(cited_paragraphs)
            issues.append(
                DraftIssue(
                    code="citation-cap",
                    kind="over-cap",
                    reason=(
                        f"Too many distinct sources cited ({len(cap_ids)} in {self.word_count} words; "
                        f"cap is {maximum}). Cited paragraphs: {where}. "
                        "Revise those paragraphs to cite fewer sources."
                    ),
                )
            )

        below_minimum = bool(check_floor and minimum is not None and len(distinct_ids) < minimum)
        if below_minimum:
            issues.append(
                DraftIssue(
                    code="source-floor",
                    kind="below-minimum",
                    reason=(
                        f"Too few distinct sources cited ({len(distinct_ids)} cited; "
                        f"minimum is {minimum})."
                    ),
                )
            )

        has_valid_authors = all(
            (source := source_by_short_id(sid, self.sources)) is not None
            and isinstance(source.get("author") or source.get("authors"), (str, list))
            and bool(source.get("author") or source.get("authors"))
            and bool(source.get("year"))
            for sid in distinct_ids
        )

        return DraftEvaluation(
            ok=not issues,
            issues=tuple(issues),
            refusals=tuple(issue.reason for issue in issues),
            distinct_ids=tuple(distinct_ids),
            all_marker_ids=tuple(all_marker_ids),
            cited_paragraphs=tuple(cited_paragraphs),
            has_markers=has_markers_in_record,
            word_count=self.word_count,
            minimum=minimum,
            maximum=maximum,
            cap_exceeded=cap_exceeded,
            below_minimum=below_minimum,
            has_valid_cited_authors=has_valid_authors,
            word_band=word_band,
        )


def _render_surface_text(
    text: str,
    scan: MarkerScan,
    *,
    catalog: HarvardCatalog,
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
            replacement = catalog.cite(span)
        out = out[: span.start] + replacement + out[span.end :]
    return out


def prepare_draft(
    pack: object = None,
    body: str | None = None,
    *,
    essay_id: str = "",
    sources: Sequence[Mapping[str, Any]] | None = None,
    visuals: Sequence[Mapping[str, Any]] = (),
    exclude_citations: bool = False,
    sources_hydrated: bool = False,
    hydration: WordHydration | None = None,
) -> PreparedDraft:
    """Compile sources, HarvardCatalog, scanned paragraphs, and exact rendered word count once."""
    readable, title, raw_sections = _parse_input_record(pack, body)
    resolved_sources, source_shape_error = _resolve_prepare_sources(
        pack,
        essay_id,
        sources,
        sources_hydrated=sources_hydrated,
        hydration=hydration,
    )
    prepared_sources, by_lookup, dups, short_counts, by_short, dup_canon_error = _index_sources(
        resolved_sources
    )

    render_error: str | None = None
    if not readable:
        render_error = "The draft record is not readable."
    elif source_shape_error is not None:
        render_error = source_shape_error
    elif dup_canon_error is not None:
        render_error = dup_canon_error

    from essay_writer.research.sources import is_retracted_source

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
                canon = _clean_source_text(src.get("source_id"))
                if not canon:
                    if render_error is None:
                        render_error = f"{item.source_id}: missing source id."
                    continue
                if canon not in seen_cited:
                    seen_cited.add(canon)
                    cited_ids.append(canon)

    staged_sections: list[
        tuple[
            str,
            int,
            str,
            MarkerScan,
            MarkerScan,
            list[
                tuple[
                    str,
                    str,
                    Literal["body", "bullet", "heading", "empty"],
                    int,
                    MarkerScan,
                    MarkerScan,
                ]
            ],
        ]
    ] = []

    for sec in raw_sections:
        heading = sec["heading"]
        heading_scan = parse_markers(heading)
        _collect_scan(heading_scan)
        if heading.strip():
            h_level, h_text = heading_parts(heading)
            heading_surface = prose_for_surface(h_text, "word")
            heading_surface_scan = (
                heading_scan if heading_surface == heading else parse_markers(heading_surface)
            )
            if heading_surface_scan.broken and render_error is None:
                render_error = f"Unreadable citation marker: {heading_surface_scan.broken[0]}"
        else:
            h_level = 1
            heading_surface = ""
            heading_surface_scan = MarkerScan("", (), ())

        para_specs: list[
            tuple[
                str,
                str,
                Literal["body", "bullet", "heading", "empty"],
                int,
                MarkerScan,
                MarkerScan,
            ]
        ] = []
        for raw_para in sec["paragraphs"]:
            raw_scan = parse_markers(raw_para)
            _collect_scan(raw_scan)
            if not raw_para.strip():
                para_specs.append((raw_para, "", "empty", 0, raw_scan, MarkerScan("", (), ())))
                continue
            cleaned_para = prose_for_surface(raw_para, "word")
            if not cleaned_para.strip():
                para_specs.append((raw_para, "", "empty", 0, raw_scan, MarkerScan("", (), ())))
                continue
            if HASH_HEADING.match(cleaned_para.strip()):
                p_level, p_htext = heading_parts(cleaned_para)
                surf_scan = parse_markers(p_htext)
                if surf_scan.broken and render_error is None:
                    render_error = f"Unreadable citation marker: {surf_scan.broken[0]}"
                para_specs.append((raw_para, p_htext, "heading", p_level, raw_scan, surf_scan))
                continue
            bullet = bullet_item_text(cleaned_para)
            if bullet is not None:
                surf_scan = parse_markers(bullet)
                if surf_scan.broken and render_error is None:
                    render_error = f"Unreadable citation marker: {surf_scan.broken[0]}"
                para_specs.append((raw_para, bullet, "bullet", 0, raw_scan, surf_scan))
                continue
            surf_scan = raw_scan if cleaned_para == raw_para else parse_markers(cleaned_para)
            if surf_scan.broken and render_error is None:
                render_error = f"Unreadable citation marker: {surf_scan.broken[0]}"
            para_specs.append((raw_para, cleaned_para, "body", 0, raw_scan, surf_scan))

        staged_sections.append(
            (heading, h_level, heading_surface, heading_scan, heading_surface_scan, para_specs)
        )

    for chunk in _visual_text_chunks(visuals):
        _collect_scan(parse_markers(chunk))

    catalog = HarvardCatalog.from_sources(prepared_sources, cited_ids=cited_ids)
    frozen_dups = frozenset(dups)

    evaluated_sections: list[EvaluatedSection] = []
    total_words = 0
    for (
        heading,
        h_level,
        heading_surface,
        heading_scan,
        heading_surface_scan,
        para_specs,
    ) in staged_sections:
        evaluated_paras: list[EvaluatedParagraph] = []
        rendered_body_parts: list[str] = []
        sec_words = 0
        for raw_para, surface_text, kind, p_level, raw_scan, surf_scan in para_specs:
            if kind == "empty":
                evaluated_paras.append(
                    EvaluatedParagraph(
                        raw=raw_para,
                        surface_text="",
                        kind="empty",
                        heading_level=0,
                        scan=raw_scan,
                        surface_scan=surf_scan,
                        rendered_text="",
                        word_count=0,
                    )
                )
                continue
            rendered = _render_surface_text(
                surface_text,
                surf_scan,
                catalog=catalog,
                by_lookup=by_lookup,
                duplicate_keys=frozen_dups,
                exclude_citations=exclude_citations,
            )
            p_words = 0 if kind == "heading" else len(_WORD.findall(rendered))
            if kind in {"body", "bullet"}:
                rendered_body_parts.append(rendered)
                sec_words += p_words
            evaluated_paras.append(
                EvaluatedParagraph(
                    raw=raw_para,
                    surface_text=surface_text,
                    kind=kind,
                    heading_level=p_level,
                    scan=raw_scan,
                    surface_scan=surf_scan,
                    rendered_text=rendered,
                    word_count=p_words,
                )
            )
        total_words += sec_words
        evaluated_sections.append(
            EvaluatedSection(
                heading=heading,
                heading_level=h_level,
                heading_surface=heading_surface,
                heading_scan=heading_scan,
                heading_surface_scan=heading_surface_scan,
                paragraphs=tuple(evaluated_paras),
                rendered_body="\n\n".join(rendered_body_parts),
                word_count=sec_words,
            )
        )

    return PreparedDraft(
        essay_id=essay_id,
        title=title,
        readable=readable,
        exclude_citations=exclude_citations,
        sources=prepared_sources,
        sections=tuple(evaluated_sections),
        cited_ids=tuple(cited_ids),
        catalog=catalog,
        word_count=total_words,
        _by_lookup=by_lookup,
        _duplicate_keys=frozen_dups,
        _short_counts=short_counts,
        _by_short=by_short,
        _render_error=render_error,
    )


def check_record_citations(
    record: object,
    sources: Sequence[Mapping[str, Any]],
    *,
    essay_id: str = "",
    exclude_citations: bool = False,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
    minimum_sources: int | None = None,
    maximum_sources: int | None = None,
    check_floor: bool = True,
    check_cap: bool = True,
) -> dict[str, Any]:
    """Check markers, saved sources, opened pages, source floor/cap, and rendered word count."""
    prepared = prepare_draft(
        record,
        essay_id=essay_id,
        sources=sources,
        exclude_citations=exclude_citations,
    )
    evaluation = prepared.evaluate(
        opened_pages=opened_pages,
        minimum_sources=minimum_sources,
        maximum_sources=maximum_sources,
        check_floor=check_floor,
        check_cap=check_cap,
    )
    return {
        "ok": evaluation.ok,
        "refusals": list(evaluation.refusals),
        "issues": [issue.to_dict() for issue in evaluation.issues],
        "distinct_ids": list(evaluation.distinct_ids),
        "all_marker_ids": list(evaluation.all_marker_ids),
        "cited_paragraphs": list(evaluation.cited_paragraphs),
        "has_markers": evaluation.has_markers,
        "word_count": evaluation.word_count,
        "minimum": evaluation.minimum,
        "maximum": evaluation.maximum,
        "cap_exceeded": evaluation.cap_exceeded,
        "below_minimum": evaluation.below_minimum,
        "has_valid_cited_authors": evaluation.has_valid_cited_authors,
    }


_LOWER_LEAD = frozenset({"e.g", "i.e", "etc", "cf", "vs"})
_BARE_VERBS = frozenset(
    {
        "add",
        "adds",
        "argue",
        "argues",
        "compare",
        "compares",
        "describe",
        "describes",
        "explain",
        "explains",
        "find",
        "finds",
        "give",
        "gives",
        "report",
        "reports",
        "say",
        "says",
        "show",
        "shows",
        "suggest",
        "suggests",
        "tie",
        "ties",
        "treat",
        "treats",
        "write",
        "writes",
        "review",
        "reviews",
        "count",
        "counts",
        "is",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
    }
)
_PREP_BARE = re.compile(
    r"(?im)^[ \t]*(?:for|in|on|at|after|before|during|within|without|under|over|"
    r"from|by|with|across|through|about|into)\b[^.\n]{0,160}?,\s+"
    r"(?:counts?|treats?|reviews?|adds?|reports?|finds?|argues?|compares?|describes?|"
    r"shows?|says?|suggests?|writes?|gives?|explains?|ties?)"
    r"\s+(?:the|a|an|this|that|these|those|its|their|his|her)\b"
)
_PREP_MODAL = re.compile(
    r"\b(?:in|on|at|for|from|with|by|of|to)\s+(?:may|might|could|would|should|must|shall|can)\b"
)
_BARE_AFTER = re.compile(
    r"\b(?:because|although|while|whereas|if|when)\s+(?:ties|treat|finds|argue|compares|adds)\b"
)
UNREADABLE_DRAFT = "This first draft is not readable. It is not the finished first draft."


def exclude_citations_from_requirements(
    reqs: Mapping[str, Any],
    band: Mapping[str, Any],
) -> bool:
    """Whether in-text citations are excluded according to requirements and word band."""
    req_exclude = reqs.get("exclude_in_text_citations")
    if isinstance(req_exclude, bool):
        return req_exclude
    if "exclude_in_text_citations" in band:
        return bool(band["exclude_in_text_citations"])
    return False


_exclude_citations_from_requirements = exclude_citations_from_requirements


def _draft_exclude_citations(essay_id: str) -> bool:
    reqs = essay_assignment_gate.assignment_requirements(essay_id)
    band = reqs.get("word_band")
    return exclude_citations_from_requirements(reqs, band if isinstance(band, dict) else {})


def _exact_body_word_count(essay_id: str, body: str, *, exclude_citations: bool) -> int:
    if not body.strip():
        return 0
    if has_markers(body):
        return prepare_draft(
            None,
            body,
            essay_id=essay_id,
            exclude_citations=exclude_citations,
        ).word_count
    return prepare_draft(
        None,
        body,
        sources=(),
        sources_hydrated=True,
        exclude_citations=exclude_citations,
    ).word_count


def exact_draft_word_count(essay_id: str, text: str) -> int:
    """Exact word count for a draft, excluding markdown headings and rendering markers."""
    body = text or ""
    exclude = _draft_exclude_citations(essay_id)
    return _exact_body_word_count(essay_id, body, exclude_citations=exclude)


def draft_word_count(essay_id: str, text: str) -> int | None:
    """Word count of a first draft when the brief states a word band."""
    band = essay_assignment_gate.document_word_band(essay_id)
    low, high = band_edges(band)
    if low is None or high is None:
        return None
    return exact_draft_word_count(essay_id, text)


def _below_minimum_refusal(counted: int, low: int, high: int) -> dict[str, Any]:
    from essay_writer.workspace.confirm import refuse

    return refuse(
        "word-band",
        (
            f"This first draft is {counted} words. "
            f"The brief asks for {low}–{high}. "
            "It is not the finished first draft."
        ),
        next=f"Expand the first draft so it sits within {low}–{high} words, then try again.",
        counted=counted,
        minimum=low,
        maximum=high,
    )


def first_draft_below_minimum(essay_id: str, text: str) -> dict[str, Any] | None:
    """Fail a first draft that would be saved or shown below the brief's minimum.

    Both ends of the band count as inside. A draft with no stated band is left alone.
    """
    reqs = essay_assignment_gate.assignment_requirements(essay_id)
    band = reqs.get("word_band")
    band_dict = band if isinstance(band, dict) else {}
    low, high = band_edges(band_dict)
    if low is None or high is None:
        return None
    body = text or ""
    exclude = exclude_citations_from_requirements(reqs, band_dict)
    counted = _exact_body_word_count(essay_id, body, exclude_citations=exclude)
    if counted >= low:
        return None
    return _below_minimum_refusal(counted, low, high)


def _glued_period_comma(text: str) -> bool:
    """A full stop glued to a comma, except the stop that closes an abbreviation."""
    from essay_writer.citations.textutil import abbreviation_before

    start = 0
    while True:
        found = text.find(".,", start)
        if found < 0:
            return False
        if not abbreviation_before(text, found):
            return True
        start = found + 2


def _opening_is_bare_verb(text: str) -> bool:
    """True when this sentence or line starts with the verb a removed name left behind."""
    piece = text.lstrip(" \t\"'“”‘’(")
    if not piece or not piece[0].islower():
        return False
    head = piece.split(None, 1)[0].strip(".,;:").casefold()
    if head in _LOWER_LEAD:
        return False
    return head in _BARE_VERBS


def _lowercase_sentence(text: str) -> bool:
    from essay_writer.citations.textutil import sentences

    return any(_opening_is_bare_verb(sentence) for sentence in sentences(text))


def _bare_verb_line(text: str) -> bool:
    """A heading with no full stop does not hide the next line's missing subject."""
    return any(_opening_is_bare_verb(line) for line in text.splitlines())


def first_draft_unreadable(text: Any) -> dict[str, Any] | None:
    """Refuse an unreadable first draft."""
    from essay_writer.model_contract import StripReport
    from essay_writer.workspace.confirm import refuse

    if isinstance(text, StripReport):
        gap = text.subject_gap
        body = text.text
    elif isinstance(text, str):
        gap = False
        body = text
    else:
        return None
    if not body.strip():
        return None
    if gap:
        return refuse(
            "draft",
            UNREADABLE_DRAFT,
            next="Repair the unreadable draft text and try saving again.",
            readable=False,
        )
    if (
        ",," in body
        or _glued_period_comma(body)
        or _lowercase_sentence(body)
        or _bare_verb_line(body)
        or _PREP_BARE.search(body) is not None
        or _PREP_MODAL.search(body) is not None
        or _BARE_AFTER.search(body) is not None
    ):
        return refuse(
            "draft",
            UNREADABLE_DRAFT,
            next="Fix the broken wording in the draft and try saving again.",
            readable=False,
        )
    return None


def finish_first_draft(essay_id: str, text: Any) -> dict[str, Any]:
    """Keep the submitted first draft as written, or refuse it.

    Evaluates the draft in a single pass through ``prepare_draft`` so citation
    caps and word-band floors share one parse and one requirements lookup.
    """
    from essay_writer.citations.citation_limits import carry_subject_gap
    from essay_writer.model_contract import StripReport, prose_of
    from essay_writer.workspace.confirm import refuse

    gap = isinstance(text, StripReport) and text.subject_gap
    text = carry_subject_gap(text, gap)
    broken = first_draft_unreadable(text)
    prose = prose_of(text)
    if broken is not None:
        return {"ready": False, "text": prose, "block": broken}
    reqs = essay_assignment_gate.assignment_requirements(essay_id)
    band = reqs.get("word_band")
    band_dict = band if isinstance(band, dict) else {}
    low, high = band_edges(band_dict)
    exclude_cites = _exclude_citations_from_requirements(reqs, band_dict)
    prepared: PreparedDraft | None = None
    if prose.strip():
        prepared = prepare_draft(
            None,
            prose,
            essay_id=essay_id,
            exclude_citations=exclude_cites,
        )
        evaluation = prepared.evaluate(check_floor=False, check_cap=True)
        if evaluation.cap_exceeded:
            cap_issue = next(issue for issue in evaluation.issues if issue.kind == "over-cap")
            return {
                "ready": False,
                "text": prose,
                "block": refuse(
                    "citation-cap",
                    cap_issue.reason,
                    next="Keep citations within the per-paragraph cap, then try saving again.",
                    paragraphs=list(evaluation.cited_paragraphs),
                ),
            }
    if low is None or high is None:
        return {"ready": True, "text": prose}
    counted = prepared.word_count if prepared is not None else 0
    if counted >= low:
        return {"ready": True, "text": prose}
    return {
        "ready": False,
        "text": prose,
        "block": _below_minimum_refusal(counted, low, high),
    }
