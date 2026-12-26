"""Local dig card. OpenAlex runs without a key. Consensus runs only when allowed.

Draft writes nothing. It stores the card that was shown, including Unpaywall
rows. Save writes that stored card to search-results.json and search-results.md.
It does not call Unpaywall, OpenAlex, or Consensus again to decide whether
confirm is allowed. Downloads use the open-access URLs already on that card.
Look-up hits are copied from the response. Missing papers are omitted.
not in the sources holds. The same handler serves every writing type.
"""

from __future__ import annotations

import contextvars
import http.client
import json
import logging
import threading
import urllib.error
import urllib.parse
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from essay_writer.brief.assignment_gate import confirmed_question
from essay_writer.decisions.audit_cache import is_archived_dir
from essay_writer.decisions.provenance_store import record_decision_provenance_run
from essay_writer.decisions.rerank import rerank_search_candidates
from essay_writer.diagnostics import redaction as debug_log
from essay_writer.diagnostics.incident import note
from essay_writer.domain.progress import report_progress
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    find_uncovered_terms,
    is_placeholder_abstract,
    is_preprint_doi,
    normalized_title_key,
    rank_and_filter_candidates,
    score_candidate_relevance,
    strip_jats_html,
    summarize_candidates_for_host,
)
from essay_writer.model_contract import (
    ContractRefusal,
    parse_confirmed_question,
    parse_smaller_questions,
)
from essay_writer.research import min_sources as _min_sources
from essay_writer.research import safe_url, search_cards, search_helpers
from essay_writer.research.abstract_backfill import backfill_missing_abstracts
from essay_writer.research.downloads import call_in_context, run_downloads
from essay_writer.research.min_sources import (
    ASK_QUESTION,
    CROSSREF_NOTE,
    assignment_floor,
    decide_gather,
    distinct_works,
    is_gap,
    rate_for_words,
    saved_upload_records,
    work_key,
)
from essay_writer.research.oa_links import extract_unpaywall_oa_urls
from essay_writer.research.openalex_parse import (
    OPENALEX_MAX_TOPIC_CHARS,
    openalex_abstract_from_index,
    openalex_authors,
    openalex_biblio_fields,
    openalex_cited_by_count,
    openalex_oa_urls,
    openalex_primary_topic,
    url_contains_secret,
    valid_lookup_url,
)
from essay_writer.research.registry_parse import (
    MAX_REGISTRY_TITLE_CHARS,
    NON_PUBLIC_ADDRESS_RE,
    PINNED_SEARCH_HOSTS,
    pinned_hosts_for_url,
)
from essay_writer.research.resolvers import (
    openalex_api_key,
    resolver_mode,
    unpaywall_doi_url,
    unpaywall_email,
)
from essay_writer.research.search_cards import (
    append_unique_urls,
    http_url,
    same_question,
    slot_hits,
)
from essay_writer.research.search_helpers import (
    MAX_ABSTRACT_CHARS,
    biblio_text,
    build_search_hit,
    compact_candidate_row,
    decision_record_from_outcome,
    extract_decision_order,
    fill_blank_details,
    fold_lookup,
    lookup_author,
    merge_pdf_files,
    normalize_locator,
    provided_details,
)
from essay_writer.research.search_state import (
    assign_candidate_urls,
    is_retracted_in_index,
    load_prior_abstract_files,
    load_prior_pdf_files,
    load_search_card,
    retracted_dois_in_search_card,
    retracted_sets_from_hits,
    retracted_titles_in_search_card,
    save_search_card,
)
from essay_writer.research.sources import (
    LOOKUP,
    PDF_LOOKUP_FIELDS,
    canonical_doi,
    is_retracted_source,
    parse_calendar_year,
)
from essay_writer.student_voice import say
from essay_writer.workspace import setup_store
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    card_digest,
    confirm_ready,
    guard_write_door,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import (
    bound_workspace_root,
    sequence_write_error,
    work_dir,
)

_save_lookup_abstracts = search_helpers.save_lookup_abstracts
_build_floor_card = search_cards.build_floor_card
_card_hits_for_summary = search_cards.card_hits_for_summary
_card_markdown = search_cards.card_markdown
_dig_reply = search_cards.dig_reply

TOOL = "essay_search"
OPENALEX_URL = "https://api.openalex.org/works"
CONSENSUS_URL = "https://api.consensus.app/v1/search"
_OPERATOR = logging.getLogger("essay_writer.research.search")

MAX_API_BYTES = 2 * 1024 * 1024
API_TIMEOUT = 20.0
MAX_SEARCH_WORKERS = 4
MAX_UNPAYWALL_WORKERS = 4
MAX_FLOOR_CARD_HITS = 1_000
MAX_FLOOR_CARD_BYTES = 10 * 1024 * 1024
MAX_GATHER_FLOOR = 200
MAX_SEARCH_RESULTS = 100
MAX_UNPAYWALL_LOOKUPS = 60
_PAGE_CAP = 200
_QUOTA_CAP_DETAIL = "Usage quota cap reached for this billing period."
_DIG_DISK_SKIP = frozenset({"digest", "downloads", "abstract_files", "pdf_files"})

_NETWORK_ERRORS = (
    safe_url.Refused,
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    OSError,
)
_CONSENSUS_LOCK = threading.Lock()
_OPENALEX_GATE = threading.BoundedSemaphore(MAX_SEARCH_WORKERS)
_UNPAYWALL_GATE = threading.BoundedSemaphore(MAX_UNPAYWALL_WORKERS)


class LookupRefused(Exception):
    """A look-up service answered with an error, or the fetch never connected."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = int(status or 0)
        self.detail = detail

    def record(self) -> dict[str, Any]:
        """What the card keeps. The request key is never part of it."""
        return {"status": self.status, "detail": self.detail}


def _lookup_refused_record(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, LookupRefused):
        return exc.record()
    detail = str(exc).strip() or "the look-up did not answer"
    return LookupRefused(0, _student_lookup_detail(detail)).record()


def openalex_status() -> dict[str, Any]:
    """Whether OpenAlex sends a key. The key itself is never included."""
    return {"key_present": openalex_api_key() is not None}


def _active_lookup_secrets() -> list[str]:
    return [
        value.strip()
        for value in (openalex_api_key(), setup_store.consensus_api_key(), unpaywall_email())
        if isinstance(value, str) and value.strip()
    ]


def _redact_remote_detail(text: str) -> str:
    return debug_log.scrub(text)


def _url_contains_secret(url: str) -> bool:
    return url_contains_secret(url, [s for s in _active_lookup_secrets() if len(s) >= 4])


def _clean_remote_url(value: object) -> str | None:
    return valid_lookup_url(value, extra_secrets=_active_lookup_secrets())


def _clean_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _extract_error_strings(payload: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for name in ("detail", "message"):
        val = _clean_str(payload.get(name))
        if val:
            found.append(val)
    error_val = payload.get("error")
    if isinstance(error_val, dict):
        for name in ("message", "detail", "code"):
            val = _clean_str(error_val.get(name))
            if val:
                found.append(val)
    else:
        val = _clean_str(error_val)
        if val:
            found.append(val)
    code = _clean_str(payload.get("code"))
    if code:
        found.append(code)
    return found


def _refusal_detail(status: int, body: bytes) -> str:
    """One short reason from the error body. Never a request key."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        payload = None
    candidates = _extract_error_strings(payload) if isinstance(payload, dict) else []
    if status == 429 and safe_url.is_quota_cap_body(body):
        for candidate in candidates:
            if " " in candidate:
                return _redact_remote_detail(candidate)[:200]
        return _QUOTA_CAP_DETAIL
    if candidates:
        return _redact_remote_detail(candidates[0])[:200]
    return f"HTTP {status}" if status else "the look-up did not answer"


