"""Research summary and full research. Draft, then confirm. not in the sources."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import ask_content_words, ask_word_in_text
from essay_writer.citations.annotation_prose import annotation_notes, review_markdowns
from essay_writer.citations.cite_open import read_gathered_text
from essay_writer.citations.not_in_sources import (
    check_claims,
    gather_sources,
    load_text_for,
    lookup_kept,
)
from essay_writer.citations.textutil import fold_name
from essay_writer.research.resolvers import enrich_sources, field_provenance, find_opposing_point
from essay_writer.research.saved_sources import abstract_lookup_fields, same_lookup_value
from essay_writer.research.sources import canonical_doi
from essay_writer.student_voice import say
from essay_writer.word.essay_draft import ship_4a, ship_4b
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    DraftRecord,
    card_digest,
    confirm_ready,
    consume_draft,
    load_draft_by_digest,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.files import material_locators
from essay_writer.workspace.fingerprint import digest, file_sha256
from essay_writer.workspace.known_paths import guard_write_door
from essay_writer.workspace.paths import (
    confine,
    local_pack_names,
    locator_target,
    sequence_write_error,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state, state_lock

SUMMARY = "essay_research_summary"
FULL = "essay_research_full"
GAP_FIELDS = ("pages", "doi", "accessed")
CLARIFY_KEYS = ("objective", "background", "issues", "guidance")
GATHERED_SET_CODE = "gathered-set"
_SPACE = re.compile(r"\s+")
_TITLE_TOKEN = re.compile(r"[a-z0-9]+|&")
_WORD_TOKEN = re.compile(r"[a-z0-9]+")
_ENTRY_TIE_IGNORE = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "june",
        "july",
        "august",
        "september",
        "sept",
        "october",
        "november",
        "december",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "entry",
        "entries",
        "week",
        "weeks",
        "session",
        "sessions",
        "workshop",
        "workshops",
        "seminar",
        "seminars",
        "lecture",
        "lectures",
        "day",
        "days",
        "date",
        "dates",
        "month",
        "months",
        "year",
        "years",
        "part",
        "parts",
        "section",
        "sections",
        "occasion",
        "occasions",
        "initial",
        "follow",
        "follow-up",
        "final",
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "decision",
        "decisions",
    }
)


def _title_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFC", fold_name(value))
    return _TITLE_TOKEN.findall(normalized.casefold())


def _reconcilable_title(claimed: str, remembered: str) -> bool:
    """True when claimed and remembered differ only in casing or harmless punctuation."""
    left = _title_tokens(claimed)
    right = _title_tokens(remembered)
    return bool(left) and left == right


def _doi_lookup_title(essay_id: str, raw_doi: str | None, locator: str) -> str | None:
    """Stored lookup title for a canonical DOI verified in the gathered file text."""
    target = canonical_doi(raw_doi)
    if not essay_id or not target:
        return None
    try:
        _kind, path = locator_target(essay_id, locator)
    except ValueError:
        return None
    if path is None or not path.is_file():
        return None
    try:
        folded_text = read_gathered_text(path, essay_id).casefold()
    except ValueError:
        return None
    if target not in folded_text:
        return None
    search_path = work_dir(essay_id) / "search-results.json"
    if search_path.is_file():
        try:
            stored = json.loads(search_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stored = None
        if isinstance(stored, dict):
            for key in ("pdf_files", "abstract_files"):
                rows = stored.get(key)
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if canonical_doi(row.get("doi")) != target:
                        continue
                    title = row.get("title")
                    if isinstance(title, str) and title.strip():
                        return title.strip()
    research_state = load_state(essay_id).get("research") or {}
    if isinstance(research_state, dict):
        for depth in ("full", "summary"):
            record = research_state.get(depth)
            if not isinstance(record, dict):
                continue
            for prior in record.get("sources") or ():
                if not isinstance(prior, dict):
                    continue
                if canonical_doi(prior.get("doi")) != target:
                    continue
                provenance = prior.get("field_sources")
                if isinstance(provenance, dict) and provenance.get("title") == "lookup":
                    title = prior.get("title")
                    if isinstance(title, str) and title.strip():
                        return title.strip()
    return None


def _reconcile_verified_lookup_sources(
    essay_id: str,
    sources: list[Any] | None,
) -> list[Any] | None:
    """Canonicalize harmless title punctuation/casing differences to verified lookup metadata."""
    if not isinstance(sources, list):
        return sources
    reconciled: list[Any] = []
    for raw in sources:
        if not isinstance(raw, dict):
            reconciled.append(raw)
            continue
        locator = raw.get("locator")
        raw_title = raw.get("title")
        if (
            not isinstance(locator, str)
            or not locator.strip()
            or not isinstance(raw_title, str)
            or not raw_title.strip()
        ):
            reconciled.append(raw)
            continue
        locator_key = locator.strip().replace("\\", "/")
        remembered_lookup = lookup_kept(essay_id, locator)
        abstract_kept = abstract_lookup_fields(essay_id, locator_key)
        raw_doi = raw.get("doi")
        raw_doi_text = raw_doi.strip() if isinstance(raw_doi, str) and raw_doi.strip() else None
        remembered_doi = remembered_lookup.get("doi") or abstract_kept.get("doi")
        doi_conflict = bool(
            raw_doi_text
            and remembered_doi
            and canonical_doi(raw_doi_text) != canonical_doi(remembered_doi)
        )
        if doi_conflict:
            reconciled.append(raw)
            continue
        remembered_title = remembered_lookup.get("title") or abstract_kept.get("title")
        if remembered_title is None and raw_doi_text:
            remembered_title = _doi_lookup_title(essay_id, raw_doi_text, locator_key)
        if (
            remembered_title
            and not same_lookup_value("title", raw_title, remembered_title)
            and _reconcilable_title(raw_title, remembered_title)
        ):
            updated = dict(raw)
            updated["title"] = remembered_title
            reconciled.append(updated)
            continue
        reconciled.append(raw)
    return reconciled


def parse_clarify(value: object) -> tuple[dict[str, object] | None, list[str]]:
    if not isinstance(value, dict):
        return None, [
            "clarify_context is required. Give objective, background, issues, and "
            'guidance. Each one is a non-empty answer or {"leave_open": true}. '
            "leave_open is the human's choice and is not filled in by the tool."
        ]
    unknown = sorted(set(value) - set(CLARIFY_KEYS))
    errors: list[str] = []
    if unknown:
        errors.append("unknown clarify_context keys: " + ", ".join(unknown))
    parsed: dict[str, object] = {}
    for key in CLARIFY_KEYS:
        if key not in value:
            errors.append(
                f"{key} is missing. leave_open is not assumed; a person must answer "
                f'or set {key} to {{"leave_open": true}}.'
            )
            continue
        item = value[key]
        if isinstance(item, str) and item.strip():
            parsed[key] = {"answer": item.strip()}
            continue
        if (
            isinstance(item, dict)
            and set(item) == {"leave_open"}
            and item.get("leave_open") is True
        ):
            parsed[key] = {"leave_open": True}
            continue
        if (
            isinstance(item, dict)
            and set(item) == {"answer"}
            and isinstance(item.get("answer"), str)
            and item["answer"].strip()
        ):
            parsed[key] = {"answer": item["answer"].strip()}
            continue
        errors.append(
            f'{key} needs a non-empty answer or {{"leave_open": true}}. '
            "A false or blank leave_open is not an answer."
        )
    if errors:
        return None, errors
    return parsed, []


def _flat_text(text: str) -> str:
    return _SPACE.sub(" ", text.casefold()).strip()


def collapse_same_work(
    sources: list[dict[str, Any]],
    texts: dict[str, str],
) -> tuple[list[dict[str, Any]], set[str]]:
    """Keep the first file when a later file is the same work."""
    kept: list[dict[str, Any]] = []
    seen_text: set[str] = set()
    seen_doi: set[str] = set()
    dropped: set[str] = set()
    for source in sources:
        locator = source.get("locator")
        raw_text = texts.get(locator, "") if isinstance(locator, str) else ""
        text_key = _flat_text(raw_text)
        doi = canonical_doi(source.get("doi"))
        if (text_key and text_key in seen_text) or (doi and doi in seen_doi):
            ident = source.get("id")
            if isinstance(ident, str) and ident.strip():
                dropped.add(ident.strip())
            continue
        if text_key:
            seen_text.add(text_key)
        if doi:
            seen_doi.add(doi)
        kept.append(source)
    return kept, dropped


def _entry_names(record: dict[str, Any]) -> list[str]:
    """Entry names only. A report's named sections are headings, not entries."""
    if record.get("named_parts_source") == "report":
        return []
    names: list[str] = []
    for name in record.get("named_entries") or []:
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


