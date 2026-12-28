"""Shared stdlib helpers for strict reference/in-text audit rules."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any, Final

from camp_cite.model import CheckIssue, TextRun
from camp_cite.names import fold_sort_text, is_surname_particle

_KNOWN_ABBREV_WORDS: Final[frozenset[str]] = frozenset(
    {
        "cf",
        "ch",
        "co",
        "corp",
        "dr",
        "ed",
        "eds",
        "etc",
        "fig",
        "gen",
        "hon",
        "inc",
        "jr",
        "ltd",
        "mr",
        "mrs",
        "ms",
        "no",
        "prof",
        "rev",
        "sr",
        "st",
        "vol",
        "vs",
    }
)
_DOTTED_ABBREV_END_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|et\s++al\.)$",
    re.IGNORECASE,
)
BOOK_PUBLISHER_CUES: Final[tuple[str, ...]] = (
    "university press",
    "publishers",
    "publishing",
    "routledge",
    "penguin",
    "springer",
    "wiley",
    "elsevier",
    "pearson",
    "macmillan",
    "bloomsbury",
    "palgrave",
    "mcgraw-hill",
    "sage",
)
_PUBLISHER_HEAD_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:&|\b(?:academic|books|group|imprint|media|press|publishers?|publishing|university)\b)",
    re.IGNORECASE,
)
_ET_AL_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_AL_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\b", re.IGNORECASE)
_LOCAL_ABBREV_WINDOW: Final[int] = 24


def split_after_title_sentence(after_date: str) -> str:
    """Return text strictly after the first real title-ending period, skipping dotted abbreviations."""
    n = len(after_date)
    idx = 0
    while idx < n:
        pos = after_date.find(".", idx)
        if pos == -1:
            return ""
        nxt = after_date[pos + 1] if pos + 1 < n else ""
        if nxt and not nxt.isspace():
            idx = pos + 1
            continue
        win_start = max(0, pos + 1 - _LOCAL_ABBREV_WINDOW)
        if _DOTTED_ABBREV_END_RE.search(after_date[win_start : pos + 1]) is not None:
            idx = pos + 1
            continue
        word_start = pos - 1
        while word_start >= 0 and after_date[word_start].isalpha():
            word_start -= 1
        token = after_date[word_start + 1 : pos]
        if token and (
            (len(token) == 1 and token.isupper()) or token.casefold() in _KNOWN_ABBREV_WORDS
        ):
            idx = pos + 1
            continue
        return after_date[pos + 1 :].lstrip()
    return ""


def is_colon_branded_publisher_imprint(prefix: str, suffix: str) -> bool:
    """True when ``prefix: suffix`` names a publisher imprint/parent rather than ``City: Publisher``."""
    del suffix
    head = prefix.strip()
    if _PUBLISHER_HEAD_CUE_RE.search(head) is not None:
        return True
    head_cf = head.casefold()
    return head_cf in BOOK_PUBLISHER_CUES


def build_in_text_check_context(
    parsed_refs: Sequence[Any],
    parse_author_slot: Callable[[str], tuple[tuple[Any, ...], bool, bool, tuple[str, ...]]],
    base_year_fn: Callable[[str], str],
    is_legal_ref_fn: Callable[[str], bool],
) -> tuple[
    frozenset[tuple[str, str]],
    frozenset[str],
    frozenset[str],
    dict[tuple[str, str], int],
    frozenset[str],
]:
    """Aggregate collision keys, org keys, film keys, max author counts, and yearless legal keys."""
    lead_year_counts: dict[tuple[str, str], int] = {}
    ref_author_counts: dict[tuple[str, str], int] = {}
    org_ref_keys: set[str] = set()
    film_keys: set[str] = set()
    yearless_legal_keys: set[str] = set()
    for ref in parsed_refs:
        if ref.lead_key and ref.year_norm:
            ly_key = (ref.lead_key, base_year_fn(ref.year_norm))
            lead_year_counts[ly_key] = lead_year_counts.get(ly_key, 0) + 1
            if not ref.is_corporate_author and ref.author_slot:
                contribs, _is_ed, has_et_al, _w = parse_author_slot(ref.author_slot)
                if contribs and not has_et_al:
                    key = (ref.lead_key, ref.year_norm)
                    if len(contribs) > ref_author_counts.get(key, 0):
                        ref_author_counts[key] = len(contribs)
        if ref.is_corporate_author:
            if ref.lead_key:
                org_ref_keys.add(ref.lead_key)
            if ref.org_acronym:
                org_ref_keys.add(ref.org_acronym)
        if ref.lead_key and ref.is_title_led_film:
            film_keys.add(ref.lead_key)
        if ref.lead_key and not ref.year_norm and is_legal_ref_fn(ref.raw):
            yearless_legal_keys.add(ref.lead_key)
    return (
        frozenset(k for k, cnt in lead_year_counts.items() if cnt >= 2),
        frozenset(org_ref_keys),
        frozenset(film_keys),
        ref_author_counts,
        frozenset(yearless_legal_keys),
    )


def runs_have_title_italics(runs: Sequence[TextRun]) -> bool:
    """True when ``runs`` contain non-whitespace italic text outside any ``et al.`` span."""
    if not runs:
        return False
    full_text = "".join(r.text for r in runs)
    if not full_text:
        return False
    etal_mask = [False] * len(full_text)
    for m in _ET_AL_SPAN_RE.finditer(full_text):
        for pos in range(m.start(), m.end()):
            etal_mask[pos] = True
    offset = 0
    for run in runs:
        run_len = len(run.text)
        if run.italic:
            for i, ch in enumerate(run.text):
                if not ch.isspace() and not etal_mask[offset + i]:
                    return True
        offset += run_len
    return False


def etal_italic_state_in_runs(
    runs: Sequence[TextRun],
    span_start: int,
    span_end: int,
) -> bool | None:
    """Return ``True`` if ``et al.`` letters in ``[span_start, span_end)`` are italic, ``False`` if roman, else ``None``."""
    if not runs or span_end <= span_start:
        return None
    full_text = "".join(r.text for r in runs)
    if span_end > len(full_text):
        return None
    m = _AL_WORD_RE.search(full_text, span_start, span_end)
    if m is None:
        return None
    char_italic: list[bool] = []
    for run in runs:
        char_italic.extend([run.italic] * len(run.text))
    letter_flags = [
        char_italic[pos] for pos in range(m.start(), m.end()) if full_text[pos].isalpha()
    ]
    if not letter_flags:
        return None
    if all(letter_flags):
        return True
    if not any(letter_flags):
        return False
    return None


def _ctr_literal_particle_sort_key(
    ref: Any, primary_key: tuple[Any, ...]
) -> tuple[Any, ...] | None:
    if ref.is_corporate_author or not ref.author_slot or not primary_key:
        return None
    author_tuple = primary_key[0]
    if not isinstance(author_tuple, tuple) or len(author_tuple) < 3:
        return None
    lead_tuple = author_tuple[0]
    if not isinstance(lead_tuple, tuple) or len(lead_tuple) != 3 or not lead_tuple[1]:
        return None
    first_chunk = ref.author_slot.split(",", 1)[0].strip()
    words = first_chunk.split()
    if len(words) < 2 or not is_surname_particle(words[0]):
        return None
    literal_lead = (fold_sort_text(first_chunk), "", lead_tuple[2])
    return ((literal_lead, author_tuple[1], author_tuple[2]), *primary_key[1:])


def check_reference_list_order(
    parsed_refs: Sequence[Any],
    plugin: Any,
) -> list[CheckIssue]:
    """Check monotonic alphabetical order across parsed references, accepting CTR 13th literal particles."""
    issues: list[CheckIssue] = []
    allow_literal_particle = plugin.metadata.style_id == "harvard_ctr"
    prev_ref: Any | None = None
    prev_keys: list[tuple[Any, ...]] = []
    for ref in parsed_refs:
        primary_key = plugin.reference_sort_key(ref)
        cur_keys: list[tuple[Any, ...]] = [primary_key]
        if allow_literal_particle:
            alt_key = _ctr_literal_particle_sort_key(ref, primary_key)
            if alt_key is not None and alt_key != primary_key:
                cur_keys.append(alt_key)
        if prev_keys and prev_ref is not None:
            reachable = [ck for ck in cur_keys if any(pk <= ck for pk in prev_keys)]
            if not reachable:
                issues.append(
                    CheckIssue(
                        code="ref-alphabetical-order",
                        severity="error",
                        message=(
                            f"{ref.location} ('{ref.author_slot[:40]}') is out of alphabetical order "
                            f"after '{prev_ref.author_slot[:40]}'."
                        ),
                        location=ref.location,
                        suggestion=(
                            f"Sort the References list alphabetically per "
                            f"{plugin.metadata.display_name} rules."
                        ),
                    )
                )
                prev_keys = cur_keys
            else:
                prev_keys = reachable
        else:
            prev_keys = cur_keys
        prev_ref = ref
    return issues
