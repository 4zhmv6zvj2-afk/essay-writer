"""Pure leaf page-seam boilerplate stripping, Roman folio, and quote-normalization helpers."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from essay_writer.domain.quote_grounding import (
    SPACED_PERCENT_RE,
    contains_negation_cue,
    is_non_footnote_dot_word,
)
from essay_writer.domain.text_norm import (
    LIGATURE_SOFT_HYPHEN_TRANS as LIGATURE_SOFT_HYPHEN_TRANS,
)
from essay_writer.domain.text_norm import ZERO_WIDTH_TRANS as ZERO_WIDTH_TRANS

_ROMAN_PAIRS = tuple(zip((90, 50, 40, 10, 9, 5, 4, 1), "xc l xl x ix v iv i".split(), strict=True))


def format_roman_page(value: int) -> str | None:
    """Format an integer in 1..99 as a canonical lowercase Roman front-matter folio."""
    if isinstance(value, bool) or not (1 <= value <= 99):
        return None
    out: list[str] = []
    for num, sym in _ROMAN_PAIRS:
        q, value = divmod(value, num)
        out.append(sym * q)
    return "".join(out)


_ROMAN_PAGE_VALUES = {r: n for n in range(1, 100) if (r := format_roman_page(n))}


def parse_roman_page(token: str) -> int | None:
    """Parse a canonical lowercase Roman front-matter folio (i..xcix) to 1..99, else None."""
    return _ROMAN_PAGE_VALUES.get(token) if 0 < len(token) <= 9 else None


_PDF_WS = r"[ \t\u00a0\u2000-\u200a\u202f\u205f]"
LINEBREAK_HYPHEN_RE = re.compile(
    rf"(?<=[^\W\d_])[-\u2010\u2011\u00ad]{_PDF_WS}*+\r?\n{_PDF_WS}*+(?=[^\W\d_])"
)
_SOFT_HYPHEN_INLINE_WS_RE = re.compile(rf"(?<=[^\W\d_])\u00ad{_PDF_WS}++([^\W\d_])")
_SPACE_AFTER_HYPHEN_RE = re.compile(rf"(?<=[^\W\d_])[-\u2010\u2011]{_PDF_WS}++([^\W\d_])")
TRAILING_HYPHEN_WRAP_RE = re.compile(rf"(?<=[^\W\d_])[-\u2010\u2011\u00ad]{_PDF_WS}*+\Z")
_SOFT_HYPHEN_NEGATION_WORDS = frozenset(
    "not no nor never neither cannot without hardly barely scarcely rarely seldom none nothing".split()
)
SOFT_HYPHEN_MULTI_WORD_NEGATIONS = frozenset({("failed", "to"), ("unable", "to"), ("lack", "of")})
_MULTI_SOFT_HYPHEN_RE = re.compile(r"\u00ad{2,}")
_EXPLICIT_PAGE_BOUNDARY_RE = re.compile(
    r"^(?:---\s*+)?(?:\[\s*+)?(?:pages?|pp?\.)\s++([0-9]{1,5}|[ivxlc]{1,9})\b"
    r"(?:\s*+of\s++([0-9]{1,5}))?(?:\s*+[-–—]\s*+(?:[0-9]{1,5}|[ivxlc]{1,9}))?\s*+\]?(?:\s*+---)?$",
    re.IGNORECASE,
)
_BARE_N_OF_M_RE = re.compile(r"^([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})$")
_INLINE_PAGE_OF_M_RE = re.compile(
    r"\bpage[ \t]++([1-9]\d{0,3})[ \t]++of[ \t]++([1-9]\d{0,3})(?![A-Za-z0-9])", re.IGNORECASE
)
_PROSE_BEFORE_PAGE_WORDS = frozenset("on see at from in of the by per after before within".split())
_SEAM_HEADER_META_RE = re.compile(
    r"(?:\bdoi\s*:|\b10\.\d{4,9}/|\bissn\b|\bisbn\b|\bcopyright\b|\u00a9|"
    r"\ball\s++rights\s++reserved\b|\bdownloaded\s++from\b|\bavailable\s++online\b|"
    r"\bpublished\s++by\b|\barxiv\s*:|\bpreprint\b|https?://)",
    re.IGNORECASE,
)
_SEAM_STRUCT_SEP_RE = re.compile(r"[|\u00b7\u2022\t]|\s{2,}")
_SEAM_BEFORE_SEP_RE = re.compile(r"(?:[|\u00b7\u2022\u2013\u2014\-/\t]|\s{2,})\Z")
_SEAM_BIBLIO_HINT_RE = re.compile(r"(?:\((?:1[6-9]|20)\d{2}[a-z]?\)|\b\d{1,4}\s*:\s*\d{1,6}\b)")
_SEAM_SENTENCE_END_RE = re.compile(r"[.!?][\"'\u201d\u2019)\]]*\Z")
_SEAM_DIGITS_RE = re.compile(r"\d+")
_SEAM_DASH_TRANS = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212", "------")
_SEAM_MAX_HEADER_CHARS = 240
_SEAM_EDGE_LINES = 3
_SEAM_MAX_PAGES = 512
_SEAM_MAX_ALT_SKELETONS = 256
_FOOTNOTE_ABBREV_BEFORE_DOT = frozenset(
    "pp no nos vol vols fig figs sec ch art eq col tab ed eds ff ll pt ver rev par para app ref "
    "num vs cf al pg nr chap fn note item row ex step case line box list act label".split()
)
_ASCII_FN_PAT = r"[1-9]\d{0,2}(?:[,\u2013-][1-9]\d{0,2}){0,4}"
_UNI_FN_PAT = (
    r"[\u00b9\u00b2\u00b3\u2074-\u2079][\u00b9\u00b2\u00b3\u2070\u2074-\u2079]{0,2}"
    r"(?:[,\u207b\u2013-][\u00b9\u00b2\u00b3\u2074-\u2079][\u00b9\u00b2\u00b3\u2070\u2074-\u2079]{0,2}){0,4}"
)
_FN_MARKER_PAT = rf"(?:{_ASCII_FN_PAT}|{_UNI_FN_PAT})"
_PUNCT_FOOTNOTE_SUP_RE = re.compile(
    rf"(?:(?P<prev>[^\W\d_]|[\u201d\u2019)\]]|(?<=[^\W\d_])['\"])(?P<punct>[.,;:?!'\"\u201d\u2019]){_FN_MARKER_PAT}"
    rf"|(?P<qprev>(?<=\S)[.,?!])(?P<qpunct>['\"\u201d\u2019]){_FN_MARKER_PAT}"
    rf"|(?P<nprev>\d)(?P<npunct>[%;?!\u201d\u2019]){_FN_MARKER_PAT}"
    rf"|(?P<uprev>\d)(?P<upunct>[.,:]){_UNI_FN_PAT})"
    r"(?=\s|\Z|[)\]\u2014\u2013])"
)
_EDITORIAL_CAP_BRACKET_RE = re.compile(r"\[([^\W\d_])\]")
_SIC_BRACKET_RE = re.compile(r"(?i)\[sic\]")
_SPACE_BEFORE_CLOSING_PUNCT_RE = re.compile(r" ([),.;:!?\]])")
_SPACE_AFTER_OPEN_BRACKET_RE = re.compile(r"([(\[]) ")
_QUOTE_NORM_TRANS: dict[int, int | str | None] = {
    **str.maketrans(
        "\u201c\u201d\u201e\u201f\u2018\u2019\u201a\u201b"
        "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"
        "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
        "\u25e6\u00ba\u02da",
        "\"\"\"\"''''               -------\u00b0\u00b0\u00b0",
    ),
    **LIGATURE_SOFT_HYPHEN_TRANS,
}


def alpha_word_before(text: str, pos: int) -> str:
    """Return the casefolded alphabetic/apostrophe word immediately preceding ``pos``."""
    scan = pos - 1
    while scan >= max(0, pos - 16) and (text[scan].isalpha() or text[scan] in "'\u2019"):
        scan -= 1
    return text[scan + 1 : pos].casefold().replace("\u2019", "'")


def alpha_word_after(text: str, pos: int) -> str:
    """Return the casefolded alphabetic/apostrophe word starting at ``pos``."""
    end = pos
    while end < min(len(text), pos + 16) and (text[end].isalpha() or text[end] in "'\u2019"):
        end += 1
    return text[pos:end].casefold().replace("\u2019", "'")


def is_negation_word(word: str) -> bool:
    """Return True if ``word`` is a negation cue or ``n't`` contraction."""
    return word in _SOFT_HYPHEN_NEGATION_WORDS or word.endswith("n't")