def _annotation_issues(notes: dict[str, str]) -> list[dict[str, str]]:
    seen: dict[str, str] = {}
    issues: list[dict[str, str]] = []
    for source_id, note in notes.items():
        if not isinstance(note, str):
            continue
        key = _flat_text(note)
        if not key:
            continue
        prior = seen.get(key)
        if prior is None:
            seen[key] = source_id
            continue
        issues.append(
            {
                "code": GATHERED_SET_CODE,
                "reason": (
                    f"{prior} and {source_id} use the same annotation paragraph. "
                    "Each kept source needs its own."
                ),
            }
        )
    return issues


def _entry_topic_words(name: str) -> list[str]:
    """Substantive topic words of a named entry, omitting calendar and schedule scaffolding."""
    return [
        word
        for word in ask_content_words(name)
        if len(word) >= 4 and not word.isdigit() and word not in _ENTRY_TIE_IGNORE
    ]


def _match_named_entry(text: str, names: list[str]) -> str | None:
    """Match opened source text to a named entry by verbatim phrase first, then topic word."""
    flat = _flat_text(text)
    if not flat:
        return None
    exact = next((name for name in names if _flat_text(name) in flat), None)
    if exact is not None:
        return exact
    tokens = set(_WORD_TOKEN.findall(flat))
    if not tokens:
        return None
    for name in names:
        topic_words = _entry_topic_words(name)
        if topic_words and any(token.startswith(word) for word in topic_words for token in tokens):
            return name
    return None


