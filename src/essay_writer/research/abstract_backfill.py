"""Bounded concurrent missing-abstract backfill via Crossref and Semantic Scholar."""

from __future__ import annotations

import http.client
import json
import math
import time
import urllib.error
import urllib.parse
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Final

from essay_writer.domain.source_identity import sanitize_remote_text
from essay_writer.domain.source_relevance import (
    is_placeholder_abstract,
    sanitize_evidence_text,
)
from essay_writer.research import safe_url
from essay_writer.research.openalex_parse import openalex_cited_by_count
from essay_writer.research.registry_check import (
    CROSSREF_ALLOWED_HOSTS,
    SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
    TWO_REGISTRY_MAX_DOI_CHARS,
    is_pinned_registry_url,
    openalex_api_key,
    registry_fetch_json,
    unpaywall_email,
)
from essay_writer.research.registry_parse import scrub_registry_text
from essay_writer.research.search_helpers import MAX_ABSTRACT_CHARS as MAX_ABSTRACT_CHARS
from essay_writer.research.search_state import is_retracted_in_index, retracted_sets_from_hits
from essay_writer.research.sources import canonical_doi, valid_doi

_BACKFILL_TIMEOUT_SECONDS: Final[float] = 5.0
_BACKFILL_DEFAULT_DEADLINE_SECONDS: Final[float] = 10.0
_BACKFILL_MAX_WORKERS: Final[int] = 4


def _clean_backfilled_abstract(raw: object, *, extra_secrets: Sequence[str] = ()) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    sanitized = sanitize_remote_text(raw)
    if not sanitized or is_placeholder_abstract(sanitized):
        return ""
    scrubbed = scrub_registry_text(sanitized, extra_secrets=extra_secrets)
    final = sanitize_evidence_text(scrubbed, max_chars=MAX_ABSTRACT_CHARS)
    return "" if (not final or is_placeholder_abstract(final)) else final


def _is_rate_limit_signal(err: object, exc: BaseException | None = None) -> bool:
    if isinstance(exc, urllib.error.HTTPError) and int(exc.code or 0) == 429:
        return True
    if exc is not None:
        msg = str(exc)
        if "429" in msg or safe_url.RATE_COPY in msg:
            return True
    if isinstance(err, int) and not isinstance(err, bool) and err == 429:
        return True
    if isinstance(err, str) and ("429" in err or safe_url.RATE_COPY in err):
        return True
    return False


def _backfill_fetch_one(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
    registry_name: str,
    extra_secrets: Sequence[str],
    fetch_json: Callable[[str, frozenset[str]], Any] | None,
    timeout_seconds: float = _BACKFILL_TIMEOUT_SECONDS,
) -> tuple[Mapping[str, Any] | None, bool]:
    if not is_pinned_registry_url(url, allowed_hosts=allowed_hosts, path_prefix=path_prefix):
        return None, False
    if fetch_json is None:
        payload, err = registry_fetch_json(
            url,
            allowed_hosts=allowed_hosts,
            path_prefix=path_prefix,
            timeout_seconds=timeout_seconds,
            registry_name=registry_name,
            extra_secrets=extra_secrets,
        )
        return payload, _is_rate_limit_signal(err)
    try:
        raw = fetch_json(url, allowed_hosts)
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
        rate_limited = _is_rate_limit_signal(None, exc)
        if isinstance(exc, urllib.error.HTTPError):
            try:
                exc.close()
            except OSError:
                pass
        return None, rate_limited
    if isinstance(raw, tuple) and len(raw) == 2:
        raw_payload, raw_err = raw
        rate_limited = _is_rate_limit_signal(raw_err)
        if isinstance(raw_payload, Mapping):
            return raw_payload, rate_limited
        return None, rate_limited
    if isinstance(raw, Mapping):
        return raw, False
    return None, False


def _extract_crossref_backfill_abstract(
    payload: Mapping[str, Any] | None,
    *,
    extra_secrets: Sequence[str],
    expected_doi: str = "",
) -> str:
    if not isinstance(payload, Mapping):
        return ""
    message = payload.get("message")
    if not isinstance(message, Mapping):
        return ""
    if expected_doi:
        expected_key = canonical_doi(expected_doi)
        returned_doi = canonical_doi(message.get("DOI"))
        if expected_key and returned_doi and returned_doi != expected_key:
            return ""
    return _clean_backfilled_abstract(message.get("abstract"), extra_secrets=extra_secrets)


