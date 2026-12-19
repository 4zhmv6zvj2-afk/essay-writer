"""Focused helpers for search hit sanitization, abstract persistence, and PDF metadata merging."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any, Final

from essay_writer.diagnostics import redaction as debug_log
from essay_writer.domain.source_relevance import (
    is_placeholder_abstract,
    is_preprint_doi,
    normalized_title_key,
    strip_jats_html,
)
from essay_writer.research.search_state import (
    is_retracted_in_index,
    retracted_dois_in_search_card,
    retracted_titles_in_search_card,
)
from essay_writer.research.sources import (
    ABSTRACT_FIELDS,
    LOOKUP,
    canonical_doi,
    field_is_known,
    field_value,
    fold_piece,
    is_retracted_source,
    parse_calendar_year,
)
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import module_code, uploads_dir

MAX_ABSTRACT_WORDS: Final[int] = 2000
MAX_ABSTRACT_WORD_LEN: Final[int] = 200
MAX_ABSTRACT_CHARS: Final[int] = 20_000
MAX_SAVED_ABSTRACTS: Final[int] = 20
HIT_TEXT_FIELDS: Final[tuple[str, ...]] = (
    "oa_url",
    "pdf_url",
    "journal",
    "pages",
    "volume",
    "issue",
    "url",
)
_PINNED_SEARCH_HOSTS: Final[frozenset[str]] = frozenset(
    {"api.openalex.org", "api.consensus.app", "api.unpaywall.org"}
)


def pinned_search_hosts_for_url(url: str) -> frozenset[str] | None:
    """Return a single-host allowlist when ``url`` targets a known search registry host."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        host = (urllib.parse.urlsplit(url.strip()).hostname or "").casefold().rstrip(".")
    except ValueError:
        return None
    if host in _PINNED_SEARCH_HOSTS:
        return frozenset({host})
    return None


def fold_lookup(text: str) -> str:
    """Fold title/author lookup keys with NFC + diacritic transliteration and CJK preservation."""
    return fold_piece(text)


def clean_author_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return debug_log.scrub(strip_jats_html(value))


def biblio_text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return debug_log.scrub(strip_jats_html(value))
    return ""


def abstract_from_index(index: object) -> str:
    """Rebuild an OpenAlex abstract from its inverted index, stripping markup and negative spots."""
    if not isinstance(index, dict) or not index:
        return ""
    placed: list[tuple[int, str]] = []
    for word, spots in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(spots, list):
            continue
        clean_word = word.strip()[:MAX_ABSTRACT_WORD_LEN].strip()
        if not clean_word:
            continue
        for spot in spots:
            if isinstance(spot, bool) or not isinstance(spot, int) or spot < 0:
                continue
            placed.append((spot, clean_word))
            if len(placed) >= MAX_ABSTRACT_WORDS:
                break
        if len(placed) >= MAX_ABSTRACT_WORDS:
            break
    if not placed:
        return ""
    placed.sort(key=lambda item: item[0])
    rebuilt = strip_jats_html(" ".join(word for _spot, word in placed))
    rebuilt = re.sub(r"\s+", " ", rebuilt)[:MAX_ABSTRACT_CHARS].strip()
    if is_placeholder_abstract(rebuilt):
        return ""
    return rebuilt


def _extract_author_entry(author: object) -> str:
    if isinstance(author, str):
        return clean_author_name(author)
    if isinstance(author, Mapping):
        direct = clean_author_name(author.get("display_name") or author.get("name"))
        if direct:
            return direct
        given = clean_author_name(author.get("given"))
        family = clean_author_name(author.get("family"))
        if given and family:
            return f"{given} {family}"
        return family or given
    return ""


