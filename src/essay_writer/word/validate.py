"""Pack checks before Word. Draft shows the issues; confirm records them."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from essay_writer.brief.assignment_gate import (
    accept_draft,
    blocked_identity_keys,
    mark_scheme_text,
    missing_cover_fields,
    read_assignment,
)
from essay_writer.brief.brief_checks import (
    before_word,
    check_genre,
    decorative_citations,
    genre_for,
    word_rules_for,
)
from essay_writer.brief.brief_contract import (
    GENERIC_HEADING_RE,
    REPORT_HEADING_PREFIX_RE,
    UNMAPPED_REASON,
)
from essay_writer.brief.diary import clean_part_name
from essay_writer.brief.mark_scheme_fit import mark_fit_notes
from essay_writer.brief.programme import STYLE_ID
from essay_writer.citations.cite_open import page_printed_for_id
from essay_writer.citations.harvard import format_reference
from essay_writer.citations.not_in_sources import gather_sources, load_text_for
from essay_writer.citations.textutil import (
    complete_citation_sources,
    figure_source_line,
    sentences,
    without_surname_stub_lists,
)
from essay_writer.citations.writer_markers import (
    check_writer,
    marker_ids,
    marker_issue_next,
    mask_markers,
    parse_markers,
)
from essay_writer.diagnostics.pack_backup import snapshot_after_pack_validate
from essay_writer.research.saved_sources import (
    list_written,
    load_citation_list,
    saved_source_id,
    writer_sources_lines,
)
from essay_writer.research.sources import is_retracted_source, same_source
from essay_writer.student_voice import speak
from essay_writer.word.draft_from_review import (
    ARGUMENT,
    CRITICAL_REVIEW,
    argument_blockers,
    first_draft_blockers,
    scheme_section_titles,
    stored_critical_reviews,
)
from essay_writer.word.draft_record import (
    WordHydration,
    apply_opened_citation_cached,
    current_word_hydration,
    evaluate_word_band,
    prepare_draft,
    resolve_saved_sources,
)
from essay_writer.word.gates import evaluate_gates, failed_gate_summaries
from essay_writer.word.word_log import infer_source_origin
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    latest_draft,
    load_draft_by_digest,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.fingerprint import digest
from essay_writer.workspace.paths import module_code, sequence_write_error
from essay_writer.workspace.paths import work_dir as _work_dir
from essay_writer.workspace.state import (
    guard_damaged_records,
    load_state,
    research_index,
    save_state,
    state_lock,
)

TOOL = "essay_draft_validate"


def pack_identity(essay_id: str, pack: dict[str, Any]) -> str:
    return digest({"essay_id": essay_id, "pack": pack})


def _body_text(sections: list[dict[str, str]]) -> str:
    return "\n".join(section["body"] for section in sections)


def _strip_citations(sentence: str) -> str:

    return re.sub(r"\([^)]*\)", " ", mask_markers(sentence))


def _short_id_source_map(
    essay_id: str,
    sources: list[dict[str, Any]],
    *,
    preloaded_entries: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Map saved short ids in sources.json to matching gathered pack sources."""
    if not essay_id:
        return {}

    if preloaded_entries is not None:
        raw_entries: Sequence[Any] = preloaded_entries
    else:
        if not list_written(essay_id):
            return {}
        raw_entries = load_citation_list(essay_id).get("entries") or []
    mapping: dict[str, dict[str, Any]] = {}
    for entry in raw_entries:
        if not isinstance(entry, Mapping):
            continue
        short_id = entry.get("short_id")
        if not isinstance(short_id, str) or not short_id.strip():
            continue
        key = short_id.strip()
        for source in sources:
            entry_id = str(entry.get("source_id") or "").strip()
            src_id = str(source.get("id") or "").strip()
            entry_loc = str(entry.get("locator") or "").strip().replace("\\", "/").casefold()
            src_loc = str(source.get("locator") or "").strip().replace("\\", "/").casefold()
            if (
                (entry_id and src_id and entry_id == src_id)
                or (entry_loc and src_loc and entry_loc == src_loc)
                or same_source(dict(entry), source)
            ):
                mapping[key] = source
                break
    return mapping


def _cited_sentences(
    body: str,
    forms: set[str] | None = None,
    by_short_id: dict[str, dict[str, Any]] | None = None,
) -> list[str]:

    if not by_short_id:
        return []
    found: list[str] = []
    for chunk in sentences(body):
        if any(ident in by_short_id for ident in marker_ids(chunk)):
            found.append(chunk.strip())
    return found


