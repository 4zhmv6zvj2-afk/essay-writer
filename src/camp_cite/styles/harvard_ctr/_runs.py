"""Italic/roman run styling for pre-existing or saved Harvard reference lines."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.model import TextRun
from camp_cite.styles.harvard_ctr._format import (
    StyledLine,
    format_reference,
    italicize_et_al_runs,
    split_chapter_container,
)

_YEAR_PAREN = re.compile(
    r"\((?:\d{4}[a-z]?|no date(?:\s+[a-z])?|n\.d\.(?:\s+[a-z])?)\)",
    re.IGNORECASE,
)
_CLOSE_QUOTE_COMMA = re.compile(r"['’],\s+")
_CLOSE_QUOTE_END = re.compile(r"['’](?=\s*(?:\.|$))")
_REVIEW_SUBTITLE = re.compile(r"\.\s+[Aa] review\b")
_CONTAINER_BREAK = re.compile(
    r",\s++(?=Season\b|Episode\b|pp?\.|\d|\()",
    re.IGNORECASE,
)
_ANON_PERIODICAL_DETAIL = re.compile(
    r"^(?:pp?\.|\d|article\s|available\s+at:|\[preprint\])",
    re.IGNORECASE,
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
_SOCIAL_PLATFORM_BRACKET = re.compile(
    r"^['‘][^'’]{1,400}['’]\s++\[[^\]]{1,60}\]",
)
_SAVED_FILM_PREFIX = re.compile(r"^Directed\s++by\b", re.IGNORECASE)
_SAVED_UK_ACT_LINE = re.compile(
    r"^([^.]{3,160}\b(?:Act|Ordinance|Regulations?|Order)\s++(?:1[6-9]\d{2}|20\d{2})(?:,\s*+c\.\s*+\d+[A-Za-z]?)?)(?=\.\s++Available\s++at:|\.$)",
    re.IGNORECASE,
)
_SAVED_HK_ORDINANCE_LINE = re.compile(
    r"^([^.]{3,160}?\bOrdinance)\s++(\(Cap\.\s*+\d+[A-Za-z]?\))",
    re.IGNORECASE,
)
_SAVED_EU_REGULATION_LINE = re.compile(
    r"^(Regulation\s++\((?:EU|EC|EEC)\)\s++\d{4}/\d{1,5})(?=\.\s++Available\s++at:|\.$)",
    re.IGNORECASE,
)
_SAVED_CASE_NEUTRAL_DB = re.compile(
    r"^(['‘][^'’]{2,200}['’](?:\s++\[[^\]]{1,120}\])?(?:\s++\(\d{4}[a-z]?\))?\s++"
    r"[^.]{0,120}(?:\[(?:1[89]\d{2}|20\d{2})\]|（(?:1[89]\d{2}|20\d{2})）|\b(?:UKSC|UKHL|EWCA|EWHC|UKUT|UKPC|HKCFA|HKCFAR|HKCA|HKCFI|HCA|FCA|U\.S\.|ECLI:EU:)\b)[^.]{0,120}\.\s++)"
    r"([^.]{2,120})(?=\.\s++Available\s++at:|\.$)",
)
_SAVED_VERSION_OR_BRACKET_TAIL = re.compile(
    r"(?:\(Version\s++[^)]{1,40}\)|\[(?:Computer\s++program|Mobile\s++app|Large\s++language\s++model|Generative\s++AI[^\]]{0,30}|Dataset|Podcast|Webinar|Film)\])",
    re.IGNORECASE,
)


def _to_styled(text: str, parts: Sequence[tuple[str, bool]]) -> StyledLine:
    raw_runs = tuple(TextRun(piece, italic=italic) for piece, italic in parts if piece)
    runs = italicize_et_al_runs(raw_runs)
    return StyledLine(text=text, runs=runs)


def _title_break_end(rest: str) -> int:
    preprint_pos = -1
    if "preprint]" in rest.casefold():
        preprint = _PREPRINT_TAG.search(rest)
        if preprint is not None and preprint.start() > 0 and rest[preprint.start() - 1].isspace():
            pos = preprint.start()
            while pos > 0 and rest[pos - 1].isspace():
                pos -= 1
            preprint_pos = pos
    bracket_pos = -1
    if "(" in rest or "[" in rest:
        bracket_match = _SAVED_VERSION_OR_BRACKET_TAIL.search(rest)
        if (
            bracket_match is not None
            and bracket_match.start() > 0
            and rest[bracket_match.start() - 1].isspace()
        ):
            pos = bracket_match.start()
            while pos > 0 and rest[pos - 1].isspace():
                pos -= 1
            bracket_pos = pos
    earliest_tag = (
        min(p for p in (preprint_pos, bracket_pos) if p > 0)
        if (preprint_pos > 0 or bracket_pos > 0)
        else -1
    )
    for match in _TITLE_MARK.finditer(rest):
        index = match.start()
        if 0 < earliest_tag < index:
            return earliest_tag
        mark = match.group(0)
        if mark in "!?":
            return index + 1
        before = rest[:index]
        after = rest[index + 1 :]
        if _ABBREVIATION_BEFORE.search(before):
            continue
        if before.endswith(tuple("0123456789")) and after[:1].isdigit():
            continue
        return index
    if earliest_tag > 0:
        return earliest_tag
    return -1


def mark_span(line: str, span: str) -> StyledLine | None:
    """Return a ``StyledLine`` italicizing the first case-insensitive match of ``span``."""
    if not span.strip():
        return None
    match = re.search(re.escape(span), line, flags=re.IGNORECASE)
    if match is None:
        return None
    return _to_styled(
        line,
        (
            (line[: match.start()], False),
            (line[match.start() : match.end()], True),
            (line[match.end() :], False),
        ),
    )


def _extend_review_subtitle(rest: str, end: int) -> int:
    match = _REVIEW_SUBTITLE.match(rest[end:])
    if match is None:
        return end
    return end + match.end()


def _runs_for_known_source(
    line: str,
    sources: Sequence[Mapping[str, Any]],
) -> StyledLine | None:
    folded = line.casefold()
    chosen = ""
    score = -1
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        title = str(source.get("title") or "").strip()
        raw_container = str(source.get("container") or "").strip()
        _prefix, container = split_chapter_container(raw_container) if raw_container else ("", "")
        if title and title.casefold() not in folded:
            continue
        if container and container.casefold() in folded:
            span = container
            rank = len(title) + 1
        elif title and not container:
            span = title
            rank = len(title)
        else:
            continue
        if rank > score:
            chosen = span
            score = rank
    if not chosen:
        return None
    return mark_span(line, chosen)


def _style_container_rest(text: str, start: int) -> StyledLine | None:
    rest = text[start:]
    if _CHAPTER_LEAD.match(rest):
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
    break_at = _CONTAINER_BREAK.search(rest)
    end = break_at.start() if break_at else _title_break_end(rest)
    if end < 0:
        end = len(rest)
    journal = rest[:end]
    if journal.strip():
        return _to_styled(
            text,
            (
                (text[:start], False),
                (journal, True),
                (rest[end:], False),
            ),
        )
    return None


def _looks_like_post_title_metadata(rest: str) -> bool:
    if not rest:
        return True
    if _POST_TITLE_REST.match(rest):
        return True
    first_dot = rest.find(".")
    first_colon = rest.find(":")
    return 0 < first_colon and (first_dot < 0 or first_colon < first_dot)


def runs_for_saved_line(text: str) -> StyledLine:
    """Heuristically split a saved Harvard reference string into roman and italic runs."""
    if not text:
        return StyledLine(text="", runs=())

    # Saved CTR legislation without year parens: UK Act / HK Ordinance / EU Regulation
    uk_act = _SAVED_UK_ACT_LINE.match(text)
    if uk_act is not None:
        return _to_styled(text, ((uk_act.group(1), True), (text[uk_act.end(1) :], False)))
    hk_ord = _SAVED_HK_ORDINANCE_LINE.match(text)
    if hk_ord is not None:
        return _to_styled(text, ((hk_ord.group(1), True), (text[hk_ord.end(1) :], False)))
    eu_reg = _SAVED_EU_REGULATION_LINE.match(text)
    if eu_reg is not None:
        return _to_styled(text, ((eu_reg.group(1), True), (text[eu_reg.end(1) :], False)))

    # Saved CTR case with neutral citation + italic database: 'Case' [2019] UKSC 41. *BAILII*.
    case_db = _SAVED_CASE_NEUTRAL_DB.match(text)
    if case_db is not None and not case_db.group(2).casefold().startswith("available at:"):
        return _to_styled(
            text,
            (
                (case_db.group(1), False),
                (case_db.group(2), True),
                (text[case_db.end(2) :], False),
            ),
        )

    year = _YEAR_PAREN.search(text)
    if year is not None:
        prefix_raw = text[: year.start()]
        prefix = prefix_raw.rstrip()
        after_year = text[year.end() :]

        # Anonymous quoted article or CTR case law: 'Title' (2024), Journal / 'Case' (2018) Law Report
        if prefix.startswith(("'", "‘")) and prefix.endswith(("'", "’")):
            comma_match = re.match(r",\s++", after_year)
            if comma_match is not None:
                styled = _style_container_rest(text, year.end() + comma_match.end())
                if styled is not None:
                    return styled
            # CTR case: 'Case Name' (2018) *Law Report*, vol, pages.
            space_match = re.match(r"\s++", after_year)
            if space_match is not None:
                tail = after_year[space_match.end() :]
                if not tail.casefold().startswith("available at:"):
                    styled = _style_container_rest(text, year.end() + space_match.end())
                    if styled is not None:
                        return styled

        has_dot = after_year.startswith(".")
        body_offset = year.end() + (1 if has_dot else 0)
        ws_len = len(text[body_offset:]) - len(text[body_offset:].lstrip())
        start = body_offset + ws_len
        rest = text[start:]

        # CTR film: Title (2019) Directed by B. Joon-ho [Film]. ...
        if prefix and not prefix.startswith(("'", "‘")) and _SAVED_FILM_PREFIX.match(rest):
            return _to_styled(text, ((prefix, True), (text[len(prefix) :], False)))

        # CTR social media: Author (2024) 'Post text' [X] 14 May. Available at: ... (NO italics!)
        if _SOCIAL_PLATFORM_BRACKET.match(rest):
            return _to_styled(text, ((text, False),))

        # Quoted article or chapter after (year)
        if rest.startswith(("'", "‘")):
            close_comma = _CLOSE_QUOTE_COMMA.search(rest, 1)
            if close_comma is not None:
                after_quote_start = start + close_comma.end()
                after_quote = text[after_quote_start:]
                if prefix and _ANON_PERIODICAL_DETAIL.match(after_quote):
                    return _to_styled(
                        text,
                        (
                            (prefix, True),
                            (text[len(prefix) :], False),
                        ),
                    )
                styled = _style_container_rest(text, after_quote_start)
                if styled is not None:
                    return styled
            close_end = _CLOSE_QUOTE_END.search(rest, 1)
            if close_end is not None:
                inner = rest[1 : close_end.start()]
                if inner.strip():
                    return _to_styled(
                        text,
                        (
                            (text[: start + 1], False),
                            (inner, True),
                            (text[start + close_end.start() :], False),
                        ),
                    )
            return _to_styled(text, ((text, False),))

        # Anonymous book: Title (2020). Oxford: OUP. / Title (no date).
        if (
            prefix
            and not prefix.startswith(("'", "‘"))
            and (
                not rest
                or (
                    has_dot
                    and not _AUTHOR_PREFIX_END.search(prefix)
                    and _looks_like_post_title_metadata(rest)
                )
            )
        ):
            return _to_styled(
                text,
                (
                    (prefix, True),
                    (text[len(prefix) :], False),
                ),
            )

        # Standard book / report / webpage title after (year)
        if rest:
            end = _title_break_end(rest)
            if end > 0:
                end = _extend_review_subtitle(rest, end)
                return _to_styled(
                    text,
                    (
                        (text[:start], False),
                        (rest[:end], True),
                        (rest[end:], False),
                    ),
                )

    # Fallback for quoted article lines without a year token
    if text.startswith(("'", "‘")):
        close_comma = _CLOSE_QUOTE_COMMA.search(text, 1)
        if close_comma is not None:
            styled = _style_container_rest(text, close_comma.end())
            if styled is not None:
                return styled
    return _to_styled(text, ((text, False),))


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
    else:
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            styled = format_reference(source)
            if styled.text == cleaned:
                return styled
    known = _runs_for_known_source(cleaned, sources)
    if known is not None:
        return known
    return runs_for_saved_line(cleaned)
