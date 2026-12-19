"""Single canonical coercion and normalization layer for Camp Cite SourceCards.

Leaf module inside ``camp_cite`` (imports only stdlib, ``model``, and ``names``)
so style plugins, ``engine``, and external adapters all share one source-type
alias map, one jurisdiction/handle/text sanitizer, and lossless bidirectional
``SourceCard <-> Mapping`` conversion.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from camp_cite.model import (
    Contributor,
    FieldProvenance,
    PartialDate,
    SourceCard,
    SourceType,
    TitleCasing,
)
from camp_cite.names import (
    ET_AL_TAIL,
    is_generational_suffix,
    is_initials_only,
    is_organisation_name,
    is_personal_given_token,
    split_given_suffix,
    split_natural_person_parts,
)

# ---------------------------------------------------------------------------
# Security & text sanitization helpers (strictly linear-time regexes)
# ---------------------------------------------------------------------------

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]"
)
_WHITESPACE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"[\t\r\n ]++")
MAX_FREE_TEXT_LEN: Final[int] = 1000
MAX_DESCRIPTOR_COUNT: Final[int] = 8
MAX_DESCRIPTOR_LEN: Final[int] = 120
MAX_HANDLE_LEN: Final[int] = 120
MAX_CONTRIBUTOR_COUNT: Final[int] = 200
MAX_EXTRA_KEYS: Final[int] = 32
MAX_PROVENANCE_KEYS: Final[int] = 48
MAX_DATE_FIELD_LEN: Final[int] = 80

_MONTH_NAMES: Final[tuple[str, ...]] = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YMD_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ISO_YM_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(\d{2})$"
)
_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(\d{1,4})$",
    re.IGNORECASE,
)
_ONGOING_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)
_CIRCA_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^ca\.\s*+(\d{1,4})\b", re.IGNORECASE)
_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\b")
_CONJUNCTION_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\s)\s++(?:and|&)\s++",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Single canonical source-type alias map (never aliases SOCIAL_MEDIA to "post")
# ---------------------------------------------------------------------------

SOURCE_TYPE_ALIASES: Final[dict[str, SourceType]] = {
    # Journal articles
    "journal_article": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "article": SourceType.JOURNAL_ARTICLE,
    # Books
    "book": SourceType.BOOK,
    "classic": SourceType.BOOK,
    "monograph": SourceType.BOOK,
    "edited-book": SourceType.BOOK,
    "edited_book": SourceType.BOOK,
    "reference-book": SourceType.BOOK,
    "reference_book": SourceType.BOOK,
    # Book chapters
    "book_chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "book-section": SourceType.BOOK_CHAPTER,
    "book_section": SourceType.BOOK_CHAPTER,
    # Reports
    "report": SourceType.REPORT,
    "report-component": SourceType.REPORT,
    "report_component": SourceType.REPORT,
    "working-paper": SourceType.REPORT,
    "working_paper": SourceType.REPORT,
    # Theses / dissertations
    "thesis": SourceType.THESIS,
    "dissertation": SourceType.THESIS,
    # Webpages & blogs (CSL "post" and "post-weblog" stay WEBPAGE, never SOCIAL_MEDIA)
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "post": SourceType.WEBPAGE,
    "post-weblog": SourceType.WEBPAGE,
    "post_weblog": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "blog_post": SourceType.WEBPAGE,
    "blog-post": SourceType.WEBPAGE,
    "weblog": SourceType.WEBPAGE,
    # News & magazine articles
    "news_article": SourceType.NEWS_ARTICLE,
    "news-article": SourceType.NEWS_ARTICLE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "article-magazine": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    # Preprints & unpublished manuscripts
    "preprint": SourceType.PREPRINT,
    "posted-content": SourceType.PREPRINT,
    "posted_content": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
    # Conference papers & presentations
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
    # Datasets
    "dataset": SourceType.DATASET,
    "data_set": SourceType.DATASET,
    "data-set": SourceType.DATASET,
    "data": SourceType.DATASET,
    # Software, mobile apps, and generative AI / LLMs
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
    # Social media
    "social_media": SourceType.SOCIAL_MEDIA,
    "social-media": SourceType.SOCIAL_MEDIA,
    "social": SourceType.SOCIAL_MEDIA,
    "social_post": SourceType.SOCIAL_MEDIA,
    "social-post": SourceType.SOCIAL_MEDIA,
    "tweet": SourceType.SOCIAL_MEDIA,
    "x_post": SourceType.SOCIAL_MEDIA,
    "x-post": SourceType.SOCIAL_MEDIA,
    # Legislation / statutes
    "legislation": SourceType.LEGISLATION,
    "statute": SourceType.LEGISLATION,
    "act": SourceType.LEGISLATION,
    "bill": SourceType.LEGISLATION,
    "ordinance": SourceType.LEGISLATION,
    "regulation": SourceType.LEGISLATION,
    "treaty": SourceType.LEGISLATION,
    # Case law
    "case_law": SourceType.CASE_LAW,
    "case-law": SourceType.CASE_LAW,
    "legal_case": SourceType.CASE_LAW,
    "legal-case": SourceType.CASE_LAW,
    "case": SourceType.CASE_LAW,
    "court_case": SourceType.CASE_LAW,
    "court-case": SourceType.CASE_LAW,
    # Technical standards
    "standard": SourceType.STANDARD,
    "technical_standard": SourceType.STANDARD,
    "technical-standard": SourceType.STANDARD,
    "iso_standard": SourceType.STANDARD,
    "iso-standard": SourceType.STANDARD,
    # Audiovisual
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
    # General fallback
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


_HTML_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"<(/?)(a|abbr|b|big|br|cite|code|del|div|em|font|i|ins|kbd|mark|p|q|s|samp|small|span|strong|sub|sup|u|var)"
    r"(?:\s++[A-Za-z_:][\w:.-]*+\s*+=\s*+[^<>]{0,200})?\s*+/?>",
    re.IGNORECASE,
)
_CLOSING_HTML_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</(a|b|i|p|q|s|u)\s*+>",
    re.IGNORECASE,
)
_HTML_ENTITY_RE: Final[re.Pattern[str]] = re.compile(
    r"&(?:#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});"
)


def _strip_html_tags(value: str) -> str:
    closed_single = {m.group(1).casefold() for m in _CLOSING_HTML_TAG_RE.finditer(value)}
    cleaned = value
    for _ in range(3):

        def _repl(match: re.Match[str], *, cur: str = cleaned) -> str:
            is_close = bool(match.group(1))
            tag = match.group(2).casefold()
            raw_tok = match.group(0)
            if not is_close and len(tag) == 1 and "=" not in raw_tok and tag not in closed_single:
                pos = match.start()
                if pos > 0 and cur[pos - 1].isalnum() and not (pos >= 2 and cur[pos - 2] == "<"):
                    return raw_tok
            return ""

        updated = _HTML_TAG_RE.sub(_repl, cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def _decode_safe_html_entities(value: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        ent = match.group(0)
        if ent.startswith("&#"):
            body = ent[3:-1] if ent[2] in "xX" else ent[2:-1]
            base = 16 if ent[2] in "xX" else 10
            if int(body, base) == 0:
                return ""
        decoded = html.unescape(ent)
        if decoded in {"<", ">"}:
            return ent
        return decoded

    return _HTML_ENTITY_RE.sub(_repl, value)


def sanitize_text_field(value: str, *, max_len: int = MAX_FREE_TEXT_LEN) -> str:
    """Strip control/bidi characters and HTML markup, decode entities, collapse spaces, and bound length."""
    if not value:
        return ""
    cleaned = _CONTROL_AND_BIDI_RE.sub("", value)
    if "<" in cleaned:
        cleaned = _strip_html_tags(cleaned)
    if "&" in cleaned:
        cleaned = _decode_safe_html_entities(cleaned)
        cleaned = _CONTROL_AND_BIDI_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RUN_RE.sub(" ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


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


def _is_truthy_flag(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().casefold() == "true"
    return False


# ---------------------------------------------------------------------------
# Date coercion & projection
# ---------------------------------------------------------------------------


def parse_partial_date(raw_year: str, raw_pub: str) -> PartialDate | None:
    """Parse ISO dates, date ranges, circa years, and date statuses into ``PartialDate``."""
    pub = sanitize_text_field(raw_pub, max_len=MAX_DATE_FIELD_LEN)
    yr = sanitize_text_field(raw_year, max_len=MAX_DATE_FIELD_LEN)
    if not pub and not yr:
        return None
    target = pub or yr
    ymd_range = _ISO_YMD_RANGE_RE.fullmatch(target)
    if ymd_range is not None:
        y1, m1, d1 = int(ymd_range.group(1)), int(ymd_range.group(2)), int(ymd_range.group(3))
        y2 = int(ymd_range.group(4)) if ymd_range.group(4) is not None else y1
        m2 = int(ymd_range.group(5)) if ymd_range.group(5) is not None else m1
        d2 = int(ymd_range.group(6))
        if 1 <= m1 <= 12 and 1 <= d1 <= 31 and 1 <= m2 <= 12 and 1 <= d2 <= 31:
            return PartialDate(
                year=y1,
                month=m1,
                day=d1,
                end_year=y2,
                end_month=m2,
                end_day=d2,
                status="published",
                raw=target,
            )
    ym_range = _ISO_YM_RANGE_RE.fullmatch(target)
    if ym_range is not None:
        y1, m1 = int(ym_range.group(1)), int(ym_range.group(2))
        y2 = int(ym_range.group(3)) if ym_range.group(3) is not None else y1
        m2 = int(ym_range.group(4))
        if 1 <= m1 <= 12 and 1 <= m2 <= 12:
            return PartialDate(
                year=y1,
                month=m1,
                end_year=y2,
                end_month=m2,
                status="published",
                raw=target,
            )
    ymd = _ISO_YMD_RE.fullmatch(pub)
    if ymd is not None:
        month, day = int(ymd.group(2)), int(ymd.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return PartialDate(
                year=int(ymd.group(1)), month=month, day=day, status="published", raw=pub
            )
    ym = _ISO_YM_RE.fullmatch(pub)
    if ym is not None:
        month = int(ym.group(2))
        if 1 <= month <= 12:
            return PartialDate(year=int(ym.group(1)), month=month, status="published", raw=pub)
    yr_range = _YEAR_RANGE_RE.fullmatch(yr or pub)
    if yr_range is not None:
        raw_r = yr or pub
        y1_s, y2_s = yr_range.group(1), yr_range.group(2)
        y1, y2 = int(y1_s), int(y2_s)
        if y2 >= y1 and (len(y1_s) < 4 or len(y2_s) == 4):
            return PartialDate(
                year=y1,
                end_year=y2,
                circa=raw_r.casefold().startswith("ca."),
                status="published",
                raw=raw_r,
            )
    ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(yr or pub)
    if ongoing is not None:
        raw_r = yr or pub
        y1 = int(ongoing.group(1))
        tail = ongoing.group(2).lower()
        is_circa = raw_r.casefold().startswith("ca.")
        prefix = "ca. " if is_circa else ""
        return PartialDate(
            year=y1,
            circa=is_circa,
            status="published",
            raw=f"{prefix}{y1}\u2013{tail}",
        )
    circa_m = _CIRCA_YEAR_RE.match(yr or pub)
    if circa_m is not None:
        return PartialDate(
            year=int(circa_m.group(1)),
            circa=True,
            status="published",
            raw=pub or yr,
        )
    lowered = (yr or pub).casefold()
    if lowered in {"no date", "n.d.", "n.d", "nd"}:
        return PartialDate(status="no_date", raw=yr or pub)
    if lowered == "in press":
        return PartialDate(status="in_press", raw=yr or pub)
    if lowered == "forthcoming":
        return PartialDate(status="forthcoming", raw=yr or pub)
    if lowered == "advance online":
        return PartialDate(status="advance_online", raw=yr or pub)
    m = _YEAR_PREFIX_RE.match(yr or pub)
    if m is not None:
        return PartialDate(year=int(m.group(1)), status="published", raw=pub or yr)
    return PartialDate(status="published", raw=pub or yr)


def coerce_partial_date(raw_val: object) -> PartialDate | None:
    """Coerce a ``PartialDate``, dict, or string into a ``PartialDate`` (or ``None``)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, PartialDate):
        return raw_val
    if isinstance(raw_val, Mapping):

        def _opt_int(k: str) -> int | None:
            v = raw_val.get(k)
            return v if isinstance(v, int) and not isinstance(v, bool) else None

        status_val = clean_scalar(raw_val.get("status")) or "published"
        if status_val not in {"published", "in_press", "forthcoming", "advance_online", "no_date"}:
            status_val = "published"
        return PartialDate(
            year=_opt_int("year"),
            month=_opt_int("month"),
            day=_opt_int("day"),
            end_year=_opt_int("end_year"),
            end_month=_opt_int("end_month"),
            end_day=_opt_int("end_day"),
            season=sanitize_text_field(
                clean_scalar(raw_val.get("season")), max_len=MAX_DATE_FIELD_LEN
            )
            or None,
            status=status_val,  # type: ignore[arg-type]
            circa=raw_val.get("circa") is True,
            raw=sanitize_text_field(clean_scalar(raw_val.get("raw")), max_len=MAX_DATE_FIELD_LEN),
        )
    text = clean_scalar(raw_val)
    return parse_partial_date("", text) if text else None


