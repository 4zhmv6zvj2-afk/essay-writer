"""Honorific, saint-prefix, and generational-suffix title-casing rules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

_DOTTED_HONORIFIC_CORES: Final[frozenset[str]] = frozenset(
    {"dr", "gen", "gov", "mr", "mrs", "ms", "prof", "rep", "rev", "sen", "st"}
)
_UNDOTTED_PERSONAL_HONORIFICS: Final[frozenset[str]] = frozenset({"sir"})
_GUARDED_TITLE_HONORIFICS: Final[frozenset[str]] = frozenset({"dame", "lady"})
_NON_HONORIFIC_TITLE_PRECEDERS: Final[frozenset[str]] = frozenset(
    "a an black each every first grand her his iron leading my old our painted that the this "
    "white young".split()
)
_GENERATIONAL_ROMAN: Final[frozenset[str]] = frozenset({"II", "III", "IV", "V"})
_NON_SURNAME_SUFFIXES: Final[tuple[str, ...]] = (
    "ing",
    "ed",
    "es",
    "tion",
    "sion",
    "ment",
    "ity",
    "ous",
    "ive",
    "ize",
    "ise",
    "ly",
)
_MAX_HONORIFIC_FOLLOW_TOKENS: Final[int] = 3


def _is_initial_period(core: str, trail: str) -> bool:
    return len(core) == 1 and "A" <= core <= "Z" and trail == "."


def _is_generational_suffix(core: str, trail: str) -> bool:
    if core in {"Jr", "Sr"}:
        return trail.startswith(".") and ".." not in trail and not any(ch in ";?!" for ch in trail)
    return core in _GENERATIONAL_ROMAN and not any(ch in ";?!" for ch in trail)


def _is_plausible_common_surname(core: str) -> bool:
    stem = core[:-2] if len(core) > 2 and core[-2:] in ("'s", "\u2019s") else core
    low = stem.casefold()
    return len(low) >= 3 and low.isalpha() and not low.endswith(_NON_SURNAME_SUFFIXES)


def _is_honorific_trigger(
    cur_core: str,
    cur_trail: str,
    next_core: str,
    *,
    prev_core: str,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> tuple[bool, bool]:
    if not cur_core or not cur_core[0].isupper():
        return False, False
    if not next_core or not next_core[0].isupper() or next_core.casefold() in title_case_minor:
        return False, False
    low = cur_core.casefold()
    if low in _DOTTED_HONORIFIC_CORES:
        valid = (
            cur_trail.startswith(".")
            and ".." not in cur_trail
            and not any(ch in ",;:?!" for ch in cur_trail)
        )
        return valid, low != "st"
    if cur_trail:
        return False, False
    if low in _UNDOTTED_PERSONAL_HONORIFICS:
        return True, True
    if low in _GUARDED_TITLE_HONORIFICS:
        return (
            prev_core.casefold() not in _NON_HONORIFIC_TITLE_PRECEDERS
            and not is_common_word(next_core),
            True,
        )
    return cur_core == "Justice" and not is_common_word(next_core), True


def _ends_personal_name_after(
    chunks: list[str],
    word_pos: list[int],
    scan: int,
    s_core: str,
    s_trail: str,
    split_affixes: Callable[[str], tuple[str, str, str]],
    title_case_minor: frozenset[str],
) -> bool:
    if s_trail or s_core.endswith(("'s", "\u2019s")) or scan + 1 >= len(word_pos):
        return True
    _ln, nxt_core, nxt_trail = split_affixes(chunks[word_pos[scan + 1]])
    if not nxt_core or not nxt_core[0].isupper() or nxt_core.casefold() in title_case_minor:
        return True
    return _is_generational_suffix(nxt_core, nxt_trail)


def _can_take_common_surname(
    chunks: list[str],
    word_pos: list[int],
    scan: int,
    s_core: str,
    s_trail: str,
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_personal: bool,
    title_case_minor: frozenset[str],
) -> bool:
    if not is_personal or not _is_plausible_common_surname(s_core):
        return False
    return _ends_personal_name_after(
        chunks, word_pos, scan, s_core, s_trail, split_affixes, title_case_minor
    )


def _scan_honorific_followers(
    chunks: list[str],
    word_pos: list[int],
    pos_i: int,
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_personal: bool,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> set[int]:
    protected: set[int] = set()
    taken_words = 0
    last_scan = pos_i
    for scan in range(pos_i + 1, len(word_pos)):
        s_idx = word_pos[scan]
        _ls, s_core, s_trail = split_affixes(chunks[s_idx])
        if not s_core or not s_core[0].isupper() or s_core.casefold() in title_case_minor:
            break
        if taken_words >= 1 and is_personal and _is_generational_suffix(s_core, s_trail):
            protected.add(s_idx)
            break
        is_initial = _is_initial_period(s_core, s_trail)
        if taken_words >= 1 and not is_initial and is_common_word(s_core):
            if not _can_take_common_surname(
                chunks,
                word_pos,
                scan,
                s_core,
                s_trail,
                split_affixes,
                is_personal=is_personal,
                title_case_minor=title_case_minor,
            ):
                break
        protected.add(s_idx)
        last_scan = scan
        if not is_initial:
            taken_words += 1
            if (
                s_trail
                or s_core.endswith(("'s", "\u2019s"))
                or taken_words >= _MAX_HONORIFIC_FOLLOW_TOKENS
            ):
                break
    if is_personal and taken_words >= 1 and last_scan + 1 < len(word_pos):
        nxt_idx = word_pos[last_scan + 1]
        _ln, nxt_core, nxt_trail = split_affixes(chunks[nxt_idx])
        if _is_generational_suffix(nxt_core, nxt_trail):
            protected.add(nxt_idx)
    return protected


def honorific_and_saint_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> set[int]:
    """Return chunk indices protected by personal honorifics or saint prefixes."""
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 1):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
        prev_core = split_affixes(chunks[word_pos[pos_i - 1]])[1] if pos_i > 0 else ""
        triggered, is_personal = _is_honorific_trigger(
            cur_core,
            cur_trail,
            next_core,
            prev_core=prev_core,
            is_common_word=is_common_word,
            title_case_minor=title_case_minor,
        )
        if not triggered:
            continue
        protected.add(cur_idx)
        protected |= _scan_honorific_followers(
            chunks,
            word_pos,
            pos_i,
            split_affixes,
            is_personal=is_personal,
            is_common_word=is_common_word,
            title_case_minor=title_case_minor,
        )
    return protected


def generational_suffix_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> set[int]:
    """Return chunk indices for personal names followed by ``Jr.`` or ``Sr.``."""
    protected: set[int] = set()
    for pos_i in range(1, len(word_pos)):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        if cur_core not in {"Jr", "Sr"} or not _is_generational_suffix(cur_core, cur_trail):
            continue
        prev_idx = word_pos[pos_i - 1]
        _lp, prev_core, prev_trail = split_affixes(chunks[prev_idx])
        if (
            (prev_trail and prev_trail != ",")
            or not prev_core
            or not prev_core[0].isupper()
            or prev_core.casefold() in title_case_minor
        ):
            continue
        protected.add(cur_idx)
        protected.add(prev_idx)
        taken = 1
        for back in range(pos_i - 2, -1, -1):
            b_idx = word_pos[back]
            _lb, b_core, b_trail = split_affixes(chunks[b_idx])
            is_init = _is_initial_period(b_core, b_trail)
            if (
                (b_trail and not is_init)
                or not b_core
                or not b_core[0].isupper()
                or b_core.casefold() in title_case_minor
            ):
                break
            if not is_init and is_common_word(b_core):
                break
            protected.add(b_idx)
            if not is_init:
                taken += 1
                if taken >= _MAX_HONORIFIC_FOLLOW_TOKENS:
                    break
    return protected