def _saved_pack_sources(
    essay_id: str,
    allowed: dict[str, dict[str, Any]],
    *,
    hydration: Any = None,
) -> list[dict[str, Any]]:
    """Build gather_sources input from saved sources.json enriched with confirmed research."""

    allowed_folded = {
        key.replace("\\", "/").casefold(): value
        for key, value in allowed.items()
        if isinstance(key, str) and isinstance(value, dict)
    }
    rows: list[dict[str, Any]] = []
    seen_locators: set[str] = set()
    for entry in resolve_saved_sources(essay_id, None, hydration=hydration):
        if not isinstance(entry, dict):
            continue
        locator = str(entry.get("locator") or "").strip().replace("\\", "/")
        if not locator:
            continue
        loc_key = locator.casefold()
        if loc_key in seen_locators:
            continue
        seen_locators.add(loc_key)
        prior = allowed.get(locator) or allowed_folded.get(loc_key)
        if prior is not None:
            row = dict(prior)
            row["locator"] = str(prior.get("locator") or locator).strip().replace("\\", "/")
            if not row.get("origin"):
                row["origin"] = infer_source_origin(row["locator"])
        else:
            row = {
                "id": str(entry.get("source_id") or entry.get("id") or "").strip(),
                "origin": infer_source_origin(locator),
                "locator": locator,
            }
            for key in ("author", "year", "title", "doi", "quote"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    row[key] = value.strip()
        short_id = entry.get("short_id")
        if isinstance(short_id, str) and short_id.strip():
            row["short_id"] = short_id.strip()
        if entry.get("retracted") is True:
            row["retracted"] = True
        rows.append(row)
    return rows


def _pack_cited_short_ids(
    pack: dict[str, Any],
    clean_sections: list[dict[str, str]],
) -> list[str]:
    """Ordered unique short IDs cited across title, sections, figures, and tables."""

    chunks: list[str] = []
    title = pack.get("title")
    if isinstance(title, str) and title.strip():
        chunks.append(title)
    for section in clean_sections:
        if section.get("heading"):
            chunks.append(section["heading"])
        if section.get("body"):
            chunks.append(section["body"])
    for kind in ("figures", "tables"):
        items = pack.get(kind)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for field in ("title", "label"):
                val = item.get(field)
                if isinstance(val, str) and val.strip():
                    chunks.append(val)
            if kind == "tables":
                headers = item.get("headers")
                if isinstance(headers, list):
                    chunks.extend(cell for cell in headers if isinstance(cell, str))
                rows = item.get("rows")
                if isinstance(rows, list):
                    for row in rows:
                        if isinstance(row, list):
                            chunks.extend(cell for cell in row if isinstance(cell, str))
    found: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        for sid in marker_ids(chunk):
            if sid not in seen:
                seen.add(sid)
                found.append(sid)
    return found


def _merge_cited_saved_sources(
    essay_id: str,
    pack: dict[str, Any],
    clean_sections: list[dict[str, str]],
    raw_sources: list[Any],
    allowed: dict[str, dict[str, Any]],
    *,
    hydration: Any = None,
) -> list[Any]:
    """Merge saved sources.json entries for cited short IDs omitted from a partial pack.sources."""

    cited_ids = _pack_cited_short_ids(pack, clean_sections)
    visual_source_ids: list[str] = []
    for kind in ("figures", "tables"):
        items = pack.get(kind)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                sid = item.get("source_id")
                if isinstance(sid, str) and sid.strip():
                    visual_source_ids.append(sid.strip())
    if not cited_ids and not visual_source_ids:
        return raw_sources
    saved_rows = _saved_pack_sources(essay_id, allowed, hydration=hydration)
    if not saved_rows:
        return raw_sources
    saved_by_short = {
        str(row.get("short_id") or "").strip(): row
        for row in saved_rows
        if isinstance(row.get("short_id"), str) and row["short_id"].strip()
    }
    saved_by_id = {
        str(row.get("id") or "").strip(): row
        for row in saved_rows
        if isinstance(row.get("id"), str) and row["id"].strip()
    }

    def _already_present(candidate: dict[str, Any], current: list[Any]) -> bool:
        cand_short = str(candidate.get("short_id") or "").strip()
        cand_id = str(candidate.get("id") or "").strip()
        cand_loc = str(candidate.get("locator") or "").strip().replace("\\", "/").casefold()
        for existing in current:
            if not isinstance(existing, dict):
                continue
            ex_short = str(existing.get("short_id") or "").strip()
            ex_id = str(existing.get("id") or existing.get("source_id") or "").strip()
            ex_loc = str(existing.get("locator") or "").strip().replace("\\", "/").casefold()
            if (
                (cand_short and ex_short and cand_short == ex_short)
                or (cand_id and ex_id and cand_id == ex_id)
                or (cand_loc and ex_loc and cand_loc == ex_loc)
                or same_source(candidate, existing)
            ):
                return True
        return False

    merged = list(raw_sources)
    for sid in cited_ids:
        row = saved_by_short.get(sid)
        if row is not None and not _already_present(row, merged):
            merged.append(row)
    for vis_id in visual_source_ids:
        row = saved_by_id.get(vis_id)
        if row is not None and not _already_present(row, merged):
            merged.append(row)
    return merged


def _check_visual_markers(
    essay_id: str,
    visuals: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    by_short_id: dict[str, dict[str, Any]],
    blockers: list[dict[str, str]],
) -> set[str]:
    """Validate citation markers inside figure/table labels, headers, and rows."""

    used: set[str] = set()
    short_counts: dict[str, int] = {}
    for src in sources:
        sid = src.get("short_id")
        if isinstance(sid, str) and sid.strip():
            key = sid.strip()
            short_counts[key] = short_counts.get(key, 0) + 1
    for key in by_short_id:
        short_counts.setdefault(key, 1)

    for visual in visuals:
        label = str(visual.get("label") or "visual")
        cells: list[tuple[str, str]] = [(label, label)]
        headers = visual.get("headers")
        if isinstance(headers, list):
            for idx, cell in enumerate(headers):
                if isinstance(cell, str):
                    cells.append((f"{label}, header {idx + 1}", cell))
        rows = visual.get("rows")
        if isinstance(rows, list):
            for r_idx, row in enumerate(rows, start=1):
                if isinstance(row, list):
                    for c_idx, cell in enumerate(row, start=1):
                        if isinstance(cell, str):
                            cells.append((f"{label}, row {r_idx} cell {c_idx}", cell))
        for where, text in cells:
            if "@S" not in text:
                continue
            scan = parse_markers(text)
            for broken in scan.broken:
                blockers.append(
                    {
                        "code": "source-marker",
                        "reason": f"{where}, {broken}: that marker is not readable.",
                    }
                )
            for span in scan.spans:
                for item in span.items:
                    count = short_counts.get(item.source_id, 0)
                    if count != 1:
                        detail = (
                            "that source id is on more than one source."
                            if count > 1
                            else "that source is not on the list."
                        )
                        blockers.append(
                            {
                                "code": "not-in-sources",
                                "reason": f"{where}, {span.raw}: {detail}",
                            }
                        )
                        continue
                    matched = by_short_id.get(item.source_id)
                    if matched is not None and is_retracted_source(matched):
                        blockers.append(
                            {
                                "code": "retracted-source",
                                "reason": (
                                    f"{where}, {span.raw}: that source has been retracted and cannot be cited."
                                ),
                            }
                        )
                        continue
                    used.add(item.source_id)
                    if item.page and not page_printed_for_id(
                        item.source_id, item.page, sources, essay_id or None
                    ):
                        blockers.append(
                            {
                                "code": "not-in-sources",
                                "reason": (
                                    f"{where}, {span.raw}: that page is not printed in the opened file."
                                ),
                            }
                        )
    return used


def inspect_pack(
    essay_id: str,
    pack: object,
    *,
    hydration: Any = None,
) -> dict[str, Any]:
    blockers: list[dict[str, str]] = []
    notes: list[dict[str, str]] = []
    if not isinstance(pack, dict):
        return _empty(
            blockers=[
                {
                    "code": "draft",
                    "reason": "The draft was not sent in a form I can read.",
                }
            ]
        )
    pack_id = pack.get("essay_id")
    module = module_code(essay_id) if isinstance(essay_id, str) else essay_id
    if pack_id not in (None, essay_id, module):
        blockers.append(
            {
                "code": "cross-essay",
                "reason": "draft essay_id does not match this essay. Drafts are not mixed.",
            }
        )

    for key in blocked_identity_keys(essay_id, pack):
        blockers.append(
            {
                "code": "student",
                "reason": f"{key} is not written. Do not put a student name or number on the work.",
            }
        )
    output = pack.get("format", "docx")
    if output != "docx":
        blockers.append(
            {"code": "word-only", "reason": "Word .docx is the only output. PDF is refused."}
        )
    if pack.get("referencing") != STYLE_ID:
        blockers.append(
            {
                "code": "referencing",
                "reason": "referencing must be harvard. The tool does not guess another style.",
            }
        )
    title = pack.get("title")
    if not isinstance(title, str) or not title.strip():
        blockers.append({"code": "draft", "reason": "title is required"})
    sections = pack.get("sections")
    if not isinstance(sections, list) or not sections:
        blockers.append({"code": "draft", "reason": "sections must be a non-empty list"})
        sections = []
    clean_sections: list[dict[str, str]] = []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            blockers.append(
                {
                    "code": "draft",
                    "reason": "One section of the draft was not sent in a form I can read.",
                }
            )
            continue
        heading = section.get("heading")
        body = section.get("body")
        paragraphs = section.get("paragraphs")
        if not isinstance(heading, str) or not heading.strip():
            blockers.append({"code": "draft", "reason": f"sections[{index}].heading is required"})
            heading = ""
        body_text = body.strip() if isinstance(body, str) and body.strip() else ""
        para_items: list[str] | None = (
            [item.strip() for item in paragraphs if item.strip()]
            if isinstance(paragraphs, list) and all(isinstance(item, str) for item in paragraphs)
            else None
        )
        has_paragraphs = bool(para_items)
        if body_text and para_items:
            blockers.append(
                {
                    "code": "draft",
                    "reason": f"sections[{index}] must not supply both body and paragraphs",
                }
            )
            section_body = f"{body_text}\n\n" + "\n\n".join(para_items)
        elif isinstance(body, str) and (body_text or not has_paragraphs):
            section_body = body
        elif para_items is not None:
            section_body = "\n\n".join(para_items)
        else:
            blockers.append({"code": "draft", "reason": f"sections[{index}].body must be text"})
            section_body = ""
        clean_sections.append({"heading": heading.strip(), "body": section_body})
    for reason in named_heading_issues(
        essay_id,
        [section["heading"] for section in clean_sections],
    ):
        blockers.append({"code": "named-parts", "reason": reason})
    genre_blocker = check_genre(
        essay_id,
        pack,
        [section["heading"] for section in clean_sections],
    )
    if genre_blocker:
        blockers.append(genre_blocker)

    active_hydration = (
        hydration
        if isinstance(hydration, WordHydration)
        else (current_word_hydration(essay_id) or WordHydration(essay_id=essay_id))
    )
    state = load_state(essay_id)
    allowed, research_digests = research_index(state)
    if active_hydration.written is None:
        active_hydration.written = bool(essay_id) and list_written(essay_id)
    written_sources = bool(essay_id) and bool(active_hydration.written)
    raw_sources: object = pack.get("sources")
    if raw_sources is None and written_sources:
        raw_sources = _saved_pack_sources(essay_id, allowed, hydration=active_hydration)
    elif isinstance(raw_sources, list) and raw_sources and written_sources:
        raw_sources = _merge_cited_saved_sources(
            essay_id, pack, clean_sections, raw_sources, allowed, hydration=active_hydration
        )
    sources, source_issues = gather_sources(essay_id, raw_sources)
    blockers.extend(source_issues)
    sources = complete_citation_sources(sources, allowed)
    clean_sections = without_surname_stub_lists(clean_sections, sources)
    clean_sections = [
        {
            "heading": section["heading"],
            "body": section["body"],
        }
        for section in clean_sections
    ]
    if research_digests["summary"] is None and research_digests["full"] is None:
        blockers.append(
            {
                "code": "research",
                "reason": "Confirm research for this essay before validating a draft.",
            }
        )
    for source in sources:
        prior = allowed.get(source["locator"])
        if is_retracted_source(source) or (prior is not None and is_retracted_source(prior)):
            label = str(source.get("title") or source.get("doi") or source["locator"])
            blockers.append(
                {
                    "code": "retracted-source",
                    "reason": (
                        f"{label} has been retracted and cannot be used in this essay. "
                        "Remove it from the sources and draft."
                    ),
                }
            )
        if prior is None:
            blockers.append(
                {
                    "code": "research",
                    "reason": (
                        f"{source['locator']} was not in the confirmed research. "
                        "Confirm a new research draft before this source can enter the draft."
                    ),
                }
            )
            continue
        if prior.get("sha256") != source.get("sha256"):
            blockers.append(
                {
                    "code": "sources-changed",
                    "reason": f"{source['locator']} changed after research was confirmed. Research again.",
                }
            )
        prior_id = prior.get("id")
        if (
            not written_sources
            and isinstance(prior_id, str)
            and prior_id.strip()
            and isinstance(source.get("id"), str)
            and source["id"].strip()
            and prior_id.strip() != source["id"].strip()
            and not saved_source_id(essay_id, source["locator"])
        ):
            blockers.append(
                {
                    "code": "research",
                    "reason": f"{source['locator']} id does not match the confirmed research record.",
                }
            )
    rules = word_rules_for(essay_id, pack)
    exclude_cites = bool(rules.get("exclude_in_text_citations"))
    if written_sources and active_hydration.saved_entries is None:
        resolve_saved_sources(essay_id, None, hydration=active_hydration)
    by_short_id = (
        _short_id_source_map(essay_id, sources, preloaded_entries=active_hydration.saved_entries)
        if written_sources
        else {}
    )
    if not written_sources:
        for source in sources:
            ident = source.get("short_id")
            if isinstance(ident, str) and ident.strip():
                by_short_id.setdefault(ident.strip(), source)
    figures, figure_blockers = _visuals(pack.get("figures"), sources, "Figure")
    tables, table_blockers = _visuals(pack.get("tables"), sources, "Table")
    blockers.extend(figure_blockers)
    blockers.extend(table_blockers)
    prepared = prepare_draft(
        {"title": title if isinstance(title, str) else "", "sections": clean_sections},
        essay_id=essay_id,
        sources=sources,
        visuals=[*figures, *tables],
        exclude_citations=exclude_cites,
        hydration=active_hydration,
    )
    evaluation = prepared.evaluate(
        word_rules=rules,
        acknowledged=pack.get("word_count_acknowledged") is True,
        default_tolerance=0.10,
    )
    for issue in evaluation.issues:
        blockers.append({"code": issue.code, "reason": issue.reason})
    visual_markers = _check_visual_markers(
        essay_id, [*figures, *tables], sources, by_short_id, blockers
    )
    used_markers = set(evaluation.distinct_ids) | visual_markers
    used_sources = {id(by_short_id[ident]) for ident in used_markers if ident in by_short_id}
    for source in sources:
        if id(source) in used_sources:
            continue
        short_id = str(source.get("short_id") or "").strip()
        if short_id and short_id in used_markers:
            continue
        if (source.get("author") and source.get("year")) or short_id:
            notes.append(
                {
                    "code": "unused-source",
                    "reason": f"{source['id']} is gathered but not used in the body.",
                }
            )
    source_texts = {source["locator"]: load_text_for(source, essay_id) for source in sources}
    active_hydration.source_texts.update(source_texts)
    _lock_claim_excerpts(pack, sources, clean_sections, source_texts, blockers)
    word_verdict = evaluation.word_band or evaluate_word_band(
        rules,
        counted=evaluation.word_count,
        essay_id=essay_id,
        acknowledged=pack.get("word_count_acknowledged") is True,
        exclude_citations=exclude_cites,
        default_tolerance=0.10,
    )
    word_count = _word_gate(pack, word_verdict, blockers, notes, rules)
    cover_report = {
        "title": pack.get("title") or pack.get("assessment"),
        "word_count": word_count,
    }
    for field in missing_title_fields(essay_id, pack, cover_report):
        blockers.append(
            {
                "code": "title-page",
                "reason": (
                    f"The title page is missing the {field}. Supply it. "
                    "It is not invented and it is not taken from a sample."
                ),
            }
        )

    brief_view = before_word(
        essay_id,
        prepared.rendered_sections,
        acknowledged_sections=pack.get("section_words_acknowledged") is True,
        acknowledged_contradiction=pack.get("contradiction_acknowledged") is True,
        acknowledged_simulation=pack.get("simulation_acknowledged") is True,
        exclude_citations=exclude_cites,
        gathered=list(source_texts.values()),
    )
    blockers.extend(brief_view["blockers"])
    notes.extend(brief_view["notes"])
    if clean_sections:
        notes.extend(mark_fit_notes(essay_id, clean_sections, sources))
    parked = decorative_citations("\n".join(section["body"] for section in clean_sections))
    for sentence in parked:
        blockers.append(
            {
                "code": "decorative-citation",
                "reason": (
                    "A citation is parked on a general sentence. "
                    "Tie it to a specific result from a gathered source, or remove it. " + sentence
                ),
            }
        )
    stored_reviews = stored_critical_reviews(essay_id) if essay_id else []
    explicit_review_pack = (
        "critical_reviews" in pack or pack.get("author_from") == "critical-review"
    )
    stored_ids = {row["paper_id"] for row in stored_reviews}
    source_ids = {
        str(source.get("id") or "")
        for source in sources
        if isinstance(source, dict) and source.get("id")
    }
    if stored_reviews or explicit_review_pack:
        active_reviews = stored_reviews if stored_reviews else pack.get("critical_reviews")
        if explicit_review_pack or bool(stored_ids & source_ids):
            blockers.extend(
                first_draft_blockers(
                    sources,
                    active_reviews,
                    pack.get("reopen"),
                )
            )
        blockers.extend(argument_blockers(essay_id, clean_sections, active_reviews))
    if pack.get("voice") == "third-person":
        notes.extend(_voice_notes(clean_sections))
    files = {source["locator"]: source["sha256"] for source in sources}
    references = []
    for source in sources:
        opened_ref = apply_opened_citation_cached(source, essay_id, hydration=active_hydration)
        if not opened_ref.get("year") and source.get("year"):
            opened_ref = dict(opened_ref)
            opened_ref["year"] = source["year"]
        references.append(format_reference(opened_ref).text)
    return {
        "passed": not blockers,
        "blockers": blockers,
        "notes": notes,
        "files": files,
        "sources": sources,
        "sections": clean_sections,
        "word_count": word_count,
        "section_budgets": brief_view["section_budgets"],
        "brief_contradictions": brief_view["brief_contradictions"],
        "safe_default": brief_view["safe_default"],
        "simulation_events": brief_view["simulation_events"],
        "references": references,
        "figures": figures,
        "tables": tables,
        "research": research_digests,
        "title": title.strip() if isinstance(title, str) else "",
        "genre": genre_for(essay_id, pack).get("genre"),
    }


def _empty(**kwargs: Any) -> dict[str, Any]:
    body = {
        "passed": False,
        "blockers": [],
        "notes": [],
        "files": {},
        "sources": [],
        "sections": [],
        "word_count": {"counted": 0, "stated": None, "limit": None, "inside": None},
        "section_budgets": [],
        "brief_contradictions": [],
        "safe_default": None,
        "simulation_events": {"noticed": False},
        "references": [],
        "figures": [],
        "tables": [],
        "research": {"summary": None, "full": None},
        "title": "",
        "genre": None,
    }
    body.update(kwargs)
    return body


def _word_gate(
    pack: dict[str, Any],
    verdict: Any,
    blockers: list[dict[str, str]],
    notes: list[dict[str, str]],
    rules: dict[str, Any],
) -> dict[str, Any]:
    stated = pack.get("stated_word_count")
    stated_value = stated if isinstance(stated, int) else None
    raw_limit = rules.get("limit")
    limit = raw_limit if isinstance(raw_limit, int) and not isinstance(raw_limit, bool) else None
    if verdict.inside is False:
        if verdict.acknowledged or verdict.waived:
            notes.append({"code": "word-count", "reason": verdict.validate_reason})
        else:
            blockers.append({"code": "word-count", "reason": verdict.validate_reason})
    return {
        "counted": verdict.counted,
        "stated": stated_value,
        "limit": limit,
        "low": verdict.low,
        "high": verdict.high,
        "inside": verdict.inside,
    }


def _excerpt_text(item: object) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        raw = item.get("excerpt")
        if not isinstance(raw, str) or not raw.strip():
            raw = item.get("quote")
        if isinstance(raw, str):
            return raw.strip()
    return ""


def _lock_claim_excerpts(
    pack: dict[str, Any],
    sources: list[dict[str, Any]],
    sections: list[dict[str, str]],
    texts: dict[str, str],
    blockers: list[dict[str, str]],
) -> None:
    """A draft body that already has sources waits until each claim excerpt is locked.

    A missing excerpt list is measurement. An excerpt that is not in the file is not in the sources.
    """
    if not sources or not _body_text(sections).strip():
        return
    file_text = "\n".join(texts.values())
    if "excerpts" not in pack:
        quotes = [
            source["quote"]
            for source in sources
            if isinstance(source.get("quote"), str) and source["quote"].strip()
        ]
        if quotes and all(quote in file_text for quote in quotes):
            return
        blockers.append(
            {
                "code": "measurement",
                "reason": (
                    "This draft has gathered sources, and the excerpt list for each claim is missing. "
                    "Lock an excerpt from the file before this draft can continue."
                ),
            }
        )
        return
    excerpts = pack.get("excerpts")
    if not isinstance(excerpts, list) or not excerpts:
        blockers.append(
            {
                "code": "measurement",
                "reason": (
                    "This draft has gathered sources, and the excerpt list for each claim is missing. "
                    "Lock an excerpt from the file before this draft can continue."
                ),
            }
        )
        return
    for index, item in enumerate(excerpts):
        excerpt = _excerpt_text(item)
        if not excerpt:
            blockers.append(
                {
                    "code": "measurement",
                    "reason": f"excerpts[{index}] has no locked excerpt for that claim.",
                }
            )
            continue
        if excerpt not in file_text:
            blockers.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"excerpts[{index}] is not in the gathered file. Do not invent an excerpt."
                    ),
                }
            )


