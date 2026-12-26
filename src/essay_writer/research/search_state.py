"""Single owner of sequence ``search-results.json`` persistence and lookup queries.

Mirrors ``research/download_state.py`` so search, downloads, gather-floor
checks, saved-source lookups, metadata indexing, candidate enrichment, and DOI
reconciliation never parse ``search-results.json`` directly or drift in which
buckets they inspect.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, NamedTuple

from essay_writer.domain.source_relevance import (
    is_placeholder_abstract,
    is_preprint_doi,
    normalized_title_key,
    tokenize_academic_terms,
)
from essay_writer.research.download_state import web_address
from essay_writer.research.sources import LOOKUP, canonical_doi, is_retracted_source
from essay_writer.workspace.durable import read_json, write_json
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state, research_index

SEARCH_RESULTS_FILENAME = "search-results.json"

SEARCH_CARD_BUCKETS: Final[tuple[str, ...]] = (
    "openalex",
    "crossref",
    "consensus",
    "papers",
    "results",
    "unpaywall",
    "pdf_files",
    "abstract_files",
    "candidate_summary",
)


def normalized_title_lookup_key(title: object) -> str:
    """Canonical academic-term title key used for search-card metadata lookups."""
    if not isinstance(title, str) or not title.strip():
        return ""
    tokens = tokenize_academic_terms(title)
    return " ".join(tokens) if tokens else " ".join(title.casefold().split())


def extract_primary_topic_text(raw: object) -> str:
    """Extract a clean primary topic string from a raw topic string or OpenAlex topic dict."""
    if isinstance(raw, str):
        return raw.strip()[:120]
    if isinstance(raw, Mapping) and isinstance((display := raw.get("display_name")), str):
        return display.strip()[:120]
    return ""


def iter_research_sources(
    essay_id: str,
    depths: Sequence[str] = ("summary", "full"),
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(depth, source)`` dicts stored under ``state['research']``."""
    state = load_state(essay_id)
    research = state.get("research") if isinstance(state, dict) else None
    if not isinstance(research, dict):
        return
    for depth in depths:
        record = research.get(depth)
        sources = record.get("sources") if isinstance(record, dict) else None
        if isinstance(sources, list):
            for item in sources:
                if isinstance(item, dict):
                    yield depth, item


class SearchCardMetadataIndex(NamedTuple):
    """Best-effort index of ``cited_by_count``, ``abstract``, and ``primary_topic`` by DOI and title."""

    by_doi: dict[str, dict[str, Any]]
    by_title: dict[str, dict[str, Any]]

    def lookup(self, *, doi: str | None = None, title: str | None = None) -> Mapping[str, Any]:
        """Look up merged metadata by canonical DOI first, then normalized title."""
        if (doi_key := canonical_doi(doi)) and (found := self.by_doi.get(doi_key)):
            return found
        if (title_key := normalized_title_lookup_key(title)) and (
            found := self.by_title.get(title_key)
        ):
            return found
        return {}


def _resolve_search_card(card_or_essay_id: Mapping[str, Any] | str) -> Mapping[str, Any]:
    if isinstance(card_or_essay_id, str):
        try:
            loaded = load_search_card(card_or_essay_id)
        except Exception:
            return {}
        return loaded if isinstance(loaded, Mapping) else {}
    return card_or_essay_id if isinstance(card_or_essay_id, Mapping) else {}