def _tie_issues(
    essay_id: str,
    sources: list[dict[str, Any]],
    texts: dict[str, str],
) -> list[dict[str, str]]:
    record = essay_assignment_gate.read_assignment(essay_id)
    if record.get("active") is not True:
        return []
    names = _entry_names(record)
    question = record.get("question")
    ask = question.strip() if isinstance(question, str) and question.strip() else ""
    if names:
        target = "entry"
    elif ask and ask_content_words(ask):
        target = "ask"
    else:
        return []
    issues: list[dict[str, str]] = []
    for source in sources:
        locator = source.get("locator")
        text = texts.get(locator, "") if isinstance(locator, str) else ""
        label = str(source.get("id") or "source")
        if target == "entry":
            match = _match_named_entry(text, names)
            if match is None:
                issues.append(
                    {
                        "code": GATHERED_SET_CODE,
                        "reason": f"{label} is not tied to an entry this assignment names.",
                    }
                )
                continue
            source["tied_to"] = match
            continue
        if not ask_word_in_text(text, ask):
            issues.append(
                {
                    "code": GATHERED_SET_CODE,
                    "reason": f"{label} is not tied to the assignment ask.",
                }
            )
            continue
        source["tied_to"] = ask
    return issues


def gathered_set_issues(
    essay_id: str,
    sources: list[dict[str, Any]],
    texts: dict[str, str],
    notes: dict[str, str],
) -> list[dict[str, str]]:
    """Refuse a shared annotation paragraph or a source with nothing to tie to."""
    issues = _annotation_issues(notes)
    issues.extend(_tie_issues(essay_id, sources, texts))
    return issues


def _gaps_for_sources(sources: list[dict[str, Any]]) -> list[str]:
    return [
        f"{source['id']}: {field} not gathered; left blank"
        for source in sources
        for field in GAP_FIELDS
        if field not in source
    ]


def _topic_error(topic: object) -> str | None:
    if not isinstance(topic, str) or not topic.strip():
        return "topic is required. The tool does not invent the essay question."
    return None