def partial_date_to_dict(date: PartialDate) -> dict[str, Any]:
    """Serialize a ``PartialDate`` losslessly into a plain dict."""
    out: dict[str, Any] = {}
    if date.year is not None:
        out["year"] = date.year
    if date.month is not None:
        out["month"] = date.month
    if date.day is not None:
        out["day"] = date.day
    if date.end_year is not None:
        out["end_year"] = date.end_year
    if date.end_month is not None:
        out["end_month"] = date.end_month
    if date.end_day is not None:
        out["end_day"] = date.end_day
    if date.season is not None:
        out["season"] = date.season
    if date.status != "published":
        out["status"] = date.status
    if date.circa:
        out["circa"] = True
    if date.raw:
        out["raw"] = date.raw
    return out


def _partial_date_year_and_published(date: PartialDate | None) -> tuple[str, str]:
    if date is None or date.status == "no_date":
        return ("", "")
    if date.status == "in_press":
        return ("in press", "")
    if date.status == "forthcoming":
        return ("forthcoming", "")
    ongoing_raw = _ONGOING_YEAR_RANGE_RE.fullmatch(date.raw.strip()) if date.raw.strip() else None
    if ongoing_raw is not None:
        prefix = "ca. " if date.circa else ""
        return (f"{prefix}{int(ongoing_raw.group(1))}\u2013{ongoing_raw.group(2).lower()}", "")
    year_str = str(date.year) if date.year is not None else date.raw.strip()
    if date.year is not None and date.month is not None and date.day is not None:
        if 1 <= date.month <= 12 and 1 <= date.day <= 31:
            return (year_str, f"{date.year:04d}-{date.month:02d}-{date.day:02d}")
    if date.raw.strip() and date.raw.strip() != year_str:
        return (year_str, date.raw.strip())
    return (year_str, "")


