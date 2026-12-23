"""Pure, zero-I/O PDF page-target parsing and page-boundary text extraction."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.domain.manuscript_codec import (
    format_roman_page,
    is_page_of_footer_layout,
    parse_page_of_line,
    parse_roman_page,
)
from essay_writer.domain.numeric_grounding import (
    HYPHEN_LINEWRAP_EXT_RE,
    find_running_header_start,
    running_header_page_token,
)

# Strictly linear O(N) regexes (no nested quantifiers, disjoint character classes).
EXPLICIT_PAGE_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:---\s*+)?(?:\[\s*+)?(?:pages?|pp?\.)\s++([0-9]{1,5}|[ivxlc]{1,9})\b"
    r"(?:\s*+[-–—]\s*+(?:[0-9]{1,5}|[ivxlc]{1,9}))?\s*+\]?(?:\s*+---)?\s*+(.*)$",
    re.IGNORECASE,
)
EXPLICIT_PAGE_OF_HINT_RE: Final[re.Pattern[str]] = re.compile(
    r"\bpage\s++[1-9]\d{0,3}\s++of\s++[1-9]\d{0,3}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
STANDALONE_ARABIC_PAGE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(\d{1,5})\s*$")
STANDALONE_ROMAN_PAGE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*([ivxlc]{1,9})\s*$")
PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-–—]")
PAGE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"([0-9]{1,5}|[ivxlc]{1,9})", re.IGNORECASE)

_NON_PAGE_NEXT_PREFIXES: Final[tuple[str, ...]] = (
    "http://",
    "https://",
    "www.",
    "doi:",
    "footnote",
    "note:",
)
_NON_PAGE_LOOKAHEAD_WINDOW: Final[int] = 12


def parse_page_targets(page_spec: str) -> tuple[str | None, frozenset[str]]:
    """Return ``(first_page_token, allowed_page_tokens)`` for Arabic or Roman specs."""
    cleaned = page_spec.strip()
    if not cleaned:
        return None, frozenset()
    parts = [p.strip() for p in PAGE_RANGE_SEP_RE.split(cleaned) if p.strip()]
    if len(parts) == 2:
        lo_m = PAGE_TOKEN_RE.search(parts[0])
        hi_m = PAGE_TOKEN_RE.search(parts[1])
        if lo_m is not None and hi_m is not None:
            lo_s = lo_m.group(1).casefold()
            hi_s = hi_m.group(1).casefold()
            if lo_s.isascii() and lo_s.isdigit() and hi_s.isascii() and hi_s.isdigit():
                lo_i, hi_i = int(lo_s), int(hi_s)
                if lo_i <= hi_i and (hi_i - lo_i) <= 10:
                    return lo_s, frozenset(str(n) for n in range(lo_i, hi_i + 1))
                return lo_s, frozenset({lo_s, hi_s})
            lo_r = parse_roman_page(lo_s)
            hi_r = parse_roman_page(hi_s)
            if lo_r is not None and hi_r is not None and lo_r <= hi_r and (hi_r - lo_r) <= 10:
                tokens = {
                    tok for n in range(lo_r, hi_r + 1) if (tok := format_roman_page(n)) is not None
                }
                return lo_s, frozenset(tokens)
            return lo_s, frozenset({lo_s, hi_s})
    first_m = PAGE_TOKEN_RE.search(cleaned)
    if first_m is None:
        return None, frozenset()
    tok = first_m.group(1).casefold()
    return tok, frozenset({tok})


def standalone_page_token(line: str) -> str | None:
    """Return an Arabic or Roman standalone page token from ``line``, if present."""
    m_num = STANDALONE_ARABIC_PAGE_RE.match(line)
    if m_num is not None:
        return m_num.group(1)
    m_rom = STANDALONE_ROMAN_PAGE_RE.match(line.casefold())
    if m_rom is not None and parse_roman_page(m_rom.group(1)) is not None:
        return m_rom.group(1)
    return None


def is_nearby_page_token(found: str, target: str) -> bool:
    """Return True when ``found`` is a distinct Arabic or Roman page within ±5 of ``target``."""
    if found == target:
        return False
    if found.isascii() and found.isdigit() and target.isascii() and target.isdigit():
        return 1 <= abs(int(found) - int(target)) <= 5
    f_r = parse_roman_page(found)
    t_r = parse_roman_page(target)
    return f_r is not None and t_r is not None and 1 <= abs(f_r - t_r) <= 5


def is_standalone_arabic_digit(line: str) -> bool:
    """Return True when ``line`` contains only 1-5 ASCII digits after stripping."""
    stripped = line.strip()
    return 1 <= len(stripped) <= 5 and stripped.isascii() and stripped.isdigit()


def looks_like_non_page_standalone_digit(lines: Sequence[str], idx: int) -> bool:
    """Identify standalone numeric lines that are footnotes/URLs/table cells in O(1) time."""
    if idx < 0 or idx >= len(lines) or not is_standalone_arabic_digit(lines[idx]):
        return False
    next_non_empty: list[tuple[int, str]] = []
    limit = min(len(lines), idx + 1 + _NON_PAGE_LOOKAHEAD_WINDOW)
    for j in range(idx + 1, limit):
        stripped = lines[j].strip()
        if stripped:
            next_non_empty.append((j, stripped))
            if len(next_non_empty) == 3:
                break
    if not next_non_empty:
        return False
    first_text = next_non_empty[0][1]
    if first_text.casefold().startswith(_NON_PAGE_NEXT_PREFIXES):
        return True
    if is_standalone_arabic_digit(first_text):
        return True
    if len(next_non_empty) >= 2:
        second_idx, second_text = next_non_empty[1]
        if is_standalone_arabic_digit(second_text):
            if len(next_non_empty) >= 3:
                return True
            tail_limit = min(len(lines), second_idx + 1 + _NON_PAGE_LOOKAHEAD_WINDOW)
            return tail_limit < len(lines) or any(
                lines[k].strip() for k in range(second_idx + 1, tail_limit)
            )
    return False


def _is_nearby_other_page(
    lines: Sequence[str], idx: int, stripped: str, allowed: frozenset[str], target: str
) -> bool:
    tok = standalone_page_token(stripped)
    return (
        tok is not None
        and tok not in allowed
        and is_nearby_page_token(tok, target)
        and not looks_like_non_page_standalone_digit(lines, idx)
    )


def _append_clipped(
    collected: list[str], text: str, total_chars: int, max_page_chars: int
) -> tuple[int, bool]:
    sep = 1 if collected else 0
    if total_chars + len(text) + sep > max_page_chars:
        remaining = max_page_chars - total_chars - sep
        if remaining > 0:
            collected.append(text[:remaining])
        return total_chars, True
    collected.append(text)
    return total_chars + len(text) + sep, False


def extract_full_page_text_raw(
    source_text: str,
    page: str,
    *,
    max_page_chars: int,
) -> tuple[str | None, str | None, bool, bool]:
    """Extract the full cited page block up to ``max_page_chars`` (rejoined hyphen wraps).

    Returns ``(page_text, matched_page_token, clipped, page_boundary_explicit)``.
    """
    target_tok, allowed_tokens = parse_page_targets(page)
    if target_tok is None or not (lines := source_text.splitlines()):
        return None, None, False, False

    # 1a. Publisher running header/footer lines carrying explicit "Page N of M".
    has_non_pof_explicit = any(
        EXPLICIT_PAGE_OF_HINT_RE.search(line) is None
        and EXPLICIT_PAGE_HEADER_RE.match(line.strip()) is not None
        and parse_page_of_line(line) is not None
        for line in lines
    )
    pof_markers = (
        []
        if has_non_pof_explicit
        else [
            (idx, tok)
            for idx, line in enumerate(lines)
            if EXPLICIT_PAGE_OF_HINT_RE.search(line) is not None
            and (tok := parse_page_of_line(line)) is not None
        ]
    )
    if len(pof_markers) >= 2:
        is_pof_footer = is_page_of_footer_layout(lines, [i for i, _t in pof_markers])
        matched_positions = [
            pos for pos, (_i, tok) in enumerate(pof_markers) if tok in allowed_tokens
        ]
        if matched_positions:
            collected: list[str] = []
            total_chars = 0
            clipped = False
            for pos in matched_positions:
                if is_pof_footer:
                    seg_start = pof_markers[pos - 1][0] + 1 if pos > 0 else 0
                    seg_end = pof_markers[pos][0]
                else:
                    seg_start = pof_markers[pos][0] + 1
                    seg_end = pof_markers[pos + 1][0] if pos + 1 < len(pof_markers) else len(lines)
                for idx in range(seg_start, seg_end):
                    stripped = lines[idx].strip()
                    if not stripped:
                        continue
                    total_chars, clipped = _append_clipped(
                        collected, stripped, total_chars, max_page_chars
                    )
                    if clipped:
                        break
                if clipped:
                    break
            if collected:
                return "\n".join(collected), target_tok, clipped, True

    # 1. Explicit page boundary headers: "[p. 12]", "--- Page 12 ---", "[Page 12]", "Page 12", "[p. iv]".
    explicit_idx: int | None = None
    explicit_rest = ""
    explicit_header_count = 0
    for idx, line in enumerate(lines):
        m = EXPLICIT_PAGE_HEADER_RE.match(line.strip())
        if m is not None:
            explicit_header_count += 1
            if explicit_idx is None and m.group(1).casefold() in allowed_tokens:
                explicit_idx = idx
                explicit_rest = m.group(2).strip()
    has_multi_explicit_headers = explicit_header_count >= 2
    if explicit_idx is not None:
        collected = []
        total_chars = 0
        clipped = False
        if explicit_rest:
            total_chars, clipped = _append_clipped(
                collected, explicit_rest, total_chars, max_page_chars
            )
            if clipped:
                return "\n".join(collected), target_tok, True, True
        for idx in range(explicit_idx + 1, len(lines)):
            stripped = lines[idx].strip()
            if not stripped:
                continue
            m_hdr = EXPLICIT_PAGE_HEADER_RE.match(stripped)
            if m_hdr is not None:
                if m_hdr.group(1).casefold() in allowed_tokens:
                    rest = m_hdr.group(2).strip()
                    if rest:
                        total_chars, clipped = _append_clipped(
                            collected, rest, total_chars, max_page_chars
                        )
                        if clipped:
                            break
                    continue
                break
            pof_tok = parse_page_of_line(stripped)
            if pof_tok is not None:
                if pof_tok in allowed_tokens:
                    continue
                break
            if not has_multi_explicit_headers and _is_nearby_other_page(
                lines, idx, stripped, allowed_tokens, target_tok
            ):
                break
            total_chars, clipped = _append_clipped(collected, stripped, total_chars, max_page_chars)
            if clipped:
                break
        if collected:
            return "\n".join(collected), target_tok, clipped, True

    # 2. Standalone numeric/Roman page lines, detecting footer vs header orientation.
    standalone_idx: int | None = None
    fallback_standalone_idx: int | None = None
    for idx, line in enumerate(lines):
        tok = standalone_page_token(line)
        if tok is not None and tok in allowed_tokens:
            if fallback_standalone_idx is None:
                fallback_standalone_idx = idx
            if not looks_like_non_page_standalone_digit(lines, idx):
                standalone_idx = idx
                break
    if standalone_idx is None:
        standalone_idx = fallback_standalone_idx

    if standalone_idx is not None:
        non_empty = [(idx, line.strip()) for idx, line in enumerate(lines) if line.strip()]
        last_is_standalone = bool(non_empty and standalone_page_token(non_empty[-1][1]))
        first_is_standalone = bool(non_empty and standalone_page_token(non_empty[0][1]))
        is_footer = last_is_standalone and (not first_is_standalone or len(non_empty) >= 2)
        has_prose_before = any(
            standalone_page_token(text) is None for idx, text in non_empty if idx < standalone_idx
        )
        has_prose_after = any(
            standalone_page_token(text) is None for idx, text in non_empty if idx > standalone_idx
        )
        if is_footer and has_prose_before:
            collected_rev: list[str] = []
            total_chars = 0
            clipped = False
            for idx in range(standalone_idx - 1, -1, -1):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                if _is_nearby_other_page(
                    lines, idx, stripped, allowed_tokens, target_tok
                ) or EXPLICIT_PAGE_HEADER_RE.match(stripped):
                    break
                if total_chars + len(stripped) + 1 > max_page_chars:
                    clipped = True
                    break
                collected_rev.append(stripped)
                total_chars += len(stripped) + 1
            if collected_rev:
                return "\n".join(reversed(collected_rev)), target_tok, clipped, False
        elif has_prose_after:
            collected = []
            total_chars = 0
            clipped = False
            for idx in range(standalone_idx + 1, len(lines)):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                if _is_nearby_other_page(
                    lines, idx, stripped, allowed_tokens, target_tok
                ) or EXPLICIT_PAGE_HEADER_RE.match(stripped):
                    break
                if total_chars + len(stripped) + 1 > max_page_chars:
                    remaining = max_page_chars - total_chars
                    if remaining > 0:
                        collected.append(stripped[:remaining])
                    clipped = True
                    break
                collected.append(stripped)
                total_chars += len(stripped) + 1
            if collected:
                return "\n".join(collected), target_tok, clipped, False

    # 2b. Running headers with embedded folios (e.g. "14   J. Smith").
    hdr_idx = find_running_header_start(lines, allowed_tokens)
    if hdr_idx is not None:
        collected = []
        total_chars = 0
        clipped = False
        for idx in range(hdr_idx + 1, len(lines)):
            stripped = lines[idx].strip()
            if not stripped:
                continue
            next_tok = running_header_page_token(stripped)
            if next_tok is not None and next_tok.casefold() not in allowed_tokens:
                break
            if EXPLICIT_PAGE_HEADER_RE.match(stripped):
                break
            total_chars, clipped = _append_clipped(collected, stripped, total_chars, max_page_chars)
            if clipped:
                break
        if collected:
            return "\n".join(collected), target_tok, clipped, False

    # 3. Inline "Page N" / "p. N" fallback when no standalone page markers exist.
    if any(standalone_page_token(line) is not None for line in lines):
        return None, None, False, False
    fallback_re = re.compile(
        rf"(?:\bpages?\s++{re.escape(target_tok)}\b|\bp\.\s*+{re.escape(target_tok)}\b)",
        re.IGNORECASE,
    )
    start_idx = next((idx for idx, line in enumerate(lines) if fallback_re.search(line)), None)
    if start_idx is None:
        return None, None, False, False
    first_line = lines[start_idx].strip()
    if len(first_line) > max_page_chars:
        return first_line[:max_page_chars], target_tok, True, False
    collected = [first_line]
    total_chars = len(first_line)
    clipped = False
    for idx in range(start_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if EXPLICIT_PAGE_HEADER_RE.match(stripped):
            break
        if total_chars + len(stripped) + 1 > max_page_chars:
            remaining = max_page_chars - total_chars - 1
            if remaining > 0:
                collected.append(stripped[:remaining])
            clipped = True
            break
        collected.append(stripped)
        total_chars += len(stripped) + 1
    return "\n".join(collected), target_tok, clipped, False


def extract_full_page_text(
    source_text: str,
    page: str,
    *,
    max_page_chars: int = 12_000,
) -> str | None:
    """Extract the full cited page text up to ``max_page_chars`` with hyphen wraps rejoined."""
    if not isinstance(source_text, str) or not source_text.strip():
        return None
    if not isinstance(page, str) or not page.strip() or max_page_chars <= 0:
        return None
    extracted, _tok, _clipped, _explicit = extract_full_page_text_raw(
        source_text, page, max_page_chars=max_page_chars
    )
    return None if extracted is None else HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", extracted)
