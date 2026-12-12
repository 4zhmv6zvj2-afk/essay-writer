"""Pack checks before Word. Draft shows the issues; confirm records them."""

from __future__ import annotations

import copy
import re
from typing import Any

from essay_writer.brief.brief_checks import check_genre, genre_for, word_rules_for
from essay_writer.brief.cover_spec import blocked_identity_keys
from essay_writer.brief.programme import STYLE_ID
from essay_writer.citations.cite_open import apply_opened_citation
from essay_writer.citations.harvard import format_reference
from essay_writer.citations.not_in_sources import gather_sources, load_text_for
from essay_writer.citations.textutil import (
    complete_citation_sources,
    figure_source_line,
    without_surname_stub_lists,
)
from essay_writer.student_voice import speak
from essay_writer.word.draft_from_review import (
    ARGUMENT,
    CRITICAL_REVIEW,
    argument_blockers,
    first_draft_blockers,
    stored_critical_reviews,
)
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    latest_draft,
    load_draft_by_digest,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.fingerprint import digest
from essay_writer.workspace.known_paths import guard_write_door
from essay_writer.workspace.paths import module_code, sequence_write_error
from essay_writer.workspace.paths import work_dir as _work_dir
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state

TOOL = "essay_draft_validate"


def pack_identity(essay_id: str, pack: dict[str, Any]) -> str:
    return digest({"essay_id": essay_id, "pack": pack})


def research_index(
    state: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str | None]]:
    allowed: dict[str, dict[str, Any]] = {}
    digests: dict[str, str | None] = {"summary": None, "full": None}
    for depth in ("summary", "full"):
        record = (state.get("research") or {}).get(depth)
        if not isinstance(record, dict):
            continue
        digests[depth] = record.get("digest")
        for source in record.get("sources") or []:
            if isinstance(source, dict) and source.get("locator"):
                allowed[source["locator"]] = source
    return allowed, digests


def _body_text(sections: list[dict[str, str]]) -> str:
    return "\n".join(section["body"] for section in sections)


def _strip_citations(sentence: str) -> str:
    from essay_writer.citations.writer_markers import mask_markers

    return re.sub(r"\([^)]*\)", " ", mask_markers(sentence))