def _partial_date_accessed(date: PartialDate | None) -> str:
    if date is None:
        return ""
    if date.raw.strip():
        return date.raw.strip()
    if date.year is not None and date.month is not None and date.day is not None:
        if 1 <= date.month <= 12 and 1 <= date.day <= 31:
            return f"{date.day} {_MONTH_NAMES[date.month - 1]} {date.year}"
    if date.year is not None and date.month is not None and 1 <= date.month <= 12:
        return f"{_MONTH_NAMES[date.month - 1]} {date.year}"
    if date.year is not None:
        return str(date.year)
    return ""


# ---------------------------------------------------------------------------
# Contributor coercion & projection
# ---------------------------------------------------------------------------


def contributor_to_dict(contributor: Contributor, *, include_role: bool = False) -> dict[str, Any]:
    """Serialize a ``Contributor`` into a Harvard-compatible, lossless dict."""
    if contributor.is_organisation:
        label = contributor.literal.strip() or contributor.family.strip()
        if not label:
            return {}
        out: dict[str, Any] = {"organisation": label, "is_organisation": True}
        if contributor.family.strip():
            out["family"] = contributor.family.strip()
        if contributor.literal.strip():
            out["literal"] = contributor.literal.strip()
        if contributor.organisation_abbreviation:
            out["organisation_abbreviation"] = contributor.organisation_abbreviation
        if contributor.parent_organisation:
            out["parent_organisation"] = contributor.parent_organisation
        if include_role or (contributor.role and contributor.role != "author"):
            out["role"] = contributor.role
        return out

    if contributor.is_mononym or contributor.static_ordering:
        label = (
            contributor.literal.strip()
            or f"{contributor.family} {contributor.given}".strip()
            or contributor.family.strip()
        )
        if not label:
            return {}
        out = {"family": label}
        if contributor.family.strip() and contributor.family.strip() != label:
            out["raw_family"] = contributor.family.strip()
        if contributor.given.strip():
            out["given"] = contributor.given.strip()
        if contributor.literal.strip():
            out["literal"] = contributor.literal.strip()
        if contributor.is_mononym:
            out["is_mononym"] = True
        if contributor.static_ordering:
            out["static_ordering"] = True
        if contributor.suffix.strip():
            out["suffix"] = contributor.suffix.strip()
        if include_role or (contributor.role and contributor.role != "author"):
            out["role"] = contributor.role
        return out

    raw_family = contributor.family.strip()
    ndp = contributor.non_dropping_particle.strip()
    display_family = raw_family
    if ndp:
        if raw_family and not raw_family.startswith(ndp + " "):
            display_family = f"{ndp} {raw_family}"
        elif not raw_family:
            display_family = ndp
    raw_given = contributor.given.strip()
    dp = contributor.dropping_particle.strip()
    display_given = f"{raw_given} {dp}".strip() if (dp and raw_given) else raw_given
    if not display_family and not display_given and contributor.literal.strip():
        out = {"family": contributor.literal.strip(), "literal": contributor.literal.strip()}
        if include_role or (contributor.role and contributor.role != "author"):
            out["role"] = contributor.role
        return out

    out = {}
    if display_family:
        out["family"] = display_family
    if ndp:
        out["non_dropping_particle"] = ndp
        if raw_family != display_family:
            out["raw_family"] = raw_family
    if display_given:
        out["given"] = display_given
    if dp:
        out["dropping_particle"] = dp
        if raw_given != display_given:
            out["raw_given"] = raw_given
    if contributor.suffix.strip():
        out["suffix"] = contributor.suffix.strip()
    if contributor.literal.strip():
        out["literal"] = contributor.literal.strip()
    if include_role or (contributor.role and contributor.role != "author"):
        out["role"] = contributor.role
    return out