def build_search_hit(
    title: object,
    year: object,
    doi: object,
    authors: object,
    source: str,
    *,
    url_contains_secret: Callable[[str], bool],
) -> dict[str, Any] | None:
    if not isinstance(title, str):
        return None
    cleaned_title = debug_log.scrub(strip_jats_html(title))
    if not cleaned_title:
        return None
    item: dict[str, Any] = {"title": cleaned_title, "source": source}
    clean_year = parse_calendar_year(year)
    if clean_year:
        item["year"] = clean_year
    clean_doi = canonical_doi(doi)
    if clean_doi and not url_contains_secret(clean_doi):
        item["doi"] = clean_doi
    names: list[str] = []
    if isinstance(authors, str):
        cleaned = clean_author_name(authors)
        if cleaned:
            names.append(cleaned)
    elif isinstance(authors, list):
        for author in authors:
            cleaned = _extract_author_entry(author)
            if cleaned:
                names.append(cleaned)
    if names:
        item["authors"] = names
    return item


def lookup_author(hit: Mapping[str, Any]) -> str:
    """Names the look-up returned, joined as given. No initial is added."""
    names: list[str] = []
    authors = hit.get("authors")
    if isinstance(authors, list):
        for author in authors:
            cleaned = _extract_author_entry(author)
            if cleaned:
                names.append(cleaned)
    elif isinstance(authors, str):
        cleaned = clean_author_name(authors)
        if cleaned:
            names.append(cleaned)
    if not names:
        cleaned = clean_author_name(hit.get("author"))
        if cleaned:
            names.append(cleaned)
    return " and ".join(names)


def provided_details(hit: Mapping[str, Any]) -> dict[str, str]:
    """Bibliographic fields the look-up already put on this hit."""
    details: dict[str, str] = {}
    author = lookup_author(hit)
    if author:
        details["author"] = author
    clean_year = parse_calendar_year(hit.get("year"))
    if clean_year:
        details["year"] = clean_year
    title = hit.get("title")
    if isinstance(title, str) and title.strip():
        details["title"] = strip_jats_html(title)
    doi = canonical_doi(hit.get("doi"))
    if doi:
        details["doi"] = doi
    for key in HIT_TEXT_FIELDS:
        value = hit.get(key)
        if isinstance(value, str) and value.strip():
            details[key] = value.strip()
    return details


def fill_blank_details(target: dict[str, str], incoming: Mapping[str, str]) -> None:
    """Copy a provided field onto a record that does not have it yet."""
    for key, value in incoming.items():
        if key not in target and value:
            target[key] = value


def printed_name_year(details: Mapping[str, str]) -> str:
    """Name and year in the same shape as a saved citation line."""
    author = details.get("author", "")
    year = details.get("year", "")
    if author and year:
        return f"{author} ({year})"
    if author:
        return author
    if year:
        return f"({year})"
    return ""


def abstract_text(abstract: str, details: Mapping[str, str]) -> str:
    body = abstract.strip()
    heading = printed_name_year(details)
    if not heading:
        return body + "\n"
    return f"{heading}\n\n{body}\n"


def abstract_name(doi_key: str, index: int, used: set[str]) -> str:
    slug_part = "".join(ch if ch.isalnum() else "-" for ch in doi_key).strip("-")
    if slug_part:
        stem = slug_part[:80]
        name = f"abstract-{stem}.md"
        if name in used:
            suffix = index
            name = f"abstract-{suffix}-{stem[:60]}.md"
            while name in used:
                suffix += 1
                name = f"abstract-{suffix}-{stem[:60]}.md"
        used.add(name)
        return name
    counter = max(1, index)
    name = f"abstract-hit-{counter}.md"
    while name in used:
        counter += 1
        name = f"abstract-hit-{counter}.md"
    used.add(name)
    return name


