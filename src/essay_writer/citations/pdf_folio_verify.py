"""Cross-page printed folio resolution, watermark filtering, spine verification, and backfilling."""

from __future__ import annotations

from collections.abc import Sequence

from essay_writer.citations.pdf_folio_extract import (
    YEAR_TOKEN_RE,
    RawPageFolios,
    extract_raw_page_folios,
    page_range_starts_with,
)
from essay_writer.citations.pdf_metadata import is_publisher_cover_sheet
from essay_writer.domain.manuscript_codec import parse_roman_page

_MIN_WATERMARK_PAGES = 3
_WATERMARK_RATIO_NUMERATOR = 2
_WATERMARK_RATIO_DENOMINATOR = 5
_MIN_SPINE_PAGES = 3


def _has_non_year_edge_folio(edge_hits: Sequence[str], soft_tokens: set[str]) -> bool:
    return any(tok not in soft_tokens and not YEAR_TOKEN_RE.fullmatch(tok) for tok in edge_hits)


def _constant_watermark_tokens(raw_pages: Sequence[RawPageFolios]) -> set[str]:
    total_pages = len(raw_pages)
    if total_pages < _MIN_WATERMARK_PAGES:
        return set()
    watermark_counts: dict[str, int] = {}
    for raw in raw_pages:
        if raw.structured is not None:
            continue
        active = (
            raw.edge_hits
            if _has_non_year_edge_folio(raw.edge_hits, raw.soft_tokens)
            else [*raw.edge_hits, *raw.body_hits]
        )
        for tok in {t for t in active if t.isdigit()}:
            watermark_counts[tok] = watermark_counts.get(tok, 0) + 1
    return {
        tok
        for tok, count in watermark_counts.items()
        if count >= _MIN_WATERMARK_PAGES
        and count * _WATERMARK_RATIO_DENOMINATOR >= total_pages * _WATERMARK_RATIO_NUMERATOR
    }


def _resolve_page_candidates(
    raw_pages: Sequence[RawPageFolios],
    watermarks: set[str],
) -> tuple[list[list[str]], list[bool], list[set[str]]]:
    page_candidates: list[list[str]] = []
    page_is_structured: list[bool] = []
    page_soft_tokens: list[set[str]] = []
    for raw in raw_pages:
        if raw.structured is not None:
            page_candidates.append(raw.structured)
            page_is_structured.append(True)
            page_soft_tokens.append(raw.soft_tokens)
            continue
        edge = [tok for tok in raw.edge_hits if tok not in watermarks]
        body = [tok for tok in raw.body_hits if tok not in watermarks]
        soft = {tok for tok in raw.soft_tokens if tok not in watermarks}
        candidates = list(edge) if _has_non_year_edge_folio(edge, soft) else [*edge, *body]
        page_candidates.append(candidates)
        page_is_structured.append(False)
        page_soft_tokens.append(soft)
    return page_candidates, page_is_structured, page_soft_tokens


def _split_numeric_and_roman_folios(
    tokens_by_page: Sequence[Sequence[str]],
) -> tuple[list[set[int]], list[set[int]]]:
    arabic_by_page = [{int(tok) for tok in toks if tok.isdigit()} for toks in tokens_by_page]
    roman_by_page = [
        {val for tok in toks if not tok.isdigit() and (val := parse_roman_page(tok)) is not None}
        for toks in tokens_by_page
    ]
    return arabic_by_page, roman_by_page


def _has_structured_doc_folios(
    page_is_structured: Sequence[bool],
    page_nums: Sequence[set[int]],
    page_roman_nums: Sequence[set[int]],
) -> bool:
    total_pages = len(page_is_structured)
    if total_pages < 2:
        return False
    structured_indices = [i for i, is_s in enumerate(page_is_structured) if is_s]
    if len(structured_indices) >= 2:
        return True
    if len(structured_indices) != 1:
        return False
    s_idx = structured_indices[0]
    return any(
        (s_idx > 0 and (v - 1) in page_nums[s_idx - 1])
        or (s_idx + 1 < total_pages and (v + 1) in page_nums[s_idx + 1])
        for v in page_nums[s_idx]
    ) or any(
        (s_idx > 0 and (v - 1) in page_roman_nums[s_idx - 1])
        or (s_idx + 1 < total_pages and (v + 1) in page_roman_nums[s_idx + 1])
        for v in page_roman_nums[s_idx]
    )


