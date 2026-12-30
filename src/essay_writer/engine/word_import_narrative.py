"""Narrative citation relinking and paragraph relink pipeline for Word import."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.citations.camp_cite_adapter import (
    clause_floor_before,
    iter_paren_spans,
    quote_spans,
    strip_possessive_suffix,
)
from essay_writer.citations.writer_markers import (
    parse_markers,
    parse_secondary_citation_clause,
)
from essay_writer.domain.manuscript_codec import NON_PAGE_LOCATOR_PAT
from essay_writer.domain.text_norm import strip_zero_width
from essay_writer.engine.word_import_lookup import (
    BARE_GEN_SUFFIX_RE,
    CITE_ITEM_TAIL_RE,
    PAGE_SPAN_CORE,
    TRAILING_ORG_BRACKET_ACRONYM_RE,
    YEAR_CORE_PAT,
    CitationLookup,
    is_corporate_author,
)
from essay_writer.engine.word_import_ooxml import (
    author_candidate_starts,
    has_author_letter,
    is_author_lead_char,
)
from essay_writer.engine.word_import_relink import (
    apply_non_overlapping_replacements,
    bracket_marker_spans,
    extract_tail_locator,
    format_marker_item,
    has_plausible_unrecognized_citation,
    overlaps_any,
    parse_author_years_part,
    parse_narrative_year_body,
    relink_parenthetical_citations,
    resolve_author_maybe_the,
)
from essay_writer.research.sources import is_surname_particle
from essay_writer.word.citation_fields import format_secondary_citation_item

_NARRATIVE_SECONDARY_INNER_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<primary_year>{YEAR_CORE_PAT})"
    rf"(?:,\s*+(?P<primary_loc>pp?\.?\s*+{PAGE_SPAN_CORE}|{NON_PAGE_LOCATOR_PAT}))?"
    rf"\s*[,;]\s*(?:as\s+)?(?:cited|quoted)\s+in\s+(?P<sec_tail>.+)$",
    re.IGNORECASE,
)
_OUTSIDE_CITED_IN_RE: Final[re.Pattern[str]] = re.compile(
    rf"\(\s*(?P<primary_year>{YEAR_CORE_PAT})\s*\)\s*+,?\s*+(?:as\s++)?(?:cited|quoted)\s+in\s+"
    rf"(?P<sec_author>[^()\n]{{2,140}}?)\s*\(\s*(?P<sec_year>{YEAR_CORE_PAT})"
    rf"(?:,\s*+pp?\.?\s*+(?P<sec_page>{PAGE_SPAN_CORE})"
    rf"|:\s*+(?P<sec_colon_page>\d{{1,6}}(?:\s*+[-–—]\s*+\d{{1,6}})?)"
    rf"|,\s*+(?P<sec_non_page>{NON_PAGE_LOCATOR_PAT}))?\s*\)",
    re.IGNORECASE,
)
_NARRATIVE_PARTICIPLE_ADVERB_EXCLUSIONS: Final[frozenset[str]] = frozenset(
    (
        "building drawing citing quoting relying extending adapting expanding applying "
        "evaluating critiquing reviewing summarizing summarising echoing challenging "
        "supporting refuting confirming contrasting comparing revisiting "
        "importantly crucially significantly historically empirically theoretically "
        "interestingly surprisingly remarkably specifically particularly essentially "
        "fundamentally originally initially previously meanwhile overall alternatively "
        "generally typically traditionally famously seminally"
    ).split()
)
_NARRATIVE_PREP_AFTER_PARTICIPLE: Final[frozenset[str]] = frozenset(
    {
        "on",
        "upon",
        "from",
        "off",
        "into",
        "onto",
        "with",
        "without",
        "through",
        "across",
        "against",
        "toward",
        "towards",
        "around",
        "about",
        "over",
        "under",
        "between",
        "beyond",
    }
)
_PROSE_LEAD_STOPWORDS: Final[frozenset[str]] = frozenset(
    (
        "a an the and or nor but yet so as at by for from in into of on onto per through "
        "to until upon with within without since during after before while when where "
        "although though because despite whereas however moreover furthermore indeed notably "
        "especially similarly likewise conversely earlier later recently following according "
        "see cf e.g. i.e. both each every many most some such this that these those"
    ).split()
)


def _is_initial_like_token(tok: str) -> bool:
    cleaned = tok.strip(".,;:")
    return bool(cleaned) and len(cleaned) <= 3 and all(ch.isupper() or ch == "." for ch in cleaned)


def _match_narrative_primary_author(
    clause_before: str, primary_year: str
) -> tuple[int, str] | None:
    """Find the primary author phrase immediately before ``(Year, cited in ...)``."""
    stripped_right = clause_before.rstrip()
    if not stripped_right:
        return None
    token_starts = [m.start() for m in re.finditer(r"\S+", stripped_right)]
    if not token_starts:
        return None
    for pos in token_starts[-8:]:
        raw_phrase = stripped_right[pos:].strip()
        if not raw_phrase:
            continue
        words = raw_phrase.split()
        first_clean = words[0].strip(".,;:'\"\u2018\u2019").casefold()
        if first_clean in _NARRATIVE_PARTICIPLE_ADVERB_EXCLUSIONS:
            continue
        if (
            len(words) >= 2
            and first_clean.endswith("ing")
            and words[1].strip(".,;:").casefold() in _NARRATIVE_PREP_AFTER_PARTICIPLE
        ):
            continue
        if words[0].endswith(",") and len(words) >= 2:
            phrase_low = raw_phrase.casefold()
            has_conj = " and " in phrase_low or " & " in phrase_low or "et al" in phrase_low
            second_clean = words[1].strip(".,;:")
            if (
                not has_conj
                and not _is_initial_like_token(words[1])
                and BARE_GEN_SUFFIX_RE.fullmatch(second_clean) is None
            ):
                continue
        if first_clean in _PROSE_LEAD_STOPWORDS and not is_corporate_author(raw_phrase):
            continue
        if (
            not is_author_lead_char(raw_phrase[0])
            and not raw_phrase.startswith(("'", "\u2018", "@", "u/", "r/"))
            and not is_surname_particle(words[0])
        ):
            continue
        cand, _ = strip_possessive_suffix(raw_phrase)
        if not cand:
            continue
        if parse_secondary_citation_clause(f"{cand}, {primary_year}, cited in @S1") is not None:
            return pos, cand
    return None


def _relink_narrative_secondary_citations(
    text: str,
    lookup: CitationLookup,
) -> tuple[str, int, list[str]]:
    q_spans = quote_spans(text)
    marker_spans = bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []
    unrecognized: list[str] = []

    for p_start, p_end, raw_inner in iter_paren_spans(text):
        if overlaps_any(q_spans, p_start, p_end) or overlaps_any(marker_spans, p_start, p_end):
            continue
        inner = raw_inner.strip()
        sec_match = _NARRATIVE_SECONDARY_INNER_RE.match(inner)
        if sec_match is None:
            continue

        clause_floor = clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        primary_year = sec_match.group("primary_year").strip()
        matched_primary = _match_narrative_primary_author(clause_before, primary_year)
        if matched_primary is None:
            continue

        rel_start, primary_author = matched_primary
        abs_start = clause_floor + rel_start
        if overlaps_any(q_spans, abs_start, p_end) or overlaps_any(marker_spans, abs_start, p_end):
            continue

        sec_tail = sec_match.group("sec_tail").strip()
        tail_match = CITE_ITEM_TAIL_RE.search(sec_tail)
        if tail_match is None:
            unrecognized.append(f"{primary_author} ({inner})")
            continue
        sec_author = sec_tail[: tail_match.start()].strip()
        sec_year = tail_match.group("year").strip()
        sec_page = extract_tail_locator(tail_match)
        if not sec_author or not has_author_letter(sec_author):
            unrecognized.append(f"{primary_author} ({inner})")
            continue

        sid = resolve_author_maybe_the(lookup, sec_author, sec_year)
        if sid is None:
            unrecognized.append(f"{primary_author} ({inner})")
            continue

        primary_loc = (sec_match.group("primary_loc") or "").strip()
        marker = (
            "["
            + format_secondary_citation_item(
                primary_author, primary_year, primary_loc, format_marker_item(sid, sec_page)
            )
            + "]"
        )
        replacements.append((abs_start, p_end, marker))

    for out_m in _OUTSIDE_CITED_IN_RE.finditer(text):
        m_start, m_end = out_m.span()
        if overlaps_any(q_spans, m_start, m_end) or overlaps_any(marker_spans, m_start, m_end):
            continue
        clause_floor = clause_floor_before(text, m_start)
        clause_before = text[clause_floor:m_start]
        primary_year = out_m.group("primary_year").strip()
        matched_primary = _match_narrative_primary_author(clause_before, primary_year)
        if matched_primary is None:
            continue
        rel_start, primary_author = matched_primary
        abs_start = clause_floor + rel_start
        if overlaps_any(q_spans, abs_start, m_end) or overlaps_any(marker_spans, abs_start, m_end):
            continue
        sec_author = out_m.group("sec_author").strip()
        sec_year = out_m.group("sec_year").strip()
        sec_page = (
            out_m.group("sec_page")
            or out_m.group("sec_colon_page")
            or out_m.group("sec_non_page")
            or ""
        ).strip()
        sid = resolve_author_maybe_the(lookup, sec_author, sec_year)
        if sid is None:
            unrecognized.append(text[abs_start:m_end])
            continue
        marker = f"[{primary_author}, {primary_year}, cited in {format_marker_item(sid, sec_page)}]"
        replacements.append((abs_start, m_end, marker))

    out, filtered = apply_non_overlapping_replacements(text, replacements)
    return out, len(filtered), unrecognized


def _match_preceding_author(
    clause_before: str,
    years: Sequence[str],
    lookup: CitationLookup,
) -> tuple[int, tuple[str, ...], bool] | None:
    """Find the longest trailing author phrase in ``clause_before`` resolving all ``years``."""
    stripped_right = clause_before.rstrip()
    if not stripped_right or not years:
        return None

    candidate_starts = author_candidate_starts(stripped_right)
    if not candidate_starts:
        return None

    for pos in candidate_starts:
        phrase = stripped_right[pos:].strip()
        if not phrase:
            continue
        first_tok = phrase.split()[0]
        if (
            not is_author_lead_char(phrase[0])
            and not phrase.startswith(("'", "\u2018", "@", "u/", "r/"))
            and not is_surname_particle(first_tok)
        ):
            continue
        clean_phrase, is_possessive = strip_possessive_suffix(phrase)
        if not clean_phrase:
            continue
        resolved_ids: list[str] = []
        for yr in years:
            sid = lookup.resolve(clean_phrase, yr)
            if sid is None:
                resolved_ids = []
                break
            resolved_ids.append(sid)
        if resolved_ids:
            return pos, tuple(resolved_ids), is_possessive
    return None


def _relink_narrative_citations(
    text: str,
    lookup: CitationLookup,
) -> tuple[str, int]:
    q_spans = quote_spans(text)
    marker_spans = bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []
    relinked_count = 0

    for p_start, p_end, inner in iter_paren_spans(text, max_inner=120):
        if overlaps_any(q_spans, p_start, p_end) or overlaps_any(marker_spans, p_start, p_end):
            continue
        year_pages = parse_narrative_year_body(inner)
        if year_pages is None:
            continue

        clause_floor = clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        matched = _match_preceding_author(clause_before, [yr for yr, _ in year_pages], lookup)
        if matched is None:
            continue

        rel_author_start, sids, is_possessive = matched
        abs_author_start = clause_floor + rel_author_start
        if overlaps_any(q_spans, abs_author_start, p_end) or overlaps_any(
            marker_spans, abs_author_start, p_end
        ):
            continue

        if len(year_pages) == 1 and not year_pages[0][1] and not is_possessive:
            replacements.append((abs_author_start, p_end, f"@{sids[0]}"))
        else:
            formatted = [
                format_marker_item(sid, pg) for sid, (_, pg) in zip(sids, year_pages, strict=True)
            ]
            author_slice = text[abs_author_start:p_start]
            trimmed_author = author_slice.rstrip()
            bracket_abbr = (
                TRAILING_ORG_BRACKET_ACRONYM_RE.search(
                    trimmed_author, max(0, len(trimmed_author) - 24)
                )
                if trimmed_author.endswith("]")
                else None
            )
            replace_start = (
                abs_author_start + bracket_abbr.start()
                if bracket_abbr is not None and not is_possessive
                else p_start
            )
            replacements.append((replace_start, p_end, "[" + "; ".join(formatted) + "]"))
        relinked_count += len(sids)

    out, filtered = apply_non_overlapping_replacements(text, replacements)
    if len(filtered) != len(replacements):
        relinked_count = sum(max(1, repl.count("@S")) for _, _, repl in filtered)
    return out, relinked_count


def _relink_narrative_group_first_mentions(
    text: str,
    lookup: CitationLookup,
) -> tuple[str, int]:
    """Re-link first-mention narrative group citations like ``World Health Organization (WHO, 2023)`` or ``Australian Bureau of Statistics (ABS 2005)``."""
    q_spans = quote_spans(text)
    marker_spans = bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []

    for p_start, p_end, raw_inner in iter_paren_spans(text, max_inner=120):
        if overlaps_any(q_spans, p_start, p_end) or overlaps_any(marker_spans, p_start, p_end):
            continue
        inner = raw_inner.strip()
        if ";" in inner or "cited" in inner.casefold():
            continue
        parsed = parse_author_years_part(inner)
        if parsed is None:
            continue
        abbr_part, year_pages = parsed
        if len(year_pages) != 1 or not abbr_part:
            continue
        yr, pg = year_pages[0]
        abbr_sid = resolve_author_maybe_the(lookup, abbr_part, yr)
        if abbr_sid is None:
            continue

        clause_floor = clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        matched = _match_preceding_author(clause_before, [yr], lookup)
        if matched is None:
            continue
        rel_start, sids, is_possessive = matched
        if len(sids) != 1 or sids[0] != abbr_sid:
            continue
        abs_start = clause_floor + rel_start
        if overlaps_any(q_spans, abs_start, p_end) or overlaps_any(marker_spans, abs_start, p_end):
            continue
        if not pg and not is_possessive:
            replacements.append((abs_start, p_end, f"@{abbr_sid}"))
        else:
            replacements.append((p_start, p_end, f"[{format_marker_item(abbr_sid, pg)}]"))

    out, filtered = apply_non_overlapping_replacements(text, replacements)
    return out, len(filtered)


_INLINE_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"[\r\n]+")


def relink_paragraph_citations(
    text: str,
    lookup: CitationLookup,
) -> tuple[str, int, list[str]]:
    clean_text = _INLINE_BREAK_RE.sub(" ", strip_zero_width(text))
    step0, relinked_narr_sec, unrec_sec = _relink_narrative_secondary_citations(clean_text, lookup)
    step0b, relinked_group_first = _relink_narrative_group_first_mentions(step0, lookup)
    step1, relinked_paren, unrecognized = relink_parenthetical_citations(step0b, lookup)
    step2, relinked_narr = _relink_narrative_citations(step1, lookup)

    for hit in unrec_sec:
        if hit not in unrecognized:
            unrecognized.append(hit)

    q_spans = quote_spans(step2)
    masked_quotes = list(step2)
    for left, right in q_spans:
        for idx in range(left, right):
            masked_quotes[idx] = " "
    remaining_hits = parse_markers("".join(masked_quotes)).author_year_hits(lookup.marker_sources)
    for hit in remaining_hits:
        if hit not in unrecognized and has_plausible_unrecognized_citation(hit, lookup):
            unrecognized.append(hit)

    return (
        step2,
        relinked_narr_sec + relinked_group_first + relinked_paren + relinked_narr,
        unrecognized,
    )
