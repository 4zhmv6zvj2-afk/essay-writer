"""Single owner of sequence ``search-results.json`` persistence and lookup queries.

Mirrors ``research/download_state.py`` so search, downloads, gather-floor
checks, saved-source lookups, and DOI reconciliation never parse
``search-results.json`` directly or drift in how they match verified DOIs.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from essay_writer.research.sources import LOOKUP, canonical_doi
from essay_writer.workspace.durable import read_json, write_json
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state, research_index

SEARCH_RESULTS_FILENAME = "search-results.json"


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
        if not isinstance(prior, dict):
            continue
        if canonical_doi(prior.get("doi")) != target:
            continue
        provenance = prior.get("field_sources")
        if isinstance(provenance, dict) and provenance.get(field) == LOOKUP:
            found = _clean_text(prior.get(field))
            if found:
                return found
    return None
