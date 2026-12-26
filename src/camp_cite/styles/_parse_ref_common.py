"""Shared reference-list parsing helpers across APA 7th, UK CTR, and UNSW Harvard."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from camp_cite._legal_detect import parse_neutral_case_ref, parse_statute_chapter_ref
from camp_cite.model import Contributor, ParseCandidate, PartialDate, SourceCard, SourceType
from camp_cite.styles._parse_common import (
    _DAY_MONTH_UK_RE,
    _MONTH_MAP,
    PAGE_SPAN_PATTERN,
    parse_natural_editors,
    parse_reference_author_slot,
    tag_parsed_provenance,
)

CORE_NEWS_CUES: Final[tuple[str, ...]] = (
    "guardian",
    "times",
    "economist",
    "telegraph",
    "post",
    "news",
    "bbc",
    "reuters",
    "herald",
    "observer",
)
RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++([A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2}),\s*+from\s++(https?://[^\s<>\"']{4,300})\.?$",
    re.IGNORECASE,
)
EDITION_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,3}(?:st|nd|rd|th)|revised|rev\.)\s++(?:edn\.?|ed\.?|edition)$",
    re.IGNORECASE,
)
EDITION_TOKEN_CTR_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,3}(?:st|nd|rd|th)|revised|rev\.)\s++(?:edn\.?|ed\.?|edition)\.?$",
    re.IGNORECASE,
)
THESIS_GENRE_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:unpublished\s++)?(?:phd|dphil|doctoral|master'?s|masters|honours|ma|msc|mphil|undergraduate)\s++(?:thesis|dissertation)$",
    re.IGNORECASE,
)
THESIS_GENRE_CTR_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Unpublished\s++)?(?:PhD|DPhil|Doctoral|Master'?s|MA|MSc|MPhil|Undergraduate)\s++(?:thesis|dissertation)\.?$",
    re.IGNORECASE,
)
PAGES_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    rf"^pp?\.\s*+({PAGE_SPAN_PATTERN})$",
    re.IGNORECASE,
)


def extract_single_quoted_title(
    text: str,
    *,
    allow_sentence_break: bool = False,
) -> tuple[str, str] | None:
    """Linear-time parser for single-quoted titles (allowing plural possessives like ``Teachers' ``)."""
    if not text or text[0] not in {"'", "\u2018"}:
        return None
    n = len(text)
    limit = min(n, 500)
    for i in range(1, limit):
        if text[i] not in {"'", "\u2019"}:
            continue
        j = i + 1
        while j < n and text[j] == " ":
            j += 1
        if j == n:
            title_val = text[1:i].strip()
            return (title_val, "") if title_val else None
        if text[j] in ",.":
            title_val = text[1:i].strip()
            if title_val:
                return (title_val, text[j + 1 :].strip())
        if allow_sentence_break and text[i - 1] in "?!" and text[j].isupper():
            title_val = text[1:i].strip()
            if title_val:
                return (title_val, text[j:].strip())
    return None


def parse_author_slot_roles(
    author_slot: str,
    *,
    transform_fn: Callable[[Contributor], Contributor] | None = None,
) -> tuple[tuple[Contributor, ...], tuple[Contributor, ...], bool, bool, list[str]]:
    """Parse a reference author slot into ``(authors, editors, is_ed, has_et_al, warnings)``."""
    if not author_slot:
        return ((), (), False, False, [])
    contribs, is_ed, has_et_al, a_warns = parse_reference_author_slot(author_slot)
    if transform_fn is not None:
        contribs = tuple(transform_fn(c) for c in contribs)
    if is_ed:
        return ((), contribs, True, has_et_al, list(a_warns))
    return (contribs, (), False, has_et_al, list(a_warns))


def parse_translators_natural(
    raw: str,
    *,
    transform_fn: Callable[[Contributor], Contributor] | None = None,
    max_count: int | None = None,
) -> tuple[Contributor, ...]:
    """Parse natural-order translator names into ``Contributor(..., role='translator')``."""
    parsed = parse_natural_editors(raw)
    if max_count is not None:
        parsed = parsed[:max_count]
    if transform_fn is not None:
        return tuple(replace(transform_fn(c), role="translator") for c in parsed)
    return tuple(replace(c, role="translator") for c in parsed)


def parse_uk_day_month_exact(
    candidate: str,
    pub_date: PartialDate,
    *,
    require_no_year: bool = False,
) -> PartialDate | None:
    """Attach UK ``Day Month`` to ``pub_date`` when ``candidate`` matches exactly."""
    dm_m = _DAY_MONTH_UK_RE.fullmatch(candidate)
    if dm_m is None or (require_no_year and dm_m.group(3)):
        return None
    dy = int(dm_m.group(1))
    mo = _MONTH_MAP.get(dm_m.group(2).casefold())
    if mo is not None and 1 <= dy <= 31:
        return replace(pub_date, month=mo, day=dy)
    return None


def parse_legal_fallback_candidate(
    legal_core: str,
    index: int,
    *,
    raw_text: str,
    require_quoted_case: bool,
    accessed_date: PartialDate | None,
    doi: str,
    url: str,
    arxiv_id: str,
) -> ParseCandidate | None:
    """Parse a statute or neutral case reference line and tag parsed provenance."""
    legal_cand = parse_statute_chapter_ref(
        legal_core,
        index,
        raw_text=raw_text,
        accessed_date=accessed_date,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    ) or parse_neutral_case_ref(
        legal_core,
        index,
        require_quoted=require_quoted_case,
        raw_text=raw_text,
        accessed_date=accessed_date,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
    if legal_cand is not None and legal_cand.card is not None:
        return replace(legal_cand, card=tag_parsed_provenance(legal_cand.card))
    return None


def build_reference_candidate(
    card: SourceCard,
    raw_line: str,
    *,
    warnings: Sequence[str] = (),
    year_suffix: str = "",
    year_norm: str = "",
    force_high_confidence: bool = False,
) -> ParseCandidate:
    """Tag parsed provenance on ``card`` and wrap it into a ``ParseCandidate``."""
    tagged = tag_parsed_provenance(card)
    warn_tuple = tuple(warnings)
    conf: Literal["high", "medium", "low"] = (
        "high"
        if force_high_confidence
        else ("medium" if (warn_tuple or tagged.source_type == SourceType.OTHER) else "high")
    )
    raw_stripped = raw_line.strip()
    return ParseCandidate(
        raw_text=raw_stripped,
        kind="reference",
        confidence=conf,
        start=0,
        end=len(raw_stripped),
        card=tagged,
        warnings=warn_tuple,
        extra={"year_suffix": year_suffix, "year_norm": year_norm},
    )


@dataclass(frozen=True, slots=True)
class ParsedRefBody:
    """Shared intermediate body record built by style-specific reference parsers."""

    source_type: SourceType = SourceType.OTHER
    raw_source_type: str = ""
    is_authorless: bool = False
    title: str = ""
    container_title: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    article_number: str = ""
    edition: str = ""
    publisher: str = ""
    publisher_place: str = ""
    institution: str = ""
    genre: str = ""
    report_number: str = ""
    version: str = ""
    archive: str = ""
    translators: tuple[Contributor, ...] = ()
    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()
    conference_name: str = ""
    conference_location: str = ""
    pub_date: PartialDate | None = None


def card_from_parsed_body(
    body: ParsedRefBody,
    *,
    index: int,
    pub_date: PartialDate | None,
    has_et_al: bool,
    accessed_date: PartialDate | None,
    doi: str,
    url: str,
    arxiv_id: str,
    authors: tuple[Contributor, ...] | None = None,
    original_date: PartialDate | None = None,
    is_dynamic_web: bool = False,
) -> SourceCard:
    """Materialize a ``SourceCard`` from a ``ParsedRefBody`` and outer parsed fields."""
    return SourceCard(
        source_id=f"R{index + 1}",
        source_type=body.source_type,
        raw_source_type=body.raw_source_type if body.source_type == SourceType.AUDIOVISUAL else "",
        authors=body.authors if authors is None else authors,
        editors=body.editors,
        translators=body.translators,
        has_et_al=has_et_al,
        published_date=body.pub_date if body.pub_date is not None else pub_date,
        accessed_date=accessed_date,
        original_date=original_date,
        is_dynamic_web=is_dynamic_web,
        title=body.title,
        container_title=body.container_title,
        volume=body.volume,
        issue=body.issue,
        pages=body.pages,
        article_number=body.article_number,
        edition=body.edition,
        publisher=body.publisher,
        publisher_place=body.publisher_place,
        institution=body.institution,
        genre=body.genre,
        report_number=body.report_number,
        version=body.version,
        archive=body.archive,
        conference_name=body.conference_name,
        conference_location=body.conference_location,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
