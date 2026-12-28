"""APA 7th Edition §8.18 ``et al.`` collision expansion helper."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from camp_cite.model import SourceCard
from camp_cite.names import fold_sort_text
from camp_cite.styles.apa7._authors import (
    author_identity_key,
    in_text_author_name,
    primary_creators,
)
from camp_cite.styles.apa7._format import format_in_text_date

__all__ = ["_compute_et_al_shown_counts"]


def _compute_et_al_shown_counts(
    cards: Sequence[SourceCard],
    *,
    lead_initials_ids: frozenset[str],
    et_al_from: int,
    missing_year: str,
) -> dict[str, int]:
    """Compute per-source in-text author display counts for APA 7th 8.18 ``et al.`` collision expansion."""
    creators_by_id: dict[str, tuple[Any, ...]] = {}
    folded_names_by_id: dict[str, tuple[str, ...]] = {}
    shown: dict[str, int] = {}
    identities: dict[str, str] = {}
    base_years: dict[str, str] = {}

    initial_buckets: dict[tuple[str, bool, str], list[SourceCard]] = {}
    for card in cards:
        sid = card.source_id
        creators, _role = primary_creators(card)
        creators_by_id[sid] = creators
        identities[sid] = author_identity_key(card)
        base_years[sid] = format_in_text_date(card, year_suffix="", missing_year=missing_year)
        n = len(creators)
        if n >= 1 and (n >= et_al_from or card.has_et_al):
            shown[sid] = 1
            include_init = sid in lead_initials_ids
            folded = tuple(
                fold_sort_text(
                    in_text_author_name(creators[i], include_initials=(i == 0 and include_init))
                )
                for i in range(n)
            )
            folded_names_by_id[sid] = folded
            initial_buckets.setdefault((folded[0], True, base_years[sid]), []).append(card)
        else:
            shown[sid] = n

    def _needs_expansion(group: list[SourceCard]) -> bool:
        if len(group) < 2:
            return False
        first_ident = identities[group[0].source_id]
        if all(identities[c.source_id] == first_ident for c in group[1:]):
            return False
        return any(shown[c.source_id] < len(creators_by_id[c.source_id]) for c in group)

    active_buckets = [group for group in initial_buckets.values() if _needs_expansion(group)]
    while active_buckets:
        next_buckets: list[list[SourceCard]] = []
        for group in active_buckets:
            sub_buckets: dict[tuple[tuple[str, ...], bool], list[SourceCard]] = {}
            for card in group:
                sid = card.source_id
                n = len(creators_by_id[sid])
                prev_k = shown[sid]
                if prev_k < n:
                    nxt = prev_k + 1
                    # APA 7th 8.18: never use "et al." to stand for a single remaining author
                    if not card.has_et_al and nxt == n - 1:
                        nxt = n
                    shown[sid] = nxt
                    revealed = folded_names_by_id[sid][prev_k:nxt]
                else:
                    nxt = prev_k
                    revealed = ()
                truncated = nxt < n or card.has_et_al
                sub_buckets.setdefault((revealed, truncated), []).append(card)
            for sub in sub_buckets.values():
                if _needs_expansion(sub):
                    next_buckets.append(sub)
        active_buckets = next_buckets

    return shown
