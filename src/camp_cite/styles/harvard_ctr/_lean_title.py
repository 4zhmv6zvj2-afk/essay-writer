"""CTR 13th title tokenization for the Lean wire adapter."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._title_casing_rules import is_protected_token, phrase_indices
from camp_cite._title_casing_structure import ROMAN_UPPER as _ROMAN_UPPER
from camp_cite.casing import (
    _HYPHEN_SPLIT,
    _KNOWN_ACRONYMS,
    _WORD_CHUNK,
    _dash_letter_range_sub_indices,
    _ends_sentence_clause,
    _is_all_caps_title,
    _is_already_sentence_case,
    _is_protected_segment,
    _protected_phrase_word_indices,
    _single_letter_range_word_indices,
    _split_affixes,
    _transform_segment_sentence,
)
from camp_cite.model import TitleCasing
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text

__all__ = ["tokenize_title_for_lean"]

_QUOTED_SPAN_RE: Final[re.Pattern[str]] = re.compile(
    r'(?P<dq>"[^"\n]{1,300}"|\u201c[^\u201d\n]{1,300}\u201d)'
    r"|(?<![A-Za-z0-9])(?P<sq>'[^'\n]{1,300}'|\u2018[^\u2019\n]{1,300}\u2019)(?![A-Za-z0-9])"
)
_LEAD_PUNCT_CHARS: Final[frozenset[str]] = frozenset({"(", "["})
_TRAIL_PUNCT_CHARS: Final[frozenset[str]] = frozenset({":", ",", ";", ".", "?", "!", ")", "]"})
_HYPHEN_CHARS: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011", "\u2013", "\u2014", "/"})
_LEGAL_LOWER_CONNECTORS: Final[frozenset[str]] = frozenset(
    {"v", "v.", "vs", "vs.", "of", "for", "the", "and", "in", "on", "to", "by", "at", "or", "as"}
)


def _peel_word_punct(word: str) -> tuple[list[str], str, list[str]]:
    lead: list[str] = []
    trail: list[str] = []
    core = word
    while core and core[0] in _LEAD_PUNCT_CHARS:
        lead.append(core[0])
        core = core[1:]
    while core and core[-1] in _TRAIL_PUNCT_CHARS:
        trail.append(core[-1])
        core = core[:-1]
    trail.reverse()
    return lead, core, trail


def _is_pure_acronym(core: str, *, all_caps: bool) -> bool:
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) < 2 or not all(ch.isupper() for ch in letters):
        return False
    if core in _KNOWN_ACRONYMS:
        return True
    if _ROMAN_UPPER.fullmatch(core) is not None:
        return False
    if not all_caps:
        return True
    return len(letters) >= 3 and not any(ch in "AEIOUY" for ch in letters)


def _classify_legal_word_token(core: str, *, is_first: bool) -> tuple[str, str]:
    if _is_pure_acronym(core, all_caps=False):
        return ("acronym", core)
    if not is_first and core.casefold() in _LEGAL_LOWER_CONNECTORS:
        return ("plainWord", core.lower())
    if core[0].isupper() or any(ch.isdigit() for ch in core):
        return ("properNoun", core)
    return ("plainWord", core)


def _classify_hyphenated_token(
    core: str,
    *,
    is_first: bool,
    after_sentence_end: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
) -> tuple[str, str]:
    subparts = _HYPHEN_SPLIT.split(core)
    dash_protected = _dash_letter_range_sub_indices(subparts)
    rebuilt: list[str] = []
    seg_cap = is_first or after_sentence_end
    local_prev = prev_core
    has_protected = False
    for si, sub in enumerate(subparts):
        if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
            rebuilt.append(sub)
            if sub == "\u2014":
                seg_cap = True
            continue
        _sl, sub_core, _st = _split_affixes(sub)
        if si in dash_protected:
            rebuilt.append(sub)
            has_protected = True
        else:
            sub_prot = is_protected_token(
                sub_core, prev_core=local_prev, all_caps_input=all_caps
            ) or _is_protected_segment(sub_core, prev_core=local_prev, all_caps_input=all_caps)
            has_protected = has_protected or sub_prot
            rebuilt.append(
                _transform_segment_sentence(
                    sub,
                    capitalize=seg_cap,
                    prev_core=local_prev,
                    all_caps_input=all_caps,
                    preserve_internal_caps=already_sentence,
                )
            )
        if sub_core:
            local_prev = sub_core
            seg_cap = False
    text = "".join(rebuilt)
    if (
        has_protected
        or (after_sentence_end and not is_first)
        or any(ch.isupper() for ch in text[1:])
        or (not is_first and text and text[0].isupper())
    ):
        return ("properNoun", text)
    return ("plainWord", text)


def _classify_word_token(
    core: str,
    *,
    is_first: bool,
    after_sentence_end: bool,
    phrase_protected: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    preserve_legal_casing: bool,
) -> tuple[str, str]:
    if preserve_legal_casing and not all_caps:
        return _classify_legal_word_token(core, is_first=is_first)
    if _is_pure_acronym(core, all_caps=all_caps):
        return ("acronym", core)
    if any(ch in _HYPHEN_CHARS for ch in core):
        return _classify_hyphenated_token(
            core,
            is_first=is_first,
            after_sentence_end=after_sentence_end,
            prev_core=prev_core,
            all_caps=all_caps,
            already_sentence=already_sentence,
        )
    if (
        phrase_protected
        or is_protected_token(core, prev_core=prev_core, all_caps_input=all_caps)
        or _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps)
    ):
        return ("properNoun", core)
    if after_sentence_end and core[0].isupper():
        return ("properNoun", core)
    if already_sentence and not is_first and core[0].isupper():
        return ("properNoun", core)
    return ("plainWord", core)


def _tokenize_plain_segment(
    segment: str,
    *,
    title_casing: TitleCasing,
    all_caps: bool,
    already_sentence: bool,
    preserve_legal_casing: bool,
    is_first_ref: list[bool],
    after_sentence_ref: list[bool],
    out: list[dict[str, str]],
) -> None:
    chunks = _WORD_CHUNK.split(segment)
    range_protected = _single_letter_range_word_indices(chunks)
    phrase_protected = (
        range_protected | phrase_indices(chunks, _split_affixes, all_caps=True)
        if all_caps
        else (
            _protected_phrase_word_indices(chunks)
            | phrase_indices(chunks, _split_affixes)
            | range_protected
        )
    )
    prev_core = ""
    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        lead, core, trail = _peel_word_punct(chunk)
        for ch in lead:
            out.append({"kind": "punct", "text": ch})
        if core:
            kind, text = _classify_word_token(
                core,
                is_first=is_first_ref[0],
                after_sentence_end=after_sentence_ref[0],
                phrase_protected=idx in phrase_protected,
                prev_core=prev_core,
                all_caps=all_caps,
                already_sentence=already_sentence or title_casing == "sentence",
                preserve_legal_casing=preserve_legal_casing,
            )
            out.append({"kind": kind, "text": text})
            is_first_ref[0] = False
            prev_core = core
        for ch in trail:
            out.append({"kind": "punct", "text": ch})
        after_sentence_ref[0] = _ends_sentence_clause(
            chunk, core, "".join(trail), capitalize_after_colon=False
        )


def tokenize_title_for_lean(
    title: str,
    subtitle: str = "",
    title_casing: TitleCasing = "raw",
    *,
    preserve_legal_casing: bool = False,
) -> list[dict[str, str]]:
    """Tokenize a work title and optional subtitle into Lean ``TitleToken[]`` dicts."""
    clean_title = clean_field_text(title)
    clean_sub = clean_field_text(subtitle)
    if clean_title and clean_sub:
        sep = " " if clean_title[-1] in ":?!" else ": "
        full = f"{clean_title}{sep}{clean_sub}"
    else:
        full = clean_title or clean_sub
    if not full:
        return []

    all_caps = _is_all_caps_title(full)
    full_chunks = _WORD_CHUNK.split(full)
    full_protected = (
        _single_letter_range_word_indices(full_chunks)
        | phrase_indices(full_chunks, _split_affixes, all_caps=True)
        if all_caps
        else (
            _protected_phrase_word_indices(full_chunks)
            | phrase_indices(full_chunks, _split_affixes)
            | _single_letter_range_word_indices(full_chunks)
        )
    )
    already_sentence = title_casing == "sentence" or (
        title_casing == "raw"
        and _is_already_sentence_case(
            full_chunks,
            all_caps=all_caps,
            protected_indices=full_protected,
            capitalize_after_colon=False,
        )
    )

    tokens: list[dict[str, str]] = []
    is_first_ref = [True]
    after_sentence_ref = [False]
    pos = 0
    for match in _QUOTED_SPAN_RE.finditer(full):
        if match.start() > pos:
            _tokenize_plain_segment(
                full[pos : match.start()],
                title_casing=title_casing,
                all_caps=all_caps,
                already_sentence=already_sentence,
                preserve_legal_casing=preserve_legal_casing,
                is_first_ref=is_first_ref,
                after_sentence_ref=after_sentence_ref,
                out=tokens,
            )
        span_text = sanitize_clean_text(match.group(0))
        if span_text:
            tokens.append({"kind": "quotedSpan", "text": span_text})
            is_first_ref[0] = False
            after_sentence_ref[0] = False
        pos = match.end()
    if pos < len(full):
        _tokenize_plain_segment(
            full[pos:],
            title_casing=title_casing,
            all_caps=all_caps,
            already_sentence=already_sentence,
            preserve_legal_casing=preserve_legal_casing,
            is_first_ref=is_first_ref,
            after_sentence_ref=after_sentence_ref,
            out=tokens,
        )
    return tokens
