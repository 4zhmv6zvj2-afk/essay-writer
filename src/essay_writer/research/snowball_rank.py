"""Pure snowball candidate construction, deduplication, co-citation fairness, and seed prep."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from essay_writer.domain.source_identity import sanitize_remote_text
from essay_writer.domain.source_relevance import (
    normalized_title_key,
    sanitize_evidence_text,
)
from essay_writer.domain.study_quality import assess_study_quality
from essay_writer.research.openalex_parse import (
    OPENALEX_MAX_TOPIC_CHARS,
    openalex_abstract_from_index,
    openalex_authors,
    openalex_cited_by_count,
    openalex_journal,
    openalex_oa_pdf_url,
    openalex_primary_topic,
)
from essay_writer.research.registry_check import (
    TWO_REGISTRY_MAX_TITLE_CHARS,
    openalex_work_id,
)
from essay_writer.research.registry_parse import (
    MAX_REGISTRY_TITLE_CHARS,
    scrub_registry_text,
    year_int,
)
from essay_writer.research.sources import canonical_doi, is_retracted_source, valid_doi

SNOWBALL_MAX_SEEDS: Final[int] = 3
SNOWBALL_MAX_BATCH_REFS: Final[int] = 25
SNOWBALL_MAX_RESULTS: Final[int] = 20
SNOWBALL_MAX_AUTHORS: Final[int] = 12
SNOWBALL_MAX_ABSTRACT_WORDS: Final[int] = 500
SNOWBALL_MAX_ABSTRACT_WORD_LEN: Final[int] = 120
SNOWBALL_MAX_ABSTRACT_CHARS: Final[int] = 4_000
SNOWBALL_MAX_SNIPPET_CHARS: Final[int] = 250


def clamp_snowball_limit(value: int, default: int = 8) -> int:
    """Clamp a requested snowball bucket size into ``[0, SNOWBALL_MAX_RESULTS]``."""
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(0, min(value, SNOWBALL_MAX_RESULTS))


def clean_snowball_title(raw_title: object, *, extra_secrets: Sequence[str] = ()) -> str:
    """Sanitize, scrub, and cap an OpenAlex seed or candidate title."""
    if not isinstance(raw_title, str) or not raw_title.strip():
        return ""
    sanitized = sanitize_remote_text(raw_title)
    if not sanitized:
        return ""
    return scrub_registry_text(sanitized, extra_secrets=extra_secrets)[
        :MAX_REGISTRY_TITLE_CHARS
    ].rstrip()


def snowball_work_record_with_abstract(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
    co_citation_count: int = 0,
) -> tuple[dict[str, Any], str] | None:
    """Build a sanitized snowball candidate record and its full scrubbed abstract."""
    if is_retracted_source(work):
        return None
    title = clean_snowball_title(work.get("title"), extra_secrets=extra_secrets)
    if not title:
        return None
    year = year_int(work.get("publication_year"))
    doi = canonical_doi(work.get("doi")) or None
    cited_by_count = openalex_cited_by_count(work) or 0
    raw_abstract = openalex_abstract_from_index(
        work.get("abstract_inverted_index"),
        max_words=SNOWBALL_MAX_ABSTRACT_WORDS,
        max_word_len=SNOWBALL_MAX_ABSTRACT_WORD_LEN,
        max_chars=SNOWBALL_MAX_ABSTRACT_CHARS,
        extra_secrets=extra_secrets,
    )
    abstract_full = sanitize_evidence_text(raw_abstract, max_chars=SNOWBALL_MAX_ABSTRACT_CHARS)
    abstract_snippet = sanitize_evidence_text(abstract_full, max_chars=SNOWBALL_MAX_SNIPPET_CHARS)
    primary_topic = openalex_primary_topic(
        work,
        max_chars=OPENALEX_MAX_TOPIC_CHARS,
        extra_secrets=extra_secrets,
    )
    safe_co_cites = (
        co_citation_count
        if isinstance(co_citation_count, int)
        and not isinstance(co_citation_count, bool)
        and co_citation_count >= 0
        else 0
    )
    record: dict[str, Any] = {
        "title": title,
        "authors": openalex_authors(
            work,
            limit=SNOWBALL_MAX_AUTHORS,
            preserve_last=False,
            extra_secrets=extra_secrets,
        ),
        "year": year,
        "doi": doi,
        "journal": openalex_journal(work, extra_secrets=extra_secrets),
        "cited_by_count": cited_by_count,
        "oa_pdf_url": openalex_oa_pdf_url(work, extra_secrets=extra_secrets),
        "primary_topic": primary_topic,
        "abstract_snippet": abstract_snippet,
        "co_citation_count": safe_co_cites,
        "study_quality": assess_study_quality(
            title=title,
            text=abstract_full,
            year=year,
            cited_by_count=cited_by_count,
        ),
    }
    return record, abstract_full


def snowball_dedupe_key(work: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    """Return a stable deduplication key (DOI, OpenAlex work ID, or normalized title)."""
    doi = record.get("doi")
    if isinstance(doi, str) and doi:
        return f"doi:{doi.casefold()}"
    work_id = openalex_work_id(work.get("id"))
    if work_id:
        return f"oa:{work_id}"
    normalized = re.sub(r"\s+", " ", str(record.get("title") or "").strip().casefold())
    return f"title:{normalized}"


def select_cocited_batch_ids(
    per_seed_refs: Sequence[tuple[int, Sequence[str]]],
    *,
    seed_work_ids: set[str],
    max_batch: int = SNOWBALL_MAX_BATCH_REFS,
) -> tuple[list[str], dict[str, int]]:
    """Select up to ``max_batch`` backward reference IDs fairly across seeds by co-citation."""
    filtered_per_seed: list[tuple[int, list[str]]] = []
    co_citation_counts: dict[str, int] = {}
    earliest_seed_rank: dict[str, int] = {}
    first_seed_index: dict[str, int] = {}
    first_ref_index: dict[str, int] = {}

    for seed_idx, refs in per_seed_refs:
        kept_refs = [rid for rid in refs if rid not in seed_work_ids]
        filtered_per_seed.append((seed_idx, kept_refs))
        for ref_idx, rid in enumerate(kept_refs):
            co_citation_counts[rid] = co_citation_counts.get(rid, 0) + 1
            if rid not in earliest_seed_rank or ref_idx < earliest_seed_rank[rid]:
                earliest_seed_rank[rid] = ref_idx
            if rid not in first_seed_index:
                first_seed_index[rid] = seed_idx
                first_ref_index[rid] = ref_idx

    if not co_citation_counts or max_batch <= 0:
        return [], co_citation_counts

    # Reserve 1 slot per seed (earliest reference not yet reserved) so no single seed hogs all slots.
    reserved: list[str] = []
    reserved_set: set[str] = set()
    for _seed_idx, kept_refs in filtered_per_seed:
        for rid in kept_refs:
            if rid not in reserved_set:
                reserved_set.add(rid)
                reserved.append(rid)
                break
        if len(reserved) >= max_batch:
            break

    remaining = [rid for rid in co_citation_counts if rid not in reserved_set]

    def _sort_key(rid: str) -> tuple[int, int, int, int]:
        return (
            -co_citation_counts[rid],
            earliest_seed_rank[rid],
            first_seed_index[rid],
            first_ref_index[rid],
        )

    remaining.sort(key=_sort_key)
    selected = [*reserved, *remaining[: max(0, max_batch - len(reserved))]]
    selected.sort(key=_sort_key)
    return selected, co_citation_counts


def merge_bucket_provenance(
    provenance_out: dict[str, Any] | None,
    bucket_provenance: Mapping[str, Any],
) -> None:
    """Merge per-bucket decision provider provenance into the caller's accumulator."""
    if provenance_out is None or not bucket_provenance:
        return
    prov_items = provenance_out.setdefault("providers_used", [])
    for item in bucket_provenance.get("providers_used") or ():
        if item not in prov_items:
            prov_items.append(item)
    hop_items = provenance_out.setdefault("fallback_hops", [])
    for hop in bucket_provenance.get("fallback_hops") or ():
        if hop not in hop_items:
            hop_items.append(hop)
    bucket_checked = bucket_provenance.get("items_checked")
    if type(bucket_checked) is int and bucket_checked > 0:
        prev_checked = provenance_out.get("items_checked")
        provenance_out["items_checked"] = (
            prev_checked + bucket_checked
            if type(prev_checked) is int and prev_checked > 0
            else bucket_checked
        )