def _propagate_connected_folios(
    nums_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    *,
    has_structured_doc: bool,
) -> list[set[int]]:
    total_pages = len(nums_by_page)
    connected: list[set[int]] = [
        set(nums) if is_struct else set()
        for nums, is_struct in zip(nums_by_page, page_is_structured, strict=False)
    ]
    if not has_structured_doc:
        return connected
    for p_idx in range(total_pages):
        if page_is_structured[p_idx]:
            continue
        for val in nums_by_page[p_idx]:
            if p_idx > 0 and (val - 1) in connected[p_idx - 1]:
                connected[p_idx].add(val)
            elif p_idx > 1 and not connected[p_idx - 1] and (val - 2) in connected[p_idx - 2]:
                connected[p_idx].add(val)
    for p_idx in range(total_pages - 1, -1, -1):
        if page_is_structured[p_idx]:
            continue
        for val in nums_by_page[p_idx]:
            if p_idx + 1 < total_pages and (val + 1) in connected[p_idx + 1]:
                connected[p_idx].add(val)
            elif (
                p_idx + 2 < total_pages
                and not connected[p_idx + 1]
                and (val + 2) in connected[p_idx + 2]
            ):
                connected[p_idx].add(val)
    return connected


def _is_sequential_folio(nums_by_page: Sequence[set[int]], page_idx: int, value: int) -> bool:
    total_pages = len(nums_by_page)
    if page_idx > 0 and (value - 1) in nums_by_page[page_idx - 1]:
        return True
    if page_idx + 1 < total_pages and (value + 1) in nums_by_page[page_idx + 1]:
        return True
    if (
        page_idx > 1
        and not nums_by_page[page_idx - 1]
        and (value - 2) in nums_by_page[page_idx - 2]
    ):
        return True
    return (
        page_idx + 2 < total_pages
        and not nums_by_page[page_idx + 1]
        and (value + 2) in nums_by_page[page_idx + 2]
    )


def _verify_page_folios(
    page_candidates: Sequence[Sequence[str]],
    page_is_structured: Sequence[bool],
    page_soft_tokens: Sequence[set[str]],
    *,
    article_number: str | None,
) -> list[list[str]]:
    page_nums, page_roman_nums = _split_numeric_and_roman_folios(page_candidates)
    has_structured_doc = _has_structured_doc_folios(
        page_is_structured,
        page_nums,
        page_roman_nums,
    )
    connected_nums = _propagate_connected_folios(
        page_nums,
        page_is_structured,
        has_structured_doc=has_structured_doc,
    )
    connected_roman_nums = _propagate_connected_folios(
        page_roman_nums,
        page_is_structured,
        has_structured_doc=has_structured_doc,
    )
    verified_by_page: list[list[str]] = []
    for page_idx, candidates in enumerate(page_candidates):
        unstructured_under_structured_doc = has_structured_doc and not page_is_structured[page_idx]
        soft_tokens = page_soft_tokens[page_idx]
        kept: list[str] = []
        for token in candidates:
            if token.isdigit():
                if article_number and token == article_number:
                    continue
                val = int(token)
                if unstructured_under_structured_doc and val not in connected_nums[page_idx]:
                    continue
                if token in soft_tokens and not _is_sequential_folio(page_nums, page_idx, val):
                    continue
                if YEAR_TOKEN_RE.fullmatch(token) and not _is_sequential_folio(
                    page_nums, page_idx, val
                ):
                    continue
                kept.append(token)
            else:
                rval = parse_roman_page(token)
                if rval is None:
                    continue
                if unstructured_under_structured_doc and rval not in connected_roman_nums[page_idx]:
                    continue
                if token in soft_tokens and not _is_sequential_folio(
                    page_roman_nums, page_idx, rval
                ):
                    continue
                kept.append(token)
        verified_by_page.append(kept)
    return verified_by_page


def _filter_dominant_arabic_spine_outliers(
    verified_by_page: list[list[str]],
    page_is_structured: Sequence[bool],
) -> None:
    total_pages = len(verified_by_page)
    if total_pages < _MIN_SPINE_PAGES:
        return
    offset_pages: dict[int, set[int]] = {}
    arabic_page_count = 0
    for page_idx, tokens in enumerate(verified_by_page):
        arabic_vals = [int(tok) for tok in tokens if tok.isdigit()]
        if not arabic_vals:
            continue
        arabic_page_count += 1
        for val in arabic_vals:
            offset_pages.setdefault(val - page_idx, set()).add(page_idx)
    if arabic_page_count < _MIN_SPINE_PAGES or not offset_pages:
        return
    ranked = sorted(offset_pages.items(), key=lambda pair: len(pair[1]), reverse=True)
    best_offset, spine_pages = ranked[0]
    is_unique_best = len(ranked) == 1 or len(spine_pages) > len(ranked[1][1])
    if (
        not is_unique_best
        or len(spine_pages) < _MIN_SPINE_PAGES
        or len(spine_pages) * 2 < arabic_page_count
    ):
        return
    lo_idx = max(0, min(spine_pages) - 1)
    hi_idx = min(total_pages - 1, max(spine_pages) + 1)
    for page_idx in range(lo_idx, hi_idx + 1):
        if page_is_structured[page_idx]:
            continue
        expected = page_idx + best_offset
        verified_by_page[page_idx] = [
            tok for tok in verified_by_page[page_idx] if not tok.isdigit() or int(tok) == expected
        ]


