"""Standalone Camp Cite generate() and check() engine (zero essay_writer imports)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from camp_cite.docx_io import (
    DocxDocumentSnapshot,
    DocxParagraph,
    DocxRefusalError,
    is_appendix_stop_line,
    is_reference_heading_line,
    read_docx,
    write_references_docx,
)
from camp_cite.identifiers import canonical_doi, canonical_url
from camp_cite.model import (
    BibliographyLayout,
    CheckCoverage,
    CheckIssue,
    CheckReport,
    CitationCluster,
    CitationItem,
    FieldProvenance,
    Locator,
    MetadataResolver,
    PartialDate,
    ReferenceEntry,
    SourceCard,
    SourceType,
    SourceVerifier,
    TextRun,
    Verdict,
)
from camp_cite.names import AUTHOR_PARTICLES, fold_sort_text
from camp_cite.pages import parse_locator
from camp_cite.registry import get_style
from camp_cite.styles.apa7 import RESERVED_SOURCE_TYPES, is_supported_source_type
from camp_cite.styles.harvard_ctr.source_adapter import mapping_to_source_card

# ---------------------------------------------------------------------------
# Strictly linear-time regexes (bounded windows & possessive quantifiers)
# ---------------------------------------------------------------------------

_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})$")
_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\b")
_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(r"\[missing[^\]]{0,60}\]", re.IGNORECASE)

_PAREN_WINDOW_RE: Final[re.Pattern[str]] = re.compile(r"\(([^()]{4,220})\)")
_YEAR_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)((?:1[5-9]\d{2}|20\d{2})[a-z]?)(?!\d)|\b(n\.d\.(?:\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:\s++[a-z])?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_SECONDARY_IN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(as\s++)?cited\s++in\b",
    re.IGNORECASE,
)
_CITATION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:see\s++also|see|e\.g\.,?|cf\.|compare|for\s++example,?|also|quoted\s++in)\s++",
    re.IGNORECASE,
)
_PAGE_PINPOINT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(pp?\.\s*+[A-Za-z]?\d{1,5}(?:\s*+[-\u2013]\s*+[A-Za-z]?\d{1,5})?)",
    re.IGNORECASE,
)
_DOUBLE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r",,|(?<!\.)\.\.(?!\.)|,\s*+\)|\(\s*+,")
_AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(r"\bAvailable\s++at\s*+:", re.IGNORECASE)
_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:[^()]{1,60}\)",
    re.IGNORECASE,
)
_RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{0,40}\bfrom\s++https?://",
    re.IGNORECASE,
)
_BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"(?<!/)doi:\s*+10\.", re.IGNORECASE)
_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,180}\.(?:\s*+$|\s*+\(Accessed)",
    re.IGNORECASE,
)
_PUBLISHER_CITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\.\s++)([A-Z][A-Za-z.\s-]{1,28}(?:,\s*+[A-Z]{2})?)\s*+:\s++([A-Z][A-Za-z0-9&'\s-]{1,48})\.",
)
_AUTHOR_AND_RE: Final[re.Pattern[str]] = re.compile(r"\band\b")
_AUTHOR_AMP_RE: Final[re.Pattern[str]] = re.compile(r"&")
_ET_AL_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_NARRATIVE_YEAR_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[A-Z]{2,10},\s*+)?((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.|no\s++date|in\s++press)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_WORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z\u00C0-\u024F'-]{2,40}")

_NON_AUTHOR_FIRST_WORDS: Final[frozenset[str]] = frozenset(
    {
        "in",
        "since",
        "from",
        "around",
        "about",
        "during",
        "between",
        "circa",
        "ca",
        "born",
        "died",
        "founded",
        "est",
        "aged",
        "until",
        "before",
        "after",
        "by",
        "for",
        "of",
        "on",
        "at",
        "to",
        "over",
        "under",
        "near",
        "through",
        "figure",
        "fig",
        "table",
        "section",
        "chapter",
        "appendix",
        "appendices",
        "annex",
        "phase",
        "stage",
        "step",
        "version",
        "page",
        "pp",
        "gdp",
        "budget",
        "survey",
        "report",
        "act",
        "policy",
        "strategy",
        "model",
        "framework",
        "theory",
        "hypothesis",
        "example",
        "case",
        "data",
        "evidence",
        "study",
        "review",
        "results",
        "result",
        "conclusion",
        "conclusions",
        "introduction",
        "discussion",
        "methods",
        "methodology",
        "abstract",
        "summary",
        "analysis",
        "findings",
        "finding",
        "overview",
        "background",
        "context",
        "plan",
        "draft",
        "chart",
        "graph",
        "box",
        "note",
        "part",
        "unit",
        "term",
        "level",
        "band",
        "group",
        "sample",
        "period",
        "decade",
        "century",
        "year",
        "years",
        "the",
        "this",
        "that",
        "these",
        "those",
        "a",
        "an",
        "and",
        "or",
        "but",
        "as",
        "if",
        "when",
        "while",
        "where",
        "with",
        "without",
        "winter",
        "summer",
        "spring",
        "autumn",
        "fall",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)

_PROSE_CLAUSE_MARKERS: Final[tuple[str, ...]] = (
    " was ",
    " were ",
    " is ",
    " are ",
    " rose ",
    " fell ",
    " had ",
    " have ",
    " has ",
    " changed ",
    " alone",
    " percent",
    "%",
    "=",
    "<",
    ">",
)

_SOURCE_TYPE_MAP: Final[dict[str, SourceType]] = {
    "journal_article": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "article": SourceType.JOURNAL_ARTICLE,
    "book": SourceType.BOOK,
    "monograph": SourceType.BOOK,
    "book_chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "report": SourceType.REPORT,
    "working-paper": SourceType.REPORT,
    "thesis": SourceType.THESIS,
    "dissertation": SourceType.THESIS,
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "news_article": SourceType.NEWS_ARTICLE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    "preprint": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
    "other": SourceType.OTHER,
    "conference_paper": SourceType.CONFERENCE_PAPER,
    "paper-conference": SourceType.CONFERENCE_PAPER,
    "dataset": SourceType.DATASET,
    "software": SourceType.SOFTWARE,
    "legislation": SourceType.LEGISLATION,
    "case_law": SourceType.CASE_LAW,
    "standard": SourceType.STANDARD,
    "audiovisual": SourceType.AUDIOVISUAL,
}


# ---------------------------------------------------------------------------
# Public Engine Result Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GeneratedSourceOutput:
    """Rendered parenthetical, narrative, and bibliography output for one source."""

    source_id: str
    parenthetical: str
    narrative: str
    parenthetical_runs: tuple[TextRun, ...]
    narrative_runs: tuple[TextRun, ...]
    reference: ReferenceEntry
    field_provenance: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    missing_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.field_provenance, MappingProxyType):
            object.__setattr__(
                self, "field_provenance", MappingProxyType(dict(self.field_provenance))
            )


@dataclass(frozen=True)
class GenerateResult:
    """Structured output of ``camp_cite.generate()``."""

    style_id: str
    style_display_name: str
    heading: str
    layout: BibliographyLayout
    entries: tuple[ReferenceEntry, ...] = ()
    citations: tuple[GeneratedSourceOutput, ...] = ()
    before_you_submit: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    output_docx: str = ""
    used_online_lookup: bool = False
    summary: str = ""


@dataclass(frozen=True)
class TextDraftInput:
    """Plain-text draft input for ``camp_cite.check()`` when no ``.docx`` file is used."""

    body: str = ""
    references: str = ""
    title: str = ""


# ---------------------------------------------------------------------------
# Input Normalization & Optional Resolution Helpers
# ---------------------------------------------------------------------------


def _clean_str(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def _resolve_source_type(raw_type: str) -> SourceType:
    key = raw_type.strip().casefold().replace(" ", "_")
    if key in _SOURCE_TYPE_MAP:
        return _SOURCE_TYPE_MAP[key]
    dashed = key.replace("_", "-")
    if dashed in _SOURCE_TYPE_MAP:
        return _SOURCE_TYPE_MAP[dashed]
    return SourceType.OTHER


def _parse_partial_date(raw_year: str, raw_pub: str) -> PartialDate | None:
    pub = raw_pub.strip()
    yr = raw_year.strip()
    if not pub and not yr:
        return None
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


def _looks_like_doi_string(raw: str) -> bool:
    low = raw.strip().casefold()
    return (
        low.startswith("10.")
        or low.startswith("doi:")
        or low.startswith("https://doi.org/")
        or low.startswith("http://doi.org/")
        or low.startswith("https://dx.doi.org/")
        or low.startswith("http://dx.doi.org/")
        or low.startswith("doi.org/")
    )


def _tag_user_provenance(card: SourceCard) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    checks: tuple[tuple[str, bool], ...] = (
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("published_date", card.published_date is not None),
        ("title", bool(card.title.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("pages", bool(card.pages.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
    )
    for key, present in checks:
        if present and key not in prov:
            prov[key] = FieldProvenance.USER_SUPPLIED
    return replace(card, field_provenance=prov)


def _card_from_input(
    raw: SourceCard | Mapping[str, Any] | str, index: int
) -> tuple[SourceCard, bool]:
    """Convert one input into ``(SourceCard, was_bare_lookup_string)``."""
    default_id = f"S{index + 1}"
    if isinstance(raw, SourceCard):
        sid = raw.source_id.strip() or default_id
        card = replace(raw, source_id=sid) if sid != raw.source_id else raw
        return _tag_user_provenance(card), False

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError(f"Source entry #{index + 1} cannot be empty.")
        if _looks_like_doi_string(text):
            doi = canonical_doi(text)
            if doi:
                return (
                    SourceCard(
                        source_id=default_id,
                        source_type=SourceType.JOURNAL_ARTICLE,
                        doi=doi,
                        field_provenance={"doi": FieldProvenance.USER_SUPPLIED},
                    ),
                    True,
                )
        if text.casefold().startswith(("http://", "https://")):
            url = canonical_url(text) or text
            return (
                SourceCard(
                    source_id=default_id,
                    source_type=SourceType.WEBPAGE,
                    url=url,
                    field_provenance={"url": FieldProvenance.USER_SUPPLIED},
                ),
                True,
            )
        return (
            SourceCard(
                source_id=default_id,
                source_type=SourceType.OTHER,
                title=text,
                field_provenance={"title": FieldProvenance.USER_SUPPLIED},
            ),
            True,
        )

    if not isinstance(raw, Mapping):
        raise TypeError(f"Unsupported source entry type at index {index}: {type(raw).__name__}")

    normalized = dict(raw)
    sid = _clean_str(normalized.get("source_id")) or default_id
    raw_type = _clean_str(normalized.get("source_type")) or _clean_str(normalized.get("type"))
    if raw_type:
        normalized["type"] = raw_type
    if not _clean_str(normalized.get("container")):
        for alias in ("container_title", "journal"):
            val = _clean_str(normalized.get(alias))
            if val:
                normalized["container"] = val
                break
    if not _clean_str(normalized.get("place")) and _clean_str(normalized.get("publisher_place")):
        normalized["place"] = _clean_str(normalized.get("publisher_place"))
    if not _clean_str(normalized.get("number")) and _clean_str(normalized.get("report_number")):
        normalized["number"] = _clean_str(normalized.get("report_number"))
    if not _clean_str(normalized.get("accessed")) and _clean_str(normalized.get("accessed_date")):
        normalized["accessed"] = _clean_str(normalized.get("accessed_date"))

    base = mapping_to_source_card(normalized, source_id=sid)
    resolved_type = _resolve_source_type(raw_type) if raw_type else base.source_type
    raw_year = _clean_str(normalized.get("year"))
    raw_pub = _clean_str(normalized.get("published_date")) or _clean_str(normalized.get("date"))
    pub_date = (
        _parse_partial_date(raw_year, raw_pub) if (raw_year or raw_pub) else base.published_date
    )

    authors = base.authors
    org_abbr = _clean_str(normalized.get("organisation_abbreviation"))
    if org_abbr and len(authors) == 1 and authors[0].is_organisation:
        sole = authors[0]
        lit = sole.literal.strip() or sole.family.strip()
        if lit:
            authors = (
                replace(
                    sole,
                    family=lit,
                    given="",
                    literal=lit,
                    is_organisation=True,
                    organisation_abbreviation=org_abbr,
                ),
            )

    raw_prov = normalized.get("field_provenance")
    prov_map: dict[str, FieldProvenance | str] = (
        {str(k): str(v) for k, v in raw_prov.items()} if isinstance(raw_prov, Mapping) else {}
    )
    card = replace(
        base,
        source_id=sid,
        source_type=resolved_type,
        raw_source_type=raw_type.casefold() if raw_type else base.raw_source_type,
        authors=authors,
        published_date=pub_date,
        is_dynamic_web=normalized.get("is_dynamic_web") is True,
        subtitle=_clean_str(normalized.get("subtitle")) or base.subtitle,
        container_title_short=_clean_str(normalized.get("container_title_short"))
        or base.container_title_short,
        institution=_clean_str(normalized.get("institution")) or base.institution,
        genre=_clean_str(normalized.get("genre")) or base.genre,
        report_number=_clean_str(normalized.get("report_number"))
        or _clean_str(normalized.get("number"))
        or base.report_number,
        version=_clean_str(normalized.get("version")) or base.version,
        archive=_clean_str(normalized.get("archive")) or base.archive,
        isbn=_clean_str(normalized.get("isbn")) or base.isbn,
        issn=_clean_str(normalized.get("issn")) or base.issn,
        pmid=_clean_str(normalized.get("pmid")) or base.pmid,
        arxiv_id=_clean_str(normalized.get("arxiv_id")) or base.arxiv_id,
        retracted=normalized.get("retracted") is True,
        retraction_doi=_clean_str(normalized.get("retraction_doi")) or None,
        field_provenance=prov_map,
    )
    return _tag_user_provenance(card), False


def _merge_resolved_card(user_card: SourceCard, resolved: SourceCard) -> SourceCard:
    """Fill only missing fields on ``user_card`` from ``resolved``, tagging provenance."""
    prov: dict[str, FieldProvenance | str] = dict(user_card.field_provenance)
    updates: dict[str, Any] = {}

    def _fill(field_name: str, user_val: Any, res_val: Any) -> None:
        if not user_val and res_val:
            updates[field_name] = res_val
            prov[field_name] = resolved.field_provenance.get(field_name, FieldProvenance.INFERRED)

    if user_card.source_type == SourceType.OTHER and resolved.source_type != SourceType.OTHER:
        updates["source_type"] = resolved.source_type
    _fill("authors", user_card.authors, resolved.authors)
    _fill("editors", user_card.editors, resolved.editors)
    _fill("translators", user_card.translators, resolved.translators)
    _fill("published_date", user_card.published_date, resolved.published_date)
    _fill("title", user_card.title.strip(), resolved.title.strip())
    _fill("subtitle", user_card.subtitle.strip(), resolved.subtitle.strip())
    _fill("container_title", user_card.container_title.strip(), resolved.container_title.strip())
    _fill(
        "container_title_short",
        user_card.container_title_short.strip(),
        resolved.container_title_short.strip(),
    )
    _fill("volume", user_card.volume.strip(), resolved.volume.strip())
    _fill("issue", user_card.issue.strip(), resolved.issue.strip())
    _fill("pages", user_card.pages.strip(), resolved.pages.strip())
    _fill("article_number", user_card.article_number.strip(), resolved.article_number.strip())
    _fill("edition", user_card.edition.strip(), resolved.edition.strip())
    _fill("publisher", user_card.publisher.strip(), resolved.publisher.strip())
    _fill("publisher_place", user_card.publisher_place.strip(), resolved.publisher_place.strip())
    _fill("institution", user_card.institution.strip(), resolved.institution.strip())
    _fill("doi", user_card.doi.strip(), resolved.doi.strip())
    _fill("url", user_card.url.strip(), resolved.url.strip())
    if resolved.retracted and not user_card.retracted:
        updates["retracted"] = True
        if resolved.retraction_doi:
            updates["retraction_doi"] = resolved.retraction_doi
    updates["field_provenance"] = prov
    return replace(user_card, **updates)


def _needs_resolution(card: SourceCard) -> bool:
    return not (card.authors and card.published_date is not None and card.title.strip()) or (
        card.source_type == SourceType.JOURNAL_ARTICLE and not card.container_title.strip()
    )


def _missing_fields_for_style(
    card: SourceCard,
    *,
    style_id: str,
    was_bare_offline: bool,
) -> tuple[tuple[str, ...], list[str]]:
    """Return ``(missing_field_names, before_you_submit_items)`` for one card."""
    missing: list[str] = []
    checklist: list[str] = []
    label = card.source_id

    if card.retracted:
        notice = f" (notice DOI: {card.retraction_doi})" if card.retraction_doi else ""
        checklist.append(
            f"{label}: This work is flagged as retracted{notice} — verify whether it should be cited."
        )

    if was_bare_offline:
        checklist.append(
            f"{label}: Generated offline from an identifier/title only — supply full bibliographic details or enable online lookup."
        )

    if not card.authors and not card.editors:
        missing.append("authors")
        if card.source_type in {SourceType.WEBPAGE, SourceType.NEWS_ARTICLE}:
            checklist.append(
                f"{label}: No author or organisation provided — confirm whether an author or organisation should be credited."
            )
        else:
            checklist.append(
                f"{label}: Missing author or organisation name — add the author(s) before submitting."
            )

    if card.published_date is None or card.published_date.status == "no_date":
        missing.append("year")
        checklist.append(
            f"{label}: Missing publication year — confirm the date or verify that 'no date' / 'n.d.' is intended."
        )

    if not card.title.strip():
        missing.append("title")
        checklist.append(f"{label}: Missing title — add the full title of the work.")

    stype = (
        card.source_type
        if isinstance(card.source_type, SourceType)
        else _resolve_source_type(str(card.source_type))
    )
    if stype == SourceType.JOURNAL_ARTICLE:
        if not card.container_title.strip():
            missing.append("journal")
            checklist.append(f"{label}: Missing journal name.")
        if not card.volume.strip() and not card.doi.strip():
            missing.append("volume")
            checklist.append(
                f"{label}: Missing volume/pages or DOI — check the published article details."
            )
    elif stype == SourceType.BOOK:
        if style_id == "harvard_ctr" and not card.publisher_place.strip():
            missing.append("publisher_place")
            checklist.append(
                f"{label}: Missing city/place of publication (required for books in Harvard (Cite Them Right, UK))."
            )
        if not card.publisher.strip():
            missing.append("publisher")
            checklist.append(f"{label}: Missing publisher name.")
    elif stype == SourceType.BOOK_CHAPTER:
        if not card.container_title.strip():
            missing.append("book_title")
            checklist.append(f"{label}: Missing edited book title for this book chapter.")
        if not card.editors:
            missing.append("editors")
            checklist.append(f"{label}: Missing book editor(s) for this chapter.")
        if not card.pages.strip():
            missing.append("pages")
            checklist.append(f"{label}: Missing chapter page range.")
        if style_id == "harvard_ctr" and not card.publisher_place.strip():
            missing.append("publisher_place")
            checklist.append(
                f"{label}: Missing city/place of publication (required in Harvard (Cite Them Right, UK))."
            )
        if not card.publisher.strip():
            missing.append("publisher")
            checklist.append(f"{label}: Missing publisher name.")
    elif stype == SourceType.WEBPAGE:
        if (
            style_id == "harvard_ctr"
            and card.url.strip()
            and not card.doi.strip()
            and card.accessed_date is None
        ):
            missing.append("accessed_date")
            checklist.append(
                f"{label}: Missing accessed date for webpage (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
            )
    elif stype == SourceType.THESIS:
        if not card.institution.strip() and not card.publisher.strip():
            missing.append("institution")
            checklist.append(f"{label}: Missing awarding university/institution.")

    if style_id == "apa7" and (
        stype in RESERVED_SOURCE_TYPES or not is_supported_source_type(stype)
    ):
        checklist.append(
            f"{label}: Source type '{stype.value}' used the general APA 7th fallback template — verify formatting against the APA 7th manual."
        )

    return tuple(missing), checklist


# ---------------------------------------------------------------------------
# Standalone generate()
# ---------------------------------------------------------------------------


def generate(
    sources: Sequence[SourceCard | Mapping[str, Any] | str],
    *,
    style_id: str = "harvard_ctr",
    resolver: MetadataResolver | None = None,
    output_docx: Path | str | None = None,
    overwrite: bool = False,
) -> GenerateResult:
    """Generate in-text citations and an ordered, styled References list for ``sources``.

    Offline by default: never makes network requests when ``resolver is None``.
    Zero inline ``[missing ...]`` placeholders are emitted; missing target-style
    fields are reported in ``before_you_submit``.
    """
    plugin = get_style(style_id)
    meta = plugin.metadata
    if not sources:
        raise ValueError("Please provide at least one source to generate references.")

    cards: list[SourceCard] = []
    bare_offline_ids: set[str] = set()
    used_online = False
    warnings: list[str] = []

    seen_ids: set[str] = set()
    for idx, raw in enumerate(sources):
        card, was_bare = _card_from_input(raw, idx)
        if card.source_id in seen_ids:
            suffix = 2
            while f"{card.source_id}_{suffix}" in seen_ids:
                suffix += 1
            card = replace(card, source_id=f"{card.source_id}_{suffix}")
        seen_ids.add(card.source_id)

        if resolver is not None and _needs_resolution(card):
            used_online = True
            resolved_card: SourceCard | None = None
            if card.doi.strip():
                resolved_card = resolver.resolve_doi(card.doi.strip())
            elif card.title.strip():
                lead_author = card.authors[0].family if card.authors else ""
                yr = card.published_date.year if card.published_date else None
                matches = resolver.resolve_query(
                    title=card.title.strip(),
                    author=lead_author,
                    year=yr,
                )
                if matches:
                    resolved_card = matches[0]
            if resolved_card is not None:
                card = _merge_resolved_card(card, resolved_card)
            elif was_bare:
                warnings.append(
                    f"{card.source_id}: Online lookup found no matching bibliographic record."
                )
        elif was_bare and resolver is None:
            bare_offline_ids.add(card.source_id)

        cards.append(card)

    plan = plugin.plan_document(cards)
    raw_entries = plugin.render_bibliography(plan)
    entries_by_id: dict[str, ReferenceEntry] = {}
    cleaned_entries: list[ReferenceEntry] = []

    for entry in raw_entries:
        if _PLACEHOLDER_RE.search(entry.text):
            cleaned_runs = tuple(
                replace(r, text=_PLACEHOLDER_RE.sub("", r.text))
                for r in entry.runs
                if _PLACEHOLDER_RE.sub("", r.text)
            )
            cleaned_text = "".join(r.text for r in cleaned_runs).strip()
            entry = replace(entry, text=cleaned_text, runs=cleaned_runs)
        entries_by_id[entry.source_id] = entry
        cleaned_entries.append(entry)

    citations_out: list[GeneratedSourceOutput] = []
    before_you_submit: list[str] = []

    for pos, sid in enumerate(plan.bibliography_order):
        card = plan.cards[sid]
        paren_cluster = CitationCluster(
            occurrence_id=f"gen-p-{pos}",
            form="parenthetical",
            items=(CitationItem(source_id=sid),),
            position_index=pos * 2,
        )
        narr_cluster = CitationCluster(
            occurrence_id=f"gen-n-{pos}",
            form="narrative",
            items=(CitationItem(source_id=sid),),
            position_index=pos * 2 + 1,
        )
        rendered_p = plugin.render_cluster(paren_cluster, plan)
        rendered_n = plugin.render_cluster(narr_cluster, plan)
        missing, checklist_items = _missing_fields_for_style(
            card,
            style_id=meta.style_id,
            was_bare_offline=sid in bare_offline_ids,
        )
        before_you_submit.extend(checklist_items)
        if card.retracted:
            warnings.append(f"{sid}: Retracted work flagged.")

        prov_strs = {str(k): str(v) for k, v in card.field_provenance.items()}
        citations_out.append(
            GeneratedSourceOutput(
                source_id=sid,
                parenthetical=rendered_p.inline_text,
                narrative=rendered_n.inline_text,
                parenthetical_runs=rendered_p.inline_runs,
                narrative_runs=rendered_n.inline_runs,
                reference=entries_by_id[sid],
                field_provenance=prov_strs,
                missing_fields=missing,
            )
        )

    written_path = ""
    if output_docx is not None:
        saved = write_references_docx(
            cleaned_entries,
            output_docx,
            layout=meta.bibliography_layout,
            style_display_name=meta.display_name,
            heading=meta.default_heading,
            overwrite=overwrite,
        )
        written_path = str(saved)

    checklist_note = (
        f" {len(before_you_submit)} item(s) to check before submitting."
        if before_you_submit
        else " All recommended fields are present."
    )
    summary = (
        f"Generated {len(cleaned_entries)} reference(s) in {meta.display_name}.{checklist_note}"
    )
    return GenerateResult(
        style_id=meta.style_id,
        style_display_name=meta.display_name,
        heading=meta.default_heading,
        layout=meta.bibliography_layout,
        entries=tuple(cleaned_entries),
        citations=tuple(citations_out),
        before_you_submit=tuple(before_you_submit),
        warnings=tuple(warnings),
        output_docx=written_path,
        used_online_lookup=used_online,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Deterministic check() Helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ExtractedCitation:
    raw: str
    form: str  # "parenthetical" | "narrative"
    author_text: str
    lead_key: str
    year_norm: str
    year_raw: str
    locator_raw: str
    location: str
    is_secondary: bool = False
    secondary_connector: str = ""


@dataclass(frozen=True)
class _ParsedReference:
    index: int
    raw: str
    author_slot: str
    lead_key: str
    org_acronym: str
    year_raw: str
    year_norm: str
    date_status: str  # "dated" | "no_date" | "in_press"
    date_year_int: int | None
    sort_author_key: str
    has_italics: bool
    location: str


def _normalize_year_token(raw: str) -> tuple[str, str, int | None]:
    """Return ``(normalized_year, status, year_int)``."""
    low = " ".join(raw.strip().casefold().split())
    if low.startswith(("n.d", "no date")):
        suffix_m = re.search(r"[-\s]([a-z])$", low)
        suf = suffix_m.group(1) if suffix_m else ""
        return (f"nd{suf}", "no_date", None)
    if low.startswith("in press"):
        suffix_m = re.search(r"[-\s]([a-z])$", low)
        suf = suffix_m.group(1) if suffix_m else ""
        return (f"inpress{suf}", "in_press", None)
    m = re.match(r"^(\d{4})([a-z]?)$", low)
    if m is not None:
        return (f"{m.group(1)}{m.group(2)}", "dated", int(m.group(1)))
    return (low, "dated", None)


def _strip_particles_for_sort(folded_text: str) -> str:
    parts = folded_text.split()
    idx = 0
    while idx < len(parts) - 1 and parts[idx] in AUTHOR_PARTICLES:
        idx += 1
    return " ".join(parts[idx:]) if parts else folded_text


def _lead_author_key(author_text: str) -> str:
    """Extract a folded primary surname or organisation match key from an author phrase."""
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned:
        return ""
    # Split off second author if joined by & or 'and'
    first_chunk = re.split(r"\s++(?:&|and)\s++", cleaned, maxsplit=1)[0].strip(" ,.;:")
    # If comma-separated surname list like "Smith, A." or "Smith, Jones", take before first comma
    if "," in first_chunk:
        first_chunk = first_chunk.split(",", 1)[0].strip()
    # Remove bracketed abbreviation like "World Health Organization [WHO]" -> keep full name
    first_chunk = re.sub(r"\s*+\[[^\]]{1,20}\]\s*+", " ", first_chunk).strip()
    folded = fold_sort_text(first_chunk)
    return _strip_particles_for_sort(folded)


def _org_acronym(author_slot: str) -> str:
    """Compute an uppercase-initial acronym for an organisation author (e.g. 'World Health Organization' -> 'who')."""
    if "," in author_slot:
        return ""
    words = [w for w in author_slot.split() if w and w[0].isupper()]
    if len(words) < 2:
        return ""
    return "".join(w[0].lower() for w in words if w.casefold() not in {"of", "the", "and", "for"})


def _count_listed_authors_in_text(author_text: str) -> int:
    """Count distinct authors explicitly named in an in-text citation fragment."""
    cleaned = author_text.strip(" ,.;:")
    if not cleaned or _ET_AL_RE.search(cleaned):
        return 1
    # Replace ' and ' or ' & ' with a comma separator after stripping optional Oxford comma
    normalized = re.sub(r",?\s++(?:&|and)\s++", ", ", cleaned)
    parts = [p.strip() for p in normalized.split(",") if p.strip()]
    # Ignore initials-only fragments like "J." in "Smith, J."
    real_authors = [p for p in parts if not re.fullmatch(r"(?:[A-Z]\.?\s*+){1,3}", p)]
    return max(1, len(real_authors))


def _is_plausible_author_phrase(author_text: str) -> bool:
    """Guard against ordinary prose parentheticals triggering citation extraction."""
    cleaned = author_text.strip(" ,.;:")
    if not cleaned or len(cleaned) > 100:
        return False
    low_padded = f" {cleaned.casefold()} "
    if any(marker in low_padded for marker in _PROSE_CLAUSE_MARKERS):
        return False
    words = _WORD_TOKEN_RE.findall(cleaned)
    if not words or len(words) > 12:
        return False
    first_low = words[0].casefold()
    if first_low in _NON_AUTHOR_FIRST_WORDS:
        return False
    # Must contain at least one capitalized word (surname or organisation)
    if not any(w[0].isupper() for w in words):
        return False
    # Reject digits inside the author phrase (e.g. "Figure 1", "Section 3", "Phase 2")
    if any(ch.isdigit() for ch in cleaned):
        return False
    return True


def _extract_citations_from_paragraph(text: str, location: str) -> list[_ExtractedCitation]:
    found: list[_ExtractedCitation] = []
    for match in _PAREN_WINDOW_RE.finditer(text):
        inner = match.group(1).strip()
        if not inner:
            continue

        # Check whether this parenthesis is the (year) tail of a narrative citation
        narr_m = _NARRATIVE_YEAR_START_RE.match(inner)
        if narr_m is not None and _SECONDARY_IN_RE.search(inner) is None:
            # Inspect short preceding window for narrative author
            prefix_start = max(0, match.start() - 80)
            preceding = text[prefix_start : match.start()]
            # Cut at last sentence boundary or open paren
            cut_idx = max(
                preceding.rfind("."),
                preceding.rfind("?"),
                preceding.rfind("!"),
                preceding.rfind(";"),
                preceding.rfind(":"),
                preceding.rfind("\n"),
                preceding.rfind("("),
            )
            # Keep "et al." period attached if preceding ends with "et al. "
            tail_segment = preceding[cut_idx + 1 :].strip() if cut_idx >= 0 else preceding.strip()
            if preceding.rstrip().endswith("et al."):
                # Re-slice before the period of "et al."
                et_pos = preceding.rfind("et al.")
                before_et = preceding[:et_pos]
                prev_cut = max(
                    before_et.rfind("."),
                    before_et.rfind("?"),
                    before_et.rfind("!"),
                    before_et.rfind(";"),
                    before_et.rfind("\n"),
                    before_et.rfind("("),
                )
                tail_segment = (
                    preceding[prev_cut + 1 :].strip() if prev_cut >= 0 else preceding.strip()
                )

            author_cand = _extract_trailing_narrative_author(tail_segment)
            if author_cand and _is_plausible_author_phrase(author_cand):
                year_raw = narr_m.group(1)
                year_norm, _st, _yi = _normalize_year_token(year_raw)
                loc_m = _PAGE_PINPOINT_RE.search(inner)
                found.append(
                    _ExtractedCitation(
                        raw=f"{author_cand} ({inner})",
                        form="narrative",
                        author_text=author_cand,
                        lead_key=_lead_author_key(author_cand),
                        year_norm=year_norm,
                        year_raw=year_raw,
                        locator_raw=loc_m.group(1) if loc_m else "",
                        location=location,
                    )
                )
                continue

        # Otherwise inspect as parenthetical citation cluster (semicolon-separated items)
        for seg in inner.split(";"):
            item_raw = seg.strip()
            if not item_raw:
                continue
            item_clean = _CITATION_PREFIX_RE.sub("", item_raw).strip()
            sec_m = _SECONDARY_IN_RE.search(item_clean)
            is_secondary = False
            sec_conn = ""
            working = item_clean
            if sec_m is not None:
                is_secondary = True
                sec_conn = " ".join(sec_m.group(0).split()).casefold()
                working = item_clean[sec_m.end() :].strip(" ,")

            yr_m = _YEAR_TOKEN_RE.search(working)
            if yr_m is None:
                continue
            year_raw = yr_m.group(1) or yr_m.group(2) or ""
            before_yr = working[: yr_m.start()].strip(" ,")
            if not before_yr or not _is_plausible_author_phrase(before_yr):
                continue
            year_norm, _st, _yi = _normalize_year_token(year_raw)
            after_yr = working[yr_m.end() :]
            loc_m = _PAGE_PINPOINT_RE.search(after_yr)
            found.append(
                _ExtractedCitation(
                    raw=f"({item_raw})",
                    form="parenthetical",
                    author_text=before_yr,
                    lead_key=_lead_author_key(before_yr),
                    year_norm=year_norm,
                    year_raw=year_raw,
                    locator_raw=loc_m.group(1) if loc_m else "",
                    location=location,
                    is_secondary=is_secondary,
                    secondary_connector=sec_conn,
                )
            )
    return found


def _extract_trailing_narrative_author(segment: str) -> str:
    """Pull the trailing author/org phrase immediately before ``(Year)``."""
    trimmed = segment.strip()
    if not trimmed:
        return ""
    tokens = trimmed.split()
    if not tokens:
        return ""
    # Reject immediately if preceded by a digit token ("Section 3 (2022)") or single letter after label ("Appendix A (2023)")
    if tokens[-1].isdigit():
        return ""
    if (
        len(tokens) >= 2
        and len(tokens[-1]) == 1
        and tokens[-2].casefold() in _NON_AUTHOR_FIRST_WORDS
    ):
        return ""

    # Walk backwards collecting author tokens: capitalized names, particles, &, and, et al., commas
    collected: list[str] = []
    idx = len(tokens) - 1
    while idx >= 0 and len(collected) < 8:
        tok = tokens[idx]
        bare = tok.strip(",;:")
        low = bare.casefold()
        if low in {"al.", "al"} and idx > 0 and tokens[idx - 1].casefold() == "et":
            collected.append(tok)
            collected.append(tokens[idx - 1])
            idx -= 2
            continue
        if low in {"&", "and"} and collected:
            collected.append(tok)
            idx -= 1
            continue
        if low in AUTHOR_PARTICLES and collected:
            collected.append(tok)
            idx -= 1
            continue
        if bare and bare[0].isupper() and low not in _NON_AUTHOR_FIRST_WORDS:
            collected.append(tok)
            idx -= 1
            continue
        break

    if not collected:
        return ""
    collected.reverse()
    # Strip any dangling leading connector ("and Smith" -> "Smith")
    while collected and collected[0].strip(",;:").casefold() in {"&", "and"}:
        collected.pop(0)
    return " ".join(collected).strip(" ,;:")


def _parse_reference_line(
    para: DocxParagraph,
    *,
    index: int,
    style_id: str,
) -> _ParsedReference:
    raw = " ".join(para.text.strip().split())
    location = f"References entry #{index + 1}"
    m = _REF_DATE_PAREN_RE.search(raw)
    if m is not None:
        author_slot = raw[: m.start()].strip(" .")
        year_raw = m.group(1)
        year_norm, date_status, year_int = _normalize_year_token(year_raw)
    else:
        author_slot = raw.split(".", 1)[0].strip()
        year_raw = ""
        year_norm = ""
        date_status = "no_date"
        year_int = None

    lead_key = _lead_author_key(author_slot)
    org_abbr = _org_acronym(author_slot)
    sort_author = fold_sort_text(author_slot)
    if style_id == "harvard_ctr":
        sort_author = _strip_particles_for_sort(sort_author)
    else:
        # APA strips leading articles for title-first entries
        for art in ("the ", "a ", "an "):
            if sort_author.startswith(art):
                sort_author = sort_author[len(art) :]
                break
    has_italics = any(r.italic and r.text.strip() for r in para.runs)
    return _ParsedReference(
        index=index,
        raw=raw,
        author_slot=author_slot,
        lead_key=lead_key,
        org_acronym=org_abbr,
        year_raw=year_raw,
        year_norm=year_norm,
        date_status=date_status,
        date_year_int=year_int,
        sort_author_key=sort_author,
        has_italics=has_italics,
        location=location,
    )


def _reference_sort_tuple(ref: _ParsedReference, *, style_id: str) -> tuple[Any, ...]:
    if style_id == "apa7":
        # APA 7th: n.d. (0) < dated year (1, yr) < in press (2)
        if ref.date_status == "no_date":
            date_key = (0, 0, ref.year_norm)
        elif ref.date_status == "in_press":
            date_key = (2, 0, ref.year_norm)
        else:
            date_key = (1, ref.date_year_int or 0, ref.year_norm)
    else:
        # Harvard CTR: dated year (0, yr) < undated (1)
        if ref.date_status == "dated" and ref.date_year_int is not None:
            date_key = (0, ref.date_year_int, ref.year_norm)
        else:
            date_key = (1, 0, ref.year_norm)
    return (ref.sort_author_key, date_key, fold_sort_text(ref.raw))


def _check_in_text_citation(
    cit: _ExtractedCitation,
    *,
    style_id: str,
    issues: list[CheckIssue],
) -> None:
    if _DOUBLE_PUNCT_RE.search(cit.raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in citation {cit.raw}.",
                location=cit.location,
                suggestion="Remove the duplicated punctuation mark.",
            )
        )

    listed_count = _count_listed_authors_in_text(cit.author_text)
    has_amp = _AUTHOR_AMP_RE.search(cit.author_text) is not None
    has_and = _AUTHOR_AND_RE.search(cit.author_text) is not None

    if style_id == "harvard_ctr":
        if has_amp:
            issues.append(
                CheckIssue(
                    code="intext-ampersand-in-harvard",
                    severity="error",
                    message=f"Citation {cit.raw} uses '&' instead of 'and'.",
                    location=cit.location,
                    suggestion="Use 'and' between authors in Harvard (Cite Them Right, UK).",
                )
            )
        if listed_count >= 4:
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-harvard",
                    severity="error",
                    message=f"Citation {cit.raw} lists {listed_count} authors in text.",
                    location=cit.location,
                    suggestion="Harvard (Cite Them Right, UK) shortens 4 or more authors to 'FirstAuthor et al.'.",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "as cited in":
            issues.append(
                CheckIssue(
                    code="intext-secondary-connector-harvard",
                    severity="error",
                    message=f"Citation {cit.raw} uses 'as cited in'.",
                    location=cit.location,
                    suggestion="Use 'cited in' (without 'as') in Harvard (Cite Them Right, UK).",
                )
            )
        if cit.year_raw.strip().casefold().startswith("n.d"):
            issues.append(
                CheckIssue(
                    code="intext-nodate-format-harvard",
                    severity="error",
                    message=f"Citation {cit.raw} uses 'n.d.' instead of 'no date'.",
                    location=cit.location,
                    suggestion="Use 'no date' in Harvard (Cite Them Right, UK).",
                )
            )
    elif style_id == "apa7":
        if cit.form == "parenthetical" and has_and:
            issues.append(
                CheckIssue(
                    code="intext-and-in-apa-parenthetical",
                    severity="error",
                    message=f"Parenthetical citation {cit.raw} uses 'and' instead of '&'.",
                    location=cit.location,
                    suggestion="Use '&' inside APA 7th parenthetical citations.",
                )
            )
        if cit.form == "narrative" and has_amp:
            issues.append(
                CheckIssue(
                    code="intext-ampersand-in-apa-narrative",
                    severity="error",
                    message=f"Narrative citation {cit.raw} uses '&' instead of 'and'.",
                    location=cit.location,
                    suggestion="Spell out 'and' in APA 7th narrative citations.",
                )
            )
        if listed_count >= 3:
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-apa",
                    severity="error",
                    message=f"Citation {cit.raw} lists {listed_count} authors in text.",
                    location=cit.location,
                    suggestion="APA 7th uses 'FirstAuthor et al.' from 3 or more authors on the first citation.",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "cited in":
            issues.append(
                CheckIssue(
                    code="intext-secondary-connector-apa",
                    severity="error",
                    message=f"Citation {cit.raw} uses 'cited in' instead of 'as cited in'.",
                    location=cit.location,
                    suggestion="Use 'as cited in' for secondary sources in APA 7th Edition.",
                )
            )
        if cit.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="intext-nodate-format-apa",
                    severity="error",
                    message=f"Citation {cit.raw} uses 'no date' instead of 'n.d.'.",
                    location=cit.location,
                    suggestion="Use 'n.d.' in APA 7th Edition.",
                )
            )


def _check_reference_formatting(
    ref: _ParsedReference,
    *,
    style_id: str,
    from_docx: bool,
    issues: list[CheckIssue],
) -> None:
    if _DOUBLE_PUNCT_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in {ref.location}.",
                location=ref.location,
                suggestion="Clean up duplicated punctuation.",
            )
        )

    if from_docx and not ref.has_italics:
        issues.append(
            CheckIssue(
                code="ref-missing-italics",
                severity="error",
                message=f"{ref.location} has no italicised journal, book, or standalone work title.",
                location=ref.location,
                suggestion="Italicise the journal title (and volume in APA 7th) or standalone book/report title in Word.",
            )
        )

    if style_id == "apa7":
        if _AVAILABLE_AT_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-available-at-in-apa",
                    severity="error",
                    message=f"{ref.location} includes 'Available at:' (Harvard style).",
                    location=ref.location,
                    suggestion="Remove 'Available at:' and provide the direct https://doi.org/... or URL.",
                )
            )
        if _ACCESSED_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-accessed-in-apa",
                    severity="error",
                    message=f"{ref.location} includes '(Accessed: ...)' (forbidden on static pages in APA 7th).",
                    location=ref.location,
                    suggestion="Remove '(Accessed: ...)'; APA 7th only uses 'Retrieved Month Day, Year, from ...' for dynamic pages.",
                )
            )
        if _BARE_DOI_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-bare-doi-in-apa",
                    severity="error",
                    message=f"{ref.location} uses a bare 'doi:' label instead of an https://doi.org/ link.",
                    location=ref.location,
                    suggestion="Format DOIs as full 'https://doi.org/...' URLs in APA 7th.",
                )
            )
        if _URL_TRAILING_PERIOD_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-url-trailing-period-apa",
                    severity="error",
                    message=f"{ref.location} ends a DOI or URL with a trailing period.",
                    location=ref.location,
                    suggestion="Remove the trailing period after a DOI or URL in APA 7th Edition.",
                )
            )
        if ref.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="ref-nodate-format-apa",
                    severity="error",
                    message=f"{ref.location} uses '(no date)' instead of '(n.d.)'.",
                    location=ref.location,
                    suggestion="Use '(n.d.).' in APA 7th Edition.",
                )
            )
        if _AUTHOR_AND_RE.search(ref.author_slot) and "," in ref.author_slot:
            issues.append(
                CheckIssue(
                    code="ref-and-in-apa",
                    severity="error",
                    message=f"{ref.location} joins authors with 'and' instead of '&'.",
                    location=ref.location,
                    suggestion="Use '&' before the final author in APA 7th references.",
                )
            )
        # Check publisher city in publisher segment (after the title sentence, excluding URLs/Available at)
        date_m = _REF_DATE_PAREN_RE.search(ref.raw)
        if date_m is not None:
            after_date = ref.raw[date_m.end() :].lstrip(". ")
            # Skip title (first sentence up to period) and strip URLs
            if "." in after_date:
                post_title = after_date.split(".", 1)[1]
                post_title_no_url = re.sub(r"https?://\S+", "", post_title)
                post_title_no_url = _AVAILABLE_AT_RE.sub("", post_title_no_url)
                post_title_no_url = _ACCESSED_RE.sub("", post_title_no_url)
                city_m = _PUBLISHER_CITY_RE.search(post_title_no_url)
                if city_m is not None and city_m.group(1).strip().casefold() not in {
                    "available at",
                    "accessed",
                    "doi",
                    "in",
                }:
                    issues.append(
                        CheckIssue(
                            code="ref-publisher-city-in-apa",
                            severity="error",
                            message=f"{ref.location} includes a publisher city ('{city_m.group(1).strip()}:').",
                            location=ref.location,
                            suggestion="Omit publisher location/city in APA 7th Edition.",
                        )
                    )
    elif style_id == "harvard_ctr":
        if ref.year_raw.strip().casefold().startswith("n.d"):
            issues.append(
                CheckIssue(
                    code="ref-nodate-format-harvard",
                    severity="error",
                    message=f"{ref.location} uses '(n.d.)' instead of '(no date)'.",
                    location=ref.location,
                    suggestion="Use '(no date)' in Harvard (Cite Them Right, UK).",
                )
            )
        if _AUTHOR_AMP_RE.search(ref.author_slot):
            issues.append(
                CheckIssue(
                    code="ref-ampersand-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses '&' between authors.",
                    location=ref.location,
                    suggestion="Use 'and' instead of '&' in Harvard (Cite Them Right, UK).",
                )
            )
        if _RETRIEVED_FROM_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-retrieved-from-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses APA-style 'Retrieved ... from'.",
                    location=ref.location,
                    suggestion="Use 'Available at: URL (Accessed: Day Month Year).' in Harvard (Cite Them Right, UK).",
                )
            )
        if ref.raw and ref.raw[-1] not in ".?!":
            issues.append(
                CheckIssue(
                    code="ref-missing-terminal-period-harvard",
                    severity="warning",
                    message=f"{ref.location} is missing a closing full stop.",
                    location=ref.location,
                    suggestion="End each Harvard (Cite Them Right, UK) reference entry with a full stop.",
                )
            )


def _reference_matches_citation(ref: _ParsedReference, cit: _ExtractedCitation) -> bool:
    if not cit.lead_key:
        return False
    author_match = ref.lead_key == cit.lead_key or (
        bool(ref.org_acronym) and ref.org_acronym == cit.lead_key
    )
    if not author_match:
        return False
    if not ref.year_norm or not cit.year_norm:
        return True
    if ref.year_norm == cit.year_norm:
        return True
    # Allow bare 4-digit year match if one has a suffix or not? Strict on suffix when both have suffix,
    # otherwise match exact year_norm so 2020a != 2020b.
    return False


def _split_plain_text_draft(text: str) -> tuple[list[DocxParagraph], list[DocxParagraph], str, int]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body: list[DocxParagraph] = []
    refs: list[DocxParagraph] = []
    ref_heading = ""
    appendix_skipped = 0
    state = "body"
    for idx, line in enumerate(lines):
        para = DocxParagraph(index=idx, text=line, runs=(TextRun(line),))
        if state == "body":
            if is_reference_heading_line(line):
                ref_heading = line
                state = "references"
            else:
                body.append(para)
        elif state == "references":
            if is_appendix_stop_line(line):
                state = "post_references"
                appendix_skipped += 1
            else:
                refs.append(para)
        else:
            appendix_skipped += 1
    return body, refs, ref_heading, appendix_skipped


# ---------------------------------------------------------------------------
# Standalone check()
# ---------------------------------------------------------------------------


def check(
    target: Path | str | TextDraftInput,
    *,
    style_id: str = "harvard_ctr",
    sources: Sequence[SourceCard | Mapping[str, Any]] = (),
    source_verifier: SourceVerifier | None = None,
) -> CheckReport:
    """Audit a ``.docx`` file (``Path``) or plain-text draft (``str`` / ``TextDraftInput``).

    Only ``pathlib.Path`` targets are read from disk; plain ``str`` targets are
    always treated as inline text and never opened as filesystem paths.
    """
    plugin = get_style(style_id)
    meta = plugin.metadata
    canon_style = meta.style_id

    from_docx = False
    snapshot: DocxDocumentSnapshot | None = None
    body_paras: list[DocxParagraph] = []
    table_paras: list[DocxParagraph] = []
    ref_paras: list[DocxParagraph] = []
    coverage_notes: list[str] = []

    if isinstance(target, Path):
        from_docx = True
        try:
            snapshot = read_docx(target)
        except DocxRefusalError as exc:
            return CheckReport(
                style_id=canon_style,
                verdict="refused",
                issues=(
                    CheckIssue(
                        code=exc.code,
                        severity="error",
                        message=exc.reason,
                        suggestion=exc.next_step,
                    ),
                ),
                coverage=CheckCoverage(
                    pdf_page_checks_run=False,
                    notes=(exc.reason,),
                ),
                summary=f"Refused: {exc.reason} {exc.next_step}",
            )
        body_paras = list(snapshot.body_paragraphs)
        table_paras = list(snapshot.table_paragraphs)
        ref_paras = list(snapshot.reference_paragraphs)
        coverage_notes = [n for n in snapshot.coverage.notes if "PDF page/quote" not in n]
    elif isinstance(target, TextDraftInput):
        if target.references.strip():
            body_paras = [
                DocxParagraph(index=i, text=line.strip(), runs=(TextRun(line.strip()),))
                for i, line in enumerate(target.body.splitlines())
                if line.strip()
            ]
            ref_lines = [line.strip() for line in target.references.splitlines() if line.strip()]
            for i, line in enumerate(ref_lines):
                if is_reference_heading_line(line) and i == 0:
                    continue
                if is_appendix_stop_line(line):
                    coverage_notes.append(f"Stopped References scan at '{line}'.")
                    break
                ref_paras.append(DocxParagraph(index=i, text=line, runs=(TextRun(line),)))
        else:
            body_paras, ref_paras, _heading, app_skipped = _split_plain_text_draft(target.body)
            if app_skipped:
                coverage_notes.append(
                    f"Stopped References scan at appendix boundary ({app_skipped} paragraph(s) skipped)."
                )
    elif isinstance(target, str):
        body_paras, ref_paras, _heading, app_skipped = _split_plain_text_draft(target)
        if app_skipped:
            coverage_notes.append(
                f"Stopped References scan at appendix boundary ({app_skipped} paragraph(s) skipped)."
            )
    else:
        raise TypeError(f"Unsupported check() target type: {type(target).__name__}")

    issues: list[CheckIssue] = []

    # 1. Package-level Word container & field diagnostics
    has_unread_containers = False
    if snapshot is not None:
        if snapshot.has_tracked_changes:
            issues.append(
                CheckIssue(
                    code="tracked-changes-present",
                    severity="warning",
                    message="Document contains unresolved Track Changes (checked accepted text only).",
                    suggestion="Accept or reject all Track Changes in Word before submitting.",
                )
            )
        if snapshot.has_comments:
            issues.append(
                CheckIssue(
                    code="comments-present",
                    severity="warning",
                    message=f"Document contains {snapshot.comment_count} unresolved Word comment(s).",
                    suggestion="Resolve and delete margin comments before submitting.",
                )
            )
        if snapshot.third_party_citation_fields:
            managers = ", ".join(snapshot.third_party_citation_fields)
            issues.append(
                CheckIssue(
                    code="third-party-citation-fields",
                    severity="info",
                    message=f"Citation manager fields detected ({managers}); checked visible text only.",
                    suggestion=f"Update or verify citations inside {managers} if you change styles.",
                )
            )
        for mismatch in snapshot.field_visible_mismatches:
            issues.append(
                CheckIssue(
                    code="citation-field-mismatch",
                    severity="error",
                    message=(
                        f"Broken or mismatched citation field at {mismatch.location}: "
                        f"visible text '{mismatch.visible_text or '(empty)'}'."
                    ),
                    location=mismatch.location,
                    suggestion="Refresh or re-insert this citation field in Word.",
                )
            )
        has_unread_containers = (
            snapshot.has_footnotes or snapshot.has_endnotes or snapshot.has_text_boxes
        )
        if has_unread_containers:
            parts: list[str] = []
            if snapshot.has_footnotes:
                parts.append(f"{snapshot.footnote_count} footnote(s)")
            if snapshot.has_endnotes:
                parts.append(f"{snapshot.endnote_count} endnote(s)")
            if snapshot.has_text_boxes:
                parts.append(f"{snapshot.text_box_count} text box(es)")
            issues.append(
                CheckIssue(
                    code="unread-containers",
                    severity="info",
                    message=f"Unread containers detected ({', '.join(parts)}) — not scanned for in-text citations.",
                    suggestion="Check citations inside footnotes, endnotes, or text boxes manually.",
                )
            )

    # 2. Extract and check in-text citations across body + tables
    citations: list[_ExtractedCitation] = []
    for p in body_paras:
        if p.is_heading:
            continue
        loc = f"Body paragraph {p.index + 1}"
        citations.extend(_extract_citations_from_paragraph(p.text, loc))
    for p in table_paras:
        loc = f"Table cell {p.index + 1}"
        citations.extend(_extract_citations_from_paragraph(p.text, loc))

    for cit in citations:
        _check_in_text_citation(cit, style_id=canon_style, issues=issues)

    # 3. Parse and check References list
    parsed_refs = [
        _parse_reference_line(p, index=idx, style_id=canon_style) for idx, p in enumerate(ref_paras)
    ]

    for ref in parsed_refs:
        _check_reference_formatting(
            ref,
            style_id=canon_style,
            from_docx=from_docx,
            issues=issues,
        )

    # Alphabetical order check
    prev_ref: _ParsedReference | None = None
    prev_key: tuple[Any, ...] | None = None
    for ref in parsed_refs:
        cur_key = _reference_sort_tuple(ref, style_id=canon_style)
        if prev_key is not None and prev_ref is not None and cur_key < prev_key:
            issues.append(
                CheckIssue(
                    code="ref-alphabetical-order",
                    severity="error",
                    message=(
                        f"{ref.location} ('{ref.author_slot[:40]}') is out of alphabetical order "
                        f"after '{prev_ref.author_slot[:40]}'."
                    ),
                    location=ref.location,
                    suggestion=f"Sort the References list alphabetically per {meta.display_name} rules.",
                )
            )
        prev_ref = ref
        prev_key = cur_key

    # Duplicate and ambiguous-year reference checks
    seen_exact: dict[str, int] = {}
    seen_author_year: dict[tuple[str, str], int] = {}
    for ref in parsed_refs:
        norm_full = fold_sort_text(ref.raw)
        if norm_full in seen_exact:
            issues.append(
                CheckIssue(
                    code="ref-duplicate",
                    severity="error",
                    message=f"{ref.location} duplicates References entry #{seen_exact[norm_full]}.",
                    location=ref.location,
                    suggestion="Remove the duplicate entry from the References list.",
                )
            )
        else:
            seen_exact[norm_full] = ref.index + 1
            if ref.author_slot and ref.year_norm:
                ay_key = (fold_sort_text(ref.author_slot), ref.year_norm)
                if ay_key in seen_author_year:
                    issues.append(
                        CheckIssue(
                            code="ref-ambiguous-year",
                            severity="error",
                            message=(
                                f"{ref.location} shares the same author and year ('{ref.year_raw}') "
                                f"with References entry #{seen_author_year[ay_key]} without 'a'/'b' disambiguation."
                            ),
                            location=ref.location,
                            suggestion="Add year disambiguation letters (e.g., 2020a, 2020b) in both text and References.",
                        )
                    )
                else:
                    seen_author_year[ay_key] = ref.index + 1

    # 4. Completeness cross-checks (body/tables <-> References)
    matched_ref_indices: set[int] = set()
    reported_orphans: set[tuple[str, str]] = set()
    for cit in citations:
        matched_any = False
        for ref in parsed_refs:
            if _reference_matches_citation(ref, cit):
                matched_ref_indices.add(ref.index)
                matched_any = True
        if not matched_any and cit.lead_key:
            key = (cit.lead_key, cit.year_norm)
            if key not in reported_orphans:
                reported_orphans.add(key)
                issues.append(
                    CheckIssue(
                        code="orphan-citation",
                        severity="error",
                        message=f"In-text citation {cit.raw} has no matching entry in References.",
                        location=cit.location,
                        suggestion="Add the missing source to the References list or correct the author/year spelling.",
                    )
                )

    for ref in parsed_refs:
        if ref.index not in matched_ref_indices and ref.lead_key:
            if has_unread_containers:
                issues.append(
                    CheckIssue(
                        code="uncited-reference",
                        severity="info",
                        message=(
                            f"{ref.location} ('{ref.author_slot[:40]}') was not found in scanned body text; "
                            "document also contains unread footnotes, endnotes, or text boxes where it may be cited."
                        ),
                        location=ref.location,
                        suggestion="Confirm whether this work is cited inside footnotes, endnotes, or text boxes.",
                    )
                )
            else:
                issues.append(
                    CheckIssue(
                        code="uncited-reference",
                        severity="error",
                        message=f"{ref.location} ('{ref.author_slot[:40]}') is listed in References but never cited in the text.",
                        location=ref.location,
                        suggestion="Either cite this work in the body or remove it from the References list.",
                    )
                )

    # 5. Optional SourceVerifier callback (PDF page / quote checks without importing pypdfium2)
    pdf_checks_run = False
    if source_verifier is not None:
        pdf_checks_run = True
        normalized_cards = [_card_from_input(src, i)[0] for i, src in enumerate(sources)]
        for card in normalized_cards:
            card_lead = (
                _lead_author_key(card.authors[0].family or card.authors[0].literal)
                if card.authors
                else ""
            )
            card_year = (
                str(card.published_date.year)
                if card.published_date and card.published_date.year is not None
                else ""
            )
            matched_cits = [
                c
                for c in citations
                if card_lead
                and c.lead_key == card_lead
                and (not card_year or c.year_norm.startswith(card_year))
            ]
            if matched_cits:
                for mc in matched_cits:
                    loc_obj: Locator | None = (
                        parse_locator(mc.locator_raw) if mc.locator_raw else None
                    )
                    issues.extend(source_verifier.verify_citation(card, locator=loc_obj, quote=""))
            else:
                issues.extend(source_verifier.verify_citation(card, locator=None, quote=""))
        coverage_notes.append("PDF page/quote checks run via supplied verifier.")
    else:
        coverage_notes.append("PDF page/quote checks not verified (no PDFs attached).")

    coverage = CheckCoverage(
        body_paragraphs_scanned=len(body_paras),
        tables_scanned=snapshot.coverage.tables_scanned if snapshot is not None else 0,
        references_scanned=len(ref_paras),
        footnotes_scanned=0,
        text_boxes_skipped=snapshot.text_box_count if snapshot is not None else 0,
        citation_manager_fields_detected=(
            snapshot.coverage.citation_manager_fields_detected if snapshot is not None else 0
        ),
        pdf_page_checks_run=pdf_checks_run,
        notes=tuple(coverage_notes),
    )

    actionable = [i for i in issues if i.severity in {"error", "warning"}]
    verdict: Verdict
    if not actionable:
        verdict = "ready"
        pdf_tail = (
            "PDF page checks verified."
            if pdf_checks_run
            else "PDF page checks not verified (no PDFs attached)."
        )
        summary = (
            f"Ready to submit ({meta.display_name} — {len(citations)} citation(s) and "
            f"{len(parsed_refs)} reference(s) checked; {pdf_tail})"
        )
    else:
        verdict = "needs_input"
        summary = f"Needs your input on {len(actionable)} item(s) ({meta.display_name})."

    return CheckReport(
        style_id=canon_style,
        verdict=verdict,
        issues=tuple(issues),
        coverage=coverage,
        summary=summary,
    )
