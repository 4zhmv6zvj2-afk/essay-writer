"""One source identity and one record shape.

This module is pure. It imports nothing from the rest of the package.
A stored id is kept. A new id is assigned from a DOI, then from the author,
title, and year, then from the file locator. ``same_source`` is that
identity: an id, then a canonical DOI, then the normalized title, year,
and author. A title on its own is not enough. A catalog filename overlap
is a separate check and is not this identity.

The short id on a saved-sources entry is separate from that assigned id.
It is ``S1``, ``S2``, and so on, stored when the entry is saved. A later
save keeps it. A removed id is not given to another entry.
"""

from __future__ import annotations

import hashlib
import html
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from camp_cite.names import (
    AUTHOR_PARTICLES as AUTHOR_PARTICLES,
)
from camp_cite.names import (
    ET_AL_TAIL as ET_AL_TAIL,
)
from camp_cite.names import (
    GENERATIONAL_SUFFIXES as GENERATIONAL_SUFFIXES,
)
from camp_cite.names import (
    KNOWN_ORGANISATIONS,
    fold_name,
    is_initial_token,
    is_initials_only,
    is_personal_given_token,
    strip_accents,
)
from camp_cite.names import (
    author_year_present as author_year_present,
)
from camp_cite.names import (
    family_name as family_name,
)
from camp_cite.names import (
    fold_sort_text as fold_sort_text,
)
from camp_cite.names import (
    is_all_caps_surname_word as is_all_caps_surname_word,
)
from camp_cite.names import (
    is_capitalized_surname_particle as is_capitalized_surname_particle,
)
from camp_cite.names import (
    is_generational_suffix as is_generational_suffix,
)
from camp_cite.names import (
    is_organisation_name as is_organisation_name,
)
from camp_cite.names import (
    is_surname_particle as is_surname_particle,
)
from camp_cite.names import (
    normalize_surname_case as normalize_surname_case,
)
from camp_cite.names import (
    split_given_suffix as split_given_suffix,
)
from camp_cite.names import (
    split_natural_person as split_natural_person,
)
from camp_cite.names import (
    split_natural_person_parts as split_natural_person_parts,
)
from camp_cite.names import (
    split_trailing_editor_paren as split_trailing_editor_paren,
)
from camp_cite.names import (
    strip_trailing_editor_paren as strip_trailing_editor_paren,
)
from camp_cite.names import (
    surname as surname,
)
from camp_cite.names import (
    surname_start_index as surname_start_index,
)
from camp_cite.names import (
    title_caps_surname_word as title_caps_surname_word,
)
from essay_writer.domain.source_relevance import (
    canonical_doi as canonical_doi,
)
from essay_writer.domain.source_relevance import (
    strip_jats_html,
    transliterate_unicode,
)

_ORG_EXACT = KNOWN_ORGANISATIONS
_fold_name = fold_name
_strip_accents = strip_accents
_is_initial = is_initial_token
_is_initials_only = is_initials_only
_is_personal_given_token = is_personal_given_token
_normalize_surname_case = normalize_surname_case

TOKEN_MIN = 6
_ID_LIMIT = 80
_TITLE_KEEP = 48

LOOKUP = "lookup"
FILE = "file"
OPENED = "opened"
NOTE = "note"
BLANK = ""
_KNOWN_MARKS = frozenset({LOOKUP, FILE, OPENED, NOTE, BLANK})

BIBLIO_FIELDS = (
    "author",
    "title",
    "year",
    "container",
    "volume",
    "issue",
    "pages",
    "doi",
    "url",
    "accessed",
    "publisher",
    "place",
    "edition",
)
FILE_BIBLIO_FIELDS = ("author", "title", "year", "edition")
LOOKUP_KEPT = (
    "author",
    "title",
    "year",
    "doi",
    "volume",
    "issue",
    "pages",
    "url",
    "publisher",
    "place",
    "container",
    "accessed",
)
ABSTRACT_KEPT = ("author", "year", "title", "doi")
PDF_LOOKUP_FIELDS = (
    "author",
    "year",
    "title",
    "doi",
    "journal",
    "volume",
    "issue",
    "pages",
    "url",
)
ABSTRACT_FIELDS = (
    "author",
    "year",
    "title",
    "doi",
    "oa_url",
    "pdf_url",
    "journal",
    "pages",
    "volume",
    "issue",
    "url",
)

_SUPPLIED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$")
_SHORT_ID = re.compile(r"^S([1-9][0-9]*)$")
_STRICT_DOI = re.compile(r"^10\.\d{4,9}/[^\s?#\\]+$")
_SAFE_DOI = re.compile(r"^10\.\d{1,9}/[^\s?#\\]+$")
_YEAR_TAIL = r"\d{4}[a-z]?"
_ASCII_YEAR_ISO = re.compile(
    r"^([12]\d{3})(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?(?:[T\s].*)?)?$"
)


