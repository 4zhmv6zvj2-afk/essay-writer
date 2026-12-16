"""Single-owner adapter bridging Essay Writer records and markers to ``camp_cite``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Final

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    StylePlugin,
    get_style,
    parse_locator,
    resolve_style_alias,
)
from camp_cite.styles.harvard_ctr.source_adapter import mapping_to_source_card
from essay_writer.citations.writer_markers import MarkerSpan
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    EvidenceRecord,
    ReferencingStyle,
    normalize_referencing_style,
)

SUPPORTED_ESSAY_STYLE_NAMES: Final[dict[ReferencingStyle, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right, UK)",
    "apa7": "APA 7th Edition",
}

_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YMD_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ISO_YM_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(\d{2})$"
)
_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(\d{1,4})$", re.IGNORECASE
)
_CIRCA_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^ca\.\s*+(\d{1,4})\b", re.IGNORECASE)
_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\b")

_SOURCE_TYPE_MAP: Final[dict[str, SourceType]] = {
    "journal_article": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "article": SourceType.JOURNAL_ARTICLE,
    "book": SourceType.BOOK,
    "monograph": SourceType.BOOK,
    "edited-book": SourceType.BOOK,
    "reference-book": SourceType.BOOK,
    "book_chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "book-section": SourceType.BOOK_CHAPTER,
    "report": SourceType.REPORT,
    "report-component": SourceType.REPORT,
    "working-paper": SourceType.REPORT,
    "thesis": SourceType.THESIS,
    "dissertation": SourceType.THESIS,
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "post-weblog": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "news_article": SourceType.NEWS_ARTICLE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "article-magazine": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    "preprint": SourceType.PREPRINT,
    "posted-content": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
    "other": SourceType.OTHER,
    "conference_paper": SourceType.CONFERENCE_PAPER,
    "proceedings-article": SourceType.CONFERENCE_PAPER,
    "paper-conference": SourceType.CONFERENCE_PAPER,
    "dataset": SourceType.DATASET,
    "software": SourceType.SOFTWARE,
    "legislation": SourceType.LEGISLATION,
    "case_law": SourceType.CASE_LAW,
    "standard": SourceType.STANDARD,
    "audiovisual": SourceType.AUDIOVISUAL,
}


def _clean_str(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def _is_truthy_flag(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().casefold() == "true"
    return False


def _resolve_source_type(raw_type: str) -> SourceType:
    key = raw_type.strip().casefold().replace(" ", "_")
    if key in _SOURCE_TYPE_MAP:
        return _SOURCE_TYPE_MAP[key]
    dashed = key.replace("_", "-")
    if dashed in _SOURCE_TYPE_MAP:
        return _SOURCE_TYPE_MAP[dashed]
    return SourceType.OTHER


def _parse_partial_date(raw_year: str, raw_published_date: str) -> PartialDate | None:
    pub = raw_published_date.strip()
    yr = raw_year.strip()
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
        month = int(ymd.group(2))
        day = int(ymd.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return PartialDate(
                year=int(ymd.group(1)),
                month=month,
                day=day,
                status="published",
                raw=pub,
            )

    ym = _ISO_YM_RE.fullmatch(pub)
    if ym is not None:
        month = int(ym.group(2))
        if 1 <= month <= 12:
            return PartialDate(
                year=int(ym.group(1)),
                month=month,
                status="published",
                raw=pub,
            )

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

    circa_m = _CIRCA_YEAR_RE.match(yr or pub)
    if circa_m is not None:
        return PartialDate(
            year=int(circa_m.group(1)),
            circa=True,
            status="published",
            raw=pub or yr,
        )

    lowered = (yr or pub).casefold()
    if not lowered or lowered in {"no date", "n.d.", "n.d", "nd"}:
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


def _coerce_partial_date(raw_val: object) -> PartialDate | None:
    if isinstance(raw_val, PartialDate):
        return raw_val
    if isinstance(raw_val, Mapping):

        def _opt_int(k: str) -> int | None:
            v = raw_val.get(k)
            return v if isinstance(v, int) and not isinstance(v, bool) else None

        status_val = _clean_str(raw_val.get("status")) or "published"
        if status_val not in {"published", "in_press", "forthcoming", "advance_online", "no_date"}:
            status_val = "published"
        return PartialDate(
            year=_opt_int("year"),
            month=_opt_int("month"),
            day=_opt_int("day"),
            end_year=_opt_int("end_year"),
            end_month=_opt_int("end_month"),
            end_day=_opt_int("end_day"),
            season=_clean_str(raw_val.get("season")) or None,
            status=status_val,  # type: ignore[arg-type]
            circa=raw_val.get("circa") is True,
            raw=_clean_str(raw_val.get("raw")),
        )
    text = _clean_str(raw_val)
    return _parse_partial_date("", text) if text else None


def _apply_org_abbreviation(
    authors: tuple[Contributor, ...],
    org_abbreviation: str,
) -> tuple[Contributor, ...]:
    abbr = org_abbreviation.strip()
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


def normalize_essay_style(style_id: str | None = None) -> ReferencingStyle:
    """Resolve a style ID or alias to a canonical Essay Writer style (``harvard_ctr`` or ``apa7``)."""
    if style_id is None or not str(style_id).strip():
        return DEFAULT_REFERENCING_STYLE
    raw = str(style_id).strip()
    resolved = resolve_style_alias(raw)
    if resolved in SUPPORTED_ESSAY_STYLE_NAMES:
        return resolved  # type: ignore[return-value]
    return normalize_referencing_style(raw)


def style_display_name(style_id: str | None = None) -> str:
    """Return the exact handbook display name for a supported Essay Writer style."""
    canon = normalize_essay_style(style_id)
    return SUPPORTED_ESSAY_STYLE_NAMES[canon]


def get_essay_style(style_id: str | None = None) -> StylePlugin:
    """Return the registered ``camp_cite.StylePlugin`` for ``style_id``."""
    canon = normalize_essay_style(style_id)
    return get_style(canon)


def source_mapping_to_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert any Essay Writer source mapping dict into a rich ``camp_cite.SourceCard``.

    Fixes the ``source_type`` vs ``type`` and ``journal`` vs ``container`` mismatches
    and preserves all verified bibliographic fields without inventing missing values.
    """
    normalized = dict(source)
    raw_type = _clean_str(source.get("source_type")) or _clean_str(source.get("type"))
    if raw_type:
        normalized["type"] = raw_type
    if not _clean_str(normalized.get("container")):
        for alias in ("container_title", "journal"):
            val = _clean_str(source.get(alias))
            if val:
                normalized["container"] = val
                break
    if not _clean_str(normalized.get("place")) and _clean_str(source.get("publisher_place")):
        normalized["place"] = _clean_str(source.get("publisher_place"))
    if not _clean_str(normalized.get("number")) and _clean_str(source.get("report_number")):
        normalized["number"] = _clean_str(source.get("report_number"))

    base_card = mapping_to_source_card(normalized, source_id=source_id)

    resolved_type = _resolve_source_type(raw_type) if raw_type else base_card.source_type
    raw_year = _clean_str(source.get("year"))
    raw_pub_obj = source.get("published_date") or source.get("date")
    if isinstance(raw_pub_obj, (PartialDate, Mapping)):
        pub_date = _coerce_partial_date(raw_pub_obj)
    else:
        raw_pub_date = _clean_str(raw_pub_obj)
        pub_date = _parse_partial_date(raw_year, raw_pub_date)
    orig_date = _coerce_partial_date(source.get("original_date")) or base_card.original_date

    org_abbr = _clean_str(source.get("organisation_abbreviation"))
    authors = _apply_org_abbreviation(base_card.authors, org_abbr)

    is_dynamic = source.get("is_dynamic_web") is True
    retracted = _is_truthy_flag(source.get("retracted"))
    retraction_doi = _clean_str(source.get("retraction_doi")) or None

    return replace(
        base_card,
        source_type=resolved_type,
        raw_source_type=raw_type.casefold() if raw_type else base_card.raw_source_type,
        authors=authors,
        published_date=pub_date,
        original_date=orig_date,
        is_dynamic_web=is_dynamic,
        subtitle=_clean_str(source.get("subtitle")) or base_card.subtitle,
        original_title=_clean_str(source.get("original_title")) or base_card.original_title,
        short_title=_clean_str(source.get("short_title")) or base_card.short_title,
        collection_title=_clean_str(source.get("collection_title")) or base_card.collection_title,
        volume_title=_clean_str(source.get("volume_title")) or base_card.volume_title,
        supplement=_clean_str(source.get("supplement")) or base_card.supplement,
        container_title_short=_clean_str(source.get("container_title_short"))
        or base_card.container_title_short,
        institution=_clean_str(source.get("institution")) or base_card.institution,
        genre=_clean_str(source.get("genre")) or base_card.genre,
        report_number=_clean_str(source.get("report_number"))
        or _clean_str(source.get("number"))
        or base_card.report_number,
        version=_clean_str(source.get("version")) or base_card.version,
        archive=_clean_str(source.get("archive")) or base_card.archive,
        isbn=_clean_str(source.get("isbn")) or base_card.isbn,
        issn=_clean_str(source.get("issn")) or base_card.issn,
        pmid=_clean_str(source.get("pmid")) or base_card.pmid,
        arxiv_id=_clean_str(source.get("arxiv_id")) or base_card.arxiv_id,
        retracted=retracted,
        retraction_doi=retraction_doi,
    )