def contributor_from_string(text: str, *, is_org: bool, role: str) -> Contributor:
    """Parse one plain-text contributor name into a ``Contributor``."""
    cleaned = sanitize_text_field(text, max_len=240)
    if is_org or is_organisation_name(cleaned):
        return Contributor(family=cleaned, literal=cleaned, is_organisation=True, role=role)
    if "," in cleaned:
        family, rest = (p.strip() for p in cleaned.split(",", 1))
        given, suffix = split_given_suffix(rest)
        return Contributor(family=family, given=given, suffix=suffix, role=role)
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, suffix = split
        return Contributor(family=family, given=given, suffix=suffix, role=role)
    return Contributor(
        family=cleaned,
        literal=cleaned,
        is_mononym=(len(cleaned.split()) == 1),
        role=role,
    )


def contributor_from_mapping(
    item: Mapping[str, Any], *, role: str
) -> tuple[Contributor | None, bool]:
    """Coerce a contributor dict (CSL, Harvard, or ``{"name": ..., "role": ...}``) into ``Contributor``."""
    et_al = item.get("et_al") is True
    eff_role = sanitize_text_field(clean_scalar(item.get("role")), max_len=60) or role

    # Support sparse EvidenceRecord {"name": "Nolan, Christopher", "role": "director"} entries
    if (
        "name" in item
        and not item.get("family")
        and not item.get("organisation")
        and not item.get("organization")
        and not item.get("literal")
    ):
        name_text = sanitize_text_field(clean_scalar(item.get("name")), max_len=240)
        if not name_text:
            return None, et_al
        is_org_flag = item.get("is_organisation") is True or item.get("is_organization") is True
        return contributor_from_string(name_text, is_org=is_org_flag, role=eff_role), et_al

    org_abbr = (
        sanitize_text_field(clean_scalar(item.get("organisation_abbreviation")), max_len=40)
        or sanitize_text_field(clean_scalar(item.get("organization_abbreviation")), max_len=40)
        or None
    )
    parent_org = (
        sanitize_text_field(clean_scalar(item.get("parent_organisation")), max_len=240)
        or sanitize_text_field(clean_scalar(item.get("parent_organization")), max_len=240)
        or None
    )
    non_dropping = sanitize_text_field(clean_scalar(item.get("non_dropping_particle")), max_len=40)
    dropping = sanitize_text_field(clean_scalar(item.get("dropping_particle")), max_len=40)
    literal = sanitize_text_field(clean_scalar(item.get("literal")), max_len=240)
    is_org_flag = item.get("is_organisation") is True or item.get("is_organization") is True
    is_mononym = item.get("is_mononym") is True
    static_ordering = item.get("static_ordering") is True

    org = item.get("organisation") or item.get("organization")
    if (isinstance(org, str) and org.strip()) or is_org_flag:
        label = (
            sanitize_text_field(org, max_len=240)
            if isinstance(org, str) and org.strip()
            else literal or sanitize_text_field(clean_scalar(item.get("family")), max_len=240)
        )
        if not label:
            return None, et_al
        raw_fam = sanitize_text_field(clean_scalar(item.get("family")), max_len=240)
        if "is_organisation" in item:
            fam_val = raw_fam
            lit_val = literal
        else:
            fam_val = raw_fam or label
            lit_val = literal or label
        return (
            Contributor(
                family=fam_val,
                literal=lit_val,
                is_organisation=True,
                organisation_abbreviation=org_abbr,
                parent_organisation=parent_org,
                role=eff_role,
            ),
            et_al,
        )

    raw_family = sanitize_text_field(clean_scalar(item.get("raw_family")), max_len=240)
    family = raw_family or sanitize_text_field(clean_scalar(item.get("family")), max_len=240)
    if non_dropping and not raw_family and family.startswith(non_dropping + " "):
        family = family[len(non_dropping) + 1 :].strip()
    raw_given = sanitize_text_field(clean_scalar(item.get("raw_given")), max_len=240)
    given = raw_given or sanitize_text_field(clean_scalar(item.get("given")), max_len=240)
    if dropping and not raw_given and given.endswith(" " + dropping):
        given = given[: -(len(dropping) + 1)].strip()
    suffix = sanitize_text_field(clean_scalar(item.get("suffix")), max_len=40)
    if given and not suffix:
        given, suffix = split_given_suffix(given)
    if not family and not given and not literal:
        return None, et_al
    if (is_mononym or static_ordering) and not raw_family and literal and family == literal:
        family = literal if is_mononym else family
    return (
        Contributor(
            family=family or (literal if is_mononym else ""),
            given=given,
            non_dropping_particle=non_dropping,
            dropping_particle=dropping,
            suffix=suffix,
            literal=literal,
            is_mononym=is_mononym,
            static_ordering=static_ordering,
            role=eff_role,
        ),
        et_al,
    )


