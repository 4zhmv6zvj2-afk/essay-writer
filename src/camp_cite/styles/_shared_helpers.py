"""Shared legal and formatting helpers across ``camp_cite.styles`` packages."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.coerce import normalize_source_type, sanitize_text_field
from camp_cite.model import Contributor, SourceCard, SourceType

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
