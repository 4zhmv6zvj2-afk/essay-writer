"""Shared legal and formatting helpers across ``camp_cite.styles`` packages."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Final, Protocol

from camp_cite.coerce import normalize_source_type, sanitize_text_field
from camp_cite.model import Contributor, PartialDate, SourceCard, SourceType
from camp_cite.names import fold_sort_text, normalize_surname_case

CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")
US_REPORTS_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b")
EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_CHAT_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\bchat\b", re.IGNORECASE)
_AI_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:ai|llm|generative)\b", re.IGNORECASE)
_AI_GENRE_HINTS: Final[tuple[str, ...]] = (
    "generative ai",
    "large language model",
    "llm",
    "ai chat",
    "ai model",
    "chatbot",
)
_AI_RAW_TYPE_ALIASES: Final[frozenset[str]] = frozenset({"llm", "generative_ai", "ai"})
_NON_AI_SOFTWARE_GENRES: Final[frozenset[str]] = frozenset(
    {"computer software", "computer program", "mobile app", "software", "app"}
)
_JURISDICTION_TOKENS: Final[dict[str, tuple[str, ...]]] = {
    "UK": ("c. ", "ukpga", "uksi", "united kingdom", "(uk)"),
    "HK": ("cap.", "ordinance", "hong kong", "(hk)"),
    "CN": ("people's republic of china", "china", "prc", "order no."),
    "AU": ("(cth)", "australia", "(nsw)", "(vic)", "(qld)"),
    "US": ("u.s.c.", "stat.", "pub. l.", "united states", "u.s."),
    "EU": ("(eu)", "(ec)", "(eec)", "european union", "oj "),
}


class _RunAppender(Protocol):
    def append(self, text: str, *, italic: bool = False) -> None: ...


def clean_str(value: object) -> str:
    if isinstance(value, str):
        return sanitize_text_field(value, max_len=1000)
    return ""


def extract_embedded_year(text: str) -> str:
    """Return the first 4-digit calendar year (1500-2099) embedded in ``text``, or empty string."""
    if not text:
        return ""
    match = EMBEDDED_YEAR_RE.search(text)
    return match.group(1) if match is not None else ""


def group_in_text_name(contributor: Contributor) -> str:
    """In-text full name of a group/organisation contributor."""
    return clean_str(contributor.literal) or clean_str(contributor.family)


def surname_block(contributor: Contributor) -> str:
    """Return the surname block preserving non-dropping particles."""
    if contributor.is_organisation:
        return group_in_text_name(contributor)
    if contributor.is_mononym:
        return clean_str(contributor.literal) or clean_str(contributor.family)
    if contributor.static_ordering:
        return (
            clean_str(contributor.literal)
            or f"{clean_str(contributor.family)} {clean_str(contributor.given)}".strip()
        )
    family = normalize_surname_case(clean_str(contributor.family))
    ndp = clean_str(contributor.non_dropping_particle)
    if ndp:
        if family and not fold_sort_text(family).startswith(fold_sort_text(ndp) + " "):
            return f"{ndp} {family}"
        return family or ndp
    if family:
        return family
    return clean_str(contributor.literal)


def clean_genre_key(value: str) -> str:
    """Sanitize a genre/descriptor string before branch comparisons."""
    return sanitize_text_field(clean_str(value), max_len=120).strip("[]").strip().casefold()


def is_ai_chat_software(card: SourceCard) -> bool:
    """True when a ``software`` card explicitly represents a specific generative AI chat."""
    if normalize_source_type(card.source_type) != SourceType.SOFTWARE:
        return False
    candidates = [
        clean_genre_key(card.genre),
        *(clean_genre_key(d) for d in card.descriptors),
        clean_str(card.raw_source_type).casefold().replace("-", " ").replace("_", " "),
    ]
    for text in candidates:
        if text and _CHAT_WORD_RE.search(text) and _AI_WORD_RE.search(text):
            return True
    return False


def is_general_ai_tool(card: SourceCard) -> bool:
    """True when a ``software`` card represents a general generative AI tool / LLM."""
    if normalize_source_type(card.source_type) != SourceType.SOFTWARE:
        return False
    if is_ai_chat_software(card):
        return False
    genre_low = clean_genre_key(card.genre)
    if genre_low:
        if genre_low in _NON_AI_SOFTWARE_GENRES:
            return False
        return any(hint in genre_low for hint in _AI_GENRE_HINTS)
    for desc in card.descriptors:
        d_low = clean_genre_key(desc)
        if any(hint in d_low for hint in _AI_GENRE_HINTS):
            return True
    if not card.descriptors:
        raw_norm = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
        if raw_norm in _AI_RAW_TYPE_ALIASES:
            return True
    return False


def _default_base_year_label(date: PartialDate | None, missing_year: str = "n.d.") -> str:
    if date is None or date.status == "no_date":
        return missing_year
    if date.status == "in_press":
        return "in press"
    if date.status == "forthcoming":
        return "forthcoming"
    if date.year is not None:
        return str(date.year)
    return date.raw.strip() or missing_year


def _default_attach_year_suffix(base: str, suffix: str) -> str:
    if not suffix:
        return base
    return f"{base}{suffix}" if base.isdigit() else f"{base}-{suffix}"


def jurisdiction_is_obvious(jurisdiction: str, combined_legal_text: str) -> bool:
    if not jurisdiction:
        return True
    low = combined_legal_text.casefold()
    code = jurisdiction.upper()
    if jurisdiction.casefold() in low:
        return True
    if code == "CN" and CJK_RE.search(combined_legal_text):
        return True
    tokens = _JURISDICTION_TOKENS.get(code)
    return tokens is not None and any(tok in low for tok in tokens)


def court_is_encoded_in_citation(
    court: str,
    legal_citation: str,
    *,
    encoded_tokens: Sequence[str],
) -> bool:
    if not court:
        return True
    if not legal_citation:
        return False
    cit_low = legal_citation.casefold()
    if court.casefold() in cit_low:
        return True
    if US_REPORTS_RE.search(legal_citation) is not None:
        return True
    return any(tok in cit_low for tok in encoded_tokens)


def legal_citation_contains_year(legal_cit: str, year_str: str) -> bool:
    """True when ``legal_cit`` encodes the decision year (not a bare reporter page number)."""
    yr = extract_embedded_year(year_str)
    if not yr or not legal_cit:
        return False
    esc = re.escape(yr)
    return (
        re.search(
            rf"(?:[\[\(（\u3010]\s*+{esc}\s*+[\]\)）\u3011]|:{esc}:|^{esc}\s++[A-Za-z])",
            legal_cit,
        )
        is not None
    )


def append_case_law_court_year_paren(
    builder: _RunAppender,
    card: SourceCard,
    *,
    case_name: str,
    legal_cit: str,
    year_suffix: str,
    court_encoded_tokens: Sequence[str],
    base_year_label_fn: Callable[[PartialDate | None, str], str] | None = None,
    attach_year_suffix_fn: Callable[[str, str], str] | None = None,
) -> None:
    base_fn = _default_base_year_label if base_year_label_fn is None else base_year_label_fn
    suffix_fn = (
        _default_attach_year_suffix if attach_year_suffix_fn is None else attach_year_suffix_fn
    )
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = suffix_fn(base_fn(card.published_date, ""), year_suffix)
    else:
        embedded = extract_embedded_year(legal_cit) or extract_embedded_year(case_name)
        if embedded:
            if year_suffix:
                year_str = suffix_fn(embedded, year_suffix)
        elif not legal_cit or year_suffix:
            year_str = suffix_fn("n.d.", year_suffix)

    if year_str and not year_suffix and legal_citation_contains_year(legal_cit, year_str):
        year_str = ""

    court = sanitize_text_field(card.court.strip(), max_len=240)
    show_court = bool(court) and not court_is_encoded_in_citation(
        court, legal_cit, encoded_tokens=court_encoded_tokens
    )
    paren_parts = [part for part in (court if show_court else "", year_str) if part]
    if paren_parts:
        builder.append(f" ({' '.join(paren_parts)})")


def is_legal_source(card: SourceCard) -> bool:
    """True when ``card`` is ``legislation`` or ``case_law``."""
    return normalize_source_type(card.source_type) in {SourceType.LEGISLATION, SourceType.CASE_LAW}


def collect_bracket_labels(
    descriptors: Sequence[str],
    genre: object,
    *,
    default_label: str = "",
    normalize_map: Mapping[str, str] | None = None,
    clean_fn: Callable[[object], str] = clean_str,
    descriptors_cleaned: bool = False,
) -> list[str]:
    """Return deduplicated, capitalized bracket labels from ``descriptors`` and ``genre``."""
    labels: list[str] = []
    seen: set[str] = set()
    for desc in descriptors:
        cleaned = (
            desc
            if descriptors_cleaned
            else sanitize_text_field(clean_fn(desc), max_len=120).strip("[]").strip()
        )
        if normalize_map and cleaned:
            cleaned = normalize_map.get(cleaned.casefold(), cleaned)
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            labels.append(cleaned)
    genre_cleaned = sanitize_text_field(clean_fn(genre), max_len=120).strip("[]").strip()
    if normalize_map and genre_cleaned:
        genre_cleaned = normalize_map.get(genre_cleaned.casefold(), genre_cleaned)
    if genre_cleaned and genre_cleaned.casefold() not in seen:
        seen.add(genre_cleaned.casefold())
        labels.append(genre_cleaned)
    if not labels and default_label:
        fallback = default_label.strip("[]").strip()
        if fallback:
            labels.append(fallback)
    return [lbl[0].upper() + lbl[1:] if lbl[0].islower() else lbl for lbl in labels if lbl]


def resolve_legislation_year(
    card: SourceCard,
    *,
    title: str,
    legal_cit: str,
    year_suffix: str,
    is_us_code: bool,
    base_year_label_fn: Callable[[PartialDate | None, str], str],
    attach_year_suffix_fn: Callable[[str, str], str],
) -> str:
    """Resolve raw legislation year (before style-specific deduplication)."""
    if card.published_date is not None and card.published_date.status != "no_date":
        return attach_year_suffix_fn(base_year_label_fn(card.published_date, ""), year_suffix)
    embedded = extract_embedded_year(title) or extract_embedded_year(legal_cit)
    if embedded:
        if year_suffix or is_us_code:
            return attach_year_suffix_fn(embedded, year_suffix)
        return ""
    if not legal_cit or year_suffix:
        return attach_year_suffix_fn("n.d.", year_suffix)
    return ""


def format_legal_in_text_date_common(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
    base_year_label_fn: Callable[[PartialDate | None, str], str],
    attach_year_suffix_fn: Callable[[str, str], str],
    clean_fn: Callable[[object], str] = clean_str,
) -> tuple[str, bool]:
    """Return ``(year_str, is_consolidated_omitted)`` for legal in-text citations."""
    if card.published_date is not None and card.published_date.status != "no_date":
        return (
            attach_year_suffix_fn(base_year_label_fn(card.published_date, ""), year_suffix),
            False,
        )
    embedded = extract_embedded_year(clean_fn(card.legal_citation)) or extract_embedded_year(
        clean_fn(card.title)
    )
    if embedded:
        return (attach_year_suffix_fn(embedded, year_suffix), False)
    if clean_fn(card.legal_citation):
        return (attach_year_suffix_fn(missing_year, year_suffix) if year_suffix else "", True)
    return (attach_year_suffix_fn(missing_year, year_suffix), False)
