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
import html
import http.client
import json
import logging
import re
import threading
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from essay_writer.brief.assignment_gate import confirmed_question
from essay_writer.decisions.audit_cache import is_archived_dir
from essay_writer.decisions.provenance_store import record_decision_provenance_run
from essay_writer.decisions.rerank import rerank_search_candidates
from essay_writer.diagnostics import redaction as debug_log
from essay_writer.diagnostics.incident import note
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    find_uncovered_terms,
    normalized_title_key,
    rank_and_filter_candidates,
    score_candidate_relevance,
    summarize_candidates_for_host,
)
from essay_writer.model_contract import (
    ContractRefusal,
    parse_confirmed_question,
    parse_smaller_questions,
)
from essay_writer.research import min_sources as _min_sources
from essay_writer.research import safe_url
from essay_writer.research.download_state import BUCKET_LABELS
from essay_writer.research.downloads import run_downloads
from essay_writer.research.min_sources import (
    ASK_QUESTION,
    CROSSREF_NOTE,
    assignment_floor,
    decide_gather,
    distinct_works,
    is_gap,
    question_lines,
    rate_for_words,
    saved_upload_records,
    work_key,
)
from essay_writer.research.resolvers import (
    backfill_missing_abstracts,
    openalex_api_key,
    resolver_mode,
    unpaywall_doi_url,
    unpaywall_email,
)
from essay_writer.research.search_state import (
    load_prior_abstract_files,
    load_prior_pdf_files,
    load_search_card,
    save_search_card,
)
from essay_writer.research.sources import (
    ABSTRACT_FIELDS,
    LOOKUP,
    PDF_LOOKUP_FIELDS,
    canonical_doi,
    field_is_known,
    field_value,
    is_retracted_source,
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
    bind_workspace_root,
    bound_workspace_root,
    module_code,
    sequence_write_error,
    uploads_dir,
    work_dir,
)
from essay_writer.workspace.roll_forward import omit_keepers_from_card

TOOL = "essay_search"
OPENALEX_URL = "https://api.openalex.org/works"
CONSENSUS_URL = "https://api.consensus.app/v1/search"
_OPERATOR = logging.getLogger("essay_writer.research.search")
_NON_PUBLIC_ADDRESS = re.compile(r"the host resolves to a non-public address \([^)]*\)")

UNPAYWALL_URL = "https://api.unpaywall.org/v2/"
MAX_API_BYTES = 2 * 1024 * 1024
API_TIMEOUT = 20.0
MAX_SAVED_ABSTRACTS = 20
MAX_SEARCH_WORKERS = 4
MAX_UNPAYWALL_WORKERS = 4
MAX_FLOOR_CARD_HITS = 1_000
MAX_FLOOR_CARD_BYTES = 10 * 1024 * 1024
MAX_GATHER_FLOOR = 200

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


def _call_in_context[T](
    bound_root: Path | None,
    ctx: contextvars.Context,
    fn: Callable[..., T],
    *args: Any,
    **kwargs: Any,
) -> T:
    """Run one worker task with the caller's bound workspace root and contextvars."""

    def _invoke() -> T:
        previous = bound_workspace_root()
        bind_workspace_root(bound_root)
        try:
            return fn(*args, **kwargs)
        finally:
            bind_workspace_root(previous)

    return ctx.run(_invoke)


def _lookup_refused_record(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, LookupRefused):
        return exc.record()
    detail = str(exc).strip() or "the look-up did not answer"
    return LookupRefused(0, _student_lookup_detail(detail)).record()


class LookupRefused(Exception):
    """A look-up service answered with an error, or the fetch never connected."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = int(status or 0)
        self.detail = detail

    def record(self) -> dict[str, Any]:
        """What the card keeps. The request key is never part of it."""
        return {"status": self.status, "detail": self.detail}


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
    for secret in _active_lookup_secrets():
        if len(secret) < 4:
            continue
        variants = (
            secret,
            urllib.parse.quote(secret, safe=""),
            urllib.parse.quote_plus(secret),
        )
        if any(variant in url or variant.casefold() in url.casefold() for variant in variants):
            return True
    return False


def _clean_remote_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or _url_contains_secret(cleaned):
        return None
    return cleaned


_QUOTA_CAP_DETAIL = "Usage quota cap reached for this billing period."


def _extract_error_strings(payload: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for name in ("detail", "message"):
        value = payload.get(name)
        if isinstance(value, str) and value.strip():
            found.append(value.strip())
    error_val = payload.get("error")
    if isinstance(error_val, dict):
        for name in ("message", "detail", "code"):
            value = error_val.get(name)
            if isinstance(value, str) and value.strip():
                found.append(value.strip())
    elif isinstance(error_val, str) and error_val.strip():
        found.append(error_val.strip())
    code_val = payload.get("code")
    if isinstance(code_val, str) and code_val.strip():
        found.append(code_val.strip())
    return found


def _refusal_detail(status: int, body: bytes) -> str:
    """One short reason from the error body. Never a request key."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    candidates = _extract_error_strings(payload) if isinstance(payload, dict) else []
    if status == 429 and safe_url.is_quota_cap_body(body):
        for candidate in candidates:
            if " " in candidate:
                return _redact_remote_detail(candidate[:4096])[:200]
        return _QUOTA_CAP_DETAIL
    if candidates:
        return _redact_remote_detail(candidates[0][:4096])[:200]
    return f"HTTP {status}" if status else "the look-up did not answer"


def _student_lookup_detail(detail: str) -> str:
    """Card text. A resolved internal address is logged for the operator and removed here."""
    scrubbed = _redact_remote_detail(detail)
    match = _NON_PUBLIC_ADDRESS.search(scrubbed)
    if match is None:
        return scrubbed[:200]
    _OPERATOR.warning("look-up refused: non-public address")
    rest = scrubbed[match.end() :].lstrip(" .")
    if rest.endswith(">"):
        rest = rest[:-1].rstrip()
    student = "the host resolves to a non-public address"
    if rest:
        student = f"{student}. {rest}"
    return _redact_remote_detail(student)[:200]


def _get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any] | None:
    """GET one look-up URL through safe_url. A refusal raises LookupRefused.

    The reason is kept so a bad key, an exhausted plan, or a blocked network
    is not reported to the student as "no papers found".
    """
    try:
        with safe_url.open_url(
            url,
            timeout=API_TIMEOUT,
            max_bytes=MAX_API_BYTES,
            headers=headers or {},
        ) as response:
            body = response.read()
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                raise LookupRefused(status, _refusal_detail(status, body))
            payload = json.loads(body.decode("utf-8"))
    except LookupRefused:
        raise
    except json.JSONDecodeError:
        note(
            "read-bad-json",
            severity="warn",
            disposition="fallback",
            tool="read",
            step="json",
        )
        raise LookupRefused(0, "The look-up did not return JSON. Try this look-up again.") from None
    except ValueError:
        raise LookupRefused(0, "invalid request header") from None
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
    ) as exc:
        detail = str(exc).strip() or "the look-up did not answer"
        raise LookupRefused(0, _student_lookup_detail(detail)) from None
    if not isinstance(payload, dict):
        return None
    return payload


MAX_ABSTRACT_WORDS = 2000
MAX_ABSTRACT_WORD_LEN = 200
MAX_ABSTRACT_CHARS = 20_000
MAX_SEARCH_RESULTS = 100
MAX_UNPAYWALL_LOOKUPS = 60


def _abstract_from_index(index: object) -> str:
    """Rebuild an OpenAlex abstract from its inverted index. No extra sentence."""
    if not isinstance(index, dict) or not index:
        return ""
    placed: list[tuple[int, str]] = []
    for word, spots in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(spots, list):
            continue
        clean_word = html.unescape(word.strip())[:MAX_ABSTRACT_WORD_LEN].strip()
        if not clean_word:
            continue
        for spot in spots:
            if isinstance(spot, bool) or not isinstance(spot, int):
                continue
            placed.append((spot, clean_word))
            if len(placed) >= MAX_ABSTRACT_WORDS:
                break
        if len(placed) >= MAX_ABSTRACT_WORDS:
            break
    if not placed:
        return ""
    placed.sort(key=lambda item: item[0])
    return re.sub(r"\s+", " ", " ".join(word for _spot, word in placed))[
        :MAX_ABSTRACT_CHARS
    ].strip()