def _touches_neg(text: str, start: int, end: int) -> bool:
    before, after = alpha_word_before(text, start), alpha_word_after(text, end)
    return (
        is_negation_word(before)
        or is_negation_word(after)
        or (before, after) in SOFT_HYPHEN_MULTI_WORD_NEGATIONS
    )


def _sub_linebreak_hyphens(text: str) -> str:
    return LINEBREAK_HYPHEN_RE.sub(
        lambda m: " " if _touches_neg(text, m.start(), m.end()) else "", text
    )


def join_soft_hyphen_wraps(text: str) -> str:
    """Join soft-hyphen (U+00AD) line/whitespace wraps cleanly without merging negation cues."""
    if "\u00ad" not in text:
        return text
    cleaned = _MULTI_SOFT_HYPHEN_RE.sub("\u00ad", text) if "\u00ad\u00ad" in text else text
    if "\n" in cleaned or "\r" in cleaned:
        cleaned = _sub_linebreak_hyphens(cleaned)
    if "\u00ad" not in cleaned:
        return cleaned
    return _SOFT_HYPHEN_INLINE_WS_RE.sub(
        lambda m: (
            m.group(1)
            if m.group(1).islower() and not _touches_neg(cleaned, m.start(), m.start(1))
            else m.group(0)
        ),
        cleaned,
    )