def _student_lookup_detail(detail: str) -> str:
    """Card text. A resolved internal address is logged for the operator and removed here."""
    scrubbed = _redact_remote_detail(detail)
    match = NON_PUBLIC_ADDRESS_RE.search(scrubbed)
    if match is None:
        return scrubbed[:200]
    _OPERATOR.warning("look-up refused: non-public address")
    rest = scrubbed[match.end() :].lstrip(" .").removesuffix(">").rstrip()
    student = "the host resolves to a non-public address"
    if rest:
        student = f"{student}. {rest}"
    return _redact_remote_detail(student)[:200]


def _get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any] | None:
    """GET one look-up URL through safe_url. A refusal raises LookupRefused."""
    if resolver_mode() != "live":
        raise LookupRefused(0, "resolvers are disabled")
    try:
        with safe_url.open_url(
            url,
            timeout=API_TIMEOUT,
            max_bytes=MAX_API_BYTES,
            headers=headers or {},
            allowed_hosts=pinned_hosts_for_url(url, allowed=PINNED_SEARCH_HOSTS),
        ) as response:
            body = response.read()
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                raise LookupRefused(status, _refusal_detail(status, body))
            payload = json.loads(body.decode("utf-8"))
    except LookupRefused:
        raise
    except (json.JSONDecodeError, RecursionError):
        note("read-bad-json", severity="warn", disposition="fallback", tool="read", step="json")
        raise LookupRefused(0, "The look-up did not return JSON. Try this look-up again.") from None
    except _NETWORK_ERRORS as exc:
        detail = str(exc).strip() or "the look-up did not answer"
        raise LookupRefused(0, _student_lookup_detail(detail)) from None
    except ValueError:
        raise LookupRefused(0, "invalid request header") from None
    return payload if isinstance(payload, dict) else None


def _hit(
    title: object, year: object, doi: object, authors: object, source: str
) -> dict[str, Any] | None:
    return build_search_hit(
        title, year, doi, authors, source, url_contains_secret=_url_contains_secret
    )


def openalex_search(query: str, cursor: str | None = None) -> dict[str, Any]:
    if resolver_mode() != "live":
        return {"called": False, "skipped": "resolvers-off", "hits": []}
    params: dict[str, Any] = {"search": query, "per_page": 5}
    if isinstance(cursor, str) and cursor.strip():
        params["cursor"] = cursor.strip()
    if key := openalex_api_key():
        params["api_key"] = key
    url = OPENALEX_URL + "?" + urllib.parse.urlencode(params)
    try:
        with _OPENALEX_GATE:
            payload = _get_json(url, {"User-Agent": "essay-writer"})
    except (LookupRefused, *_NETWORK_ERRORS) as exc:
        return {
            "called": True,
            "hits": [],
            "miss": "openalex",
            "refused": _lookup_refused_record(exc),
        }
    if payload is None:
        return {"called": True, "hits": [], "miss": "openalex"}
    results = payload.get("results") or []
    row_count = len(results) if isinstance(results, list) else 0
    active_secrets = [s for s in _active_lookup_secrets() if len(s) >= 4]
    hits: list[dict[str, Any]] = []
    for work in results[:MAX_SEARCH_RESULTS] if isinstance(results, list) else ():
        if not isinstance(work, dict):
            continue
        authors = openalex_authors(work, extra_secrets=active_secrets)
        hit = _hit(
            work.get("title"), work.get("publication_year"), work.get("doi"), authors, "openalex"
        )
        if not hit:
            continue
        if is_retracted_source(work):
            hit["retracted"] = True
        if (raw_cited := openalex_cited_by_count(work)) is not None:
            hit["cited_by_count"] = raw_cited
        if topic := openalex_primary_topic(
            work, max_chars=OPENALEX_MAX_TOPIC_CHARS, extra_secrets=active_secrets
        ):
            hit["primary_topic"] = topic
        if abstract := openalex_abstract_from_index(
            work.get("abstract_inverted_index"),
            max_chars=MAX_ABSTRACT_CHARS,
            extra_secrets=active_secrets,
            drop_placeholder=True,
        ):
            hit["abstract"] = abstract
        hit.update(openalex_oa_urls(work, limit=5, extra_secrets=active_secrets))
        hit.update(openalex_biblio_fields(work, extra_secrets=active_secrets))
        hits.append(hit)
    body: dict[str, Any] = {"called": True, "hits": hits, "row_count": row_count}
    raw_meta = payload.get("meta")
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    next_cursor = meta.get("next_cursor")
    if isinstance(next_cursor, str) and (cursor_text := next_cursor.strip()) and row_count >= 5:
        if (
            not _url_contains_secret(cursor_text)
            and _redact_remote_detail(cursor_text) == cursor_text
        ):
            body["next_cursor"] = cursor_text
    return body