def _backfill_unnumbered_opening_page(
    page_texts: Sequence[str],
    verified_by_page: list[list[str]],
    arabic_by_page: list[set[int]],
    roman_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    article_number: str | None,
) -> None:
    total_pages = len(page_texts)
    if total_pages < 2:
        return
    has_cover_sheet = is_publisher_cover_sheet(page_texts[0])
    target_idx = 1 if has_cover_sheet else 0
    anchor_idx = target_idx + 1
    if total_pages <= anchor_idx:
        return
    if (
        not page_texts[target_idx].strip()
        or page_is_structured[target_idx]
        or roman_by_page[target_idx]
        or (has_cover_sheet and arabic_by_page[target_idx])
        or len(arabic_by_page[anchor_idx]) != 1
    ):
        return
    anchor_val = next(iter(arabic_by_page[anchor_idx]))
    prev_val = anchor_val - 1
    range_pages = page_texts[:anchor_idx]
    if (
        anchor_val < 2
        or prev_val in arabic_by_page[target_idx]
        or any(page_range_starts_with(text, anchor_val) for text in range_pages)
        or (article_number is not None and str(prev_val) == article_number)
    ):
        return
    next_idx = anchor_idx + 1
    sequence_confirmed = (
        (page_is_structured[anchor_idx] and anchor_val == 2)
        or (next_idx < total_pages and (anchor_val + 1) in arabic_by_page[next_idx])
        or any(page_range_starts_with(text, prev_val) for text in range_pages)
    )
    if sequence_confirmed:
        verified_by_page[target_idx].insert(0, str(prev_val))
        arabic_by_page[target_idx].add(prev_val)


def _backfill_single_page_interior_gaps(
    page_texts: Sequence[str],
    verified_by_page: list[list[str]],
    arabic_by_page: list[set[int]],
    roman_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    article_number: str | None,
) -> None:
    total_pages = len(page_texts)
    if total_pages < 3:
        return
    snapshot_arabic = [set(nums) for nums in arabic_by_page]
    for page_idx in range(1, total_pages - 1):
        if (
            not page_texts[page_idx].strip()
            or page_is_structured[page_idx]
            or roman_by_page[page_idx]
        ):
            continue
        prev_nums = snapshot_arabic[page_idx - 1]
        next_nums = snapshot_arabic[page_idx + 1]
        curr_nums = snapshot_arabic[page_idx]
        bridge_vals = [
            v + 1 for v in sorted(prev_nums) if (v + 2) in next_nums and (v + 1) not in curr_nums
        ]
        if len(bridge_vals) == 1:
            fill = str(bridge_vals[0])
            if article_number is None or fill != article_number:
                verified_by_page[page_idx].append(fill)
                arabic_by_page[page_idx].add(bridge_vals[0])


def printed_numbers_by_page(page_texts: list[str], article_number: str | None) -> list[list[str]]:
    total_pages = len(page_texts)
    raw_pages = [
        extract_raw_page_folios(text, page_idx=page_idx, total_pages=total_pages)
        for page_idx, text in enumerate(page_texts)
    ]
    constant_watermarks = _constant_watermark_tokens(raw_pages)
    page_candidates, page_is_structured, page_soft_tokens = _resolve_page_candidates(
        raw_pages,
        constant_watermarks,
    )
    verified_by_page = _verify_page_folios(
        page_candidates,
        page_is_structured,
        page_soft_tokens,
        article_number=article_number,
    )
    _filter_dominant_arabic_spine_outliers(verified_by_page, page_is_structured)
    arabic_by_page, roman_by_page = _split_numeric_and_roman_folios(verified_by_page)
    _backfill_unnumbered_opening_page(
        page_texts,
        verified_by_page,
        arabic_by_page,
        roman_by_page,
        page_is_structured,
        article_number,
    )
    _backfill_single_page_interior_gaps(
        page_texts,
        verified_by_page,
        arabic_by_page,
        roman_by_page,
        page_is_structured,
        article_number,
    )
    return verified_by_page


def printed_numbers(page_texts: list[str], article_number: str | None) -> tuple[str, ...]:
    found: list[str] = []
    for tokens in printed_numbers_by_page(page_texts, article_number):
        found.extend(tokens)
    return tuple(found)


__all__ = ["printed_numbers", "printed_numbers_by_page"]