def _seam_skeleton(raw: str) -> str:
    cleaned = " ".join(raw.translate(_SEAM_DASH_TRANS).split()).casefold()
    return _SEAM_DIGITS_RE.sub("#", cleaned) if cleaned else ""


def _is_standalone_seam_folio(line: str) -> bool:
    tok = " ".join(line.split()).strip(" -\u2013\u2014[]()|")
    return 0 < len(tok) <= 12 and (
        (tok.isascii() and tok.isdigit()) or parse_roman_page(tok) is not None
    )


def _is_page_seam_boilerplate_line(line: str) -> bool:
    s = line.strip()
    return 0 < len(s) <= _SEAM_MAX_HEADER_CHARS and (
        parse_page_of_line(s) is not None or _SEAM_HEADER_META_RE.search(s) is not None
    )


def _has_seam_header_structure(line: str, skeleton: str, *, strict: bool = False) -> bool:
    if _is_page_seam_boilerplate_line(line):
        return True
    if contains_negation_cue(line) or _SEAM_SENTENCE_END_RE.search(line):
        return False
    if "#" in skeleton or _SEAM_STRUCT_SEP_RE.search(line):
        return True
    return False if strict else len(line) <= 64


def parse_page_of_line(line: str) -> str | None:
    """Return the page token if ``line`` is an explicit page marker or running ``Page N of M`` line."""
    s = line.strip()
    if not s or len(s) > _SEAM_MAX_HEADER_CHARS:
        return None
    if m_exp := _EXPLICIT_PAGE_BOUNDARY_RE.fullmatch(s):
        lo_s, hi_s = m_exp.group(1), m_exp.group(2)
        if hi_s and lo_s.isascii() and lo_s.isdigit() and int(lo_s) > int(hi_s):
            return None
        return lo_s.casefold()
    if m_bare := _BARE_N_OF_M_RE.fullmatch(s):
        return m_bare.group(1) if int(m_bare.group(1)) <= int(m_bare.group(2)) else None
    if (m_inl := _INLINE_PAGE_OF_M_RE.search(s)) is None or not (
        1 <= int(m_inl.group(1)) <= int(m_inl.group(2))
    ):
        return None
    if _SEAM_SENTENCE_END_RE.search(s) and not _SEAM_HEADER_META_RE.search(s):
        return None
    after = s[m_inl.end() :].strip()
    if after and after[0] not in "|\u00b7\u2022\u2013\u2014-/":
        return None
    pre = s[: m_inl.start()]
    before = pre.strip()
    if before:
        if before.rsplit(None, 1)[-1].casefold().rstrip(",;:") in _PROSE_BEFORE_PAGE_WORDS:
            return None
        meta = _SEAM_HEADER_META_RE.search(before) is not None
        if contains_negation_cue(before) and not meta:
            return None
        if not (meta or _SEAM_BEFORE_SEP_RE.search(pre) or _SEAM_BIBLIO_HINT_RE.search(before)):
            return None
    return m_inl.group(1)


