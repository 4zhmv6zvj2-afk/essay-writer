"""Pure, zero-I/O lookup of printed single pages and contiguous spans in PDF page maps."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from essay_writer.domain.manuscript_codec import (
    format_roman_page,
    is_non_page_locator,
    parse_roman_page,
)
from essay_writer.domain.source_page_extract import PAGE_RANGE_SEP_RE, parse_page_targets

_SINGLE_LOCATOR_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:pp?\.|pages?)?\s*([0-9]{1,5}|[ivxlc]{1,9})\.?$",
    re.IGNORECASE,
)
_RANGE_ENDPOINT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:pp?\.|pages?)?\s*([0-9]{1,5}|[ivxlc]{1,9})\.?$",
    re.IGNORECASE,
)


def _lookup_exact(page_map: Mapping[str, str], token: str) -> str | None:
    direct = page_map.get(token)
    if isinstance(direct, str) and direct.strip():
        return direct
    folded = token.casefold()
    for key, value in page_map.items():
        if (
            isinstance(key, str)
            and key.casefold() == folded
            and isinstance(value, str)
            and value.strip()
        ):
            return value
    return None


def _page_sort_key(token: str) -> int | None:
    if token.isascii() and token.isdigit():
        return int(token)
    return parse_roman_page(token)


def lookup_page_map_text(page_map: Mapping[str, str] | None, page: str) -> str | None:
    """Resolve a printed page token or contiguous span (e.g. ``13``, ``iv``, ``12–13``) from ``page_map``."""
    if not page_map or not isinstance(page, str):
        return None
    direct = _lookup_exact(page_map, page)
    if direct is not None:
        return direct
    cleaned = page.strip()
    if not cleaned or is_non_page_locator(cleaned) or "," in cleaned or ";" in cleaned:
        return None
    if PAGE_RANGE_SEP_RE.search(cleaned) is not None:
        parts = [part.strip() for part in PAGE_RANGE_SEP_RE.split(cleaned) if part.strip()]
        if len(parts) != 2:
            return None
        lo_m = _RANGE_ENDPOINT_RE.fullmatch(parts[0])
        hi_m = _RANGE_ENDPOINT_RE.fullmatch(parts[1])
        if lo_m is None or hi_m is None:
            return None
        lo_tok = lo_m.group(1).casefold()
        hi_tok = hi_m.group(1).casefold()
        lo_is_num = lo_tok.isascii() and lo_tok.isdigit()
        hi_is_num = hi_tok.isascii() and hi_tok.isdigit()
        if lo_is_num != hi_is_num:
            return None
        lo_val = _page_sort_key(lo_tok)
        hi_val = _page_sort_key(hi_tok)
        if lo_val is None or hi_val is None or lo_val > hi_val or (hi_val - lo_val) > 10:
            return None
        ordered_tokens: list[str] = []
        for num in range(lo_val, hi_val + 1):
            tok = str(num) if lo_is_num else format_roman_page(num)
            if tok is None:
                return None
            ordered_tokens.append(tok)
        chunks: list[str] = []
        for tok in ordered_tokens:
            text = _lookup_exact(page_map, tok)
            if text is None:
                return None
            chunks.append(text)
        return "\n".join(chunks) if chunks else None
    single_m = _SINGLE_LOCATOR_RE.fullmatch(cleaned)
    if single_m is None:
        return None
    first_tok, allowed = parse_page_targets(single_m.group(1))
    if first_tok is None or len(allowed) != 1:
        return None
    return _lookup_exact(page_map, first_tok)
