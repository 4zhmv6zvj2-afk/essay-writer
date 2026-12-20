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
_SOCIAL_PLATFORM_TAIL = re.compile(r"['’]\s++\[[^\]]{1,60}\]")
_SAVED_TITLE_LED_PREFIX = re.compile(
    r"^(?:Directed\s++by\b|\[(?:Film|Podcast|Webinar|Computer\s++program|Mobile\s++app|Large\s++language\s++model|Dataset)\])",
    re.IGNORECASE,
)
_SAVED_TRANSLATED_SUFFIX = re.compile(r"^(.*?\S)\s++(\[[^\]]{1,120}\])$")
_SAVED_UK_ACT_LINE = re.compile(
    r"^([^.]{3,160}\b(?:Act|Ordinance|Regulations?|Order)\s++(?:1[6-9]\d{2}|20\d{2})(?:,\s*+c\.\s*+\d+[A-Za-z]?)?)(?=\.\s++Available\s++at:|\.$)",
    re.IGNORECASE,
)
_SAVED_HK_ORDINANCE_LINE = re.compile(
    r"^([^.]{3,160}?\bOrdinance)\s++(\(Cap\.\s*+\d+[A-Za-z]?\))",
    re.IGNORECASE,
)
_SAVED_EU_REGULATION_LINE = re.compile(
    r"^((?:Regulation|Directive|Decision)\s++\((?:EU|EC|EEC)\)\s++\d{4}/\d{1,5})(?=\s++\[|\.\s++Available\s++at:|\.$)",
    re.IGNORECASE,
)
_SAVED_AU_ACT_LINE = re.compile(
    r"^([^.]{3,160}\b(?:Act|Ordinance|Code|Bill|Law)\s++(?:1[6-9]\d{2}|20\d{2}))(?=\s++\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\))",
    re.IGNORECASE,
)
_SAVED_US_STATUTE_LINE = re.compile(
    r"^([^.,]{3,160})(?=,\s++(?:\d{1,3}\s++U\.S\.C\.|\d{1,3}\s++Stat\.|\d{1,3}\s++C\.F\.R\.|Pub\.\s*+L\.))",
    re.IGNORECASE,
)
_SAVED_AFTER_YEAR_LEGAL_CIT = re.compile(
    r"^,\s++(?:Order\s++No\.\s*+\d+|\d{1,3}\s++(?:U\.S\.C\.|Stat\.|C\.F\.R\.)|Pub\.\s*+L\.|c\.\s*+\d+|Cap\.\s*+\d+)",
    re.IGNORECASE,
)
_SAVED_CASE_TAIL_META = re.compile(
    r"^(?:\s++\[[^\]]{1,120}\])?(?:\s++\(\d{4}[a-z]?\))?\s++",
)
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
    r"^(?:AI-generated\s++|[^.\n]{1,80}\bresponse\s++to\s++)",
    re.IGNORECASE,
)
_DATASET_TAIL_REST = re.compile(
    r"^(?:\s*+\([^)]{1,40}\))?\.\s++(?:Available\s++at:|[A-Z])",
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
        before = rest[max(0, index - 8) : index]
        after_ch = rest[index + 1 : index + 2]
        if _ABBREVIATION_BEFORE.search(before):
            continue
        if before and before[-1].isdigit() and after_ch.isdigit():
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
        raw_source: object = source
        if not isinstance(raw_source, Mapping):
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
        dot_end = _title_break_end(body)
        break_at = _CONTAINER_BREAK.search(body)
        if break_at is not None and (
            dot_end <= 0 or break_at.start() < dot_end or body[break_at.start() - 1] == "."
        ):
            end = break_at.start()
        else:
            end = dot_end if dot_end > 0 else len(body)
        container_part = body[:end]
        if container_part.strip():
            return _to_styled(
                text,
                (
                    (text[: start + lead_end], False),
                    (container_part, True),
                    (body[end:], False),
                ),
            )
    break_at = _CONTAINER_BREAK.search(rest)
    dot_end = _title_break_end(rest)
    if break_at is not None and (
        dot_end <= 0 or break_at.start() < dot_end or rest[break_at.start() - 1] == "."
    ):
        end = break_at.start()
    else:
        end = dot_end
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
    if 0 < first_colon and (first_dot < 0 or first_colon < first_dot):
        return True
    # Standalone TV / title-led publisher tail (e.g. "BBC." or "HBO. Available at: ...")
    if first_dot > 0:
        after_first = rest[first_dot + 1 :].lstrip()
        if not after_first or after_first.casefold().startswith("available at:"):
            return True
    return False


def _find_quoted_prefix_end(text: str) -> int:
    """Return index of closing single quote for a single-quoted prefix, skipping inner apostrophes."""
    if not text or text[0] not in ("'", "\u2018"):
        return -1
    limit = min(len(text), 420)
    for idx in range(2, limit):
        ch = text[idx]
        if ch in ("'", "\u2019"):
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
    """Handle CTR case lines (with or without database, and with inner apostrophes)."""
    q_end = _find_quoted_prefix_end(text)
    if q_end < 2:
        return None
    after_q = text[q_end + 1 :]
    meta_m = _SAVED_CASE_TAIL_META.match(after_q)
    if meta_m is None:
        return None
    tail_start = q_end + 1 + meta_m.end()
    tail = text[tail_start:]
    if _SAVED_CASE_LEGAL_MARKER.search(tail) is None:
        return None
    # Locate the sentence period ending the legal citation (ignoring abbreviations like U.S. / F.3d)
    cit_end = -1
    tail_len = len(tail)
    for dot_m in re.finditer(r"\.", tail):
        pos = dot_m.start()
        if pos + 1 == tail_len or tail[pos + 1] == " ":
            before_dot = tail[max(0, pos - 6) : pos]
            if _CASE_ABBREV_BEFORE_DOT.search(before_dot):
                continue
            cit_end = pos
            break
    if cit_end < 0:
        return _to_styled(text, ((text, False),))
    after_cit = tail[cit_end + 1 :].lstrip()
    if not after_cit or after_cit.casefold().startswith("available at:"):
        return _to_styled(text, ((text, False),))
    # Optional italic database name immediately following the legal citation period
    db_offset = tail_start + cit_end + 1
    ws_len = len(text[db_offset:]) - len(text[db_offset:].lstrip())
    db_start = db_offset + ws_len
    db_rest = text[db_start:]
    db_dot = db_rest.find(".")
    if db_dot > 0:
        db_name = db_rest[:db_dot]
        after_db = db_rest[db_dot + 1 :].lstrip()
        if db_name.strip() and (not after_db or after_db.casefold().startswith("available at:")):
            return _to_styled(
                text,
                (
                    (text[:db_start], False),
                    (db_name, True),
                    (text[db_start + db_dot :], False),
                ),
            )
    return _to_styled(text, ((text, False),))


def runs_for_saved_line(text: str) -> StyledLine:
    """Heuristically split a saved Harvard reference string into roman and italic runs."""
    if not text:
        return StyledLine(text="", runs=())

    # Saved CTR legislation without year parens: UK Act / HK Ordinance / EU Regulation / AU Act / US Statute
    uk_act = _SAVED_UK_ACT_LINE.match(text)
    if uk_act is not None:
        return _to_styled(text, ((uk_act.group(1), True), (text[uk_act.end(1) :], False)))
    hk_ord = _SAVED_HK_ORDINANCE_LINE.match(text)
    if hk_ord is not None:
        return _to_styled(text, ((hk_ord.group(1), True), (text[hk_ord.end(1) :], False)))
    eu_reg = _SAVED_EU_REGULATION_LINE.match(text)
    if eu_reg is not None:
        return _to_styled(text, ((eu_reg.group(1), True), (text[eu_reg.end(1) :], False)))
    au_act = _SAVED_AU_ACT_LINE.match(text)
    if au_act is not None:
        return _to_styled(text, ((au_act.group(1), True), (text[au_act.end(1) :], False)))
    us_stat = _SAVED_US_STATUTE_LINE.match(text)
    if us_stat is not None:
        return _to_styled(text, ((us_stat.group(1), True), (text[us_stat.end(1) :], False)))

    # Saved CTR case with neutral/reporter citation (with or without italic database, apostrophe-safe)
    case_styled = _try_style_saved_ctr_case(text)
    if case_styled is not None:
        return case_styled

    year = _YEAR_PAREN.search(text)
    if year is not None:
        prefix_raw = text[: year.start()]
        prefix = prefix_raw.rstrip()
        after_year = text[year.end() :]

        # Dated legislation with trailing legal citation (e.g. CN Law [translated] (2021), Order No. 91.)
        if (
            prefix
            and not prefix.startswith(("'", "\u2018"))
            and _SAVED_AFTER_YEAR_LEGAL_CIT.match(after_year)
        ):
            return _style_prefix_with_optional_translated(text, prefix)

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

        # CTR title-led film / podcast / webinar: Title [Translated] (2019) Directed by ... / [Film] / [Podcast]
        if prefix and not prefix.startswith(("'", "‘")) and _SAVED_TITLE_LED_PREFIX.match(rest):
            return _style_prefix_with_optional_translated(text, prefix)

        # CTR social media: Author (2024) 'Post text' [X] 14 May. Available at: ... (NO italics!)
        if _is_social_media_rest(rest):
            return _to_styled(text, ((text, False),))

        # CTR 13th G33.1 / G33.3 AI responses & prompts are roman (no italics!)
        if _AI_RESPONSE_REST.match(rest):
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
                after_q_tail = rest[close_end.start() + 1 :]
                if _DATASET_TAIL_REST.match(after_q_tail):
                    return _to_styled(text, ((text, False),))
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
            raw_source: object = source
            if not isinstance(raw_source, Mapping):
                continue
            styled = format_reference(source)
            if styled.text == cleaned:
                return styled
    known = _runs_for_known_source(cleaned, sources)
    if known is not None:
        return known
    return runs_for_saved_line(cleaned)