def parse_calendar_year(value: object) -> str:
    """Return a 4-digit ASCII calendar year (1000..2100) or empty string."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value) if 1000 <= value <= 2100 else ""
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            year_val = int(value)
            return str(year_val) if 1000 <= year_val <= 2100 else ""
        return ""
    if isinstance(value, str):
        raw = value.strip()
        if not raw or not raw.isascii():
            return ""
        match = _ASCII_YEAR_ISO.fullmatch(raw)
        if match is not None:
            year_val = int(match.group(1))
            return match.group(1) if 1000 <= year_val <= 2100 else ""
    return ""


def text(value: object) -> str:
    """String form of a stored field. Booleans and other objects are blank."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return ""


def is_retracted_source(source: object) -> bool:
    """True when a source record or hit is marked retracted."""
    if not isinstance(source, Mapping):
        return False
    for key in ("retracted", "is_retracted", "isRetracted"):
        raw = source.get(key)
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().casefold() == "true":
            return True
    return False


def propagate_retraction(target: dict[str, Any], *incoming: object) -> bool:
    """Fail-safe OR retraction flags and notice DOI onto ``target``; return True if retracted."""
    if not (is_retracted_source(target) or any(is_retracted_source(src) for src in incoming)):
        return False
    target["retracted"] = True
    if not text(target.get("retraction_doi")):
        for src in incoming:
            if isinstance(src, Mapping):
                notice = text(src.get("retraction_doi"))
                if notice:
                    target["retraction_doi"] = notice
                    break
    return True


def safe_source_record_stem(source_id: str) -> str | None:
    """Collision-free, NUL-safe filename stem for ``output/source-records/<stem>.record.json``."""
    if (
        not isinstance(source_id, str)
        or "\x00" in source_id
        or "\r" in source_id
        or "\n" in source_id
    ):
        return None
    raw = source_id.strip()
    if not raw or raw in {".", ".."}:
        return None
    ident = raw.replace("\\", "_").replace("/", "_")
    if not ident or ident in {".", ".."}:
        return None
    if "_" in raw or "\\" in raw or "~" in raw or len(ident) > 180:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        return f"{ident[:160]}~{digest}"
    return ident


def valid_doi(value: object, *, strict_prefix: bool = True) -> str:
    """Return a canonical DOI only when it satisfies safe ``10.<digits>/<suffix>`` syntax."""
    cleaned = canonical_doi(value)
    if not cleaned:
        return ""
    pattern = _STRICT_DOI if strict_prefix else _SAFE_DOI
    if pattern.fullmatch(cleaned) is None:
        return ""
    if any(seg in {"", ".", ".."} for seg in cleaned.split("/")):
        return ""
    return cleaned


def doi_key(value: object) -> str:
    """DOI key used when counting distinct works. A non-string is blank."""
    if not isinstance(value, str):
        return ""
    return canonical_doi(value)


def fold_piece(value: str) -> str:
    """Letters and digits only (diacritic-folded, non-Latin preserved), for title/author comparison."""
    folded = transliterate_unicode(value)
    return re.sub(r"[^\w]+|_", " ", folded).strip()


def slug(value: object) -> str:
    """Letters and digits run together. A non-string is blank."""
    if not isinstance(value, str):
        return ""
    folded = transliterate_unicode(value)
    return re.sub(r"[^\w]+|_", "", folded)


def doi_matches_text_bounded(raw_doi: object, raw_text: object) -> bool:
    """True when ``raw_doi`` appears in ``raw_text`` at non-alphanumeric boundaries."""
    doi = canonical_doi(raw_doi)
    if len(slug(doi)) < TOKEN_MIN or not isinstance(raw_text, str) or not raw_text.strip():
        return False
    haystack = re.sub(r"%2f", "/", raw_text.casefold())
    chunks = re.findall(r"[a-z0-9]+", doi)
    if not chunks:
        return False
    pattern = (
        r"(?<![a-z0-9])"
        + r"[^a-z0-9]{1,3}".join(re.escape(chunk) for chunk in chunks)
        + r"(?![a-z0-9])"
    )
    return re.search(pattern, haystack) is not None


def family_token(author: str) -> str:
    """The text before a comma, stripped, for a rejected-name comparison."""
    return text(author).split(",", 1)[0].strip()


def author_text(record: Mapping[str, Any]) -> str:
    """Joined author string. A list of names uses ``and`` between them."""
    authors = record.get("authors")
    if isinstance(authors, list):
        names = [item.strip() for item in authors if isinstance(item, str) and item.strip()]
        if names:
            return " and ".join(names)
    author = record.get("author")
    if isinstance(author, str) and author.strip():
        return author.strip()
    return ""


def year_text(record: Mapping[str, Any]) -> str:
    """A 4-digit ASCII calendar year. Anything else is blank."""
    return parse_calendar_year(record.get("year"))


def title_text(record: Mapping[str, Any]) -> str:
    title = record.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return ""