def is_page_of_footer_layout(lines: Sequence[str], marker_indices: Sequence[int]) -> bool:
    """Return True when ``Page N of M`` markers sit at page bottoms (allowing trailing DOI/meta lines)."""
    if not marker_indices:
        return False
    non_empty = [idx for idx, ln in enumerate(lines) if ln.strip()]
    if not non_empty or marker_indices[0] <= non_empty[0]:
        return False
    trailing = [lines[idx].strip() for idx in non_empty if idx > marker_indices[-1]]
    if not trailing:
        return True
    if len(trailing) > 2 or not all(_SEAM_HEADER_META_RE.search(ln) for ln in trailing):
        return False
    # For header layouts with a title line plus trailing DOI/metadata, body prose (not metadata)
    # immediately follows the first Page N of M marker.
    nxt = next((lines[idx].strip() for idx in non_empty if idx > marker_indices[0]), "")
    return bool(nxt) and _SEAM_HEADER_META_RE.search(nxt) is not None


def _strip_edge_lines_across_pages(
    pages: Sequence[str], *, strict_skeletons: bool = True
) -> list[str]:
    if not (2 <= len(pages) <= _SEAM_MAX_PAGES):
        return list(pages)
    page_lines = [p.splitlines() for p in pages]
    edge_sets = [
        (set(ne[:_SEAM_EDGE_LINES]) | set(ne[-_SEAM_EDGE_LINES:]))
        if (ne := [i for i, ln in enumerate(lns) if ln.strip()])
        else set()
        for lns in page_lines
    ]
    skel_pages: dict[str, set[int]] = {}
    skel_raws: dict[str, list[str]] = {}
    folio_pages: set[int] = set()
    folio_tokens: set[str] = set()
    for p_idx, (lines, edges) in enumerate(zip(page_lines, edge_sets, strict=True)):
        for idx in edges:
            raw = lines[idx].strip()
            if not raw or len(raw) > _SEAM_MAX_HEADER_CHARS:
                continue
            if _is_standalone_seam_folio(raw):
                folio_pages.add(p_idx)
                folio_tokens.add(" ".join(raw.split()).strip(" -\u2013\u2014[]()|").casefold())
            elif skel := _seam_skeleton(raw):
                skel_pages.setdefault(skel, set()).add(p_idx)
                skel_raws.setdefault(skel, []).append(raw)

    two_dense = len(pages) != 2 or all(
        sum(1 for ln in lns if ln.strip()) >= 5 for lns in page_lines
    )
    repeated_skels: set[str] = set()
    has_alt = False
    for skel, hit_pages in skel_pages.items():
        if len(hit_pages) < 2:
            continue
        raws = skel_raws[skel]
        ok = all(_has_seam_header_structure(r, skel, strict=strict_skeletons) for r in raws)
        if len(pages) == 2:
            same = len({r.casefold() for r in raws}) == 1
            meta = all(_is_page_seam_boilerplate_line(r) for r in raws)
            bib = same and all(
                _SEAM_BIBLIO_HINT_RE.search(r)
                and not _SEAM_SENTENCE_END_RE.search(r)
                and not contains_negation_cue(r)
                for r in raws
            )
            if not (meta or bib or (two_dense and same and ok)):
                continue
        elif not ok:
            continue
        repeated_skels.add(skel)
        if len(pages) >= 3 and (
            sum(p % 2 == 0 for p in hit_pages) >= 2 or sum(p % 2 for p in hit_pages) >= 2
        ):
            has_alt = True

    if has_alt and len(skel_pages) <= _SEAM_MAX_ALT_SKELETONS:
        toks = {s: set(re.findall(r"[a-z]{3,}", s)) for s in skel_pages}
        for skel, hit in skel_pages.items():
            if skel in repeated_skels or "#" not in skel:
                continue
            if any(
                _SEAM_SENTENCE_END_RE.search(r) or contains_negation_cue(r) for r in skel_raws[skel]
            ):
                continue
            if 1 <= len(toks[skel]) <= 6 and any(
                not op.issubset(hit) and toks[skel].issubset(toks[os_])
                for os_, op in skel_pages.items()
                if os_ != skel
            ):
                repeated_skels.add(skel)

    strip_folios = (len(pages) >= 3 and len(folio_pages) >= 3 and len(folio_tokens) >= 3) or (
        len(pages) == 2
        and bool(repeated_skels)
        and len(folio_pages) >= 2
        and len(folio_tokens) >= 2
    )
    out: list[str] = []
    for lines, edges in zip(page_lines, edge_sets, strict=True):
        kept = [
            ln
            for idx, ln in enumerate(lines)
            if not (
                idx in edges
                and 0 < len(raw := ln.strip()) <= _SEAM_MAX_HEADER_CHARS
                and (
                    _is_page_seam_boilerplate_line(raw)
                    or (strip_folios and _is_standalone_seam_folio(raw))
                    or (_seam_skeleton(raw) in repeated_skels and not contains_negation_cue(raw))
                )
            )
        ]
        out.append("\n".join(kept))
    return out


