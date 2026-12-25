"""Free OpenAlex backward and forward citation snowballing with co-citation fairness."""

from __future__ import annotations

import html
import http.client
import json
import re
import urllib.error
import urllib.parse
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, Final, Protocol

from decision_model import DecisionFallbackTracker
from essay_writer.decisions.rerank import rerank_search_candidates
from essay_writer.domain.source_relevance import (
    QualitativeDecision,
    RelevanceContext,
    normalized_title_key,
    rank_snowball_candidates,
)
from essay_writer.research import safe_url
from essay_writer.research.openalex_parse import (
    DEFAULT_OPENALEX_WORK_SELECT,
    is_pinned_openalex_url,
    openalex_cited_by_count,
    validated_openalex_cited_by_url,
)
from essay_writer.research.registry_check import (
    MAX_LOOKUP_BYTES,
    OPENALEX_ALLOWED_HOSTS,
    USER_AGENT,
    openalex_api_key,
    openalex_work_id,
    unpaywall_email,
)
from essay_writer.research.registry_parse import (
    registry_title_matches,
    scrub_registry_text,
    year_int,
)
from essay_writer.research.snowball_rank import (
    SNOWBALL_MAX_BATCH_REFS,
    clamp_snowball_limit,
    merge_bucket_provenance,
    normalize_snowball_seeds,
    select_cocited_batch_ids,
    snowball_dedupe_key,
    snowball_work_record_with_abstract,
)
from essay_writer.research.sources import canonical_doi

_SNOWBALL_LOOKUP_TIMEOUT: Final[float] = 15.0
_SNOWBALL_MAX_REQUESTS: Final[int] = 7
_SNOWBALL_MAX_REFS_PER_SEED: Final[int] = 60
_SNOWBALL_SEED_SELECT: Final[str] = (
    "id,doi,title,publication_year,cited_by_count,referenced_works,"
    "cited_by_api_url,authorships,primary_location,locations,open_access,best_oa_location,is_retracted"
)
_SNOWBALL_WORK_SELECT: Final[str] = DEFAULT_OPENALEX_WORK_SELECT


class DecisionRerankerFn(Protocol):
    """Typed callable seam for optional semantic snowball reranking."""

    def __call__(
        self,
        candidates: Sequence[dict[str, Any]],
        context: RelevanceContext,
        *,
        skip_off_topic: bool | None = None,
        prefer_cocitation: bool = False,
        is_live: Callable[[], bool] | None = None,
        sentinel_out: dict[str, bool] | None = None,
        fallback_tracker: DecisionFallbackTracker | None = None,
        provenance_out: dict[str, Any] | None = None,
    ) -> list[tuple[dict[str, Any], QualitativeDecision]] | None: ...