def _clean_author_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _redact_remote_detail(re.sub(r"\s+", " ", html.unescape(value)).strip())


def _biblio_text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _redact_remote_detail(re.sub(r"\s+", " ", html.unescape(value)).strip())
    return ""


def _hit(
    title: object, year: object, doi: object, authors: object, source: str
) -> dict[str, Any] | None:
    if not isinstance(title, str):
        return None
    cleaned_title = _redact_remote_detail(re.sub(r"\s+", " ", html.unescape(title)).strip())
    if not cleaned_title:
        return None
    item: dict[str, Any] = {"title": cleaned_title, "source": source}
    if isinstance(year, int) and not isinstance(year, bool):
        item["year"] = str(year)
    elif isinstance(year, str) and year.strip().isdigit():
        item["year"] = year.strip()
    clean_doi = canonical_doi(doi)
    if clean_doi and not _url_contains_secret(clean_doi):
        item["doi"] = clean_doi
    names: list[str] = []
    if isinstance(authors, list):
        for author in authors:
            if isinstance(author, str):
                cleaned = _clean_author_name(author)
                if cleaned:
                    names.append(cleaned)
            elif isinstance(author, dict):
                cleaned = _clean_author_name(author.get("display_name") or author.get("name"))
                if cleaned:
                    names.append(cleaned)
    if names:
        item["authors"] = names
    return item


def _copy_openalex_biblio(hit: dict[str, Any], work: dict[str, Any]) -> None:
    """Keep official OpenAlex journal, volume, issue, and pages. Missing fields stay off."""
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        source_info = primary.get("source")
        if isinstance(source_info, dict):
            journal = _biblio_text(source_info.get("display_name"))
            if journal:
                hit["journal"] = journal
    biblio = work.get("biblio")
    if isinstance(biblio, dict):
        volume = _biblio_text(biblio.get("volume"))
        if volume:
            hit["volume"] = volume
        issue = _biblio_text(biblio.get("issue"))
        if issue:
            hit["issue"] = issue
        first = _biblio_text(biblio.get("first_page"))
        last = _biblio_text(biblio.get("last_page"))
        if first and last and first != last:
            hit["pages"] = f"{first}-{last}"
        elif first:
            hit["pages"] = first


def _copy_openalex_urls(hit: dict[str, Any], work: dict[str, Any]) -> None:
    """Keep official open-access and PDF URLs. A missing URL stays off the hit."""
    access = work.get("open_access")
    if isinstance(access, dict):
        oa_url = _clean_remote_url(access.get("oa_url"))
        if oa_url:
            hit["oa_url"] = oa_url
    best = work.get("best_oa_location")
    if isinstance(best, dict):
        pdf_url = _clean_remote_url(best.get("pdf_url"))
        if pdf_url:
            hit["pdf_url"] = pdf_url


def openalex_search(query: str, cursor: str | None = None) -> dict[str, Any]:
    if resolver_mode() == "off":
        return {"called": False, "skipped": "resolvers-off", "hits": []}
    # Official page size is per_page. mailto is ignored and is not sent.
    # A stored key goes as api_key. Keyless calls still run.
    # A later page follows the cursor the previous response returned.
    params: dict[str, Any] = {"search": query, "per_page": 5}
    if isinstance(cursor, str) and cursor.strip():
        params["cursor"] = cursor.strip()
    key = openalex_api_key()
    if key:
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
    hits: list[dict[str, Any]] = []
    for work in results[:MAX_SEARCH_RESULTS] if isinstance(results, list) else []:
        if not isinstance(work, dict):
            continue
        authorships = work.get("authorships") or []
        authors = []
        if isinstance(authorships, list):
            for item in authorships:
                if isinstance(item, dict):
                    authors.append(item.get("author") or {})
        hit = _hit(
            work.get("title"), work.get("publication_year"), work.get("doi"), authors, "openalex"
        )
        if hit:
            if work.get("is_retracted") is True:
                hit["retracted"] = True
            raw_cited = work.get("cited_by_count")
            if isinstance(raw_cited, int) and not isinstance(raw_cited, bool) and raw_cited >= 0:
                hit["cited_by_count"] = raw_cited
            raw_topic = work.get("primary_topic")
            if isinstance(raw_topic, dict):
                topic_name = raw_topic.get("display_name")
                if isinstance(topic_name, str):
                    cleaned_topic = _redact_remote_detail(
                        re.sub(r"\s+", " ", html.unescape(topic_name)).strip()
                    )[:120].strip()
                    if cleaned_topic:
                        hit["primary_topic"] = cleaned_topic
            abstract = _abstract_from_index(work.get("abstract_inverted_index"))
            if abstract:
                hit["abstract"] = _redact_remote_detail(abstract)[:MAX_ABSTRACT_CHARS]
            _copy_openalex_urls(hit, work)
            _copy_openalex_biblio(hit, work)
            hits.append(hit)
    body: dict[str, Any] = {"called": True, "hits": hits, "row_count": row_count}
    meta_value = payload.get("meta")
    meta = meta_value if isinstance(meta_value, dict) else {}
    next_cursor = meta.get("next_cursor")
    # A short page, or a missing cursor, has no further official page.
    if isinstance(next_cursor, str) and next_cursor.strip() and row_count >= 5:
        cursor_text = next_cursor.strip()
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
    if resolver_mode() == "off":
        return {"called": False, "tier": None, "hits": [], "skipped": "resolvers-off"}
    key = setup_store.consensus_api_key()
    if not key:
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
    tier = payload.get("plan") or payload.get("tier")
    if not isinstance(tier, str) or not tier.strip():
        tier = "unspecified"
    else:
        tier = _redact_remote_detail(tier.strip()).casefold()
    hits: list[dict[str, Any]] = []
    raw_results = payload.get("results")
    for paper in raw_results[:MAX_SEARCH_RESULTS] if isinstance(raw_results, list) else []:
        if not isinstance(paper, dict):
            continue
        hit = _hit(
            paper.get("title"),
            paper.get("publish_year") or paper.get("year"),
            paper.get("doi"),
            paper.get("authors"),
            "consensus",
        )
        if hit:
            abstract = paper.get("abstract")
            if isinstance(abstract, str):
                cleaned_abstract = _redact_remote_detail(
                    html.unescape(abstract)[:MAX_ABSTRACT_CHARS].strip()
                )
                if cleaned_abstract:
                    hit["abstract"] = cleaned_abstract[:MAX_ABSTRACT_CHARS]
            journal = _biblio_text(paper.get("journal_name"))
            if journal:
                hit["journal"] = journal
            for key in ("pages", "volume", "issue"):
                cleaned = _biblio_text(paper.get(key))
                if cleaned:
                    hit[key] = cleaned
            url_val = _clean_remote_url(paper.get("url"))
            if url_val:
                hit["url"] = url_val
            hits.append(hit)
    results = payload.get("results") or []
    row_count = len(results) if isinstance(results, list) else 0
    page_size = payload.get("page_size")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size <= 0:
        page_size = 20
    body: dict[str, Any] = {"called": True, "tier": tier, "hits": hits, "row_count": row_count}
    next_page = payload.get("next_page")
    ended = payload.get("is_end") is True
    has_next = isinstance(next_page, int) and not isinstance(next_page, bool) and next_page > 0
    full = row_count >= page_size
    if ended or not has_next:
        return body
    # A later page is asked only when the stored plan allows it.
    if setup_store.consensus_paid_flag() == "1":
        body["next_page"] = next_page
        return body
    if full or has_next:
        body["pagination"] = "This plan does not return another page."
    return body


def unpaywall_lookup(doi: str) -> dict[str, Any]:
    email = unpaywall_email()
    if not email:
        return {"called": False, "skipped": "no-email", "doi": doi}
    if resolver_mode() == "off":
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
    oa_url = None
    if isinstance(location, dict):
        # url_for_pdf, then the official url only when no PDF URL is provided.
        # z_authors is deprecated and is not copied.
        pdf = _clean_remote_url(location.get("url_for_pdf"))
        if pdf:
            oa_url = pdf
        else:
            landing = _clean_remote_url(location.get("url"))
            if landing:
                oa_url = landing
    row: dict[str, Any] = {"called": True, "doi": doi, "oa_url": oa_url}
    title = payload.get("title")
    if isinstance(title, str):
        cleaned_title = _redact_remote_detail(re.sub(r"\s+", " ", html.unescape(title)).strip())
        if cleaned_title:
            row["title"] = cleaned_title
    year = payload.get("year")
    if isinstance(year, int) and not isinstance(year, bool):
        row["year"] = str(year)
    elif isinstance(year, str) and year.strip().isdigit():
        row["year"] = year.strip()
    return row


