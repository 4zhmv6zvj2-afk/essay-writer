"""Backwards-compatible Harvard author facade delegating to ``camp_cite.styles.harvard_ctr``."""

from __future__ import annotations

from camp_cite.styles.harvard_ctr import (
    PARTICLES,
    accepted_author_variants,
    author_identity_key,
    cite_name,
    clean_str,
    clean_text,
    format_harvard_author,
    format_natural_initials_list,
    given_initials,
    is_anonymous_periodical,
    join_authors,
    lead_surname,
    line_covers_cite,
    line_names_surname,
    normalize_author,
    parse_authors,
    reference_sort_key,
    sort_name,
    structured_author_text,
)

__all__ = [
    "PARTICLES",
    "accepted_author_variants",
    "author_identity_key",
    "cite_name",
    "clean_str",
    "clean_text",
    "format_harvard_author",
    "format_natural_initials_list",
    "given_initials",
    "is_anonymous_periodical",
    "join_authors",
    "lead_surname",
    "line_covers_cite",
    "line_names_surname",
    "normalize_author",
    "parse_authors",
    "reference_sort_key",
    "sort_name",
    "structured_author_text",
]