def _short_id_source_map(essay_id: str, sources: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map saved short ids in sources.json to matching gathered pack sources."""
    if not essay_id:
        return {}
    from essay_writer.research.saved_sources import list_written, load_citation_list
    from essay_writer.research.sources import same_source

    if not list_written(essay_id):
        return {}
    mapping: dict[str, dict[str, Any]] = {}
    for entry in load_citation_list(essay_id).get("entries") or []:
        if not isinstance(entry, dict):
            continue
        short_id = entry.get("short_id")
        if not isinstance(short_id, str) or not short_id.strip():
            continue
        key = short_id.strip()
        for source in sources:
            entry_id = str(entry.get("source_id") or "").strip()
            src_id = str(source.get("id") or "").strip()
            entry_loc = str(entry.get("locator") or "").strip()
            src_loc = str(source.get("locator") or "").strip()
            if (
                (entry_id and src_id and entry_id == src_id)
                or (entry_loc and src_loc and entry_loc == src_loc)
                or same_source(entry, source)
            ):
                mapping[key] = source
                break
    return mapping


def _cited_sentences(
    body: str,
    forms: set[str] | None = None,
    by_short_id: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    from essay_writer.citations.textutil import sentences
    from essay_writer.citations.writer_markers import marker_ids

    if not by_short_id:
        return []
    found: list[str] = []
    for chunk in sentences(body):
        if any(ident in by_short_id for ident in marker_ids(chunk)):
            found.append(chunk.strip())
    return found


def inspect_pack(essay_id: str, pack: object) -> dict[str, Any]:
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
    from essay_writer.brief.brief_contract import named_heading_issues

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
    sources, source_issues = gather_sources(essay_id, pack.get("sources"))
    blockers.extend(source_issues)
    state = load_state(essay_id)
    allowed, research_digests = research_index(state)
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
                "reason": "Confirm research for this essay before validating a pack.",
            }
        )
    from essay_writer.research.saved_sources import list_written, saved_source_id
    from essay_writer.research.sources import is_retracted_source

    written_sources = bool(essay_id) and list_written(essay_id)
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
                        "Confirm a new research draft before this source can enter the pack."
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
    from essay_writer.word.draft_record import (
        check_record_citations,
        record_from_pack,
        render_marker_text,
        resolve_saved_sources,
    )

    rules = word_rules_for(essay_id, pack)
    exclude_cites = bool(rules.get("exclude_in_text_citations"))
    by_short_id = _short_id_source_map(essay_id, sources) if written_sources else {}
    if not written_sources:
        for source in sources:
            ident = source.get("short_id")
            if isinstance(ident, str) and ident.strip():
                by_short_id.setdefault(ident.strip(), source)
    saved_sources = resolve_saved_sources(essay_id, sources)
    record = record_from_pack(
        {"title": title if isinstance(title, str) else "", "sections": clean_sections}
    )
    cite_check = check_record_citations(
        record,
        saved_sources,
        essay_id=essay_id,
        exclude_citations=exclude_cites,
    )
    for issue in cite_check["issues"]:
        blockers.append({"code": issue["code"], "reason": issue["reason"]})
    used_markers = set(cite_check["distinct_ids"])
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
    source_texts = {source["locator"]: load_text_for(source) for source in sources}
    _lock_claim_excerpts(pack, sources, clean_sections, source_texts, blockers)
    figures, figure_blockers = _visuals(pack.get("figures"), sources, "Figure")
    tables, table_blockers = _visuals(pack.get("tables"), sources, "Table")
    blockers.extend(figure_blockers)
    blockers.extend(table_blockers)
    counted = cite_check["word_count"]
    word_count = _word_gate(pack, counted, blockers, notes, rules, essay_id)
    from essay_writer.brief.brief_contract import missing_title_fields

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
    from essay_writer.brief.brief_checks import before_word, decorative_citations

    exclude_citations = bool(rules.get("exclude_in_text_citations"))
    brief_sections = [
        {
            "heading": section["heading"],
            "body": (
                render_marker_text(section["body"], saved_sources)
                if not exclude_citations and "@S" in section["body"]
                else section["body"]
            ),
        }
        for section in clean_sections
    ]
    brief_view = before_word(
        essay_id,
        brief_sections,
        acknowledged_sections=pack.get("section_words_acknowledged") is True,
        acknowledged_contradiction=pack.get("contradiction_acknowledged") is True,
        acknowledged_simulation=pack.get("simulation_acknowledged") is True,
        exclude_citations=exclude_citations,
        gathered=list(source_texts.values()),
    )
    blockers.extend(brief_view["blockers"])
    notes.extend(brief_view["notes"])
    if clean_sections:
        from essay_writer.brief.mark_scheme_fit import mark_fit_notes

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
    references = [format_reference(apply_opened_citation(source)).text for source in sources]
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
    counted: int,
    blockers: list[dict[str, str]],
    notes: list[dict[str, str]],
    rules: dict[str, Any],
    essay_id: str = "",
) -> dict[str, Any]:
    from essay_writer.word.rewrite_baseline import band_edges

    stated = pack.get("stated_word_count")
    stated_value = stated if isinstance(stated, int) else None
    limit = rules.get("limit") if isinstance(rules.get("limit"), int) else None
    tolerance = rules.get("tolerance", 0.10)
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool):
        tolerance = 0.10
    low, high = band_edges(rules)
    if (low is None or high is None) and limit is not None:
        low = int(limit * (1 - float(tolerance)))
        high = int(limit * (1 + float(tolerance)))
    inside = None
    if low is not None and high is not None:
        inside = low <= counted <= high
        if not inside:
            waived = False
            if (
                essay_id
                and high is not None
                and counted > high
                and pack.get("word_count_acknowledged") is not True
            ):
                from essay_writer.word.rewrite_baseline import (
                    rewrite_vs_opened_word,
                    stricter_invented_max,
                )

                if stricter_invented_max(essay_id, rules, high=high) is not None:
                    decision = rewrite_vs_opened_word(
                        essay_id,
                        "",
                        rules,
                        counted=counted,
                        high=high,
                        counter="words",
                        exclude_citations=bool(rules.get("exclude_in_text_citations")),
                    )
                    waived = bool(decision["waive_word"] and not decision["document_still_fails"])
            if pack.get("word_count_acknowledged") is True:
                notes.append(
                    {
                        "code": "word-count",
                        "reason": "Word count sits outside the declared band. A person acknowledged that.",
                    }
                )
            elif waived:
                notes.append(
                    {
                        "code": "word-count",
                        "reason": "The opened Word file already exceeds this invented band.",
                    }
                )
            else:
                blockers.append(
                    {
                        "code": "word-count",
                        "reason": (
                            f"This draft is {counted} words. The brief allows {low}–{high}. "
                            "Shorten it, or tell me you accept this length."
                        ),
                    }
                )
    return {
        "counted": counted,
        "stated": stated_value,
        "limit": limit,
        "low": low,
        "high": high,
        "inside": inside,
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
    import re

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


def _table_structure(
    item: dict[str, Any], index: int
) -> tuple[list[str] | None, list[list[str]] | None, str | None]:
    """Validate optional structured table headers and rows on a table entry."""
    raw_headers = item.get("headers")
    raw_rows = item.get("rows")
    if raw_headers is None and raw_rows is None:
        return None, None, None
    clean_headers: list[str] | None = None
    if raw_headers is not None:
        if (
            not isinstance(raw_headers, list)
            or not raw_headers
            or not all(isinstance(cell, str) for cell in raw_headers)
            or not any(cell.strip() for cell in raw_headers)
        ):
            return (
                None,
                None,
                f"tables[{index}].headers must be a non-empty list of text cells.",
            )
        clean_headers = [cell.strip() for cell in raw_headers]
    clean_rows: list[list[str]] | None = None
    if raw_rows is not None:
        if not isinstance(raw_rows, list) or not raw_rows:
            return (
                None,
                None,
                f"tables[{index}].rows must be a non-empty list of rows.",
            )
        expected_cols = len(clean_headers) if clean_headers is not None else None
        clean_rows = []
        for row_idx, row in enumerate(raw_rows):
            if (
                not isinstance(row, list)
                or not row
                or not all(isinstance(cell, str) for cell in row)
            ):
                return (
                    None,
                    None,
                    f"tables[{index}].rows[{row_idx}] must be a non-empty list of text cells.",
                )
            if expected_cols is None:
                expected_cols = len(row)
            elif len(row) != expected_cols:
                return (
                    None,
                    None,
                    f"tables[{index}].rows[{row_idx}] has {len(row)} cells; expected {expected_cols}.",
                )
            clean_rows.append([cell.strip() for cell in row])
    return clean_headers, clean_rows, None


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


def _pack_assignment_text(pack: dict[str, Any]) -> str:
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
        return refuse("essay-id", id_error)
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
    from essay_writer.citations.writer_markers import check_writer_pack
    from essay_writer.research.saved_sources import (
        list_written,
        load_citation_list,
        writer_sources_lines,
    )

    written = list_written(essay_id)
    listed_entries = load_citation_list(essay_id)["entries"] if written else []
    saved_sources = writer_sources_lines(essay_id) if written else []
    marker_issue = check_writer_pack(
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
        return speak(refuse(marker_issue.code, marker_issue.reason, **extra))
    from essay_writer.specialists.writer import accept_draft

    blocked_gate = accept_draft(essay_id, _pack_assignment_text(draft))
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
    from essay_writer.word.gates import evaluate_gates, failed_gate_summaries

    failed = failed_gate_summaries(evaluate_gates(essay_id, draft))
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
    from essay_writer.diagnostics.pack_backup import snapshot_after_pack_validate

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
