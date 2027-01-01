"""CTR 13th title tokenization for the Lean wire adapter."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from camp_cite._title_analysis import (
    HYPHEN_SPLIT_RE,
    SentenceTitleAnalysis,
    analyze_sentence_title,
    capitalize_segment,
    ends_sentence_clause,
    is_all_caps_title,
    is_protected_segment,
    is_protected_word_token,
    is_pure_acronym,
    join_title_subtitle,
    render_sentence_chunk,
    should_preserve_sentence_cap,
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
_LEGAL_LOWER_CONNECTORS: Final[frozenset[str]] = frozenset(
    {"v", "v.", "vs", "vs.", "of", "for", "the", "and", "in", "on", "to", "by", "at", "or", "as"}
)


@dataclass
class _ScanState:
    is_first: bool = True
    after_sentence: bool = False
    after_colon: bool = False
    seen_prose: bool = False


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


def _normalize_plain_word_for_lean(core: str, *, capitalize_first: bool) -> str:
    if any(not ch.isascii() and ch.isalpha() for ch in core):
        return capitalize_segment(core) if capitalize_first else core.lower()
    return core


def _classify_legal_word_token(core: str, *, is_first: bool) -> tuple[str, str]:
    if is_pure_acronym(core, all_caps_input=False):
        return ("acronym", core)
    if not is_first and core.casefold() in _LEGAL_LOWER_CONNECTORS:
        return ("plainWord", core.lower())
    if core[0].isupper() or any(ch.isdigit() for ch in core):
        return ("properNoun", core)
    return ("plainWord", core)


def _hyphenated_token_kind(
    text: str, *, has_protected: bool, is_first: bool, after_sentence_end: bool
) -> str:
    if (
        has_protected
        or (after_sentence_end and not is_first)
        or any(ch.isupper() for ch in text[1:])
        or (not is_first and text and text[0].isupper())
    ):
        return "properNoun"
    return "plainWord"


def _classify_word_token(
    core: str,
    *,
    is_first: bool,
    after_sentence_end: bool,
    lower_common_after_colon: bool,
    phrase_protected: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
    preserve_legal_casing: bool,
) -> tuple[str, str]:
    if preserve_legal_casing and not all_caps:
        return _classify_legal_word_token(core, is_first=is_first)
    if is_pure_acronym(core, all_caps_input=all_caps):
        return ("acronym", core)
    if phrase_protected or is_protected_word_token(
        core, prev_core=prev_core, all_caps_input=all_caps
    ):
        return ("properNoun", core)
    if HYPHEN_SPLIT_RE.search(core) is not None:
        text, has_protected = render_sentence_chunk(
            core,
            capitalize_first=is_first or after_sentence_end,
            lower_common_after_colon=lower_common_after_colon,
            prev_core=prev_core,
            all_caps=all_caps,
            already_sentence=already_sentence,
            capitalize_opening_quote=False,
        )
        return (
            _hyphenated_token_kind(
                text,
                has_protected=has_protected,
                is_first=is_first,
                after_sentence_end=after_sentence_end,
            ),
            text,
        )
    if is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps):
        return ("properNoun", core)
    if after_sentence_end and core[0].isupper():
        return ("properNoun", core)
    if (
        not is_first
        and core[0].isupper()
        and should_preserve_sentence_cap(
            core,
            already_sentence=already_sentence,
            lower_common_after_colon=lower_common_after_colon,
        )
    ):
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
    state: _ScanState,
    out: list[dict[str, str]],
    precomputed: SentenceTitleAnalysis | None = None,
) -> None:
    analysis = (
        precomputed
        if precomputed is not None
        else analyze_sentence_title(segment, all_caps=all_caps, compute_already_sentence=False)
    )
    prev_core = ""
    explicit_sentence = title_casing == "sentence"
    for idx, chunk in enumerate(analysis.chunks):
        if not chunk or chunk.isspace():
            continue
        lead, core, trail = _peel_word_punct(chunk)
        out.extend({"kind": "punct", "text": ch} for ch in lead)
        if core:
            if (
                not (preserve_legal_casing and not all_caps)
                and (override := analysis.word_overrides.get(idx)) is not None
            ):
                kind, text = override
            else:
                kind, text = _classify_word_token(
                    core,
                    is_first=state.is_first,
                    after_sentence_end=state.after_sentence,
                    lower_common_after_colon=(
                        state.after_colon and state.seen_prose and not explicit_sentence
                    ),
                    phrase_protected=idx in analysis.phrase_protected,
                    prev_core=prev_core,
                    all_caps=all_caps,
                    already_sentence=already_sentence or explicit_sentence,
                    preserve_legal_casing=preserve_legal_casing,
                )
            out.append({"kind": kind, "text": text})
            state.is_first = False
            if any(ch.islower() for ch in core):
                state.seen_prose = True
            prev_core = core
        out.extend({"kind": "punct", "text": ch} for ch in trail)
        trail_str = "".join(trail)
        state.after_sentence = ends_sentence_clause(
            chunk, core, trail_str, capitalize_after_colon=False
        )
        state.after_colon = ":" in trail_str


def tokenize_title_for_lean(
    title: str,
    subtitle: str = "",
    title_casing: TitleCasing = "raw",
    *,
    preserve_legal_casing: bool = False,
) -> list[dict[str, str]]:
    """Tokenize a work title and optional subtitle into Lean ``TitleToken[]`` dicts."""
    full = join_title_subtitle(clean_field_text(title), clean_field_text(subtitle))
    if not full:
        return []

    full_analysis: SentenceTitleAnalysis | None = None
    if title_casing == "raw":
        full_analysis = analyze_sentence_title(
            full, capitalize_after_colon=False, compute_already_sentence=True
        )
        all_caps = full_analysis.all_caps
        already_sentence = full_analysis.already_sentence
    else:
        all_caps = is_all_caps_title(full)
        already_sentence = title_casing == "sentence"

    tokens: list[dict[str, str]] = []
    state = _ScanState()

    def _emit_plain(segment: str, *, precomputed: SentenceTitleAnalysis | None = None) -> None:
        _tokenize_plain_segment(
            segment,
            title_casing=title_casing,
            all_caps=all_caps,
            already_sentence=already_sentence,
            preserve_legal_casing=preserve_legal_casing,
            state=state,
            out=tokens,
            precomputed=precomputed,
        )

    pos = 0
    for match in _QUOTED_SPAN_RE.finditer(full):
        if match.start() > pos:
            _emit_plain(full[pos : match.start()])
        span_text = sanitize_clean_text(match.group(0))
        if span_text:
            tokens.append({"kind": "quotedSpan", "text": span_text})
            state = _ScanState(is_first=False, seen_prose=True)
        pos = match.end()
    if pos < len(full):
        _emit_plain(full[pos:], precomputed=full_analysis if pos == 0 else None)
    return tokens
