"""Deterministic title-case and sentence-case helpers with acronym and provenance protection."""

from __future__ import annotations

import re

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
from camp_cite._title_casing_structure import MINOR_WORDS as _MINOR_WORDS
from camp_cite._title_casing_structure import NON_SENTENCE_ABBREV_CORES as _SENTENCE_ABBREV_CORES
from camp_cite._title_casing_structure import ROMAN_LEAD_UPPER as _ROMAN_LEAD_UPPER
from camp_cite._title_casing_structure import ROMAN_LEAD_WORDS as _ROMAN_LEAD_WORDS
from camp_cite._title_casing_structure import TITLE_CASE_MINOR as _TITLE_CASE_MINOR
from camp_cite._title_casing_structure import (
    binomial_species_indices,
    is_lowercase_non_content_token,
    protected_roman_phrase_word_indices,
    single_letter_range_word_indices,
)
from camp_cite._title_lexicon import MIXED_CASE_ACRONYMS as _MIXED_CASE_ACRONYMS
from camp_cite.model import FieldProvenance, TitleCasing

_WORD_CHUNK = re.compile(r"(\s+)")
_HYPHEN_SPLIT = re.compile(r"([-\u2010\u2011\u2013\u2014/])")
_MULTI_CHAR_ROMAN = frozenset(
    "II III IV VI VII VIII IX XI XII XIII XIV XV XVI XVII XVIII XIX XX".split()
)
_OPENING_QUOTES = frozenset({'"', "\u201c", "'", "\u2018"})
_RANGE_DASHES = frozenset({"-", "\u2010", "\u2011", "\u2013", "\u2014"})
_LEAD_PUNCT = "([{\"'‘“"
_TRAIL_PUNCT = ")]}\"'’”,.;:!?"


def _is_single_upper_letter(core: str) -> bool:
    return len(core) == 1 and core.isalpha() and core.isupper()


def _dash_letter_range_sub_indices(subparts: list[str], *, all_caps: bool = False) -> set[int]:
    """Identify hyphen/dash-split subpart indices of single-letter ranges like ``A-Z`` or ``A–Z``."""
    protected = _title_rules.letter_hyphen_sub_indices(subparts, _split_affixes, all_caps=all_caps)
    for si in range(len(subparts) - 2):
        if subparts[si + 1] not in _RANGE_DASHES:
            continue
        _l1, c1, _t1 = _split_affixes(subparts[si])
        _l2, c2, _t2 = _split_affixes(subparts[si + 2])
        if _is_single_upper_letter(c1) and _is_single_upper_letter(c2):
            protected.add(si)
            protected.add(si + 2)
    return protected


def _is_already_sentence_case(
    chunks: list[str],
    *,
    all_caps: bool,
    protected_indices: set[int],
    capitalize_after_colon: bool = True,
) -> bool:
    """True when ``chunks`` is already written in sentence case (has lowercase non-minor content words)."""
    if all_caps:
        return False
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    quoted_indices = _quoted_word_indices(chunks, word_pos, _split_affixes)
    lower_content = 0
    cap_next = True
    prev_core = ""
    prev_trail = ""
    for pos_i, idx in enumerate(word_pos):
        chunk = chunks[idx]
        _lead, word_core, trail = _split_affixes(chunk)
        next_core = (
            _split_affixes(chunks[word_pos[pos_i + 1]])[1] if pos_i + 1 < len(word_pos) else ""
        )
        if not cap_next and idx not in protected_indices and idx not in quoted_indices:
            subparts = _HYPHEN_SPLIT.split(chunk)
            dash_protected = _dash_letter_range_sub_indices(subparts)
            first_sub = subparts[0] if subparts else chunk
            if 0 not in dash_protected:
                _sl, sub_core, sub_trail = _split_affixes(first_sub)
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
                    and not _is_protected_segment(
                        sub_core, prev_core=prev_core, all_caps_input=False
                    )
                ):
                    lower_content += 1
        if word_core:
            prev_core = word_core
            prev_trail = trail
        cap_next = _ends_sentence_clause(
            chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
        )
    return lower_content >= 1


def _split_affixes(token: str) -> tuple[str, str, str]:
    start = 0
    end = len(token)
    while start < end and token[start] in _LEAD_PUNCT:
        start += 1
    while end > start and token[end - 1] in _TRAIL_PUNCT:
        end -= 1
    return token[:start], token[start:end], token[end:]


def _is_protected_segment(
    core: str,
    *,
    prev_core: str = "",
    all_caps_input: bool = False,
) -> bool:
    if not core:
        return False
    if any(ch.isdigit() for ch in core):
        return True
    if any(ch.isupper() for ch in core[1:]) and any(ch.islower() for ch in core):
        return True
    if core == "I":
        return True
    if core in _MULTI_CHAR_ROMAN:
        return True
    if _ROMAN_LEAD_UPPER.fullmatch(core) is not None and prev_core.casefold() in _ROMAN_LEAD_WORDS:
        return True
    if _is_dotted_initialism(core, all_caps_input=all_caps_input):
        return True
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        if not all_caps_input or core in _KNOWN_ACRONYMS:
            return True
        if len(letters) >= 3 and not _has_vowel(letters):
            return True
    return False


