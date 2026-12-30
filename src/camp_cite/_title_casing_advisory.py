"""Student-visible title-casing advisories for uncertain lowered mid-title words."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._title_casing_rules import is_common_english_academic_word
from camp_cite._title_casing_structure import MINOR_WORDS as _MINOR_WORDS
from camp_cite._title_casing_structure import TITLE_CASE_MINOR as _TITLE_CASE_MINOR
from camp_cite._title_casing_structure import binomial_species_indices
from camp_cite.casing import (
    _HYPHEN_SPLIT,
    _WORD_CHUNK,
    _is_all_caps_title,
    _split_affixes,
)
from camp_cite.model import FieldProvenance, SourceCard, TitleCasing
from camp_cite.proper_nouns import is_geographic_proper_noun

_SPAN_CONNECTORS: Final[frozenset[str]] = frozenset({"and", "for", "in", "of", "on", "with", "&"})
_LEADING_TRIM_PREPOSITIONS: Final[frozenset[str]] = frozenset({"for", "in", "of", "on"})
_WORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\w+")
_INSTITUTIONAL_HEAD_NOUNS: Final[frozenset[str]] = frozenset(
    {
        "act",
        "agency",
        "assembly",
        "association",
        "authority",
        "bank",
        "board",
        "bureau",
        "cabinet",
        "center",
        "centre",
        "chamber",
        "charter",
        "church",
        "college",
        "commission",
        "committee",
        "confederation",
        "congress",
        "convention",
        "corporation",
        "council",
        "court",
        "covenant",
        "declaration",
        "department",
        "federation",
        "foundation",
        "fund",
        "house",
        "institute",
        "institution",
        "league",
        "library",
        "ministry",
        "museum",
        "office",
        "organisation",
        "organization",
        "parliament",
        "party",
        "protocol",
        "reserve",
        "school",
        "secretariat",
        "senate",
        "service",
        "society",
        "treasury",
        "treaty",
        "tribunal",
        "trust",
        "union",
        "university",
    }
)


def _is_advisory_skipped(
    title: str,
    rendered_title: str,
    provenance: FieldProvenance | str | None,
    title_casing: TitleCasing,
) -> bool:
    return (
        not title
        or not rendered_title
        or _is_all_caps_title(title)
        or provenance == FieldProvenance.PARSED_REFERENCE
        or provenance == "parsed_reference"
        or title_casing == "sentence"
    )


def _is_uncertain_lowered_subtoken(sub_core: str, rendered_words: frozenset[str]) -> bool:
    if (
        len(sub_core) < 3
        or not sub_core[0].isupper()
        or not sub_core[1:].islower()
        or not sub_core.isalpha()
        or is_common_english_academic_word(sub_core)
    ):
        return False
    return sub_core.lower() in rendered_words and sub_core not in rendered_words


def _collect_uncertain_from_core(
    core: str,
    rendered_words: frozenset[str],
    seen: set[str],
    out: list[str],
) -> None:
    for sub in _HYPHEN_SPLIT.split(core):
        if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
            continue
        _sl, sub_core, _st = _split_affixes(sub)
        if sub_core not in seen and _is_uncertain_lowered_subtoken(sub_core, rendered_words):
            seen.add(sub_core)
            out.append(sub_core)


def _is_span_cap_word(core: str) -> bool:
    return (
        len(core) >= 2
        and core[0].isupper()
        and any(ch.isalpha() for ch in core)
        and core.casefold() not in _TITLE_CASE_MINOR
    )


def _scan_cap_run_end(tokens: list[tuple[str, str]], start: int) -> int:
    pos = start + 1
    while pos < len(tokens):
        if any(ch in ":?!." for ch in tokens[pos - 1][1]):
            break
        core, trail = tokens[pos]
        if _is_span_cap_word(core):
            pos += 1
            continue
        if (
            core.casefold() in _SPAN_CONNECTORS
            and not trail
            and pos + 1 < len(tokens)
            and _is_span_cap_word(tokens[pos + 1][0])
        ):
            pos += 1
            continue
        break
    return pos


def _is_phrase_final_head(run: list[str], idx: int) -> bool:
    if idx == len(run) - 1:
        return True
    return run[idx + 1].casefold() in _SPAN_CONNECTORS


def _strip_leading_framing_prefix(run: list[str], first_head: int) -> int:
    start = 0
    for idx in range(first_head):
        low = run[idx].casefold()
        if low in _LEADING_TRIM_PREPOSITIONS:
            start = idx + 1
        elif low in {"and", "&"} and (idx - start >= 2 or first_head - (idx + 1) >= 2):
            start = idx + 1
    return start


def _span_end_after_heads(run: list[str], last_head: int) -> int:
    end = last_head + 1
    while end + 1 < len(run) and run[end].casefold() == "of":
        end += 2
        while end < len(run) and _is_span_cap_word(run[end]):
            end += 1
    return end


def _is_acceptable_institutional_candidate(candidate: list[str], *, preceded_by_the: bool) -> bool:
    if len(candidate) < 2:
        return False
    has_connector = any(word.casefold() in {"and", "of", "&"} for word in candidate[1:-1])
    return (
        preceded_by_the
        or has_connector
        or len(candidate) >= 3
        or is_geographic_proper_noun(candidate[0])
    )


def _trim_institutional_span(
    run: list[str],
    *,
    preceded_by_the: bool,
    preceded_by_indefinite: bool = False,
) -> list[str]:
    if len(run) < 2:
        return []
    head_indices = [
        idx
        for idx, word in enumerate(run)
        if word.casefold() in _INSTITUTIONAL_HEAD_NOUNS and _is_phrase_final_head(run, idx)
    ]
    if not head_indices:
        return []
    trim_start = _strip_leading_framing_prefix(run, head_indices[0])
    if trim_start > 0:
        run = run[trim_start:]
        head_indices = [idx - trim_start for idx in head_indices]
        preceded_by_the = False
        preceded_by_indefinite = False
    if len(run) < 2 or preceded_by_indefinite:
        return []
    if head_indices[0] == 0 and len(run) >= 3 and run[1].casefold() == "of":
        return run
    candidate = run[: _span_end_after_heads(run, head_indices[-1])]
    return (
        candidate
        if _is_acceptable_institutional_candidate(candidate, preceded_by_the=preceded_by_the)
        else []
    )


def _kmp_prefix_table(pattern: list[str]) -> list[int]:
    lps = [0] * len(pattern)
    matched = 0
    for idx in range(1, len(pattern)):
        while matched > 0 and pattern[idx] != pattern[matched]:
            matched = lps[matched - 1]
        if pattern[idx] == pattern[matched]:
            matched += 1
            lps[idx] = matched
    return lps


def _find_span_match_end(
    span_tokens: list[str],
    rendered_words: list[str],
    rendered_lower: list[str],
    start_idx: int,
) -> tuple[int, bool]:
    pattern = [tok.casefold() for tok in span_tokens]
    m = len(pattern)
    if m == 0 or start_idx + m > len(rendered_lower):
        return start_idx, False
    lps = _kmp_prefix_table(pattern)
    matched = 0
    first_match_end: int | None = None
    for idx in range(start_idx, len(rendered_lower)):
        while matched > 0 and rendered_lower[idx] != pattern[matched]:
            matched = lps[matched - 1]
        if rendered_lower[idx] == pattern[matched]:
            matched += 1
            if matched == m:
                span_start = idx - m + 1
                window = rendered_words[span_start : idx + 1]
                if any(
                    orig[0].isupper() and orig.casefold() not in _MINOR_WORDS and rend[0].islower()
                    for orig, rend in zip(span_tokens, window, strict=True)
                ):
                    return idx + 1, True
                if start_idx > 0:
                    return idx + 1, False
                if first_match_end is None:
                    first_match_end = idx + 1
                matched = lps[matched - 1]
    return (first_match_end if first_match_end is not None else start_idx), False


def _can_match_lowercased_span(
    span_tokens: list[str],
    rendered_lower_set: frozenset[str],
    rendered_lowercase_words: frozenset[str],
    rendered_bigrams: frozenset[tuple[str, str]],
) -> bool:
    if len(span_tokens) < 2:
        return False
    if (span_tokens[-2].casefold(), span_tokens[-1].casefold()) not in rendered_bigrams:
        return False
    if not all(tok.casefold() in rendered_lower_set for tok in span_tokens):
        return False
    return any(
        tok.lower() in rendered_lowercase_words
        for tok in span_tokens
        if tok[0].isupper() and tok.casefold() not in _MINOR_WORDS
    )


def _tokenize_words_with_trail(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    for chunk in _WORD_CHUNK.split(text):
        if chunk and not chunk.isspace():
            _lead, core, trail = _split_affixes(chunk)
            if core:
                tokens.append((core, trail))
    return tokens


def uncertain_lowercased_title_spans(
    title: str,
    *,
    rendered_title: str,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing = "raw",
) -> tuple[str, ...]:
    """Return multi-word capitalized institutional spans lowercased from Title Case."""
    if _is_advisory_skipped(title, rendered_title, provenance, title_casing):
        return ()
    tokens = _tokenize_words_with_trail(title)
    rendered_words = [core for core, _trail in _tokenize_words_with_trail(rendered_title)]
    rendered_lower = [word.casefold() for word in rendered_words]
    rendered_lower_set = frozenset(rendered_lower)
    rendered_lowercase_words = frozenset(w for w in rendered_words if w and w[0].islower())
    rendered_bigrams = frozenset(
        (rendered_lower[i], rendered_lower[i + 1]) for i in range(len(rendered_lower) - 1)
    )
    spans: list[str] = []
    seen: set[str] = set()
    pos = 0
    cursor = 0
    while pos < len(tokens):
        if not _is_span_cap_word(tokens[pos][0]):
            pos += 1
            continue
        run_end = _scan_cap_run_end(tokens, pos)
        run = [tokens[i][0] for i in range(pos, run_end)]
        while run and run[-1].casefold() in _SPAN_CONNECTORS:
            run.pop()
        prev_word = tokens[pos - 1][0].casefold() if pos > 0 and not tokens[pos - 1][1] else ""
        trimmed = _trim_institutional_span(
            run,
            preceded_by_the=(prev_word == "the"),
            preceded_by_indefinite=(prev_word in {"a", "an"}),
        )
        if trimmed:
            phrase = " ".join(trimmed)
            if phrase not in seen and _can_match_lowercased_span(
                trimmed, rendered_lower_set, rendered_lowercase_words, rendered_bigrams
            ):
                seen.add(phrase)
                cursor, lowered = _find_span_match_end(
                    trimmed, rendered_words, rendered_lower, cursor
                )
                if lowered:
                    spans.append(phrase)
        pos = run_end
    return tuple(spans)


def uncertain_lowercased_title_words(
    title: str,
    *,
    rendered_title: str,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing = "raw",
) -> tuple[str, ...]:
    """Return mid-title capitalized tokens lowered from Title Case that may be unlisted proper nouns."""
    if _is_advisory_skipped(title, rendered_title, provenance, title_casing):
        return ()
    rendered_words = frozenset(_WORD_TOKEN_RE.findall(rendered_title))
    seen: set[str] = set()
    uncertain: list[str] = []
    is_first = True
    after_boundary = False
    chunks = _WORD_CHUNK.split(title)
    _genus_indices, epithet_indices = binomial_species_indices(chunks, _split_affixes)
    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        _lead, core, trail = _split_affixes(chunk)
        if not is_first and not after_boundary and core and idx not in epithet_indices:
            _collect_uncertain_from_core(core, rendered_words, seen, uncertain)
        is_first = False
        after_boundary = bool(trail) and any(ch in ":?!." for ch in trail)
    return tuple(uncertain)


def title_casing_advisories(card: SourceCard, rendered_reference_text: str) -> tuple[str, ...]:
    """Return concise student-visible checklist notes when uncertain Title-Case words were lowered."""
    if not rendered_reference_text:
        return ()
    clean_title = card.title.strip()
    clean_sub = card.subtitle.strip()
    if clean_title and clean_sub:
        sep = " " if clean_title[-1] in ":?!" else ": "
        full_title = f"{clean_title}{sep}{clean_sub}"
    else:
        full_title = clean_title or clean_sub
    if not full_title:
        return ()
    prov = card.field_provenance.get("title")
    spans = uncertain_lowercased_title_spans(
        full_title,
        rendered_title=rendered_reference_text,
        provenance=prov,
        title_casing=card.title_casing,
    )
    span_words = {word for span in spans for word in span.split()}
    words = tuple(
        word
        for word in uncertain_lowercased_title_words(
            full_title,
            rendered_title=rendered_reference_text,
            provenance=prov,
            title_casing=card.title_casing,
        )
        if word not in span_words
    )
    items = (*words, *spans)
    if not items:
        return ()
    quoted = ", ".join(f"'{item}'" for item in items)
    label = "proper noun or official name" if spans else "proper noun"
    plural_label = "proper nouns or official names" if spans else "proper nouns"
    if len(items) == 1:
        return (
            f"{card.source_id}: Lowercased {quoted} in the title — "
            f"confirm whether it is a {label} that should stay capitalized.",
        )
    return (
        f"{card.source_id}: Lowercased {quoted} in the title — "
        f"confirm whether any are {plural_label} that should stay capitalized.",
    )