def _split_inverted_author_pairs(chunk: str) -> list[str]:
    if chunk.count(",") < 3:
        return [chunk]
    segs = [seg.strip() for seg in chunk.split(",") if seg.strip()]
    if len(segs) < 4 or len(segs) % 2 != 0:
        return [chunk]
    for idx in range(1, len(segs), 2):
        given_seg = segs[idx]
        if is_generational_suffix(given_seg):
            return [chunk]
        tokens = given_seg.split()
        if not is_initials_only(given_seg) and not (
            tokens and all(is_personal_given_token(tok) for tok in tokens)
        ):
            return [chunk]
    return [f"{segs[i]}, {segs[i + 1]}" for i in range(0, len(segs), 2)]


def contributors_from_raw(
    raw_list: object,
    raw_str: object,
    *,
    is_org: bool,
    role: str,
) -> tuple[tuple[Contributor, ...], bool]:
    """Coerce a raw list/tuple or string of contributors into ``(contributors, has_et_al)``."""
    contributors: list[Contributor] = []
    has_et_al = False
    if isinstance(raw_list, (list, tuple)) and raw_list:
        for item in raw_list:
            if len(contributors) >= MAX_CONTRIBUTOR_COUNT:
                break
            if isinstance(item, Contributor):
                contributors.append(item)
            elif isinstance(item, Mapping):
                contrib, et = contributor_from_mapping(item, role=role)
                has_et_al = has_et_al or et
                if contrib is not None:
                    contributors.append(contrib)
            elif isinstance(item, str) and item.strip():
                chunk = item.strip()
                if ET_AL_TAIL.search(chunk):
                    has_et_al = True
                    chunk = ET_AL_TAIL.sub("", chunk).strip()
                if chunk:
                    contributors.append(contributor_from_string(chunk, is_org=False, role=role))
        return tuple(contributors), has_et_al

    text = clean_scalar(raw_str)
    if not text:
        return (), False
    if is_org or is_organisation_name(text):
        cleaned_org = sanitize_text_field(text, max_len=240)
        return (
            (
                Contributor(
                    family=cleaned_org, literal=cleaned_org, is_organisation=True, role=role
                ),
            ),
            False,
        )
    if ET_AL_TAIL.search(text):
        has_et_al = True
        text = ET_AL_TAIL.sub("", text).strip()
    if not text:
        return (), has_et_al
    if ";" in text:
        parts = [p.strip() for p in text.split(";") if p.strip()]
    else:
        parts = []
        for raw_part in _CONJUNCTION_SPLIT_RE.split(text):
            cleaned_part = raw_part.strip().rstrip(",").strip()
            if cleaned_part:
                parts.extend(_split_inverted_author_pairs(cleaned_part))
    for part in parts[:MAX_CONTRIBUTOR_COUNT]:
        contributors.append(contributor_from_string(part, is_org=False, role=role))
    return tuple(contributors), has_et_al


# ---------------------------------------------------------------------------
# Bidirectional SourceCard <-> Mapping conversion (lossless across all 17 types)
# ---------------------------------------------------------------------------


