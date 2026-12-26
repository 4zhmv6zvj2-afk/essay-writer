"""Citation marker formatting, author-year parsing, and parenthetical relinking for Word import."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.citations.camp_cite_adapter import (
    iter_paren_spans,
    quote_spans,
    strip_possessive_suffix,
)
from essay_writer.citations.writer_markers import (
    parse_markers,
    parse_secondary_citation_clause,
)
from essay_writer.domain.manuscript_codec import is_non_page_locator
from essay_writer.engine.word_import_lookup import (
    CITE_ITEM_TAIL_RE,
    PAGE_TAIL_PAT,
    YEAR_CORE_PAT,
    CitationLookup,
    fold_diacritics,
    normalize_author_key,
)
from essay_writer.engine.word_import_ooxml import has_author_letter
from essay_writer.word.citation_fields import (
    format_secondary_citation_item,
    normalize_secondary_clause,
)
from essay_writer.word.render import sanitize_citation_page

_PAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:pp?\.?\s*)", re.IGNORECASE)
PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*[-–—]\s*")
_TAIL_YEAR_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:[,，،]\s*+|\s++and\s++|\s*+&\s*+|\s++)"
    rf"(?P<year>{YEAR_CORE_PAT})"
    rf"{PAGE_TAIL_PAT}?"
    rf"\s*+$",
    re.IGNORECASE,
)
BARE_YEAR_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<year>{YEAR_CORE_PAT})"
    rf"{PAGE_TAIL_PAT}?\s*+$",
    re.IGNORECASE,
)
_SINGLE_CITE_PREFIX: Final[str] = (
    r"(?:see(?:\s+also|\s+especially|\s+notably)?|but\s+see|compare|cf\.?|e\.g\.?|i\.e\.?|"
    r"for\s+example|for\s+instance|such\s+as|including|notably|especially|citing|"
    r"quoted\s+in|cited\s+in|adapted\s+from|based\s+on|following|"
    r"as\s+(?:noted|argued|discussed|shown|reported)\s+in|as\s+in)"
)
CITE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<prefix>(?:{_SINGLE_CITE_PREFIX}(?:,\s*|\s+))+)",
    re.IGNORECASE,
)
_STRUCTURAL_LABEL_WORDS: Final[frozenset[str]] = frozenset(
    (
        "table figure fig figs chart graph diagram map box panel plate scheme exhibit "
        "appendix annex section sec chapter ch part clause article schedule item row column "
        "col line page pp slide phase stage step tier level model case trial cohort wave "
        "group series dataset version edition scenario corridor zone site ward route "
        "quarter q1 q2 q3 q4 fy h1 h2 year month week day budget census forecast baseline "
        "target round cycle term survey index report study note example"
    ).split()
)
_DATE_MODIFIER_WORDS: Final[frozenset[str]] = frozenset(
    (
        "jan january feb february mar march apr april may jun june jul july aug august "
        "sep sept september oct october nov november dec december spring summer autumn "
        "fall winter early mid late pre post since from until before after during around "
        "circa c in on at by to of the a an and or for as no"
    ).split()
)
_LEGAL_INSTRUMENT_NOUNS: Final[frozenset[str]] = frozenset(
    {
        "act",
        "bill",
        "statute",
        "regulation",
        "directive",
        "treaty",
        "agreement",
        "protocol",
        "convention",
        "charter",
    }
)


def extract_tail_locator(match: re.Match[str]) -> str:
    return (
        match.group("page") or match.group("colon_page") or match.group("non_page") or ""
    ).strip()


def _format_single_page_item(source_id: str, page: str) -> str:
    if PAGE_RANGE_SEP_RE.search(page):
        normalized_range = PAGE_RANGE_SEP_RE.sub("-", page)
        if normalized_range.replace("-", "").isalpha():
            normalized_range = normalized_range.lower()
        return f"@{source_id}, pp. {normalized_range}"
    if page.isalpha():
        page = page.lower()
    return f"@{source_id}, p. {page}"


def format_marker_item(source_id: str, raw_page: str) -> str:
    safe_page = sanitize_citation_page(raw_page)
    if safe_page is None:
        raise ValueError(f"Invalid citation page locator: {raw_page!r}")
    if not safe_page:
        return f"@{source_id}"
    if is_non_page_locator(safe_page):
        normalized_loc = PAGE_RANGE_SEP_RE.sub("-", safe_page)
        return f"@{source_id}, {normalized_loc}"
    page = _PAGE_PREFIX_RE.sub("", safe_page).strip()
    if not page:
        return f"@{source_id}"
    if "," in page:
        pieces = [_PAGE_PREFIX_RE.sub("", seg).strip() for seg in page.split(",")]
        formatted = [_format_single_page_item(source_id, piece) for piece in pieces if piece]
        if formatted:
            return "; ".join(formatted)
        return f"@{source_id}"
    return _format_single_page_item(source_id, page)


def bracket_marker_spans(text: str) -> list[tuple[int, int]]:
    return [(span.start, span.end) for span in parse_markers(text).spans]


def overlaps_any(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(left < end and start < right for left, right in spans)


def apply_non_overlapping_replacements(
    text: str,
    replacements: Sequence[tuple[int, int, str]],
) -> tuple[str, list[tuple[int, int, str]]]:
    if not replacements:
        return text, []
    filtered: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, repl in sorted(replacements, key=lambda item: item[0]):
        if start < last_end:
            continue
        filtered.append((start, end, repl))
        last_end = end
    out = text
    for start, end, repl in reversed(filtered):
        out = out[:start] + repl + out[end:]
    return out, filtered


def _is_non_citation_author_label(author_part: str, lookup: CitationLookup) -> bool:
    """True when ``author_part`` is a structural/date/legal label rather than an author."""
    cleaned = CITE_PREFIX_RE.sub("", author_part.strip()).strip()
    norm = normalize_author_key(cleaned)
    if not norm:
        return True
    if any(norm == known for known in lookup.known_norm_authors):
        return False
    tokens = [t.strip(".,;:()'\"\u2018\u2019") for t in fold_diacritics(cleaned).split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return True
    folded = [t.casefold() for t in tokens]
    if all(t in _DATE_MODIFIER_WORDS or t in _STRUCTURAL_LABEL_WORDS for t in folded):
        return True
    has_num_or_code = any(
        t.isdigit()
        or re.fullmatch(r"[a-z]?\d+[a-z]?(?:\.\d+)*", t, re.IGNORECASE) is not None
        or re.fullmatch(r"\d+(?:st|nd|rd|th)", t, re.IGNORECASE) is not None
        or re.fullmatch(r"(?:q[1-4]|h[12]|fy)\d*", t, re.IGNORECASE) is not None
        for t in folded
    )
    if has_num_or_code and any(
        t in _STRUCTURAL_LABEL_WORDS or t in _DATE_MODIFIER_WORDS for t in folded
    ):
        return True
    if has_num_or_code and all(
        t.isdigit() or t in _STRUCTURAL_LABEL_WORDS or t in _DATE_MODIFIER_WORDS or len(t) == 1
        for t in folded
    ):
        return True
    if (
        len(folded) >= 2
        and folded[0] in _STRUCTURAL_LABEL_WORDS
        and (len(folded[1]) == 1 or folded[1] in {"i", "ii", "iii", "iv", "v", "vi"})
    ):
        return True
    if folded[-1] in _LEGAL_INSTRUMENT_NOUNS:
        return True
    return False


def has_plausible_unrecognized_citation(surface: str, lookup: CitationLookup) -> bool:
    hits = parse_markers(surface).author_year_hits(lookup.marker_sources)
    if not hits:
        return False
    for hit in hits:
        s = hit.strip()
        if s.startswith("(") and s.endswith(")"):
            parts = [p.strip() for p in s[1:-1].split(";") if p.strip()]
            for part in parts:
                if "cited in" in part.casefold() or "quoted in" in part.casefold():
                    return True
                tail = CITE_ITEM_TAIL_RE.search(part)
                if tail is None:
                    continue
                author_part = part[: tail.start()].strip()
                if not _is_non_citation_author_label(author_part, lookup):
                    return True
        else:
            paren_idx = s.rfind("(")
            author_part = s[:paren_idx].strip() if paren_idx > 0 else s
            author_clean, _ = strip_possessive_suffix(author_part)
            if not _is_non_citation_author_label(author_clean, lookup):
                return True
    return False


def parse_author_years_part(candidate: str) -> tuple[str, list[tuple[str, str]]] | None:
    """Peel one or more ``year[, p. N]`` items from the tail of a citation part."""
    working = candidate.strip()
    items_rev: list[tuple[str, str]] = []
    while working:
        m = _TAIL_YEAR_PAGE_RE.search(working)
        if m is None:
            break
        prefix_rem = working[: m.start()].strip()
        if not prefix_rem:
            break
        items_rev.append((m.group("year").strip(), extract_tail_locator(m)))
        working = prefix_rem
    if not items_rev:
        return None
    items_rev.reverse()
    return working, items_rev


def parse_narrative_year_body(inner: str) -> list[tuple[str, str]] | None:
    """Parse ``2022``, ``2022, p. 14``, ``2020, 2022``, ``2020; 2022`` inside narrative parens."""
    cleaned = inner.strip()
    if not cleaned:
        return None
    segments = [seg.strip() for seg in cleaned.split(";") if seg.strip()]
    if not segments:
        return None
    results: list[tuple[str, str]] = []
    for seg in segments:
        bare = BARE_YEAR_PAGE_RE.fullmatch(seg)
        if bare is not None:
            results.append((bare.group("year").strip(), extract_tail_locator(bare)))
            continue
        peeled = parse_author_years_part(seg)
        if peeled is None:
            return None
        first_part, tail_items = peeled
        first_bare = BARE_YEAR_PAGE_RE.fullmatch(first_part)
        if first_bare is None:
            return None
        results.append((first_bare.group("year").strip(), extract_tail_locator(first_bare)))
        results.extend(tail_items)
    return results if results else None


def resolve_author_maybe_the(lookup: CitationLookup, author: str, year: str) -> str | None:
    sid = lookup.resolve(author, year)
    if sid is None and author.casefold().startswith("the "):
        sid = lookup.resolve(author[4:].strip(), year)
    return sid


def _merge_semicolon_secondary_parts(raw_parts: list[str]) -> list[str]:
    merged: list[str] = []
    for part in raw_parts:
        if (
            merged
            and re.match(r"^(?:as\s+)?(?:cited|quoted)\s+in\s+", part, re.IGNORECASE) is not None
        ):
            merged[-1] = f"{merged[-1]}, {part}"
        else:
            merged.append(part)
    return merged


def relink_parenthetical_citations(
    text: str,
    lookup: CitationLookup,
) -> tuple[str, int, list[str]]:
    q_spans = quote_spans(text)
    marker_spans = bracket_marker_spans(text)
    relinked = 0
    unrecognized: list[str] = []

    replacements: list[tuple[int, int, str]] = []
    for start, end, raw_inner in iter_paren_spans(text):
        if overlaps_any(q_spans, start, end) or overlaps_any(marker_spans, start, end):
            continue
        inner = raw_inner.strip()
        if not inner:
            continue
        raw_parts = _merge_semicolon_secondary_parts(
            [part.strip() for part in inner.split(";") if part.strip()]
        )
        if not raw_parts:
            continue

        resolved_markers: list[str] = []
        unresolved_parts: list[str] = []
        saw_any_citation = False
        last_author_part: str | None = None

        for part in raw_parts:
            pref_match = CITE_PREFIX_RE.match(part)
            prefix_text = pref_match.group("prefix") if pref_match is not None else ""
            candidate = part[len(prefix_text) :].strip() if prefix_text else part
            sec_candidate = normalize_secondary_clause(candidate)
            secondary = parse_secondary_citation_clause(sec_candidate, include_locator=True)
            if secondary is not None:
                primary_author, primary_year, primary_locator, sec_tail = secondary
                sec_match = CITE_ITEM_TAIL_RE.search(sec_tail)
                if sec_match is not None:
                    sec_author = sec_tail[: sec_match.start()].strip()
                    sec_year = sec_match.group("year").strip()
                    sec_page = extract_tail_locator(sec_match)
                    if sec_author and (
                        has_author_letter(sec_author) or sec_author.startswith(("@", "u/", "r/"))
                    ):
                        saw_any_citation = True
                        last_author_part = None
                        sid = resolve_author_maybe_the(lookup, sec_author, sec_year)
                        if sid is not None:
                            resolved_markers.append(
                                format_secondary_citation_item(
                                    primary_author,
                                    primary_year,
                                    primary_locator,
                                    format_marker_item(sid, sec_page),
                                )
                            )
                            continue
                        unresolved_parts.append(part)
                        continue

            bare_year = BARE_YEAR_PAGE_RE.fullmatch(candidate)
            if bare_year is not None and last_author_part is not None and not prefix_text:
                saw_any_citation = True
                yr = bare_year.group("year").strip()
                pg = extract_tail_locator(bare_year)
                sid = resolve_author_maybe_the(lookup, last_author_part, yr)
                if sid is not None:
                    resolved_markers.append(format_marker_item(sid, pg))
                else:
                    unresolved_parts.append(f"{last_author_part}, {candidate}")
                continue

            parsed = parse_author_years_part(candidate)
            if parsed is None:
                loc_m = re.search(rf"{PAGE_TAIL_PAT}\s*+$", candidate, re.IGNORECASE)
                if loc_m is not None:
                    cand_title = candidate[: loc_m.start()].strip()
                    cand_loc = extract_tail_locator(loc_m)
                else:
                    cand_title = candidate
                    cand_loc = ""
                title_sid = lookup.resolve_title_only(cand_title) if cand_title else None
                if title_sid is not None:
                    saw_any_citation = True
                    last_author_part = None
                    resolved_markers.append(format_marker_item(title_sid, cand_loc))
                    continue
                last_author_part = None
                unresolved_parts.append(part)
                continue
            author_part, year_pages = parsed
            if not author_part or not (
                has_author_letter(author_part) or author_part.startswith(("@", "u/", "r/"))
            ):
                last_author_part = None
                unresolved_parts.append(part)
                continue

            part_resolved: list[str] = []
            part_unresolved: list[str] = []
            for yr, pg in year_pages:
                sid = resolve_author_maybe_the(lookup, author_part, yr)
                if sid is not None:
                    part_resolved.append(format_marker_item(sid, pg))
                else:
                    if pg and is_non_page_locator(pg):
                        page_sfx = f", {pg}"
                    elif pg and PAGE_RANGE_SEP_RE.search(pg) is None and "," not in pg:
                        page_sfx = f", p. {pg}"
                    elif pg:
                        page_sfx = f", pp. {pg}"
                    else:
                        page_sfx = ""
                    part_unresolved.append(f"{yr}{page_sfx}")

            if part_resolved:
                saw_any_citation = True
                last_author_part = author_part
                resolved_markers.extend(part_resolved)
                if part_unresolved:
                    unresolved_parts.append(f"{author_part}, {', '.join(part_unresolved)}")
            else:
                last_author_part = None
                if not _is_non_citation_author_label(author_part, lookup):
                    saw_any_citation = True
                unresolved_parts.append(part)

        if not saw_any_citation:
            continue

        if resolved_markers and not unresolved_parts:
            replacements.append((start, end, "[" + "; ".join(resolved_markers) + "]"))
            relinked += len(resolved_markers)
        elif resolved_markers and unresolved_parts:
            kept = "(" + "; ".join(unresolved_parts) + ")"
            replacements.append((start, end, "[" + "; ".join(resolved_markers) + "] " + kept))
            relinked += len(resolved_markers)
            if has_plausible_unrecognized_citation(kept, lookup):
                unrecognized.append(kept)
        else:
            full_surface = text[start:end]
            if has_plausible_unrecognized_citation(full_surface, lookup):
                unrecognized.append(full_surface)

    out, _ = apply_non_overlapping_replacements(text, replacements)
    return out, relinked, unrecognized