def _field_map(record: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = record.get("field_sources")
    if isinstance(raw, Mapping):
        return raw
    return {}


def field_value(record: Mapping[str, Any], field: str) -> str:
    """Stored text of one field. Blank when the field is missing or not text."""
    if field == "author" and not text(record.get("author")):
        return author_text(record)
    return text(record.get(field))


def field_is_known(record: Mapping[str, Any], field: str) -> bool:
    """True when the field has text and the record is not in conflict.

    A blank value is unknown. A conflict on the record makes the field
    unknown. A provenance of lookup, file, opened, or note is known, and so
    is a value that was stored with no provenance mark.
    """
    if text(record.get("conflict")):
        return False
    if not field_value(record, field):
        return False
    mark = _field_map(record).get(field, BLANK)
    if not isinstance(mark, str):
        return False
    return mark in _KNOWN_MARKS


@dataclass(frozen=True)
class SourceRecord:
    """One stored work. Provenance is ``(field, mark)`` pairs."""

    source_id: str = ""
    doi: str = ""
    authors: tuple[str, ...] = ()
    year: str = ""
    title: str = ""
    locator: str = ""
    origin: str = ""
    gathered: bool = False
    fields: tuple[tuple[str, str], ...] = ()
    conflict: str = ""


def _authors(record: Mapping[str, Any]) -> tuple[str, ...]:
    raw = record.get("authors")
    if isinstance(raw, list):
        names = tuple(item.strip() for item in raw if isinstance(item, str) and item.strip())
        if names:
            return names
    author = author_text(record)
    if author:
        return (author,)
    return ()


def _provenance(record: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for key, value in _field_map(record).items():
        if isinstance(key, str) and isinstance(value, str):
            found.append((key, value))
    return tuple(found)


def as_record(record: SourceRecord | Mapping[str, Any]) -> SourceRecord:
    """The record view of a stored mapping. A record is returned as itself."""
    if isinstance(record, SourceRecord):
        return record
    if not isinstance(record, Mapping):
        return SourceRecord()
    return SourceRecord(
        source_id=text(record.get("source_id")),
        doi=text(record.get("doi")),
        authors=_authors(record),
        year=year_text(record) or text(record.get("year")),
        title=title_text(record),
        locator=text(record.get("locator")).replace("\\", "/"),
        origin=text(record.get("origin")),
        gathered=record.get("gathered") is True,
        fields=_provenance(record),
        conflict=text(record.get("conflict")),
    )


def _mapping(record: SourceRecord | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(record, SourceRecord):
        data: dict[str, Any] = {
            "source_id": record.source_id,
            "id": record.source_id,
            "doi": record.doi,
            "authors": list(record.authors),
            "year": record.year,
            "title": record.title,
            "locator": record.locator,
            "origin": record.origin,
            "gathered": record.gathered,
            "conflict": record.conflict,
        }
        if record.authors:
            data["author"] = " and ".join(record.authors)
        if record.fields:
            data["field_sources"] = dict(record.fields)
        return data
    if isinstance(record, Mapping):
        return record
    return {}


def valid_source_id(value: object) -> str:
    """The supplied id when it is safe to persist, otherwise empty."""
    raw = text(value)
    if not _SUPPLIED.fullmatch(raw):
        return ""
    if _SHORT_ID.fullmatch(raw):
        return ""
    if ".." in raw.split("/"):
        return ""
    return raw


def _title_token(title: str) -> str:
    if len(title) <= _TITLE_KEEP:
        return title
    return hashlib.sha256(title.encode()).hexdigest()[:20]


def _fit_work(author: str, title: str, year: str) -> str:
    body = f"{author}|{_title_token(title)}|{year}"
    ident = f"work:{body}"
    if body.isascii() and len(ident) <= _ID_LIMIT:
        return ident
    return "work:" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]


def _ids_author(record: Mapping[str, Any]) -> str:
    authors = record.get("authors")
    if isinstance(authors, list):
        names = [item.strip() for item in authors if isinstance(item, str) and item.strip()]
        if names:
            return " and ".join(names)
    return text(record.get("author"))


def _ids_year(record: Mapping[str, Any]) -> str:
    return parse_calendar_year(record.get("year"))


def stable_source_id(record: Mapping[str, Any]) -> str:
    """Id of this work. Empty when the record has nothing stable to name.

    A DOI is the id. Without a DOI, the author, title, and year are the id.
    A long title is hashed so the filename stays short. A file locator is
    next. List position is never an id. A supplied id is not read here.
    """
    if not isinstance(record, dict):
        return ""
    doi = canonical_doi(record.get("doi"))
    if doi:
        return "doi:" + doi
    title = fold_piece(text(record.get("title")))
    year = _ids_year(record)
    author = fold_piece(_ids_author(record))
    if title and year and author:
        return _fit_work(author, title, year)
    locator = text(record.get("locator")).replace("\\", "/")
    if locator:
        return "loc:" + locator.casefold()
    return ""


def mint_source_id(record: SourceRecord | Mapping[str, Any]) -> str:
    """The id to store. A stored id is kept. A valid supplied id is kept.

    Anything else is assigned. Assigning does not replace an id already on the
    record. The caller still prefers an id already written to disk.
    """
    data = _mapping(record)
    view = as_record(data)
    if view.source_id:
        return view.source_id
    supplied = valid_source_id(data.get("id"))
    if supplied:
        return supplied
    minted = stable_source_id(data)
    if minted:
        return minted
    locator = text(data.get("locator")).replace("\\", "/")
    if locator:
        return "loc:" + locator.casefold()
    return ""


def _identity_keys(record: Mapping[str, Any]) -> list[str]:
    keys: list[str] = []
    for field in ("source_id", "id"):
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            keys.append("id:" + value.strip())
            break
    doi = doi_key(record.get("doi"))
    if doi:
        keys.append("doi:" + doi)
    title = fold_piece(title_text(record))
    year = year_text(record)
    author = fold_piece(author_text(record))
    if title and year and author:
        keys.append(f"tya:{title}|{year}|{author}")
    return keys


def work_key(record: Mapping[str, Any]) -> str | None:
    """None when author, title, or year is missing. Otherwise one identity token."""
    if not isinstance(record, dict):
        return None
    if not title_text(record) or not year_text(record) or not author_text(record):
        return None
    keys = _identity_keys(record)
    return keys[0] if keys else None


def distinct_works(records: list[Any]) -> list[dict[str, Any]]:
    """Countable works, first occurrence kept.

    The same source id is one work. The same DOI is one work. A DOI record
    and a no-DOI record with the same normalized title, year, and author are
    one work. Two works that share a title and a year and name different
    authors stay two. Two different DOIs stay two.
    """
    countable = [record for record in records if isinstance(record, dict) and work_key(record)]
    parent = list(range(len(countable)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left = find(left)
        root_right = find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    by_key: dict[str, int] = {}
    for index, record in enumerate(countable):
        for key in _identity_keys(record):
            if key.startswith("tya:"):
                continue
            previous = by_key.get(key)
            if previous is None:
                by_key[key] = index
            else:
                union(index, previous)
    by_title_year: dict[tuple[str, str], list[int]] = {}
    for index, record in enumerate(countable):
        norm_title = _norm_title_for_match(title_text(record)) or fold_piece(title_text(record))
        year = year_text(record)
        if norm_title and year:
            by_title_year.setdefault((norm_title, year), []).append(index)
    for indexes in by_title_year.values():
        if len(indexes) < 2:
            continue
        clusters: list[list[int]] = []
        for idx in indexes:
            rec = countable[idx]
            rec_author_fold = fold_piece(author_text(rec))
            matched_cluster: list[int] | None = None
            for cluster in clusters:
                rep = countable[cluster[0]]
                if (
                    rec_author_fold and rec_author_fold == fold_piece(author_text(rep))
                ) or _authors_match(rec, rep):
                    matched_cluster = cluster
                    break
            if matched_cluster is None:
                clusters.append([idx])
            else:
                matched_cluster.append(idx)
        for cluster in clusters:
            if len(cluster) < 2:
                continue
            with_doi = [index for index in cluster if doi_key(countable[index].get("doi"))]
            without_doi = [index for index in cluster if index not in with_doi]
            for index in without_doi[1:]:
                union(without_doi[0], index)
            distinct_dois = {doi_key(countable[index].get("doi")) for index in with_doi}
            if len(distinct_dois) == 1 and without_doi:
                union(with_doi[0], without_doi[0])
    kept: list[dict[str, Any]] = []
    seen: set[int] = set()
    for index, record in enumerate(countable):
        root = find(index)
        if root in seen:
            continue
        seen.add(root)
        kept.append(record)
    return kept


def _id_set(record: Mapping[str, Any]) -> set[str]:
    found: set[str] = set()
    for field in ("source_id", "id"):
        value = text(record.get(field))
        if value:
            found.add(value)
    return found


_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+(?=\S+\s+\S+)")


def _norm_title_for_match(value: str) -> str:
    no_tags = strip_jats_html(value)
    folded = transliterate_unicode(no_tags).replace("&", " and ")
    cleaned = re.sub(r"[^\w]+|_", " ", folded).strip()
    return _LEADING_ARTICLE.sub("", cleaned)


def _norm_author_piece(value: str) -> str:
    folded = transliterate_unicode(html.unescape(value))
    return re.sub(r"[^\w]+|_", " ", folded).strip()


def _given_tokens(given: str) -> list[str]:
    return [tok for tok in _norm_author_piece(given).split() if tok]


def _given_compatible(left: list[str], right: list[str]) -> bool:
    if not left or not right:
        return not left and not right
    limit = min(len(left), len(right), 2)
    for idx in range(limit):
        a, b = left[idx], right[idx]
        if a == b:
            continue
        if len(a) == 1 and b.startswith(a):
            continue
        if len(b) == 1 and a.startswith(b):
            continue
        return False
    return True


def _single_author_match(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_org = text(left.get("organisation"))
    right_org = text(right.get("organisation"))
    if left_org or right_org:
        left_label = left_org or (text(left.get("family")) if not text(left.get("given")) else "")
        right_label = right_org or (
            text(right.get("family")) if not text(right.get("given")) else ""
        )
        if not left_label or not right_label:
            return False
        norm_l = re.sub(r"^the\s+(?=\S+)", "", _norm_author_piece(left_label))
        norm_r = re.sub(r"^the\s+(?=\S+)", "", _norm_author_piece(right_label))
        return bool(norm_l) and norm_l == norm_r
    left_family = _norm_author_piece(text(left.get("family")))
    right_family = _norm_author_piece(text(right.get("family")))
    if not left_family or left_family != right_family:
        return False
    return _given_compatible(
        _given_tokens(text(left.get("given"))),
        _given_tokens(text(right.get("given"))),
    )


def _extract_authors_for_match(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_authors = record.get("authors")
    if isinstance(raw_authors, list) and raw_authors:
        cleaned = [html.unescape(item) if isinstance(item, str) else item for item in raw_authors]
        parsed = structured_authors(cleaned)
        if parsed:
            return parsed
    raw_author = author_text(record)
    if not raw_author:
        return []
    return structured_authors(html.unescape(raw_author))


def _authors_match(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_list = _extract_authors_for_match(left)
    right_list = _extract_authors_for_match(right)
    if not left_list or not right_list:
        return False
    left_et = any(item.get("et_al") is True for item in left_list)
    right_et = any(item.get("et_al") is True for item in right_list)
    if left_et and right_et:
        limit = min(len(left_list), len(right_list))
        return all(
            _single_author_match(a, b)
            for a, b in zip(left_list[:limit], right_list[:limit], strict=True)
        )
    if left_et != right_et:
        et_side, full_side = (left_list, right_list) if left_et else (right_list, left_list)
        if len(full_side) <= len(et_side):
            return False
        return all(_single_author_match(a, b) for a, b in zip(et_side, full_side, strict=False))
    if len(left_list) != len(right_list):
        return False
    return all(_single_author_match(a, b) for a, b in zip(left_list, right_list, strict=True))


def _tya(record: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        fold_piece(title_text(record)),
        year_text(record),
        fold_piece(author_text(record)),
    )


def same_source(
    left: SourceRecord | Mapping[str, Any],
    right: SourceRecord | Mapping[str, Any],
) -> bool:
    """True when both sides name one work.

    An id matches first, then a locator, then a canonical DOI. A normalized
    title, year, and author match when the two DOIs do not disagree. A title
    on its own does not match. Two different DOIs stay two works.
    """
    one = _mapping(left)
    other = _mapping(right)
    one_view = as_record(one)
    other_view = as_record(other)
    left_doi = canonical_doi(one.get("doi"))
    right_doi = canonical_doi(other.get("doi"))
    if left_doi and right_doi:
        return left_doi == right_doi
    left_locator = text(one.get("locator")).replace("\\", "/")
    right_locator = text(other.get("locator")).replace("\\", "/")
    locators_disagree = bool(
        left_locator and right_locator and left_locator.casefold() != right_locator.casefold()
    )
    if not locators_disagree:
        if one_view.source_id and one_view.source_id == other_view.source_id:
            return True
        left_ids = _id_set(one)
        right_ids = _id_set(other)
        if left_ids and right_ids and left_ids & right_ids:
            return True
    if left_locator and right_locator and left_locator.casefold() == right_locator.casefold():
        return True
    if locators_disagree:
        return False
    title, year, author = _tya(one)
    if title and year and author and (title, year, author) == _tya(other):
        return True
    norm_year_left = year_text(one)
    norm_year_right = year_text(other)
    if norm_year_left and norm_year_left == norm_year_right:
        norm_title_left = _norm_title_for_match(title_text(one))
        norm_title_right = _norm_title_for_match(title_text(other))
        if norm_title_left and norm_title_left == norm_title_right and _authors_match(one, other):
            return True
    return False


def _equal_token(left: object, right: object) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    one = left.strip()
    other = right.strip()
    if len(one) < TOKEN_MIN or len(other) < TOKEN_MIN:
        return False
    if one.casefold() == other.casefold():
        return True
    folded_one = slug(one)
    folded_other = slug(other)
    return len(folded_one) >= TOKEN_MIN and folded_one == folded_other


def token_overlap(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """True when a doi, url, title, or id token overlaps.

    This is the opened-file check. It is not ``same_source``. A short token
    does not match.
    """
    left_doi = canonical_doi(left.get("doi"))
    right_doi = canonical_doi(right.get("doi"))
    dois_disagree = bool(left_doi and right_doi and left_doi != right_doi)
    if left_doi and right_doi and left_doi == right_doi:
        return True
    for key in ("doi", "url", "title", "id"):
        if key == "doi" and dois_disagree:
            continue
        if _equal_token(left.get(key), right.get(key)):
            return True
    if dois_disagree:
        return False
    for record, other in ((left, right), (right, left)):
        if doi_matches_text_bounded(record.get("doi"), other.get("url")):
            return True
    return False


def display_surname(words: list[str]) -> str:
    """Family-name word with leading/trailing initials and generational suffixes removed."""
    kept = list(words)
    had_leading_initials = False
    while kept and _is_initial(kept[0]):
        kept = kept[1:]
        had_leading_initials = True
    while kept and (_is_initial(kept[-1]) or (len(kept) > 1 and is_generational_suffix(kept[-1]))):
        kept = kept[:-1]
    if not kept:
        return ""
    start = surname_start_index(kept, has_leading_given=had_leading_initials)
    return " ".join(kept[start:]).rstrip(".")


def author_groups(author: str) -> list[list[str]]:
    """Co-authors as words. The author's own hyphen character is kept."""
    raw = " ".join(author.split())
    raw = re.sub(r" et\.? al\.?$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r" and others$", "", raw, flags=re.IGNORECASE)
    chunks = [
        chunk.strip()
        for chunk in re.split(r"(?:&|\band\b)", raw, flags=re.IGNORECASE)
        if chunk.strip()
    ]
    people: list[list[str]] = []
    for chunk in chunks:
        current: list[str] = []
        for part in [piece.strip() for piece in chunk.split(",") if piece.strip()]:
            words = [word for word in part.split() if word]
            if words and (
                all(_is_initial(word) for word in words)
                or (current and len(words) == 1 and is_generational_suffix(words[0]))
            ):
                current.extend(words)
                continue
            if current:
                people.append(current)
            current = words
        if current:
            people.append(current)
    return people


def short_form(record: SourceRecord | Mapping[str, Any]) -> str:
    """Short Harvard citation. Empty when the name or the year is missing."""
    data = _mapping(record)
    if isinstance(record, SourceRecord):
        author = " and ".join(record.authors)
        year = record.year
    else:
        author = text(data.get("author"))
        year = text(data.get("year"))
    if not year:
        return ""
    if not author:
        raw_authors = data.get("authors")
        if not isinstance(raw_authors, (list, tuple)) or not raw_authors:
            return ""
        people = structured_authors(list(raw_authors))
        has_et_al = any(person.get("et_al") is True for person in people)
    else:
        if data.get("organisation") is True:
            return f"({author}, {year})"
        stripped = author.strip()
        if "," not in stripped and is_organisation_name(stripped):
            return f"({stripped}, {year})"
        has_et_al = ET_AL_TAIL.search(stripped) is not None
        core = ET_AL_TAIL.sub("", stripped).strip()
        if not core:
            return ""
        people = _from_display(core)
        has_et_al = has_et_al or any(person.get("et_al") is True for person in people)
    surnames: list[str] = []
    for person in people:
        org = person.get("organisation")
        if isinstance(org, str) and org:
            surnames.append(org)
            continue
        raw_family = person.get("family")
        family = raw_family.strip() if isinstance(raw_family, str) else ""
        if not family:
            continue
        if person.get("given"):
            family = _normalize_surname_case(family)
        if not _is_initials_only(family):
            family = family.rstrip(".")
        if family:
            surnames.append(family)
    if not surnames:
        return ""
    if has_et_al or len(surnames) >= 4:
        shown = f"{surnames[0]} et al."
    elif len(surnames) == 2:
        shown = f"{surnames[0]} and {surnames[1]}"
    elif len(surnames) > 2:
        shown = ", ".join(surnames[:-1]) + " and " + surnames[-1]
    else:
        shown = surnames[0]
    return f"({shown}, {year})"


def part_names(source_id: str) -> dict[str, str]:
    """The opened file, the note, and the list entry, named with the role at the back."""
    ident = source_id.strip()
    return {
        "part_source": f"{ident}:source",
        "part_note": f"{ident}:note",
        "part_list": f"{ident}:list",
    }


def token_matches(token: str, entry: Mapping[str, Any]) -> bool:
    """True only when the token is the short form stored on this entry."""
    stored = text(entry.get("in_text"))
    inner = stored[1:-1] if stored.startswith("(") and stored.endswith(")") else stored
    if not inner:
        return False
    left = _fold_name(inner).casefold().rstrip(".")
    right = _fold_name(token).casefold().rstrip(".")
    return bool(left) and left == right


def identifier_keys(entry: Mapping[str, Any]) -> set[str]:
    """Source id and DOI keys long enough to name one stored work."""
    keys: set[str] = set()
    source_id = text(entry.get("source_id")).casefold()
    if source_id:
        keys.add(source_id)
        keys.update(name.casefold() for name in part_names(source_id).values())
    raw_doi = text(entry.get("doi")).casefold().rstrip(".")
    canon_doi = canonical_doi(entry.get("doi"))
    if canon_doi:
        keys.add(canon_doi)
        keys.add(f"doi:{canon_doi}")
    if raw_doi and raw_doi != canon_doi:
        keys.add(raw_doi)
    return {key for key in keys if len(key) >= TOKEN_MIN}


def _short_inner(entry: Mapping[str, Any]) -> str:
    stored = text(entry.get("in_text"))
    if stored.startswith("(") and stored.endswith(")"):
        return stored[1:-1]
    return stored


def stored_for_part(
    part: str,
    rows: Sequence[dict[str, Any]],
    wording_matches: Callable[[str, dict[str, Any]], bool],
) -> str | None:
    """The stored short form for this parenthesis part.

    A source id is exact. The stored short form is next, and it beats a
    co-author wording. Another wording is used only when it names exactly
    one stored form. The research-note heading is not read.
    """
    folded = re.sub(r"\s+", " ", part).strip().casefold().rstrip(".")
    exact = list(
        dict.fromkeys(
            _short_inner(entry)
            for entry in rows
            if _short_inner(entry) and token_matches(folded, entry)
        )
    )
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    bare = folded.removeprefix("doi:").strip()
    canon = canonical_doi(folded)
    hits: list[str] = []
    for entry in rows:
        inner = _short_inner(entry)
        if not inner:
            continue
        keys = identifier_keys(entry)
        matched = folded in keys or bare in keys or (bool(canon) and canon in keys)
        if not matched:
            for key in keys:
                if re.fullmatch(re.escape(key) + rf"(?:,\s*{_YEAR_TAIL})?", bare):
                    matched = True
                    break
        if matched:
            hits.append(inner)
    unique = list(dict.fromkeys(hits))
    if len(unique) == 1:
        return unique[0]
    if len(unique) > 1:
        return None
    wordings = [
        _short_inner(entry)
        for entry in rows
        if _short_inner(entry) and wording_matches(folded, entry)
    ]
    wordings = list(dict.fromkeys(wordings))
    if len(wordings) == 1:
        return wordings[0]
    return None


_JOINED_NAMES = re.compile(r"(?<!\s)\s++(?:and|&)\s++", re.IGNORECASE)


def _clean(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def short_id_number(value: object) -> int | None:
    """The number in ``S1`` or ``S2``. Any other text is not a short id."""
    if not isinstance(value, str):
        return None
    match = _SHORT_ID.fullmatch(value.strip())
    if match is None:
        return None
    return int(match.group(1))


def issued_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _parse_single_author(value: str) -> dict[str, str] | None:
    """One unsplit person or corporate author (no separating commas)."""
    raw = value.strip()
    if not raw:
        return None
    if is_organisation_name(raw):
        return {"organisation": raw}
    split = split_natural_person_parts(raw)
    if split is not None:
        family, given, suffix = split
        person = {"family": family, "given": given}
        if suffix:
            person["suffix"] = suffix
        return person
    words = raw.split()
    if len(words) == 1:
        return {"family": words[0]}
    if all(not _is_personal_given_token(word) for word in words):
        return {"organisation": raw}
    return {"family": raw}


def _make_inverted_author(family: str, raw_given: str, suffix: str = "") -> dict[str, str]:
    cleaned_given = raw_given.strip()
    if not suffix and is_generational_suffix(cleaned_given):
        return {"family": family, "suffix": cleaned_given}
    given_core, inline_suffix = split_given_suffix(cleaned_given)
    effective_suffix = suffix or inline_suffix
    person: dict[str, str] = {"family": family, "given": given_core}
    if effective_suffix:
        person["suffix"] = effective_suffix
    return person


def _is_personal_given_segment(segment: str) -> bool:
    core, _suffix = split_given_suffix(segment)
    if not core or is_generational_suffix(core):
        return False
    tokens = core.split()
    return bool(tokens) and (
        _is_initials_only(core) or all(_is_personal_given_token(tok) for tok in tokens)
    )


def _parse_person(value: str) -> dict[str, str] | None:
    """One person or corporate author. A comma stores family, then given."""
    raw = value.strip()
    if not raw:
        return None
    if "," in raw:
        family, given = raw.split(",", 1)
        person: dict[str, str] = {}
        if family.strip():
            person["family"] = family.strip()
        if given.strip():
            given_core, inline_suffix = split_given_suffix(given.strip())
            if given_core:
                person["given"] = given_core
            if inline_suffix:
                person["suffix"] = inline_suffix
        return person or None
    return _parse_single_author(raw)


def _parse_comma_chunk(chunk: str) -> list[dict[str, str]]:
    """Parse one chunk (between ';' or 'and'/'&') into one or more author dicts."""
    raw = chunk.strip().rstrip(",").strip()
    if not raw:
        return []
    if "," not in raw:
        person = _parse_single_author(raw)
        return [person] if person else []
    parts = [piece.strip() for piece in raw.split(",") if piece.strip()]
    if not parts:
        return []
    if len(parts) == 1:
        person = _parse_single_author(parts[0])
        return [person] if person else []
    if len(parts) == 2:
        given_core, inline_suffix = split_given_suffix(parts[1])
        if (
            not inline_suffix
            and not _is_initials_only(given_core)
            and split_natural_person(parts[0]) is not None
            and split_natural_person(parts[1]) is not None
        ):
            first = _parse_single_author(parts[0])
            second = _parse_single_author(parts[1])
            return [person for person in (first, second) if person]
        return [_make_inverted_author(parts[0], parts[1])]
    if (
        len(parts) == 3
        and is_generational_suffix(parts[2])
        and not is_organisation_name(parts[0])
        and not is_organisation_name(parts[1])
        and split_natural_person(parts[0]) is None
        and _is_personal_given_segment(parts[1])
    ):
        return [_make_inverted_author(parts[0], parts[1], parts[2])]
    found: list[dict[str, str]] = []
    index = 0
    while index < len(parts):
        current = parts[index]
        if index + 1 < len(parts) and not _is_initials_only(current):
            next_core, next_inline = split_given_suffix(parts[index + 1])
            if _is_initials_only(next_core):
                if (
                    not next_inline
                    and index + 2 < len(parts)
                    and is_generational_suffix(parts[index + 2])
                ):
                    found.append(_make_inverted_author(current, next_core, parts[index + 2]))
                    index += 3
                    continue
                found.append(_make_inverted_author(current, parts[index + 1]))
                index += 2
                continue
        single = _parse_single_author(current)
        if single:
            found.append(single)
        index += 1
    return found


def _from_display(value: str) -> list[dict[str, Any]]:
    raw = strip_trailing_editor_paren(value)
    if not raw:
        return []
    has_et_al = ET_AL_TAIL.search(raw) is not None
    if has_et_al:
        raw = ET_AL_TAIL.sub("", raw).strip()
        if not raw:
            return []
    found: list[dict[str, Any]] = []
    if ";" in raw:
        for piece in raw.split(";"):
            found.extend(_from_display(piece))
    elif "," not in raw and _fold_name(raw).casefold() in _ORG_EXACT:
        found = [{"organisation": raw}]
    else:
        for part in _JOINED_NAMES.split(raw):
            found.extend(_parse_comma_chunk(part))
    if has_et_al and found:
        found[-1]["et_al"] = True
    return found


def _structured_name(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Copy family and given, or an organisation. A display name is not read once those fields exist."""
    et_al = item.get("et_al") is True
    family = _clean(item.get("family"))
    given = _clean(item.get("given"))
    suffix = _clean(item.get("suffix"))
    if family or given:
        person: dict[str, Any] = {}
        if family:
            person["family"] = family
        if given:
            person["given"] = given
        if suffix:
            person["suffix"] = suffix
        if et_al:
            person["et_al"] = True
        return person
    organisation = _clean(item.get("organisation")) or _clean(item.get("organization"))
    if organisation:
        org: dict[str, Any] = {"organisation": organisation}
        if et_al:
            org["et_al"] = True
        return org
    return None


def _expand_author(item: object) -> list[dict[str, Any]]:
    if isinstance(item, dict):
        copied = _structured_name(item)
        if copied:
            return [copied]
        display = _clean(item.get("display_name")) or _clean(item.get("name"))
        if display:
            return _from_display(display)
        return []
    if isinstance(item, str):
        return _from_display(item)
    return []


def structured_authors(value: object) -> list[dict[str, Any]]:
    """Authors copied from a look-up field.

    Each item is ``{family, given}`` or ``{organisation}`` (plus ``et_al: True``
    when the display string carries a trailing ``et al.`` / ``et al``). A display
    name is left unread when family, given, or organisation is already present.
    A display string is split only when those fields are absent.
    """
    if isinstance(value, list):
        found: list[dict[str, Any]] = []
        for item in value:
            found.extend(_expand_author(item))
        return found
    return _expand_author(value)


def _lookup_has_structured(value: object) -> bool:
    items = value if isinstance(value, list) else [value]
    for item in items:
        if isinstance(item, dict) and _structured_name(item):
            return True
    return False


def _authors_ready(value: object) -> bool:
    """True when ``value`` is a non-empty stored author list.

    An empty list is not finished. A later save can still copy an author.
    """
    if not isinstance(value, list) or not value:
        return False
    for item in value:
        if not isinstance(item, dict) or _structured_name(item) != dict(item):
            return False
    return True


def stored_authors(existing: Mapping[str, Any] | None, lookup: object) -> list[dict[str, Any]]:
    """Authors to store.

    Structured look-up fields win, and a display string is not parsed when
    those fields are present. A non-empty saved list is kept when the later
    look-up has no structured names. An empty list is not finished: a later
    author or structured name fills it.
    """
    if _lookup_has_structured(lookup):
        return structured_authors(lookup)
    current = existing.get("authors") if isinstance(existing, Mapping) else None
    if isinstance(current, list) and _authors_ready(current):
        return [dict(item) for item in current]
    if lookup not in (None, "", []):
        return structured_authors(lookup)
    if isinstance(existing, Mapping):
        return structured_authors(existing.get("author"))
    return []


def assign_short_ids(
    entries: list[dict[str, Any]], issued: int = 0
) -> tuple[list[dict[str, Any]], int]:
    """Give each entry ``S1``, ``S2``, and so on.

    An id already on an entry is kept. The next id is one past every id
    already issued, so a gap is not filled and a removed id is not reused.
    """
    high = issued_count(issued)
    kept: list[dict[str, Any]] = []
    used: set[int] = set()
    numbers: list[int | None] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        copied = dict(entry)
        number = short_id_number(copied.get("short_id"))
        if number is not None and number not in used:
            used.add(number)
            numbers.append(number)
        else:
            numbers.append(None)
        kept.append(copied)
    if used:
        high = max(high, max(used))
    nxt = high + 1
    for entry, number in zip(kept, numbers, strict=True):
        if number is None:
            while nxt in used:
                nxt += 1
            entry["short_id"] = f"S{nxt}"
            used.add(nxt)
            high = max(high, nxt)
            nxt += 1
            continue
        entry["short_id"] = f"S{number}"
    return kept, high
