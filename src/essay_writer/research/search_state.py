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
    if tokens:
        return " ".join(tokens)
    return " ".join(title.casefold().split())


def extract_primary_topic_text(raw: object) -> str:
    """Extract a clean primary topic string from a raw topic string or OpenAlex topic dict."""
    if isinstance(raw, str):
        return raw.strip()[:120]
    if isinstance(raw, Mapping):
        display = raw.get("display_name")
        if isinstance(display, str):
            return display.strip()[:120]
    return ""


class SearchCardMetadataIndex(NamedTuple):
    """Best-effort index of ``cited_by_count``, ``abstract``, and ``primary_topic`` by DOI and title."""

    by_doi: dict[str, dict[str, Any]]
    by_title: dict[str, dict[str, Any]]

    def lookup(
        self,
        *,
        doi: str | None = None,
        title: str | None = None,
    ) -> Mapping[str, Any]:
        """Look up merged metadata by canonical DOI first, then normalized title."""
        doi_key = canonical_doi(doi)
        if doi_key:
            found = self.by_doi.get(doi_key)
            if found:
                return found
        title_key = normalized_title_lookup_key(title)
        if title_key:
            found = self.by_title.get(title_key)
            if found:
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
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Yield ``(bucket_name, hit)`` for every mapping hit across the canonical 9 ``SEARCH_CARD_BUCKETS``."""
    card = _resolve_search_card(card_or_essay_id)
    if not card:
        return
    for bucket_name in SEARCH_CARD_BUCKETS:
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


def iter_search_card_hits(card_or_essay_id: Mapping[str, Any] | str) -> Iterator[Mapping[str, Any]]:
    """Yield every mapping hit across the canonical 9 ``SEARCH_CARD_BUCKETS`` in order."""
    for _bucket_name, hit in iter_search_card_bucket_hits(card_or_essay_id):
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
                if not isinstance(block, Mapping):
                    continue
                hits = block.get("hits")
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
        r_title = normalized_title_key(hit.get("title"))
        if r_title:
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
    """Return canonical DOIs marked retracted in any search-card bucket or question slot."""
    retracted_dois, _retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card_or_essay_id)
    )
    return retracted_dois


def retracted_titles_in_search_card(
    card_or_essay_id: Mapping[str, Any] | str,
) -> dict[str, set[str]]:
    """Return normalized titles marked retracted in any search-card bucket or question slot."""
    _retracted_dois, retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card_or_essay_id)
    )
    return retracted_titles


def _merge_metadata_entry(
    target: dict[str, dict[str, Any]],
    key: str,
    hit: Mapping[str, Any],
) -> None:
    if not key:
        return
    slot = target.setdefault(key, {})
    raw_cited = hit.get("cited_by_count")
    if (
        isinstance(raw_cited, int)
        and not isinstance(raw_cited, bool)
        and raw_cited >= 0
        and "cited_by_count" not in slot
    ):
        slot["cited_by_count"] = raw_cited
    raw_abs = hit.get("abstract") or hit.get("abstract_snippet")
    if (
        isinstance(raw_abs, str)
        and raw_abs.strip()
        and not is_placeholder_abstract(raw_abs)
        and not slot.get("abstract")
    ):
        slot["abstract"] = raw_abs.strip()
    topic = extract_primary_topic_text(hit.get("primary_topic"))
    if topic and not slot.get("primary_topic"):
        slot["primary_topic"] = topic


def index_search_card_metadata(
    card_or_essay_id: Mapping[str, Any] | str,
) -> SearchCardMetadataIndex:
    """Build a best-effort metadata index across all canonical search-card buckets."""
    by_doi: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for hit in iter_search_card_hits(card_or_essay_id):
        doi_key = canonical_doi(hit.get("doi"))
        if doi_key:
            _merge_metadata_entry(by_doi, doi_key, hit)
        title_key = normalized_title_lookup_key(hit.get("title"))
        if title_key:
            _merge_metadata_entry(by_title, title_key, hit)
    return SearchCardMetadataIndex(by_doi=by_doi, by_title=by_title)


def _merge_candidate_slot(slot: dict[str, Any], hit: Mapping[str, Any]) -> None:
    raw_abs = hit.get("abstract") or hit.get("abstract_snippet")
    if (
        isinstance(raw_abs, str)
        and raw_abs.strip()
        and not is_placeholder_abstract(raw_abs)
        and "abstract" not in slot
    ):
        slot["abstract"] = raw_abs.strip()
    if "primary_topic" not in slot and extract_primary_topic_text(hit.get("primary_topic")):
        slot["primary_topic"] = hit["primary_topic"]
    raw_cited = hit.get("cited_by_count")
    if (
        isinstance(raw_cited, int)
        and not isinstance(raw_cited, bool)
        and raw_cited >= 0
        and "cited_by_count" not in slot
    ):
        slot["cited_by_count"] = raw_cited
    raw_title = hit.get("title")
    if isinstance(raw_title, str) and raw_title.strip() and "title" not in slot:
        slot["title"] = raw_title.strip()
    pdf_url = web_address(hit.get("pdf_url"))
    if pdf_url and "pdf_url" not in slot:
        slot["pdf_url"] = pdf_url
    oa_url = web_address(hit.get("oa_url")) or web_address(hit.get("open_access_url"))
    if oa_url and "oa_url" not in slot:
        slot["oa_url"] = oa_url


def enrich_candidate_rows(
    card_or_essay_id: Mapping[str, Any] | str,
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Enrich candidate download rows using non-retracted hits across all 9 search-card buckets."""
    card = _resolve_search_card(card_or_essay_id)
    hits = list(iter_search_card_hits(card))
    retracted_dois, retracted_titles = retracted_sets_from_hits(
        _iter_card_hits_including_questions(card)
    )

    by_doi: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    pdf_urls: set[str] = set()
    oa_urls: set[str] = set()

    for hit in hits:
        if is_retracted_in_index(hit, retracted_dois, retracted_titles):
            continue
        doi_key = canonical_doi(hit.get("doi"))
        if doi_key:
            _merge_candidate_slot(by_doi.setdefault(doi_key, {}), hit)
        title_key = normalized_title_lookup_key(hit.get("title"))
        if title_key:
            _merge_candidate_slot(by_title.setdefault(title_key, {}), hit)
        pdf_url = web_address(hit.get("pdf_url"))
        if pdf_url:
            pdf_urls.add(pdf_url)
            _merge_candidate_slot(by_url.setdefault(pdf_url, {}), hit)
        for oa_key in ("oa_url", "open_access_url"):
            oa_url = web_address(hit.get(oa_key))
            if oa_url:
                oa_urls.add(oa_url)
                _merge_candidate_slot(by_url.setdefault(oa_url, {}), hit)
        raw_url = web_address(hit.get("url"))
        if raw_url:
            _merge_candidate_slot(by_url.setdefault(raw_url, {}), hit)

    enriched: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = dict(row)
        doi_key = canonical_doi(row.get("doi"))
        raw_row_url = row.get("url")
        row_url = raw_row_url if isinstance(raw_row_url, str) else ""
        matched: Mapping[str, Any] | None = by_doi.get(doi_key) if doi_key else None
        if matched is None and row_url:
            matched = by_url.get(row_url)
        if matched is None:
            title_key = normalized_title_lookup_key(row.get("title"))
            if title_key:
                matched = by_title.get(title_key)
        if matched is not None:
            for field in ("abstract", "primary_topic", "cited_by_count"):
                if field in matched and field not in item:
                    item[field] = matched[field]
            if (
                not item.get("title")
                and isinstance(matched.get("title"), str)
                and matched["title"].strip()
            ):
                item["title"] = matched["title"].strip()
        hit_pdf_url = web_address(matched.get("pdf_url")) if matched is not None else ""
        hit_oa_url = (
            (web_address(matched.get("oa_url")) or web_address(matched.get("open_access_url")))
            if matched is not None
            else ""
        )
        if row_url:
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
    return enriched


