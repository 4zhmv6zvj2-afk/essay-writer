"""Scalar sanitization, bounds, and lookup tables for Camp Cite coercion."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite._coerce_provenance import (
    decode_safe_html_entities,
    strip_html_tags,
    strip_placeholder_text,
)
from camp_cite.model import SourceType

FORBIDDEN_CONTROL_RANGE: Final[str] = (
    r"\x7f-\x9f\u00ad\u034f\u061c\u180e\u200b\u200e-\u200f"
    r"\u2028-\u202e\u2060-\u206f\ud800-\udfff\ufeff\ufff9-\ufffb\ufffe\uffff"
    r"\U000e0000-\U000e0fff"
)
_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    rf"[\x00-\x08\x0b\x0c\x0e-\x1f{FORBIDDEN_CONTROL_RANGE}]"
)
_WHITESPACE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"[\t\r\n \xa0]++")

MAX_FREE_TEXT_LEN: Final[int] = 1000
MAX_DESCRIPTOR_COUNT: Final[int] = 8
MAX_DESCRIPTOR_LEN: Final[int] = 120
MAX_HANDLE_LEN: Final[int] = 120
MAX_CONTRIBUTOR_COUNT: Final[int] = 200
MAX_EXTRA_KEYS: Final[int] = 32
MAX_PROVENANCE_KEYS: Final[int] = 48
MAX_DATE_FIELD_LEN: Final[int] = 80

SOURCE_TYPE_ALIASES: Final[dict[str, SourceType]] = {
    "journal_article": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "article": SourceType.JOURNAL_ARTICLE,
    "book": SourceType.BOOK,
    "classic": SourceType.BOOK,
    "monograph": SourceType.BOOK,
    "edited-book": SourceType.BOOK,
    "edited_book": SourceType.BOOK,
    "reference-book": SourceType.BOOK,
    "reference_book": SourceType.BOOK,
    "book_chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "book-section": SourceType.BOOK_CHAPTER,
    "book_section": SourceType.BOOK_CHAPTER,
    "report": SourceType.REPORT,
    "report-component": SourceType.REPORT,
    "report_component": SourceType.REPORT,
    "working-paper": SourceType.REPORT,
    "working_paper": SourceType.REPORT,
    "thesis": SourceType.THESIS,
    "dissertation": SourceType.THESIS,
    # CSL "post" and "post-weblog" stay WEBPAGE, never SOCIAL_MEDIA.
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "post": SourceType.WEBPAGE,
    "post-weblog": SourceType.WEBPAGE,
    "post_weblog": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "blog_post": SourceType.WEBPAGE,
    "blog-post": SourceType.WEBPAGE,
    "weblog": SourceType.WEBPAGE,
    "news_article": SourceType.NEWS_ARTICLE,
    "news-article": SourceType.NEWS_ARTICLE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "article-magazine": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    "preprint": SourceType.PREPRINT,
    "posted-content": SourceType.PREPRINT,
    "posted_content": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
    "conference_paper": SourceType.CONFERENCE_PAPER,
    "conference-paper": SourceType.CONFERENCE_PAPER,
    "paper-conference": SourceType.CONFERENCE_PAPER,
    "paper_conference": SourceType.CONFERENCE_PAPER,
    "proceedings-article": SourceType.CONFERENCE_PAPER,
    "proceedings_article": SourceType.CONFERENCE_PAPER,
    "conference_presentation": SourceType.CONFERENCE_PAPER,
    "conference-presentation": SourceType.CONFERENCE_PAPER,
    "conference": SourceType.CONFERENCE_PAPER,
    "presentation": SourceType.CONFERENCE_PAPER,
    "poster": SourceType.CONFERENCE_PAPER,
    "keynote": SourceType.CONFERENCE_PAPER,
    "speech": SourceType.CONFERENCE_PAPER,
    "dataset": SourceType.DATASET,
    "data_set": SourceType.DATASET,
    "data-set": SourceType.DATASET,
    "data": SourceType.DATASET,
    "software": SourceType.SOFTWARE,
    "computer_program": SourceType.SOFTWARE,
    "computer-program": SourceType.SOFTWARE,
    "computer_software": SourceType.SOFTWARE,
    "computer-software": SourceType.SOFTWARE,
    "mobile_app": SourceType.SOFTWARE,
    "mobile-app": SourceType.SOFTWARE,
    "app": SourceType.SOFTWARE,
    "ai": SourceType.SOFTWARE,
    "llm": SourceType.SOFTWARE,
    "generative_ai": SourceType.SOFTWARE,
    "generative-ai": SourceType.SOFTWARE,
    "social_media": SourceType.SOCIAL_MEDIA,
    "social-media": SourceType.SOCIAL_MEDIA,
    "social": SourceType.SOCIAL_MEDIA,
    "social_post": SourceType.SOCIAL_MEDIA,
    "social-post": SourceType.SOCIAL_MEDIA,
    "tweet": SourceType.SOCIAL_MEDIA,
    "x_post": SourceType.SOCIAL_MEDIA,
    "x-post": SourceType.SOCIAL_MEDIA,
    "legislation": SourceType.LEGISLATION,
    "statute": SourceType.LEGISLATION,
    "act": SourceType.LEGISLATION,
    "bill": SourceType.LEGISLATION,
    "ordinance": SourceType.LEGISLATION,
    "regulation": SourceType.LEGISLATION,
    "treaty": SourceType.LEGISLATION,
    "case_law": SourceType.CASE_LAW,
    "case-law": SourceType.CASE_LAW,
    "legal_case": SourceType.CASE_LAW,
    "legal-case": SourceType.CASE_LAW,
    "case": SourceType.CASE_LAW,
    "court_case": SourceType.CASE_LAW,
    "court-case": SourceType.CASE_LAW,
    "standard": SourceType.STANDARD,
    "technical_standard": SourceType.STANDARD,
    "technical-standard": SourceType.STANDARD,
    "iso_standard": SourceType.STANDARD,
    "iso-standard": SourceType.STANDARD,
    "audiovisual": SourceType.AUDIOVISUAL,
    "motion_picture": SourceType.AUDIOVISUAL,
    "motion-picture": SourceType.AUDIOVISUAL,
    "film": SourceType.AUDIOVISUAL,
    "movie": SourceType.AUDIOVISUAL,
    "video": SourceType.AUDIOVISUAL,
    "broadcast": SourceType.AUDIOVISUAL,
    "podcast": SourceType.AUDIOVISUAL,
    "tv_episode": SourceType.AUDIOVISUAL,
    "tv-episode": SourceType.AUDIOVISUAL,
    "tv_programme": SourceType.AUDIOVISUAL,
    "tv-programme": SourceType.AUDIOVISUAL,
    "webinar": SourceType.AUDIOVISUAL,
    "other": SourceType.OTHER,
    "": SourceType.OTHER,
}

CARD_TYPE_TO_CSL: Final[dict[SourceType, str]] = {
    SourceType.JOURNAL_ARTICLE: "article-journal",
    SourceType.BOOK: "book",
    SourceType.BOOK_CHAPTER: "chapter",
    SourceType.REPORT: "report",
    SourceType.THESIS: "thesis",
    SourceType.WEBPAGE: "webpage",
    SourceType.NEWS_ARTICLE: "article-newspaper",
    SourceType.PREPRINT: "preprint",
    SourceType.CONFERENCE_PAPER: "conference_paper",
    SourceType.DATASET: "dataset",
    SourceType.SOFTWARE: "software",
    SourceType.SOCIAL_MEDIA: "social_media",
    SourceType.LEGISLATION: "legislation",
    SourceType.CASE_LAW: "case_law",
    SourceType.STANDARD: "standard",
    SourceType.AUDIOVISUAL: "audiovisual",
    SourceType.OTHER: "",
}

JURISDICTION_ALIASES: Final[dict[str, str]] = {
    "uk": "UK",
    "u.k.": "UK",
    "gb": "UK",
    "gbr": "UK",
    "united kingdom": "UK",
    "great britain": "UK",
    "england and wales": "UK",
    "hk": "HK",
    "hkg": "HK",
    "hong kong": "HK",
    "hong kong sar": "HK",
    "hksar": "HK",
    "cn": "CN",
    "chn": "CN",
    "prc": "CN",
    "p.r.c.": "CN",
    "china": "CN",
    "people's republic of china": "CN",
    "au": "AU",
    "aus": "AU",
    "australia": "AU",
    "cth": "AU",
    "commonwealth of australia": "AU",
    "us": "US",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "united states": "US",
    "united states of america": "US",
    "eu": "EU",
    "e.u.": "EU",
    "european union": "EU",
}


def clean_scalar(value: object) -> str:
    """Return a trimmed string for scalar str/int values, or empty string otherwise."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value).strip()
    if isinstance(value, str):
        return value.strip()
    return ""


