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
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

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
_DOI_URL = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/)", re.IGNORECASE)
_DOI_LABEL = re.compile(r"^doi:\s*", re.IGNORECASE)
_STRICT_DOI = re.compile(r"^10\.\d{4,9}/[^\s?#\\]+$")
_SAFE_DOI = re.compile(r"^10\.\d{1,9}/[^\s?#\\]+$")
_YEAR_TAIL = r"\d{4}[a-z]?"
_AUTHOR_PAREN_QUALIFIER = r"(?:\(\s*eds?\.?\s*\)|\(\s*(?-i:[A-Z][A-Z0-9&.\-]{1,15})\s*\))"
_TRAILING_ED_PAREN = re.compile(r"\(\s*+eds?\.?\s*+\)$", re.IGNORECASE)


def split_trailing_editor_paren(value: str) -> tuple[str, str]:
    """Split trailing ``(ed.)`` / ``(eds)`` / ``(eds.)`` qualifiers off an author string.

    Returns ``(head, suffix)`` where ``suffix`` preserves the matched qualifier(s)
    prefixed by a single space (empty when none are present). Fast-guards on ``')'``
    so inputs without a closing parenthesis run in O(1).
    """
    stripped = value.strip()
    if not stripped.endswith(")"):
        return (stripped, "")
    tail_parts: list[str] = []
    cur = stripped
    while cur.endswith(")"):
        match = _TRAILING_ED_PAREN.search(cur)
        if match is None:
            break
        tail_parts.append(match.group(0))
        cur = cur[: match.start()].rstrip()
    if not tail_parts:
        return (stripped, "")
    tail_parts.reverse()
    return (cur, " " + " ".join(tail_parts))


def strip_trailing_editor_paren(value: str) -> str:
    """Strip trailing ``(ed.)`` / ``(eds)`` / ``(eds.)`` qualifiers from an author string."""
    head, _suffix = split_trailing_editor_paren(value)
    return head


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
    for key in ("retracted", "is_retracted"):
        raw = source.get(key)
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().casefold() == "true":
            return True
    return False