def consensus_search(query: str, page: int | None = None) -> dict[str, Any]:
    status = setup_store.consensus_status()
    if not status["enabled"]:
        return {"called": False, "tier": None, "hits": [], "remind": status["remind"]}
    if resolver_mode() != "live":
        return {"called": False, "tier": None, "hits": [], "skipped": "resolvers-off"}
    if not (key := setup_store.consensus_api_key()):
        return {"called": False, "tier": None, "hits": [], "remind": status["remind"]}
    params: dict[str, Any] = {"query": query}
    if isinstance(page, int) and not isinstance(page, bool) and page > 0:
        params["page"] = page
    url = CONSENSUS_URL + "?" + urllib.parse.urlencode(params)
    try:
        with _CONSENSUS_LOCK:
            payload = _get_json(url, {"x-api-key": key, "User-Agent": "essay-writer"})
    except (LookupRefused, *_NETWORK_ERRORS) as exc:
        return {
            "called": True,
            "tier": None,
            "hits": [],
            "miss": "consensus",
            "refused": _lookup_refused_record(exc),
        }
    if payload is None:
        return {"called": True, "tier": None, "hits": [], "miss": "consensus"}
    raw_tier = payload.get("plan") or payload.get("tier")
    tier = (
        _redact_remote_detail(raw_tier.strip()).casefold()
        if isinstance(raw_tier, str) and raw_tier.strip()
        else "unspecified"
    )
    raw_results = payload.get("results")
    row_count = len(raw_results) if isinstance(raw_results, list) else 0
    hits: list[dict[str, Any]] = []
    for paper in raw_results[:MAX_SEARCH_RESULTS] if isinstance(raw_results, list) else ():
        if not isinstance(paper, dict):
            continue
        hit = _hit(
            paper.get("title"),
            paper.get("publish_year") or paper.get("year"),
            paper.get("doi"),
            paper.get("authors"),
            "consensus",
        )
        if not hit:
            continue
        if isinstance((abstract := paper.get("abstract")), str):
            cleaned_abs = _redact_remote_detail(strip_jats_html(abstract).strip())
            if cleaned_abs and not is_placeholder_abstract(cleaned_abs):
                hit["abstract"] = cleaned_abs[:MAX_ABSTRACT_CHARS]
        if journal := biblio_text(paper.get("journal_name")):
            hit["journal"] = journal
        for field in ("pages", "volume", "issue"):
            if cleaned := biblio_text(paper.get(field)):
                hit[field] = cleaned
        if url_val := _clean_remote_url(paper.get("url")):
            hit["url"] = url_val
        hits.append(hit)
    page_size = payload.get("page_size")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size <= 0:
        page_size = 20
    body: dict[str, Any] = {"called": True, "tier": tier, "hits": hits, "row_count": row_count}
    next_page = payload.get("next_page")
    has_next = isinstance(next_page, int) and not isinstance(next_page, bool) and next_page > 0
    if payload.get("is_end") is True or not has_next:
        return body
    if setup_store.consensus_paid_flag() == "1":
        body["next_page"] = next_page
    elif row_count >= page_size or has_next:
        body["pagination"] = "This plan does not return another page."
    return body


def unpaywall_lookup(doi: str) -> dict[str, Any]:
    if not (email := unpaywall_email()):
        return {"called": False, "skipped": "no-email", "doi": doi}
    if resolver_mode() != "live":
        return {"called": False, "skipped": "resolvers-off", "doi": doi}
    try:
        url = unpaywall_doi_url(doi, email)
    except ValueError:
        return {"called": False, "skipped": "invalid-doi", "doi": doi}
    try:
        with _UNPAYWALL_GATE:
            payload = _get_json(url, {"User-Agent": "essay-writer"})
    except (LookupRefused, *_NETWORK_ERRORS) as exc:
        return {
            "called": True,
            "doi": doi,
            "oa_url": None,
            "miss": "unpaywall",
            "refused": _lookup_refused_record(exc),
        }
    if payload is None:
        return {"called": True, "doi": doi, "oa_url": None, "miss": "unpaywall"}
    location = payload.get("best_oa_location")
    oa_url = (
        _clean_remote_url(location.get("url_for_pdf")) or _clean_remote_url(location.get("url"))
        if isinstance(location, dict)
        else None
    )
    row: dict[str, Any] = {"called": True, "doi": doi, "oa_url": oa_url}
    if mirrors := [
        cleaned
        for raw_url in extract_unpaywall_oa_urls(payload, limit=5)
        if (cleaned := _clean_remote_url(raw_url))
    ]:
        row["oa_urls"] = mirrors
    if isinstance((title := payload.get("title")), str) and (
        cleaned_title := _redact_remote_detail(strip_jats_html(title))[
            :MAX_REGISTRY_TITLE_CHARS
        ].rstrip()
    ):
        row["title"] = cleaned_title
    if clean_year := parse_calendar_year(payload.get("year")):
        row["year"] = clean_year
    return row


def _pdf_dois(downloads: object) -> set[str]:
    if not isinstance(downloads, dict):
        return set()
    return {
        key
        for paper in downloads.get("papers") or ()
        if isinstance(paper, dict) and (key := canonical_doi(paper.get("doi")))
    }


def _index_lookup_hit(
    index: dict[str, dict[str, str]], hit: dict[str, Any], *, author: bool
) -> None:
    details = {
        field: value
        for field, value in provided_details(hit).items()
        if field in PDF_LOOKUP_FIELDS and (author or field != "author")
    }
    if not details:
        return
    keys: list[str] = []
    if doi := details.get("doi"):
        keys.append("doi:" + doi)
    for field in ("locator", "path"):
        if norm := normalize_locator(hit.get(field)):
            keys.append(f"locator:{norm}")
    for field in ("pdf_url", "oa_url", "url"):
        if raw_url := _clean_str(hit.get(field)):
            keys.append(f"url:{raw_url}")
    if (title := details.get("title")) and (writer := details.get("author")):
        keys.append(f"work:{fold_lookup(title)}|{fold_lookup(writer)}")
    for key in keys:
        fill_blank_details(index.setdefault(key, {}), details)