def abstract_hits(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    retracted_dois = retracted_dois_in_search_card(card)
    retracted_titles = retracted_titles_in_search_card(card)
    found: list[dict[str, Any]] = []
    for key in ("openalex", "consensus"):
        block = card.get(key)
        hits = block.get("hits") if isinstance(block, Mapping) else None
        if not isinstance(hits, list):
            continue
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            if is_retracted_in_index(hit, retracted_dois, retracted_titles):
                continue
            abstract = hit.get("abstract")
            if (
                isinstance(abstract, str)
                and abstract.strip()
                and not is_placeholder_abstract(abstract)
            ):
                found.append(hit)
    return found


def save_lookup_abstracts(
    essay_id: str,
    card: Mapping[str, Any],
    pdf_dois: set[str],
) -> list[dict[str, Any]]:
    """Save look-up abstracts when hits have no PDF, deduplicating across registries and runs."""
    hits = abstract_hits(card)
    if not hits:
        return []
    bundles: list[dict[str, Any]] = []
    by_doi: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for index, hit in enumerate(hits, start=1):
        doi_key = canonical_doi(hit.get("doi"))
        if doi_key and doi_key in pdf_dois:
            continue
        abstract = hit.get("abstract")
        if not isinstance(abstract, str) or is_placeholder_abstract(abstract):
            continue
        details = provided_details(hit)
        title_key = normalized_title_key(hit.get("title"))
        if doi_key and doi_key in by_doi:
            fill_blank_details(by_doi[doi_key]["details"], details)
            continue
        existing_title_bundle = by_title.get(title_key) if title_key else None
        if existing_title_bundle is not None:
            existing_doi = str(existing_title_bundle.get("doi") or "")
            can_merge_title = (
                not doi_key
                or not existing_doi
                or doi_key == existing_doi
                or (is_preprint_doi(doi_key) != is_preprint_doi(existing_doi))
            )
            if can_merge_title:
                fill_blank_details(existing_title_bundle["details"], details)
                if doi_key and not existing_doi:
                    existing_title_bundle["doi"] = doi_key
                    by_doi[doi_key] = existing_title_bundle
                continue
        bundle = {
            "index": index,
            "doi": doi_key,
            "abstract": abstract.strip(),
            "details": details,
        }
        bundles.append(bundle)
        if doi_key:
            by_doi[doi_key] = bundle
        if title_key and title_key not in by_title:
            by_title[title_key] = bundle
    if not bundles:
        return []
    bundles = bundles[:MAX_SAVED_ABSTRACTS]
    folder = uploads_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    module = module_code(essay_id)
    saved: list[dict[str, Any]] = []
    existing_on_disk: set[str] = {
        item.name for item in folder.iterdir() if item.is_file() or item.is_symlink()
    }
    used_doi: set[str] = set()
    used_no_doi: set[str] = set(existing_on_disk)
    for bundle in bundles:
        raw_index = bundle.get("index")
        raw_doi = bundle.get("doi")
        raw_abstract = bundle.get("abstract")
        raw_details = bundle.get("details")
        index = raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool) else 0
        doi = raw_doi if isinstance(raw_doi, str) else ""
        abstract = raw_abstract if isinstance(raw_abstract, str) else ""
        kept_details: dict[str, str] = {}
        if isinstance(raw_details, dict):
            for key, value in raw_details.items():
                if isinstance(key, str) and isinstance(value, str) and value.strip():
                    kept_details[key] = value.strip()
        if doi:
            name = abstract_name(doi, index, used_doi)
            used_no_doi.add(name)
        else:
            name = abstract_name("", index, used_no_doi)
        replace_text(folder / name, abstract_text(abstract, kept_details))
        row: dict[str, Any] = {"locator": f"uploads/{module}/{name}"}
        provenance: dict[str, str] = {}
        for field in ABSTRACT_FIELDS:
            value = field_value(kept_details, field)
            if field_is_known(kept_details, field):
                row[field] = value
                provenance[field] = LOOKUP
        if provenance:
            row["field_sources"] = provenance
        saved.append(row)
    return saved