def search_results_path(essay_id: str) -> Path:
    return work_dir(essay_id) / SEARCH_RESULTS_FILENAME


def load_search_card(essay_id: str) -> dict[str, Any]:
    """Read the persisted search record for ``essay_id``, or ``{}`` when absent/damaged."""
    loaded = read_json(search_results_path(essay_id), default={})
    return loaded if isinstance(loaded, dict) else {}


def save_search_card(essay_id: str, record: dict[str, Any]) -> Path:
    """Persist ``search-results.json`` atomically with the checkout-write guard."""
    target = search_results_path(essay_id)
    write_json(target, record, mkdir=True)
    return target


def load_gather_record(essay_id: str) -> dict[str, Any] | None:
    """Return the ``gather`` sub-record on ``search-results.json``, if present."""
    gather = load_search_card(essay_id).get("gather")
    return gather if isinstance(gather, dict) else None


def load_prior_pdf_files(essay_id: str) -> list[dict[str, Any]]:
    """Prior ``pdf_files`` lookup metadata saved on ``search-results.json``, if any."""
    raw = load_search_card(essay_id).get("pdf_files")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def load_prior_abstract_files(essay_id: str) -> list[dict[str, Any]]:
    """Prior ``abstract_files`` lookup metadata saved on ``search-results.json``, if any."""
    raw = load_search_card(essay_id).get("abstract_files")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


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
    """Stored lookup ``field`` for a canonical DOI verified in gathered text.

    Uses whitespace-insensitive matching as a fallback so line-wrapped DOIs in
    extracted PDF text still reconcile cleanly for both author and title fields.
    """
    target = canonical_doi(raw_doi)
    if not essay_id or not target:
        return None
    if target not in folded_text and re.sub(r"\s+", "", target) not in re.sub(
        r"\s+", "", folded_text
    ):
        return None
    stored = load_search_card(essay_id)
    if stored:
        for key in ("pdf_files", "abstract_files"):
            rows = stored.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if canonical_doi(row.get("doi")) != target:
                    continue
                found = _clean_text(row.get(field))
                if found:
                    return found
    allowed, _digests = research_index(load_state(essay_id))
    for prior in allowed.values():
        raw_prior: object = prior
        if not isinstance(raw_prior, dict):
            continue
        if canonical_doi(prior.get("doi")) != target:
            continue
        provenance = prior.get("field_sources")
        if isinstance(provenance, dict) and provenance.get(field) == LOOKUP:
            found = _clean_text(prior.get(field))
            if found:
                return found
    return None