def _refused_lines(name: str, body: dict[str, Any]) -> list[str]:
    """One line when the service refused the call. Empty on a real miss."""
    refused = body.get("refused")
    if not isinstance(refused, dict):
        return []
    status = refused.get("status")
    detail = refused.get("detail")
    if not isinstance(detail, str) or not detail.strip():
        detail = "no reason given"
    code = f"HTTP {status}: " if isinstance(status, int) and status else ""
    return [f"- {name} refused the look-up. {code}{detail.strip()[:200]}"]


def _card_markdown(query: str, essay_id: str, card: dict[str, Any]) -> str:
    lines = [
        "# Dig card",
        "",
        f"Sequence: {essay_id}",
        f"Query: {query}",
        "",
        card["consensus"]["remind"],
        "",
        "## OpenAlex",
    ]
    lines.extend(_refused_lines("OpenAlex", card["openalex"]))
    lines.extend(
        _hit_lines(card["openalex"]["hits"]) or ["- No OpenAlex hits. None were invented."]
    )
    lines.extend(["", "## Consensus"])
    tier = card["consensus"].get("tier")
    if card["consensus"].get("called"):
        lines.append(f"Tier: {tier or 'unspecified'}")
    else:
        lines.append("Consensus was not called.")
    lines.extend(_refused_lines("Consensus", card["consensus"]))
    lines.extend(
        _hit_lines(card["consensus"]["hits"]) or ["- No Consensus hits. None were invented."]
    )
    lines.extend(["", "## Unpaywall"])
    if not card["unpaywall"]:
        lines.append("- Skipped. An email is optional, and none is stored.")
    else:
        for item in card["unpaywall"]:
            if item.get("skipped") == "no-email":
                lines.append(f"- {item['doi']}: skipped, no email.")
            elif item.get("refused"):
                refused = item["refused"]
                detail = str(refused.get("detail") or "no reason given")[:200]
                lines.append(f"- {item['doi']}: the look-up was refused. {detail}")
            elif item.get("oa_url"):
                lines.append(f"- {item['doi']}: {item['oa_url']}")
            else:
                lines.append(f"- {item['doi']}: no open copy returned.")
    lines.extend(_download_lines(card))
    questions = card.get("questions")
    if isinstance(questions, list) and questions:
        lines.extend(["", "## Questions"])
        lines.extend(question_lines(questions) or ["- No question was stored."])
    gather = card.get("gather")
    if isinstance(gather, dict):
        note = gather.get("note")
        if isinstance(note, str) and note.strip():
            lines.extend(["", note.strip()])
    lines.extend(["", "invent-forbid: a line appears only when that look-up returned it.", ""])
    return "\n".join(lines)


def _download_lines(card: dict[str, Any]) -> list[str]:
    report = card.get("downloads")
    if not isinstance(report, dict):
        return []
    papers = report.get("papers") or []
    failures = report.get("failures") or []
    if not papers and not failures and not report.get("stopped"):
        return []
    lines = ["", "## Downloads"]
    if papers:
        for item in papers:
            lines.append(f"- {_download_name(item)}: saved PDF.")
    else:
        lines.append("- No PDF was saved.")
    for item in failures:
        label = BUCKET_LABELS.get(str(item.get("bucket")), "Not saved")
        lines.append(f"- {_download_name(item)}: {label}. Not a paper.")
    if report.get("stopped"):
        lines.append("- The download path has stopped. Missing files are on the download list.")
    return lines


def _download_name(item: dict[str, Any]) -> str:
    for key in ("doi", "title", "url"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Untitled download"


def _pdf_dois(downloads: object) -> set[str]:
    if not isinstance(downloads, dict):
        return set()
    found: set[str] = set()
    for paper in downloads.get("papers") or []:
        if isinstance(paper, dict):
            key = canonical_doi(paper.get("doi"))
            if key:
                found.add(key)
    return found


def _abstract_name(doi_key: str, index: int, used: set[str]) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in doi_key).strip("-")
    stem = slug[:80] if slug else f"hit-{index}"
    name = f"abstract-{stem}.md"
    if name in used:
        name = f"abstract-{index}-{stem[:60]}.md"
    used.add(name)
    return name


_HIT_TEXT_FIELDS = ("oa_url", "pdf_url", "journal", "pages", "volume", "issue", "url")


def _lookup_author(hit: dict[str, Any]) -> str:
    """Names the look-up returned, joined as given. No initial is added."""
    names: list[str] = []
    authors = hit.get("authors")
    if isinstance(authors, list):
        for author in authors:
            cleaned = _clean_author_name(author)
            if cleaned:
                names.append(cleaned)
    elif isinstance(authors, str):
        cleaned = _clean_author_name(authors)
        if cleaned:
            names.append(cleaned)
    if not names:
        cleaned = _clean_author_name(hit.get("author"))
        if cleaned:
            names.append(cleaned)
    return " and ".join(names)


def _provided_details(hit: dict[str, Any]) -> dict[str, str]:
    """Bibliographic fields the look-up already put on this hit.

    A missing field is omitted. Nothing is filled in.
    """
    details: dict[str, str] = {}
    author = _lookup_author(hit)
    if author:
        details["author"] = author
    year = hit.get("year")
    if isinstance(year, str) and year.strip().isdigit():
        details["year"] = year.strip()
    elif isinstance(year, int) and not isinstance(year, bool):
        details["year"] = str(year)
    title = hit.get("title")
    if isinstance(title, str) and title.strip():
        details["title"] = title.strip()
    doi = canonical_doi(hit.get("doi"))
    if doi:
        details["doi"] = doi
    for key in _HIT_TEXT_FIELDS:
        value = hit.get(key)
        if isinstance(value, str) and value.strip():
            details[key] = value.strip()
    return details


def _fill_blank_details(target: dict[str, str], incoming: dict[str, str]) -> None:
    """Copy a provided field onto a record that does not have it yet."""
    for key, value in incoming.items():
        if key not in target and value:
            target[key] = value


def _printed_name_year(details: dict[str, str]) -> str:
    """Name and year in the same shape as a saved citation line.

    A name or a year the look-up did not return is not printed.
    """
    author = details.get("author", "")
    year = details.get("year", "")
    if author and year:
        return f"{author} ({year})"
    if author:
        return author
    if year:
        return f"({year})"
    return ""


def _abstract_text(abstract: str, details: dict[str, str]) -> str:
    body = abstract.strip()
    heading = _printed_name_year(details)
    if not heading:
        return body + "\n"
    return f"{heading}\n\n{body}\n"


