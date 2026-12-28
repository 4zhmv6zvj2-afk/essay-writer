"""Pure-stdlib citation/reference parsing, splitting, formatting, and matching helpers for check()."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite._audit_helpers import etal_italic_state_in_runs, runs_have_title_italics
from camp_cite._engine_convert_detect import is_quoted_roman_case_line
from camp_cite.coerce import strip_control_and_bidi
from camp_cite.docx_io import DocxParagraph, is_appendix_stop_line, is_reference_heading_line
from camp_cite.model import CheckIssue, TextRun
from camp_cite.names import is_organisation_name
from camp_cite.registry import get_style, list_styles
from camp_cite.styles._parse_common import (
    _CITATION_PREFIX_RE,
    _JURIS_TAIL_PAREN_RE,
    PAGE_SPAN_PATTERN,
    extract_narrative_author_span,
    find_double_quoted_spans,
    is_plausible_author_phrase,
    is_strictly_inside_quotes,
    iter_balanced_paren_spans,
    lead_author_key,
    looks_like_legal_reference_line,
    org_acronym,
)
from camp_cite.styles._parse_common import _SECONDARY_CONNECTOR_RE as _SECONDARY_IN_RE
from camp_cite.styles._parse_common import _YEAR_CORE_RE as _YEAR_TOKEN_RE
from camp_cite.styles._parse_common import normalize_year_token as _shared_normalize_year_token
from camp_cite.styles.base import (
    _TRAILING_COURT_YEAR_RE,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    ReferenceAuthorYearSplit,
    StylePlugin,
)

_PAGE_PINPOINT_RE: Final[re.Pattern[str]] = re.compile(
    rf"\b(pp?\.\s*+{PAGE_SPAN_PATTERN})", re.IGNORECASE
)
_DOUBLE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r",,|(?<!\.)\.\.(?!\.)|,\s*+\)|\(\s*+,")
_NARRATIVE_YEAR_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?P<abbr>[A-Z][A-Z0-9&.\-]{1,15}),\s*+)?"
    r"(?P<year>(?:(?:(?i:ca\.)\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?|(?i:n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?))"
    r"(?![A-Za-z0-9])",
)
_STATUTE_TAIL_LOCATOR_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:§{1,2}|ss?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?|paras?\.|pp?\.)\s*+[\w.\-–—()]+$",
    re.IGNORECASE,
)
_LEGAL_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[\[\(（]\s*+(1[5-9]\d{2}|20\d{2})\s*+[\]\)）]|:(1[5-9]\d{2}|20\d{2}):|\b(1[5-9]\d{2}|20\d{2})\b)"
)
_TRAILING_PAREN_ABBR_RE: Final[re.Pattern[str]] = re.compile(r"\s++\(([a-z0-9&.\-]{2,15})\)$")
_UNDATED_HINTS: Final[dict[str, str]] = {
    "harvard_ctr": "'(no date)'",
    "harvard_au": "'n.d.,'",
}


def _is_legal_reference(raw: str) -> bool:
    return looks_like_legal_reference_line(raw) or is_quoted_roman_case_line(raw)


def _normalize_year_token(raw: str) -> tuple[str, str, int | None]:
    """Return ``(normalized_year, status, year_int)``."""
    y_norm, status, y_int, _suf = _shared_normalize_year_token(raw)
    if status == "forthcoming":
        return (y_norm, "in_press", None)
    return (y_norm, status, y_int)


def _extract_collapsed_extra_years(after_yr: str) -> list[str]:
    """Extract additional collapsed same-author years (e.g. ``, 2022b`` or ``, n.d.-b``) after first year."""
    rest = after_yr.strip()
    if not rest.startswith(","):
        return []
    extra: list[str] = []
    for part in rest[1:].split(","):
        tok = part.strip()
        if not tok:
            continue
        if _YEAR_TOKEN_RE.fullmatch(tok) is not None:
            extra.append(tok)
        else:
            break
    return extra


def _find_citation_year_match(working: str) -> re.Match[str] | None:
    if working.startswith(("'", "\u2018")):
        for idx in range(2, min(len(working), 260)):
            if working[idx] in ("'", "\u2019"):
                nxt = working[idx + 1] if idx + 1 < len(working) else ""
                if not nxt or nxt in " \t.,;:!?)":
                    after_quote = _YEAR_TOKEN_RE.search(working, idx + 1)
                    if after_quote is not None:
                        return after_quote
                    break
    return _YEAR_TOKEN_RE.search(working)


def _extract_citations_from_paragraph(
    text: str,
    location: str,
    *,
    known_yearless_keys: frozenset[str] = frozenset(),
    runs: Sequence[TextRun] = (),
) -> list[ExtractedCitationInfo]:
    found: list[ExtractedCitationInfo] = []
    quote_spans = find_double_quoted_spans(text)
    for p_start, p_end, raw_inner in iter_balanced_paren_spans(text, min_inner=4, max_inner=220):
        if is_strictly_inside_quotes(p_start, p_end, quote_spans):
            continue
        inner = raw_inner.strip()
        if not inner:
            continue

        # Check whether this parenthesis is the (year) tail of a narrative citation
        narr_m = _NARRATIVE_YEAR_START_RE.match(inner)
        if narr_m is not None and _SECONDARY_IN_RE.search(inner) is None:
            abbr = (narr_m.group("abbr") or "").strip()
            narr_span = extract_narrative_author_span(text, p_start, expected_abbr=abbr)
            if narr_span is not None:
                a_start, author_cand, _poss = narr_span
                if abbr and not (
                    is_organisation_name(author_cand) or org_acronym(author_cand) == abbr.casefold()
                ):
                    narr_span = None
            if narr_span is not None:
                a_start, author_cand, _poss = narr_span
                if is_strictly_inside_quotes(a_start, p_end, quote_spans):
                    continue
                first_year_raw = narr_m.group("year").strip()
                extra_years = _extract_collapsed_extra_years(inner[narr_m.end() :])
                loc_m = _PAGE_PINPOINT_RE.search(inner)
                lead = lead_author_key(author_cand)
                etal_it = etal_italic_state_in_runs(runs, a_start, p_start) if runs else None
                for y_idx, yr_raw in enumerate([first_year_raw, *extra_years]):
                    year_norm, _st, _yi = _normalize_year_token(yr_raw)
                    loc = loc_m.group(1) if (loc_m and y_idx == len(extra_years)) else ""
                    found.append(
                        ExtractedCitationInfo(
                            raw=f"{author_cand} ({inner})",
                            form="narrative",
                            author_text=author_cand,
                            lead_key=lead,
                            year_norm=year_norm,
                            year_raw=yr_raw,
                            locator_raw=loc,
                            location=location,
                            is_collapsed_continuation=(y_idx > 0),
                            etal_italic=etal_it,
                        )
                    )
                continue

        # Otherwise inspect as parenthetical citation cluster (semicolon-separated items)
        for seg in inner.split(";"):
            item_raw = seg.strip()
            if not item_raw:
                continue
            item_clean = _CITATION_PREFIX_RE.sub("", item_raw).strip()
            sec_m = _SECONDARY_IN_RE.search(item_clean)
            is_secondary, sec_conn, working = False, "", item_clean
            if sec_m is not None:
                is_secondary = True
                sec_conn = " ".join(sec_m.group(0).split()).casefold()
                working = item_clean[sec_m.end() :].strip(" ,")

            yr_m = _find_citation_year_match(working)
            if yr_m is None:
                if known_yearless_keys:
                    cand_title = _STATUTE_TAIL_LOCATOR_RE.sub("", working).strip(" ,")
                    cand_key = lead_author_key(cand_title) if cand_title else ""
                    if cand_key and cand_key in known_yearless_keys:
                        found.append(
                            ExtractedCitationInfo(
                                raw=f"({item_raw})",
                                form="parenthetical",
                                author_text=cand_title,
                                lead_key=cand_key,
                                year_norm="",
                                year_raw="",
                                locator_raw="",
                                location=location,
                                is_secondary=is_secondary,
                                secondary_connector=sec_conn,
                            )
                        )
                continue
            first_year_raw = yr_m.group(1) or yr_m.group(2) or ""
            before_yr_raw = working[: yr_m.start()].rstrip()
            has_ay_comma = before_yr_raw.endswith(",")
            before_yr = before_yr_raw.strip(" ,")
            if not before_yr or not is_plausible_author_phrase(before_yr):
                continue
            after_yr = working[yr_m.end() :]
            after_yr_stripped = after_yr.lstrip()
            j_m = _JURIS_TAIL_PAREN_RE.match(after_yr_stripped)
            if j_m is not None:
                after_yr = after_yr_stripped[j_m.end() :]
            extra_years = [] if is_secondary else _extract_collapsed_extra_years(after_yr)
            loc_m = _PAGE_PINPOINT_RE.search(after_yr)
            lead = lead_author_key(before_yr)
            seg_start = text.find(item_raw, p_start, p_end) if runs else -1
            etal_it = (
                etal_italic_state_in_runs(runs, seg_start, seg_start + len(item_raw))
                if (runs and seg_start >= 0)
                else None
            )
            for y_idx, yr_raw in enumerate([first_year_raw, *extra_years]):
                year_norm, _st, _yi = _normalize_year_token(yr_raw)
                loc = loc_m.group(1) if (loc_m and y_idx == len(extra_years)) else ""
                found.append(
                    ExtractedCitationInfo(
                        raw=f"({item_raw})",
                        form="parenthetical",
                        author_text=before_yr,
                        lead_key=lead,
                        year_norm=year_norm,
                        year_raw=yr_raw,
                        locator_raw=loc,
                        location=location,
                        is_secondary=is_secondary,
                        secondary_connector=sec_conn,
                        is_collapsed_continuation=(y_idx > 0),
                        has_author_year_comma=has_ay_comma,
                        etal_italic=etal_it,
                    )
                )
    return found


def _extract_legal_ref_slot_and_year(raw: str) -> tuple[str, str, tuple[str, ...]]:
    """Extract ``(title_or_case_slot, primary_year, alt_years)`` from a legal reference without ``(YYYY)``."""
    # Strip trailing retrieval/URL clauses so accessed-date years never masquerade as publication years
    core = re.split(
        r"(?:\.\s++Available\s++at:|,\s++accessed\s++|https?://|\(\s*+Accessed\s*+:)",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()

    def _pick_years(search_text: str) -> tuple[str, tuple[str, ...]]:
        trail_m = _TRAILING_COURT_YEAR_RE.search(search_text)
        first_m = _LEGAL_EMBEDDED_YEAR_RE.search(search_text)
        first_yr = (
            (first_m.group(1) or first_m.group(2) or first_m.group(3) or "") if first_m else ""
        )
        if trail_m is not None:
            trail_yr = trail_m.group(1)
            return (trail_yr, (first_yr,) if (first_yr and first_yr != trail_yr) else ())
        return (first_yr, ())

    # 1. CTR single-quoted case: 'R (Miller) v Prime Minister' Supreme Court, [2019] UKSC 41.
    if core.startswith(("'", "\u2018")):
        q_end = -1
        for idx in range(2, min(len(core), 420)):
            if core[idx] in ("'", "\u2019"):
                nxt = core[idx + 1] if idx + 1 < len(core) else ""
                if not nxt or nxt in " \t.,;:!?)]":
                    q_end = idx
                    break
        if q_end > 1:
            yr, alts = _pick_years(core[q_end + 1 :])
            return (core[: q_end + 1], yr, alts)
    # 2. Case or legislation without (YYYY): split before legal citation delimiter
    cut_m = re.search(
        r"(?:,\s++(?:\[\d{4}\]|\(\d{4}\)|（\d{4}）|c\.\s*+\d+|Cap\.\s*+\d+|Case\s++[CT]-|Order\s++No\.|\d+\s++U\.S\.C\.)"
        r"|\s++(?:\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z0-9]|\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++[A-Z])"
        r"|\((?:Cap\.\s*+\d+|Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\))",
        core,
        re.IGNORECASE,
    )
    if cut_m is not None:
        yr, alts = _pick_years(core)
        return (core[: cut_m.start()].strip(" .,"), yr, alts)
    yr, alts = _pick_years(core)
    return (core.split(".", 1)[0].strip(), yr, alts)


def _split_reference_with_fallback(
    raw: str, *, plugin: StylePlugin
) -> ReferenceAuthorYearSplit | None:
    """Try ``plugin.split_reference_author_year(raw)``, falling back to other registered styles."""
    split = plugin.split_reference_author_year(raw)
    if split is not None:
        return split
    primary_id = plugin.metadata.style_id
    for meta in list_styles():
        if meta.style_id == primary_id:
            continue
        other_split = get_style(meta.style_id).split_reference_author_year(raw)
        if other_split is not None:
            return other_split
    return None


def _parse_reference_line(
    para: DocxParagraph, *, index: int, plugin: StylePlugin
) -> ParsedReferenceInfo:
    raw = " ".join(para.text.strip().split())
    location = f"References entry #{index + 1}"
    has_paren_year = has_unparen_year = is_title_led_film = False

    split = _split_reference_with_fallback(raw, plugin=plugin)
    if split is not None:
        author_slot, year_raw, after_date = split.author_slot, split.year_raw, split.after_date
        year_norm, date_status, year_int = _normalize_year_token(year_raw)
        has_paren_year = split.has_paren_year
        has_unparen_year = split.has_unparen_year
        is_title_led_film = split.is_title_led_film
        alt_yrs: Sequence[str] = split.alt_year_raws
    else:
        author_slot, embedded_yr, alt_yrs = _extract_legal_ref_slot_and_year(raw)
        after_date, year_raw = raw, embedded_yr
        year_norm, date_status, year_int = (
            _normalize_year_token(embedded_yr) if embedded_yr else ("", "no_date", None)
        )

    alt_year_norms = [
        ay_norm
        for ay in alt_yrs
        if (ay_norm := _normalize_year_token(ay)[0]) and ay_norm != year_norm
    ]
    is_corp = bool(author_slot) and (
        is_organisation_name(author_slot)
        or ("," not in author_slot and len(author_slot.split()) >= 2)
    )
    return ParsedReferenceInfo(
        index=index,
        raw=raw,
        author_slot=author_slot,
        after_date=after_date,
        lead_key=lead_author_key(author_slot),
        org_acronym=org_acronym(author_slot),
        year_raw=year_raw,
        year_norm=year_norm,
        date_status=date_status,
        date_year_int=year_int,
        has_italics=runs_have_title_italics(para.runs),
        location=location,
        is_corporate_author=is_corp,
        has_paren_year=has_paren_year,
        has_unparen_year=has_unparen_year,
        is_title_led_film=is_title_led_film,
        alt_year_norms=tuple(alt_year_norms),
    )


def _check_in_text_citation(
    cit: ExtractedCitationInfo,
    *,
    plugin: StylePlugin,
    context: InTextCheckContext,
    issues: list[CheckIssue],
) -> None:
    safe_raw = strip_control_and_bidi(cit.raw)
    if not cit.is_collapsed_continuation and _DOUBLE_PUNCT_RE.search(safe_raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in citation {safe_raw}.",
                location=cit.location,
                suggestion="Remove the duplicated punctuation mark.",
            )
        )
    issues.extend(plugin.check_in_text_citation(cit, context=context))


def _check_reference_formatting(
    ref: ParsedReferenceInfo, *, plugin: StylePlugin, from_docx: bool, issues: list[CheckIssue]
) -> None:
    if _DOUBLE_PUNCT_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in {ref.location}.",
                location=ref.location,
                suggestion="Clean up duplicated punctuation.",
            )
        )
    if from_docx and not ref.has_italics and not plugin.is_reference_italic_exempt(ref):
        issues.append(
            CheckIssue(
                code="ref-missing-italics",
                severity="error",
                message=f"{ref.location} has no italicised journal, book, or standalone work title.",
                location=ref.location,
                suggestion="Italicise the journal title (and volume in APA 7th) or standalone book/report title in Word.",
            )
        )
    if not ref.year_norm and not _is_legal_reference(ref.raw):
        undated_hint = _UNDATED_HINTS.get(plugin.metadata.style_id, "'(n.d.)'")
        issues.append(
            CheckIssue(
                code="ref-missing-year",
                severity="error",
                message=f"{ref.location} is missing a publication year or undated marker.",
                location=ref.location,
                suggestion=(
                    f"Add the publication year (or {undated_hint} if genuinely undated) "
                    f"in {plugin.metadata.display_name}."
                ),
            )
        )
    issues.extend(plugin.check_reference_entry(ref, from_docx=from_docx))


def _matches_org_abbr_citation(ref: ParsedReferenceInfo, cit: ExtractedCitationInfo) -> bool:
    match = _TRAILING_PAREN_ABBR_RE.search(cit.lead_key)
    if match is None:
        return False
    base_key = cit.lead_key[: match.start()].strip()
    if ref.lead_key != base_key:
        return False
    abbr = match.group(1)
    if ref.org_acronym and abbr == ref.org_acronym:
        return True
    base_acronym = "".join(
        word[0] for word in base_key.split() if word and word not in {"of", "the", "and", "for"}
    )
    if len(base_acronym) >= 2 and abbr == base_acronym:
        return True
    slot_low = ref.author_slot.casefold()
    return f"({abbr})" in slot_low or f"[{abbr}]" in slot_low


def _reference_matches_citation(ref: ParsedReferenceInfo, cit: ExtractedCitationInfo) -> bool:
    if not cit.lead_key:
        return False
    author_match = (
        ref.lead_key == cit.lead_key
        or _matches_org_abbr_citation(ref, cit)
        or (bool(ref.org_acronym) and ref.org_acronym == cit.lead_key)
    )
    if not author_match and len(cit.year_norm) >= 4 and cit.year_norm[:4].isdigit():
        # Match statutes/regulations where the citation embedded year was split out (e.g. Equality Act 2010)
        embedded_prefix = f"{cit.lead_key} {cit.year_norm[:4]}"
        if ref.lead_key == embedded_prefix or ref.lead_key.startswith(f"{embedded_prefix}/"):
            author_match = True
    if not author_match:
        return False
    if not ref.year_norm or not cit.year_norm:
        return _is_legal_reference(ref.raw)
    return ref.year_norm == cit.year_norm or cit.year_norm in ref.alt_year_norms


def _split_plain_text_draft(text: str) -> tuple[list[DocxParagraph], list[DocxParagraph], str, int]:
    body, refs, ref_heading, post_ref = _split_plain_text_preserving_appendix(text)
    return body, refs, ref_heading, len(post_ref)


def _split_plain_text_preserving_appendix(
    text: str,
) -> tuple[list[DocxParagraph], list[DocxParagraph], str, list[str]]:
    """Split inline draft text into body, references, heading, and verbatim post-ref lines."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body: list[DocxParagraph] = []
    refs: list[DocxParagraph] = []
    post_ref: list[str] = []
    ref_heading, state = "", "body"
    for idx, line in enumerate(lines):
        para = DocxParagraph(index=idx, text=line, runs=(TextRun(line),))
        if state == "body":
            if is_reference_heading_line(line):
                ref_heading, state = line, "references"
            else:
                body.append(para)
        elif state == "references":
            if is_appendix_stop_line(line):
                state = "post_references"
                post_ref.append(line)
            else:
                refs.append(para)
        else:
            post_ref.append(line)
    return body, refs, ref_heading, post_ref
