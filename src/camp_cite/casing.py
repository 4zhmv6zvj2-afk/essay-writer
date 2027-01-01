"""Deterministic title-case and sentence-case helpers with acronym and provenance protection."""

from __future__ import annotations

from camp_cite._title_analysis import (
    HYPHEN_SPLIT_RE,
    WORD_CHUNK_RE,
    analyze_sentence_title,
    capitalize_segment,
    dash_letter_range_sub_indices,
    ends_sentence_clause,
    is_all_caps_title,
    is_protected_segment,
    render_sentence_chunk,
    should_skip_recasing,
    split_affixes,
)
from camp_cite._title_casing_structure import MINOR_WORDS as _MINOR_WORDS
from camp_cite._title_casing_structure import single_letter_range_word_indices
from camp_cite.model import FieldProvenance, TitleCasing


def _transform_segment_title(
    seg: str,
    *,
    force_cap: bool,
    prev_core: str,
    all_caps_input: bool,
    minor_words: frozenset[str],
) -> str:
    lead, core, trail = split_affixes(seg)
    if not core:
        return seg
    if is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps_input):
        return f"{lead}{core}{trail}"
    lowered = core.lower()
    if force_cap or lowered not in minor_words:
        return f"{lead}{capitalize_segment(core)}{trail}"
    return f"{lead}{lowered}{trail}"


def _ends_title_clause(chunk: str, trail: str) -> bool:
    return (bool(trail) and any(ch in ":?!" for ch in trail)) or chunk.endswith("\u2014")


def _render_title_chunk(
    chunk: str,
    *,
    is_first_word: bool,
    is_last_word: bool,
    cap_next: bool,
    prev_core: str,
    all_caps: bool,
    minor_words: frozenset[str],
) -> str:
    subparts = HYPHEN_SPLIT_RE.split(chunk)
    dash_protected = dash_letter_range_sub_indices(subparts)
    sub_word_indices = [
        si for si, sub in enumerate(subparts) if sub and HYPHEN_SPLIT_RE.fullmatch(sub) is None
    ]
    first_sub_idx = sub_word_indices[0] if sub_word_indices else -1
    last_sub_idx = sub_word_indices[-1] if sub_word_indices else -1
    rebuilt: list[str] = []
    local_prev = prev_core
    for si, sub in enumerate(subparts):
        if not sub or HYPHEN_SPLIT_RE.fullmatch(sub) is not None:
            rebuilt.append(sub)
            continue
        _l, core_now, _t = split_affixes(sub)
        if si in dash_protected:
            rebuilt.append(sub)
        else:
            force_cap = (
                (is_first_word and si == first_sub_idx)
                or (is_last_word and si == last_sub_idx)
                or (cap_next and si == first_sub_idx)
            )
            rebuilt.append(
                _transform_segment_title(
                    sub,
                    force_cap=force_cap,
                    prev_core=local_prev,
                    all_caps_input=all_caps,
                    minor_words=minor_words,
                )
            )
        if core_now:
            local_prev = core_now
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
    if not title or should_skip_recasing(provenance, title_casing, "sentence"):
        return title
    analysis = analyze_sentence_title(title, capitalize_after_colon=capitalize_after_colon)
    out: list[str] = []
    cap_next = True
    after_colon = False
    seen_prose = False
    prev_core = ""

    for idx, chunk in enumerate(analysis.chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        lead, word_core, trail = split_affixes(chunk)
        if (override := analysis.word_overrides.get(idx)) is not None:
            out.append(f"{lead}{override[1]}{trail}")
        elif idx in analysis.phrase_protected:
            out.append(chunk)
        else:
            rendered, _has_prot = render_sentence_chunk(
                chunk,
                capitalize_first=cap_next,
                lower_common_after_colon=(
                    after_colon and seen_prose and not capitalize_after_colon
                ),
                prev_core=prev_core,
                all_caps=analysis.all_caps,
                already_sentence=analysis.already_sentence,
                capitalize_opening_quote=True,
            )
            out.append(rendered)
        if word_core:
            prev_core = word_core
            if any(ch.islower() for ch in word_core):
                seen_prose = True
        cap_next = ends_sentence_clause(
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
    if not title or should_skip_recasing(provenance, title_casing, "title"):
        return title
    all_caps = is_all_caps_title(title)
    chunks = WORD_CHUNK_RE.split(title)
    word_indices = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    if not word_indices:
        return title
    range_protected = single_letter_range_word_indices(chunks, split_affixes)
    first_idx, last_idx = word_indices[0], word_indices[-1]
    out: list[str] = []
    cap_next = True
    prev_core = ""

    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        if idx in range_protected:
            out.append(chunk)
        else:
            out.append(
                _render_title_chunk(
                    chunk,
                    is_first_word=(idx == first_idx),
                    is_last_word=(idx == last_idx),
                    cap_next=cap_next,
                    prev_core=prev_core,
                    all_caps=all_caps,
                    minor_words=minor_words,
                )
            )
        _l, word_core, trail = split_affixes(chunk)
        if word_core:
            prev_core = word_core
        cap_next = _ends_title_clause(chunk, trail)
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
    if should_skip_recasing(provenance, current_casing, target_casing):
        return title
    if target_casing == "sentence":
        return to_sentence_case(
            title,
            provenance=provenance,
            title_casing=current_casing,
            capitalize_after_colon=capitalize_after_colon,
        )
    return to_title_case(title, provenance=provenance, title_casing=current_casing)