def _capitalize_segment(core: str) -> str:
    if not core:
        return core
    return core[0].upper() + core[1:].lower()


def _is_all_caps_title(title: str) -> bool:
    words = [w for w in re.findall(r"[^\W\d_]+", title) if len(w) >= 2]
    return len(words) >= 3 and all(w.isupper() for w in words)


def _should_skip_recasing(
    provenance: FieldProvenance | str | None,
    title_casing: TitleCasing | None,
    target: TitleCasing,
) -> bool:
    return (
        provenance == FieldProvenance.PARSED_REFERENCE
        or provenance == "parsed_reference"
        or (title_casing is not None and title_casing == target)
    )


def _transform_segment_sentence(
    seg: str,
    *,
    capitalize: bool,
    prev_core: str,
    all_caps_input: bool,
    preserve_internal_caps: bool = False,
) -> str:
    lead, core, trail = _split_affixes(seg)
    if not core:
        return seg
    if all_caps_input and core in _MIXED_CASE_ACRONYMS:
        return f"{lead}{_MIXED_CASE_ACRONYMS[core]}{trail}"
    if _title_rules.is_protected_token(
        core, prev_core=prev_core, all_caps_input=all_caps_input
    ) or _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps_input):
        return f"{lead}{core}{trail}"
    if capitalize:
        if preserve_internal_caps:
            updated = core if core[0].isupper() else (core[0].upper() + core[1:])
            return f"{lead}{updated}{trail}"
        return f"{lead}{_capitalize_segment(core)}{trail}"
    if preserve_internal_caps:
        return f"{lead}{core}{trail}"
    return f"{lead}{core.lower()}{trail}"


def _transform_segment_title(
    seg: str,
    *,
    force_cap: bool,
    prev_core: str,
    all_caps_input: bool,
    minor_words: frozenset[str],
) -> str:
    lead, core, trail = _split_affixes(seg)
    if not core:
        return seg
    if _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps_input):
        return f"{lead}{core}{trail}"
    lowered = core.lower()
    if force_cap or lowered not in minor_words:
        return f"{lead}{_capitalize_segment(core)}{trail}"
    return f"{lead}{lowered}{trail}"


def _ends_sentence_clause(
    chunk: str,
    word_core: str,
    trail: str,
    *,
    capitalize_after_colon: bool = True,
) -> bool:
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


def _render_sentence_chunk(
    chunk: str,
    *,
    cap_next: bool,
    after_colon: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    capitalize_after_colon: bool,
) -> str:
    subparts = _HYPHEN_SPLIT.split(chunk)
    dash_protected = _dash_letter_range_sub_indices(subparts, all_caps=all_caps)
    rebuilt: list[str] = []
    seg_cap = cap_next
    local_prev = prev_core
    for si, sub in enumerate(subparts):
        if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
            rebuilt.append(sub)
            if sub == "\u2014":
                seg_cap = True
            continue
        lead_s, core_now, _t = _split_affixes(sub)
        if si in dash_protected:
            rebuilt.append(sub)
        else:
            if (
                si == 0
                and not already_sentence
                and not (after_colon and not capitalize_after_colon)
                and any(ch in _OPENING_QUOTES for ch in lead_s)
                and (all_caps or (bool(core_now) and core_now[0].isupper()))
            ):
                seg_cap = True
            preserve_caps = already_sentence and not (
                si == 0
                and after_colon
                and not capitalize_after_colon
                and _title_rules.is_common_english_academic_word(core_now)
            )
            rebuilt.append(
                _transform_segment_sentence(
                    sub,
                    capitalize=seg_cap,
                    prev_core=local_prev,
                    all_caps_input=all_caps,
                    preserve_internal_caps=preserve_caps,
                )
            )
        if core_now:
            local_prev = core_now
            seg_cap = False
    return "".join(rebuilt)