def normalize_snowball_seeds(
    seed_dois: Sequence[str],
    seed_titles: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[str], list[tuple[str, str, int | None]], set[str]]:
    """Validate and cap up to ``SNOWBALL_MAX_SEEDS`` DOI and title seeds."""
    cleaned_seeds: list[str] = []
    seen_seed_dois: set[str] = set()
    for raw_doi in seed_dois:
        cleaned = valid_doi(raw_doi)
        if not cleaned or cleaned in seen_seed_dois:
            continue
        seen_seed_dois.add(cleaned)
        cleaned_seeds.append(cleaned)
        if len(cleaned_seeds) >= SNOWBALL_MAX_SEEDS:
            break

    cleaned_title_seeds: list[tuple[str, str, int | None]] = []
    seen_seed_title_keys: set[str] = set()
    remaining_seed_slots = SNOWBALL_MAX_SEEDS - len(cleaned_seeds)
    if remaining_seed_slots > 0 and seed_titles:
        for item in seed_titles:
            raw_item: object = item
            if not isinstance(raw_item, Mapping):
                continue
            raw_title = item.get("title")
            if not isinstance(raw_title, str) or not raw_title.strip():
                continue
            clean_title = re.sub(r"\s+", " ", raw_title).strip()[:TWO_REGISTRY_MAX_TITLE_CHARS]
            norm_title = normalized_title_key(clean_title)
            if not norm_title or norm_title in seen_seed_title_keys:
                continue
            seen_seed_title_keys.add(norm_title)
            cleaned_title_seeds.append((clean_title, norm_title, year_int(item.get("year"))))
            if len(cleaned_title_seeds) >= remaining_seed_slots:
                break
    return cleaned_seeds, cleaned_title_seeds, seen_seed_title_keys
