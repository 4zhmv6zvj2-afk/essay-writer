"""Shared legal statute/case detection and parsing helpers (stdlib-only)."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.model import ParseCandidate, PartialDate, SourceCard, SourceType

_STATUTE_CHAPTER_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][^\n]{2,160}?\b(?:Act|Measure|Order|Regulations?|Rules?|Ordinance|Law|Code)\b[^\n]{0,40}?)"
    r",\s++((?:c|cap)\.\s*+\d{1,5}(?:\s*+\([A-Za-z0-9\s]{1,20}\))?)\.?$",
    re.IGNORECASE,
)

_NEUTRAL_CASE_REPORTER_TAIL = (
    r"\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z][A-Za-z0-9]{1,14}\s++\d{1,5}"
)
_QUOTED_NEUTRAL_CASE_RE: Final[re.Pattern[str]] = re.compile(
    rf"^['\u2018]([^'\u2018\u2019]{{2,160}}?\bv\.?\s++[^'\u2018\u2019]{{2,120}}?)['\u2019]"
    rf"(?:\s++([^,\n\[\]]{{2,80}}?))?,?\s++({_NEUTRAL_CASE_REPORTER_TAIL})\.?$"
)
_UNQUOTED_NEUTRAL_CASE_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?!['\u2018])([^\n]{{2,160}}?\bv\.?\s++[^,\n\[\]]{{2,120}}?)"
    rf"(?:,\s++|\s++)({_NEUTRAL_CASE_REPORTER_TAIL})\.?$"
)
_LEGAL_CONCAT_REJECT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bdoi:\s*+10\.|\bvol\.\s*+\d|\bpp?\.\s*+\d)",
    re.IGNORECASE,
)
_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")


def is_statute_chapter_ref(raw: str) -> bool:
    """True when ``raw`` is a statute reference carrying a chapter/Cap. citation (e.g. ``Act 2010, c. 15.``)."""
    text = raw.strip()
    if not text or _LEGAL_CONCAT_REJECT_RE.search(text) is not None:
        return False
    m = _STATUTE_CHAPTER_REF_RE.fullmatch(text)
    if m is None:
        return False
    return ". " not in m.group(1)


def parse_statute_chapter_ref(
    line: str,
    index: int,
    *,
    raw_text: str | None = None,
    accessed_date: PartialDate | None = None,
    doi: str = "",
    url: str = "",
    arxiv_id: str = "",
    archive: str = "",
) -> ParseCandidate | None:
    """Parse a statute chapter/Cap. reference line (e.g. ``Equality Act 2010, c. 15.``)."""
    if _LEGAL_CONCAT_REJECT_RE.search(line) is not None:
        return None
    m = _STATUTE_CHAPTER_REF_RE.fullmatch(line.strip())
    if m is None:
        return None
    title = m.group(1).strip(" ,.")
    if ". " in title:
        return None
    legal_cit = m.group(2).strip(" .")
    yr_m = _EMBEDDED_YEAR_RE.search(title)
    yr_int = int(yr_m.group(1)) if yr_m is not None else None
    yr_str = str(yr_int) if yr_int is not None else ""
    display_raw = raw_text if raw_text is not None else line
    card = SourceCard(
        source_id=f"R{index + 1}",
        source_type=SourceType.LEGISLATION,
        title=title,
        legal_citation=legal_cit,
        published_date=PartialDate(year=yr_int, status="published") if yr_int is not None else None,
        accessed_date=accessed_date,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
        archive=archive,
    )
    return ParseCandidate(
        raw_text=display_raw,
        kind="reference",
        confidence="high",
        start=0,
        end=len(display_raw),
        card=card,
        warnings=(),
        extra={"year_suffix": "", "year_norm": yr_str},
    )


def parse_neutral_case_ref(
    line: str,
    index: int,
    *,
    require_quoted: bool,
    raw_text: str | None = None,
    accessed_date: PartialDate | None = None,
    doi: str = "",
    url: str = "",
    arxiv_id: str = "",
    archive: str = "",
) -> ParseCandidate | None:
    """Parse a neutral-citation case law reference line (CTR quoted or APA unquoted)."""
    if _LEGAL_CONCAT_REJECT_RE.search(line) is not None:
        return None
    stripped = line.strip()
    court = ""
    if require_quoted:
        m = _QUOTED_NEUTRAL_CASE_RE.fullmatch(stripped)
        if m is None:
            return None
        title = m.group(1).strip(" ,.")
        court = (m.group(2) or "").strip(" ,.")
        legal_cit = m.group(3).strip(" .")
    else:
        m = _UNQUOTED_NEUTRAL_CASE_RE.fullmatch(stripped)
        if m is None:
            return None
        title = m.group(1).strip(" ,.")
        if ". " in title:
            return None
        legal_cit = m.group(2).strip(" .")
    yr_m = _EMBEDDED_YEAR_RE.search(legal_cit)
    yr_int = int(yr_m.group(1)) if yr_m is not None else None
    yr_str = str(yr_int) if yr_int is not None else ""
    display_raw = raw_text if raw_text is not None else line
    card = SourceCard(
        source_id=f"R{index + 1}",
        source_type=SourceType.CASE_LAW,
        title=title,
        court=court,
        legal_citation=legal_cit,
        published_date=PartialDate(year=yr_int, status="published") if yr_int is not None else None,
        accessed_date=accessed_date,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
        archive=archive,
    )
    return ParseCandidate(
        raw_text=display_raw,
        kind="reference",
        confidence="high",
        start=0,
        end=len(display_raw),
        card=card,
        warnings=(),
        extra={"year_suffix": "", "year_norm": yr_str},
    )
