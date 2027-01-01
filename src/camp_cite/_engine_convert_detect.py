"""Polymorphic source-style detection and style-choice formatting for Camp Cite convert()."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite._legal_detect import is_statute_chapter_ref
from camp_cite.docx_io import DocxParagraph
from camp_cite.names import is_organisation_name
from camp_cite.registry import get_style, list_styles
from camp_cite.styles._parse_common import (
    find_double_quoted_spans,
    is_strictly_inside_quotes,
    lead_author_key,
    looks_like_legal_in_text_title,
    looks_like_legal_reference_line,
    org_acronym,
    parse_author_date_citations,
)
from camp_cite.styles.base import (
    DetectionReferenceLine,
    ReferenceAuthorYearSplit,
    StyleDetectionSignals,
    StylePlugin,
)

_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_LEGAL_CASE_REPORTER_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?!['\u2018])[^\n]{2,160}?\bv\.?\s++[^\n]{2,120}?\s++(?:\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++[A-Z]|\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z][A-Za-z0-9]{1,14}\b)"
)
_NUMERIC_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])\[(?:\d{1,3}(?:\s*+[-\u2013,]\s*+\d{1,3}){0,6})\](?!\()",
)


def is_quoted_roman_case_line(text: str) -> bool:
    if not text.startswith(("'", "\u2018")):
        return False
    return looks_like_legal_reference_line(text) or bool(re.search(r"\bv\.?\s++[A-Z]", text[:220]))


def convertible_plugins() -> tuple[StylePlugin, ...]:
    """Return every registered style plugin advertising author-date conversion support."""
    return tuple(
        get_style(meta.style_id)
        for meta in list_styles()
        if meta.capabilities.supports_convert and meta.capabilities.supports_parse
    )


def _format_joined_list(items: Sequence[str], *, conjunction: str, empty: str) -> str:
    if not items:
        return empty
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} {conjunction} {items[1]}"
    return ", ".join(items[:-1]) + f", {conjunction} {items[-1]}"


def format_style_id_choices(
    plugins: Sequence[StylePlugin],
    *,
    include_auto: bool = False,
) -> str:
    ids = [f"'{p.metadata.style_id}'" for p in plugins]
    if include_auto:
        ids.insert(0, "'auto'")
    return _format_joined_list(ids, conjunction="or", empty="a supported style")


def format_style_display_names(plugins: Sequence[StylePlugin]) -> str:
    names = [p.metadata.display_name for p in plugins]
    return _format_joined_list(names, conjunction="and", empty="supported styles")


def _has_unquoted_numeric_citations(paragraphs: Sequence[DocxParagraph]) -> bool:
    for p in paragraphs:
        if p.is_heading:
            continue
        q_spans = find_double_quoted_spans(p.text)
        for m in _NUMERIC_CITE_RE.finditer(p.text):
            if not is_strictly_inside_quotes(m.start(), m.end(), q_spans):
                return True
    return False


def _earliest_unparen_split(
    raw: str,
    plugins: Sequence[StylePlugin],
) -> ReferenceAuthorYearSplit | None:
    """Return the earliest unparenthesized author-year split recognized by any registered plugin."""
    best: ReferenceAuthorYearSplit | None = None
    for plugin in plugins:
        split = plugin.split_reference_author_year(raw)
        if split is None or not split.has_unparen_year:
            continue
        if best is None or len(split.author_slot) < len(best.author_slot):
            best = split
    return best


def _extract_ref_author_slot(
    raw_rp: str,
    *,
    has_paren_date: bool,
    date_m: re.Match[str] | None,
    has_unparen_date: bool,
    unparen_sp: ReferenceAuthorYearSplit | None,
) -> str:
    if has_paren_date and date_m is not None:
        return raw_rp[: date_m.start()].strip()
    if has_unparen_date and unparen_sp is not None:
        return unparen_sp.author_slot.strip()
    return ""


def detect_source_style_and_check_mixing(
    body_paras: Sequence[DocxParagraph],
    table_paras: Sequence[DocxParagraph],
    ref_paras: Sequence[DocxParagraph],
    *,
    requested_source: str,
    target_style_id: str,
) -> tuple[str | None, tuple[str, str, str] | None]:
    """Detect source style polymorphically across registered convertible plugins and refuse mixed inputs.

    Uses orthogonal per-plugin compatibility sets rather than binary assumptions, so clean
    styles sharing overlapping cues are never falsely flagged as ``mixed-source-style`` and
    ambiguous inputs never guess a style.
    """
    convertible = convertible_plugins()
    if not convertible:
        return (
            None,
            (
                "unsupported-style",
                "No convertible citation style plugins are registered.",
                "Ensure Camp Cite style plugins are properly registered.",
            ),
        )
    style_choices = format_style_id_choices(convertible)
    style_names = format_style_display_names(convertible)

    all_prose = [*body_paras, *table_paras]
    has_numeric = _has_unquoted_numeric_citations(all_prose)

    ref_org_keys: set[str] = set()
    ref_film_keys: set[str] = set()
    normalized_ref_lines: list[str] = []
    parsed_ref_lines: list[DetectionReferenceLine] = []

    for rp in ref_paras:
        raw_rp = " ".join(rp.text.strip().split())
        if not raw_rp:
            continue
        normalized_ref_lines.append(raw_rp)
        is_legal_reporter_ref = (
            _LEGAL_CASE_REPORTER_REF_RE.search(raw_rp) is not None
            or is_quoted_roman_case_line(raw_rp)
            or is_statute_chapter_ref(raw_rp)
        )
        date_m = None if is_legal_reporter_ref else _REF_DATE_PAREN_RE.search(raw_rp)
        unparen_sp = None if is_legal_reporter_ref else _earliest_unparen_split(raw_rp, convertible)
        has_unparen_date = unparen_sp is not None and (
            date_m is None or len(unparen_sp.author_slot) < date_m.start()
        )
        has_paren_date = date_m is not None and not has_unparen_date

        author_slot = _extract_ref_author_slot(
            raw_rp,
            has_paren_date=has_paren_date,
            date_m=date_m,
            has_unparen_date=has_unparen_date,
            unparen_sp=unparen_sp,
        )
        paren_token = date_m.group(1) if (has_paren_date and date_m is not None) else ""
        parsed_ref_lines.append(
            DetectionReferenceLine(
                raw=raw_rp,
                has_paren_date=has_paren_date,
                has_unparen_date=has_unparen_date,
                paren_date_token=paren_token,
                author_slot=author_slot,
                is_legal_reporter=is_legal_reporter_ref,
            )
        )

        a_slot_clean = author_slot.strip(" .")
        if a_slot_clean:
            lk = lead_author_key(a_slot_clean)
            if has_unparen_date and unparen_sp is not None and unparen_sp.is_title_led_film and lk:
                ref_film_keys.add(lk)
            if is_organisation_name(a_slot_clean) or (
                "," not in a_slot_clean and len(a_slot_clean.split()) >= 2
            ):
                if lk:
                    ref_org_keys.add(lk)
                oa = org_acronym(a_slot_clean)
                if oa:
                    ref_org_keys.add(oa)

    cit_amp = 0
    cit_and = 0
    narrative_amp = 0
    cit_as_cited_in = 0
    cit_cited_in = 0
    cit_no_date = 0
    cit_nd = 0
    cit_no_comma = 0
    cit_with_comma = 0
    cit_no_comma_case_count = 0
    jurisdiction_tails: list[str] = []
    total_author_year_cits = 0
    body_texts: list[str] = []

    for p in all_prose:
        if p.is_heading:
            continue
        body_texts.append(p.text)
        for cand in parse_author_date_citations(p.text):
            total_author_year_cits += 1
            if cand.cluster is None:
                continue
            parsed_items = cand.extra.get("parsed_items", ())
            for meta in parsed_items:
                author_t = str(meta.get("author_text", ""))
                lead_k = str(meta.get("lead_key", ""))
                juris_tail = str(meta.get("jurisdiction_tail", ""))
                is_org = is_organisation_name(author_t) or (bool(lead_k) and lead_k in ref_org_keys)
                is_film = bool(lead_k) and lead_k in ref_film_keys
                is_legal_t = looks_like_legal_in_text_title(author_t)
                is_case_t = re.search(r"\bv\.?\s++[A-Z]", author_t) is not None
                sec = str(meta.get("secondary_connector", ""))
                is_paren_ctx = cand.cluster.form == "parenthetical" or bool(sec)
                if is_paren_ctx:
                    if meta.get("has_amp") and not is_org:
                        cit_amp += 1
                    if (
                        meta.get("has_and")
                        and not is_org
                        and not is_legal_t
                        and not is_case_t
                        and not is_film
                    ):
                        cit_and += 1
                    if juris_tail:
                        jurisdiction_tails.append(juris_tail)
                    if meta.get("has_author_year_comma") is True:
                        if not is_film:
                            cit_with_comma += 1
                    elif meta.get("has_author_year_comma") is False:
                        if is_case_t:
                            cit_no_comma_case_count += 1
                        elif not is_legal_t:
                            cit_no_comma += 1
                elif cand.cluster.form == "narrative":
                    if meta.get("has_amp") and not is_org:
                        narrative_amp += 1
                if sec == "as cited in":
                    cit_as_cited_in += 1
                elif sec == "cited in":
                    cit_cited_in += 1
                yr_raw = str(meta.get("year_raw", "")).casefold()
                if yr_raw.startswith("n.d"):
                    cit_nd += 1
                elif yr_raw.startswith("no date"):
                    cit_no_date += 1

    if has_numeric:
        if total_author_year_cits > 0 or ref_paras:
            return (
                None,
                (
                    "mixed-source-style",
                    "Detected numeric citations (such as '[1]') mixed with author-year referencing.",
                    f"Standardise the document into a single supported source style ({style_choices}) before converting.",
                ),
            )
        return (
            None,
            (
                "unsupported-style",
                "Numeric citation styles are not supported for conversion yet.",
                f"Camp Cite converts between {style_names}.",
            ),
        )

    signals = StyleDetectionSignals(
        cit_amp=cit_amp,
        cit_and=cit_and,
        narrative_amp=narrative_amp,
        cit_as_cited_in=cit_as_cited_in,
        cit_cited_in=cit_cited_in,
        cit_no_date=cit_no_date,
        cit_nd=cit_nd,
        cit_no_comma=cit_no_comma,
        cit_with_comma=cit_with_comma,
        cit_no_comma_case_count=cit_no_comma_case_count,
        jurisdiction_tails=tuple(jurisdiction_tails),
        total_author_year_cits=total_author_year_cits,
        body_texts=tuple(body_texts),
        reference_lines=tuple(normalized_ref_lines),
        parsed_ref_lines=tuple(parsed_ref_lines),
    )

    scores = {p.metadata.style_id: p.score_style_detection(signals) for p in convertible}
    all_convertible_ids = set(scores)

    body_compat = {sid for sid, sc in scores.items() if sc.body_compatible}
    exclusive_body_styles = {sid for sid, sc in scores.items() if sc.exclusive_body}
    if exclusive_body_styles:
        body_compat &= exclusive_body_styles
    has_body_signal = any(sc.has_body_signal for sc in scores.values())
    any_ref_strong = any(sc.ref_strong > 0 for sc in scores.values())

    if not body_compat or (narrative_amp > 0 and (has_body_signal or any_ref_strong)):
        return (
            None,
            (
                "mixed-source-style",
                "Detected mixed citation styles in the body text.",
                f"Make the draft consistent in one source style ({style_choices}) first, then run convert again.",
            ),
        )

    active_ref_styles = {sid for sid, sc in scores.items() if sc.ref_strong > 0}
    if len(active_ref_styles) > 1:
        return (
            None,
            (
                "mixed-source-style",
                "Detected mixed reference styles in the References list.",
                "Clean up mixed-style entries so the source list uses one consistent style before converting.",
            ),
        )

    ref_compat: set[str] = active_ref_styles if active_ref_styles else set(all_convertible_ids)
    overall_compat = body_compat & ref_compat
    if not overall_compat:
        return (
            None,
            (
                "mixed-source-style",
                "Detected conflicting styles between in-text citations and the References list.",
                "Align in-text citations and References to one consistent source style before converting.",
            ),
        )

    if requested_source != "auto":
        return (requested_source, None)

    if total_author_year_cits == 0 and not ref_paras:
        return (
            None,
            (
                "empty-input",
                "No citations or references were found to convert.",
                "Provide a draft containing citations and a References list.",
            ),
        )

    if len(overall_compat) == 1:
        detected = next(iter(overall_compat))
    else:
        scored = {
            sid: scores[sid].ref_strong * 4 + scores[sid].body_score * 2 + scores[sid].ref_soft
            for sid in overall_compat
        }
        best_score = max(scored.values())
        winners = [sid for sid, sc in scored.items() if sc == best_score]
        if best_score == 0 or len(winners) > 1:
            return (
                None,
                (
                    "ambiguous-source-style",
                    "Could not uniquely determine the document's source citation style from style-neutral citations.",
                    f"Pass source_style explicitly ({style_choices}) and run convert again.",
                ),
            )
        detected = winners[0]

    if detected == target_style_id:
        tgt_name = get_style(target_style_id).metadata.display_name
        return (
            None,
            (
                "same-source-and-target-style",
                f"This document already appears to be formatted in {tgt_name}.",
                "Choose a different target style or pass source_style explicitly if this is a draft conversion.",
            ),
        )
    return (detected, None)