def strip_page_seam_pair(left_page: str, right_page: str) -> tuple[str, str]:
    """Strip boilerplate/repeated running headers and footers strictly at two adjacent page edges."""
    left, right = _strip_edge_lines_across_pages((left_page, right_page), strict_skeletons=True)
    return left, right


def strip_page_seam_boilerplate(text: str) -> str:
    """Build a secondary page-seam-stripped view when explicit page boundaries exist."""
    if not text:
        return text
    if "\f" in text:
        pages: list[str] = text.split("\f", _SEAM_MAX_PAGES + 1)
    else:
        lines = text.splitlines()
        markers = [idx for idx, ln in enumerate(lines) if parse_page_of_line(ln) is not None]
        if not (2 <= len(markers) <= _SEAM_MAX_PAGES):
            return text
        if is_page_of_footer_layout(lines, markers):
            pages = []
            prev = 0
            for m_idx in markers:
                pages.append("\n".join(lines[prev:m_idx]))
                prev = m_idx + 1
            if prev < len(lines) and (tail := "\n".join(lines[prev:])).strip():
                pages.append(tail)
        else:
            head = "\n".join(lines[: markers[0]]) if markers[0] > 0 else ""
            pages = [head] if head.strip() else []
            pages.extend(
                "\n".join(lines[m + 1 : markers[i + 1] if i + 1 < len(markers) else len(lines)])
                for i, m in enumerate(markers)
            )
    if not (2 <= len(pages) <= _SEAM_MAX_PAGES):
        return text
    cleaned = _strip_edge_lines_across_pages(pages, strict_skeletons=True)
    return "\n".join(page for page in cleaned if page.strip())


