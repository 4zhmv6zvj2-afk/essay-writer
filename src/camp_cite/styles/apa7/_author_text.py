"""Shared author text and initials helpers for APA 7th Edition."""

from __future__ import annotations

from camp_cite.styles._author_common import extract_initial_tokens

__all__ = ["clean_str", "format_initials"]


def clean_str(value: object) -> str:
    """Return a trimmed string for scalar text, or empty string otherwise."""
    if isinstance(value, str):
        return value.strip()
    return ""


def format_initials(given: str) -> str:
    """Format personal given names into APA 7th initials with spaces (e.g. ``A. B.``, ``J.-P.``)."""
    return " ".join(
        extract_initial_tokens(given, dotted=True, expand_stacked=False, clean_fn=clean_str)
    )