def canonical_doi(value: object) -> str:
    """DOI with the URL and ``doi:`` label removed, trailing dot dropped, case folded."""
    raw = text(value).casefold()
    while raw:
        updated = _DOI_LABEL.sub("", _DOI_URL.sub("", raw)).strip().rstrip(".")
        if updated == raw:
            break
        raw = updated
    if not raw:
        return ""
    if (
        "://" in raw
        or "?" in raw
        or "#" in raw
        or "\\" in raw
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw)
    ):
        return ""
    segments = raw.split("/")
    if any(seg in {"..", "."} for seg in segments):
        return ""
    return raw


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
    """Letters and digits only, for a title or an author comparison."""
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def slug(value: object) -> str:
    """Letters and digits run together. A non-string is blank."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _fold_name(value: str) -> str:
    return value.replace("\u2019", "'").replace("\u2018", "'").replace("\u2010", "-")


_INITIAL_SPLIT = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")
_SURNAME_PART_SPLIT = re.compile(r"([-\u2010\u2011\u2012\u2013'’])")
_SURNAME_WORD = re.compile(r"^[^\W\d_]+(?:[-\u2010\u2011\u2012\u2013'’][^\W\d_]+)*$")
_ROMAN_SUFFIXES = frozenset({"II", "III", "IV", "VI", "VII", "VIII"})
GENERATIONAL_SUFFIXES = _ROMAN_SUFFIXES | frozenset({"Jr", "Jr.", "Sr", "Sr."})
ET_AL_TAIL = re.compile(
    r"(?:,\s*+|(?<!\s)\s++)(?:et\.?\s++al\.?|and\s++others)\s*+$",
    re.IGNORECASE,
)
AUTHOR_PARTICLES = frozenset(
    {
        "af",
        "av",
        "bin",
        "da",
        "das",
        "de",
        "del",
        "della",
        "den",
        "der",
        "des",
        "di",
        "dos",
        "du",
        "ibn",
        "la",
        "le",
        "op",
        "te",
        "ten",
        "ter",
        "van",
        "vom",
        "von",
        "zu",
        "zum",
        "zur",
    }
)
_PARTICLES = AUTHOR_PARTICLES


def _is_initial(token: str) -> bool:
    if not token:
        return False
    if "." not in token:
        return len(token) == 1 and token.isalpha() and token.isupper()
    if not token.endswith("."):
        return False
    pieces = [piece for piece in _INITIAL_SPLIT.split(token) if piece]
    return bool(pieces) and all(
        len(piece) == 1 and piece.isalpha() and piece.isupper() for piece in pieces
    )


def _is_initials_only(value: str) -> bool:
    words = value.split()
    return bool(words) and all(_is_initial(word) for word in words)


def is_surname_particle(word: str) -> bool:
    """True when ``word`` is a lowercase surname particle (e.g. ``van``, ``de``)."""
    bare = word.rstrip(".")
    return bare == bare.casefold() and bare.casefold() in AUTHOR_PARTICLES


def is_capitalized_surname_particle(word: str) -> bool:
    """True when ``word`` is a Title-Case surname particle (e.g. ``Van``, ``De``, ``Von``)."""
    bare = word.rstrip(".")
    return (
        len(bare) >= 2
        and bare[0].isupper()
        and bare[1:].islower()
        and bare.casefold() in AUTHOR_PARTICLES
    )


def surname_start_index(words: Sequence[str], *, has_leading_given: bool = False) -> int:
    """Start index of the family name (including lowercase or interior capitalized particles)."""
    if not words:
        return 0
    start = len(words) - 1
    while start > 0:
        prev = words[start - 1]
        if is_surname_particle(prev):
            start -= 1
            continue
        if is_capitalized_surname_particle(prev) and (
            start > 1
            or has_leading_given
            or is_surname_particle(words[start])
            or is_capitalized_surname_particle(words[start])
        ):
            start -= 1
            continue
        break
    return start


_is_particle = is_surname_particle


def is_generational_suffix(token: str) -> bool:
    """True when ``token`` is a personal generational suffix (e.g. ``Jr.``, ``Sr.``, ``III``)."""
    return token.strip() in GENERATIONAL_SUFFIXES


def split_given_suffix(value: str) -> tuple[str, str]:
    """Split a trailing generational suffix off a given-name/initials segment."""
    words = value.strip().split()
    if len(words) >= 2 and is_generational_suffix(words[-1]):
        return " ".join(words[:-1]), words[-1]
    return value.strip(), ""


def _is_personal_given_token(token: str) -> bool:
    if not token or any(ch.isdigit() or ch in "()[]" for ch in token):
        return False
    if _is_initial(token):
        return True
    return any(ch.islower() for ch in token)


def _lower_surname_tail(value: str) -> str:
    return value.replace("\u0130", "i").lower().replace("i\u0307", "i")


def is_all_caps_surname_word(word: str) -> bool:
    """True when ``word`` is an ALL-CAPS personal surname token (excluding Roman suffixes)."""
    if not word or word in _ROMAN_SUFFIXES or _SURNAME_WORD.fullmatch(word) is None:
        return False
    letters = [ch for ch in word if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


def title_caps_surname_word(word: str) -> str:
    """Convert an ALL-CAPS surname token into Harvard title case across hyphens and apostrophes."""
    parts = _SURNAME_PART_SPLIT.split(word)
    rendered = [
        part
        if not part or _SURNAME_PART_SPLIT.fullmatch(part) is not None
        else part[0] + _lower_surname_tail(part[1:])
        for part in parts
    ]
    return "".join(rendered)


def normalize_surname_case(value: str) -> str:
    """Normalize ALL-CAPS personal surname tokens into standard Harvard title case."""
    words = value.split()
    if not words:
        return value
    changed = False
    out: list[str] = []
    for word in words:
        if is_all_caps_surname_word(word):
            out.append(title_caps_surname_word(word))
            changed = True
        else:
            out.append(word)
    return " ".join(out) if changed else value


_normalize_surname_case = normalize_surname_case


def family_name(author: str) -> str:
    """The text before a comma, with the spacing collapsed."""
    return re.sub(r"\s+", " ", author.split(",", 1)[0]).strip()


def family_token(author: str) -> str:
    """The text before a comma, stripped, for a rejected-name comparison."""
    return text(author).split(",", 1)[0].strip()


def surname(author: str) -> str:
    """The last word of the family name. A blank author is blank."""
    if not author:
        return ""
    cleaned = ET_AL_TAIL.sub("", author.strip()).strip()
    if not cleaned:
        return ""
    family = family_name(cleaned)
    if not family:
        return ""
    words = family.split()
    while len(words) > 1 and is_generational_suffix(words[-1]):
        words.pop()
    return words[-1]


_AUTHOR_HEADER_CONNECTORS = AUTHOR_PARTICLES | frozenset(
    {"and", "et", "al", "others", "of", "the", "for", "in", "on", "to", "by"}
)


def _is_author_header_span(span: str) -> bool:
    """True when ``span`` holds only author/org header tokens between family and a qualifier."""
    if any(ch in span for ch in "!?;:"):
        return False
    if span.lstrip().startswith("."):
        return False
    for raw in span.split():
        cleaned = raw.strip(".,'\"-&/")
        if not cleaned:
            continue
        if cleaned.casefold() in _AUTHOR_HEADER_CONNECTORS:
            continue
        if cleaned[0].isupper():
            continue
        return False
    return True


def author_year_present(body: str, family: str, year: str) -> bool:
    """True when the year is the first bracket after that family name."""
    if not family or not year:
        return False
    folded_body = _fold_name(body)
    folded_family = _fold_name(family).strip()
    if not folded_family:
        return False
    if folded_family.endswith(")"):
        direct = (
            rf"(?<!\w){re.escape(folded_family)}[\s,.;:]*"
            rf"(?:{_AUTHOR_PAREN_QUALIFIER}[\s,.;:]*)*"
            rf"\(\s*{re.escape(year)}\s*[a-z]?\s*\)"
        )
        return re.search(direct, folded_body, re.IGNORECASE) is not None
    plain = rf"\b{re.escape(folded_family)}\b[^()\n]*\(\s*{re.escape(year)}\s*[a-z]?\s*\)"
    if re.search(plain, folded_body, re.IGNORECASE) is not None:
        return True
    qual_year = re.compile(
        rf"(?:{_AUTHOR_PAREN_QUALIFIER}[\s,.;:]*)+"
        rf"\(\s*{re.escape(year)}\s*[a-z]?\s*\)",
        re.IGNORECASE,
    )
    family_re = re.compile(rf"\b{re.escape(folded_family)}\b", re.IGNORECASE)
    for match in qual_year.finditer(folded_body):
        line_start = folded_body.rfind("\n", 0, match.start()) + 1
        prefix = folded_body[line_start : match.start()]
        paren_barrier = max(prefix.rfind("("), prefix.rfind(")"))
        segment = prefix[paren_barrier + 1 :]
        for fam_match in family_re.finditer(segment):
            if _is_author_header_span(segment[fam_match.end() :]):
                return True
    return False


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
    """A calendar year. Anything that is not a whole number is blank."""
    year = record.get("year")
    if isinstance(year, bool):
        return ""
    if isinstance(year, int):
        return str(year)
    if isinstance(year, str) and year.strip().isdigit():
        return year.strip()
    return ""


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
    if len(ident) <= _ID_LIMIT:
        return ident
    return "work:" + hashlib.sha256(body.encode()).hexdigest()[:24]


def _ids_author(record: Mapping[str, Any]) -> str:
    authors = record.get("authors")
    if isinstance(authors, list):
        names = [item.strip() for item in authors if isinstance(item, str) and item.strip()]
        if names:
            return " and ".join(names)
    return text(record.get("author"))


def _ids_year(record: Mapping[str, Any]) -> str:
    year = record.get("year")
    if isinstance(year, bool) or year is None:
        return ""
    if isinstance(year, int):
        return str(year)
    raw = text(year)
    return raw if raw.isdigit() else ""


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
    grouped: dict[str, list[int]] = {}
    for index, record in enumerate(countable):
        for key in _identity_keys(record):
            if key.startswith("tya:"):
                grouped.setdefault(key, []).append(index)
    for indexes in grouped.values():
        with_doi = [index for index in indexes if doi_key(countable[index].get("doi"))]
        without_doi = [index for index in indexes if index not in with_doi]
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


_CHAR_TRANSLIT = str.maketrans(
    {
        "ø": "o",
        "Ø": "O",
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "ı": "i",
        "İ": "I",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "TH",
        "ß": "ss",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "\u2019": "'",
        "\u2018": "'",
        "\u2010": "-",
    }
)
_HTML_BLOCK_TAG = re.compile(r"</?(?:br|div|h[1-6]|li|p|td|th|tr)\b[^>]*>", re.IGNORECASE)
_HTML_TAG = re.compile(r"<[A-Za-z/][^>]*>")
_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+(?=\S+\s+\S+)")


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.translate(_CHAR_TRANSLIT))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def fold_sort_text(value: str) -> str:
    """Fold diacritics, transliterate non-decomposing Latin letters, and casefold for A-Z sorting."""
    return _strip_accents(value).casefold()


def _norm_title_for_match(value: str) -> str:
    unescaped = html.unescape(value)
    no_tags = _HTML_TAG.sub("", _HTML_BLOCK_TAG.sub(" ", unescaped))
    ascii_folded = _strip_accents(no_tags)
    amp_folded = re.sub(r"\s*&\s*", " and ", ascii_folded)
    cleaned = re.sub(r"[^a-z0-9]+", " ", amp_folded.casefold()).strip()
    return _LEADING_ARTICLE.sub("", cleaned)


def _norm_author_piece(value: str) -> str:
    unescaped = html.unescape(value)
    ascii_folded = _strip_accents(unescaped)
    return re.sub(r"[^a-z0-9]+", " ", ascii_folded.casefold()).strip()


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
    for key in ("doi", "url", "title", "id"):
        if _equal_token(left.get(key), right.get(key)):
            return True
    for record, other in ((left, right), (right, left)):
        doi = record.get("doi")
        url = other.get("url")
        if not isinstance(doi, str) or not isinstance(url, str):
            continue
        token = slug(doi)
        if len(token) >= TOKEN_MIN and token in slug(url):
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
    raw = re.sub(r"\s+et\.?\s+al\.?$", "", author.strip(), flags=re.IGNORECASE)
    raw = re.sub(r"\s+and\s+others$", "", raw, flags=re.IGNORECASE)
    chunks = [
        chunk.strip()
        for chunk in re.split(r"\s*(?:&|\band\b)\s*", raw, flags=re.IGNORECASE)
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


_ORG_EXACT = frozenset(
    {
        "amnesty international",
        "chatham house",
        "world bank",
        "the world bank",
        "world bank group",
        "united nations",
        "european union",
        "european commission",
        "european parliament",
        "king's fund",
        "the king's fund",
        "nuffield trust",
        "save the children",
        "world health organization",
        "world health organisation",
        "international monetary fund",
        "intergovernmental panel on climate change",
        "world meteorological organization",
        "world meteorological organisation",
        "world trade organization",
        "world trade organisation",
        "food and agriculture organization",
        "international energy agency",
        "international labour organization",
        "international labour organisation",
        "organisation for economic co-operation and development",
        "organization for economic cooperation and development",
    }
)
_ORG_WORDS = frozenset(
    {
        "academy",
        "administration",
        "agency",
        "assembly",
        "association",
        "authority",
        "bureau",
        "cabinet",
        "center",
        "centre",
        "chancellor",
        "chancery",
        "commission",
        "committee",
        "confederation",
        "congress",
        "conservancy",
        "consortium",
        "constabulary",
        "consulate",
        "co-operative",
        "cooperative",
        "corporation",
        "council",
        "customs",
        "department",
        "directorate",
        "embassy",
        "exchequer",
        "executive",
        "federation",
        "forum",
        "foundation",
        "government",
        "health",
        "hospital",
        "inspectorate",
        "institute",
        "institution",
        "judiciary",
        "laboratories",
        "laboratory",
        "legislature",
        "library",
        "ministry",
        "municipal",
        "municipality",
        "museum",
        "observatory",
        "office",
        "ombudsman",
        "organisation",
        "organization",
        "panel",
        "parliament",
        "partnership",
        "police",
        "presidency",
        "program",
        "programme",
        "registrar",
        "registry",
        "regulator",
        "revenue",
        "secretariat",
        "senate",
        "society",
        "syndicate",
        "taskforce",
        "treasury",
        "tribunal",
        "university",
    }
)
_SINGLE_ORG_WORDS = frozenset({"eurostat", "europol", "government", "interpol", "parliament"})
_ORG_ACRONYMS = frozenset(
    {
        "BBC",
        "BMA",
        "BSI",
        "CDC",
        "CMA",
        "CQC",
        "DEFRA",
        "DHSC",
        "DWP",
        "EPA",
        "EU",
        "FAO",
        "FCA",
        "FCDO",
        "FDA",
        "GLA",
        "GMC",
        "HMRC",
        "HSE",
        "ICO",
        "IEC",
        "IEEE",
        "IETF",
        "ILO",
        "IMF",
        "IPCC",
        "ISO",
        "MHRA",
        "NAO",
        "NASA",
        "NATO",
        "NHS",
        "NICE",
        "NIH",
        "NIHR",
        "NMC",
        "OBR",
        "OECD",
        "ONS",
        "PHE",
        "SRA",
        "TFL",
        "UKHSA",
        "UKRI",
        "UN",
        "UNDP",
        "UNEP",
        "UNESCO",
        "UNHCR",
        "UNICEF",
        "WHO",
        "WMO",
        "WTO",
    }
)
_ORG_PREFIX_ACRONYMS = _ORG_ACRONYMS | frozenset({"HM", "H.M.", "UK", "U.K.", "U.N.", "US", "U.S."})
_UK_REGULATOR_RE = re.compile(r"^Of(?:[cgqstw][a-z]{1,6}|rail|S)$")
_ACRO_HYPHEN_RE = re.compile(r"^[A-Z]{2,5}-[A-Z][a-z][A-Za-z-]*$")
_PREFIX_ACRO_RE = re.compile(r"^(?:(?:UK|HM)[A-Z]{2,}|UN[BCDFGHJKLMNPQRSTVWXZ][A-Z]+)$")
_BANK_QUALIFIERS = frozenset(
    {
        "african",
        "asian",
        "central",
        "commercial",
        "development",
        "european",
        "federal",
        "inter-american",
        "international",
        "investment",
        "national",
        "reserve",
        "royal",
        "savings",
        "world",
    }
)
_COURT_QUALIFIERS = frozenset(
    {
        "administrative",
        "appeals",
        "appellate",
        "bankruptcy",
        "circuit",
        "constitutional",
        "county",
        "criminal",
        "crown",
        "district",
        "employment",
        "european",
        "family",
        "federal",
        "high",
        "international",
        "magistrates",
        "probate",
        "supreme",
        "tax",
        "uk",
    }
)
_SERVICE_QUALIFIERS = frozenset(
    {
        "ambulance",
        "border",
        "civil",
        "coastguard",
        "correctional",
        "crown",
        "diplomatic",
        "emergency",
        "employment",
        "fire",
        "foreign",
        "forest",
        "health",
        "immigration",
        "information",
        "internal",
        "meteorological",
        "national",
        "park",
        "postal",
        "prison",
        "probation",
        "prosecution",
        "public",
        "research",
        "revenue",
        "security",
        "social",
        "statistical",
        "weather",
        "wildlife",
    }
)
_BOARD_QUALIFIERS = frozenset(
    {
        "advisory",
        "audit",
        "aviation",
        "economic",
        "editorial",
        "education",
        "energy",
        "environment",
        "ethics",
        "executive",
        "federal",
        "financial",
        "governing",
        "health",
        "housing",
        "labor",
        "labour",
        "medical",
        "national",
        "nursing",
        "parole",
        "planning",
        "policy",
        "regulators",
        "regulatory",
        "review",
        "safety",
        "school",
        "standards",
        "transport",
        "water",
    }
)
_FUND_QUALIFIERS = frozenset(
    {
        "charitable",
        "climate",
        "development",
        "emergency",
        "european",
        "global",
        "international",
        "monetary",
        "national",
        "pension",
        "public",
        "research",
        "sovereign",
        "trust",
        "united",
    }
)
_SURVEY_QUALIFIERS = frozenset(
    {"british", "geological", "national", "ordnance", "public", "social", "statistical", "us"}
)
_TRUST_QUALIFIERS = frozenset(
    {
        "charitable",
        "civic",
        "conservation",
        "education",
        "foundation",
        "health",
        "hospital",
        "housing",
        "national",
        "nhs",
        "nuffield",
        "wellcome",
        "wildlife",
        "woodland",
    }
)
_UNION_QUALIFIERS = frozenset(
    {
        "african",
        "civil",
        "credit",
        "european",
        "international",
        "national",
        "postal",
        "student",
        "students",
        "trade",
        "workers",
    }
)
_OF_HEADWORDS = frozenset(
    {
        "bank",
        "board",
        "chamber",
        "chambers",
        "church",
        "city",
        "college",
        "company",
        "conference",
        "convention",
        "county",
        "court",
        "faculty",
        "fellows",
        "fellowship",
        "friends",
        "guild",
        "house",
        "houses",
        "kingdom",
        "league",
        "order",
        "principality",
        "province",
        "republic",
        "school",
        "secretary",
        "state",
        "states",
        "synod",
        "trust",
        "union",
    }
)
_CORP_SUFFIXES = frozenset({"corp", "gmbh", "inc", "llc", "llp", "ltd", "plc", "pty"})


def _is_org_acronym_token(token: str) -> bool:
    bare = token.strip(".,;:()[]{}\"'")
    if not bare or not bare.isascii() or "'" in bare or bare in _ROMAN_SUFFIXES:
        return False
    if bare in _ORG_ACRONYMS:
        return True
    if _ACRO_HYPHEN_RE.fullmatch(bare) is not None:
        return True
    if _PREFIX_ACRO_RE.fullmatch(bare) is not None:
        return True
    letters = [ch for ch in bare if ch.isalpha()]
    if len(letters) >= 3 and bare.isupper() and not any(ch in "AEIOUY" for ch in letters):
        return True
    return bare.isupper() and len(letters) >= 1 and any(ch.isdigit() or ch == "&" for ch in bare)


def _has_multiword_org_cue(raw_tokens: list[str], words: list[str]) -> bool:
    if len(words) < 2:
        return False
    if words[0] == "the":
        return True
    head_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
    if head_raw in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(head_raw):
        return True
    alpha_tokens = [
        tok.strip(".,;:()[]{}\"'") for tok in raw_tokens if any(c.isalpha() for c in tok)
    ]
    if (
        len(alpha_tokens) >= 2
        and all(tok.isascii() and tok.isupper() for tok in alpha_tokens)
        and not any(_is_initial(tok) for tok in raw_tokens)
        and any(tok in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(tok) for tok in alpha_tokens)
    ):
        return True
    if any(word in _ORG_WORDS for word in words):
        return True
    if any(word in _CORP_SUFFIXES for word in words[1:]):
        return True
    if len(words) >= 3 and "for" in words[1:-1]:
        return True
    for idx, word in enumerate(words[:-1]):
        if word in _OF_HEADWORDS and words[idx + 1] == "of":
            return True
    qualifier_pairs = (
        ("bank", _BANK_QUALIFIERS),
        ("court", _COURT_QUALIFIERS),
        ("service", _SERVICE_QUALIFIERS),
        ("board", _BOARD_QUALIFIERS),
        ("fund", _FUND_QUALIFIERS),
        ("survey", _SURVEY_QUALIFIERS),
        ("trust", _TRUST_QUALIFIERS),
        ("union", _UNION_QUALIFIERS),
    )
    for headword, qualifiers in qualifier_pairs:
        for idx, word in enumerate(words):
            if word == headword and idx > 0 and any(q in qualifiers for q in words[:idx]):
                return True
    return False


def is_organisation_name(value: str) -> bool:
    """True when an author string names a corporate or institutional body."""
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned or ";" in cleaned:
        return False
    folded = _fold_name(cleaned).casefold()
    if folded in _ORG_EXACT:
        return True
    if "," in cleaned:
        parts = [part.strip() for part in cleaned.split(",") if part.strip()]
        if len(parts) == 3 and is_generational_suffix(parts[2]):
            parts = parts[:2]
        if len(parts) == 2:
            given_core, _suffix = split_given_suffix(parts[1])
            after_tokens = given_core.split()
            if _is_initials_only(given_core) or (
                after_tokens
                and all(_is_personal_given_token(tok) for tok in after_tokens)
                and not is_organisation_name(parts[0])
            ):
                return False
    raw_tokens = cleaned.split()
    words = [re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", token).casefold() for token in raw_tokens]
    words = [w for w in words if w]
    if not words:
        return False
    if len(words) == 1:
        bare_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
        return (
            words[0] in _SINGLE_ORG_WORDS
            or _UK_REGULATOR_RE.fullmatch(bare_raw) is not None
            or _is_org_acronym_token(bare_raw)
        )
    return _has_multiword_org_cue(raw_tokens, words)


def split_natural_person_parts(value: str) -> tuple[str, str, str] | None:
    """Split a given-name-first personal name into ``(family, given, suffix)``, or ``None``.

    Returns ``None`` for single-word names, initials-only labels, organisations,
    and all-caps acronyms (such as ``UK DEFRA`` or ``IPCC WGI``).
    """
    cleaned = value.strip()
    if not cleaned or "," in cleaned or ";" in cleaned or is_organisation_name(cleaned):
        return None
    words = cleaned.split()
    if len(words) < 2 or all(_is_initial(word) for word in words):
        return None
    suffix = ""
    core_words = words
    if len(words) >= 3 and is_generational_suffix(words[-1]):
        suffix = words[-1]
        core_words = words[:-1]
    if len(core_words) < 2 or all(_is_initial(word) for word in core_words):
        return None
    start = surname_start_index(core_words)
    if start <= 0:
        return None
    given_words = core_words[:start]
    family_words = core_words[start:]
    if not all(_is_personal_given_token(word) for word in given_words):
        return None
    if any(ch.isdigit() or ch in "()[]" for word in family_words for ch in word):
        return None
    if family_words[-1].endswith("."):
        return None
    if all(_is_initial(word) for word in family_words) or is_generational_suffix(family_words[-1]):
        return None
    return " ".join(family_words), " ".join(given_words), suffix


def split_natural_person(value: str) -> tuple[str, str] | None:
    """Split a given-name-first personal name into ``(family, given)``, or ``None``.

    Returns ``None`` for single-word names, initials-only labels, organisations,
    and all-caps acronyms (such as ``UK DEFRA`` or ``IPCC WGI``).
    """
    parts = split_natural_person_parts(value)
    if parts is None:
        return None
    family, given, _suffix = parts
    return family, given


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
