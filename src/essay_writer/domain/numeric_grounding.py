"""Public numeric sign, scale, range, and running-header page-scope grounding helpers.

Extracted from ``source_relevance.py`` so numeric normalization stays linear O(N),
typed, and self-contained without growing ``source_relevance.py``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Collection, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Final

from essay_writer.domain.text_norm import LIGATURE_SOFT_HYPHEN_TRANS

HYPHEN_LINEWRAP_EXT_RE: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z])[-\u2010\u2011\u00ad][ \t]*+\r?\n[ \t]*+([a-z])"
)
_RANGE_LHS_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:%|percent|per\s+cent|\d(?:[ \t]*+"
    r"(?:k|thousand|mm|m|mn|million|b|bn|billion|t|tn|trillion|usd|gbp|eur|aud|hkd))?)\Z",
    re.IGNORECASE,
)
_NUM_CORE = r"(?:\d++(?:[,\u00a0\u2009\u202f]\d{3})*+(?:\.\d++)?|\.\d++)"
_SCALE_CORE = r"(k|thousand|mm|m|mn|million|b|bn|billion|t|tn|trillion)"

PERCENT_RANGE_FACT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,])([-+\u2212])?({_NUM_CORE})(?:\s*+[\u2013\u2014]\s*+|\s++-\s++|-)"
    rf"([-+\u2212])?({_NUM_CORE})\s*+(?:%|percent\b|per\s++cent\b)",
    re.IGNORECASE,
)
PERCENT_FACT_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,])(?:([-+\u2212])([ \t]*+))?({_NUM_CORE})\s*+(?:%|percent\b|per\s++cent\b)",
    re.IGNORECASE,
)
SAMPLE_SIZE_FACT_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9_])[nN]\s*+=\s*+({_NUM_CORE})(?![A-Za-z0-9%])"
)
CURRENCY_PREFIX_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9])(?:([-+\u2212])([ \t]*+))?(US\$|AU\$|HK\$|\$|£|€|USD|GBP|EUR|AUD|HKD)"
    rf"[ \t]*+(?:([-+\u2212])[ \t]*+)?({_NUM_CORE})(?:\s*+{_SCALE_CORE})?(?![A-Za-z0-9%])",
    re.IGNORECASE,
)
CURRENCY_SUFFIX_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,$£€])(?:([-+\u2212])([ \t]*+))?({_NUM_CORE})(?:\s*+{_SCALE_CORE})?"
    rf"\s*+(USD|GBP|EUR|AUD|HKD)\b",
    re.IGNORECASE,
)
_THIN_THOUSANDS_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=\d)[\u00a0\u2009\u202f](?=\d{3}(?!\d))"
)
_RUNNING_HDR_LEAD_FOLIO_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([1-9]\d{0,4})(?:\s{2,}|\t|\s*[|\u00b7\u2022\u2014\u2013]\s*)(\S[^\n]{0,120})\s*$"
)
_RUNNING_HDR_TRAIL_FOLIO_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(\S[^\n]{0,120}?)(?:\s{2,}|\t|\s*[|\u00b7\u2022\u2014\u2013]\s*)([1-9]\d{0,4})\s*$"
)
_RUNNING_HDR_AUTHOR_INITIAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([1-9]\d{0,4}) ([A-Z]\. (?:[A-Z]\. )?[A-Z][A-Za-z'\u2019\-]{1,40})\s*$"
)
_SPACE_THOUSANDS_TRANS: Final[dict[int, int | None]] = str.maketrans("", "", ",\u00a0\u2009\u202f")
CURRENCY_CANONICAL: Final[dict[str, str]] = {
    "$": "$",
    "us$": "$",
    "usd": "$",
    "£": "£",
    "gbp": "£",
    "€": "€",
    "eur": "€",
    "au$": "AUD ",
    "aud": "AUD ",
    "hk$": "HKD ",
    "hkd": "HKD ",
}
_SCALE_CANONICAL: Final[dict[str, str]] = {
    "k": "k",
    "thousand": "k",
    "m": "m",
    "mm": "m",
    "mn": "m",
    "million": "m",
    "b": "bn",
    "bn": "bn",
    "billion": "bn",
    "t": "tn",
    "tn": "tn",
    "trillion": "tn",
}


def canonical_scale(raw_scale: str | None) -> str:
    """Normalize shorthand or word magnitude suffixes to canonical short tokens."""
    if not raw_scale:
        return ""
    return _SCALE_CANONICAL.get(raw_scale.casefold(), "")


def round_half_up_signed_int(raw_num: str, sign: str = "") -> str | None:
    """Round magnitude half-up to integer while preserving negative sign on non-zero values."""
    cleaned = raw_num.translate(_SPACE_THOUSANDS_TRANS).strip()
    if not cleaned:
        return None
    if cleaned.startswith("."):
        cleaned = "0" + cleaned
    int_part = cleaned.split(".", 1)[0].lstrip("+-")
    if len(int_part) > 18:
        return None
    try:
        dec = Decimal(cleaned)
        mag = int(dec.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None
    if sign in ("-", "\u2212") and dec != 0:
        return f"-{mag}"
    return str(mag)


def unwrap_line_hyphens(text: str, *, strip_soft_hyphen: bool = False) -> str:
    """Join hyphen/soft-hyphen line-wraps in O(N), skipping regex work on single-line text."""
    out = HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", text) if "\n" in text else text
    if strip_soft_hyphen and "\u00ad" in out:
        return out.replace("\u00ad", "")
    return out


def _unary_sign(cleaned: str, sign_pos: int, sign_char: str, *, gap: str) -> str:
    if not sign_char:
        return ""
    if sign_char in ("-", "\u2212"):
        tight_left = sign_pos > 0 and cleaned[sign_pos - 1] not in (" ", "\t")
        if gap or tight_left:
            prev = cleaned[max(0, sign_pos - 64) : sign_pos].rstrip(" \t")
            if prev and _RANGE_LHS_RE.search(prev) is not None:
                return ""
    return sign_char


def running_header_page_token(line: str) -> str | None:
    """Extract a folio from running headers such as ``14   J. Smith`` or ``Title   15``."""
    stripped = line.strip()
    if not stripped or len(stripped) > 140 or "%" in stripped:
        return None
    lead = _RUNNING_HDR_LEAD_FOLIO_RE.match(stripped)
    if lead is not None:
        rest = lead.group(2)
        if any(ch.isalpha() for ch in rest) and not rest.endswith((".", "!", "?")):
            return lead.group(1)
    trail = _RUNNING_HDR_TRAIL_FOLIO_RE.match(stripped)
    if trail is not None:
        head = trail.group(1)
        if any(ch.isalpha() for ch in head) and not head.endswith((".", "!", "?")):
            return trail.group(2)
    author_lead = _RUNNING_HDR_AUTHOR_INITIAL_RE.match(stripped)
    if author_lead is not None:
        return author_lead.group(1)
    return None


def find_running_header_start(lines: Sequence[str], allowed_tokens: Collection[str]) -> int | None:
    """Return the first line matching ``allowed_tokens`` when >=2 distinct headers exist."""
    hdr_matches: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        tok = running_header_page_token(line)
        if tok is not None:
            hdr_matches.append((idx, tok.casefold()))
    if len({tok for _i, tok in hdr_matches}) < 2:
        return None
    for idx, tok in hdr_matches:
        if tok in allowed_tokens:
            return idx
    return None


def extract_numeric_facts_v2(
    text: str,
    *,
    clean_text_fn: Callable[[str], str] | None = None,
    bidi_trans: dict[int, int | None] | None = None,
) -> tuple[str, ...]:
    """Extract signed, scaled, half-up-rounded numeric facts in linear O(N) time."""
    if not isinstance(text, str) or not text:
        return ()
    dehyphenated = unwrap_line_hyphens(text).translate(LIGATURE_SOFT_HYPHEN_TRANS)
    dehyphenated = _THIN_THOUSANDS_RE.sub("", dehyphenated)
    cleaned = clean_text_fn(dehyphenated) if clean_text_fn is not None else dehyphenated
    cleaned = unicodedata.normalize("NFC", cleaned)
    if bidi_trans:
        cleaned = cleaned.translate(bidi_trans)

    hits: list[tuple[int, str]] = []
    range_spans: list[tuple[int, int]] = []
    for m in PERCENT_RANGE_FACT_RE.finditer(cleaned):
        range_spans.append((m.start(), m.end()))
        lo = round_half_up_signed_int(m.group(2), m.group(1) or "")
        hi = round_half_up_signed_int(m.group(4), m.group(3) or "")
        if lo is not None:
            hits.append((m.start(), f"{lo}%"))
        if hi is not None:
            hits.append((m.start(4), f"{hi}%"))

    range_idx = 0
    for m in PERCENT_FACT_EXT_RE.finditer(cleaned):
        start = m.start()
        while range_idx < len(range_spans) and range_spans[range_idx][1] <= start:
            range_idx += 1
        if range_idx < len(range_spans) and range_spans[range_idx][0] <= start:
            continue
        sign = _unary_sign(cleaned, m.start(1), m.group(1) or "", gap=m.group(2) or "")
        val = round_half_up_signed_int(m.group(3), sign)
        if val is not None:
            hits.append((start, f"{val}%"))

    for m in SAMPLE_SIZE_FACT_EXT_RE.finditer(cleaned):
        val = round_half_up_signed_int(m.group(1))
        if val is not None:
            hits.append((m.start(), f"n={val}"))

    suffix_spans: list[tuple[int, int]] = []
    for m in CURRENCY_SUFFIX_EXT_RE.finditer(cleaned):
        sign = _unary_sign(cleaned, m.start(1), m.group(1) or "", gap=m.group(2) or "")
        val = round_half_up_signed_int(m.group(3), sign)
        scale = canonical_scale(m.group(4))
        unit = CURRENCY_CANONICAL.get(m.group(5).casefold())
        if unit is not None and val is not None:
            suffix_spans.append((m.start(), m.end()))
            neg = "-" if val.startswith("-") else ""
            mag = val[1:] if neg else val
            hits.append((m.start(), f"{neg}{unit}{mag}{scale}"))

    suffix_idx = 0
    for m in CURRENCY_PREFIX_EXT_RE.finditer(cleaned):
        start, end = m.start(), m.end()
        while suffix_idx < len(suffix_spans) and suffix_spans[suffix_idx][1] <= start:
            suffix_idx += 1
        if suffix_idx < len(suffix_spans) and suffix_spans[suffix_idx][0] < end:
            continue
        pre_sign = m.group(1) or ""
        post_sign = m.group(4) or ""
        sign = (
            post_sign
            if (pre_sign and post_sign)
            else (post_sign or _unary_sign(cleaned, m.start(1), pre_sign, gap=m.group(2) or ""))
        )
        unit = CURRENCY_CANONICAL.get(m.group(3).casefold())
        val = round_half_up_signed_int(m.group(5), sign)
        scale = canonical_scale(m.group(6))
        if unit is not None and val is not None:
            neg = "-" if val.startswith("-") else ""
            mag = val[1:] if neg else val
            hits.append((start, f"{neg}{unit}{mag}{scale}"))

    if not hits:
        return ()
    hits.sort(key=lambda item: item[0])
    return tuple(dict.fromkeys(label for _pos, label in hits))


_PASSAGE_NUM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])\d+(?:\.\d+)?(?![A-Za-z0-9])"
)


def extract_passage_raw_nums(text: str) -> frozenset[str]:
    """Return non-year numeric tokens from ``text`` for passage-window centering."""
    return frozenset(
        tok
        for tok in _PASSAGE_NUM_RE.findall(text)
        if not (len(tok) == 4 and tok.isdigit() and 1900 <= int(tok) <= 2099)
    )


def select_best_weighted_span(
    segments: Sequence[str],
    seg_matched_terms: Sequence[frozenset[str]],
    seg_matched_bigrams: Sequence[frozenset[tuple[str, str]]],
    q_weights: dict[str, float],
    max_chars: int,
) -> tuple[float, tuple[int, int], tuple[str, ...]]:
    """Select the highest-scoring segment window up to ``max_chars`` in linear O(N) time."""
    term_counts: dict[str, int] = {}
    bigram_counts: dict[tuple[str, str], int] = {}
    unique_term_weight = 0.0
    unique_bigram_count = 0
    total_term_hits = 0
    best_score = -1.0
    best_span = (0, 0)
    best_terms: tuple[str, ...] = ()
    left = 0
    window_chars = 0

    def _shift_seg(idx: int, delta: int) -> None:
        nonlocal unique_term_weight, unique_bigram_count, total_term_hits
        for tok in seg_matched_terms[idx]:
            prev = term_counts.get(tok, 0)
            nxt = prev + delta
            if prev == 0 and nxt > 0:
                unique_term_weight += q_weights[tok]
            elif prev > 0 and nxt <= 0:
                unique_term_weight -= q_weights[tok]
            if nxt > 0:
                term_counts[tok] = nxt
            else:
                term_counts.pop(tok, None)
            total_term_hits += delta
        for bg in seg_matched_bigrams[idx]:
            prev_b = bigram_counts.get(bg, 0)
            nxt_b = prev_b + delta
            if prev_b == 0 and nxt_b > 0:
                unique_bigram_count += 1
            elif prev_b > 0 and nxt_b <= 0:
                unique_bigram_count -= 1
            if nxt_b > 0:
                bigram_counts[bg] = nxt_b
            else:
                bigram_counts.pop(bg, None)

    for right, seg in enumerate(segments):
        seg_len = len(seg)
        window_chars += seg_len if right == left else (seg_len + 1)
        _shift_seg(right, 1)

        while left < right and window_chars > max_chars:
            window_chars -= len(segments[left]) + 1
            _shift_seg(left, -1)
            left += 1

        if unique_term_weight > 0.0:
            window_score = (
                unique_term_weight + (0.6 * unique_bigram_count) + (0.05 * total_term_hits)
            )
            if window_score > best_score:
                best_score = window_score
                best_span = (left, right)
                best_terms = tuple(
                    dict.fromkeys(
                        tok[3:] if tok.startswith(("\0f:", "\0r:")) else tok
                        for tok in q_weights
                        if tok in term_counts
                    )
                )

    return best_score, best_span, best_terms