def _snowball_fetch_json(
    url: str,
    *,
    extra_secrets: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    """GET one OpenAlex snowball URL through ``safe_url`` with strict ``api.openalex.org`` host pinning."""
    if not is_pinned_openalex_url(url):
        return None, "Refused non-OpenAlex URL."
    try:
        with safe_url.open_url(
            url,
            timeout=_SNOWBALL_LOOKUP_TIMEOUT,
            max_bytes=MAX_LOOKUP_BYTES,
            headers={"User-Agent": USER_AGENT},
            allowed_hosts=OPENALEX_ALLOWED_HOSTS,
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                return None, f"OpenAlex returned HTTP {status}."
            payload = json.loads(response.read().decode("utf-8"))
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
    ) as exc:
        detail = scrub_registry_text(str(exc), extra_secrets=extra_secrets).strip()
        return None, (detail[:220] or "OpenAlex lookup failed.")
    if not isinstance(payload, dict):
        return None, "OpenAlex returned an unexpected payload."
    return payload, None


def _rank_snowball_bucket(
    entries: list[tuple[dict[str, Any], str]],
    *,
    relevance_context: RelevanceContext | None,
    limit: int,
    is_prior: bool,
    decision_reranker: DecisionRerankerFn | None = None,
    sentinel_out: dict[str, bool] | None = None,
    fallback_tracker: DecisionFallbackTracker | None = None,
    provenance_out: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if limit <= 0 or not entries:
        return []
    if relevance_context is None:
        records = [rec for rec, _full_abs in entries]
        records.sort(
            key=(
                lambda item: (
                    -int(item["cited_by_count"]),
                    int(item["year"]) if isinstance(item["year"], int) else 9999,
                    str(item["title"]).casefold(),
                )
            )
            if is_prior
            else (
                lambda item: (
                    -int(item["cited_by_count"]),
                    -(int(item["year"]) if isinstance(item["year"], int) else 0),
                    str(item["title"]).casefold(),
                )
            )
        )
        return records[:limit]

    scoring_inputs = [
        ({**rec, "abstract": full_abs} if full_abs else dict(rec)) for rec, full_abs in entries
    ]
    rerank_fn: DecisionRerankerFn = (
        decision_reranker if decision_reranker is not None else rerank_search_candidates
    )
    bucket_provenance: dict[str, Any] = {}
    reranked = rerank_fn(
        scoring_inputs,
        relevance_context,
        skip_off_topic=False,
        prefer_cocitation=True,
        is_live=lambda: safe_url.resolver_mode() == "live",
        sentinel_out=sentinel_out,
        fallback_tracker=fallback_tracker,
        provenance_out=bucket_provenance if provenance_out is not None else None,
    )
    merge_bucket_provenance(provenance_out, bucket_provenance)
    if reranked is not None:
        out: list[dict[str, Any]] = []
        for cand, outcome in reranked[:limit]:
            cand.pop("abstract", None)
            cand["relevance_band"] = outcome.verdict.band
            cand["matched_terms"] = list(outcome.verdict.matched_terms[:10])
            if outcome.decision_applied:
                dec_meta: dict[str, Any] = {
                    "band": outcome.verdict.band,
                    "study_type": outcome.study_type,
                    "demoted": outcome.demoted,
                    "check_needed": outcome.check_needed,
                    "reason": outcome.verdict.reason,
                    "offers_counter_evidence": outcome.offers_counter_evidence,
                }
                if outcome.offers_counter_evidence:
                    dec_meta["advisory_badge"] = "Offers counter-evidence / limitations"
                cand["decision"] = dec_meta
            out.append(cand)
        return out

    ranked = rank_snowball_candidates(scoring_inputs, relevance_context)
    out = []
    for cand, verdict in ranked[:limit]:
        cand.pop("abstract", None)
        cand["relevance_band"] = verdict.band
        cand["matched_terms"] = list(verdict.matched_terms[:10])
        out.append(cand)
    return out


def openalex_snowball(
    seed_dois: Sequence[str],
    *,
    max_prior: int = 8,
    max_later: int = 8,
    seed_titles: Sequence[Mapping[str, Any]] | None = None,
    relevance_context: RelevanceContext | None = None,
    exclude_dois: Collection[str] = (),
    exclude_titles: Collection[str] = (),
    decision_reranker: DecisionRerankerFn | None = None,
    provenance_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Free OpenAlex backward + forward citation snowballing from up to 3 seeds.

    Uses only OpenAlex's free public API via ``safe_url`` with strict
    ``api.openalex.org`` host pinning, excludes retracted works, seed papers, and
    caller-excluded saved papers, deduplicates across seeds, ranks co-cited
    classics fairly across all 3 seeds, and caps total outbound HTTP requests at 7.
    """
    prior_limit = clamp_snowball_limit(max_prior, default=8)
    later_limit = clamp_snowball_limit(max_later, default=8)
    cleaned_seeds, cleaned_title_seeds, seen_seed_title_keys = normalize_snowball_seeds(
        seed_dois, seed_titles
    )
    mode = safe_url.resolver_mode()
    if mode in {"fixture", "off"} or (not cleaned_seeds and not cleaned_title_seeds):
        return {
            "mode": mode,
            "seed_dois": cleaned_seeds,
            "seeds": [],
            "prior_classics": [],
            "later_responses": [],
            "requests_made": 0,
            "errors": [],
        }

    excluded_doi_set: set[str] = {key for raw in exclude_dois if (key := canonical_doi(raw))}
    excluded_title_set: set[str] = {
        key for raw in exclude_titles if (key := normalized_title_key(raw))
    }
    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = [value for value in (api_key, email) if value]

    requests_made = 0
    errors: list[str] = []
    resolved_seeds: list[dict[str, Any]] = []
    seed_work_ids: set[str] = set()
    seed_doi_keys: set[str] = set(cleaned_seeds)
    seed_title_keys: set[str] = set(seen_seed_title_keys)
    per_seed_refs: list[tuple[int, list[str]]] = []
    forward_targets: list[tuple[int, str]] = []

    def _ingest_seed(
        payload: Mapping[str, Any], *, fallback_doi: str | None, fallback_title: str
    ) -> None:
        work_id = openalex_work_id(payload.get("id"))
        returned_doi = canonical_doi(payload.get("doi"))
        if work_id and work_id in seed_work_ids:
            return
        if returned_doi and fallback_doi is None and returned_doi in seed_doi_keys:
            return
        if work_id:
            seed_work_ids.add(work_id)
        if returned_doi:
            seed_doi_keys.add(returned_doi)
        raw_title = payload.get("title")
        seed_title = (
            scrub_registry_text(
                re.sub(r"\s+", " ", html.unescape(raw_title)).strip(), extra_secrets=extra_secrets
            )
            if isinstance(raw_title, str) and raw_title.strip()
            else fallback_title
        )
        if norm_seed_title := normalized_title_key(seed_title):
            seed_title_keys.add(norm_seed_title)
        seed_cited = openalex_cited_by_count(payload) or 0
        seed_idx = len(resolved_seeds)
        resolved_seeds.append(
            {
                "openalex_id": work_id,
                "doi": returned_doi or fallback_doi,
                "title": seed_title,
                "year": year_int(payload.get("publication_year")),
                "cited_by_count": seed_cited,
                "is_retracted": payload.get("is_retracted") is True,
            }
        )
        seed_refs: list[str] = []
        seen_in_seed: set[str] = set()
        raw_refs = payload.get("referenced_works")
        if isinstance(raw_refs, list):
            for raw_ref in raw_refs[:_SNOWBALL_MAX_REFS_PER_SEED]:
                ref_id = openalex_work_id(raw_ref)
                if ref_id and ref_id not in seen_in_seed:
                    seen_in_seed.add(ref_id)
                    seed_refs.append(ref_id)
        per_seed_refs.append((seed_idx, seed_refs))
        raw_cited_by_url = payload.get("cited_by_api_url")
        if isinstance(raw_cited_by_url, str) and raw_cited_by_url.strip():
            forward_targets.append((seed_cited, raw_cited_by_url.strip()))

    def _is_excluded(work: Mapping[str, Any], record: Mapping[str, Any] | None = None) -> bool:
        wid = openalex_work_id(work.get("id"))
        if wid and wid in seed_work_ids:
            return True
        wdoi = canonical_doi(work.get("doi"))
        if wdoi and (wdoi in seed_doi_keys or wdoi in excluded_doi_set):
            return True
        if record is not None:
            rdoi = canonical_doi(record.get("doi"))
            if rdoi and (rdoi in seed_doi_keys or rdoi in excluded_doi_set):
                return True
            rtitle = normalized_title_key(record.get("title"))
            if rtitle and (rtitle in seed_title_keys or rtitle in excluded_title_set):
                return True
        return False

    seen_candidate_keys: set[str] = set()

    def _collect_entries(
        payload: Mapping[str, Any],
        target: list[tuple[dict[str, Any], str]],
        *,
        co_citation_counts: Mapping[str, int] | None = None,
    ) -> None:
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            return
        for work in raw_results:
            if not isinstance(work, Mapping) or _is_excluded(work):
                continue
            wid = openalex_work_id(work.get("id"))
            co_cites = (
                max(1, co_citation_counts.get(wid, 1) if wid else 1)
                if co_citation_counts is not None
                else 0
            )
            built = snowball_work_record_with_abstract(
                work, extra_secrets=extra_secrets, co_citation_count=co_cites
            )
            if built is None:
                continue
            record, full_abs = built
            if _is_excluded(work, record):
                continue
            dedupe_key = snowball_dedupe_key(work, record)
            if dedupe_key in seen_candidate_keys:
                continue
            seen_candidate_keys.add(dedupe_key)
            target.append((record, full_abs))

    for seed_doi in cleaned_seeds:
        if requests_made >= _SNOWBALL_MAX_REQUESTS:
            break
        seed_params: dict[str, Any] = {"select": _SNOWBALL_SEED_SELECT}
        if api_key:
            seed_params["api_key"] = api_key
        seed_url = (
            "https://api.openalex.org/works/https://doi.org/"
            + urllib.parse.quote(seed_doi, safe="/")
            + "?"
            + urllib.parse.urlencode(seed_params)
        )
        requests_made += 1
        payload, err = _snowball_fetch_json(seed_url, extra_secrets=extra_secrets)
        if payload is None:
            if err:
                errors.append(f"Seed {seed_doi}: {err}")
            continue
        _ingest_seed(payload, fallback_doi=seed_doi, fallback_title=seed_doi)

    for clean_title, norm_title, wanted_year in cleaned_title_seeds:
        if requests_made >= _SNOWBALL_MAX_REQUESTS:
            break
        title_params: dict[str, Any] = {
            "search": clean_title,
            "per-page": 3,
            "select": _SNOWBALL_SEED_SELECT,
        }
        if api_key:
            title_params["api_key"] = api_key
        requests_made += 1
        payload, err = _snowball_fetch_json(
            "https://api.openalex.org/works?" + urllib.parse.urlencode(title_params),
            extra_secrets=extra_secrets,
        )
        if payload is None:
            if err:
                errors.append(f"Seed title lookup: {err}")
            continue
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            continue
        for candidate_work in raw_results:
            if not isinstance(candidate_work, Mapping):
                continue
            cand_title = candidate_work.get("title")
            if not isinstance(cand_title, str) or not cand_title.strip():
                continue
            if normalized_title_key(cand_title) != norm_title and not registry_title_matches(
                clean_title, cand_title
            ):
                continue
            if (
                wanted_year is not None
                and year_int(candidate_work.get("publication_year")) != wanted_year
            ):
                continue
            _ingest_seed(candidate_work, fallback_doi=None, fallback_title=clean_title)
            break

    prior_entries: list[tuple[dict[str, Any], str]] = []
    batch_ref_ids, co_citation_counts = select_cocited_batch_ids(
        per_seed_refs, seed_work_ids=seed_work_ids, max_batch=SNOWBALL_MAX_BATCH_REFS
    )
    if prior_limit > 0 and batch_ref_ids and requests_made < _SNOWBALL_MAX_REQUESTS:
        batch_params: dict[str, Any] = {
            "filter": "openalex:" + "|".join(batch_ref_ids),
            "sort": "cited_by_count:desc",
            "per-page": len(batch_ref_ids),
            "select": _SNOWBALL_WORK_SELECT,
        }
        if api_key:
            batch_params["api_key"] = api_key
        requests_made += 1
        batch_payload, batch_err = _snowball_fetch_json(
            "https://api.openalex.org/works?" + urllib.parse.urlencode(batch_params),
            extra_secrets=extra_secrets,
        )
        if batch_payload is None:
            if batch_err:
                errors.append(f"Earlier classics batch: {batch_err}")
        else:
            _collect_entries(batch_payload, prior_entries, co_citation_counts=co_citation_counts)

    sentinel_out: dict[str, bool] = {}
    fallback_tracker = DecisionFallbackTracker()
    prior_classics = _rank_snowball_bucket(
        prior_entries,
        relevance_context=relevance_context,
        limit=prior_limit,
        is_prior=True,
        decision_reranker=decision_reranker,
        sentinel_out=sentinel_out,
        fallback_tracker=fallback_tracker,
        provenance_out=provenance_out,
    )

    later_entries: list[tuple[dict[str, Any], str]] = []
    if later_limit > 0 and forward_targets and requests_made < _SNOWBALL_MAX_REQUESTS:
        forward_targets.sort(key=lambda item: -item[0])
        forward_per_page = min(max(later_limit * 2, 10), SNOWBALL_MAX_BATCH_REFS)
        for _seed_cited, raw_cited_url in forward_targets:
            if requests_made >= _SNOWBALL_MAX_REQUESTS:
                break
            validated_url = validated_openalex_cited_by_url(
                raw_cited_url,
                per_page=forward_per_page,
                api_key=api_key,
                select=_SNOWBALL_WORK_SELECT,
            )
            if validated_url is None:
                errors.append("Skipped cited_by_api_url outside api.openalex.org.")
                continue
            requests_made += 1
            fwd_payload, fwd_err = _snowball_fetch_json(validated_url, extra_secrets=extra_secrets)
            if fwd_payload is None:
                if fwd_err:
                    errors.append(f"Newer responses lookup: {fwd_err}")
                continue
            _collect_entries(fwd_payload, later_entries)

    later_responses = _rank_snowball_bucket(
        later_entries,
        relevance_context=relevance_context,
        limit=later_limit,
        is_prior=False,
        decision_reranker=decision_reranker,
        sentinel_out=sentinel_out,
        fallback_tracker=fallback_tracker,
        provenance_out=provenance_out,
    )

    out_payload: dict[str, Any] = {
        "mode": mode,
        "seed_dois": cleaned_seeds,
        "seeds": resolved_seeds,
        "prior_classics": prior_classics,
        "later_responses": later_responses,
        "requests_made": requests_made,
        "errors": errors,
    }
    if sentinel_out.get("prompt_injection_detected") is True:
        out_payload["untrusted_source_warning"] = True
    if (fallback_hint := fallback_tracker.build_hint()) is not None:
        out_payload["decision_fallback"] = fallback_hint
    return out_payload