def iter_search_card_bucket_hits(
    card_or_essay_id: Mapping[str, Any] | str,
    *,
    buckets: Sequence[str] = SEARCH_CARD_BUCKETS,
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Yield ``(bucket_name, hit)`` for every mapping hit across ``buckets``."""
    card = _resolve_search_card(card_or_essay_id)
    if not card:
        return
    for bucket_name in buckets:
        bucket = card.get(bucket_name)
        items: Sequence[Any] = ()
        if isinstance(bucket, Mapping):
            raw_items = bucket.get("hits") or bucket.get("items") or bucket.get("results") or ()
            if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
                items = raw_items
        elif isinstance(bucket, Sequence) and not isinstance(bucket, (str, bytes)):
            items = bucket
        for hit in items:
            if isinstance(hit, Mapping):
                yield bucket_name, hit


def iter_search_card_hits(
    card_or_essay_id: Mapping[str, Any] | str,
    *,
    buckets: Sequence[str] = SEARCH_CARD_BUCKETS,
) -> Iterator[Mapping[str, Any]]:
    """Yield every mapping hit across ``buckets`` in order."""
    for _bucket_name, hit in iter_search_card_bucket_hits(card_or_essay_id, buckets=buckets):
        yield hit


def _iter_card_hits_including_questions(
    card_or_essay_id: Mapping[str, Any] | str,
) -> Iterator[Mapping[str, Any]]:
    card = _resolve_search_card(card_or_essay_id)
    yield from iter_search_card_hits(card)
    raw_questions = card.get("questions")
    if isinstance(raw_questions, list):
        for slot in raw_questions:
            if not isinstance(slot, Mapping):
                continue
            for key in ("openalex", "consensus"):
                block = slot.get(key)
                hits = block.get("hits") if isinstance(block, Mapping) else None
                if isinstance(hits, list):
                    for hit in hits:
                        if isinstance(hit, Mapping):
                            yield hit


def retracted_sets_from_hits(
    hits: Iterable[Mapping[str, Any]],
) -> tuple[set[str], dict[str, set[str]]]:
    """Collect canonical retracted DOIs and retracted normalized titles from ``hits``."""
    retracted_dois: set[str] = set()
    retracted_titles: dict[str, set[str]] = {}
    for hit in hits:
        if not isinstance(hit, Mapping) or not is_retracted_source(hit):
            continue
        r_doi = canonical_doi(hit.get("doi"))
        if r_doi:
            retracted_dois.add(r_doi)
        if r_title := normalized_title_key(hit.get("title")):
            retracted_titles.setdefault(r_title, set()).add(r_doi)
    return retracted_dois, retracted_titles


def is_retracted_in_index(
    hit: Mapping[str, Any],
    retracted_dois: set[str],
    retracted_titles: Mapping[str, set[str]],
) -> bool:
    """True when ``hit`` is retracted directly, by cross-registry DOI, or as a preprint/no-DOI twin."""
    if is_retracted_source(hit):
        return True
    hit_doi = canonical_doi(hit.get("doi"))
    if hit_doi and hit_doi in retracted_dois:
        return True
    hit_title = normalized_title_key(hit.get("title"))
    if hit_title and hit_title in retracted_titles:
        ret_dois = retracted_titles[hit_title]
        if (
            not hit_doi
            or "" in ret_dois
            or hit_doi in ret_dois
            or is_preprint_doi(hit_doi)
            or any(r_doi and is_preprint_doi(r_doi) for r_doi in ret_dois)
        ):
            return True
    return False


def retracted_dois_in_search_card(card_or_essay_id: Mapping[str, Any] | str) -> set[str]:
    retracted_dois, _retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card_or_essay_id)
    )
    return retracted_dois


def retracted_titles_in_search_card(
    card_or_essay_id: Mapping[str, Any] | str,
) -> dict[str, set[str]]:
    _retracted_dois, retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card_or_essay_id)
    )
    return retracted_titles


def _has_real_abstract(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not is_placeholder_abstract(value)


def _merge_hit_metadata(
    slot: dict[str, Any],
    hit: Mapping[str, Any],
    *,
    topic_as_text: bool = False,
    include_urls: bool = False,
    include_decision: bool = False,
) -> None:
    if not _has_real_abstract(slot.get("abstract")):
        for abs_key in ("abstract", "abstract_snippet"):
            raw_abs = hit.get(abs_key)
            if _has_real_abstract(raw_abs):
                slot["abstract"] = str(raw_abs).strip()
                break
    if not extract_primary_topic_text(slot.get("primary_topic")):
        topic_text = extract_primary_topic_text(hit.get("primary_topic"))
        if topic_text:
            raw_topic = hit["primary_topic"]
            slot["primary_topic"] = (
                topic_text
                if topic_as_text
                else (dict(raw_topic) if isinstance(raw_topic, dict) else raw_topic)
            )
    raw_cited = hit.get("cited_by_count")
    if (
        isinstance(raw_cited, int)
        and not isinstance(raw_cited, bool)
        and raw_cited >= 0
        and not (
            isinstance(slot.get("cited_by_count"), int)
            and not isinstance(slot.get("cited_by_count"), bool)
        )
    ):
        slot["cited_by_count"] = raw_cited
    if include_decision and not (isinstance(slot.get("decision"), dict) and slot["decision"]):
        raw_dec = hit.get("decision")
        if isinstance(raw_dec, dict) and raw_dec:
            slot["decision"] = dict(raw_dec)
    if include_urls:
        raw_title = hit.get("title")
        if (
            isinstance(raw_title, str)
            and raw_title.strip()
            and not (isinstance(slot.get("title"), str) and slot["title"].strip())
        ):
            slot["title"] = raw_title.strip()
        if (pdf_url := web_address(hit.get("pdf_url"))) and not web_address(slot.get("pdf_url")):
            slot["pdf_url"] = pdf_url
        oa_url = web_address(hit.get("oa_url")) or web_address(hit.get("open_access_url"))
        if oa_url and not web_address(slot.get("oa_url")):
            slot["oa_url"] = oa_url


def index_search_card_metadata(
    card_or_essay_id: Mapping[str, Any] | str,
) -> SearchCardMetadataIndex:
    """Build a best-effort metadata index across all canonical search-card buckets."""
    by_doi: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for hit in iter_search_card_hits(card_or_essay_id):
        if doi_key := canonical_doi(hit.get("doi")):
            _merge_hit_metadata(by_doi.setdefault(doi_key, {}), hit, topic_as_text=True)
        if title_key := normalized_title_lookup_key(hit.get("title")):
            _merge_hit_metadata(by_title.setdefault(title_key, {}), hit, topic_as_text=True)
    return SearchCardMetadataIndex(by_doi=by_doi, by_title=by_title)


def _titles_can_share(left_doi: str, right_doi: str) -> bool:
    return (
        not left_doi
        or not right_doi
        or left_doi == right_doi
        or (is_preprint_doi(left_doi) != is_preprint_doi(right_doi))
    )


def enrich_candidate_rows(
    card_or_essay_id: Mapping[str, Any] | str,
    rows: Sequence[Mapping[str, Any]],
    *,
    buckets: Sequence[str] = SEARCH_CARD_BUCKETS,
    include_decision: bool = False,
    share_preprint_titles: bool = False,
) -> list[dict[str, Any]]:
    """Enrich candidate download rows using non-retracted hits across ``buckets``."""
    card = _resolve_search_card(card_or_essay_id)
    retracted_dois, retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card)
    )
    title_key_fn = normalized_title_key if share_preprint_titles else normalized_title_lookup_key
    by_doi: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    pdf_urls: set[str] = set()
    oa_urls: set[str] = set()

    def _index_url(
        raw_url: str,
        hit_row: Mapping[str, Any],
        slot_row: dict[str, Any],
        url_set: set[str] | None = None,
    ) -> None:
        if url_set is not None:
            url_set.add(raw_url)
        if share_preprint_titles:
            by_url.setdefault(raw_url, slot_row)
        else:
            _merge_hit_metadata(by_url.setdefault(raw_url, {}), hit_row, include_urls=True)

    for hit in iter_search_card_hits(card, buckets=buckets):
        if is_retracted_in_index(hit, retracted_dois, retracted_titles):
            continue
        doi_key = canonical_doi(hit.get("doi"))
        title_key = title_key_fn(hit.get("title"))
        slot = by_doi.setdefault(doi_key, {}) if doi_key else {}
        if doi_key and not slot.get("doi"):
            slot["doi"] = doi_key
        _merge_hit_metadata(slot, hit, include_urls=True, include_decision=include_decision)
        if title_key:
            existing_title = by_title.get(title_key)
            if existing_title is None:
                by_title[title_key] = slot if share_preprint_titles else dict(slot)
            elif share_preprint_titles:
                if _titles_can_share(doi_key, canonical_doi(existing_title.get("doi"))):
                    _merge_hit_metadata(
                        existing_title, slot, include_urls=True, include_decision=include_decision
                    )
                    _merge_hit_metadata(
                        slot, existing_title, include_urls=True, include_decision=include_decision
                    )
            else:
                _merge_hit_metadata(
                    existing_title, hit, include_urls=True, include_decision=include_decision
                )
        if pdf_url := web_address(hit.get("pdf_url")):
            _index_url(pdf_url, hit, slot, pdf_urls)
        for oa_key in ("oa_url", "open_access_url"):
            if oa_url := web_address(hit.get(oa_key)):
                _index_url(oa_url, hit, slot, oa_urls)
        if not share_preprint_titles and (raw_url := web_address(hit.get("url"))):
            _index_url(raw_url, hit, slot)

    enriched: list[dict[str, Any]] = []
    for row in rows:
        if share_preprint_titles and is_retracted_in_index(row, retracted_dois, retracted_titles):
            continue
        item: dict[str, Any] = dict(row)
        doi_key = canonical_doi(row.get("doi"))
        raw_row_url = row.get("url")
        row_url = raw_row_url if isinstance(raw_row_url, str) else ""
        title_key = title_key_fn(row.get("title"))
        title_hit = by_title.get(title_key) if title_key else None
        matched: Mapping[str, Any] | None = (
            (by_doi.get(doi_key) if doi_key else None)
            or (by_url.get(row_url) if row_url else None)
            or title_hit
        )
        if matched is not None:
            _merge_hit_metadata(item, matched, include_decision=include_decision)
            if (
                not item.get("title")
                and isinstance(matched.get("title"), str)
                and matched["title"].strip()
            ):
                item["title"] = matched["title"].strip()
        if (
            share_preprint_titles
            and title_hit is not None
            and title_hit is not matched
            and _titles_can_share(doi_key, canonical_doi(title_hit.get("doi")))
        ):
            _merge_hit_metadata(item, title_hit, include_decision=include_decision)
        if not _has_real_abstract(item.get("abstract")) and _has_real_abstract(
            item.get("abstract_snippet")
        ):
            item["abstract"] = str(item["abstract_snippet"]).strip()
        hit_pdf_url = web_address(matched.get("pdf_url")) if matched is not None else ""
        hit_oa_url = (
            (web_address(matched.get("oa_url")) or web_address(matched.get("open_access_url")))
            if matched is not None
            else ""
        )
        if row_url.strip():
            if row_url == hit_pdf_url or row_url in pdf_urls:
                item["pdf_url"] = row_url
            elif row_url == hit_oa_url or row_url in oa_urls:
                item.pop("pdf_url", None)
                item["oa_url"] = row_url
        elif hit_pdf_url:
            item["pdf_url"] = hit_pdf_url
        elif hit_oa_url:
            item["oa_url"] = hit_oa_url
        enriched.append(item)
    return enriched


def search_results_path(essay_id: str) -> Path:
    return work_dir(essay_id) / SEARCH_RESULTS_FILENAME


def load_search_card(essay_id: str) -> dict[str, Any]:
    loaded = read_json(search_results_path(essay_id), default={})
    return loaded if isinstance(loaded, dict) else {}


def save_search_card(essay_id: str, record: dict[str, Any]) -> Path:
    target = search_results_path(essay_id)
    write_json(target, record, mkdir=True)
    return target


def load_gather_record(essay_id: str) -> dict[str, Any] | None:
    gather = load_search_card(essay_id).get("gather")
    return gather if isinstance(gather, dict) else None


def _load_card_dict_list(essay_id: str, key: str) -> list[dict[str, Any]]:
    raw = load_search_card(essay_id).get(key)
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def load_prior_pdf_files(essay_id: str) -> list[dict[str, Any]]:
    return _load_card_dict_list(essay_id, "pdf_files")


def load_prior_abstract_files(essay_id: str) -> list[dict[str, Any]]:
    return _load_card_dict_list(essay_id, "abstract_files")


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def verified_doi_lookup_field(
    essay_id: str,
    raw_doi: str | None,
    folded_text: str,
    field: str,
) -> str | None:
    """Stored lookup ``field`` for a canonical DOI verified in gathered text."""
    target = canonical_doi(raw_doi)
    if not essay_id or not target:
        return None
    if target not in folded_text and re.sub(r"\s+", "", target) not in re.sub(
        r"\s+", "", folded_text
    ):
        return None
    stored = load_search_card(essay_id)
    for key in ("pdf_files", "abstract_files"):
        rows = stored.get(key)
        for row in rows if isinstance(rows, list) else ():
            if isinstance(row, dict) and canonical_doi(row.get("doi")) == target:
                if found := _clean_text(row.get(field)):
                    return found
    allowed, _digests = research_index(load_state(essay_id))
    for prior in allowed.values():
        raw_prior: object = prior
        if not isinstance(raw_prior, dict) or canonical_doi(prior.get("doi")) != target:
            continue
        provenance = prior.get("field_sources")
        if isinstance(provenance, dict) and provenance.get(field) == LOOKUP:
            if found := _clean_text(prior.get(field)):
                return found
    return None