def evidence_record_to_source_card(record: EvidenceRecord) -> SourceCard:
    """Convert an ``EvidenceRecord`` cleanly into a universal ``camp_cite.SourceCard``."""
    mapping: dict[str, Any] = {
        "source_id": record.source_id,
        "title": record.title,
        "authors": list(record.authors),
        "year": record.year,
    }
    if record.editors:
        mapping["editors"] = list(record.editors)
    if record.translators:
        mapping["translators"] = list(record.translators)
    if record.published_date:
        mapping["published_date"] = record.published_date
    if record.journal:
        mapping["container"] = record.journal
    if record.container_title_short:
        mapping["container_title_short"] = record.container_title_short
    if record.subtitle:
        mapping["subtitle"] = record.subtitle
    if record.volume:
        mapping["volume"] = record.volume
    if record.issue:
        mapping["issue"] = record.issue
    if record.pages:
        mapping["pages"] = record.pages
    if record.article_number:
        mapping["article_number"] = record.article_number
    if record.edition:
        mapping["edition"] = record.edition
    if record.publisher:
        mapping["publisher"] = record.publisher
    if record.place:
        mapping["place"] = record.place
    if record.institution:
        mapping["institution"] = record.institution
    if record.genre:
        mapping["genre"] = record.genre
    if record.report_number:
        mapping["report_number"] = record.report_number
    if record.organisation_abbreviation:
        mapping["organisation_abbreviation"] = record.organisation_abbreviation
    if record.is_dynamic_web:
        mapping["is_dynamic_web"] = True
    if record.doi:
        mapping["doi"] = record.doi
    if record.url:
        mapping["url"] = record.url
    if record.accessed:
        mapping["accessed"] = record.accessed
    if record.source_type:
        mapping["source_type"] = record.source_type
    if record.isbn:
        mapping["isbn"] = record.isbn
    if record.issn:
        mapping["issn"] = record.issn
    if record.pmid:
        mapping["pmid"] = record.pmid
    if record.arxiv_id:
        mapping["arxiv_id"] = record.arxiv_id
    if record.version:
        mapping["version"] = record.version
    if record.archive:
        mapping["archive"] = record.archive
    if record.original_date:
        mapping["original_date"] = record.original_date
    if record.original_title:
        mapping["original_title"] = record.original_title
    if record.locator:
        mapping["locator"] = record.locator
    if record.retracted:
        mapping["retracted"] = True
    return source_mapping_to_card(mapping, source_id=record.source_id)


def marker_span_to_cluster(
    span: MarkerSpan,
    *,
    occurrence_id: str,
    position_index: int,
    id_map: Mapping[str, str] | None = None,
    suppress_author: bool = False,
) -> CitationCluster:
    """Convert an Essay Writer ``MarkerSpan`` into a ``camp_cite.CitationCluster``."""
    items: list[CitationItem] = []
    for item in span.items:
        sid = id_map.get(item.source_id, item.source_id) if id_map is not None else item.source_id
        locator = parse_locator(item.page) if item.page else None
        secondary = (
            SecondaryRef(author=item.primary_author, year=item.primary_year or "")
            if item.primary_author
            else None
        )
        items.append(
            CitationItem(
                source_id=sid,
                locator=locator,
                secondary_of=secondary,
            )
        )
    return CitationCluster(
        occurrence_id=occurrence_id,
        form=span.form,
        items=tuple(items),
        position_index=position_index,
        suppress_author=suppress_author,
    )