def normalize_locator(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().replace("\\", "/")


def merge_pdf_record(older: dict[str, Any], newer: dict[str, Any]) -> dict[str, Any]:
    """Merge two pdf_files lookup rows for the same locator/DOI, preserving fail-safe OR retraction."""
    merged = dict(older)
    was_retracted = is_retracted_source(older) or is_retracted_source(newer)
    notice_doi = ""
    for src in (older, newer):
        raw_notice = src.get("retraction_doi")
        if isinstance(raw_notice, str) and raw_notice.strip() and not notice_doi:
            notice_doi = raw_notice.strip()
    older_sources = older.get("field_sources")
    merged_sources: dict[str, str] = (
        {str(k): str(v) for k, v in older_sources.items() if isinstance(k, str)}
        if isinstance(older_sources, dict)
        else {}
    )
    for key, value in newer.items():
        if key == "field_sources":
            if isinstance(value, dict):
                for src_key, src_val in value.items():
                    if isinstance(src_key, str) and isinstance(src_val, str) and src_val.strip():
                        merged_sources[src_key] = src_val.strip()
            continue
        if key == "locator":
            norm = normalize_locator(value)
            if norm:
                merged["locator"] = norm
            continue
        if key in {"retracted", "is_retracted", "isRetracted"}:
            continue
        if isinstance(value, str):
            if value.strip():
                merged[key] = value.strip()
        elif value is not None:
            merged[key] = value
    if was_retracted:
        merged["retracted"] = True
        if notice_doi:
            merged["retraction_doi"] = notice_doi
    if merged_sources:
        merged["field_sources"] = merged_sources
    if "locator" in merged:
        norm = normalize_locator(merged["locator"])
        if norm:
            merged["locator"] = norm
    return merged


def merge_pdf_files(
    prior: list[dict[str, Any]],
    current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep all earlier pdf_files records and let newer metadata win on the same locator."""
    merged: list[dict[str, Any]] = []
    by_locator: dict[str, int] = {}
    by_doi: dict[str, int] = {}

    def _upsert(raw: dict[str, Any]) -> None:
        entry = dict(raw)
        norm_loc = normalize_locator(entry.get("locator"))
        if norm_loc:
            entry["locator"] = norm_loc
        loc_key = norm_loc.casefold()
        doi_key = canonical_doi(entry.get("doi"))
        if not loc_key and not doi_key:
            return
        match_idx: int | None = None
        if loc_key and loc_key in by_locator:
            match_idx = by_locator[loc_key]
        elif doi_key and doi_key in by_doi:
            candidate_idx = by_doi[doi_key]
            existing_loc = normalize_locator(merged[candidate_idx].get("locator")).casefold()
            if not existing_loc or not loc_key or existing_loc == loc_key:
                match_idx = candidate_idx
        if match_idx is not None:
            updated = merge_pdf_record(merged[match_idx], entry)
            merged[match_idx] = updated
            updated_loc = normalize_locator(updated.get("locator")).casefold()
            updated_doi = canonical_doi(updated.get("doi"))
            if updated_loc:
                by_locator[updated_loc] = match_idx
            if updated_doi:
                by_doi[updated_doi] = match_idx
            return
        idx = len(merged)
        merged.append(entry)
        if loc_key:
            by_locator[loc_key] = idx
        if doi_key:
            by_doi[doi_key] = idx

    for row in prior:
        if isinstance(row, dict):
            _upsert(row)
    for row in current:
        if isinstance(row, dict):
            _upsert(row)
    return merged


def compact_slot_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Minimal citation identity for a per-question slot; preserves retraction status."""
    compact: dict[str, Any] = {}
    for field in ("title", "year", "doi"):
        value = hit.get(field)
        if isinstance(value, str) and value.strip():
            compact[field] = value
    authors = hit.get("authors")
    if isinstance(authors, list) and authors:
        compact["authors"] = list(authors)
    if is_retracted_source(hit):
        compact["retracted"] = True
        notice = hit.get("retraction_doi")
        if isinstance(notice, str) and notice.strip():
            compact["retraction_doi"] = notice.strip()
    return compact
