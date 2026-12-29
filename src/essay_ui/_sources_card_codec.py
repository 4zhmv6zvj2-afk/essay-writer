"""Pure coercion helpers for ``SourceCardView`` fields and legacy saved payloads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from essay_ui._model_helpers import (
    as_mapping,
    clean_enum,
)
from essay_ui._model_helpers import (
    clean_opt_str as _opt_str,
)
from essay_ui._model_helpers import (
    clean_str as _str,
)
from essay_ui._model_helpers import (
    clean_str_tuple as _str_tuple,
)

VALID_TITLE_CASINGS: Final[frozenset[str]] = frozenset({"raw", "sentence", "title"})


def coerce_title_casing(raw: object) -> str:
    """Normalize a serialized ``title_casing`` value, defaulting unknown entries to ``'raw'``."""
    return clean_enum(raw, VALID_TITLE_CASINGS, "raw")


def title_casing_advisories_for(
    advisories_by_id: Mapping[str, Sequence[str]] | None,
    source_id: str,
) -> tuple[str, ...]:
    """Return scrubbed advisory strings for ``source_id`` from an optional lookup map."""
    if not advisories_by_id:
        return ()
    return _str_tuple(advisories_by_id.get(source_id))


def parse_source_card_fields(
    item: object,
    *,
    coerce_pos_int: Any,
    coerce_page_map: Any,
    validate_pdf_uri: Any,
    empty_page_map: Mapping[str, int],
) -> dict[str, Any] | None:
    """Parse one serialized ``SourceCardView`` mapping with backward-compatible defaults."""
    m = as_mapping(item)
    if m is None:
        return None
    sid = _str(m.get("source_id")).strip()
    if not sid:
        return None
    raw_status = _str(m.get("status"), "unused")
    if raw_status == "cited":
        status = "cited"
    elif raw_status == "planned":
        status = "planned"
    else:
        status = "unused"
    is_retracted = bool(m.get("retracted", False))
    is_missing = bool(m.get("missing_pdf", False))
    raw_total = None if (is_retracted or is_missing) else coerce_pos_int(m.get("pdf_total_pages"))
    raw_page_map = (
        empty_page_map
        if (is_retracted or is_missing)
        else coerce_page_map(m.get("pdf_page_index_map"), total_pages=raw_total)
    )
    return {
        "source_id": sid,
        "status": status,
        "retracted": is_retracted,
        "missing_pdf": is_missing,
        "pdf_file_uri": validate_pdf_uri(m.get("pdf_file_uri")),
        "title": _str(m.get("title")).strip(),
        "authors": _str_tuple(m.get("authors")),
        "year": _str(m.get("year")).strip(),
        "short_citation": _str(m.get("short_citation")).strip(),
        "doi": _opt_str(m.get("doi")),
        "journal": _opt_str(m.get("journal")),
        "locator": _str(m.get("locator")).strip(),
        "formatted_reference": _str(m.get("formatted_reference")).strip(),
        "key_findings": _str_tuple(m.get("key_findings")),
        "planned_claims": (),
        "draft_sections": (),
        "review_notes": (),
        "quotes": _str_tuple(m.get("quotes")),
        "printed_pages": _str_tuple(m.get("printed_pages")),
        "pdf_page_index_map": raw_page_map,
        "pdf_total_pages": raw_total,
        "title_casing": coerce_title_casing(m.get("title_casing")),
        "title_casing_advisories": _str_tuple(m.get("title_casing_advisories")),
    }