def _extract_s2_backfill_abstract(
    payload: Mapping[str, Any] | None,
    *,
    extra_secrets: Sequence[str],
    expected_doi: str = "",
) -> tuple[str, str | None]:
    if not isinstance(payload, Mapping):
        return "", None
    if expected_doi:
        expected_key = canonical_doi(expected_doi)
        ext_ids = payload.get("externalIds")
        returned_doi = canonical_doi(ext_ids.get("DOI")) if isinstance(ext_ids, Mapping) else ""
        if expected_key and returned_doi and returned_doi != expected_key:
            return "", None
    found_abs = _clean_backfilled_abstract(payload.get("abstract"), extra_secrets=extra_secrets)
    if found_abs:
        return found_abs, None
    tldr = payload.get("tldr")
    if isinstance(tldr, Mapping):
        tldr_text = _clean_backfilled_abstract(tldr.get("text"), extra_secrets=extra_secrets)
        if tldr_text:
            return tldr_text, "semantic_scholar_tldr"
    return "", None


def backfill_missing_abstracts(
    hits: Sequence[dict[str, Any]],
    *,
    max_lookups: int = 5,
    fetch_json: Callable[[str, frozenset[str]], Any] | None = None,
    deadline_seconds: float = _BACKFILL_DEFAULT_DEADLINE_SECONDS,
) -> int:
    """Bounded in-place abstract backfill for hits with missing abstracts and valid DOIs.

    Skips immediately unless ``safe_url.resolver_mode() == "live"``. Prioritizes higher-cited
    hits, caps total HTTP lookups at ``max_lookups`` (default 5) and wall-clock time
    at ``deadline_seconds`` (default 10s), tries Crossref first then Semantic Scholar
    (``abstract`` or ``tldr.text``) via priority-preserving concurrent waves, and stops
    Semantic Scholar immediately for the remainder of the batch on HTTP 429.
    """
    if safe_url.resolver_mode() != "live":
        return 0
    if isinstance(max_lookups, bool) or not isinstance(max_lookups, int) or max_lookups <= 0:
        return 0
    if not hits:
        return 0
    if (
        isinstance(deadline_seconds, bool)
        or not isinstance(deadline_seconds, (int, float))
        or not math.isfinite(float(deadline_seconds))
    ):
        effective_deadline = _BACKFILL_DEFAULT_DEADLINE_SECONDS
    else:
        effective_deadline = float(deadline_seconds)
    if effective_deadline <= 0.0:
        return 0

    retracted_dois, retracted_titles = retracted_sets_from_hits(hits)
    candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for idx, hit in enumerate(hits):
        if not isinstance(hit, dict) or is_retracted_in_index(
            hit, retracted_dois, retracted_titles
        ):
            continue
        raw_abs = hit.get("abstract")
        if isinstance(raw_abs, str) and raw_abs.strip() and not is_placeholder_abstract(raw_abs):
            continue
        cleaned_doi = valid_doi(hit.get("doi"))
        if not cleaned_doi or len(cleaned_doi) > TWO_REGISTRY_MAX_DOI_CHARS:
            continue
        candidates.append((openalex_cited_by_count(hit) or 0, idx, cleaned_doi, hit))
    if not candidates:
        return 0

    candidates.sort(key=lambda item: (-item[0], item[1]))
    unique_dois: list[str] = list(dict.fromkeys(doi for _cited, _idx, doi, _hit in candidates))

    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = tuple(value for value in (api_key, email) if value)

    def _crossref_url(doi: str) -> str:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"
        if email:
            url += "?" + urllib.parse.urlencode({"mailto": email})
        return url

    def _s2_url(doi: str) -> str:
        return (
            "https://api.semanticscholar.org/graph/v1/paper/DOI:"
            + urllib.parse.quote(doi, safe="/")
            + "?"
            + urllib.parse.urlencode({"fields": "abstract,tldr,externalIds"})
        )

    lookups_used = 0
    s2_rate_limited = False
    next_doi_idx = 0
    pending_s2: deque[str] = deque()
    resolved_by_doi: dict[str, tuple[str, str | None]] = {}
    deadline = time.monotonic() + effective_deadline
    pool: ThreadPoolExecutor | None = None

    try:
        while lookups_used < max_lookups:
            remaining_time = deadline - time.monotonic()
            if remaining_time <= 0.0:
                break

            remaining = max_lookups - lookups_used
            has_s2_work = not s2_rate_limited and bool(pending_s2)
            unstarted_dois = len(unique_dois) - next_doi_idx
            if not has_s2_work and unstarted_dois <= 0:
                break

            s2_doi: str | None = None
            if has_s2_work:
                # Reserve 1 lookup for every already-missed higher-priority DOI before
                # scheduling lower-priority Crossref lookups, and run at most 1 S2 call
                # per wave so HTTP 429 immediately halts all subsequent S2 calls.
                spare = remaining - len(pending_s2)
                s2_doi = pending_s2.popleft()
                cr_budget = (spare + 1) // 2 if spare > 0 else 0
                batch_cr = min(cr_budget, _BACKFILL_MAX_WORKERS - 1, unstarted_dois)
            elif s2_rate_limited:
                batch_cr = min(remaining, _BACKFILL_MAX_WORKERS, unstarted_dois)
            else:
                batch_cr = min((remaining + 1) // 2, _BACKFILL_MAX_WORKERS, unstarted_dois)

            cr_batch = unique_dois[next_doi_idx : next_doi_idx + batch_cr]
            next_doi_idx += len(cr_batch)
            wave_size = (1 if s2_doi is not None else 0) + len(cr_batch)
            if wave_size <= 0:
                break

            lookups_used += wave_size
            req_timeout = min(_BACKFILL_TIMEOUT_SECONDS, max(0.05, remaining_time))

            s2_result: tuple[Mapping[str, Any] | None, bool] | None = None
            cr_results: list[tuple[str, tuple[Mapping[str, Any] | None, bool]]] = []

            if wave_size == 1:
                if s2_doi is not None:
                    s2_result = _backfill_fetch_one(
                        _s2_url(s2_doi),
                        allowed_hosts=SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
                        path_prefix="/graph/v1/paper/",
                        registry_name="Semantic Scholar",
                        extra_secrets=extra_secrets,
                        fetch_json=fetch_json,
                        timeout_seconds=req_timeout,
                    )
                else:
                    only_doi = cr_batch[0]
                    cr_results.append(
                        (
                            only_doi,
                            _backfill_fetch_one(
                                _crossref_url(only_doi),
                                allowed_hosts=CROSSREF_ALLOWED_HOSTS,
                                path_prefix="/works/",
                                registry_name="Crossref",
                                extra_secrets=extra_secrets,
                                fetch_json=fetch_json,
                                timeout_seconds=req_timeout,
                            ),
                        )
                    )
            else:
                if pool is None:
                    pool = ThreadPoolExecutor(max_workers=min(_BACKFILL_MAX_WORKERS, max_lookups))
                s2_future: Future[tuple[Mapping[str, Any] | None, bool]] | None = None
                if s2_doi is not None:
                    s2_future = pool.submit(
                        _backfill_fetch_one,
                        _s2_url(s2_doi),
                        allowed_hosts=SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
                        path_prefix="/graph/v1/paper/",
                        registry_name="Semantic Scholar",
                        extra_secrets=extra_secrets,
                        fetch_json=fetch_json,
                        timeout_seconds=req_timeout,
                    )
                cr_futures: list[tuple[str, Future[tuple[Mapping[str, Any] | None, bool]]]] = [
                    (
                        doi,
                        pool.submit(
                            _backfill_fetch_one,
                            _crossref_url(doi),
                            allowed_hosts=CROSSREF_ALLOWED_HOSTS,
                            path_prefix="/works/",
                            registry_name="Crossref",
                            extra_secrets=extra_secrets,
                            fetch_json=fetch_json,
                            timeout_seconds=req_timeout,
                        ),
                    )
                    for doi in cr_batch
                ]
                if s2_future is not None:
                    s2_result = s2_future.result()
                for doi, fut in cr_futures:
                    cr_results.append((doi, fut.result()))

            if s2_doi is not None and s2_result is not None:
                s2_payload, s2_rl = s2_result
                if s2_rl:
                    s2_rate_limited = True
                    pending_s2.clear()
                    resolved_by_doi[s2_doi] = ("", None)
                else:
                    resolved_by_doi[s2_doi] = _extract_s2_backfill_abstract(
                        s2_payload,
                        extra_secrets=extra_secrets,
                        expected_doi=s2_doi,
                    )

            for doi, (cr_payload, _cr_rl) in cr_results:
                found_abs = _extract_crossref_backfill_abstract(
                    cr_payload,
                    extra_secrets=extra_secrets,
                    expected_doi=doi,
                )
                if found_abs:
                    resolved_by_doi[doi] = (found_abs, None)
                elif not s2_rate_limited:
                    pending_s2.append(doi)
                    resolved_by_doi[doi] = ("", None)
                else:
                    resolved_by_doi[doi] = ("", None)
    finally:
        if pool is not None:
            pool.shutdown(wait=True)

    filled = 0
    for _cited, _idx, cleaned_doi, hit in candidates:
        resolved = resolved_by_doi.get(cleaned_doi)
        if not resolved:
            continue
        found_abs, found_source = resolved
        if found_abs:
            hit["abstract"] = found_abs
            if found_source:
                hit["abstract_source"] = found_source
            filled += 1

    return filled