def source_card_to_mapping(card: SourceCard) -> dict[str, Any]:
    """Project a ``SourceCard`` into a Harvard-compatible, lossless mapping dict."""
    out: dict[str, Any] = {"source_id": card.source_id}
    if card.language.strip():
        out["language"] = card.language.strip()

    legacy_author = card.extra.get("legacy_author")
    if legacy_author is not None:
        if legacy_author:
            out["author"] = legacy_author
    elif card.authors:
        author_dicts = [
            entry for contrib in card.authors if (entry := contributor_to_dict(contrib))
        ]
        if card.has_et_al and author_dicts:
            author_dicts[-1] = {**author_dicts[-1], "et_al": True}
        if author_dicts:
            out["authors"] = author_dicts
            if len(card.authors) == 1 and card.authors[0].is_organisation:
                out["organisation"] = True
    if card.extra.get("legacy_organisation") == "true":
        out["organisation"] = True

    legacy_editor = card.extra.get("legacy_editor")
    if legacy_editor is not None:
        if legacy_editor:
            out["editor"] = legacy_editor
    elif card.editors:
        editor_dicts = [
            entry for contrib in card.editors if (entry := contributor_to_dict(contrib))
        ]
        if editor_dicts:
            out["editors"] = editor_dicts

    legacy_translator = card.extra.get("legacy_translator")
    if legacy_translator is not None:
        if legacy_translator:
            out["translator"] = legacy_translator
    elif card.translators:
        translator_dicts = [
            entry for contrib in card.translators if (entry := contributor_to_dict(contrib))
        ]
        if translator_dicts:
            out["translators"] = translator_dicts

    if card.other_contributors:
        other_dicts = [
            entry
            for contrib in card.other_contributors
            if (entry := contributor_to_dict(contrib, include_role=True))
        ]
        if other_dicts:
            out["other_contributors"] = other_dicts

    legacy_year = card.extra.get("legacy_year")
    legacy_pub_date = card.extra.get("legacy_published_date")
    year_str, pub_date = _partial_date_year_and_published(card.published_date)
    if legacy_year is not None:
        if legacy_year:
            out["year"] = legacy_year
    elif year_str:
        out["year"] = year_str
    if legacy_pub_date is not None:
        if legacy_pub_date:
            out["published_date"] = legacy_pub_date
    elif pub_date:
        out["published_date"] = pub_date
    if card.published_date is not None:
        out["published_date_struct"] = partial_date_to_dict(card.published_date)

    accessed = _partial_date_accessed(card.accessed_date)
    if accessed:
        out["accessed"] = accessed
    if card.accessed_date is not None:
        out["accessed_date_struct"] = partial_date_to_dict(card.accessed_date)
    if card.original_date is not None:
        out["original_date"] = partial_date_to_dict(card.original_date)
    if card.conference_date is not None:
        out["conference_date"] = partial_date_to_dict(card.conference_date)
    if card.is_dynamic_web:
        out["is_dynamic_web"] = True

    title = card.title.strip()
    subtitle = card.subtitle.strip()
    if title and subtitle:
        sep = " " if title[-1] in ":?!" else ": "
        out["title"] = f"{title}{sep}{subtitle}"
        out["raw_title"] = title
        out["subtitle"] = subtitle
    else:
        if title:
            out["title"] = title
        if subtitle:
            out["subtitle"] = subtitle
    if card.original_title.strip():
        out["original_title"] = card.original_title.strip()
    if card.short_title.strip():
        out["short_title"] = card.short_title.strip()
    if card.container_title.strip():
        out["container"] = card.container_title.strip()
    if card.container_title_short.strip():
        out["container_title_short"] = card.container_title_short.strip()
    if card.container_title_short_scheme.strip():
        out["container_title_short_scheme"] = card.container_title_short_scheme.strip()
    if card.collection_title.strip():
        out["collection_title"] = card.collection_title.strip()
    if card.volume_title.strip():
        out["volume_title"] = card.volume_title.strip()
    if card.title_casing != "raw":
        out["title_casing"] = card.title_casing

    if card.volume.strip():
        out["volume"] = card.volume.strip()
    if card.issue.strip():
        out["issue"] = card.issue.strip()
    if card.supplement.strip():
        out["supplement"] = card.supplement.strip()
    if card.pages.strip():
        out["pages"] = card.pages.strip()
    if card.article_number.strip():
        out["article_number"] = card.article_number.strip()
    if card.edition.strip():
        out["edition"] = card.edition.strip()
    if card.publisher.strip():
        out["publisher"] = card.publisher.strip()
    if card.publisher_place.strip():
        out["place"] = card.publisher_place.strip()
    if card.institution.strip():
        out["institution"] = card.institution.strip()
    if card.genre.strip():
        out["genre"] = card.genre.strip()
    if card.report_number.strip():
        out["number"] = card.report_number.strip()
    if card.version.strip():
        out["version"] = card.version.strip()
    if card.archive.strip():
        out["archive"] = card.archive.strip()
    if card.archive_id.strip():
        out["archive_id"] = card.archive_id.strip()
    if card.conference_name.strip():
        out["conference_name"] = card.conference_name.strip()
    if card.conference_location.strip():
        out["conference_location"] = card.conference_location.strip()

    # Extended handbook fields
    if card.handle.strip():
        out["handle"] = card.handle.strip()
    if card.descriptors:
        out["descriptors"] = list(card.descriptors)
    if card.translated_title.strip():
        out["translated_title"] = card.translated_title.strip()
    if card.part_label.strip():
        out["part_label"] = card.part_label.strip()
    if card.jurisdiction.strip():
        out["jurisdiction"] = card.jurisdiction.strip()
    if card.legal_citation.strip():
        out["legal_citation"] = card.legal_citation.strip()
    if card.court.strip():
        out["court"] = card.court.strip()

    # Identifiers & retraction
    if card.doi.strip():
        out["doi"] = card.doi.strip()
    if card.url.strip():
        out["url"] = card.url.strip()
    if card.isbn.strip():
        out["isbn"] = card.isbn.strip()
    if card.issn.strip():
        out["issn"] = card.issn.strip()
    if card.pmid.strip():
        out["pmid"] = card.pmid.strip()
    if card.pmcid.strip():
        out["pmcid"] = card.pmcid.strip()
    if card.arxiv_id.strip():
        out["arxiv_id"] = card.arxiv_id.strip()
    if card.retracted:
        out["retracted"] = True
    if card.retraction_doi:
        out["retraction_doi"] = card.retraction_doi

    if card.field_provenance:
        out["field_provenance"] = {str(k): str(v) for k, v in card.field_provenance.items()}

    legacy_locator = card.extra.get("legacy_locator")
    if legacy_locator:
        out["locator"] = legacy_locator
    if card.extra:
        non_legacy_extra = {
            k: v
            for k, v in card.extra.items()
            if k
            not in {
                "legacy_author",
                "legacy_organisation",
                "legacy_editor",
                "legacy_translator",
                "legacy_year",
                "legacy_published_date",
                "legacy_locator",
            }
        }
        if non_legacy_extra:
            out["extra"] = non_legacy_extra

    stype = normalize_source_type(card.source_type)
    raw_type = card.raw_source_type.strip()
    if stype != SourceType.OTHER:
        out["source_type"] = stype.value
    if raw_type:
        out["raw_source_type"] = raw_type
        out["type"] = raw_type
    else:
        mapped_type = CARD_TYPE_TO_CSL.get(stype, "")
        if mapped_type:
            out["type"] = mapped_type
    return out


def _apply_org_abbreviation(
    authors: tuple[Contributor, ...],
    org_abbreviation: str,
) -> tuple[Contributor, ...]:
    abbr = sanitize_text_field(org_abbreviation, max_len=40)
    if not abbr or len(authors) != 1:
        return authors
    sole = authors[0]
    if not sole.is_organisation or sole.organisation_abbreviation:
        return authors
    literal_name = sole.literal.strip() or sole.family.strip()
    if not literal_name:
        return authors
    updated = replace(
        sole,
        family=literal_name,
        given="",
        literal=literal_name,
        is_organisation=True,
        organisation_abbreviation=abbr,
    )
    return (updated,)


def _dedupe_contributors(contributors: tuple[Contributor, ...]) -> tuple[Contributor, ...]:
    if len(contributors) <= 1:
        return contributors
    seen: set[tuple[object, ...]] = set()
    out: list[Contributor] = []
    for c in contributors:
        key = (
            c.is_organisation,
            c.is_mononym,
            c.static_ordering,
            c.family.strip().casefold(),
            c.given.strip().casefold(),
            c.non_dropping_particle.strip().casefold(),
            c.dropping_particle.strip().casefold(),
            c.suffix.strip().casefold(),
            c.literal.strip().casefold(),
            c.role.strip().casefold(),
        )
        if key not in seen:
            seen.add(key)
            out.append(c)
    return tuple(out)


