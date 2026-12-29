"""Student-visible title-casing advisories for uncertain lowered mid-title words."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._title_casing_rules import is_common_english_academic_word
from camp_cite._title_casing_structure import MINOR_WORDS as _MINOR_WORDS
from camp_cite._title_casing_structure import TITLE_CASE_MINOR as _TITLE_CASE_MINOR
from camp_cite.casing import (
    _HYPHEN_SPLIT,
    _WORD_CHUNK,
    _is_all_caps_title,
    _split_affixes,
)
from camp_cite.model import FieldProvenance, SourceCard, TitleCasing

_SPAN_CONNECTORS: Final[frozenset[str]] = frozenset({"and", "for", "in", "of", "on", "with", "&"})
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


def _is_uncertain_lowered_subtoken(sub_core: str, rendered_title: str) -> bool:
    if (
        len(sub_core) < 3
        or not sub_core[0].isupper()
        or not sub_core[1:].islower()
        or not sub_core.isalpha()
        or is_common_english_academic_word(sub_core)
    ):
        return False
    low = sub_core.lower()
    has_lower = re.search(rf"(?<!\w){re.escape(low)}(?!\w)", rendered_title) is not None
    has_upper = re.search(rf"(?<!\w){re.escape(sub_core)}(?!\w)", rendered_title) is not None
    return has_lower and not has_upper


def _collect_uncertain_from_core(
    core: str,
    rendered_title: str,
    seen: set[str],
    out: list[str],
) -> None:
    for sub in _HYPHEN_SPLIT.split(core):
        if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
            continue
        _sl, sub_core, _st = _split_affixes(sub)
        if sub_core not in seen and _is_uncertain_lowered_subtoken(sub_core, rendered_title):
            seen.add(sub_core)
            out.append(sub_core)


def _is_span_cap_word(core: str) -> bool:
    return (
        len(core) >= 2
        and core[0].isupper()
        and any(ch.isalpha() for ch in core)
        and core.casefold() not in _TITLE_CASE_MINOR
    )


def _collect_cap_run(
    tokens: list[tuple[str, str]],
    start: int,
) -> list[str]:
    run = [tokens[start][0]]
    pos = start + 1
    while pos < len(tokens):
        if any(ch in ":?!." for ch in tokens[pos - 1][1]):
            break
        core, _trail = tokens[pos]
        if _is_span_cap_word(core):
            run.append(core)
            pos += 1
            continue
        if (
            core.casefold() in _SPAN_CONNECTORS
            and not tokens[pos][1]
            and pos + 1 < len(tokens)
            and _is_span_cap_word(tokens[pos + 1][0])
        ):
            run.append(core)
            pos += 1
            continue
        break
    while run and run[-1].casefold() in _SPAN_CONNECTORS:
        run.pop()
    return run


def _is_phrase_final_head(run: list[str], idx: int) -> bool:
    if idx == len(run) - 1:
        return True
    nxt = run[idx + 1].casefold()
    return nxt in _SPAN_CONNECTORS


def _trim_institutional_span(run: list[str], *, preceded_by_the: bool) -> list[str]:
    if len(run) < 2:
        return []
    head_indices = [
        idx
        for idx, word in enumerate(run)
        if word.casefold() in _INSTITUTIONAL_HEAD_NOUNS and _is_phrase_final_head(run, idx)
    ]
    if not head_indices:
        return []
    if head_indices[0] == 0 and len(run) >= 3 and run[1].casefold() == "of":
        return run
    last_head = head_indices[-1]
    end = last_head + 1
    while end + 1 < len(run) and run[end].casefold() == "of":
        end += 2
        while end < len(run) and _is_span_cap_word(run[end]):
            end += 1
    candidate = run[:end]
    if len(candidate) < 2:
        return []
    has_connector = any(word.casefold() in {"and", "of", "&"} for word in candidate[1:-1])
    if preceded_by_the or has_connector:
        return candidate
    return []


def _span_was_lowercased(span_tokens: list[str], rendered_title: str) -> bool:
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(tok) for tok in span_tokens) + r"(?!\w)"
    match = re.search(pattern, rendered_title, re.IGNORECASE)
    if match is None:
        return False
    rendered_tokens = match.group(0).split()
    if len(rendered_tokens) != len(span_tokens):
        return False
    return any(
        orig[0].isupper() and orig.casefold() not in _MINOR_WORDS and rend[0].islower()
        for orig, rend in zip(span_tokens, rendered_tokens, strict=True)
    )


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
    tokens: list[tuple[str, str]] = []
    for chunk in _WORD_CHUNK.split(title):
        if chunk and not chunk.isspace():
            _lead, core, trail = _split_affixes(chunk)
            if core:
                tokens.append((core, trail))
    spans: list[str] = []
    seen: set[str] = set()
    pos = 0
    while pos < len(tokens):
        core, _trail = tokens[pos]
        if not _is_span_cap_word(core):
            pos += 1
            continue
        preceded_by_the = (
            pos > 0 and not tokens[pos - 1][1] and tokens[pos - 1][0].casefold() == "the"
        )
        run = _collect_cap_run(tokens, pos)
        trimmed = _trim_institutional_span(run, preceded_by_the=preceded_by_the)
        if trimmed and _span_was_lowercased(trimmed, rendered_title):
            phrase = " ".join(trimmed)
            if phrase not in seen:
                seen.add(phrase)
                spans.append(phrase)
            pos += len(trimmed)
            continue
        pos += 1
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
    seen: set[str] = set()
    uncertain: list[str] = []
    is_first = True
    after_boundary = False
    for chunk in _WORD_CHUNK.split(title):
        if not chunk or chunk.isspace():
            continue
        _lead, core, trail = _split_affixes(chunk)
        if not is_first and not after_boundary and core:
            _collect_uncertain_from_core(core, rendered_title, seen, uncertain)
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
