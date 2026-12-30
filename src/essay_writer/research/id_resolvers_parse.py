"""Pure payload parsing, strict ID verification, and sanitization for free registry lookups."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite import page_value_kind
from camp_cite.identifiers import canonical_doi, normalize_arxiv_id, normalize_pmid
from essay_writer.research.openalex_parse import valid_lookup_url
from essay_writer.research.registry_parse import (
    MAX_REGISTRY_FIELD_CHARS,
    MAX_REGISTRY_NAME_CHARS,
    MAX_REGISTRY_TITLE_CHARS,
    clean_registry_str,
    extract_capped_contributors,
    first_clean_str,
    year_int,
)
from essay_writer.research.sources import valid_doi

_ATOM_NS: Final[str] = "{http://www.w3.org/2005/Atom}"
_ARXIV_NS: Final[str] = "{http://arxiv.org/schemas/atom}"
_FORBIDDEN_XML_DECL_RE: Final[re.Pattern[str]] = re.compile(
    r"<!(?:[ \t\r\n]*+)(?:DOCTYPE|ENTITY)\b",
    re.IGNORECASE,
)
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
_PUBMED_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})(?:\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?:\s+(\d{1,2}))?)?",
    re.IGNORECASE,
)
_MONTH_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(?:(\d{1,2}),?\s+)?(\d{4})\b",
    re.IGNORECASE,
)
_YEAR_4_RE: Final[re.Pattern[str]] = re.compile(r"\b(1\d{3}|20\d{2}|2100)\b")
_ARXIV_VERSION_RE: Final[re.Pattern[str]] = re.compile(r"^(.*?)(v\d+)$")
_PUBMED_AUTHOR_RE: Final[re.Pattern[str]] = re.compile(r"^([^\s,][^,]{0,160}?)\s+([A-Z]{1,4})$")
_MONTH_NUM: Final[dict[str, int]] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_DATACITE_TYPE_MAP: Final[dict[str, str]] = {
    "dataset": "dataset",
    "software": "software",
    "report": "report",
    "book": "book",
    "bookchapter": "book_chapter",
    "journalarticle": "journal_article",
    "conferencepaper": "conference_paper",
    "conferenceproceeding": "conference_paper",
    "dissertation": "thesis",
    "preprint": "preprint",
    "standard": "standard",
    "audiovisual": "audiovisual",
    "film": "audiovisual",
    "sound": "audiovisual",
}


def _format_iso_date(year: int | None, month: int | None = None, day: int | None = None) -> str:
    if year is None or not (1000 <= year <= 2100):
        return ""
    if month is not None and 1 <= month <= 12:
        if day is not None and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}"


def _parse_iso_date_str(raw: object) -> str:
    cleaned = clean_registry_str(raw, max_chars=64)
    if not cleaned:
        return ""
    match = _ISO_DATE_RE.match(cleaned)
    if match is None:
        return ""
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) else None
    day = int(match.group(3)) if match.group(3) else None
    return _format_iso_date(year, month, day)


def _parse_human_date(raw: object) -> str:
    cleaned = clean_registry_str(raw, max_chars=80)
    if not cleaned:
        return ""
    if iso := _parse_iso_date_str(cleaned):
        return iso
    if (pm := _PUBMED_DATE_RE.match(cleaned)) is not None:
        month = _MONTH_NUM.get(pm.group(2).casefold()) if pm.group(2) else None
        day = int(pm.group(3)) if pm.group(3) else None
        return _format_iso_date(int(pm.group(1)), month, day)
    if (my := _MONTH_YEAR_RE.search(cleaned)) is not None:
        month = _MONTH_NUM.get(my.group(1).casefold())
        day = int(my.group(2)) if my.group(2) else None
        return _format_iso_date(int(my.group(3)), month, day)
    if (yr := year_int(cleaned)) is not None:
        return _format_iso_date(yr)
    if yr_match := _YEAR_4_RE.search(cleaned):
        return _format_iso_date(int(yr_match.group(1)))
    return ""


def _datacite_person_entry(item: Mapping[str, Any]) -> str:
    name_type = clean_registry_str(item.get("nameType"), max_chars=40).casefold()
    if name_type == "organizational":
        return clean_registry_str(
            item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        )
    family = clean_registry_str(
        item.get("familyName"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )
    given = clean_registry_str(
        item.get("givenName"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )
    if family and given:
        return f"{family}, {given}"[:MAX_REGISTRY_NAME_CHARS].rstrip()
    return family or clean_registry_str(
        item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )


def _datacite_titles(raw_titles: object) -> tuple[str, str]:
    if not isinstance(raw_titles, list):
        return "", ""
    title = ""
    fallback = ""
    subtitle = ""
    for item in raw_titles:
        if not isinstance(item, Mapping):
            continue
        text = clean_registry_str(
            item.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
        )
        if not text:
            continue
        kind = clean_registry_str(item.get("titleType"), max_chars=40).casefold()
        if kind == "subtitle":
            subtitle = subtitle or text
        elif not kind and not title:
            title = text
        elif not fallback:
            fallback = text
    return title or fallback, subtitle


def _datacite_published_date(attrs: Mapping[str, Any]) -> str:
    by_type: dict[str, str] = {}
    dates = attrs.get("dates")
    if isinstance(dates, list):
        for item in dates:
            if not isinstance(item, Mapping):
                continue
            dtype = clean_registry_str(item.get("dateType"), max_chars=40).casefold()
            parsed = _parse_iso_date_str(item.get("date"))
            if dtype and parsed and dtype not in by_type:
                by_type[dtype] = parsed
    for key in ("issued", "available", "created"):
        if key in by_type:
            return by_type[key]
    return _format_iso_date(year_int(attrs.get("publicationYear")))


def _datacite_source_type(raw_types: object) -> str:
    if not isinstance(raw_types, Mapping):
        return ""
    gen = clean_registry_str(raw_types.get("resourceTypeGeneral"), max_chars=60).casefold()
    if gen in _DATACITE_TYPE_MAP:
        return _DATACITE_TYPE_MAP[gen]
    return clean_registry_str(raw_types.get("citeproc"), max_chars=60).casefold()


def _datacite_role_contributors(raw_contribs: object, record: dict[str, Any]) -> None:
    if not isinstance(raw_contribs, list):
        return
    for role_type, field_name in (("editor", "editors"), ("translator", "translators")):
        role_items = [
            c
            for c in raw_contribs
            if isinstance(c, Mapping)
            and clean_registry_str(c.get("contributorType"), max_chars=40).casefold() == role_type
        ]
        if names := extract_capped_contributors(role_items, _datacite_person_entry):
            record[field_name] = names


def _datacite_container_fields(attrs: Mapping[str, Any], record: dict[str, Any]) -> None:
    container = attrs.get("container")
    if not isinstance(container, Mapping):
        return
    if title := clean_registry_str(
        container.get("title"), max_chars=MAX_REGISTRY_FIELD_CHARS, strip_markup=True
    ):
        record["container"] = title
    for src_key, dst_key in (("volume", "volume"), ("issue", "issue")):
        if val := clean_registry_str(container.get(src_key), max_chars=MAX_REGISTRY_NAME_CHARS):
            record[dst_key] = val
    first_p = clean_registry_str(container.get("firstPage"), max_chars=40)
    last_p = clean_registry_str(container.get("lastPage"), max_chars=40)
    if first_p and last_p:
        record["pages"] = f"{first_p}-{last_p}"
    elif first_p:
        record["pages"] = first_p


def record_from_datacite(
    payload: Mapping[str, Any],
    *,
    expected_doi: str,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any] | None:
    data = payload.get("data")
    attrs = data.get("attributes") if isinstance(data, Mapping) else None
    if not isinstance(data, Mapping) or not isinstance(attrs, Mapping):
        return None
    attr_doi = canonical_doi(attrs.get("doi"))
    id_doi = canonical_doi(data.get("id"))
    returned_doi = attr_doi or id_doi
    if (
        not returned_doi
        or returned_doi != expected_doi
        or (attr_doi and id_doi and attr_doi != id_doi)
    ):
        return None
    record: dict[str, Any] = {"doi": returned_doi}
    if doi_url := valid_lookup_url(f"https://doi.org/{returned_doi}", extra_secrets=extra_secrets):
        record["url"] = doi_url
    title, subtitle = _datacite_titles(attrs.get("titles"))
    if title:
        record["title"] = title
    if subtitle:
        record["subtitle"] = subtitle
    if authors := extract_capped_contributors(attrs.get("creators"), _datacite_person_entry):
        record["authors"] = authors
    _datacite_role_contributors(attrs.get("contributors"), record)
    raw_pub = attrs.get("publisher")
    pub_val = raw_pub.get("name") if isinstance(raw_pub, Mapping) else raw_pub
    if publisher := clean_registry_str(
        pub_val, max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    ):
        record["publisher"] = publisher
    if pub_date := _datacite_published_date(attrs):
        record["published_date"] = pub_date
    if stype := _datacite_source_type(attrs.get("types")):
        record["source_type"] = stype
    if version := clean_registry_str(
        attrs.get("version"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    ):
        record["version"] = version
    _datacite_container_fields(attrs, record)
    return record


def _first_named_item(raw: object) -> str:
    if isinstance(raw, list):
        for item in raw:
            val = item.get("name") if isinstance(item, Mapping) else item
            if cleaned := clean_registry_str(
                val, max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
            ):
                return cleaned
        return ""
    return first_clean_str(raw, max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True)


def record_from_openlibrary(
    payload: Mapping[str, Any],
    *,
    expected_isbn: str,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any] | None:
    entry = payload.get(f"ISBN:{expected_isbn}")
    if not isinstance(entry, Mapping):
        return None
    title = clean_registry_str(
        entry.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    )
    if not title:
        return None
    record: dict[str, Any] = {"source_type": "book", "isbn": expected_isbn, "title": title}
    if subtitle := clean_registry_str(
        entry.get("subtitle"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    ):
        record["subtitle"] = subtitle
    if authors := extract_capped_contributors(
        entry.get("authors"),
        lambda item: clean_registry_str(
            item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        ),
    ):
        record["authors"] = authors
    if publisher := _first_named_item(entry.get("publishers")):
        record["publisher"] = publisher
    if place := _first_named_item(entry.get("publish_places")):
        record["place"] = place
    if pub_date := _parse_human_date(entry.get("publish_date")):
        record["published_date"] = pub_date
    if edition := clean_registry_str(
        entry.get("edition_name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    ):
        record["edition"] = edition
    if clean_url := valid_lookup_url(entry.get("url"), extra_secrets=extra_secrets):
        record["url"] = clean_url
    return record


def _arxiv_base_and_version(norm_id: str) -> tuple[str, str]:
    match = _ARXIV_VERSION_RE.fullmatch(norm_id)
    return (match.group(1), match.group(2)) if match is not None else (norm_id, "")


def _arxiv_id_matches(requested_id: str, returned_id: str) -> bool:
    req_base, req_ver = _arxiv_base_and_version(requested_id)
    ret_base, _ret_ver = _arxiv_base_and_version(returned_id)
    return returned_id == requested_id if req_ver else ret_base == req_base


def parse_arxiv_atom_xml(
    xml_text: str,
    *,
    expected_id: str,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any] | None:
    if not xml_text or _FORBIDDEN_XML_DECL_RE.search(xml_text) is not None:
        return None
    try:
        root = ET.fromstring(xml_text)  # noqa: S314
    except (ET.ParseError, ValueError, RecursionError):
        return None
    entries = root.findall(f"{_ATOM_NS}entry")
    if len(entries) != 1:
        return None
    entry = entries[0]
    returned_id = normalize_arxiv_id((entry.findtext(f"{_ATOM_NS}id") or "").strip())
    if not returned_id or not _arxiv_id_matches(expected_id, returned_id):
        return None
    raw_title = " ".join((entry.findtext(f"{_ATOM_NS}title") or "").split())
    title = clean_registry_str(raw_title, max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True)
    if not title:
        return None
    record: dict[str, Any] = {
        "source_type": "preprint",
        "archive": "arXiv",
        "arxiv_id": returned_id,
        "title": title,
    }
    raw_authors = [
        {"name": (author_el.findtext(f"{_ATOM_NS}name") or "").strip()}
        for author_el in entry.findall(f"{_ATOM_NS}author")
    ]
    if authors := extract_capped_contributors(
        raw_authors,
        lambda item: clean_registry_str(
            item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        ),
    ):
        record["authors"] = authors
    if pub_date := _parse_iso_date_str(entry.findtext(f"{_ATOM_NS}published")):
        record["published_date"] = pub_date
    if raw_doi := (entry.findtext(f"{_ARXIV_NS}doi") or "").strip():
        if valid := valid_doi(raw_doi):
            record["doi"] = canonical_doi(valid)
    if abs_url := valid_lookup_url(
        f"https://arxiv.org/abs/{returned_id}", extra_secrets=extra_secrets
    ):
        record["url"] = abs_url
    return record


def _pubmed_author_entry(item: Mapping[str, Any]) -> str:
    name = clean_registry_str(
        item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )
    if not name:
        return ""
    authtype = clean_registry_str(item.get("authtype"), max_chars=40).casefold()
    if authtype == "collectivename" or "," in name:
        return name
    match = _PUBMED_AUTHOR_RE.fullmatch(name)
    if match is None:
        return name
    initials = " ".join(f"{ch}." for ch in match.group(2))
    return f"{match.group(1).strip()}, {initials}"[:MAX_REGISTRY_NAME_CHARS].rstrip()


def _pubmed_article_ids(raw_ids: object) -> tuple[str, str]:
    if not isinstance(raw_ids, list):
        return "", ""
    doi = ""
    pmcid = ""
    for item in raw_ids:
        if not isinstance(item, Mapping):
            continue
        idtype = clean_registry_str(item.get("idtype"), max_chars=30).casefold()
        val = clean_registry_str(item.get("value"), max_chars=MAX_REGISTRY_FIELD_CHARS)
        if idtype == "doi" and not doi and (cleaned_doi := valid_doi(val)):
            doi = canonical_doi(cleaned_doi)
        elif idtype == "pmc" and not pmcid and val:
            pmcid = val
    return doi, pmcid


def _pubmed_bib_fields(entry: Mapping[str, Any], record: dict[str, Any]) -> None:
    container = clean_registry_str(
        entry.get("fulljournalname"), max_chars=MAX_REGISTRY_FIELD_CHARS, strip_markup=True
    ) or clean_registry_str(
        entry.get("source"), max_chars=MAX_REGISTRY_FIELD_CHARS, strip_markup=True
    )
    if container:
        record["container"] = container
    if short_journal := clean_registry_str(
        entry.get("source"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    ):
        record["container_title_short"] = short_journal
    for src_key, dst_key in (("volume", "volume"), ("issue", "issue")):
        if val := clean_registry_str(entry.get(src_key), max_chars=MAX_REGISTRY_NAME_CHARS):
            record[dst_key] = val
    if pages := clean_registry_str(entry.get("pages"), max_chars=MAX_REGISTRY_NAME_CHARS):
        target = "article_number" if page_value_kind(pages) == "article" else "pages"
        record[target] = pages
    if issn := (
        clean_registry_str(entry.get("issn"), max_chars=MAX_REGISTRY_NAME_CHARS)
        or clean_registry_str(entry.get("essn"), max_chars=MAX_REGISTRY_NAME_CHARS)
    ):
        record["issn"] = issn
    if pub_date := (
        _parse_human_date(entry.get("pubdate")) or _parse_human_date(entry.get("epubdate"))
    ):
        record["published_date"] = pub_date


def record_from_pubmed(
    payload: Mapping[str, Any],
    *,
    expected_pmid: str,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any] | None:
    result = payload.get("result")
    entry = result.get(expected_pmid) if isinstance(result, Mapping) else None
    if not isinstance(entry, Mapping) or entry.get("error"):
        return None
    raw_uid = entry.get("uid")
    if raw_uid is not None and normalize_pmid(raw_uid) != expected_pmid:
        return None
    title = clean_registry_str(
        entry.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    )
    if title.endswith(".") and not title.endswith(".."):
        title = title[:-1].rstrip()
    if not title:
        return None
    record: dict[str, Any] = {
        "source_type": "journal_article",
        "pmid": expected_pmid,
        "title": title,
    }
    if authors := extract_capped_contributors(entry.get("authors"), _pubmed_author_entry):
        record["authors"] = authors
    _pubmed_bib_fields(entry, record)
    doi, pmcid = _pubmed_article_ids(entry.get("articleids"))
    if doi:
        record["doi"] = doi
    if pmcid:
        record["pmcid"] = pmcid
    target_url = (
        f"https://doi.org/{doi}" if doi else f"https://pubmed.ncbi.nlm.nih.gov/{expected_pmid}/"
    )
    if clean_url := valid_lookup_url(target_url, extra_secrets=extra_secrets):
        record["url"] = clean_url
    return record