def to_sentence_case(
    title: str,
    *,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing | None = None,
    capitalize_after_colon: bool = True,
) -> str:
    """Convert a title to sentence case while protecting acronyms, mixed-case tokens, and Roman numerals.

    Preserves ``title`` unchanged when ``provenance`` is ``parsed_reference`` or
    ``title_casing`` is already ``"sentence"``.
    """
    if not title or _should_skip_recasing(provenance, title_casing, "sentence"):
        return title
    all_caps = _is_all_caps_title(title)
    chunks = _WORD_CHUNK.split(title)
    range_protected = single_letter_range_word_indices(chunks, _split_affixes)
    genus_indices, epithet_indices = binomial_species_indices(chunks, _split_affixes)
    roman_phrase_indices = protected_roman_phrase_word_indices(chunks, _split_affixes)
    title_case_overrides = genus_indices | (roman_phrase_indices if all_caps else set())
    phrase_protected = (
        range_protected | _title_rules.phrase_indices(chunks, _split_affixes, all_caps=True)
        if all_caps
        else (
            roman_phrase_indices
            | _title_rules.phrase_indices(chunks, _split_affixes)
            | range_protected
        )
    )
    already_sentence = _is_already_sentence_case(
        chunks,
        all_caps=all_caps,
        protected_indices=phrase_protected | genus_indices | epithet_indices,
        capitalize_after_colon=capitalize_after_colon,
    )
    out: list[str] = []
    cap_next = True
    after_colon = False
    seen_prose = False
    prev_core = ""

    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        lead, word_core, trail = _split_affixes(chunk)
        if idx in title_case_overrides:
            out.append(f"{lead}{_capitalize_segment(word_core)}{trail}")
        elif idx in epithet_indices:
            out.append(f"{lead}{word_core.lower()}{trail}")
        elif idx in phrase_protected:
            out.append(chunk)
        else:
            out.append(
                _render_sentence_chunk(
                    chunk,
                    cap_next=cap_next,
                    after_colon=after_colon and seen_prose,
                    prev_core=prev_core,
                    all_caps=all_caps,
                    already_sentence=already_sentence,
                    capitalize_after_colon=capitalize_after_colon,
                )
            )
        if word_core:
            prev_core = word_core
            if any(ch.islower() for ch in word_core):
                seen_prose = True
        cap_next = _ends_sentence_clause(
            chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
        )
        after_colon = bool(trail) and ":" in trail
    return "".join(out)


def to_title_case(
    title: str,
    *,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing | None = None,
    minor_words: frozenset[str] = _MINOR_WORDS,
) -> str:
    """Convert a title to title case while protecting acronyms, mixed-case tokens, and Roman numerals.

    Preserves ``title`` unchanged when ``provenance`` is ``parsed_reference`` or
    ``title_casing`` is already ``"title"``.
    """
    if not title or _should_skip_recasing(provenance, title_casing, "title"):
        return title
    all_caps = _is_all_caps_title(title)
    chunks = _WORD_CHUNK.split(title)
    range_protected = single_letter_range_word_indices(chunks, _split_affixes)
    word_indices = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    if not word_indices:
        return title
    first_idx = word_indices[0]
    last_idx = word_indices[-1]

    out: list[str] = []
    cap_next = True
    prev_core = ""

    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        if idx in range_protected:
            out.append(chunk)
            _l, word_core, trail = _split_affixes(chunk)
            if word_core:
                prev_core = word_core
            cap_next = (bool(trail) and any(ch in ":?!" for ch in trail)) or chunk.endswith(
                "\u2014"
            )
            continue
        subparts = _HYPHEN_SPLIT.split(chunk)
        dash_protected = _dash_letter_range_sub_indices(subparts)
        sub_word_indices = [
            si for si, s in enumerate(subparts) if s and _HYPHEN_SPLIT.fullmatch(s) is None
        ]
        first_sub_idx = sub_word_indices[0] if sub_word_indices else -1
        last_sub_idx = sub_word_indices[-1] if sub_word_indices else -1
        rebuilt: list[str] = []
        local_prev = prev_core
        for si, sub in enumerate(subparts):
            if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
                rebuilt.append(sub)
                continue
            if si in dash_protected:
                rebuilt.append(sub)
                _l, core_now, _t = _split_affixes(sub)
                if core_now:
                    local_prev = core_now
                continue
            force_cap = (
                (idx == first_idx and si == first_sub_idx)
                or (idx == last_idx and si == last_sub_idx)
                or (cap_next and si == first_sub_idx)
            )
            transformed = _transform_segment_title(
                sub,
                force_cap=force_cap,
                prev_core=local_prev,
                all_caps_input=all_caps,
                minor_words=minor_words,
            )
            rebuilt.append(transformed)
            _l, core_now, _t = _split_affixes(sub)
            if core_now:
                local_prev = core_now
        rendered = "".join(rebuilt)
        out.append(rendered)
        _l, word_core, trail = _split_affixes(chunk)
        if word_core:
            prev_core = word_core
        cap_next = (bool(trail) and any(ch in ":?!" for ch in trail)) or chunk.endswith("\u2014")
    return "".join(out)


def format_title(
    title: str,
    *,
    target_casing: TitleCasing = "raw",
    current_casing: TitleCasing = "raw",
    provenance: FieldProvenance | str | None = None,
    capitalize_after_colon: bool = True,
) -> str:
    """Apply requested title casing only when safe (never re-cases ``parsed_reference``)."""
    if not title or target_casing == "raw":
        return title
    if provenance == FieldProvenance.PARSED_REFERENCE or provenance == "parsed_reference":
        return title
    if current_casing == target_casing:
        return title
    if target_casing == "sentence":
        return to_sentence_case(
            title,
            provenance=provenance,
            title_casing=current_casing,
            capitalize_after_colon=capitalize_after_colon,
        )
    return to_title_case(title, provenance=provenance, title_casing=current_casing)
