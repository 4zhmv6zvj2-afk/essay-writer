"""CTR 13th title tokenization for the Lean wire adapter."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._title_casing_patterns import has_vowel, is_dotted_initialism
from camp_cite._title_casing_rules import (
    is_common_english_academic_word,
    is_protected_token,
    phrase_indices,
)
from camp_cite._title_casing_structure import KNOWN_ACRONYMS as _KNOWN_ACRONYMS
from camp_cite._title_casing_structure import ROMAN_UPPER as _ROMAN_UPPER
from camp_cite._title_casing_structure import (
    binomial_species_indices,
    protected_roman_phrase_word_indices,
    single_letter_range_word_indices,
)
from camp_cite._title_lexicon import MIXED_CASE_ACRONYMS as _MIXED_CASE_ACRONYMS
from camp_cite.casing import (
    _HYPHEN_SPLIT,
    _WORD_CHUNK,
    _capitalize_segment,
    _dash_letter_range_sub_indices,
    _ends_sentence_clause,
    _is_all_caps_title,
    _is_already_sentence_case,
    _is_protected_segment,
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
    if is_dotted_initialism(core, all_caps_input=all_caps):
        return True
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) < 2 or not all(ch.isupper() for ch in letters):
        return False
    if core in _KNOWN_ACRONYMS:
        return True
    if _ROMAN_UPPER.fullmatch(core) is not None:
        return False
    if not all_caps:
        return True
    return len(letters) >= 3 and not has_vowel(letters)


def _normalize_plain_word_for_lean(core: str, *, capitalize_first: bool) -> str:
    if any(not ch.isascii() and ch.isalpha() for ch in core):
        return _capitalize_segment(core) if capitalize_first else core.lower()
    return core


def _classify_legal_word_token(core: str, *, is_first: bool) -> tuple[str, str]:
    if _is_pure_acronym(core, all_caps=False):
        return ("acronym", core)
    if not is_first and core.casefold() in _LEGAL_LOWER_CONNECTORS:
        return ("plainWord", core.lower())
    if core[0].isupper() or any(ch.isdigit() for ch in core):
        return ("properNoun", core)
    return ("plainWord", core)


def _render_hyphen_subpart(
    sub: str,
    *,
    si: int,
    dash_protected: set[int],
    seg_cap: bool,
    local_prev: str,
    all_caps: bool,
    already_sentence: bool,
    after_colon: bool,
    explicit_sentence: bool,
) -> tuple[str, bool, str]:
    _sl, sub_core, _st = _split_affixes(sub)
    if si in dash_protected:
        return sub, True, sub_core
    sub_prot = is_protected_token(
        sub_core, prev_core=local_prev, all_caps_input=all_caps
    ) or _is_protected_segment(sub_core, prev_core=local_prev, all_caps_input=all_caps)
    preserve_caps = already_sentence and not (
        si == 0
        and after_colon
        and not explicit_sentence
        and is_common_english_academic_word(sub_core)
    )
    rendered = _transform_segment_sentence(
        sub,
        capitalize=seg_cap,
        prev_core=local_prev,
        all_caps_input=all_caps,
        preserve_internal_caps=preserve_caps,
    )
    return rendered, sub_prot, sub_core


def _classify_hyphenated_token(
    core: str,
    *,
    is_first: bool,
    after_sentence_end: bool,
    after_colon: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    explicit_sentence: bool,
) -> tuple[str, str]:
    subparts = _HYPHEN_SPLIT.split(core)
    dash_protected = _dash_letter_range_sub_indices(subparts, all_caps=all_caps)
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
        rendered, sub_prot, sub_core = _render_hyphen_subpart(
            sub,
            si=si,
            dash_protected=dash_protected,
            seg_cap=seg_cap,
            local_prev=local_prev,
            all_caps=all_caps,
            already_sentence=already_sentence,
            after_colon=after_colon,
            explicit_sentence=explicit_sentence,
        )
        rebuilt.append(rendered)
        has_protected = has_protected or sub_prot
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
    after_colon: bool,
    phrase_protected: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    explicit_sentence: bool,
    preserve_legal_casing: bool,
) -> tuple[str, str]:
    if preserve_legal_casing and not all_caps:
        return _classify_legal_word_token(core, is_first=is_first)
    if all_caps and core in _MIXED_CASE_ACRONYMS:
        return ("acronym", _MIXED_CASE_ACRONYMS[core])
    if _is_pure_acronym(core, all_caps=all_caps):
        return ("acronym", core)
    if phrase_protected or is_protected_token(core, prev_core=prev_core, all_caps_input=all_caps):
        return ("properNoun", core)
    if any(ch in _HYPHEN_CHARS for ch in core):
        return _classify_hyphenated_token(
            core,
            is_first=is_first,
            after_sentence_end=after_sentence_end,
            after_colon=after_colon,
            prev_core=prev_core,
            all_caps=all_caps,
            already_sentence=already_sentence,
            explicit_sentence=explicit_sentence,
        )
    if _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps):
        return ("properNoun", core)
    if after_sentence_end and core[0].isupper():
        return ("properNoun", core)
    if already_sentence and not is_first and core[0].isupper():
        if explicit_sentence or not after_colon or not is_common_english_academic_word(core):
            return ("properNoun", core)
    return (
        "plainWord",
        _normalize_plain_word_for_lean(core, capitalize_first=(is_first or after_sentence_end)),
    )


def _tokenize_plain_segment(
    segment: str,
    *,
    title_casing: TitleCasing,
    all_caps: bool,
    already_sentence: bool,
    preserve_legal_casing: bool,
    is_first_ref: list[bool],
    after_sentence_ref: list[bool],
    after_colon_ref: list[bool],
    seen_prose_ref: list[bool],
    out: list[dict[str, str]],
) -> None:
    chunks = _WORD_CHUNK.split(segment)
    range_protected = single_letter_range_word_indices(chunks, _split_affixes)
    genus_indices, epithet_indices = binomial_species_indices(chunks, _split_affixes)
    roman_phrase_indices = protected_roman_phrase_word_indices(chunks, _split_affixes)
    title_case_overrides = genus_indices | (roman_phrase_indices if all_caps else set())
    phrase_protected = (
        range_protected | phrase_indices(chunks, _split_affixes, all_caps=True)
        if all_caps
        else (roman_phrase_indices | phrase_indices(chunks, _split_affixes) | range_protected)
    )
    prev_core = ""
    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        lead, core, trail = _peel_word_punct(chunk)
        for ch in lead:
            out.append({"kind": "punct", "text": ch})
        if core:
            if idx in title_case_overrides:
                kind, text = ("properNoun", _capitalize_segment(core))
            elif idx in epithet_indices:
                kind, text = ("plainWord", core.lower())
            else:
                kind, text = _classify_word_token(
                    core,
                    is_first=is_first_ref[0],
                    after_sentence_end=after_sentence_ref[0],
                    after_colon=after_colon_ref[0] and seen_prose_ref[0],
                    phrase_protected=idx in phrase_protected,
                    prev_core=prev_core,
                    all_caps=all_caps,
                    already_sentence=already_sentence or title_casing == "sentence",
                    explicit_sentence=title_casing == "sentence",
                    preserve_legal_casing=preserve_legal_casing,
                )
            out.append({"kind": kind, "text": text})
            is_first_ref[0] = False
            if any(ch.islower() for ch in core):
                seen_prose_ref[0] = True
            prev_core = core
        for ch in trail:
            out.append({"kind": "punct", "text": ch})
        trail_str = "".join(trail)
        after_sentence_ref[0] = _ends_sentence_clause(
            chunk, core, trail_str, capitalize_after_colon=False
        )
        after_colon_ref[0] = ":" in trail_str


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
    full_range_protected = single_letter_range_word_indices(full_chunks, _split_affixes)
    full_genus, full_epithets = binomial_species_indices(full_chunks, _split_affixes)
    full_protected = (
        full_range_protected | phrase_indices(full_chunks, _split_affixes, all_caps=True)
        if all_caps
        else (
            protected_roman_phrase_word_indices(full_chunks, _split_affixes)
            | phrase_indices(full_chunks, _split_affixes)
            | full_range_protected
        )
    )
    already_sentence = title_casing == "sentence" or (
        title_casing == "raw"
        and _is_already_sentence_case(
            full_chunks,
            all_caps=all_caps,
            protected_indices=full_protected | full_genus | full_epithets,
            capitalize_after_colon=False,
        )
    )

    tokens: list[dict[str, str]] = []
    is_first_ref = [True]
    after_sentence_ref = [False]
    after_colon_ref = [False]
    seen_prose_ref = [False]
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
                after_colon_ref=after_colon_ref,
                seen_prose_ref=seen_prose_ref,
                out=tokens,
            )
        span_text = sanitize_clean_text(match.group(0))
        if span_text:
            tokens.append({"kind": "quotedSpan", "text": span_text})
            is_first_ref[0] = False
            after_sentence_ref[0] = False
            after_colon_ref[0] = False
            seen_prose_ref[0] = True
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
            after_colon_ref=after_colon_ref,
            seen_prose_ref=seen_prose_ref,
            out=tokens,
        )
    return tokens
