"""Bidirectional adapters between SourceCard and Harvard CTR mapping dicts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.model import Contributor, PartialDate, SourceCard, SourceType
from camp_cite.names import (
    ET_AL_TAIL,
    is_organisation_name,
    split_given_suffix,
    split_natural_person_parts,
)
from camp_cite.styles.harvard_ctr._authors import clean_str, clean_text

_MONTH_NAMES = (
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
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

_CARD_TYPE_TO_CSL: dict[str, str] = {
    SourceType.JOURNAL_ARTICLE: "article-journal",
    SourceType.BOOK: "book",
    SourceType.BOOK_CHAPTER: "chapter",
    SourceType.REPORT: "report",
    SourceType.THESIS: "thesis",
    SourceType.WEBPAGE: "webpage",
    SourceType.NEWS_ARTICLE: "article-newspaper",
    SourceType.PREPRINT: "preprint",
    SourceType.OTHER: "",
}

_CSL_TO_CARD_TYPE: dict[str, SourceType] = {
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "book": SourceType.BOOK,
    "chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "report": SourceType.REPORT,
    "thesis": SourceType.THESIS,
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "post-weblog": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "article-magazine": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    "preprint": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
}


def _contributor_to_dict(contributor: Contributor) -> dict[str, Any]:
    if contributor.is_organisation:
        label = contributor.literal.strip() or contributor.family.strip()
        return {"organisation": label} if label else {}
    if contributor.is_mononym or contributor.static_ordering:
        label = (
            contributor.literal.strip()
            or f"{contributor.family} {contributor.given}".strip()
            or contributor.family.strip()
        )
        return {"family": label} if label else {}
    family = contributor.family.strip()
    if contributor.non_dropping_particle.strip():
        particle = contributor.non_dropping_particle.strip()
        if family and not family.startswith(particle + " "):
            family = f"{particle} {family}"
        elif not family:
            family = particle
    given = contributor.given.strip()
    if contributor.dropping_particle.strip() and given:
        given = f"{given} {contributor.dropping_particle.strip()}"
    if not family and not given and contributor.literal.strip():
        return {"family": contributor.literal.strip()}
    out: dict[str, Any] = {}
    if family:
        out["family"] = family
    if given:
        out["given"] = given
    if contributor.suffix.strip():
        out["suffix"] = contributor.suffix.strip()
    return out


def _partial_date_year_and_published(date: PartialDate | None) -> tuple[str, str]:
    if date is None:
        return ("", "")
    if date.status == "no_date":
        return ("", "")
    if date.status == "in_press":
        return ("in press", "")
    if date.status == "forthcoming":
        return ("forthcoming", "")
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


def source_card_to_mapping(card: SourceCard) -> dict[str, Any]:
    """Project a ``SourceCard`` into a Harvard CTR formatting mapping."""
    out: dict[str, Any] = {"source_id": card.source_id}
    legacy_author = card.extra.get("legacy_author")
    if legacy_author is not None:
        if legacy_author:
            out["author"] = legacy_author
    elif card.authors:
        author_dicts = [
            entry for contrib in card.authors if (entry := _contributor_to_dict(contrib))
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
            entry for contrib in card.editors if (entry := _contributor_to_dict(contrib))
        ]
        if editor_dicts:
            out["editors"] = editor_dicts

    legacy_translator = card.extra.get("legacy_translator")
    if legacy_translator is not None:
        if legacy_translator:
            out["translator"] = legacy_translator
    elif card.translators:
        translator_dicts = [
            entry for contrib in card.translators if (entry := _contributor_to_dict(contrib))
        ]
        if translator_dicts:
            out["translators"] = translator_dicts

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
    accessed = _partial_date_accessed(card.accessed_date)
    if accessed:
        out["accessed"] = accessed

    title = card.title.strip()
    if title and card.subtitle.strip():
        sep = " " if title[-1] in ":?!" else ": "
        title = f"{title}{sep}{card.subtitle.strip()}"
    if title:
        out["title"] = title
    if card.container_title.strip():
        out["container"] = card.container_title.strip()
    if card.volume.strip():
        out["volume"] = card.volume.strip()
    if card.issue.strip():
        out["issue"] = card.issue.strip()
    if card.pages.strip():
        out["pages"] = card.pages.strip()
    if card.article_number.strip():
        out["article_number"] = card.article_number.strip()
    if card.edition.strip():
        out["edition"] = card.edition.strip()
    if card.publisher.strip():
        out["publisher"] = card.publisher.strip()
    elif card.institution.strip():
        out["publisher"] = card.institution.strip()
    if card.publisher_place.strip():
        out["place"] = card.publisher_place.strip()
    if card.doi.strip():
        out["doi"] = card.doi.strip()
    if card.url.strip():
        out["url"] = card.url.strip()
    if card.genre.strip():
        out["genre"] = card.genre.strip()
    if card.report_number.strip():
        out["number"] = card.report_number.strip()
    legacy_locator = card.extra.get("legacy_locator")
    if legacy_locator:
        out["locator"] = legacy_locator

    raw_type = card.raw_source_type.strip()
    mapped_type = _CARD_TYPE_TO_CSL.get(str(card.source_type), "")
    if raw_type:
        out["type"] = raw_type
    elif mapped_type:
        out["type"] = mapped_type
    return out


def _parse_year_to_date(source: Mapping[str, Any]) -> PartialDate | None:
    raw_year = clean_text(source.get("year")) or ""
    raw_pub = clean_text(source.get("published_date")) or clean_text(source.get("date")) or ""
    iso = _ISO_DATE.fullmatch(raw_pub)
    if iso is not None:
        return PartialDate(
            year=int(iso.group(1)),
            month=int(iso.group(2)),
            day=int(iso.group(3)),
            status="published",
            raw=raw_pub,
        )
    lowered = raw_year.casefold()
    if not lowered or lowered in {"no date", "n.d.", "nd"}:
        return PartialDate(status="no_date", raw=raw_year)
    if lowered == "in press":
        return PartialDate(status="in_press", raw=raw_year)
    if lowered == "forthcoming":
        return PartialDate(status="forthcoming", raw=raw_year)
    m = re.match(r"^(\d{4})", raw_year)
    if m is not None:
        return PartialDate(year=int(m.group(1)), status="published", raw=raw_pub or raw_year)
    return PartialDate(status="published", raw=raw_year)


def _contributor_from_mapping(
    item: Mapping[str, Any], *, role: str
) -> tuple[Contributor | None, bool]:
    et_al = item.get("et_al") is True
    eff_role = clean_str(item.get("role")) or role
    org_abbr = (
        clean_str(item.get("organisation_abbreviation"))
        or clean_str(item.get("organization_abbreviation"))
        or None
    )
    parent_org = (
        clean_str(item.get("parent_organisation"))
        or clean_str(item.get("parent_organization"))
        or None
    )
    non_dropping = clean_str(item.get("non_dropping_particle"))
    dropping = clean_str(item.get("dropping_particle"))
    literal = clean_str(item.get("literal"))
    is_org_flag = item.get("is_organisation") is True or item.get("is_organization") is True
    is_mononym = item.get("is_mononym") is True
    static_ordering = item.get("static_ordering") is True

    org = item.get("organisation") or item.get("organization")
    if (isinstance(org, str) and org.strip()) or is_org_flag:
        label = (
            (org.strip() if isinstance(org, str) and org.strip() else "")
            or literal
            or clean_str(item.get("family"))
        )
        if not label:
            return None, et_al
        return (
            Contributor(
                family=label,
                literal=label,
                is_organisation=True,
                organisation_abbreviation=org_abbr,
                parent_organisation=parent_org,
                role=eff_role,
            ),
            et_al,
        )
    family = clean_str(item.get("family"))
    given = clean_str(item.get("given"))
    suffix = clean_str(item.get("suffix"))
    if given and not suffix:
        given, suffix = split_given_suffix(given)
    if not family and not given and not literal:
        return None, et_al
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


def _contributors_from_raw(
    raw_list: object,
    raw_str: object,
    *,
    is_org: bool,
    role: str,
) -> tuple[tuple[Contributor, ...], bool]:
    contributors: list[Contributor] = []
    has_et_al = False
    if isinstance(raw_list, (list, tuple)) and raw_list:
        for item in raw_list:
            if isinstance(item, Contributor):
                contributors.append(item)
            elif isinstance(item, Mapping):
                contrib, et = _contributor_from_mapping(item, role=role)
                has_et_al = has_et_al or et
                if contrib is not None:
                    contributors.append(contrib)
            elif isinstance(item, str) and item.strip():
                chunk = item.strip()
                if ET_AL_TAIL.search(chunk):
                    has_et_al = True
                    chunk = ET_AL_TAIL.sub("", chunk).strip()
                if chunk:
                    contributors.append(_contributor_from_string(chunk, is_org=False, role=role))
        return tuple(contributors), has_et_al

    text = clean_str(raw_str)
    if not text:
        return (), False
    if is_org or is_organisation_name(text):
        return (
            (Contributor(family=text, literal=text, is_organisation=True, role=role),),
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
        parts = [
            p.strip().rstrip(",").strip()
            for p in re.split(r"(?<!\s)\s+(?:and|&)\s+", text, flags=re.IGNORECASE)
            if p.strip()
        ]
    for part in parts:
        contributors.append(_contributor_from_string(part, is_org=False, role=role))
    return tuple(contributors), has_et_al


def _contributor_from_string(text: str, *, is_org: bool, role: str) -> Contributor:
    if is_org or is_organisation_name(text):
        return Contributor(family=text, literal=text, is_organisation=True, role=role)
    if "," in text:
        family, rest = (p.strip() for p in text.split(",", 1))
        given, suffix = split_given_suffix(rest)
        return Contributor(family=family, given=given, suffix=suffix, role=role)
    split = split_natural_person_parts(text)
    if split is not None:
        family, given, suffix = split
        return Contributor(family=family, given=given, suffix=suffix, role=role)
    return Contributor(family=text, literal=text, is_mononym=(len(text.split()) == 1), role=role)


def mapping_to_source_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert a legacy Harvard source mapping dict into a ``SourceCard``."""
    sid = source_id or ""
    if not sid:
        for key in ("source_id", "id", "short_id"):
            ident = clean_text(source.get(key))
            if ident:
                sid = ident
                break
    is_org = source.get("organisation") is True
    raw_authors = source.get("authors")
    has_structured_authors = isinstance(raw_authors, (list, tuple)) and bool(raw_authors)
    authors, has_et_al = _contributors_from_raw(
        raw_authors,
        source.get("author"),
        is_org=is_org,
        role="author",
    )
    editors, _ = _contributors_from_raw(
        source.get("editors"),
        source.get("editor"),
        is_org=False,
        role="editor",
    )
    translators, _ = _contributors_from_raw(
        source.get("translators"),
        source.get("translator"),
        is_org=False,
        role="translator",
    )
    raw_type = clean_str(source.get("type")).casefold()
    source_type = _CSL_TO_CARD_TYPE.get(raw_type, SourceType.OTHER)
    accessed_raw = clean_str(source.get("accessed"))
    accessed_date = PartialDate(raw=accessed_raw) if accessed_raw else None

    extra: dict[str, str] = {}
    if not has_structured_authors and source.get("author") is not None:
        extra["legacy_author"] = clean_str(source.get("author"))
    if is_org:
        extra["legacy_organisation"] = "true"
    if not isinstance(source.get("editors"), (list, tuple)) and isinstance(
        source.get("editor"), str
    ):
        extra["legacy_editor"] = clean_str(source.get("editor"))
    if not isinstance(source.get("translators"), (list, tuple)) and isinstance(
        source.get("translator"), str
    ):
        extra["legacy_translator"] = clean_str(source.get("translator"))
    raw_year = clean_str(source.get("year"))
    if raw_year:
        extra["legacy_year"] = raw_year
    raw_pub = clean_str(source.get("published_date")) or clean_str(source.get("date"))
    if raw_pub:
        extra["legacy_published_date"] = raw_pub
    raw_locator = clean_str(source.get("locator"))
    if raw_locator:
        extra["legacy_locator"] = raw_locator

    return SourceCard(
        source_id=sid,
        source_type=source_type,
        raw_source_type=raw_type,
        authors=authors,
        editors=editors,
        translators=translators,
        has_et_al=has_et_al,
        published_date=_parse_year_to_date(source),
        accessed_date=accessed_date,
        title=clean_str(source.get("title")),
        container_title=clean_str(source.get("container")),
        volume=clean_str(source.get("volume")),
        issue=clean_str(source.get("issue")),
        pages=clean_str(source.get("pages")),
        article_number=clean_str(source.get("article_number")),
        edition=clean_str(source.get("edition")),
        publisher=clean_str(source.get("publisher")),
        publisher_place=clean_str(source.get("place")),
        genre=clean_str(source.get("genre")),
        report_number=clean_str(source.get("number")),
        doi=clean_str(source.get("doi")),
        url=clean_str(source.get("url")),
        extra=extra,
    )