def _lookup_index(card: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Look-up author, year, title, and DOI (Unpaywall fills blank non-author fields only)."""
    index: dict[str, dict[str, str]] = {}
    for key in ("openalex", "consensus"):
        block = card.get(key)
        for hit in slot_hits(block) if isinstance(block, dict) else ():
            _index_lookup_hit(index, hit, author=True)
    for item in card.get("unpaywall") or () if isinstance(card.get("unpaywall"), list) else ():
        if isinstance(item, dict):
            _index_lookup_hit(index, item, author=False)
    return index


def _paper_lookup_keys(paper: dict[str, Any]) -> list[str]:
    """DOI, then URL, then locator, then title with author. A bare title is not a key."""
    keys: list[str] = []
    if doi := canonical_doi(paper.get("doi")):
        keys.append("doi:" + doi)
    if url := _clean_str(paper.get("url")):
        keys.append("url:" + url)
    if path := normalize_locator(paper.get("path")):
        keys.append("locator:" + path)
    author = (
        lookup_author(paper)
        if isinstance(paper.get("author"), list)
        else _clean_str(paper.get("author"))
    )
    if (title := _clean_str(paper.get("title"))) and author:
        keys.append(f"work:{fold_lookup(title)}|{fold_lookup(author)}")
    return keys


def _save_lookup_pdfs(card: dict[str, Any], papers: object) -> list[dict[str, Any]]:
    """Copy look-up author, year, title, and DOI onto each kept PDF."""
    if not isinstance(papers, list) or not papers:
        return []
    index = _lookup_index(card)
    saved: list[dict[str, Any]] = []
    for paper in papers:
        if not isinstance(paper, dict) or not (locator := normalize_locator(paper.get("path"))):
            continue
        details = next(
            (found for key in _paper_lookup_keys(paper) if (found := index.get(key))), {}
        )
        present = {
            field: value.strip()
            for field in PDF_LOOKUP_FIELDS
            if isinstance((value := details.get(field)), str) and value.strip()
        }
        if present:
            saved.append(
                {
                    "locator": locator,
                    **present,
                    "field_sources": dict.fromkeys(present, LOOKUP),
                }
            )
    return saved


def _open_candidates(card: dict[str, Any]) -> list[dict[str, Any]]:
    """OpenAlex and Unpaywall PDF or open-access URLs already on the card (excluding retracted)."""
    retracted_dois = retracted_dois_in_search_card(card)
    retracted_titles = retracted_titles_in_search_card(card)
    titles: dict[str, str] = {}
    for hit in (*card["openalex"]["hits"], *card["consensus"]["hits"]):
        if not isinstance(hit, dict) or is_retracted_in_index(
            hit, retracted_dois, retracted_titles
        ):
            continue
        if (doi_key := canonical_doi(hit.get("doi"))) and (title := _clean_str(hit.get("title"))):
            titles[doi_key] = title

    unpaywall_mirrors: dict[str, list[str]] = {}
    for item in card.get("unpaywall") or ():
        if not isinstance(item, dict) or is_retracted_in_index(
            item, retracted_dois, retracted_titles
        ):
            continue
        if doi_key := canonical_doi(item.get("doi")):
            bucket = unpaywall_mirrors.setdefault(doi_key, [])
            append_unique_urls(bucket, item.get("oa_urls"))
            append_unique_urls(bucket, [item.get("oa_url")])

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(url: str | None, doi: object, title: object, mirrors: list[str] | None = None) -> None:
        if url is None or url in seen:
            return
        doi_key = canonical_doi(doi)
        named = _clean_str(title) or (titles.get(doi_key, "") if doi_key else "")
        probe = {k: v for k, v in (("doi", doi_key), ("title", named)) if v}
        if is_retracted_in_index(probe, retracted_dois, retracted_titles):
            return
        seen.add(url)
        candidate: dict[str, Any] = {"url": url}
        if doi_val := (doi_key or _clean_str(doi)):
            candidate["doi"] = doi_val
        if named:
            candidate["title"] = named
        if mirrors and (fallbacks := [m for m in mirrors if m != url][:4]):
            candidate["fallback_urls"] = fallbacks
        candidates.append(candidate)

    for hit in card["openalex"]["hits"]:
        if not isinstance(hit, dict) or is_retracted_in_index(
            hit, retracted_dois, retracted_titles
        ):
            continue
        doi_key = canonical_doi(hit.get("doi"))
        mirrors: list[str] = []
        append_unique_urls(mirrors, hit.get("oa_urls"))
        if doi_key and doi_key in unpaywall_mirrors:
            append_unique_urls(mirrors, unpaywall_mirrors[doi_key])
        add(http_url(hit.get("pdf_url")), hit.get("doi"), hit.get("title"), mirrors)
        add(http_url(hit.get("oa_url")), hit.get("doi"), hit.get("title"), mirrors)
    for item in card["unpaywall"]:
        if not isinstance(item, dict) or is_retracted_in_index(
            item, retracted_dois, retracted_titles
        ):
            continue
        up_mirrors: list[str] = []
        append_unique_urls(up_mirrors, item.get("oa_urls"))
        add(http_url(item.get("oa_url")), item.get("doi"), item.get("title"), up_mirrors)

    primary_urls = {cand["url"] for cand in candidates}
    for cand in candidates:
        if isinstance((raw_fb := cand.get("fallback_urls")), list):
            if trimmed := [u for u in raw_fb if u not in primary_urls]:
                cand["fallback_urls"] = trimmed
            else:
                cand.pop("fallback_urls", None)
    return candidates


def _new_question_slot(text: str, role: str) -> dict[str, Any]:
    return {
        "question": text,
        "role": role,
        "openalex": {"called": False, "hits": []},
        "consensus": {"called": False, "tier": None, "hits": [], "remind": ""},
        "unpaywall": [],
        "crossref": {"called": False, "note": CROSSREF_NOTE},
        "gaps": [],
    }


def _refresh_gaps(slot: dict[str, Any]) -> None:
    gaps: list[dict[str, Any]] = []
    for hit in slot_hits(slot["openalex"]) + slot_hits(slot["consensus"]):
        if not is_gap(hit):
            continue
        gap: dict[str, Any] = {
            field: val for field in ("title", "year", "doi") if (val := _clean_str(hit.get(field)))
        }
        if isinstance((authors := hit.get("authors")), list):
            if names := [
                name.strip() for name in authors if isinstance(name, str) and name.strip()
            ]:
                gap["authors"] = names
        gaps.append(gap)
    slot["gaps"] = gaps


def _collect_unpaywall_dois(slot: dict[str, Any], seen: set[str]) -> list[str]:
    if not unpaywall_email():
        slot["unpaywall_skipped"] = "no-email"
    hits = slot_hits(slot["openalex"]) + slot_hits(slot["consensus"])
    retracted_dois, retracted_titles = retracted_sets_from_hits(hits)
    pending: list[str] = []
    for hit in hits:
        if len(seen) >= MAX_UNPAYWALL_LOOKUPS:
            break
        if is_retracted_in_index(hit, retracted_dois, retracted_titles):
            continue
        if (doi_key := canonical_doi(hit.get("doi"))) and doi_key not in seen:
            seen.add(doi_key)
            pending.append(doi_key)
    return pending


def _remember_unpaywall_slots(slots: list[dict[str, Any]], seen: set[str]) -> None:
    jobs = [
        (idx, doi) for idx, slot in enumerate(slots) for doi in _collect_unpaywall_dois(slot, seen)
    ]
    if not jobs:
        return
    workers = max(1, min(int(MAX_UNPAYWALL_WORKERS), len(jobs)))
    if workers <= 1 or not unpaywall_email() or resolver_mode() != "live":
        for idx, doi in jobs:
            slots[idx]["unpaywall"].append(unpaywall_lookup(doi))
        return
    bound_root = bound_workspace_root()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures: list[tuple[int, Future[dict[str, Any]]]] = [
            (
                idx,
                pool.submit(
                    call_in_context, bound_root, contextvars.copy_context(), unpaywall_lookup, doi
                ),
            )
            for idx, doi in jobs
        ]
        for idx, future in futures:
            slots[idx]["unpaywall"].append(future.result())


def _is_quota_cap_refusal(body: dict[str, Any]) -> bool:
    refused = body.get("refused")
    return (
        isinstance(refused, dict)
        and refused.get("status") == 429
        and isinstance((detail := refused.get("detail")), str)
        and safe_url.is_quota_cap_text(detail)
    )


def _quota_skipped_consensus(refused: dict[str, Any]) -> dict[str, Any]:
    return {
        "called": False,
        "tier": None,
        "hits": [],
        "miss": "consensus",
        "refused": dict(refused),
    }


def _run_consensus_slots(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    quota_refused: dict[str, Any] | None = None
    for slot in slots:
        if quota_refused is not None:
            results.append(_quota_skipped_consensus(quota_refused))
            continue
        body = consensus_search(slot["question"])
        results.append(body)
        if _is_quota_cap_refusal(body):
            quota_refused = dict(body["refused"])
    return results


def _run_initial_searches(
    slots: list[dict[str, Any]],
    question: str,
    resume: str | None,
    status: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cursors = [resume if same_question(slot["question"], question) else None for slot in slots]
    run_consensus_async = bool(status.get("enabled")) and resolver_mode() == "live"
    workers = max(1, min(int(MAX_SEARCH_WORKERS), len(slots) + int(run_consensus_async)))
    if workers <= 1 or resolver_mode() != "live":
        return (
            [openalex_search(s["question"], cursor=c) for s, c in zip(slots, cursors, strict=True)],
            _run_consensus_slots(slots),
        )
    bound_root = bound_workspace_root()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        consensus_future: Future[list[dict[str, Any]]] | None = (
            pool.submit(
                call_in_context, bound_root, contextvars.copy_context(), _run_consensus_slots, slots
            )
            if run_consensus_async
            else None
        )
        oa_futures = [
            pool.submit(
                call_in_context,
                bound_root,
                contextvars.copy_context(),
                openalex_search,
                s["question"],
                c,
            )
            for s, c in zip(slots, cursors, strict=True)
        ]
        return (
            [f.result() for f in oa_futures],
            consensus_future.result()
            if consensus_future is not None
            else _run_consensus_slots(slots),
        )


def _apply_provider_hits(
    slot: dict[str, Any],
    provider: str,
    body: dict[str, Any],
    *,
    cursor_key: str,
    extend: bool,
) -> bool:
    current = slot[provider]
    current["called"] = body.get("called", False)
    if body.get("skipped"):
        current["skipped"] = body["skipped"]
    if body.get("refused"):
        current["refused"] = body["refused"]
        current["miss"] = body.get("miss", provider)
        current.pop(cursor_key, None)
        _refresh_gaps(slot)
        return False
    hits = list(current.get("hits") or []) if extend else []
    hits.extend(hit for hit in body.get("hits") or () if isinstance(hit, dict))
    current["hits"] = hits
    current.pop("refused", None)
    return True


def _take_openalex(slot: dict[str, Any], body: dict[str, Any], *, extend: bool) -> None:
    if not _apply_provider_hits(slot, "openalex", body, cursor_key="next_cursor", extend=extend):
        return
    current = slot["openalex"]
    if cursor := _clean_str(body.get("next_cursor")):
        current["next_cursor"] = cursor
    else:
        current.pop("next_cursor", None)
    _refresh_gaps(slot)


def _take_consensus(
    slot: dict[str, Any],
    body: dict[str, Any],
    status: dict[str, Any],
    *,
    extend: bool,
) -> None:
    current = slot["consensus"]
    current.update(
        tier=body.get("tier"),
        switch=status["switch"],
        enabled=status["enabled"],
        key_present=status["key_present"],
        remind=body.get("remind") or status["remind"],
    )
    if not _apply_provider_hits(slot, "consensus", body, cursor_key="next_page", extend=extend):
        return
    if pagination := _clean_str(body.get("pagination")):
        current["pagination"] = pagination
        current.pop("next_page", None)
    elif isinstance((nxt := body.get("next_page")), int) and not isinstance(nxt, bool) and nxt > 0:
        current["next_page"] = nxt
        current.pop("pagination", None)
    else:
        current.pop("next_page", None)
    _refresh_gaps(slot)


def _non_retracted_slot_records(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    all_hits = [
        hit for slot in slots for hit in slot_hits(slot["openalex"]) + slot_hits(slot["consensus"])
    ]
    retracted_dois, retracted_titles = retracted_sets_from_hits(all_hits)
    return [
        hit
        for hit in all_hits
        if work_key(hit) and not is_retracted_in_index(hit, retracted_dois, retracted_titles)
    ]


def _count_slots(slots: list[dict[str, Any]]) -> int:
    return len(distinct_works(_non_retracted_slot_records(slots)))


def _count_slots_with_relevance(
    slots: list[dict[str, Any]],
    relevance_context: RelevanceContext,
    relevance_cache: dict[int, bool] | None = None,
) -> tuple[int, int]:
    records = _non_retracted_slot_records(slots)
    cache = relevance_cache if relevance_cache is not None else {}
    relevant: list[dict[str, Any]] = []
    for hit in records:
        hit_id = id(hit)
        if (is_rel := cache.get(hit_id)) is None:
            is_rel = score_candidate_relevance(hit, relevance_context).band != "off_topic"
            cache[hit_id] = is_rel
        if is_rel:
            relevant.append(hit)
    return len(distinct_works(records)), len(distinct_works(relevant))


def _resume_cursor(essay_id: str, question: str) -> str | None:
    """The OpenAlex cursor saved when the page budget stopped the previous gather."""
    stored = load_search_card(essay_id)
    if not stored or not isinstance((saved_q := stored.get("question")), str):
        return None
    if not same_question(saved_q, question):
        return None
    gather = stored.get("gather")
    if isinstance(gather, dict) and (cursor := _clean_str(gather.get("openalex_cursor"))):
        return cursor
    return None


def _further_page(slots: list[dict[str, Any]]) -> bool:
    for slot in slots:
        oa, cs = slot.get("openalex"), slot.get("consensus")
        if isinstance(oa, dict) and oa.get("next_cursor") and not oa.get("refused"):
            return True
        if isinstance(cs, dict) and isinstance(cs.get("next_page"), int) and not cs.get("refused"):
            return True
    return False


def _slot_value_bytes(val: object) -> int:
    if isinstance(val, str):
        return len(val)
    return sum(len(x) for x in val if isinstance(x, str)) if isinstance(val, list) else 0


def _slots_over_budget(slots: list[dict[str, Any]]) -> bool:
    total_hits = total_bytes = 0
    for item_slot in slots:
        oa_cs = slot_hits(item_slot["openalex"]) + slot_hits(item_slot["consensus"])
        total_hits += len(oa_cs)
        if total_hits >= MAX_FLOOR_CARD_HITS:
            return True
        up_rows = [u for u in item_slot.get("unpaywall") or () if isinstance(u, dict)]
        for entry in (*oa_cs, *up_rows):
            total_bytes += sum(_slot_value_bytes(val) for val in entry.values())
            if total_bytes >= MAX_FLOOR_CARD_BYTES:
                return True
    return False


def _gather_floor_slots(
    question: str,
    essay_id: str,
    reply: Any,
    target_words: int | None,
    gather_floor: int | None,
    relevance_context: RelevanceContext | None,
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    floor_kwargs = {
        k: v
        for k, v in (("target_words", target_words), ("gather_floor", gather_floor))
        if v is not None
    }
    floor = assignment_floor(essay_id, **floor_kwargs)
    searches = _min_sources.accept_smaller_questions(question, reply) or [question]
    status = setup_store.consensus_status()
    slots = [
        _new_question_slot(text, "confirmed" if same_question(text, question) else "split")
        for text in searches
    ]
    seen: set[str] = set()
    seen_cursors: set[str] = set()
    seen_pages: set[tuple[str, int]] = set()
    resume = _resume_cursor(essay_id, question)
    if resume:
        seen_cursors.add(resume)
    report_progress(1, 3, "Searching academic databases for sources")
    oa_results, cs_results = _run_initial_searches(slots, question, resume, status)
    consensus_quota_refused: dict[str, Any] | None = None
    for slot, oa_body, cs_body in zip(slots, oa_results, cs_results, strict=True):
        _take_openalex(slot, oa_body, extend=False)
        _take_consensus(slot, cs_body, status, extend=False)
        if consensus_quota_refused is None and _is_quota_cap_refusal(cs_body):
            consensus_quota_refused = dict(cs_body["refused"])
    report_progress(2, 3, "Checking open-access copies for search results")
    _remember_unpaywall_slots(slots, seen)
    relevance_cache: dict[int, bool] = {}

    def _measure() -> tuple[int, int]:
        if relevance_context is None:
            raw = _count_slots(slots)
            return raw, raw
        return _count_slots_with_relevance(slots, relevance_context, relevance_cache)

    raw_count, count = _measure()
    raw_floor = floor.get("floor")
    needed = max(
        1,
        min(
            raw_floor
            if isinstance(raw_floor, int) and not isinstance(raw_floor, bool)
            else rate_for_words(None),
            MAX_GATHER_FLOOR,
        ),
    )
    pages = 0

    def _advance(slot: dict[str, Any]) -> bool:
        nonlocal pages, raw_count, count
        _remember_unpaywall_slots([slot], seen)
        pages += 1
        raw_count, count = _measure()
        return count >= needed or pages >= _PAGE_CAP

    while count < needed and pages < _PAGE_CAP and not _slots_over_budget(slots):
        moved = False
        for slot in slots:
            if count >= needed or _slots_over_budget(slots):
                break
            cursor = slot["openalex"].get("next_cursor")
            if isinstance(cursor, str) and cursor in seen_cursors:
                slot["openalex"].pop("next_cursor", None)
                slot["openalex"]["page_stop"] = (
                    "This page repeated a cursor. The gather stops on this page. "
                    "Try the look-up again."
                )
                note(
                    "page-cursor-repeat",
                    severity="warn",
                    disposition="fallback",
                    tool="read",
                    step="page",
                )
                cursor = None
            if isinstance(cursor, str) and not slot["openalex"].get("refused"):
                seen_cursors.add(cursor)
                _take_openalex(slot, openalex_search(slot["question"], cursor=cursor), extend=True)
                moved = True
                if _advance(slot):
                    break
            next_page = slot["consensus"].get("next_page")
            page_key = (slot["question"], next_page) if isinstance(next_page, int) else None
            if page_key is not None and page_key in seen_pages:
                slot["consensus"].pop("next_page", None)
                page_key = None
            if page_key is not None and not slot["consensus"].get("refused"):
                seen_pages.add(page_key)
                slot["consensus"].pop("next_page", None)
                if consensus_quota_refused is not None:
                    _take_consensus(
                        slot, _quota_skipped_consensus(consensus_quota_refused), status, extend=True
                    )
                    continue
                page_body = consensus_search(slot["question"], page=next_page)
                if _is_quota_cap_refusal(page_body):
                    consensus_quota_refused = dict(page_body["refused"])
                _take_consensus(slot, page_body, status, extend=True)
                moved = True
                if _advance(slot):
                    break
        if not moved:
            break
    page_capped = pages >= _PAGE_CAP and count < needed
    page_cursor = next(
        (
            raw.strip()
            for slot in slots
            if page_capped
            and isinstance((raw := slot["openalex"].get("next_cursor")), str)
            and raw.strip()
        ),
        None,
    )
    gather = decide_gather(
        slots,
        floor,
        count,
        _further_page(slots),
        len(distinct_works(saved_upload_records(essay_id))),
        page_capped=page_capped,
        page_cursor=page_cursor,
    )
    if relevance_context is not None:
        gather.update(raw_count=raw_count, relevant_count=count)
    return searches, slots, status, gather


search_cards.register_floor_gatherer(_gather_floor_slots)


def _dig_lookup_body(card: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in card.items() if key not in _DIG_DISK_SKIP}


def _dig_already_confirmed(essay_id: str, query: str, digest: str, card: dict[str, Any]) -> bool:
    stored = load_search_card(essay_id)
    return (
        bool(stored)
        and stored.get("query") == query
        and stored.get("digest") == digest
        and _dig_lookup_body(stored) == _dig_lookup_body(card)
    )


def _stored_dig_card(record: dict[str, Any]) -> dict[str, Any] | None:
    card = record.get("shown")
    if (
        isinstance(card, dict)
        and isinstance(card.get("openalex"), dict)
        and isinstance(card.get("consensus"), dict)
        and isinstance(card.get("unpaywall"), list)
    ):
        return card
    return None


_MERGEABLE_HIT_FIELDS: tuple[str, ...] = (
    "abstract",
    "abstract_snippet",
    "primary_topic",
    "cited_by_count",
    "decision",
)


def _has_hit_field(record: dict[str, Any], field: str) -> bool:
    val = record.get(field)
    if field in {"abstract", "abstract_snippet"}:
        return isinstance(val, str) and bool(val.strip()) and not is_placeholder_abstract(val)
    if field == "title":
        return isinstance(val, str) and bool(val.strip())
    if field == "primary_topic":
        if isinstance(val, str):
            return bool(val.strip())
        if isinstance(val, dict):
            display = val.get("display_name")
            return isinstance(display, str) and bool(display.strip())
        return False
    if field == "cited_by_count":
        return isinstance(val, int) and not isinstance(val, bool)
    if field == "decision":
        return isinstance(val, dict) and bool(val)
    return val is not None


def _copy_missing_hit_fields(target: dict[str, Any], source: dict[str, Any]) -> None:
    for field in _MERGEABLE_HIT_FIELDS:
        if not _has_hit_field(target, field) and _has_hit_field(source, field):
            val = source[field]
            target[field] = (
                dict(val)
                if field in {"decision", "primary_topic"} and isinstance(val, dict)
                else val
            )


def _merge_missing_hit_fields(target: dict[str, Any], source: dict[str, Any]) -> None:
    _copy_missing_hit_fields(target, source)
    if not _has_hit_field(target, "title") and _has_hit_field(source, "title"):
        target["title"] = source["title"].strip()
    source_pdf = http_url(source.get("pdf_url"))
    source_oa = http_url(source.get("oa_url"))
    if source_pdf and not http_url(target.get("pdf_url")):
        target["pdf_url"] = source_pdf
    if source_oa and not http_url(target.get("oa_url")):
        target["oa_url"] = source_oa


def _can_share_preprint_title(left_doi: str, right_doi: str) -> bool:
    return (
        not left_doi
        or not right_doi
        or left_doi == right_doi
        or (is_preprint_doi(left_doi) != is_preprint_doi(right_doi))
    )


def _filter_candidates_for_relevance(
    card: dict[str, Any],
    candidates: list[dict[str, Any]],
    relevance_context: RelevanceContext,
) -> list[dict[str, Any]]:
    retracted_dois = retracted_dois_in_search_card(card)
    retracted_titles = retracted_titles_in_search_card(card)
    by_doi: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    pdf_urls: set[str] = set()
    oa_urls: set[str] = set()

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        if not isinstance(block, dict):
            continue
        for hit in slot_hits(block):
            if is_retracted_in_index(hit, retracted_dois, retracted_titles):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            title_key = normalized_title_key(hit.get("title"))
            if doi_key:
                existing = by_doi.get(doi_key)
                if existing is None:
                    merged_hit = dict(hit)
                    by_doi[doi_key] = merged_hit
                else:
                    _merge_missing_hit_fields(existing, hit)
                    merged_hit = existing
            else:
                merged_hit = dict(hit)
            if title_key:
                existing_title = by_title.get(title_key)
                if existing_title is None:
                    by_title[title_key] = merged_hit
                elif _can_share_preprint_title(doi_key, canonical_doi(existing_title.get("doi"))):
                    _merge_missing_hit_fields(existing_title, merged_hit)
                    _merge_missing_hit_fields(merged_hit, existing_title)
            pdf_url = http_url(hit.get("pdf_url"))
            oa_url = http_url(hit.get("oa_url"))
            if pdf_url:
                pdf_urls.add(pdf_url)
                by_url.setdefault(pdf_url, merged_hit)
            if oa_url:
                oa_urls.add(oa_url)
                by_url.setdefault(oa_url, merged_hit)

    enriched: list[dict[str, Any]] = []
    for row in candidates:
        if is_retracted_in_index(row, retracted_dois, retracted_titles):
            continue
        item = dict(row)
        doi_key = canonical_doi(row.get("doi"))
        row_url = row.get("url")
        title_key = normalized_title_key(row.get("title"))
        matched_hit: dict[str, Any] | None = by_doi.get(doi_key) if doi_key else None
        if matched_hit is None and isinstance(row_url, str):
            matched_hit = by_url.get(row_url)
        if matched_hit is None and title_key:
            matched_hit = by_title.get(title_key)
        title_hit = by_title.get(title_key) if title_key else None
        if matched_hit is not None:
            _copy_missing_hit_fields(item, matched_hit)
            if not _has_hit_field(item, "abstract") and _has_hit_field(item, "abstract_snippet"):
                item["abstract"] = item["abstract_snippet"]
            hit_title = matched_hit.get("title")
            if not item.get("title") and isinstance(hit_title, str) and hit_title.strip():
                item["title"] = hit_title.strip()
        if (
            title_hit is not None
            and title_hit is not matched_hit
            and _can_share_preprint_title(doi_key, canonical_doi(title_hit.get("doi")))
        ):
            _copy_missing_hit_fields(item, title_hit)
            if not _has_hit_field(item, "abstract") and _has_hit_field(item, "abstract_snippet"):
                item["abstract"] = item["abstract_snippet"]
        hit_pdf_url = http_url(matched_hit.get("pdf_url")) if matched_hit is not None else None
        hit_oa_url = http_url(matched_hit.get("oa_url")) if matched_hit is not None else None
        has_row_url = isinstance(row_url, str) and bool(row_url.strip())
        assign_candidate_urls(
            item,
            row_url if isinstance(row_url, str) else "",
            hit_pdf_url,
            hit_oa_url,
            pdf_urls,
            oa_urls,
            has_row_url=has_row_url,
        )
        enriched.append(item)

    ranked = rank_and_filter_candidates(
        enriched,
        relevance_context,
        dedupe_by_doi=True,
        decision_order=extract_decision_order(card),
    )
    return [compact_candidate_row(row) for row in ranked]


def _decision_hit_key(hit: dict[str, Any]) -> str:
    if doi_key := canonical_doi(hit.get("doi")):
        return f"doi:{doi_key}"
    if title_key := normalized_title_key(hit.get("title")):
        return f"title:{title_key}"
    return ""


def _apply_decision_rerank_to_card(
    card: dict[str, Any],
    relevance_context: RelevanceContext | None,
    *,
    essay_id: str | None = None,
) -> None:
    if relevance_context is None or resolver_mode() != "live":
        return
    hits = _card_hits_for_summary(card)
    if not hits:
        return
    sentinel_out: dict[str, bool] = {}
    fallback_out: dict[str, Any] = {}
    provenance_out: dict[str, Any] = {}
    reranked = rerank_search_candidates(
        hits,
        relevance_context,
        dedupe_by_doi=True,
        apply_max_downloads=False,
        skip_off_topic=False,
        is_live=lambda: resolver_mode() == "live",
        sentinel_out=sentinel_out,
        fallback_out=fallback_out,
        provenance_out=provenance_out,
    )
    if essay_id and provenance_out:
        try:
            target_dir = work_dir(essay_id)
            record_decision_provenance_run(
                target_dir,
                stage="discovery_rerank",
                providers_used=provenance_out.get("providers_used") or (),
                fallback_hops=provenance_out.get("fallback_hops") or (),
                items_checked=provenance_out.get("items_checked"),
                is_archived=is_archived_dir(target_dir, essay_id),
                essay_id=essay_id,
            )
        except (OSError, ValueError):
            pass
    if sentinel_out.get("prompt_injection_detected") is True:
        card["untrusted_source_warning"] = True
    if fallback_out:
        card["decision_fallback"] = dict(fallback_out)
    if reranked is None:
        return

    by_doi: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    decision_order: list[str] = []
    seen_order: set[str] = set()
    for cand, outcome in reranked:
        if (key := _decision_hit_key(cand)) and key not in seen_order:
            seen_order.add(key)
            decision_order.append(key)
        if not outcome.decision_applied:
            continue
        dec_record = decision_record_from_outcome(outcome)
        if doi_k := canonical_doi(cand.get("doi")):
            by_doi[doi_k] = dec_record
        if title_k := normalized_title_key(cand.get("title")):
            by_title[title_k] = dec_record

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        for hit in slot_hits(block) if isinstance(block, dict) else ():
            if is_retracted_source(hit):
                continue
            doi_k = canonical_doi(hit.get("doi"))
            title_k = normalized_title_key(hit.get("title"))
            matched = (by_doi.get(doi_k) if doi_k else None) or (
                by_title.get(title_k) if title_k else None
            )
            if matched is not None:
                hit["decision"] = dict(matched)
    if decision_order:
        card["decision_order"] = decision_order


def _attach_relevance_summary(
    body: dict[str, Any],
    card: dict[str, Any],
    relevance_context: RelevanceContext | None,
) -> None:
    if relevance_context is None:
        return
    summary_hits = _card_hits_for_summary(card)
    body["candidate_summary"] = summarize_candidates_for_host(
        summary_hits,
        relevance_context,
        decision_order=extract_decision_order(card),
    )
    body["uncovered_terms"] = find_uncovered_terms(summary_hits, relevance_context)


def essay_dig(
    essay_id: str,
    query: str,
    step: str | None = None,
    previewFingerprint: str | None = None,
    smallerQuestions: list[str] | None = None,
    *,
    question: str | None = None,
    target_words: int | None = None,
    gather_floor: int | None = None,
    relevance_context: RelevanceContext | None = None,
    backfill_abstracts: bool = False,
) -> dict[str, Any]:
    """Preview the local search results. Save writes the results that were shown."""
    if id_error := sequence_write_error(essay_id):
        return refuse(
            "essay-id", id_error, next="Choose an existing essay ID, then ask to search again."
        )
    if phase := phase_refusal(step):
        return phase
    if blocked := guard_write_door(work_dir(essay_id)):
        return blocked

    resolved_question = confirmed_question(essay_id)
    if not resolved_question and isinstance(question, str) and question.strip():
        resolved_question = question.strip()
    caller = query.strip() if isinstance(query, str) else ""
    if resolved_question:
        query = caller
    elif not caller:
        return refuse(
            "search",
            "Name the search query. An empty query does not invent papers.",
            next="Give a search query describing what you want to find, then try again.",
        )
    else:
        missing = parse_confirmed_question(resolved_question, required=True)
        reason = missing.reason if isinstance(missing, ContractRefusal) else ASK_QUESTION
        return refuse("search", reason, next=reason, stored=False, wrote=False)

    payload = {"essay_id": essay_id, "query": query}
    fingerprint = {"query": query}
    if step == PREVIEW:
        parsed_smaller = parse_smaller_questions(smallerQuestions, resolved_question)
        if isinstance(parsed_smaller, ContractRefusal):
            note(
                "smaller-questions",
                severity="info",
                disposition="fallback",
                tool="search",
                step="gather",
            )
            reply = None
        else:
            reply = list(parsed_smaller.questions)
        card_kwargs: dict[str, Any] = {
            k: v
            for k, v in (
                ("target_words", target_words),
                ("gather_floor", gather_floor),
                ("relevance_context", relevance_context),
            )
            if v is not None
        }
        card = _build_floor_card(resolved_question, essay_id, reply, **card_kwargs)
        card["query"] = query
        if backfill_abstracts and resolver_mode() == "live":
            oa_block = card.get("openalex")
            if (
                isinstance(oa_block, dict)
                and isinstance((oa_hits := oa_block.get("hits")), list)
                and oa_hits
            ):
                backfill_missing_abstracts(oa_hits, max_lookups=5)
        _apply_decision_rerank_to_card(card, relevance_context, essay_id=essay_id)
        report_progress(3, 3, "Search preview ready")
        body = _dig_reply(essay_id, query, step, card)
        _attach_relevance_summary(body, card, relevance_context)
        body["digest"] = save_draft(essay_id, TOOL, payload, fingerprint, shown=card)
        body["previewFingerprint"] = card_digest(payload, card)
        body["next"] = say(
            "This source card is not on disk yet. Choose Confirm to keep this step. "
            "Only look-up hits are listed."
        )
        if _open_candidates(card):
            body["next"] += " " + say(
                "Open copies are checked when you keep this step. Only a real PDF is saved."
                " An HTML page is not a paper."
            )
        return body

    ready = confirm_ready(
        essay_id, TOOL, payload, fingerprint, card_digest=previewFingerprint, require_card=True
    )
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    stored_card = _stored_dig_card(ready)
    if stored_card is None:
        return refuse(
            "preview",
            NO_MATCHING_DRAFT,
            next="Ask me to preview the search again before saving.",
            step=SAVE,
        )
    card = stored_card
    body = _dig_reply(essay_id, query, SAVE, card)
    _attach_relevance_summary(body, card, relevance_context)
    if _dig_already_confirmed(essay_id, query, str(ready.get("digest") or ""), card):
        body.update(
            wrote=False,
            stored=False,
            noop=True,
            digest=ready["digest"],
            json=f"{essay_id}/search-results.json",
            markdown=f"{essay_id}/search-results.md",
        )
        return body
    candidates = _open_candidates(card)
    if relevance_context is not None and candidates:
        candidates = _filter_candidates_for_relevance(card, candidates, relevance_context)
    if candidates:
        report_progress(0, len(candidates), "Starting open-access paper downloads")
        downloads = run_downloads(essay_id, candidates)
        reply_downloads = dict(downloads)
        if isinstance(downloads.get("links"), dict):
            body["links"] = downloads["links"]
            reply_downloads.pop("links", None)
        body["downloads"] = reply_downloads
        if downloads.get("ok"):
            card["downloads"] = {
                "papers": downloads.get("papers") or [],
                "failures": downloads.get("failures") or [],
                "stopped": bool(downloads.get("stopped")),
                "stop_reason": downloads.get("stop_reason"),
                "download_list": downloads.get("download_list"),
                "annotation": downloads.get("annotation"),
                "annotation_chat": downloads.get("annotation_chat"),
                "papers_zip": downloads.get("papers_zip"),
            }
        if isinstance(downloads.get("next"), str):
            body["next"] = downloads["next"]
    else:
        report_progress(1, 2, "Saving search results")
    downloads_body = body.get("downloads")
    if abstract_files := merge_pdf_files(
        load_prior_abstract_files(essay_id),
        _save_lookup_abstracts(essay_id, card, _pdf_dois(downloads_body)),
    ):
        card["abstract_files"] = abstract_files
        body["abstract_files"] = abstract_files
    papers = downloads_body.get("papers") if isinstance(downloads_body, dict) else None
    if pdf_files := merge_pdf_files(
        load_prior_pdf_files(essay_id), _save_lookup_pdfs(card, papers)
    ):
        card["pdf_files"] = pdf_files
        body["pdf_files"] = pdf_files
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    replace_text(folder / "search-results.md", _card_markdown(query, essay_id, card))
    save_search_card(essay_id, {**card, "digest": ready["digest"]})
    if not candidates:
        report_progress(2, 2, "Saved search results")
    body.update(
        wrote=True,
        stored=True,
        json=f"{essay_id}/search-results.json",
        markdown=f"{essay_id}/search-results.md",
        digest=ready["digest"],
    )
    return body