def _voice_notes(sections: list[dict[str, str]]) -> list[dict[str, str]]:

    notes = []
    pattern = re.compile(r"\b(I|we|my|our|me)\b")
    for section in sections:
        body = re.sub(r"[\"“][^\"”]*[\"”]", " ", section["body"])
        if pattern.search(body):
            notes.append(
                {
                    "code": "voice",
                    "reason": f"{section['heading'] or 'section'} uses a first-person word. The draft asked for third person.",
                }
            )
    return notes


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


def _table_structure(
    item: dict[str, Any], index: int
) -> tuple[list[str] | None, list[list[str]] | None, str | None]:
    """Validate optional structured table headers and rows on a table entry."""
    return validate_table_grid(item.get("headers"), item.get("rows"), table_index=index)


def _visuals(
    items: object, sources: list[dict[str, Any]], kind: str
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if items is None:
        return [], []
    if not isinstance(items, list):
        return [], [{"code": "draft", "reason": f"{kind.lower()}s must be a list"}]
    by_id = {source["id"]: source for source in sources}
    visuals: list[dict[str, Any]] = []
    blockers: list[dict[str, str]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            blockers.append(
                {
                    "code": "draft",
                    "reason": f"One {kind.lower()} in the draft was not sent in a form I can read.",
                }
            )
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            blockers.append(
                {"code": "draft", "reason": f"{kind.lower()}s[{index}].title is required"}
            )
            title = ""
        source = by_id.get(item.get("source_id"))
        if source is None:
            blockers.append(
                {
                    "code": "not-in-sources",
                    "reason": f"{kind} {index + 1} has no gathered source_id.",
                }
            )
            continue
        line = figure_source_line(source)
        if line is None:
            blockers.append(
                {
                    "code": "not-in-sources",
                    "reason": f"{kind} {index + 1} needs a gathered author. A URL is not a figure or table source.",
                }
            )
            continue
        headers: list[str] | None = None
        rows: list[list[str]] | None = None
        if kind == "Table":
            headers, rows, grid_error = _table_structure(item, index)
            if grid_error is not None:
                blockers.append({"code": "draft", "reason": grid_error})
                continue
        number = item.get("number", index + 1)
        entry: dict[str, Any] = {
            "label": f"{kind} {number}. {title.strip()}",
            "source_line": line,
        }
        if headers is not None:
            entry["headers"] = headers
        if rows is not None:
            entry["rows"] = rows
        visuals.append(entry)
    return visuals, blockers


def pack_assignment_text(pack: dict[str, Any]) -> str:
    """Title, format words, target band, and section text the assignment requirements can see."""
    parts: list[str] = []
    for key in ("title", "assessment", "genre", "target_band"):
        value = pack.get(key)
        if isinstance(value, str):
            parts.append(value)
    sections = pack.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            heading = section.get("heading")
            body = section.get("body")
            if isinstance(heading, str):
                parts.append(heading)
            if isinstance(body, str):
                parts.append(body)
    return "\n".join(parts)


def _resolve_pending_validate_draft(
    essay_id: str,
    preview_fingerprint: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Load the pending validate preview draft from disk, strictly verifying fingerprint/status."""
    if preview_fingerprint is not None:
        fp = preview_fingerprint.strip() if isinstance(preview_fingerprint, str) else ""
        record = load_draft_by_digest(essay_id, TOOL, fp) if fp else None
    else:
        record = latest_draft(essay_id, TOOL, include_consumed=True)
    if record is None or record.get("consumed") is True:
        return None, speak(
            refuse(
                "preview",
                NO_MATCHING_DRAFT,
                step=SAVE,
                next="Ask me to show the draft again, then save.",
            )
        )
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("essay_id") not in (None, essay_id):
        return None, speak(
            refuse(
                "preview",
                NO_MATCHING_DRAFT,
                step=SAVE,
                next="Ask me to show the draft again, then save.",
            )
        )
    pack = payload.get("pack")
    if not isinstance(pack, dict):
        return None, speak(
            refuse(
                "preview",
                NO_MATCHING_DRAFT,
                step=SAVE,
                next="Ask me to show the draft again, then save.",
            )
        )
    return copy.deepcopy(pack), None


@guard_damaged_records
def essay_pack_validate(
    essay_id: str,
    draft: dict[str, Any] | None = None,
    step: str | None = None,
    previewFingerprint: str | None = None,
    use_saved_draft: bool = False,
) -> dict[str, Any]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then validate the draft again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(_work_dir(essay_id))
    if blocked:
        return blocked
    if step == SAVE and (draft is None or use_saved_draft):
        loaded_draft, refusal = _resolve_pending_validate_draft(essay_id, previewFingerprint)
        if refusal is not None:
            return refusal
        draft = loaded_draft
    if not isinstance(draft, dict):
        return refuse(
            "draft",
            "The draft was not sent in a form I can read.",
            next="Send the draft again.",
        )

    written = list_written(essay_id)
    listed_entries = load_citation_list(essay_id)["entries"] if written else []
    saved_sources = writer_sources_lines(essay_id) if written else []
    marker_issue = check_writer(
        draft,
        listed_entries,
        require_known_ids=written,
        forbid_author_year=written,
    )
    if marker_issue is not None:
        extra: dict[str, Any] = {
            "wrote": False,
            "stored": False,
            "found": list(marker_issue.found),
        }
        if saved_sources:
            extra["saved_sources"] = saved_sources
        return speak(
            refuse(
                marker_issue.code,
                marker_issue.reason,
                next=marker_issue_next(marker_issue.code, action="validate the draft again"),
                **extra,
            )
        )

    blocked_gate = accept_draft(essay_id, pack_assignment_text(draft))
    if blocked_gate:
        if saved_sources:
            blocked_gate["saved_sources"] = saved_sources
        return blocked_gate
    report = inspect_pack(essay_id, draft)
    hard = [
        item
        for item in report["blockers"]
        if item["code"]
        in {"not-in-sources", "cross-essay", "measurement", CRITICAL_REVIEW, ARGUMENT}
    ]
    payload = {"essay_id": essay_id, "pack": draft}
    fingerprint = {"files": report["files"], "research": report["research"]}
    identity = pack_identity(essay_id, draft)
    body: dict[str, Any] = {
        "ok": not hard,
        "passed": report["passed"],
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "pack_digest": identity,
        "blockers": report["blockers"],
        "notes": report["notes"],
        "word_count": report["word_count"],
        "section_budgets": report.get("section_budgets") or [],
        "brief_contradictions": report.get("brief_contradictions") or [],
        "safe_default": report.get("safe_default"),
        "simulation_events": report.get("simulation_events") or {"noticed": False},
        "references": report["references"],
        "sources": report.get("sources") or [],
        "figures": report["figures"],
        "tables": report["tables"],
        "research": report["research"],
        "referencing": STYLE_ID,
        "same_arguments_required": True,
    }
    if saved_sources:
        body["saved_sources"] = saved_sources

    draft_sources = draft.get("sources")
    gate_pack = (
        {**draft, "sources": report["sources"]}
        if written
        and report.get("sources")
        and (
            draft_sources is None
            or (isinstance(draft_sources, list) and len(report["sources"]) > len(draft_sources))
        )
        else draft
    )
    failed = failed_gate_summaries(evaluate_gates(essay_id, gate_pack))
    if failed:
        body["failed_gates"] = failed
    if hard:
        # The host's pack is kept as this door's draft. It is not stored, and
        # the accepted-length field is not written onto the sequence.
        save_draft(essay_id, TOOL, payload, fingerprint)
        body["refused"] = hard[0]["code"]
        body["reason"] = hard[0]["reason"]
        body["invent_forbid"] = (
            "refuse" if any(item["code"] == "not-in-sources" for item in hard) else "pass"
        )
        return speak(body)
    if step == PREVIEW:
        draft_digest = save_draft(essay_id, TOOL, payload, fingerprint)
        body["digest"] = draft_digest
        body["previewFingerprint"] = draft_digest
        body["ok"] = True
        body["next"] = (
            "Say yes to keep this step. If this draft changed, ask me to show it again before saving."
        )
        return speak(body)
    if previewFingerprint is not None:
        caller_fp = previewFingerprint.strip() if isinstance(previewFingerprint, str) else ""
        if caller_fp != digest(payload):
            return speak(
                refuse(
                    "preview",
                    NO_MATCHING_DRAFT,
                    step=SAVE,
                    pack_digest=identity,
                    next="Ask me to show the draft again, then save.",
                )
            )
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["pack_digest"] = identity
        return speak(ready)
    with state_lock(essay_id):
        state = load_state(essay_id)
        state["validations"][identity] = {
            "ok": report["passed"],
            "blockers": report["blockers"],
            "notes": report["notes"],
            "files": report["files"],
            "research": report["research"],
            "word_count": report["word_count"],
            "confirmed_at": now(),
            "pack_digest": identity,
        }
        save_state(essay_id, state)

    snapshot_after_pack_validate(essay_id, draft)
    consume_draft(essay_id, TOOL, payload)
    body["stored"] = True
    body["ok"] = True
    body["recorded_pass"] = report["passed"]
    body["digest"] = ready["digest"]
    body["next"] = (
        "Validation is recorded. Word can be drafted only for this same draft."
        if report["passed"]
        else "Validation is recorded as not passed. Word will not be written until the blockers are gone."
    )
    return speak(body)


def missing_title_fields(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any] | None = None,
) -> list[str]:
    """Required title-page fields the pack does not carry. Nothing is invented."""

    if report is None:
        report = {
            "title": pack.get("title") or pack.get("assessment"),
            "word_count": {},
        }
    return missing_cover_fields(essay_id, pack, report)


def named_heading_issues(essay_id: str, headings: list[str]) -> list[str]:
    """Word headings against the names on the assignment record."""

    if scheme_section_titles(mark_scheme_text(essay_id)):
        return []
    record = read_assignment(essay_id)
    if record.get("mapped") is False:
        return []
    names = [
        cleaned
        for name in (record.get("named_entries") or [])
        if isinstance(name, str) and (cleaned := clean_part_name(name))
    ]
    if not names:
        return []
    clean = [
        heading.strip() for heading in headings if isinstance(heading, str) and heading.strip()
    ]
    is_report = record.get("named_parts_source") == "report"
    comparable = (
        [REPORT_HEADING_PREFIX_RE.sub("", heading).strip() for heading in clean]
        if is_report
        else clean
    )
    shown = "; ".join(names)
    if any(GENERIC_HEADING_RE.fullmatch(heading) for heading in comparable):
        if is_report:
            return [
                f"The brief names these parts: {shown}. Use those report section names instead."
            ]
        return [f"The brief names these parts: {shown}. Entry numbers are not those names."]
    if [heading.casefold() for heading in comparable] != [name.casefold() for name in names]:
        if is_report:
            return [
                f"The report headings are the sections the brief names, in that order: {shown}."
            ]
        return [f"The headings are the parts the brief names, in that order: {shown}."]
    return []


def word_contract_refusal(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Word refuses a missing required field, generic headings, or an unmapped type."""

    record = read_assignment(essay_id)
    if record.get("active") is True and record.get("mapped") is False:
        return refuse(
            "brief-mapping",
            str(record.get("reason") or UNMAPPED_REASON),
            next="Check the assignment brief format or ask to map this task type, then try again.",
            wrote=False,
        )
    if report is None:
        report = inspect_pack(essay_id, pack)
    missing = missing_title_fields(essay_id, pack, report)
    if missing:
        if len(missing) == 1:
            reason = (
                f"The title page is missing the {missing[0]}. Supply it. "
                "It is not invented and it is not taken from a sample."
            )
        else:
            shown = ", ".join(missing)
            reason = (
                f"The title page is missing the {shown}. Supply them. "
                "They are not invented and they are not taken from a sample."
            )
        return refuse(
            "title-page",
            reason,
            next="Provide the missing title-page details in this chat, then try again.",
            missing_fields=missing,
            wrote=False,
        )
    headings: list[str] = []
    sections = pack.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if isinstance(section, dict) and isinstance(section.get("heading"), str):
                headings.append(section["heading"])
    issues = named_heading_issues(essay_id, headings)
    if issues:
        return refuse(
            "named-parts",
            issues[0],
            next=(
                "Match the section headings to the parts named in the assignment brief, "
                "then try again."
            ),
            wrote=False,
        )
    return None