def mapping_to_source_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert any Camp Cite, Harvard, or Essay Writer mapping dict into a rich ``SourceCard``."""
    sid = source_id or ""
    if not sid:
        for key in ("source_id", "id", "short_id"):
            ident = clean_scalar(source.get(key))
            if ident:
                sid = ident
                break

    is_org = source.get("organisation") is True or source.get("organization") is True
    raw_authors = source.get("authors")
    has_structured_authors = isinstance(raw_authors, (list, tuple)) and bool(raw_authors)
    raw_parsed_authors, has_et_al = contributors_from_raw(
        raw_authors,
        source.get("author"),
        is_org=is_org,
        role="author",
    )
    authors = _dedupe_contributors(raw_parsed_authors)
    authors_deduped = len(authors) < len(raw_parsed_authors)
    org_abbr = clean_scalar(source.get("organisation_abbreviation")) or clean_scalar(
        source.get("organization_abbreviation")
    )
    if org_abbr:
        authors = _apply_org_abbreviation(authors, org_abbr)

    raw_parsed_editors, _ = contributors_from_raw(
        source.get("editors"),
        source.get("editor"),
        is_org=False,
        role="editor",
    )
    editors = _dedupe_contributors(raw_parsed_editors)
    editors_deduped = len(editors) < len(raw_parsed_editors)
    raw_parsed_translators, _ = contributors_from_raw(
        source.get("translators"),
        source.get("translator"),
        is_org=False,
        role="translator",
    )
    translators = _dedupe_contributors(raw_parsed_translators)
    translators_deduped = len(translators) < len(raw_parsed_translators)
    other_contributors, _ = contributors_from_raw(
        source.get("other_contributors"),
        None,
        is_org=False,
        role="contributor",
    )
    other_contributors = _dedupe_contributors(other_contributors)

    raw_source_type_explicit = clean_scalar(source.get("raw_source_type"))
    raw_type_field = clean_scalar(source.get("type"))
    raw_source_type_field = clean_scalar(source.get("source_type"))
    effective_type_str = raw_source_type_field or raw_type_field
    source_type = normalize_source_type(effective_type_str)
    if raw_source_type_explicit:
        raw_source_type = raw_source_type_explicit.casefold()
    elif raw_source_type_field:
        raw_source_type = (
            raw_source_type_field.casefold()
            if raw_source_type_field.casefold() != source_type.value
            else ""
        )
    elif raw_type_field:
        raw_source_type = raw_type_field.casefold()
    else:
        raw_source_type = ""

    # Dates
    pub_date: PartialDate | None
    if isinstance(source.get("published_date_struct"), (PartialDate, Mapping)):
        pub_date = coerce_partial_date(source.get("published_date_struct"))
    else:
        raw_pub_obj = source.get("published_date") or source.get("date")
        raw_year = clean_scalar(source.get("year"))
        if isinstance(raw_pub_obj, (PartialDate, Mapping)):
            pub_date = coerce_partial_date(raw_pub_obj)
        else:
            raw_pub_str = clean_scalar(raw_pub_obj)
            pub_date = (
                parse_partial_date(raw_year, raw_pub_str) if (raw_year or raw_pub_str) else None
            )

    accessed_date: PartialDate | None = None
    if isinstance(source.get("accessed_date_struct"), (PartialDate, Mapping)):
        accessed_date = coerce_partial_date(source.get("accessed_date_struct"))
    elif isinstance(source.get("accessed_date"), (PartialDate, Mapping)):
        accessed_date = coerce_partial_date(source.get("accessed_date"))
    else:
        accessed_raw = sanitize_text_field(
            clean_scalar(source.get("accessed")) or clean_scalar(source.get("accessed_date")),
            max_len=MAX_DATE_FIELD_LEN,
        )
        if accessed_raw:
            iso_acc = _ISO_YMD_RE.fullmatch(accessed_raw)
            if iso_acc is not None:
                m_val, d_val = int(iso_acc.group(2)), int(iso_acc.group(3))
                if 1 <= m_val <= 12 and 1 <= d_val <= 31:
                    accessed_date = PartialDate(
                        year=int(iso_acc.group(1)),
                        month=m_val,
                        day=d_val,
                        raw=accessed_raw,
                    )
                else:
                    accessed_date = PartialDate(raw=accessed_raw)
            else:
                accessed_date = PartialDate(raw=accessed_raw)

    original_date = coerce_partial_date(source.get("original_date"))
    conference_date = coerce_partial_date(source.get("conference_date"))

    # Container, place, report_number aliases
    container = ""
    for alias in ("container", "container_title", "journal"):
        val = sanitize_text_field(clean_scalar(source.get(alias)))
        if val:
            container = val
            break
    place = sanitize_text_field(
        clean_scalar(source.get("publisher_place")) or clean_scalar(source.get("place")),
        max_len=240,
    )
    report_number = sanitize_text_field(
        clean_scalar(source.get("report_number")) or clean_scalar(source.get("number")),
        max_len=240,
    )

    raw_title = sanitize_text_field(clean_scalar(source.get("raw_title")))
    title = raw_title or sanitize_text_field(clean_scalar(source.get("title")))
    subtitle = sanitize_text_field(clean_scalar(source.get("subtitle")))

    raw_casing = clean_scalar(source.get("title_casing"))
    title_casing: TitleCasing = (
        raw_casing  # type: ignore[assignment]
        if raw_casing in {"raw", "sentence", "title"}
        else "raw"
    )

    raw_prov = source.get("field_provenance")
    prov_map: dict[str, FieldProvenance | str] = {}
    if isinstance(raw_prov, Mapping):
        for k, v in raw_prov.items():
            if len(prov_map) >= MAX_PROVENANCE_KEYS:
                break
            key_str = sanitize_text_field(str(k), max_len=80)
            if not key_str:
                continue
            prov_map[key_str] = (
                v if isinstance(v, FieldProvenance) else sanitize_text_field(str(v), max_len=120)
            )

    extra: dict[str, str] = {}
    raw_extra = source.get("extra")
    if isinstance(raw_extra, Mapping):
        user_extra_count = 0
        for k, v in raw_extra.items():
            key_str = sanitize_text_field(str(k), max_len=80)
            if not key_str or key_str.startswith("legacy_"):
                continue
            if user_extra_count >= MAX_EXTRA_KEYS:
                break
            extra[key_str] = sanitize_text_field(str(v), max_len=MAX_FREE_TEXT_LEN)
            user_extra_count += 1
    if not has_structured_authors and not authors_deduped and source.get("author") is not None:
        extra["legacy_author"] = sanitize_text_field(
            clean_scalar(source.get("author")), max_len=MAX_FREE_TEXT_LEN
        )
    if is_org and not has_structured_authors:
        extra["legacy_organisation"] = "true"
    if (
        not editors_deduped
        and not isinstance(source.get("editors"), (list, tuple))
        and isinstance(source.get("editor"), str)
    ):
        extra["legacy_editor"] = sanitize_text_field(
            clean_scalar(source.get("editor")), max_len=MAX_FREE_TEXT_LEN
        )
    if (
        not translators_deduped
        and not isinstance(source.get("translators"), (list, tuple))
        and isinstance(source.get("translator"), str)
    ):
        extra["legacy_translator"] = sanitize_text_field(
            clean_scalar(source.get("translator")), max_len=MAX_FREE_TEXT_LEN
        )
    if "published_date_struct" not in source:
        raw_year_str = sanitize_text_field(
            clean_scalar(source.get("year")), max_len=MAX_DATE_FIELD_LEN
        )
        if raw_year_str:
            extra["legacy_year"] = raw_year_str
        raw_pub_str = sanitize_text_field(
            clean_scalar(source.get("published_date")) or clean_scalar(source.get("date")),
            max_len=MAX_DATE_FIELD_LEN,
        )
        if raw_pub_str:
            extra["legacy_published_date"] = raw_pub_str
    raw_locator = sanitize_text_field(clean_scalar(source.get("locator")), max_len=240)
    if raw_locator:
        extra["legacy_locator"] = raw_locator

    return SourceCard(
        source_id=sid,
        source_type=source_type,
        raw_source_type=raw_source_type,
        language=sanitize_text_field(clean_scalar(source.get("language")), max_len=40),
        authors=authors,
        editors=editors,
        translators=translators,
        other_contributors=other_contributors,
        has_et_al=has_et_al,
        published_date=pub_date,
        accessed_date=accessed_date,
        original_date=original_date,
        is_dynamic_web=source.get("is_dynamic_web") is True,
        title=title,
        subtitle=subtitle,
        original_title=sanitize_text_field(clean_scalar(source.get("original_title"))),
        short_title=sanitize_text_field(clean_scalar(source.get("short_title")), max_len=240),
        container_title=container,
        container_title_short=sanitize_text_field(
            clean_scalar(source.get("container_title_short")), max_len=240
        ),
        container_title_short_scheme=sanitize_text_field(
            clean_scalar(source.get("container_title_short_scheme")), max_len=80
        ),
        collection_title=sanitize_text_field(clean_scalar(source.get("collection_title"))),
        volume_title=sanitize_text_field(clean_scalar(source.get("volume_title"))),
        title_casing=title_casing,
        volume=sanitize_text_field(clean_scalar(source.get("volume")), max_len=80),
        issue=sanitize_text_field(clean_scalar(source.get("issue")), max_len=80),
        supplement=sanitize_text_field(clean_scalar(source.get("supplement")), max_len=80),
        pages=sanitize_text_field(clean_scalar(source.get("pages")), max_len=80),
        article_number=sanitize_text_field(clean_scalar(source.get("article_number")), max_len=80),
        edition=sanitize_text_field(clean_scalar(source.get("edition")), max_len=80),
        publisher=sanitize_text_field(clean_scalar(source.get("publisher")), max_len=300),
        publisher_place=place,
        institution=sanitize_text_field(clean_scalar(source.get("institution")), max_len=300),
        genre=sanitize_text_field(clean_scalar(source.get("genre")), max_len=120),
        report_number=report_number,
        version=sanitize_text_field(clean_scalar(source.get("version")), max_len=120),
        archive=sanitize_text_field(clean_scalar(source.get("archive")), max_len=240),
        archive_id=sanitize_text_field(clean_scalar(source.get("archive_id")), max_len=120),
        conference_name=sanitize_text_field(
            clean_scalar(source.get("conference_name")), max_len=300
        ),
        conference_location=sanitize_text_field(
            clean_scalar(source.get("conference_location")), max_len=240
        ),
        conference_date=conference_date,
        handle=normalize_handle(clean_scalar(source.get("handle"))),
        descriptors=normalize_descriptors(source.get("descriptors")),
        translated_title=sanitize_text_field(clean_scalar(source.get("translated_title"))),
        part_label=sanitize_text_field(clean_scalar(source.get("part_label")), max_len=160),
        jurisdiction=normalize_jurisdiction(clean_scalar(source.get("jurisdiction"))),
        legal_citation=sanitize_text_field(clean_scalar(source.get("legal_citation")), max_len=300),
        court=sanitize_text_field(clean_scalar(source.get("court")), max_len=240),
        doi=sanitize_text_field(clean_scalar(source.get("doi")), max_len=240),
        url=sanitize_text_field(clean_scalar(source.get("url")), max_len=500),
        isbn=sanitize_text_field(clean_scalar(source.get("isbn")), max_len=80),
        issn=sanitize_text_field(clean_scalar(source.get("issn")), max_len=80),
        pmid=sanitize_text_field(clean_scalar(source.get("pmid")), max_len=80),
        pmcid=sanitize_text_field(clean_scalar(source.get("pmcid")), max_len=80),
        arxiv_id=sanitize_text_field(clean_scalar(source.get("arxiv_id")), max_len=80),
        retracted=_is_truthy_flag(source.get("retracted")),
        retraction_doi=sanitize_text_field(clean_scalar(source.get("retraction_doi")), max_len=240)
        or None,
        field_provenance=prov_map,
        extra=extra,
    )
