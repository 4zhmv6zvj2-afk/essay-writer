"""Shared title-casing analysis, affix/hyphen chunking, and protection seam for ``camp_cite``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import camp_cite._title_casing_rules as _title_rules
from camp_cite._title_casing_patterns import (
    has_vowel as _has_vowel,
)
from camp_cite._title_casing_patterns import (
    is_dotted_initialism as _is_dotted_initialism,
)
from camp_cite._title_casing_patterns import (
    quoted_word_indices as _quoted_word_indices,
)
from camp_cite._title_casing_structure import KNOWN_ACRONYMS as _KNOWN_ACRONYMS
from camp_cite._title_casing_structure import NON_SENTENCE_ABBREV_CORES as _SENTENCE_ABBREV_CORES
from camp_cite._title_casing_structure import ROMAN_LEAD_UPPER as _ROMAN_LEAD_UPPER
from camp_cite._title_casing_structure import ROMAN_LEAD_WORDS as _ROMAN_LEAD_WORDS
from camp_cite._title_casing_structure import ROMAN_UPPER as _ROMAN_UPPER
from camp_cite._title_casing_structure import TITLE_CASE_MINOR as _TITLE_CASE_MINOR
from camp_cite._title_casing_structure import (
    is_lowercase_non_content_token,
    resolve_sentence_word_overrides,
)
from camp_cite._title_lexicon import MIXED_CASE_ACRONYMS as _MIXED_CASE_ACRONYMS
from camp_cite.model import FieldProvenance, TitleCasing

WORD_CHUNK_RE: Final[re.Pattern[str]] = re.compile(r"(\s+)")
HYPHEN_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"([-\u2010\u2011\u2013\u2014/])")

_MULTI_CHAR_ROMAN: Final[frozenset[str]] = frozenset(
    "II III IV VI VII VIII IX XI XII XIII XIV XV XVI XVII XVIII XIX XX".split()
)
_OPENING_QUOTES: Final[frozenset[str]] = frozenset({'"', "\u201c", "'", "\u2018"})
_RANGE_DASHES: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011", "\u2013", "\u2014"})
_LEAD_PUNCT: Final[str] = "([{\"'‘“"
_TRAIL_PUNCT: Final[str] = ")]}\"'’”,.;:!?"


@dataclass(frozen=True)
class SentenceTitleAnalysis:
    """Precomputed sentence-case chunking, protection sets, and overrides for a title or segment."""

    chunks: tuple[str, ...]
    all_caps: bool
    phrase_protected: frozenset[int]
    sentence_guard_protected: frozenset[int]
    word_overrides: Mapping[int, tuple[str, str]]
    already_sentence: bool


def join_title_subtitle(title: str, subtitle: str = "") -> str:
    """Join ``title`` and optional ``subtitle`` using ``: `` unless ``title`` ends with ``:?!``."""
    clean_title = title.strip()
    clean_sub = subtitle.strip()
    if clean_title and clean_sub:
        sep = " " if clean_title[-1] in ":?!" else ": "
        return f"{clean_title}{sep}{clean_sub}"
    return clean_title or clean_sub


def should_skip_recasing(
    provenance: FieldProvenance | str | None,
    title_casing: TitleCasing | None,
    target: TitleCasing,
) -> bool:
    """Return True when title recasing must be skipped due to provenance or explicit casing."""
    return (
        provenance == FieldProvenance.PARSED_REFERENCE
        or provenance == "parsed_reference"
        or (title_casing is not None and title_casing == target)
    )


def split_affixes(token: str) -> tuple[str, str, str]:
    """Split leading and trailing punctuation affixes from ``token``."""
    start = 0
    end = len(token)
    while start < end and token[start] in _LEAD_PUNCT:
        start += 1
    while end > start and token[end - 1] in _TRAIL_PUNCT:
        end -= 1
    return token[:start], token[start:end], token[end:]


def capitalize_segment(core: str) -> str:
    """Capitalize the first character of ``core`` and lowercase the remainder."""
    if not core:
        return core
    return core[0].upper() + core[1:].lower()


def is_all_caps_title(title: str) -> bool:
    """Return True when ``title`` has at least three alphabetic multi-letter words, all uppercase."""
    words = [w for w in re.findall(r"[^\W\d_]+", title) if len(w) >= 2]
    return len(words) >= 3 and all(w.isupper() for w in words)


def _is_roman_segment(core: str, *, prev_core: str = "") -> bool:
    if core == "I" or core in _MULTI_CHAR_ROMAN:
        return True
    return (
        _ROMAN_LEAD_UPPER.fullmatch(core) is not None and prev_core.casefold() in _ROMAN_LEAD_WORDS
    )


def _is_uppercase_acronym(core: str, *, all_caps_input: bool = False) -> bool:
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) < 2 or not all(ch.isupper() for ch in letters):
        return False
    if not all_caps_input or core in _KNOWN_ACRONYMS:
        return True
    return len(letters) >= 3 and not _has_vowel(letters)


def is_pure_acronym(core: str, *, all_caps_input: bool = False) -> bool:
    """Return True for dotted initialisms or non-Roman uppercase acronyms."""
    if _is_dotted_initialism(core, all_caps_input=all_caps_input):
        return True
    if not _is_uppercase_acronym(core, all_caps_input=all_caps_input):
        return False
    return core in _KNOWN_ACRONYMS or _ROMAN_UPPER.fullmatch(core) is None


def is_protected_segment(core: str, *, prev_core: str = "", all_caps_input: bool = False) -> bool:
    """Return True when ``core`` must keep its casing (digits, mixed case, Roman, acronym)."""
    if not core:
        return False
    if any(ch.isdigit() for ch in core) or (
        any(ch.isupper() for ch in core[1:]) and any(ch.islower() for ch in core)
    ):
        return True
    if _is_roman_segment(core, prev_core=prev_core):
        return True
    if _is_dotted_initialism(core, all_caps_input=all_caps_input):
        return True
    return _is_uppercase_acronym(core, all_caps_input=all_caps_input)


def is_protected_word_token(
    core: str, *, prev_core: str = "", all_caps_input: bool = False
) -> bool:
    """Return True when ``core`` is a protected proper noun, eponym, or scientific designator."""
    return _title_rules.is_protected_token(core, prev_core=prev_core, all_caps_input=all_caps_input)


def dash_letter_range_sub_indices(subparts: list[str], *, all_caps: bool = False) -> set[int]:
    """Identify hyphen/dash-split subpart indices of letter ranges (``A-Z``) and prefixes."""
    protected = _title_rules.letter_hyphen_sub_indices(subparts, split_affixes, all_caps=all_caps)
    for si in range(len(subparts) - 2):
        if subparts[si + 1] not in _RANGE_DASHES:
            continue
        _l1, c1, _t1 = split_affixes(subparts[si])
        _l2, c2, _t2 = split_affixes(subparts[si + 2])
        if (
            len(c1) == 1
            and c1.isalpha()
            and c1.isupper()
            and len(c2) == 1
            and c2.isalpha()
            and c2.isupper()
        ):
            protected.add(si)
            protected.add(si + 2)
    return protected


def ends_sentence_clause(
    chunk: str, word_core: str, trail: str, *, capitalize_after_colon: bool = True
) -> bool:
    """Return True when ``chunk`` closes a sentence or subtitle clause."""
    if chunk.endswith("\u2014"):
        return True
    if not trail:
        return False
    clause_marks = ":?!" if capitalize_after_colon else "?!"
    if any(ch in clause_marks for ch in trail):
        return True
    if "." in trail and ".." not in trail:
        if word_core.isdigit():
            return True
        if (
            len(word_core) >= 2
            and "." not in word_core
            and word_core.casefold() not in _SENTENCE_ABBREV_CORES
        ):
            return True
    return False


def should_preserve_sentence_cap(
    core: str, *, already_sentence: bool, lower_common_after_colon: bool
) -> bool:
    """Return True when selective internal capitalization should be preserved on ``core``."""
    return already_sentence and not (
        lower_common_after_colon and _title_rules.is_common_english_academic_word(core)
    )


def _is_already_sentence_case(
    chunks: list[str],
    *,
    all_caps: bool,
    protected_indices: set[int],
    capitalize_after_colon: bool = True,
) -> bool:
    if all_caps:
        return False
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    quoted_indices = _quoted_word_indices(chunks, word_pos, split_affixes)
    lower_content = 0
    cap_next = True
    prev_core = ""
    prev_trail = ""
    for pos_i, idx in enumerate(word_pos):
        chunk = chunks[idx]
        _lead, word_core, trail = split_affixes(chunk)
        next_core = (
            split_affixes(chunks[word_pos[pos_i + 1]])[1] if pos_i + 1 < len(word_pos) else ""
        )
        if not cap_next and idx not in protected_indices and idx not in quoted_indices:
            subparts = HYPHEN_SPLIT_RE.split(chunk)
            first_sub = subparts[0] if subparts else chunk
            if 0 not in dash_letter_range_sub_indices(subparts):
                _sl, sub_core, sub_trail = split_affixes(first_sub)
                if (
                    len(sub_core) >= 2
                    and sub_core[0].islower()
                    and sub_core.casefold() not in _TITLE_CASE_MINOR
                    and not is_lowercase_non_content_token(
                        sub_core,
                        sub_trail or trail,
                        prev_core=prev_core,
                        prev_trail=prev_trail,
                        next_core=next_core,
                    )
                    and not is_protected_segment(
                        sub_core, prev_core=prev_core, all_caps_input=False
                    )
                ):
                    lower_content += 1
        if word_core:
            prev_core = word_core
            prev_trail = trail
        cap_next = ends_sentence_clause(
            chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
        )
    return lower_content >= 1


def analyze_sentence_title(
    text: str,
    *,
    all_caps: bool | None = None,
    capitalize_after_colon: bool = True,
    compute_already_sentence: bool = True,
) -> SentenceTitleAnalysis:
    """Analyze ``text`` once for sentence-case rendering or Lean title tokenization."""
    resolved_all_caps = is_all_caps_title(text) if all_caps is None else all_caps
    chunks = WORD_CHUNK_RE.split(text)
    phrase_protected, guard_protected, word_overrides = resolve_sentence_word_overrides(
        chunks,
        split_affixes,
        all_caps=resolved_all_caps,
        rule_phrase_protected=_title_rules.phrase_indices(
            chunks, split_affixes, all_caps=resolved_all_caps
        ),
    )
    already_sentence = (
        _is_already_sentence_case(
            chunks,
            all_caps=resolved_all_caps,
            protected_indices=guard_protected,
            capitalize_after_colon=capitalize_after_colon,
        )
        if compute_already_sentence
        else False
    )
    return SentenceTitleAnalysis(
        chunks=tuple(chunks),
        all_caps=resolved_all_caps,
        phrase_protected=frozenset(phrase_protected),
        sentence_guard_protected=frozenset(guard_protected),
        word_overrides=word_overrides,
        already_sentence=already_sentence,
    )


def _transform_sentence_subpart(
    seg: str,
    lead: str,
    core: str,
    trail: str,
    *,
    capitalize: bool,
    all_caps_input: bool,
    preserve_internal_caps: bool,
    is_protected: bool,
) -> str:
    if not core:
        return seg
    if all_caps_input and core in _MIXED_CASE_ACRONYMS:
        return f"{lead}{_MIXED_CASE_ACRONYMS[core]}{trail}"
    if is_protected:
        return f"{lead}{core}{trail}"
    if capitalize:
        if preserve_internal_caps:
            updated = core if core[0].isupper() else (core[0].upper() + core[1:])
            return f"{lead}{updated}{trail}"
        return f"{lead}{capitalize_segment(core)}{trail}"
    return f"{lead}{core}{trail}" if preserve_internal_caps else f"{lead}{core.lower()}{trail}"


def _opens_capitalized_quote(
    lead: str, core: str, *, all_caps: bool, already_sentence: bool, lower_common_after_colon: bool
) -> bool:
    return (
        not already_sentence
        and not lower_common_after_colon
        and any(ch in _OPENING_QUOTES for ch in lead)
        and (all_caps or (bool(core) and core[0].isupper()))
    )


def render_sentence_chunk(
    chunk: str,
    *,
    capitalize_first: bool,
    lower_common_after_colon: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    capitalize_opening_quote: bool = False,
) -> tuple[str, bool]:
    """Render a word or hyphenated chunk in sentence case, returning ``(text, has_protected)``."""
    subparts = HYPHEN_SPLIT_RE.split(chunk)
    dash_protected = dash_letter_range_sub_indices(subparts, all_caps=all_caps)
    rebuilt: list[str] = []
    seg_cap = capitalize_first
    local_prev = prev_core
    has_protected = False
    for si, sub in enumerate(subparts):
        if not sub or HYPHEN_SPLIT_RE.fullmatch(sub) is not None:
            rebuilt.append(sub)
            if sub == "\u2014":
                seg_cap = True
            continue
        lead_s, core_now, trail_s = split_affixes(sub)
        if si in dash_protected:
            rebuilt.append(sub)
            has_protected = True
        else:
            if (
                si == 0
                and capitalize_opening_quote
                and _opens_capitalized_quote(
                    lead_s,
                    core_now,
                    all_caps=all_caps,
                    already_sentence=already_sentence,
                    lower_common_after_colon=lower_common_after_colon,
                )
            ):
                seg_cap = True
            sub_prot = is_protected_word_token(
                core_now, prev_core=local_prev, all_caps_input=all_caps
            ) or is_protected_segment(core_now, prev_core=local_prev, all_caps_input=all_caps)
            has_protected = has_protected or sub_prot
            rebuilt.append(
                _transform_sentence_subpart(
                    sub,
                    lead_s,
                    core_now,
                    trail_s,
                    capitalize=seg_cap,
                    all_caps_input=all_caps,
                    preserve_internal_caps=should_preserve_sentence_cap(
                        core_now,
                        already_sentence=already_sentence,
                        lower_common_after_colon=(si == 0 and lower_common_after_colon),
                    ),
                    is_protected=sub_prot,
                )
            )
        if core_now:
            local_prev = core_now
            seg_cap = False
    return "".join(rebuilt), has_protected