def _door_options(
    essay_id: str,
    packs: list[Any] | None,
    exclude_section_ids: list[Any] | None,
    industry: dict[str, Any] | None,
    host_voice: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Optional research fields, bound to this essay's local store."""
    if packs is None:
        names: list[str] = []
    elif not isinstance(packs, list) or any(
        not isinstance(item, str) or not item.strip() for item in packs
    ):
        return None, refuse(
            "packs",
            "Reference sets must be a list of local reference set names. Do not invent one.",
            next="Send the local reference set names.",
        )
    elif len(packs) > 2:
        return None, refuse(
            "packs",
            "At most two local reference sets. Do not invent extras.",
            next="Keep at most two local reference sets.",
        )
    else:
        allowed = set(local_pack_names(essay_id))
        names = []
        for item in packs:
            name = item.strip().replace("\\", "/")
            if name not in allowed:
                return None, refuse(
                    "packs",
                    f"{name} is not a local reference set for this essay. I do not invent one.",
                    next="Choose a local reference set that already exists for this essay, then try again.",
                )
            names.append(name)
    if exclude_section_ids is None:
        excluded: list[str] = []
    elif not isinstance(exclude_section_ids, list) or any(
        not isinstance(item, str) or not item.strip() for item in exclude_section_ids
    ):
        return None, refuse(
            "exclude",
            "exclude_section_ids must be the section ids a person chose to leave closed.",
            next="Send the section ids you chose to leave closed.",
        )
    else:
        excluded = [item.strip() for item in exclude_section_ids]
    if industry is not None and not isinstance(industry, dict):
        return None, refuse(
            "industry",
            "Industry was not sent in a form I can read. It is not evidence.",
            next="Send industry in a form I can read, or leave it off.",
        )
    try:
        digest({"industry": industry, "host_voice": host_voice})
    except TypeError:
        return None, refuse(
            "host_voice",
            "That extra field is not stored evidence. Leave it off this save.",
            next="Leave out that extra field and try saving again.",
        )
    return {
        "packs": names,
        "exclude_section_ids": excluded,
        "industry": industry,
        "host_voice": host_voice,
    }, None


def _open_named_packs(
    names: list[str], excluded: list[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    opened: list[dict[str, Any]] = []
    skipped: list[str] = []
    banned = set(excluded)
    for name in names:
        if name in banned:
            skipped.append(name)
            continue
        path = workspace_root() / name
        opened.append(
            {
                "name": name,
                "sha256": file_sha256(path),
                "evidence": False,
            }
        )
    return opened, skipped


def _without_dropped(items: list[Any] | None, dropped: set[str], key: str) -> list[Any] | None:
    """Drop rows whose id belonged to a file the gathered-set gate collapsed."""
    if not isinstance(items, list) or not dropped:
        return items
    kept_items: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            ident = item.get(key)
            if isinstance(ident, str) and ident.strip() in dropped:
                continue
        kept_items.append(item)
    return kept_items


def _excluded_sources(sources: list[Any] | None, excluded: list[str]) -> list[dict[str, str]]:
    if not excluded or not sources:
        return []
    banned = set(excluded)
    issues: list[dict[str, str]] = []
    for index, raw in enumerate(sources):
        if not isinstance(raw, dict):
            continue
        locator = raw.get("locator")
        locator_text = locator.strip().replace("\\", "/") if isinstance(locator, str) else ""
        if raw.get("id") in banned or locator_text in banned:
            issues.append(
                {
                    "code": "exclude",
                    "reason": (
                        f"sources[{index}] is in exclude_section_ids. "
                        "A person closed that section, so it is not evidence."
                    ),
                }
            )
    return issues


def _payload(
    essay_id: str,
    topic: str,
    sources: list[Any] | None,
    claims: list[Any] | None,
    depth: str,
    clarify: dict[str, Any] | None,
    options: dict[str, Any],
    reviews: list[Any] | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "essay_id": essay_id,
        "topic": topic.strip(),
        "sources": sources or [],
        "claims": claims or [],
        "depth": depth,
        "packs": options["packs"],
        "exclude_section_ids": options["exclude_section_ids"],
        "industry": options["industry"],
        "host_voice": options["host_voice"],
    }
    if depth == "full":
        payload["clarify_context"] = clarify
        payload["reviews"] = reviews
    return payload


def _surface_refuse(issues: list[dict[str, Any]]) -> dict[str, Any]:
    """One note or review reply. Several codes name every current miss."""
    codes: list[str] = []
    for item in issues:
        code = item.get("code")
        if isinstance(code, str) and code not in codes:
            codes.append(code)
    if len(codes) <= 1:
        code = codes[0] if codes else "not-in-sources"
        return refuse(
            code,
            str(issues[0].get("reason") or ""),
            next="Fix the source issue noted above, then try this research step again.",
            issues=issues,
            invent_forbid="refuse" if code == "not-in-sources" else "pass",
        )
    misses: list[dict[str, Any]] = []
    words: list[str] = []
    for item in issues:
        miss: dict[str, Any] = {"code": item.get("code"), "reason": item.get("reason")}
        item_words = item.get("words")
        if isinstance(item_words, list) and item_words:
            miss["words"] = list(item_words)
            for word in item_words:
                if isinstance(word, str) and word not in words:
                    words.append(word)
        misses.append(miss)
    extra: dict[str, Any] = {
        "issues": issues,
        "misses": misses,
        "invent_forbid": "refuse" if "not-in-sources" in codes else "pass",
    }
    if words:
        extra["words"] = words
    reasons = [str(item.get("reason") or "") for item in issues if item.get("reason")]
    return refuse(
        "misses",
        " ".join(reasons),
        next="Fix the research issues listed above, then try this step again.",
        **extra,
    )


def _batch_refuse(issues: list[dict[str, Any]]) -> dict[str, Any]:
    """Report all collected validation issues together, keeping existing codes and first reason."""
    if any(item.get("code") == "cross-essay" for item in issues):
        code = "cross-essay"
    else:
        code = str(issues[0].get("code") or "not-in-sources")
    has_source_refusal = any(
        item.get("code") in {"not-in-sources", "cross-essay"} for item in issues
    )
    return refuse(
        code,
        str(issues[0].get("reason") or ""),
        next="Fix the source issue noted above, then try this research step again.",
        issues=issues,
        invent_forbid="refuse" if has_source_refusal else "pass",
    )


def _failed_source_stubs(
    essay_id: str,
    sources: list[Any] | None,
    kept: list[dict[str, Any]],
    texts: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str], set[str]]:
    """Readable on-disk stubs for raw sources that failed gather_source, plus unopenable ids."""
    if not isinstance(sources, list):
        return [], {}, set()
    kept_ids = {str(item.get("id") or "") for item in kept}
    kept_locators = {str(item.get("locator") or "").casefold() for item in kept}
    stubs: list[dict[str, Any]] = []
    extra_texts: dict[str, str] = {}
    unopenable_ids: set[str] = set()
    for raw in sources:
        if not isinstance(raw, dict):
            continue
        raw_id = raw.get("id")
        ident = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else ""
        locator = raw.get("locator")
        loc_text = locator.strip().replace("\\", "/") if isinstance(locator, str) else ""
        if (ident and ident in kept_ids) or (loc_text and loc_text.casefold() in kept_locators):
            continue
        origin = raw.get("origin")
        opened_ok = False
        if loc_text and origin in {"upload", "brief", "kb1"}:
            try:
                kind, path = locator_target(essay_id, loc_text)
            except ValueError:
                kind, path = "", None
            origin_matches = (
                (origin == "upload" and kind == "upload")
                or (origin == "brief" and kind == "brief")
                or (origin == "kb1" and kind == "kb1-file")
            )
            if origin_matches and path is not None and path.is_file():
                try:
                    text: str | None = read_gathered_text(path, essay_id)
                except ValueError:
                    text = None
                if text is not None:
                    stub: dict[str, Any] = {
                        "id": ident or loc_text,
                        "origin": origin,
                        "locator": loc_text,
                    }
                    for field in ("author", "year", "title", "doi"):
                        val = raw.get(field)
                        if isinstance(val, str) and val.strip():
                            stub[field] = val.strip()
                    stubs.append(stub)
                    extra_texts[loc_text] = text
                    opened_ok = True
        if not opened_ok and ident:
            unopenable_ids.add(ident)
    return stubs, extra_texts, unopenable_ids


def _prepare(
    essay_id: str,
    topic: str,
    sources: list[Any] | None,
    claims: list[Any] | None,
    options: dict[str, Any],
    reviews: list[Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    excluded_issues = _excluded_sources(sources, options["exclude_section_ids"])
    if excluded_issues:
        return None, refuse(
            "exclude",
            excluded_issues[0]["reason"],
            next="Remove the excluded source from this request, then try again.",
            issues=excluded_issues,
        )
    reconciled_sources = _reconcile_verified_lookup_sources(essay_id, sources)
    kept, issues = gather_sources(essay_id, reconciled_sources)
    texts = {source["locator"]: load_text_for(source) for source in kept}
    if issues:
        stubs, extra_texts, unopenable_ids = _failed_source_stubs(
            essay_id, reconciled_sources, kept, texts
        )
        check_sources = [*kept, *stubs]
        check_texts = {**texts, **extra_texts}
    else:
        unopenable_ids = set()
        check_sources = kept
        check_texts = texts
    issues.extend(check_claims(check_sources, claims, check_texts, essay_id))
    if issues:
        check_sources, dropped_ids = collapse_same_work(check_sources, check_texts)
        notes, note_issues = annotation_notes(check_sources, sources, check_texts)
        issues.extend(note_issues)
        issues.extend(gathered_set_issues(essay_id, check_sources, check_texts, notes))
        check_reviews = _without_dropped(reviews, dropped_ids, "paper_id")
        if isinstance(check_reviews, list) and unopenable_ids:
            check_reviews = [
                item
                for item in check_reviews
                if not (
                    isinstance(item, dict)
                    and isinstance(item.get("paper_id"), str)
                    and item["paper_id"].strip() in unopenable_ids
                )
            ]
        _, review_issues = review_markdowns(check_sources, check_reviews, check_texts)
        issues.extend(review_issues)
        return None, _batch_refuse(issues)
    kept, resolvers_called, _resolver_values = enrich_sources(kept, texts)
    kept, dropped_ids = collapse_same_work(kept, texts)
    claims = _without_dropped(claims, dropped_ids, "source_id")
    notes, note_issues = annotation_notes(kept, sources, texts)
    gate_issues = gathered_set_issues(essay_id, kept, texts, notes)
    reviews = _without_dropped(reviews, dropped_ids, "paper_id")
    papers, review_issues = review_markdowns(kept, reviews, texts)
    batch_issues: list[dict[str, Any]] = [*note_issues, *gate_issues, *review_issues]
    if batch_issues:
        return None, _batch_refuse(batch_issues)
    for source in kept:
        note = notes.get(source["id"])
        if isinstance(note, str) and note.strip():
            source["annotation"] = note.strip()
    opened_set = {source["locator"] for source in kept}
    gaps = _gaps_for_sources(kept)
    grounded_claims: list[dict[str, Any]] = []
    if claims:
        by_id = {source["id"]: source for source in kept}
        for claim in claims:
            source = by_id[claim["source_id"]]
            item = {"source_id": source["id"], "quote": claim["quote"]}
            if claim.get("page") is not None:
                item["page"] = str(claim["page"]).strip()
            grounded_claims.append(item)
    preview = {
        "topic": topic.strip(),
        "opened": [
            {
                "id": source["id"],
                "origin": source["origin"],
                "locator": source["locator"],
                "sha256": source["sha256"],
            }
            for source in kept
        ],
        "not_opened": [
            locator for locator in material_locators(essay_id) if locator not in opened_set
        ],
        "sources": kept,
        "claims": grounded_claims,
        "gaps": gaps,
        "invent_forbid": "pass",
        "referencing": "harvard",
        "resolvers_called": resolvers_called,
        "resolver_policy": "free-only",
        "field_provenance": {source["id"]: field_provenance(source) for source in kept},
        "clarify_is_not_evidence": True,
    }
    named, skipped = _open_named_packs(options["packs"], options["exclude_section_ids"])
    preview["packs"] = named
    preview["packs_excluded"] = skipped
    preview["exclude_section_ids"] = options["exclude_section_ids"]
    preview["not_evidence"] = {
        "industry": options["industry"],
        "host_voice": options["host_voice"],
        "clarify_context": "frames the question only",
        "packs": "named notes are not citations until a gathered source points at them",
    }
    files = {source["locator"]: source["sha256"] for source in kept}
    for pack in named:
        files[pack["name"]] = pack["sha256"]
    opposing = find_opposing_point(kept, texts)
    preview["opposing_point"] = opposing
    # Student arguments and gathered-file hashes. Resolver fills stay on the
    # shown card. A second enrich that disagrees is not a confirm failure.
    fingerprint = {
        "topic": topic.strip(),
        "sources": sources or [],
        "files": files,
    }
    research_pack = {
        "topic": topic.strip(),
        "opened_files": preview["opened"],
        "sources": kept,
        "field_provenance": preview["field_provenance"],
        "claims": grounded_claims,
        "gaps": gaps,
        "resolvers_called": resolvers_called,
        "opposing_point": opposing,
        "not_evidence": preview["not_evidence"],
    }
    return {
        "preview": preview,
        "fingerprint": fingerprint,
        "sources": kept,
        "research_pack": research_pack,
        "annotation_notes": notes,
        "review_markdowns": papers,
    }, None


def _shown_research(prepared: dict[str, Any]) -> dict[str, Any]:
    """Resolver fields and sources from the draft. Confirm saves this card."""
    return {
        "preview": prepared["preview"],
        "sources": prepared["sources"],
        "research_pack": prepared["research_pack"],
        "annotation_notes": prepared["annotation_notes"],
        "review_markdowns": prepared["review_markdowns"],
        "files": dict(prepared["fingerprint"]["files"]),
    }


def _stored_research(record: dict[str, Any]) -> dict[str, Any] | None:
    shown = record.get("shown")
    if not isinstance(shown, dict):
        return None
    if not isinstance(shown.get("preview"), dict) or not isinstance(shown.get("sources"), list):
        return None
    if not isinstance(shown.get("research_pack"), dict) or not isinstance(shown.get("files"), dict):
        return None
    return shown


def _draft_for_preview_fingerprint(
    essay_id: str,
    tool: str,
    preview_fp: str,
) -> DraftRecord | None:
    """Find the unconsumed draft in .drafts/<tool>/ matching preview_fp."""
    target = preview_fp.strip()
    if not target:
        return None
    folder = work_dir(essay_id) / ".drafts" / tool
    if not folder.is_dir():
        return None
    for path in sorted(folder.glob("*.json")):
        if path.is_symlink() or not path.is_file() or path.name.endswith(".tmp"):
            continue
        record = load_draft_by_digest(essay_id, tool, path.stem)
        if record is None or record.get("consumed") is True:
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("essay_id") != essay_id:
            continue
        if record.get("previewFingerprint") == target:
            return record
    return None


def _current_files_hashes(essay_id: str, expected_files: dict[str, Any]) -> dict[str, str]:
    """Re-hash every file recorded in the preview fingerprint on disk."""
    current: dict[str, str] = {}
    root = workspace_root()
    for locator in expected_files:
        if not isinstance(locator, str) or not locator.strip():
            current[str(locator)] = "<missing>"
            continue
        path = None
        try:
            _kind, resolved = locator_target(essay_id, locator)
            path = resolved
        except ValueError:
            try:
                path = confine(root, locator)
            except ValueError:
                path = None
        if path is None or path.is_symlink() or not path.is_file():
            current[locator] = "<missing>"
            continue
        try:
            current[locator] = file_sha256(path)
        except OSError:
            current[locator] = "<missing>"
    return current


def _run(
    tool: str,
    depth: str,
    essay_id: str,
    topic: str | None,
    step: str | None,
    sources: list[Any] | None,
    claims: list[Any] | None,
    clarify_context: dict[str, Any] | None,
    packs: list[Any] | None,
    exclude_section_ids: list[Any] | None,
    industry: dict[str, Any] | None,
    host_voice: Any,
    reviews: list[Any] | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to run research again.",
        )
    reuse_preview = (
        step == SAVE
        and sources is None
        and claims is None
        and reviews is None
        and clarify_context is None
        and isinstance(previewFingerprint, str)
        and bool(previewFingerprint.strip())
    )
    if topic is not None or not reuse_preview:
        topic_error = _topic_error(topic)
        if topic_error:
            return refuse(
                "topic",
                topic_error,
                next="Give a clear research topic in plain text, then try again.",
            )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    clarify = None
    if reuse_preview:
        assert isinstance(previewFingerprint, str)
        stored_draft = _draft_for_preview_fingerprint(essay_id, tool, previewFingerprint)
        if stored_draft is None:
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
        stored_payload = stored_draft["payload"]
        stored_topic = stored_payload.get("topic")
        if not isinstance(stored_topic, str) or not stored_topic.strip():
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
        if topic is not None and stored_topic != topic.strip():
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
        effective_topic = stored_topic.strip()
        stored_shown = _stored_research(dict(stored_draft))
        if stored_shown is None:
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
        if depth == "full":
            clarify, errors = parse_clarify(stored_payload.get("clarify_context"))
            if errors:
                return refuse(
                    "clarify",
                    errors[0],
                    next="Fix the clarifying details noted above, then preview this research step again.",
                    step=SAVE,
                    issues=[{"code": "clarify", "reason": item} for item in errors],
                )
        options, option_refusal = _door_options(
            essay_id,
            stored_payload.get("packs") if packs is None else packs,
            (
                stored_payload.get("exclude_section_ids")
                if exclude_section_ids is None
                else exclude_section_ids
            ),
            stored_payload.get("industry") if industry is None else industry,
            stored_payload.get("host_voice") if host_voice is None else host_voice,
        )
        if option_refusal or options is None:
            if option_refusal is None:
                raise RuntimeError("a refused option set must carry a refusal body")
            option_refusal["step"] = SAVE
            return option_refusal
        for key in ("packs", "exclude_section_ids", "industry", "host_voice"):
            if options[key] != stored_payload.get(key):
                return refuse(
                    "preview",
                    NO_MATCHING_DRAFT,
                    next="Ask me to preview this research step again before saving.",
                    step=SAVE,
                )
        payload = dict(stored_payload)
        fingerprint = {
            "topic": effective_topic,
            "sources": payload.get("sources") or [],
            "files": _current_files_hashes(essay_id, stored_shown["files"]),
        }
        ready = confirm_ready(
            essay_id,
            tool,
            payload,
            fingerprint,
            card_digest=previewFingerprint,
            require_card=True,
            card_shown=False,
        )
        if ready.get("ok") is False:
            ready["step"] = SAVE
            return ready
        shown = _stored_research(ready)
        if shown is None:
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
        body = {
            "ok": True,
            "essay_id": essay_id,
            "depth": depth,
            "step": step,
            "wrote": False,
            "referencing": "harvard",
            "same_arguments_required": True,
            **shown["preview"],
        }
        if depth == "full":
            body["clarify_context"] = clarify
    else:
        assert isinstance(topic, str)
        effective_topic = topic.strip()
        if depth == "full":
            clarify, errors = parse_clarify(clarify_context)
            if errors:
                return refuse(
                    "clarify",
                    errors[0],
                    next="Fix the clarifying details noted above, then preview this research step again.",
                    issues=[{"code": "clarify", "reason": item} for item in errors],
                )
        options, option_refusal = _door_options(
            essay_id, packs, exclude_section_ids, industry, host_voice
        )
        if option_refusal or options is None:
            if option_refusal is None:
                raise RuntimeError("a refused option set must carry a refusal body")
            option_refusal["step"] = step
            return option_refusal
        payload = _payload(
            essay_id,
            effective_topic,
            sources,
            claims,
            depth,
            clarify_context if depth == "full" else None,
            options,
            reviews if depth == "full" else None,
        )
        prepared, refusal = _prepare(
            essay_id,
            effective_topic,
            sources,
            claims,
            options,
            reviews if depth == "full" else None,
        )
        if refusal or prepared is None:
            if refusal is None:
                raise RuntimeError("a refused preparation must carry a refusal body")
            refusal["step"] = step
            return refusal
        fingerprint = prepared["fingerprint"]
        body = {
            "ok": True,
            "essay_id": essay_id,
            "depth": depth,
            "step": step,
            "wrote": False,
            "referencing": "harvard",
            "same_arguments_required": True,
            **prepared["preview"],
        }
        if depth == "full":
            body["clarify_context"] = clarify
        if step == PREVIEW:
            draft_shown = _shown_research(prepared)
            body["digest"] = save_draft(essay_id, tool, payload, fingerprint, shown=draft_shown)
            body["previewFingerprint"] = card_digest(payload, draft_shown)
            body["stored"] = False
            # A research draft carries no card, so the student is asked to say yes.
            body["next"] = say("Say yes to keep this step.")
            return body
        ready = confirm_ready(
            essay_id,
            tool,
            payload,
            fingerprint,
            card_digest=previewFingerprint,
            require_card=True,
            card_shown=False,
        )
        if ready.get("ok") is False:
            ready["step"] = SAVE
            return ready
        shown = _stored_research(ready)
        if shown is None:
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                next="Ask me to preview this research step again before saving.",
                step=SAVE,
            )
    # A second enrich may have filled a field the draft missed. The saved
    # source keeps the draft's fields. The file-hash half already matched.
    body.update(shown["preview"])
    body["sources"] = shown["sources"]
    body["research_pack"] = shown["research_pack"]
    record = {
        "digest": ready["digest"],
        "topic": effective_topic,
        "depth": depth,
        "sources": shown["sources"],
        "claims": shown["preview"]["claims"],
        "opened": shown["preview"]["opened"],
        "not_opened": shown["preview"]["not_opened"],
        "gaps": shown["preview"]["gaps"],
        "files": shown["files"],
        "clarify_context": clarify,
        "packs": options["packs"],
        "exclude_section_ids": options["exclude_section_ids"],
        "not_evidence": shown["preview"]["not_evidence"],
        "resolvers_called": shown["preview"]["resolvers_called"],
        "field_provenance": shown["preview"]["field_provenance"],
        "opposing_point": shown["preview"]["opposing_point"],
        "research_pack": shown["research_pack"],
        "confirmed_at": now(),
    }
    if depth == "summary":
        delivery = ship_4a(essay_id, shown["sources"], shown["annotation_notes"])
        if delivery.get("ok") is False:
            delivery["step"] = SAVE
            delivery["stored"] = False
            return delivery
    with state_lock(essay_id):
        state = load_state(essay_id)
        state["research"][depth] = record
        save_state(essay_id, state)
    body["stored"] = True
    body["digest"] = ready["digest"]
    body["confirmed_at"] = record["confirmed_at"]
    body["research_pack"] = shown["research_pack"]
    if depth == "summary":
        body["delivery"] = delivery
        returned = delivery.get("return_to") if isinstance(delivery, dict) else None
        if isinstance(returned, str) and returned:
            body["return_to"] = returned
            body["download_ready"] = False
            body["download_set"] = []
            nxt = delivery.get("next") if isinstance(delivery, dict) else None
            body["next"] = nxt if isinstance(nxt, str) else ""
        else:
            body["next"] = say(
                "Research is stored for this essay. "
                "The annotated bibliography is the Word file in the chat. "
                "Next, validate the draft."
            )
    else:
        body["delivery"] = ship_4b(
            essay_id,
            shown["sources"],
            shown["review_markdowns"],
        )
        note = ""
        delivery = body["delivery"]
        if isinstance(delivery, dict):
            raw_note = delivery.get("student_note")
            if isinstance(raw_note, str) and raw_note.strip():
                note = " " + raw_note.strip()
        body["next"] = say(
            "Research is stored for this essay. One Word file per paper is in the zip. "
            "Next is essay_draft_validate." + note
        )
    consume_draft(essay_id, tool, payload)
    return body


@guard_damaged_records
def essay_research_summary(
    essay_id: str,
    topic: str | None = None,
    step: str | None = None,
    sources: list[Any] | None = None,
    claims: list[Any] | None = None,
    packs: list[str] | None = None,
    exclude_section_ids: list[str] | None = None,
    industry: dict[str, Any] | None = None,
    host_voice: Any = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Preview or save the summary. Save needs the preview reply's previewFingerprint."""
    return _run(
        SUMMARY,
        "summary",
        essay_id,
        topic,
        step,
        sources,
        claims,
        None,
        packs,
        exclude_section_ids,
        industry,
        host_voice,
        previewFingerprint=previewFingerprint,
    )


@guard_damaged_records
def essay_research_full(
    essay_id: str,
    topic: str | None = None,
    step: str | None = None,
    sources: list[Any] | None = None,
    claims: list[Any] | None = None,
    clarify_context: dict[str, Any] | None = None,
    packs: list[str] | None = None,
    exclude_section_ids: list[str] | None = None,
    industry: dict[str, Any] | None = None,
    host_voice: Any = None,
    reviews: list[Any] | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Preview or save the full research. Save needs the preview reply's previewFingerprint."""
    return _run(
        FULL,
        "full",
        essay_id,
        topic,
        step,
        sources,
        claims,
        clarify_context,
        packs,
        exclude_section_ids,
        industry,
        host_voice,
        reviews,
        previewFingerprint=previewFingerprint,
    )
