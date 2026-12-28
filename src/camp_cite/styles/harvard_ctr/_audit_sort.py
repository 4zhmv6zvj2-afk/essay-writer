"""CTR 13th alphabetical reference-list sort key matching Lean bibliography ordering."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite.names import fold_sort_text
from camp_cite.styles._audit_common import parse_sort_author_slot
from camp_cite.styles.base import ParsedReferenceInfo
from camp_cite.styles.harvard_ctr._author_text import given_initials

__all__ = [
    "ctr_reference_sort_author_key",
    "ctr_reference_sort_key",
]

_CTR_SORT_LEADING_ARTICLE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:the|an?)\s++",
    re.IGNORECASE,
)


def _strip_ctr_sort_prefix(text: str) -> str:
    cleaned = text.strip().lstrip("'\"\u2018\u201c").strip()
    if not cleaned:
        return ""
    stripped = _CTR_SORT_LEADING_ARTICLE_RE.sub("", cleaned).strip()
    return stripped or cleaned


def ctr_reference_sort_author_key(author_slot: str) -> tuple[Any, ...]:
    """Compute a CTR 13th alphabetical author sort key matching Lean bibliography order."""
    cleaned_slot, contribs, has_et_al = parse_sort_author_slot(author_slot)
    if contribs:
        tuples: list[tuple[str, str, str]] = []
        for idx, c in enumerate(contribs):
            if c.is_organisation:
                tuples.append(
                    (fold_sort_text(_strip_ctr_sort_prefix(c.literal or c.family)), "", "")
                )
            else:
                fam = fold_sort_text(_strip_ctr_sort_prefix(c.family))
                inits = fold_sort_text(given_initials(c.given)) if idx == 0 else ""
                tuples.append((fam, "", inits))
        if has_et_al or len(tuples) >= 4:
            return (tuples[0], 1, (("et al", "", ""),))
        is_multi = 1 if len(tuples) > 1 else 0
        return (tuples[0], is_multi, tuple(tuples[1:]))
    return ((fold_sort_text(_strip_ctr_sort_prefix(cleaned_slot)), "", ""), 0, ())


def ctr_reference_sort_key(ref: ParsedReferenceInfo) -> tuple[Any, ...]:
    """CTR reference-list order: dated year (0, yr) < undated (1)."""
    if ref.date_status == "dated" and ref.date_year_int is not None:
        date_key: tuple[int, int, str] = (0, ref.date_year_int, ref.year_norm)
    else:
        date_key = (1, 0, ref.year_norm)
    return (
        ctr_reference_sort_author_key(ref.author_slot),
        date_key,
        fold_sort_text(ref.after_date),
    )