def _abstract_hits(card: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for key in ("openalex", "consensus"):
        block = card.get(key)
        hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(hits, list):
            continue
        for hit in hits:
            if not isinstance(hit, dict) or is_retracted_source(hit):
                continue
            abstract = hit.get("abstract")
            if isinstance(abstract, str) and abstract.strip():
                found.append(hit)
    return found


def _save_lookup_abstracts(
    essay_id: str,
    card: dict[str, Any],
    pdf_dois: set[str],
) -> list[dict[str, Any]]:
    """Save a look-up abstract when that hit has no PDF.

    Bibliographic fields the look-up returned are copied onto the record.
    A field the look-up left out stays off the record. The file prints the
    kept name and year, in the same shape as a saved citation line, and
    does not add a name or year that was not returned.
    """

    hits = _abstract_hits(card)
    if not hits:
        return []
    bundles: list[dict[str, Any]] = []
    by_doi: dict[str, dict[str, Any]] = {}
    for index, hit in enumerate(hits, start=1):
        doi_key = canonical_doi(hit.get("doi"))
        if doi_key and doi_key in pdf_dois:
            continue
        abstract = hit.get("abstract")
        if not isinstance(abstract, str) or not abstract.strip():
            continue
        details = _provided_details(hit)
        if doi_key and doi_key in by_doi:
            _fill_blank_details(by_doi[doi_key]["details"], details)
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
    if not bundles:
        return []
    bundles = bundles[:MAX_SAVED_ABSTRACTS]
    folder = uploads_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    module = module_code(essay_id)
    saved: list[dict[str, Any]] = []
    used: set[str] = set()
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
        name = _abstract_name(doi, index, used)
        replace_text(folder / name, _abstract_text(abstract, kept_details))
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


_PDF_LOOKUP_FIELDS = PDF_LOOKUP_FIELDS


def _fold_lookup(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _pdf_field_details(hit: dict[str, Any], *, author: bool) -> dict[str, str]:
    return {
        field: value
        for field, value in _provided_details(hit).items()
        if field in _PDF_LOOKUP_FIELDS and (author or field != "author")
    }


def _remember_lookup(index: dict[str, dict[str, str]], key: str, details: dict[str, str]) -> None:
    if not key or not details:
        return
    _fill_blank_details(index.setdefault(key, {}), details)


def _index_lookup_hit(
    index: dict[str, dict[str, str]], hit: dict[str, Any], *, author: bool
) -> None:
    """Key one hit by DOI, by locator or URL, and by title with author."""
    details = _pdf_field_details(hit, author=author)
    if not details:
        return
    doi = details.get("doi")
    if doi:
        _remember_lookup(index, "doi:" + doi, details)
    for field in ("locator", "path", "pdf_url", "oa_url", "url"):
        raw = hit.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        kind = "locator" if field in {"locator", "path"} else "url"
        _remember_lookup(index, f"{kind}:{raw.strip().replace('\\', '/')}", details)
    title = details.get("title")
    writer = details.get("author")
    if title and writer:
        _remember_lookup(index, f"work:{_fold_lookup(title)}|{_fold_lookup(writer)}", details)


def _lookup_index(card: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Look-up author, year, title, and DOI.

    OpenAlex and Consensus supply those fields. Unpaywall may fill a blank
    year, title, or DOI. Unpaywall does not supply an author. A title alone
    is not a key.
    """
    index: dict[str, dict[str, str]] = {}
    for key in ("openalex", "consensus"):
        block = card.get(key)
        hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(hits, list):
            continue
        for hit in hits:
            if isinstance(hit, dict):
                _index_lookup_hit(index, hit, author=True)
    unpaywall = card.get("unpaywall")
    if isinstance(unpaywall, list):
        for item in unpaywall:
            if isinstance(item, dict):
                _index_lookup_hit(index, item, author=False)
    return index


def _paper_lookup_keys(paper: dict[str, Any]) -> list[str]:
    """DOI, then URL, then locator, then title with author. A bare title is not a key."""
    keys: list[str] = []
    doi = canonical_doi(paper.get("doi"))
    if doi:
        keys.append("doi:" + doi)
    url = paper.get("url")
    if isinstance(url, str) and url.strip():
        keys.append("url:" + url.strip())
    path = paper.get("path")
    if isinstance(path, str) and path.strip():
        keys.append("locator:" + path.strip().replace("\\", "/"))
    title = paper.get("title")
    author = paper.get("author")
    if isinstance(author, list):
        author = _lookup_author(paper)
    if isinstance(title, str) and title.strip() and isinstance(author, str) and author.strip():
        keys.append(f"work:{_fold_lookup(title)}|{_fold_lookup(author)}")
    return keys


def _save_lookup_pdfs(
    card: dict[str, Any],
    papers: object,
) -> list[dict[str, Any]]:
    """Copy look-up author, year, title, and DOI onto each kept PDF.

    A field the look-up did not return stays off the record. A name is not
    read from the PDF. A hit with no DOI still matches on its URL, its
    locator, or its title together with its author.
    """
    if not isinstance(papers, list) or not papers:
        return []
    index = _lookup_index(card)
    saved: list[dict[str, Any]] = []
    for paper in papers:
        if not isinstance(paper, dict):
            continue
        path = paper.get("path")
        if not isinstance(path, str) or not path.strip():
            continue
        details: dict[str, str] = {}
        for key in _paper_lookup_keys(paper):
            found = index.get(key)
            if found:
                details = found
                break
        present = {
            field: details[field]
            for field in _PDF_LOOKUP_FIELDS
            if isinstance(details.get(field), str) and details[field].strip()
        }
        if not present:
            continue
        row: dict[str, Any] = {"locator": path.strip().replace("\\", "/")}
        provenance: dict[str, str] = {}
        for field, value in present.items():
            row[field] = value.strip()
            provenance[field] = LOOKUP
        row["field_sources"] = provenance
        saved.append(row)
    return saved


def _normalize_locator(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().replace("\\", "/")


def _load_prior_pdf_files(essay_id: str) -> list[dict[str, Any]]:
    """Prior pdf_files lookup metadata saved on search-results.json, if any."""
    return load_prior_pdf_files(essay_id)


def _load_prior_abstract_files(essay_id: str) -> list[dict[str, Any]]:
    """Prior abstract_files lookup metadata saved on search-results.json, if any."""
    return load_prior_abstract_files(essay_id)


def _merge_pdf_record(older: dict[str, Any], newer: dict[str, Any]) -> dict[str, Any]:
    """Merge two pdf_files lookup rows for the same locator/DOI, with newer winning."""
    merged = dict(older)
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
            norm = _normalize_locator(value)
            if norm:
                merged["locator"] = norm
            continue
        if isinstance(value, str):
            if value.strip():
                merged[key] = value.strip()
        elif value is not None:
            merged[key] = value
    if merged_sources:
        merged["field_sources"] = merged_sources
    if "locator" in merged:
        norm = _normalize_locator(merged["locator"])
        if norm:
            merged["locator"] = norm
    return merged


def _merge_pdf_files(
    prior: list[dict[str, Any]],
    current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep all earlier pdf_files records and let newer metadata win on the same locator."""
    merged: list[dict[str, Any]] = []
    by_locator: dict[str, int] = {}
    by_doi: dict[str, int] = {}

    def _upsert(raw: dict[str, Any]) -> None:
        entry = dict(raw)
        norm_loc = _normalize_locator(entry.get("locator"))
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
            existing_loc = _normalize_locator(merged[candidate_idx].get("locator")).casefold()
            if not existing_loc or not loc_key or existing_loc == loc_key:
                match_idx = candidate_idx
        if match_idx is not None:
            updated = _merge_pdf_record(merged[match_idx], entry)
            merged[match_idx] = updated
            updated_loc = _normalize_locator(updated.get("locator")).casefold()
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


def _save_openalex_abstracts(
    essay_id: str,
    card: dict[str, Any],
    pdf_dois: set[str],
) -> list[dict[str, Any]]:
    """Older name for the abstract save. OpenAlex and Consensus share it."""
    return _save_lookup_abstracts(essay_id, card, pdf_dois)


def _http_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return None


def _open_candidates(card: dict[str, Any]) -> list[dict[str, Any]]:
    """OpenAlex and Unpaywall PDF or open-access URLs already on the card.

    A Consensus URL is not fetched. A hit with neither official URL adds nothing.
    Retracted papers are strictly excluded from downloads.
    """
    titles: dict[str, str] = {}
    retracted_dois: set[str] = set()
    for hit in list(card["openalex"]["hits"]) + list(card["consensus"]["hits"]):
        if not isinstance(hit, dict):
            continue
        doi = hit.get("doi")
        title = hit.get("title")
        doi_key = canonical_doi(doi)
        if is_retracted_source(hit):
            if doi_key:
                retracted_dois.add(doi_key)
            continue
        if doi_key and isinstance(title, str) and title.strip():
            titles[doi_key] = title.strip()
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(url: str | None, doi: object, title: object) -> None:
        if url is None or url in seen:
            return
        doi_key = canonical_doi(doi)
        if doi_key and doi_key in retracted_dois:
            return
        seen.add(url)
        candidate: dict[str, Any] = {"url": url}
        named = title if isinstance(title, str) and title.strip() else None
        if doi_key:
            candidate["doi"] = doi_key
            if named is None:
                named = titles.get(doi_key)
        elif isinstance(doi, str) and doi.strip():
            candidate["doi"] = doi.strip()
        if isinstance(named, str) and named.strip():
            candidate["title"] = named.strip()
        candidates.append(candidate)

    for hit in card["openalex"]["hits"]:
        if not isinstance(hit, dict) or is_retracted_source(hit):
            continue
        add(_http_url(hit.get("pdf_url")), hit.get("doi"), hit.get("title"))
        add(_http_url(hit.get("oa_url")), hit.get("doi"), hit.get("title"))
    for item in card["unpaywall"]:
        if not isinstance(item, dict) or is_retracted_source(item):
            continue
        add(_http_url(item.get("oa_url")), item.get("doi"), None)
    return candidates


def _hit_lines(hits: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for hit in hits:
        year = f" ({hit['year']})" if hit.get("year") else ""
        hit_doi = canonical_doi(hit.get("doi"))
        doi = f" https://doi.org/{hit_doi}" if hit_doi else ""
        retracted = " [RETRACTED — excluded; do not cite]" if is_retracted_source(hit) else ""
        lines.append(f"- {hit['title']}{year}.{doi}{retracted}")
    return lines


_PAGE_CAP = 200


def _same_question(left: str, right: str) -> bool:
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def _new_question_slot(text: str, role: str) -> dict[str, Any]:

    return {
        "question": text,
        "role": role,
        "openalex": {"called": False, "hits": []},
        "consensus": {
            "called": False,
            "tier": None,
            "hits": [],
            "remind": "",
        },
        "unpaywall": [],
        "crossref": {"called": False, "note": CROSSREF_NOTE},
        "gaps": [],
    }


def _slot_hits(block: dict[str, Any]) -> list[dict[str, Any]]:
    hits = block.get("hits")
    if not isinstance(hits, list):
        return []
    return [hit for hit in hits if isinstance(hit, dict)]


def _refresh_gaps(slot: dict[str, Any]) -> None:

    gaps: list[dict[str, Any]] = []
    for hit in _slot_hits(slot["openalex"]) + _slot_hits(slot["consensus"]):
        if not is_gap(hit):
            continue
        gap: dict[str, Any] = {}
        for field in ("title", "year", "doi"):
            value = hit.get(field)
            if isinstance(value, str) and value.strip():
                gap[field] = value.strip()
        authors = hit.get("authors")
        if isinstance(authors, list):
            names = [name.strip() for name in authors if isinstance(name, str) and name.strip()]
            if names:
                gap["authors"] = names
        gaps.append(gap)
    slot["gaps"] = gaps


def _collect_unpaywall_dois(slot: dict[str, Any], seen: set[str]) -> list[str]:
    if not unpaywall_email():
        slot["unpaywall_skipped"] = "no-email"
    pending: list[str] = []
    for hit in _slot_hits(slot["openalex"]) + _slot_hits(slot["consensus"]):
        if len(seen) >= MAX_UNPAYWALL_LOOKUPS:
            break
        doi_key = canonical_doi(hit.get("doi"))
        if doi_key and doi_key not in seen:
            seen.add(doi_key)
            pending.append(doi_key)
    return pending


def _remember_unpaywall_slots(slots: list[dict[str, Any]], seen: set[str]) -> None:
    jobs: list[tuple[int, str]] = []
    for slot_index, slot in enumerate(slots):
        for doi in _collect_unpaywall_dois(slot, seen):
            jobs.append((slot_index, doi))
    if not jobs:
        return
    workers = max(1, min(int(MAX_UNPAYWALL_WORKERS), len(jobs)))
    if workers <= 1 or not unpaywall_email() or resolver_mode() == "off":
        for slot_index, doi in jobs:
            slots[slot_index]["unpaywall"].append(unpaywall_lookup(doi))
        return
    bound_root = bound_workspace_root()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures: list[tuple[int, Future[dict[str, Any]]]] = [
            (
                slot_index,
                pool.submit(
                    _call_in_context,
                    bound_root,
                    contextvars.copy_context(),
                    unpaywall_lookup,
                    doi,
                ),
            )
            for slot_index, doi in jobs
        ]
        for slot_index, future in futures:
            slots[slot_index]["unpaywall"].append(future.result())


def _remember_unpaywall(slot: dict[str, Any], seen: set[str]) -> None:
    _remember_unpaywall_slots([slot], seen)


def _is_quota_cap_refusal(body: dict[str, Any]) -> bool:
    refused = body.get("refused")
    if not isinstance(refused, dict):
        return False
    if refused.get("status") != 429:
        return False
    detail = refused.get("detail")
    return isinstance(detail, str) and safe_url.is_quota_cap_text(detail)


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
    cursors = [resume if _same_question(slot["question"], question) else None for slot in slots]
    run_consensus_async = bool(status.get("enabled")) and resolver_mode() != "off"
    task_count = len(slots) + (1 if run_consensus_async else 0)
    workers = max(1, min(int(MAX_SEARCH_WORKERS), task_count))
    if workers <= 1 or resolver_mode() == "off":
        oa_results = [
            openalex_search(slot["question"], cursor=cursor)
            for slot, cursor in zip(slots, cursors, strict=True)
        ]
        cs_results = _run_consensus_slots(slots)
        return oa_results, cs_results

    bound_root = bound_workspace_root()

    def _run_consensus_serial() -> list[dict[str, Any]]:
        return _run_consensus_slots(slots)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        consensus_future: Future[list[dict[str, Any]]] | None = None
        if run_consensus_async:
            consensus_future = pool.submit(
                _call_in_context,
                bound_root,
                contextvars.copy_context(),
                _run_consensus_serial,
            )
        oa_futures: list[Future[dict[str, Any]]] = [
            pool.submit(
                _call_in_context,
                bound_root,
                contextvars.copy_context(),
                openalex_search,
                slot["question"],
                cursor,
            )
            for slot, cursor in zip(slots, cursors, strict=True)
        ]
        oa_results = [future.result() for future in oa_futures]
        if consensus_future is not None:
            cs_results = consensus_future.result()
        else:
            cs_results = _run_consensus_slots(slots)
    return oa_results, cs_results


def _take_openalex(slot: dict[str, Any], body: dict[str, Any], *, extend: bool) -> None:
    current = slot["openalex"]
    current["called"] = body.get("called", False)
    if body.get("skipped"):
        current["skipped"] = body["skipped"]
    if body.get("refused"):
        current["refused"] = body["refused"]
        current["miss"] = body.get("miss", "openalex")
        current.pop("next_cursor", None)
        _refresh_gaps(slot)
        return
    hits = list(current.get("hits") or []) if extend else []
    hits.extend(hit for hit in body.get("hits") or [] if isinstance(hit, dict))
    current["hits"] = hits
    current.pop("refused", None)
    if isinstance(body.get("next_cursor"), str) and body["next_cursor"].strip():
        current["next_cursor"] = body["next_cursor"].strip()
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
    current["called"] = body.get("called", False)
    current["tier"] = body.get("tier")
    current["switch"] = status["switch"]
    current["enabled"] = status["enabled"]
    current["key_present"] = status["key_present"]
    current["remind"] = body.get("remind") or status["remind"]
    if body.get("skipped"):
        current["skipped"] = body["skipped"]
    if body.get("refused"):
        current["refused"] = body["refused"]
        current["miss"] = body.get("miss", "consensus")
        current.pop("next_page", None)
        _refresh_gaps(slot)
        return
    hits = list(current.get("hits") or []) if extend else []
    hits.extend(hit for hit in body.get("hits") or [] if isinstance(hit, dict))
    current["hits"] = hits
    current.pop("refused", None)
    if isinstance(body.get("pagination"), str) and body["pagination"].strip():
        current["pagination"] = body["pagination"].strip()
        current.pop("next_page", None)
    elif (
        isinstance(body.get("next_page"), int)
        and not isinstance(body.get("next_page"), bool)
        and body["next_page"] > 0
    ):
        current["next_page"] = body["next_page"]
        current.pop("pagination", None)
    else:
        current.pop("next_page", None)
    _refresh_gaps(slot)


def _count_slots(slots: list[dict[str, Any]]) -> int:

    records: list[dict[str, Any]] = []
    for slot in slots:
        for hit in _slot_hits(slot["openalex"]) + _slot_hits(slot["consensus"]):
            if work_key(hit):
                records.append(hit)
    return len(distinct_works(records))


def _count_slots_with_relevance(
    slots: list[dict[str, Any]],
    relevance_context: RelevanceContext,
    relevance_cache: dict[int, bool] | None = None,
) -> tuple[int, int]:
    records: list[dict[str, Any]] = []
    for slot in slots:
        for hit in _slot_hits(slot["openalex"]) + _slot_hits(slot["consensus"]):
            if work_key(hit):
                records.append(hit)
    raw_count = len(distinct_works(records))
    cache = relevance_cache if relevance_cache is not None else {}
    relevant_records: list[dict[str, Any]] = []
    for hit in records:
        hit_id = id(hit)
        is_relevant = cache.get(hit_id)
        if is_relevant is None:
            is_relevant = score_candidate_relevance(hit, relevance_context).band != "off_topic"
            cache[hit_id] = is_relevant
        if is_relevant:
            relevant_records.append(hit)
    return raw_count, len(distinct_works(relevant_records))


def _upload_count(essay_id: str) -> int:

    return len(distinct_works(saved_upload_records(essay_id)))


def _resume_cursor(essay_id: str, question: str) -> str | None:
    """The OpenAlex cursor saved when the page budget stopped the previous gather."""
    stored = load_search_card(essay_id)
    if not stored:
        return None
    saved_question = stored.get("question")
    if not isinstance(saved_question, str) or not _same_question(saved_question, question):
        return None
    gather = stored.get("gather")
    if not isinstance(gather, dict):
        return None
    cursor = gather.get("openalex_cursor")
    if isinstance(cursor, str) and cursor.strip():
        return cursor.strip()
    return None


def _further_page(slots: list[dict[str, Any]]) -> bool:
    for slot in slots:
        openalex = slot.get("openalex")
        consensus = slot.get("consensus")
        if (
            isinstance(openalex, dict)
            and openalex.get("next_cursor")
            and not openalex.get("refused")
        ):
            return True
        if (
            isinstance(consensus, dict)
            and isinstance(consensus.get("next_page"), int)
            and not consensus.get("refused")
        ):
            return True
    return False


def _compact_slot_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Minimal citation identity for a per-question slot; full hit details live on card."""
    compact: dict[str, Any] = {}
    for field in ("title", "year", "doi"):
        value = hit.get(field)
        if isinstance(value, str) and value.strip():
            compact[field] = value
    authors = hit.get("authors")
    if isinstance(authors, list) and authors:
        compact["authors"] = list(authors)
    return compact


def _compact_slot_unpaywall(row: dict[str, Any]) -> dict[str, Any]:
    """Minimal per-question Unpaywall pointer; full rows live on card['unpaywall']."""
    compact: dict[str, Any] = {}
    doi = row.get("doi")
    if isinstance(doi, str) and doi.strip():
        compact["doi"] = doi
    if row.get("skipped"):
        compact["skipped"] = row["skipped"]
    if row.get("refused"):
        compact["refused"] = row["refused"]
    return compact


def _compact_question_slot(slot: dict[str, Any]) -> dict[str, Any]:
    """Strip duplicated hit/Unpaywall payloads from one per-question slot."""
    raw_oa = slot.get("openalex")
    oa_src: dict[str, Any] = raw_oa if isinstance(raw_oa, dict) else {}
    oa: dict[str, Any] = {
        "called": bool(oa_src.get("called")),
        "hits": [_compact_slot_hit(hit) for hit in _slot_hits(oa_src)],
    }
    for field in ("skipped", "refused", "miss", "page_stop", "next_cursor"):
        if field in oa_src:
            oa[field] = oa_src[field]

    raw_cs = slot.get("consensus")
    cs_src: dict[str, Any] = raw_cs if isinstance(raw_cs, dict) else {}
    cs: dict[str, Any] = {
        "called": bool(cs_src.get("called")),
        "tier": cs_src.get("tier"),
        "hits": [_compact_slot_hit(hit) for hit in _slot_hits(cs_src)],
    }
    for field in ("skipped", "refused", "miss", "pagination", "next_page"):
        if field in cs_src:
            cs[field] = cs_src[field]

    compact: dict[str, Any] = {
        "question": slot["question"],
        "role": slot["role"],
        "openalex": oa,
        "consensus": cs,
        "unpaywall": [
            _compact_slot_unpaywall(row)
            for row in (slot.get("unpaywall") or [])
            if isinstance(row, dict)
        ],
        "crossref": slot["crossref"],
        "gaps": list(slot.get("gaps") or []),
    }
    if "unpaywall_skipped" in slot:
        compact["unpaywall_skipped"] = slot["unpaywall_skipped"]
    return compact


def _build_floor_card(
    question: str,
    essay_id: str,
    reply: Any = None,
    *,
    target_words: int | None = None,
    gather_floor: int | None = None,
    relevance_context: RelevanceContext | None = None,
) -> dict[str, Any]:
    """Search each stored question, then further pages until the floor is met."""

    floor_kwargs: dict[str, int] = {}
    if target_words is not None:
        floor_kwargs["target_words"] = target_words
    if gather_floor is not None:
        floor_kwargs["gather_floor"] = gather_floor
    floor = assignment_floor(essay_id, **floor_kwargs)
    searches = _min_sources.accept_smaller_questions(question, reply)
    if not searches:
        searches = [question]
    status = setup_store.consensus_status()
    slots = [
        _new_question_slot(text, "confirmed" if _same_question(text, question) else "split")
        for text in searches
    ]
    seen: set[str] = set()
    seen_cursors: set[str] = set()
    seen_pages: set[tuple[str, int]] = set()
    resume = _resume_cursor(essay_id, question)
    if resume:
        seen_cursors.add(resume)
    oa_results, cs_results = _run_initial_searches(slots, question, resume, status)
    consensus_quota_refused: dict[str, Any] | None = None
    for slot, oa_body, cs_body in zip(slots, oa_results, cs_results, strict=True):
        _take_openalex(slot, oa_body, extend=False)
        _take_consensus(slot, cs_body, status, extend=False)
        if consensus_quota_refused is None and _is_quota_cap_refusal(cs_body):
            consensus_quota_refused = dict(cs_body["refused"])
    _remember_unpaywall_slots(slots, seen)
    relevance_cache: dict[int, bool] = {}

    def _measure_counts() -> tuple[int, int]:
        if relevance_context is None:
            raw = _count_slots(slots)
            return raw, raw
        return _count_slots_with_relevance(slots, relevance_context, relevance_cache)

    raw_count, count = _measure_counts()
    raw_floor = floor.get("floor")
    needed = (
        raw_floor
        if isinstance(raw_floor, int) and not isinstance(raw_floor, bool)
        else rate_for_words(None)
    )
    needed = max(1, min(needed, MAX_GATHER_FLOOR))

    def _slots_over_budget() -> bool:
        total_hits = 0
        total_bytes = 0
        for item_slot in slots:
            for hit in _slot_hits(item_slot["openalex"]) + _slot_hits(item_slot["consensus"]):
                total_hits += 1
                if total_hits >= MAX_FLOOR_CARD_HITS:
                    return True
                for val in hit.values():
                    if isinstance(val, str):
                        total_bytes += len(val)
                    elif isinstance(val, list):
                        total_bytes += sum(len(x) for x in val if isinstance(x, str))
                if total_bytes >= MAX_FLOOR_CARD_BYTES:
                    return True
        return False

    pages = 0
    while count < needed and pages < _PAGE_CAP and not _slots_over_budget():
        moved = False
        for slot in slots:
            if count >= needed or _slots_over_budget():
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
                _remember_unpaywall(slot, seen)
                moved = True
                pages += 1
                raw_count, count = _measure_counts()
                if count >= needed or pages >= _PAGE_CAP:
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
                        slot,
                        _quota_skipped_consensus(consensus_quota_refused),
                        status,
                        extend=True,
                    )
                    continue
                page_body = consensus_search(slot["question"], page=next_page)
                if _is_quota_cap_refusal(page_body):
                    consensus_quota_refused = dict(page_body["refused"])
                _take_consensus(
                    slot,
                    page_body,
                    status,
                    extend=True,
                )
                _remember_unpaywall(slot, seen)
                moved = True
                pages += 1
                raw_count, count = _measure_counts()
                if count >= needed or pages >= _PAGE_CAP:
                    break
        if not moved:
            break
    page_cursor = None
    if pages >= _PAGE_CAP and count < needed:
        for slot in slots:
            raw_cursor = slot["openalex"].get("next_cursor")
            if isinstance(raw_cursor, str) and raw_cursor.strip():
                page_cursor = raw_cursor.strip()
                break
    gather = decide_gather(
        slots,
        floor,
        count,
        _further_page(slots),
        _upload_count(essay_id),
        page_capped=pages >= _PAGE_CAP and count < needed,
        page_cursor=page_cursor,
    )
    if relevance_context is not None:
        gather["raw_count"] = raw_count
        gather["relevant_count"] = count
    openalex_hits: list[dict[str, Any]] = []
    consensus_hits: list[dict[str, Any]] = []
    unpaywall: list[dict[str, Any]] = []
    openalex_called = False
    consensus_called = False
    openalex_refused = None
    consensus_refused = None
    tier = None
    remind = status["remind"]
    pagination = None
    skipped = None
    for slot in slots:
        openalex = slot["openalex"]
        consensus = slot["consensus"]
        if openalex.get("called"):
            openalex_called = True
        if openalex.get("refused") and openalex_refused is None:
            openalex_refused = openalex["refused"]
        if openalex.get("skipped") and skipped is None:
            skipped = openalex["skipped"]
        openalex_hits.extend(_slot_hits(openalex))
        if consensus.get("called"):
            consensus_called = True
        if consensus.get("tier"):
            tier = consensus.get("tier")
        if consensus.get("remind"):
            remind = consensus["remind"]
        if consensus.get("refused") and consensus_refused is None:
            consensus_refused = consensus["refused"]
        if isinstance(consensus.get("pagination"), str):
            pagination = consensus["pagination"]
        consensus_hits.extend(_slot_hits(consensus))
        for row in slot.get("unpaywall") or []:
            if isinstance(row, dict):
                unpaywall.append(row)
    openalex_body: dict[str, Any] = {"called": openalex_called, "hits": openalex_hits}
    for slot in slots:
        page_stop = slot["openalex"].get("page_stop")
        if isinstance(page_stop, str) and page_stop.strip():
            openalex_body["page_stop"] = page_stop
            break
    if openalex_refused:
        openalex_body["refused"] = openalex_refused
        openalex_body["miss"] = "openalex"
    if skipped and not openalex_called:
        openalex_body["skipped"] = skipped
    consensus_body: dict[str, Any] = {
        "called": consensus_called,
        "tier": tier,
        "hits": consensus_hits,
        "switch": status["switch"],
        "enabled": status["enabled"],
        "key_present": status["key_present"],
        "remind": remind,
    }
    if consensus_refused:
        consensus_body["refused"] = consensus_refused
        consensus_body["miss"] = "consensus"
    if pagination:
        consensus_body["pagination"] = pagination
    card = {
        "essay_id": essay_id,
        "query": question,
        "question": question,
        "searches": searches,
        "questions": [_compact_question_slot(slot) for slot in slots],
        "gather": gather,
        "openalex": openalex_body,
        "consensus": consensus_body,
        "unpaywall": unpaywall,
        "invent_forbid": True,
    }

    return omit_keepers_from_card(essay_id, card)


def _dig_fingerprint(query: str) -> dict[str, Any]:
    """Student arguments only. Live look-up bodies are not fingerprint fields."""
    return {"query": query}


_DIG_DISK_SKIP = frozenset({"digest", "downloads", "abstract_files", "pdf_files"})


def _dig_lookup_body(card: dict[str, Any]) -> dict[str, Any]:
    """Look-up rows. The stored digest and a later download list are not the card."""
    return {key: value for key, value in card.items() if key not in _DIG_DISK_SKIP}


def _dig_already_confirmed(essay_id: str, query: str, digest: str, card: dict[str, Any]) -> bool:
    """True when this query and this look-up card are already the file on disk."""
    stored = load_search_card(essay_id)
    if not stored:
        return False
    if stored.get("query") != query or stored.get("digest") != digest:
        return False
    return _dig_lookup_body(stored) == _dig_lookup_body(card)


def _stored_dig_card(record: dict[str, Any]) -> dict[str, Any] | None:
    """The card stored with the draft. Confirm does not build another one."""
    card = record.get("shown")
    if not isinstance(card, dict):
        return None
    openalex = card.get("openalex")
    consensus = card.get("consensus")
    unpaywall = card.get("unpaywall")
    if not isinstance(openalex, dict) or not isinstance(consensus, dict):
        return None
    if not isinstance(unpaywall, list):
        return None
    return card


def _hit_without_abstract(hit: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in hit.items() if key != "abstract"}


def _save_reply_card(card: dict[str, Any]) -> dict[str, Any]:
    """Compact card view for save replies without repeating top-level payloads or saved abstracts."""
    compact: dict[str, Any] = {
        key: value
        for key, value in card.items()
        if key not in {"downloads", "abstract_files", "pdf_files"}
    }
    for bucket in ("openalex", "consensus"):
        block = compact.get(bucket)
        if isinstance(block, dict) and isinstance(block.get("hits"), list):
            copied_block = dict(block)
            copied_block["hits"] = [
                _hit_without_abstract(hit) if isinstance(hit, dict) else hit
                for hit in block["hits"]
            ]
            compact[bucket] = copied_block
    return compact


def _dig_reply(essay_id: str, query: str, step: str, card: dict[str, Any]) -> dict[str, Any]:
    reply_card = _save_reply_card(card) if step == SAVE else card
    body = {
        "ok": True,
        "essay_id": essay_id,
        "query": query,
        "step": step,
        "wrote": False,
        "stored": False,
        "card": reply_card,
        "consensus": {
            "switch": card["consensus"]["switch"],
            "enabled": card["consensus"]["enabled"],
            "key_present": card["consensus"]["key_present"],
            "tier": card["consensus"]["tier"],
            "remind": card["consensus"]["remind"],
        },
        "invent_forbid": True,
    }
    notes: list[str] = []
    for name, entry in (("OpenAlex", card["openalex"]), ("Consensus", card["consensus"])):
        for line in _refused_lines(name, entry):
            notes.append(say(line.removeprefix("- ")))
    if notes:
        # A refused look-up is not an empty result. The front office says this.
        body["lookup_note"] = " ".join(notes)
    gather = card.get("gather")
    if isinstance(gather, dict):
        note = gather.get("note")
        if isinstance(note, str) and note.strip():
            body["gather_note"] = say(note.strip())
    decision_fallback = card.get("decision_fallback")
    if isinstance(decision_fallback, Mapping):
        body["decision_fallback"] = dict(decision_fallback)
    return body


def _card_hits_for_summary(card: dict[str, Any]) -> list[dict[str, Any]]:
    unpaywall_oa: dict[str, str] = {}
    for item in card.get("unpaywall") or []:
        if not isinstance(item, dict) or is_retracted_source(item):
            continue
        doi_key = canonical_doi(item.get("doi"))
        oa_url = _http_url(item.get("oa_url"))
        if doi_key and oa_url and doi_key not in unpaywall_oa:
            unpaywall_oa[doi_key] = oa_url

    hits: list[dict[str, Any]] = []
    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        raw_hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(raw_hits, list):
            continue
        for hit in raw_hits:
            if not isinstance(hit, dict) or is_retracted_source(hit):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            if (
                doi_key
                and doi_key in unpaywall_oa
                and not _http_url(hit.get("pdf_url"))
                and not _http_url(hit.get("oa_url"))
            ):
                copied = dict(hit)
                copied["oa_url"] = unpaywall_oa[doi_key]
                hits.append(copied)
            else:
                hits.append(hit)
    return hits


_MERGEABLE_HIT_FIELDS: tuple[str, ...] = (
    "abstract",
    "abstract_snippet",
    "primary_topic",
    "cited_by_count",
    "decision",
)


def _has_hit_field(record: dict[str, Any], field: str) -> bool:
    val = record.get(field)
    if field in {"abstract", "abstract_snippet", "title"}:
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


def _copy_hit_field_value(field: str, value: Any) -> Any:
    if field in {"decision", "primary_topic"} and isinstance(value, dict):
        return dict(value)
    return value


def _merge_missing_hit_fields(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Merge missing relevance and URL metadata from a duplicate-DOI ``source`` onto ``target``."""
    for field in _MERGEABLE_HIT_FIELDS:
        if not _has_hit_field(target, field) and _has_hit_field(source, field):
            target[field] = _copy_hit_field_value(field, source[field])
    if not _has_hit_field(target, "title") and _has_hit_field(source, "title"):
        target["title"] = source["title"].strip()
    source_pdf = _http_url(source.get("pdf_url"))
    source_oa = _http_url(source.get("oa_url"))
    if source_pdf and not _http_url(target.get("pdf_url")):
        target["pdf_url"] = source_pdf
    if source_oa and not _http_url(target.get("oa_url")):
        target["oa_url"] = source_oa


def _filter_candidates_for_relevance(
    card: dict[str, Any],
    candidates: list[dict[str, Any]],
    relevance_context: RelevanceContext,
) -> list[dict[str, Any]]:
    by_doi: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    pdf_urls: set[str] = set()
    oa_urls: set[str] = set()

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        raw_hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(raw_hits, list):
            continue
        for hit in raw_hits:
            if not isinstance(hit, dict) or is_retracted_source(hit):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            if doi_key:
                existing = by_doi.get(doi_key)
                if existing is None:
                    merged_hit = dict(hit)
                    by_doi[doi_key] = merged_hit
                else:
                    _merge_missing_hit_fields(existing, hit)
                    merged_hit = existing
            else:
                merged_hit = hit
            pdf_url = _http_url(hit.get("pdf_url"))
            oa_url = _http_url(hit.get("oa_url"))
            if pdf_url:
                pdf_urls.add(pdf_url)
                by_url.setdefault(pdf_url, merged_hit)
            if oa_url:
                oa_urls.add(oa_url)
                by_url.setdefault(oa_url, merged_hit)

    enriched: list[dict[str, Any]] = []
    for row in candidates:
        item = dict(row)
        doi_key = canonical_doi(row.get("doi"))
        row_url = row.get("url")
        hit = by_doi.get(doi_key) if doi_key else None
        if hit is None and isinstance(row_url, str):
            hit = by_url.get(row_url)
        if hit is not None:
            for field in _MERGEABLE_HIT_FIELDS:
                if not _has_hit_field(item, field) and _has_hit_field(hit, field):
                    item[field] = _copy_hit_field_value(field, hit[field])
            if not _has_hit_field(item, "abstract") and _has_hit_field(item, "abstract_snippet"):
                item["abstract"] = item["abstract_snippet"]
            if not item.get("title") and isinstance(hit.get("title"), str) and hit["title"].strip():
                item["title"] = hit["title"].strip()
        hit_pdf_url = _http_url(hit.get("pdf_url")) if hit is not None else None
        hit_oa_url = _http_url(hit.get("oa_url")) if hit is not None else None
        if isinstance(row_url, str) and row_url.strip():
            if row_url == hit_pdf_url or row_url in pdf_urls:
                item["pdf_url"] = row_url
            elif row_url == hit_oa_url or row_url in oa_urls:
                item.pop("pdf_url", None)
                item["oa_url"] = row_url
        else:
            if hit_pdf_url:
                item["pdf_url"] = hit_pdf_url
            elif hit_oa_url:
                item["oa_url"] = hit_oa_url
        enriched.append(item)

    raw_order = card.get("decision_order")
    decision_order = (
        [key for key in raw_order if isinstance(key, str) and key]
        if isinstance(raw_order, list)
        else None
    )
    ranked = rank_and_filter_candidates(
        enriched,
        relevance_context,
        dedupe_by_doi=True,
        decision_order=decision_order,
    )
    cleaned: list[dict[str, Any]] = []
    for row in ranked:
        out: dict[str, Any] = {"url": row["url"]}
        if isinstance(row.get("doi"), str) and row["doi"].strip():
            out["doi"] = row["doi"].strip()
        if isinstance(row.get("title"), str) and row["title"].strip():
            out["title"] = row["title"].strip()
        cleaned.append(out)
    return cleaned


def _decision_hit_key(hit: dict[str, Any]) -> str:
    doi_key = canonical_doi(hit.get("doi"))
    if doi_key:
        return f"doi:{doi_key}"
    title_key = normalized_title_key(hit.get("title"))
    if title_key:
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
        key = _decision_hit_key(cand)
        if key and key not in seen_order:
            seen_order.add(key)
            decision_order.append(key)
        if not outcome.decision_applied:
            continue
        dec_record: dict[str, Any] = {
            "band": outcome.verdict.band,
            "study_type": outcome.study_type,
            "demoted": outcome.demoted,
            "check_needed": outcome.check_needed,
            "reason": outcome.verdict.reason,
            "offers_counter_evidence": outcome.offers_counter_evidence,
        }
        if outcome.offers_counter_evidence:
            dec_record["advisory_badge"] = "Offers counter-evidence / limitations"
        doi_k = canonical_doi(cand.get("doi"))
        title_k = normalized_title_key(cand.get("title"))
        if doi_k:
            by_doi[doi_k] = dec_record
        if title_k:
            by_title[title_k] = dec_record

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        raw_hits = block.get("hits") if isinstance(block, dict) else None
        if not isinstance(raw_hits, list):
            continue
        for hit in raw_hits:
            if not isinstance(hit, dict) or is_retracted_source(hit):
                continue
            doi_k = canonical_doi(hit.get("doi"))
            title_k = normalized_title_key(hit.get("title"))
            matched = by_doi.get(doi_k) if doi_k else None
            if matched is None and title_k:
                matched = by_title.get(title_k)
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
    raw_order = card.get("decision_order")
    decision_order = (
        [key for key in raw_order if isinstance(key, str) and key]
        if isinstance(raw_order, list)
        else None
    )
    body["candidate_summary"] = summarize_candidates_for_host(
        summary_hits,
        relevance_context,
        decision_order=decision_order,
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
    """Preview the local search results. Save writes the results that were shown.

    The preview reply carries previewFingerprint. Save rebuilds it from the stored
    results and refuses a save that does not send the same value.
    smallerQuestions is the list the shell asked for once, at most three
    ordinary-language questions. Omit it when that reply is missing.
    The gather does not ask again. Save does not search again.
    """
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to search again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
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
        return refuse(
            "search",
            reason,
            next=reason,
            stored=False,
            wrote=False,
        )
    payload = {"essay_id": essay_id, "query": query}
    fingerprint = _dig_fingerprint(query)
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
        card_kwargs: dict[str, Any] = {}
        if target_words is not None:
            card_kwargs["target_words"] = target_words
        if gather_floor is not None:
            card_kwargs["gather_floor"] = gather_floor
        if relevance_context is not None:
            card_kwargs["relevance_context"] = relevance_context
        card = _build_floor_card(resolved_question, essay_id, reply, **card_kwargs)
        card["query"] = query
        if backfill_abstracts and resolver_mode() == "live":
            oa_block = card.get("openalex")
            oa_hits = oa_block.get("hits") if isinstance(oa_block, dict) else None
            if isinstance(oa_hits, list) and oa_hits:
                backfill_missing_abstracts(oa_hits, max_lookups=5)
        _apply_decision_rerank_to_card(card, relevance_context, essay_id=essay_id)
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
        essay_id,
        TOOL,
        payload,
        fingerprint,
        card_digest=previewFingerprint,
        require_card=True,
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
        body["wrote"] = False
        body["stored"] = False
        body["noop"] = True
        body["digest"] = ready["digest"]
        body["json"] = f"{essay_id}/search-results.json"
        body["markdown"] = f"{essay_id}/search-results.md"
        return body
    candidates = _open_candidates(card)
    if relevance_context is not None and candidates:
        candidates = _filter_candidates_for_relevance(card, candidates, relevance_context)
    if candidates:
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
    downloads_body = body.get("downloads")
    pdf_dois = _pdf_dois(downloads_body)
    prior_abstract_files = _load_prior_abstract_files(essay_id)
    abstract_files = _merge_pdf_files(
        prior_abstract_files, _save_lookup_abstracts(essay_id, card, pdf_dois)
    )
    if abstract_files:
        card["abstract_files"] = abstract_files
        body["abstract_files"] = abstract_files
    prior_pdf_files = _load_prior_pdf_files(essay_id)
    papers = downloads_body.get("papers") if isinstance(downloads_body, dict) else None
    pdf_files = _merge_pdf_files(prior_pdf_files, _save_lookup_pdfs(card, papers))
    if pdf_files:
        card["pdf_files"] = pdf_files
        body["pdf_files"] = pdf_files
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    to_write = dict(card)
    to_write["digest"] = ready["digest"]
    replace_text(folder / "search-results.md", _card_markdown(query, essay_id, card))
    save_search_card(essay_id, to_write)
    body["wrote"] = True
    body["stored"] = True
    body["json"] = f"{essay_id}/search-results.json"
    body["markdown"] = f"{essay_id}/search-results.md"
    body["digest"] = ready["digest"]
    return body
