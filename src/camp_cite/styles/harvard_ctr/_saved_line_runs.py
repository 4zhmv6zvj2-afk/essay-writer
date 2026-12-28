"""Italic/roman run styling for pre-existing or saved UK CTR Harvard reference lines."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.coerce import mapping_to_source_card
from camp_cite.model import SourceCard, TextRun
from camp_cite.styles.harvard_ctr._author_text import clean_text
from camp_cite.styles.harvard_ctr._common import (
    StyledLine,
    italicize_et_al_runs,
    split_chapter_container,
)
from camp_cite.styles.harvard_ctr._lean_bridge import plan_document_lean
from camp_cite.styles.harvard_ctr._lean_decode import render_lean_bibliography
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError
from camp_cite.styles.harvard_ctr._lean_wire import (
    WIRE_MAX_ELEMENTS,
    WIRE_MAX_STRING_LEN,
    LeanWireBoundsError,
)

__all__ = [
    "StyledLine",
    "mark_span",
    "runs_for_saved_line",
    "style_reference_line",
]

_YEAR_PAREN = re.compile(
    r"\((?:\d{4}[a-z]?|no date(?:\s+[a-z])?|n\.d\.(?:\s+[a-z])?)\)",
    re.IGNORECASE,
)
_CLOSE_QUOTE_COMMA = re.compile(r"['’],\s+")
_CLOSE_QUOTE_END = re.compile(r"['’](?=\s*(?:\.|$))")
_REVIEW_SUBTITLE = re.compile(r"\.\s+[Aa] review\b")
_CONTAINER_BREAK = re.compile(r",\s++(?=Season\b|Episode\b|pp?\.|\d|\()", re.IGNORECASE)
_ANON_PERIODICAL_DETAIL = re.compile(
    r"^(?:pp?\.|\d|article\s|available\s+at:|\[preprint\])", re.IGNORECASE
)
_PREPRINT_TAG = re.compile(r"\[preprint\]", re.IGNORECASE)
_TITLE_MARK = re.compile(r"[.!?]")
_CHAPTER_LEAD = re.compile(r"^in\s+", re.IGNORECASE)
_EDITOR_END = re.compile(r"\(\s*eds?\.?\s*\)\s*", re.IGNORECASE)
_ABBREVIATION_BEFORE = re.compile(r"(?:\b[A-Z]|\b(?:pp?|vol|no|fig|ed|eds|edn|Dr|Mr|Mrs|Ms|Prof))$")
_AUTHOR_PREFIX_END = re.compile(r"(?:,\s*[A-Z]\.|et\s+al\.|\(\s*eds?\.?\s*\))$", re.IGNORECASE)
_POST_TITLE_REST = re.compile(
    r"^(?:available\s++at:|translated\s++by\b|directed\s++by\b|\d+(?:st|nd|rd|th)\s++edn\.?\b)",
    re.IGNORECASE,
)
_SOCIAL_PLATFORM_TAIL = re.compile(r"['’]\s++\[[^\]]{1,60}\]")
_SAVED_TITLE_LED_PREFIX = re.compile(
    r"^(?:Directed\s++by\b|\[(?:Film|Podcast|Webinar|Computer\s++program|Mobile\s++app|Large\s++language\s++model|Dataset)\])",
    re.IGNORECASE,
)
_SAVED_TRANSLATED_SUFFIX = re.compile(r"^(.*?\S)\s++(\[[^\]]{1,120}\])$")
_SAVED_LEGISLATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^([^.]{3,160}\b(?:Act|Ordinance|Regulations?|Order)\s++(?:1[6-9]\d{2}|20\d{2})(?:,\s*+c\.\s*+\d+[A-Za-z]?)?)(?=\.\s++Available\s++at:|\.$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^([^.]{3,160}?\bOrdinance)\s++(\(Cap\.\s*+\d+[A-Za-z]?\))",
        re.IGNORECASE,
    ),
    re.compile(
        r"^((?:Regulation|Directive|Decision)\s++\((?:EU|EC|EEC)\)\s++\d{4}/\d{1,5})(?=\s++\[|\.\s++Available\s++at:|\.$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^([^.]{3,160}\b(?:Act|Ordinance|Code|Bill|Law)\s++(?:1[6-9]\d{2}|20\d{2}))(?=\s++\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\))",
        re.IGNORECASE,
    ),
    re.compile(
        r"^([^.,]{3,160})(?=,\s++(?:\d{1,3}\s++U\.S\.C\.|\d{1,3}\s++Stat\.|\d{1,3}\s++C\.F\.R\.|Pub\.\s*+L\.))",
        re.IGNORECASE,
    ),
)
_SAVED_AFTER_YEAR_LEGAL_CIT = re.compile(
    r"^,\s++(?:Order\s++No\.\s*+\d+|\d{1,3}\s++(?:U\.S\.C\.|Stat\.|C\.F\.R\.)|Pub\.\s*+L\.|c\.\s*+\d+|Cap\.\s*+\d+)",
    re.IGNORECASE,
)
_SAVED_CASE_TAIL_META = re.compile(r"^(?:\s++\[[^\]]{1,120}\])?(?:\s++\(\d{4}[a-z]?\))?\s++")
_SAVED_CASE_LEGAL_MARKER = re.compile(
    r"(?:\[(?:1[89]\d{2}|20\d{2})\]|（(?:1[89]\d{2}|20\d{2})）|\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b"
    r"|\b\d{1,4}\s++F\.(?:2d|3d|4th)\s++\d{1,5}\b"
    r"|\b(?:UKSC|UKHL|EWCA|EWHC|UKUT|UKPC|HKCFA|HKCFAR|HKCA|HKCFI|HCA|FCA|ECLI:EU:)\b"
    r"|\bCase\s++[CT]-\d{1,5}/\d{2,4}\b)"
)
_CASE_ABBREV_BEFORE_DOT = re.compile(r"(?:\bU\.S|\bS|\bCt|\bNo|\bv|\bSt)$")
_SAVED_VERSION_OR_BRACKET_TAIL = re.compile(
    r"(?:\([^)]{1,40}\)\s++(?=\[(?:Computer\s++program|Mobile\s++app|Large\s++language\s++model|Generative\s++AI[^\]]{0,30}|Dataset|Podcast|Webinar|Film)\])"
    r"|\(Version\s++[^)]{1,40}\)"
    r"|\([^)]{1,40}\bversion\)"
    r"|\[(?:Computer\s++program|Mobile\s++app|Large\s++language\s++model|Generative\s++AI[^\]]{0,30}|Dataset|Podcast|Webinar|Film)\])",
    re.IGNORECASE,
)
_AI_RESPONSE_REST = re.compile(
    r"^(?:AI-generated\s++|[^.\n]{1,80}\bresponse\s++to\s++)", re.IGNORECASE
)
_DATASET_TAIL_REST = re.compile(
    r"^(?:\s*+\([^)]{1,40}\))?\.\s++(?:Available\s++at:|[A-Z])", re.IGNORECASE
)


def _to_styled(text: str, parts: Sequence[tuple[str, bool]]) -> StyledLine:
    raw_runs = tuple(TextRun(piece, italic=italic) for piece, italic in parts if piece)
    return StyledLine(text=text, runs=italicize_et_al_runs(raw_runs))


def _italicize_slice(text: str, start: int, end: int) -> StyledLine:
    return _to_styled(text, ((text[:start], False), (text[start:end], True), (text[end:], False)))


def _preceding_space_pos(rest: str, pattern: re.Pattern[str]) -> int:
    match = pattern.search(rest)
    if match is None or match.start() <= 0 or not rest[match.start() - 1].isspace():
        return -1
    pos = match.start()
    while pos > 0 and rest[pos - 1].isspace():
        pos -= 1
    return pos


def _title_break_end(rest: str) -> int:
    preprint_pos = (
        _preceding_space_pos(rest, _PREPRINT_TAG) if "preprint]" in rest.casefold() else -1
    )
    bracket_pos = (
        _preceding_space_pos(rest, _SAVED_VERSION_OR_BRACKET_TAIL)
        if ("(" in rest or "[" in rest)
        else -1
    )
    earliest_tag = (
        min(p for p in (preprint_pos, bracket_pos) if p > 0)
        if (preprint_pos > 0 or bracket_pos > 0)
        else -1
    )
    for match in _TITLE_MARK.finditer(rest):
        index = match.start()
        if 0 < earliest_tag < index:
            return earliest_tag
        if match.group(0) in "!?":
            return index + 1
        before = rest[max(0, index - 8) : index]
        after_ch = rest[index + 1 : index + 2]
        if _ABBREVIATION_BEFORE.search(before):
            continue
        if before and before[-1].isdigit() and after_ch.isdigit():
            continue
        return index
    return earliest_tag if earliest_tag > 0 else -1


def mark_span(line: str, span: str) -> StyledLine | None:
    """Return a ``StyledLine`` italicizing the first case-insensitive match of ``span``."""
    if not span.strip():
        return None
    match = re.search(re.escape(span), line, flags=re.IGNORECASE)
    if match is None:
        return None
    return _italicize_slice(line, match.start(), match.end())


def _extend_review_subtitle(rest: str, end: int) -> int:
    match = _REVIEW_SUBTITLE.match(rest[end:])
    return end if match is None else end + match.end()


def _runs_for_known_source(
    line: str,
    sources: Sequence[Mapping[str, Any]],
) -> StyledLine | None:
    folded = line.casefold()
    chosen = ""
    score = -1
    for source in sources:
        raw_source: object = source
        if not isinstance(raw_source, Mapping):
            continue
        title = str(source.get("title") or "").strip()
        raw_container = str(source.get("container") or "").strip()
        _prefix, container = split_chapter_container(raw_container) if raw_container else ("", "")
        if title and title.casefold() not in folded:
            continue
        if container and container.casefold() in folded:
            span, rank = container, len(title) + 1
        elif title and not container:
            span, rank = title, len(title)
        else:
            continue
        if rank > score:
            chosen, score = span, rank
    return mark_span(line, chosen) if chosen else None


def _container_break_end(text: str, *, empty_fallback_to_end: bool = False) -> int:
    dot_end = _title_break_end(text)
    break_at = _CONTAINER_BREAK.search(text)
    if break_at is not None and (
        dot_end <= 0 or break_at.start() < dot_end or text[break_at.start() - 1] == "."
    ):
        return break_at.start()
    if dot_end > 0 or (dot_end == 0 and not empty_fallback_to_end):
        return dot_end
    return len(text)


def _style_container_rest(text: str, start: int) -> StyledLine | None:
    rest = text[start:]
    chapter_m = _CHAPTER_LEAD.match(rest)
    if chapter_m is not None:
        editor = _EDITOR_END.search(rest)
        if editor:
            title_start = editor.end()
            end = _title_break_end(rest[title_start:])
            if end > 0:
                return _to_styled(
                    text,
                    (
                        (text[:start], False),
                        (rest[:title_start], False),
                        (rest[title_start : title_start + end], True),
                        (rest[title_start + end :], False),
                    ),
                )
        lead_end = chapter_m.end()
        body = rest[lead_end:]
        end = _container_break_end(body, empty_fallback_to_end=True)
        if body[:end].strip():
            return _italicize_slice(text, start + lead_end, start + lead_end + end)
    end = _container_break_end(rest)
    if rest[:end].strip():
        return _italicize_slice(text, start, start + end)
    return None


def _looks_like_post_title_metadata(rest: str) -> bool:
    if not rest or _POST_TITLE_REST.match(rest):
        return True
    first_dot = rest.find(".")
    first_colon = rest.find(":")
    if 0 < first_colon and (first_dot < 0 or first_colon < first_dot):
        return True
    if first_dot > 0:
        after_first = rest[first_dot + 1 :].lstrip()
        return not after_first or after_first.casefold().startswith("available at:")
    return False


def _find_quoted_prefix_end(text: str) -> int:
    if not text or text[0] not in ("'", "\u2018"):
        return -1
    for idx in range(2, min(len(text), 420)):
        if text[idx] in ("'", "\u2019"):
            nxt = text[idx + 1] if idx + 1 < len(text) else ""
            if not nxt or nxt in " \t.,;:!?)]":
                return idx
    return -1


def _is_social_media_rest(rest: str) -> bool:
    if not rest or rest[0] not in ("'", "\u2018"):
        return False
    avail_idx = rest.casefold().find("available at:")
    window = rest[:avail_idx] if avail_idx > 0 else rest
    return _SOCIAL_PLATFORM_TAIL.search(window) is not None


def _style_prefix_with_optional_translated(text: str, prefix: str) -> StyledLine:
    m = _SAVED_TRANSLATED_SUFFIX.match(prefix)
    if m is not None:
        title_part = m.group(1)
        return _to_styled(text, ((title_part, True), (text[len(title_part) :], False)))
    return _to_styled(text, ((prefix, True), (text[len(prefix) :], False)))


def _try_style_saved_ctr_case(text: str) -> StyledLine | None:
    q_end = _find_quoted_prefix_end(text)
    if q_end < 2:
        return None
    meta_m = _SAVED_CASE_TAIL_META.match(text[q_end + 1 :])
    if meta_m is None:
        return None
    tail_start = q_end + 1 + meta_m.end()
    tail = text[tail_start:]
    if _SAVED_CASE_LEGAL_MARKER.search(tail) is None:
        return None
    cit_end = _find_case_citation_end(tail)
    if cit_end < 0:
        return _to_styled(text, ((text, False),))
    after_cit = tail[cit_end + 1 :].lstrip()
    if not after_cit or after_cit.casefold().startswith("available at:"):
        return _to_styled(text, ((text, False),))
    db_offset = tail_start + cit_end + 1
    db_start = db_offset + (len(text[db_offset:]) - len(text[db_offset:].lstrip()))
    db_rest = text[db_start:]
    db_dot = db_rest.find(".")
    if db_dot > 0:
        after_db = db_rest[db_dot + 1 :].lstrip()
        if db_rest[:db_dot].strip() and (
            not after_db or after_db.casefold().startswith("available at:")
        ):
            return _italicize_slice(text, db_start, db_start + db_dot)
    return _to_styled(text, ((text, False),))


def _find_case_citation_end(tail: str) -> int:
    tail_len = len(tail)
    for dot_m in re.finditer(r"\.", tail):
        pos = dot_m.start()
        if pos + 1 == tail_len or tail[pos + 1] == " ":
            if _CASE_ABBREV_BEFORE_DOT.search(tail[max(0, pos - 6) : pos]):
                continue
            return pos
    return -1


def _try_style_quoted_prefix_year(text: str, year_end: int, after_year: str) -> StyledLine | None:
    comma_match = re.match(r",\s++", after_year)
    if comma_match is not None:
        styled = _style_container_rest(text, year_end + comma_match.end())
        if styled is not None:
            return styled
    space_match = re.match(r"\s++", after_year)
    if space_match is not None:
        tail = after_year[space_match.end() :]
        if not tail.casefold().startswith("available at:"):
            return _style_container_rest(text, year_end + space_match.end())
    return None


def _style_quoted_rest(text: str, prefix: str, start: int, rest: str) -> StyledLine:
    close_comma = _CLOSE_QUOTE_COMMA.search(rest, 1)
    if close_comma is not None:
        after_quote_start = start + close_comma.end()
        if prefix and _ANON_PERIODICAL_DETAIL.match(text[after_quote_start:]):
            return _italicize_slice(text, 0, len(prefix))
        styled = _style_container_rest(text, after_quote_start)
        if styled is not None:
            return styled
    close_end = _CLOSE_QUOTE_END.search(rest, 1)
    if close_end is not None:
        if _DATASET_TAIL_REST.match(rest[close_end.start() + 1 :]):
            return _to_styled(text, ((text, False),))
        if rest[1 : close_end.start()].strip():
            return _italicize_slice(text, start + 1, start + close_end.start())
    return _to_styled(text, ((text, False),))


def _is_italics_prefix_book_entry(prefix: str, rest: str, *, has_dot: bool) -> bool:
    if not prefix or prefix.startswith(("'", "‘")):
        return False
    if not rest:
        return True
    return (
        has_dot and not _AUTHOR_PREFIX_END.search(prefix) and _looks_like_post_title_metadata(rest)
    )


def _try_style_year_entry(text: str, year: re.Match[str]) -> StyledLine | None:
    prefix = text[: year.start()].rstrip()
    after_year = text[year.end() :]
    if (
        prefix
        and not prefix.startswith(("'", "\u2018"))
        and _SAVED_AFTER_YEAR_LEGAL_CIT.match(after_year)
    ):
        return _style_prefix_with_optional_translated(text, prefix)
    if prefix.startswith(("'", "‘")) and prefix.endswith(("'", "’")):
        quoted_styled = _try_style_quoted_prefix_year(text, year.end(), after_year)
        if quoted_styled is not None:
            return quoted_styled
    has_dot = after_year.startswith(".")
    body_offset = year.end() + (1 if has_dot else 0)
    start = body_offset + (len(text[body_offset:]) - len(text[body_offset:].lstrip()))
    rest = text[start:]
    if prefix and not prefix.startswith(("'", "‘")) and _SAVED_TITLE_LED_PREFIX.match(rest):
        return _style_prefix_with_optional_translated(text, prefix)
    if _is_social_media_rest(rest) or _AI_RESPONSE_REST.match(rest):
        return _to_styled(text, ((text, False),))
    if rest.startswith(("'", "‘")):
        return _style_quoted_rest(text, prefix, start, rest)
    if _is_italics_prefix_book_entry(prefix, rest, has_dot=has_dot):
        return _italicize_slice(text, 0, len(prefix))
    if rest:
        end = _title_break_end(rest)
        if end > 0:
            return _italicize_slice(text, start, start + _extend_review_subtitle(rest, end))
    return None


def runs_for_saved_line(text: str) -> StyledLine:
    """Heuristically split a saved Harvard reference string into roman and italic runs."""
    if not text:
        return StyledLine(text="", runs=())
    for pattern in _SAVED_LEGISLATION_PATTERNS:
        match = pattern.match(text)
        if match is not None:
            return _italicize_slice(text, 0, match.end(1))
    case_styled = _try_style_saved_ctr_case(text)
    if case_styled is not None:
        return case_styled
    year = _YEAR_PAREN.search(text)
    if year is not None:
        year_styled = _try_style_year_entry(text, year)
        if year_styled is not None:
            return year_styled
    if text.startswith(("'", "‘")):
        close_comma = _CLOSE_QUOTE_COMMA.search(text, 1)
        if close_comma is not None:
            styled = _style_container_rest(text, close_comma.end())
            if styled is not None:
                return styled
    return _to_styled(text, ((text, False),))


def _lookup_reference_via_lean(
    cleaned: str,
    sources: Sequence[Mapping[str, Any]],
) -> StyledLine | None:
    cards: list[SourceCard] = []
    seen_ids: set[str] = set()
    for idx, source in enumerate(sources):
        raw_source: object = source
        if not isinstance(raw_source, Mapping):
            continue
        if len(cards) >= WIRE_MAX_ELEMENTS:
            return None
        try:
            raw_id = (
                clean_text(source.get("source_id"))
                or clean_text(source.get("id"))
                or clean_text(source.get("short_id"))
                or f"__ref_{idx}"
            )
            if len(raw_id) > WIRE_MAX_STRING_LEN:
                return None
            candidate_id = raw_id
            suffix = idx
            while candidate_id in seen_ids:
                candidate_id = f"{raw_id}__{suffix}"
                if len(candidate_id) > WIRE_MAX_STRING_LEN:
                    return None
                suffix += 1
            raw_id = candidate_id
            cards.append(mapping_to_source_card(source, source_id=raw_id))
            seen_ids.add(raw_id)
        except ValueError:
            continue
    if not cards:
        return None
    try:
        plan = plan_document_lean(tuple(cards), ())
        for entry in render_lean_bibliography(plan):
            if entry.text == cleaned:
                return StyledLine(text=entry.text, runs=entry.runs)
    except (LeanKernelUnavailableError, LeanWireBoundsError, ValueError):
        return None
    return None


def style_reference_line(
    line: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    exact_lookup: Mapping[str, StyledLine] | None = None,
) -> StyledLine:
    """Return a StyledLine with italic runs for a saved Harvard reference string."""
    cleaned = line.strip() if isinstance(line, str) else ""
    if not cleaned:
        return StyledLine(text="", runs=())
    if exact_lookup is not None:
        hit = exact_lookup.get(cleaned)
        if hit is not None:
            return hit
    elif sources:
        lean_hit = _lookup_reference_via_lean(cleaned, sources)
        if lean_hit is not None:
            return lean_hit
    known = _runs_for_known_source(cleaned, sources)
    if known is not None:
        return known
    return runs_for_saved_line(cleaned)