def _normalize_quote(text: str, *, collapse_hyphen_wraps: bool) -> str:
    cleaned = unicodedata.normalize("NFC", text).translate(ZERO_WIDTH_TRANS)
    if "\u00ad" in cleaned:
        cleaned = join_soft_hyphen_wraps(cleaned)
    if "\n" in cleaned or "\r" in cleaned:
        cleaned = _sub_linebreak_hyphens(cleaned)
    if collapse_hyphen_wraps:
        cleaned = _SPACE_AFTER_HYPHEN_RE.sub(
            lambda m: (
                m.group(1)
                if m.group(1).islower() and not _touches_neg(cleaned, m.start(), m.start(1))
                else m.group(0)
            ),
            cleaned,
        )
    if "\u2014" in cleaned or "\u2015" in cleaned:
        cleaned = cleaned.replace("\u2014", " - ").replace("\u2015", " - ")
    cleaned = cleaned.translate(_QUOTE_NORM_TRANS).replace("\u2026", "...")
    if "[" in cleaned:
        cleaned = _SIC_BRACKET_RE.sub("", _EDITORIAL_CAP_BRACKET_RE.sub(r"\1", cleaned))
    if "%" in cleaned:
        cleaned = SPACED_PERCENT_RE.sub("%", cleaned)
    normalized = " ".join(cleaned.split()).strip().casefold()
    normalized = _SPACE_BEFORE_CLOSING_PUNCT_RE.sub(r"\1", normalized)
    return _SPACE_AFTER_OPEN_BRACKET_RE.sub(r"\1", normalized)


def normalize_quote_text(text: str) -> str:
    """Normalize PDF line-break hyphens, ligatures, soft hyphens, irregular spaces, and quotes."""
    return _normalize_quote(text, collapse_hyphen_wraps=False)


def normalize_quote_text_with_hyphen_wraps(text: str) -> str:
    """Normalize quote text after collapsing strictly ``<letter>- <lowercase_letter>`` PDF wraps."""
    return _normalize_quote(
        text, collapse_hyphen_wraps=any(ch in text for ch in ("-", "\u2010", "\u2011", "\u00ad"))
    )


def strip_punctuation_footnote_superscripts(text: str) -> str:
    """Strip strictly punctuation-attached footnote superscripts from source text."""
    if not text:
        return text

    def _replace(match: re.Match[str]) -> str:
        if (qprev := match.group("qprev")) is not None:
            return qprev + match.group("qpunct")
        if (nprev := match.group("nprev")) is not None:
            return nprev + match.group("npunct")
        if (uprev := match.group("uprev")) is not None:
            return uprev + match.group("upunct")
        punct = match.group("punct")
        prev = match.group("prev")
        if punct == ":" and prev in (")", "]"):
            return match.group(0)
        if punct in (".", ":") and prev.isalpha():
            pos = match.start("punct")
            scan = pos - 1
            while scan >= max(0, pos - 16) and text[scan].isalpha():
                scan -= 1
            word = text[scan + 1 : pos].casefold()
            if pos - (scan + 1) <= 1 or (
                punct == "."
                and (
                    word in _FOOTNOTE_ABBREV_BEFORE_DOT
                    or is_non_footnote_dot_word(word, roman_value=parse_roman_page(word))
                )
            ):
                return match.group(0)
        return prev + punct

    return _PUNCT_FOOTNOTE_SUP_RE.sub(_replace, text)


def normalized_page_quote_variants(text: str) -> list[str]:
    """Return deduplicated normalized quote views for a single page (plain, wrapped, footnote-stripped)."""
    out: list[str] = []
    seen: set[str] = set()
    stripped_fn = strip_punctuation_footnote_superscripts(text)
    raw_variants = (text, stripped_fn) if stripped_fn != text else (text,)
    for raw in raw_variants:
        for norm in (normalize_quote_text(raw), normalize_quote_text_with_hyphen_wraps(raw)):
            if norm and norm not in seen:
                seen.add(norm)
                out.append(norm)
    return out