def strip_control_and_bidi(value: str) -> str:
    """Strip ASCII control and Unicode bidi characters while preserving spacing."""
    if not value:
        return ""
    return _CONTROL_AND_BIDI_RE.sub("", value)


def sanitize_text_field(value: str, *, max_len: int = MAX_FREE_TEXT_LEN) -> str:
    """Strip control/bidi characters and HTML markup, decode entities, collapse spaces, and bound length."""
    if not value:
        return ""
    cleaned = _CONTROL_AND_BIDI_RE.sub("", value)
    if "<" in cleaned:
        cleaned = strip_html_tags(cleaned)
    if "&" in cleaned:
        cleaned = decode_safe_html_entities(cleaned)
        cleaned = _CONTROL_AND_BIDI_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RUN_RE.sub(" ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def clean_bib_text(value: str, *, max_len: int = MAX_FREE_TEXT_LEN) -> str:
    """Sanitize a bibliographic text value and clear placeholder tokens."""
    return strip_placeholder_text(sanitize_text_field(value, max_len=max_len))


def normalize_source_type(raw_type: SourceType | str) -> SourceType:
    """Resolve any canonical, CSL, or human alias into a ``SourceType`` enum."""
    if isinstance(raw_type, SourceType):
        return raw_type
    key = clean_scalar(raw_type).casefold().replace(" ", "_")
    if key in SOURCE_TYPE_ALIASES:
        return SOURCE_TYPE_ALIASES[key]
    dashed = key.replace("_", "-")
    if dashed in SOURCE_TYPE_ALIASES:
        return SOURCE_TYPE_ALIASES[dashed]
    return SourceType.OTHER


def normalize_jurisdiction(raw: str) -> str:
    """Normalize known jurisdiction codes/aliases while preserving custom labels verbatim."""
    cleaned = sanitize_text_field(raw, max_len=80)
    if not cleaned:
        return ""
    return JURISDICTION_ALIASES.get(cleaned.casefold(), cleaned)


def normalize_handle(raw: str) -> str:
    """Normalize a social-media handle without double ``@`` while preserving ``u/``, ``r/``, and screen names."""
    cleaned = sanitize_text_field(raw, max_len=MAX_HANDLE_LEN)
    if not cleaned:
        return ""
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return ""
    low = cleaned.casefold()
    if low.startswith(("u/", "r/")):
        return cleaned
    if " " in cleaned and not cleaned.startswith("@"):
        return cleaned
    stripped = cleaned.lstrip("@").strip()
    if not stripped:
        return ""
    if stripped.casefold().startswith(("u/", "r/")):
        return stripped
    return f"@{stripped}"


def normalize_descriptors(raw: object) -> tuple[str, ...]:
    """Coerce optional stacked media descriptors into a bounded, cleaned tuple."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        item = sanitize_text_field(raw, max_len=MAX_DESCRIPTOR_LEN).strip("[]").strip()
        return (item,) if item else ()
    if not isinstance(raw, Sequence) or isinstance(raw, bytes):
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        if len(out) >= MAX_DESCRIPTOR_COUNT:
            break
        text = sanitize_text_field(clean_scalar(entry), max_len=MAX_DESCRIPTOR_LEN)
        text = text.strip("[]").strip()
        if not text:
            continue
        folded = text.casefold()
        if folded not in seen:
            seen.add(folded)
            out.append(text)
    return tuple(out)


def is_truthy_flag(value: object) -> bool:
    """Return True for boolean ``True`` or case-insensitive ``"true"`` strings."""
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().casefold() == "true"
    return False
