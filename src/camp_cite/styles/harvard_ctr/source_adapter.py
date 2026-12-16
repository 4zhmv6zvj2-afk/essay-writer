"""Bidirectional adapters between SourceCard and Harvard CTR mapping dicts.

Delegates directly to the single canonical coercion module ``camp_cite.coerce``.
"""

from __future__ import annotations

from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping

__all__ = [
    "mapping_to_source_card",
    "source_card_to_mapping",
]
