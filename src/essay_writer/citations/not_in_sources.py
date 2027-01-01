"""not in the sources. A bibliographic claim may appear only when the gathered
text of this essay contains it. Sample reference-list lines are not sources.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from essay_writer.citations.citation_grounding import (
    lookup_page_covers,
    page_span_printed,
    pdf_from_source,
    printed_pages_for,
    quote_refusal,
)
from essay_writer.citations.cite_open import open_for_citation, read_gathered_text
from essay_writer.citations.source_author_match import (
    norm_personal_piece as _norm_personal_piece,
)
from essay_writer.citations.source_claim_fields import (
    as_text,
    build_gather_text_context,
    lookup_kept,
    paid_resolver,
    reconcile_saved_short_id,
    resolve_source_id,
    verify_biblio_and_quote,
)
from essay_writer.citations.textutil import span_in_gathered_text
from essay_writer.research.sources import BIBLIO_FIELDS, is_retracted_source
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import locator_target

CLAIM_FIELDS = BIBLIO_FIELDS + ("quote",)

_SAMPLE_ORIGINS = frozenset({"sample", "samples", "reference-list"})
_VALID_ORIGINS = frozenset({"upload", "brief", "kb1"})


def _validate_intake_metadata(
    raw: object, label: str
) -> tuple[tuple[dict[str, Any], str] | None, list[dict[str, str]]]:
    if not isinstance(raw, dict):
        return None, [
            {
                "code": "not-in-sources",
                "reason": "Part of the gathered source was not sent in a form I can read.",
            }
        ]
    origin = raw.get("origin")
    if origin in _SAMPLE_ORIGINS:
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} uses a sample reference list. Those lines were not gathered.",
            }
        ]
    if is_retracted_source(raw):
        return None, [
            {
                "code": "retracted-source",
                "reason": (
                    f"{label} has been retracted and cannot be used in this essay. "
                    "Remove it from the sources and draft."
                ),
            }
        ]
    paid = paid_resolver(raw)
    if paid:
        return None, [
            {
                "code": "not-in-sources",
                "reason": f"{label} names the paid resolver {paid}. This tool uses free reading of gathered files only.",
            }
        ]
    locator = raw.get("locator")
    if not isinstance(locator, str) or not locator.strip():
        claimed = [field for field in CLAIM_FIELDS if as_text(raw.get(field))]
        if claimed:
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} has {', '.join(claimed)} but no gathered locator. "
                        "Do not invent authors, titles, years, quotations, pages, or DOIs."
                    ),
                }
            ]
        return None, [{"code": "not-in-sources", "reason": f"{label} has no gathered locator"}]
    return (raw, locator), []


def _origin_mismatch_reason(origin: object, kind: str) -> str | None:
    if origin not in _VALID_ORIGINS:
        return "origin must be upload, brief, or kb1."
    if origin == "kb1" and kind not in {"kb1", "kb1-file"}:
        return "origin kb1 does not match the locator"
    if origin == "upload" and kind != "upload":
        return "origin upload does not match the locator"
    if origin == "brief" and kind != "brief":
        return "origin brief does not match the locator"
    return None


def _resolve_locator_file(
    essay_id: str, origin: object, locator: str, label: str
) -> tuple[Path | None, list[dict[str, str]]]:
    try:
        kind, path = locator_target(essay_id, locator)
    except ValueError as exc:
        reason = str(exc)
        if reason == "cross-essay":
            return None, [
                {
                    "code": "cross-essay",
                    "reason": f"{label} points at a different essay id. Briefs and uploads do not cross.",
                }
            ]
        if reason == "sample-reference":
            return None, [
                {
                    "code": "not-in-sources",
                    "reason": f"{label} points at the samples study. A reference-list line there is not a gathered source.",
                }
            ]
        return None, [{"code": "not-in-sources", "reason": f"{label}: {reason}"}]
    mismatch = _origin_mismatch_reason(origin, kind)
    if mismatch is not None:
        return None, [{"code": "not-in-sources", "reason": f"{label} {mismatch}"}]
    if kind == "kb1":
        return None, [
            {
                "code": "not-in-sources",
                "reason": (
                    f"{label} is a KB1 note without a file. "
                    "An excerpt is not a gathered source. Leave it out rather than inventing it."
                ),
            }
        ]
    if path is None:
        raise RuntimeError(f"{label} has a {kind} locator with no path")
    if not path.is_file():
        if kind == "kb1-file":
            reason = f"{label} KB1 note is not a file on disk: {locator}"
        else:
            reason = f"{label} locator is not a file on disk: {locator}"
        return None, [{"code": "not-in-sources", "reason": reason}]
    return path, []


def _open_gathered_file(
    essay_id: str, path: Path, label: str
) -> tuple[tuple[str, Any, str] | None, list[dict[str, str]]]:
    opened = None
    try:
        if path.suffix.lower() == ".pdf":
            if essay_id and research_file(essay_id, str(path)) is None:
                raise ValueError("Do not invent a student folder path.")
            opened = open_for_citation(path, essay_id)
            text = opened.text
        else:
            text = read_gathered_text(path, essay_id)
        sha = file_sha256(path)
    except ValueError as exc:
        return None, [{"code": "not-in-sources", "reason": f"{label}: {exc}"}]
    return (text, opened, sha), []


def gather_source(
    essay_id: str, raw: object, index: int
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    label = f"sources[{index}]"
    validated, meta_issues = _validate_intake_metadata(raw, label)
    if validated is None:
        return None, meta_issues
    raw_dict, locator = validated
    origin = raw_dict.get("origin")
    path, path_issues = _resolve_locator_file(essay_id, origin, locator, label)
    if path is None:
        return None, path_issues
    opened_bundle, read_issues = _open_gathered_file(essay_id, path, label)
    if opened_bundle is None:
        return None, read_issues
    text, opened, sha = opened_bundle

    locator_key = locator.strip().replace("\\", "/")
    kept: dict[str, Any] = {
        "id": as_text(raw_dict.get("id")) or "",
        "origin": origin,
        "locator": locator_key,
        "gathered": True,
        "sha256": sha,
    }
    conflicting_id_owner, issues = reconcile_saved_short_id(
        essay_id, locator_key, kept, raw_dict, label
    )
    ctx = build_gather_text_context(essay_id, locator, locator_key, raw_dict, text, opened)
    field_sources, field_issues = verify_biblio_and_quote(raw_dict, label, ctx, kept)
    issues.extend(field_issues)
    if field_sources:
        kept["field_sources"] = field_sources
    if issues:
        return None, issues
    id_issues = resolve_source_id(essay_id, kept, label, conflicting_id_owner=conflicting_id_owner)
    if id_issues:
        return None, id_issues
    return kept, []


def gather_sources(
    essay_id: str, sources: object
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if sources is None:
        return [], []
    if not isinstance(sources, list):
        return [], [{"code": "not-in-sources", "reason": "sources must be a list"}]
    kept: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw in enumerate(sources):
        source, source_issues = gather_source(essay_id, raw, index)
        issues.extend(source_issues)
        if source is None:
            continue
        supplied = as_text(raw.get("id")) if isinstance(raw, dict) else ""
        if source["id"] in seen:
            if not supplied:
                continue
            issues.append(
                {"code": "not-in-sources", "reason": f"duplicate source id {source['id']}"}
            )
            continue
        seen.add(source["id"])
        kept.append(source)
    return kept, issues


def _ungathered_reason(source: dict[str, Any], essay_id: str | None = None) -> str | None:
    """Why this source cannot support a claim. None when the file was gathered."""
    origin = source.get("origin")
    if origin in _SAMPLE_ORIGINS:
        return "uses a sample reference list. Those lines were not gathered."
    paid = paid_resolver(source)
    if paid:
        return f"names the paid resolver {paid}."
    locator = source.get("locator")
    if not isinstance(locator, str) or not locator.strip():
        return "has no gathered locator."
    parts = locator.strip().replace("\\", "/").split("/")
    if len(parts) < 2 or not parts[1]:
        return "has no gathered locator."
    essay = essay_id.strip() if isinstance(essay_id, str) and essay_id.strip() else parts[1]
    try:
        kind, path = locator_target(essay, locator)
    except ValueError as exc:
        return str(exc)
    mismatch = _origin_mismatch_reason(origin, kind)
    if mismatch is not None:
        return mismatch if mismatch.endswith(".") else f"{mismatch}."
    if kind == "kb1" or path is None or not path.is_file():
        if origin == "kb1" or kind == "kb1-file":
            return "KB1 note is not a file on disk."
        return "locator is not a file on disk."
    return None


def _check_claim_page(
    label: str,
    source: dict[str, Any],
    page: object,
    text: str,
    opened: Any,
    essay_id: str | None,
) -> dict[str, str] | None:
    page_text = str(page).strip()
    printed = (
        opened.printed_pages if opened is not None else printed_pages_for(source, essay_id or None)
    )
    if printed is not None:
        allowed = bool(page_text) and (
            page_span_printed(page_text, printed)
            or (not printed and lookup_page_covers(source, page_text))
        )
    else:
        allowed = bool(page_text) and page_text.casefold() in text.casefold()
    if allowed:
        return None
    reason = (
        f"{label} page is not printed in the opened file. Omit the page."
        if printed is not None
        else f"{label} page is not in the gathered text. Omit the page."
    )
    return {"code": "not-in-sources", "reason": reason}


def _check_single_claim(
    label: str,
    claim: object,
    by_id: dict[Any, dict[str, Any]],
    texts: dict[str, str],
    opened_cache: dict[str, Any],
    essay_id: str | None,
) -> list[dict[str, str]]:
    if not isinstance(claim, dict):
        return [
            {
                "code": "not-in-sources",
                "reason": "Part of the gathered source was not sent in a form I can read.",
            }
        ]
    source = by_id.get(claim.get("source_id"))
    if source is None:
        return [
            {
                "code": "not-in-sources",
                "reason": f"{label} cites a source that was not gathered.",
            }
        ]
    refused = _ungathered_reason(source, essay_id)
    if refused:
        code = "cross-essay" if refused == "cross-essay" else "not-in-sources"
        return [{"code": code, "reason": f"{label} {refused}"}]
    locator_key = str(source.get("locator") or "")
    text = texts.get(locator_key, "")
    if locator_key not in opened_cache:
        path = pdf_from_source(source, essay_id or None)
        opened_cache[locator_key] = (
            open_for_citation(path, essay_id or None) if path is not None else None
        )
    opened = opened_cache[locator_key]
    quote = claim.get("quote")
    haystack = opened.text if opened is not None else text
    quote_missing = not isinstance(quote, str) or not span_in_gathered_text(quote, haystack)
    issues: list[dict[str, str]] = []
    missing = quote_refusal(quote_missing, opened)
    if missing:
        issues.append({"code": "not-in-sources", "reason": f"{label} {missing}"})
    page = claim.get("page")
    if page is not None:
        page_issue = _check_claim_page(label, source, page, text, opened, essay_id)
        if page_issue is not None:
            issues.append(page_issue)
    return issues


def check_claims(
    sources: list[dict[str, Any]],
    claims: object,
    texts: dict[str, str],
    essay_id: str | None = None,
) -> list[dict[str, str]]:
    if claims is None:
        return []
    if not isinstance(claims, list):
        return [{"code": "not-in-sources", "reason": "claims must be a list"}]
    by_id = {source["id"]: source for source in sources}
    opened_cache: dict[str, Any] = {}
    issues: list[dict[str, str]] = []
    for index, claim in enumerate(claims):
        issues.extend(
            _check_single_claim(f"claims[{index}]", claim, by_id, texts, opened_cache, essay_id)
        )
    return issues


def load_text_for(source: dict[str, Any], essay_id: str | None = None) -> str:
    module = source["locator"].split("/")[1]
    target_id = essay_id.strip() if isinstance(essay_id, str) and essay_id.strip() else module
    _kind, path = locator_target(target_id, source["locator"])
    if path is None:
        return str(source.get("excerpt") or "")
    return read_gathered_text(path, target_id)


__all__ = [
    "CLAIM_FIELDS",
    "_norm_personal_piece",
    "check_claims",
    "gather_source",
    "gather_sources",
    "load_text_for",
    "lookup_kept",
    "open_for_citation",
    "read_gathered_text",
]
