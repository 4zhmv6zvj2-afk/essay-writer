"""Cite Them Right in-text citations and reference-list lines.

List lines come from the Harvard reference builder.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from importlib.resources import files
from typing import Any, Literal, Never

from docx import Document as make_document
from docx.document import Document as DocumentType
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from essay_writer.citations.cite_open import (
    normalize_author_string,
    normalize_personal_surname,
)
from essay_writer.citations.reference_line import (
    format_harvard_author,
    given_initials,
    reference_line,
)
from essay_writer.research.sources import is_organisation_name, split_natural_person

Form = Literal["parenthetical", "narrative"]
_STYLE = files("essay_writer.runtime").joinpath("cite-them-right.json")
_CONJUNCTION = re.compile(r"\s+(?:and|&)\s+", re.IGNORECASE)
_ET_AL = re.compile(r"(?:,\s*|\s+)et\s+al\.?\s*$", re.IGNORECASE)
_PAGE_LABEL = re.compile(r"^pp?\.\s*", re.IGNORECASE)
_YEAR_NUMBER = re.compile(r"(\d{4})")
_PARTICLES = frozenset(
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
        "di",
        "dos",
        "du",
        "ibn",
        "la",
        "le",
        "te",
        "ten",
        "ter",
        "van",
        "vom",
        "von",
        "zu",
        "zur",
    }
)


def load_style() -> dict[str, Any]:
    """Edition, source, and the labels that differ between universities."""
    loaded = json.loads(_STYLE.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("The citation style file is not an object.")
    return loaded


def in_text(
    markers: Sequence[Mapping[str, Any]],
    sources: Sequence[Mapping[str, Any]],
    cited_ids: Sequence[str] | None = None,
) -> str:
    """One citation. Several markers share one bracket, oldest first.

    Year letters come from the cited works. Pass those ids when the markers
    name only some of them. With no ids, the markers are the cited works.
    """
    if not markers:
        return ""
    style = load_style()
    pool = _index(sources)
    if cited_ids is None:
        cited = _selected([_record_id(marker) for marker in markers], pool, required=False)
    else:
        cited = _selected(cited_ids, pool, required=True)
    letters = _letters(cited, style)
    items = [_item(index, marker, pool, letters, style) for index, marker in enumerate(markers)]
    items.sort(key=lambda item: (_year_key(item.year), item.sort_name.casefold(), item.index))
    if len(items) == 1:
        item = items[0]
        return _render(item.form, item.name, item.year, item.page_bit)
    insides = [_inside(item.name, item.year, item.page_bit) for item in items]
    return "(" + str(style["citation_separator"]).join(insides) + ")"


def reference_list(cited_ids: Sequence[str], sources: Sequence[Mapping[str, Any]]) -> list[str]:
    """Cited works, A–Z, each line from the Harvard reference builder."""
    style = load_style()
    pool = _index(sources)
    chosen = _selected(cited_ids, pool, required=True)
    letters = _letters(chosen, style)
    ordered = sorted(chosen, key=lambda source: _list_key(source, style))
    lines: list[str] = []
    for source in ordered:
        prepared = dict(source)
        prepared["year"] = _with_letter(
            _base_year(source, style), letters.get(_record_id(source), "")
        )
        listed = _list_author(source, style)
        if listed:
            prepared["author"] = listed
            prepared.pop("authors", None)
        lines.append(reference_line(prepared))
    return lines


def word_field_document(
    marker: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    cited_ids: Sequence[str] | None = None,
) -> DocumentType:
    """One citation as a Word field. The shown text matches the citation."""
    shown = in_text([marker], sources, cited_ids)
    source_id, page = _record_id(marker), _clean(marker.get("page")) or ""
    document = make_document()
    paragraph = document.add_paragraph()
    _field(paragraph, f' CITATION "{source_id}" \\p "{page}" ', shown)
    return document


def word_control_document(
    marker: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    cited_ids: Sequence[str] | None = None,
) -> DocumentType:
    """One citation as a content control carrying the source id and page."""
    shown = in_text([marker], sources, cited_ids)
    source_id, page = _record_id(marker), _clean(marker.get("page")) or ""
    document = make_document()
    body = document.element.body
    for child in list(body):
        if child.tag == qn("w:p"):
            body.remove(child)
    control = OxmlElement("w:sdt")
    props = OxmlElement("w:sdtPr")
    tag = OxmlElement("w:tag")
    tag.set(qn("w:val"), f"source={source_id};page={page}")
    alias = OxmlElement("w:alias")
    alias.set(qn("w:val"), source_id)
    props.append(tag)
    props.append(alias)
    control.append(props)
    content = OxmlElement("w:sdtContent")
    paragraph = OxmlElement("w:p")
    paragraph.append(_text_run(shown))
    content.append(paragraph)
    control.append(content)
    section = body.find(qn("w:sectPr"))
    if section is None:
        body.append(control)
    else:
        section.addprevious(control)
    return document


class _Item:
    def __init__(
        self,
        index: int,
        form: Form,
        name: str,
        sort_name: str,
        year: str,
        page_bit: str,
    ) -> None:
        self.index = index
        self.form = form
        self.name = name
        self.sort_name = sort_name
        self.year = year
        self.page_bit = page_bit


def _item(
    index: int,
    marker: Mapping[str, Any],
    pool: dict[str, Mapping[str, Any]],
    letters: dict[str, str],
    style: Mapping[str, Any],
) -> _Item:
    ident = _record_id(marker)
    source = pool.get(ident)
    if source is None:
        raise ValueError(f"{ident} is not in the list.")
    year = _with_letter(_base_year(source, style), letters.get(ident, ""))
    return _Item(
        index,
        _form(marker),
        _cite_name(source, style),
        _sort_name(source),
        year,
        _page_bit(_page(marker), style),
    )


def _form(marker: Mapping[str, Any]) -> Form:
    raw = marker.get("form") or "parenthetical"
    if raw == "parenthetical":
        return "parenthetical"
    if raw == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def _render(form: Form, name: str, year: str, page_bit: str) -> str:
    inside = _inside(name, year, page_bit)
    if form == "parenthetical" or not name:
        return f"({inside})"
    if form == "narrative":
        if page_bit:
            return f"{name} ({year}, {page_bit})"
        return f"{name} ({year})"
    unexpected: Never = form
    raise ValueError(unexpected)


def _inside(name: str, year: str, page_bit: str) -> str:
    text = f"{name}, {year}" if name else year
    if page_bit:
        return f"{text}, {page_bit}"
    return text


def _is_plain_organisation(author: str) -> bool:
    """True when an unflagged author string is a whole-string organisation or multi-word acronym."""
    if not author or "," in author or ";" in author:
        return False
    if is_organisation_name(author):
        return True
    if _CONJUNCTION.search(author) or _ET_AL.search(author):
        return False
    words = author.split()
    return len(words) >= 2 and not _initials_only(author) and split_natural_person(author) is None


def _cite_name(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    structured = _structured_families(source)
    raw_author = _clean(source.get("author")) or ""
    if (
        not structured
        and raw_author
        and (source.get("organisation") is True or _is_plain_organisation(raw_author))
    ):
        return raw_author
    author = raw_author
    if not structured and author:
        author = normalize_author_string(author)
    if not structured and author and _ET_AL.search(author):
        names = _family_names(_ET_AL.sub("", author))
        first = names[0] if names else author
        return f"{first} {style['et_al_label']}"
    names = structured if structured else _family_names(author)
    if not names:
        return author or _clean(source.get("title")) or ""
    if (structured and _structured_has_et_al(source)) or len(names) >= int(style["et_al_from"]):
        return f"{names[0]} {style['et_al_label']}"
    if len(names) == 1:
        return names[0]
    joiner = f" {style['author_and']} "
    if len(names) == 2:
        return joiner.join(names)
    return str(style["author_comma"]).join(names[:-1]) + joiner + names[-1]


def _sort_name(source: Mapping[str, Any]) -> str:
    structured = _structured_families(source)
    raw_author = _clean(source.get("author")) or ""
    if (
        not structured
        and raw_author
        and (source.get("organisation") is True or _is_plain_organisation(raw_author))
    ):
        return raw_author
    if not structured and source.get("organisation") is True:
        return _clean(source.get("title")) or ""
    author = _ET_AL.sub("", normalize_author_string(raw_author)).strip()
    names = structured if structured else _family_names(author)
    if names:
        return names[0]
    return _clean(source.get("title")) or ""


def _family_names(author: str) -> list[str]:
    return _parse_authors(author.strip())


def _structured_has_et_al(source: Mapping[str, Any]) -> bool:
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return False
    for record in records:
        if isinstance(record, Mapping) and record.get("et_al") is True:
            return True
        if isinstance(record, str) and _ET_AL.search(record.strip()) is not None:
            return True
    return False


def _structured_families(source: Mapping[str, Any]) -> list[str] | None:
    """One family name per structured author, when a list is provided."""
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return None
    names: list[str] = []
    for record in records:
        if isinstance(record, str):
            cleaned = _ET_AL.sub("", record.strip()).strip()
            name = _one_author(normalize_author_string(cleaned)) if cleaned else ""
        elif isinstance(record, Mapping):
            name = _structured_name(record)
        else:
            continue
        if name:
            names.append(name)
    return names


def _structured_name(record: Mapping[str, Any]) -> str:
    organisation = record.get("organisation")
    if isinstance(organisation, str) and organisation.strip():
        return organisation.strip()
    family = _clean(record.get("family")) or ""
    if family and _clean(record.get("given")):
        return normalize_personal_surname(family)
    return family


def _given_initials(given: str) -> str:
    """Initials for a given-name string, preserving hyphenated initials."""
    return given_initials(given)


def _join_authors(parts: Sequence[str], style: Mapping[str, Any] | None = None) -> str:
    """Join formatted authors with commas and a final conjunction."""
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    and_word = str(style["author_and"]) if style is not None else "and"
    comma = str(style["author_comma"]) if style is not None else ", "
    if len(parts) == 2:
        return f"{parts[0]} {and_word} {parts[1]}"
    return comma.join(parts[:-1]) + f" {and_word} " + parts[-1]


def _list_author(source: Mapping[str, Any], style: Mapping[str, Any] | None = None) -> str:
    """Author text for the reference list when a structured list is stored."""
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return ""
    parts: list[str] = []
    has_et_al = False
    for record in records:
        if isinstance(record, str):
            raw = record.strip()
            if _ET_AL.search(raw) is not None:
                has_et_al = True
                raw = _ET_AL.sub("", raw).strip()
            piece = format_harvard_author(raw) if raw else ""
        elif isinstance(record, Mapping):
            if record.get("et_al") is True:
                has_et_al = True
            piece = _record_text(record)
        else:
            continue
        if piece:
            parts.append(piece)
    joined = _join_authors(parts, style)
    if has_et_al and joined:
        label = str(style["et_al_label"]) if style is not None else "et al."
        return f"{joined} {label}"
    return joined


def _record_text(record: Mapping[str, Any]) -> str:
    organisation = record.get("organisation")
    if isinstance(organisation, str) and organisation.strip():
        return organisation.strip()
    family = _clean(record.get("family"))
    given = _clean(record.get("given"))
    if given and family:
        family = normalize_personal_surname(family)
        initials = _given_initials(given)
        return f"{family}, {initials}" if initials else family
    return family or ""


def _normalize_person_string(text: str) -> str:
    cleaned = text.strip()
    if not cleaned or _CONJUNCTION.search(cleaned) or ";" in cleaned or cleaned.count(",") != 1:
        return cleaned
    family, given = (part.strip() for part in cleaned.split(",", 1))
    if family and given:
        return f"{given} {family}"
    return cleaned


def _identity_author(source: Mapping[str, Any]) -> str:
    """Author identity key text so structured and string forms match for lettering."""
    records = source.get("authors")
    if isinstance(records, (list, tuple)) and records:
        parts: list[str] = []
        has_et_al = False
        for record in records:
            if isinstance(record, str):
                raw = record.strip()
                if _ET_AL.search(raw) is not None:
                    has_et_al = True
                    raw = _ET_AL.sub("", raw).strip()
                piece = _normalize_person_string(normalize_author_string(raw)) if raw else ""
            elif isinstance(record, Mapping):
                if record.get("et_al") is True:
                    has_et_al = True
                organisation = record.get("organisation")
                if isinstance(organisation, str) and organisation.strip():
                    piece = organisation.strip()
                else:
                    family = _clean(record.get("family"))
                    given = _clean(record.get("given"))
                    if given and family:
                        family = normalize_personal_surname(family)
                    piece = f"{given} {family}" if given and family else (family or "")
            else:
                continue
            if piece:
                parts.append(piece)
        joined = " and ".join(parts)
        return f"{joined} et al." if has_et_al and joined else joined
    author = _clean(source.get("author")) or ""
    if author:
        author = normalize_author_string(author, organisation=source.get("organisation") is True)
        if _ET_AL.search(author) is not None:
            head = _ET_AL.sub("", author).strip()
            return f"{_normalize_person_string(head)} et al." if head else ""
    return _normalize_person_string(author) if author else ""


def _parse_authors(text: str) -> list[str]:
    if not text:
        return []
    if ";" in text:
        return [_one_author(part) for part in text.split(";") if part.strip()]
    split = _final_conjunction(text)
    if split is not None:
        left, right = split
        if "," in right:
            return _inverted_pairs(left) + [_inverted_family(right)]
        return _authors_before_plain_final(left) + [_one_author(right)]
    return _comma_only(text)


def _final_conjunction(text: str) -> tuple[str, str] | None:
    found = list(_CONJUNCTION.finditer(text))
    if not found:
        return None
    last = found[-1]
    return text[: last.start()].strip(), text[last.end() :].strip()


def _authors_before_plain_final(left: str) -> list[str]:
    if not left:
        return []
    if _final_conjunction(left) is not None:
        return _parse_authors(left)
    return [_one_author(part) for part in _comma_parts(left)]


def _inverted_pairs(text: str) -> list[str]:
    """Family names from inverted authors written before the final conjunction."""
    parts = _comma_parts(text)
    if not parts:
        return []
    if len(parts) == 1:
        return [_one_author(parts[0])]
    paired = len(parts) - (len(parts) % 2)
    names = [parts[index] for index in range(0, paired, 2)]
    if len(parts) % 2 == 1:
        names.append(_one_author(parts[-1]))
    return names


def _inverted_family(text: str) -> str:
    parts = _comma_parts(text)
    if not parts:
        return ""
    return parts[0]


def _comma_only(text: str) -> list[str]:
    parts = _comma_parts(text)
    if not parts:
        return []
    if len(parts) == 1:
        return [_one_author(parts[0])]
    if len(parts) == 2:
        if _multi_word(parts[0]) and _multi_word(parts[1]):
            return [_natural_family(parts[0]), _natural_family(parts[1])]
        return [parts[0]]
    if (
        len(parts) >= 4
        and len(parts) % 2 == 0
        and all(_initials_only(parts[index]) for index in range(1, len(parts), 2))
    ):
        return [parts[index] for index in range(0, len(parts), 2)]
    return [_one_author(part) for part in parts]


def _comma_parts(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _one_author(text: str) -> str:
    """Family name of one author. An initials-only author stays as written."""
    text = text.strip()
    if _initials_only(text):
        return text
    if "," in text:
        return _comma_parts(text)[0]
    return _natural_family(text)


def _multi_word(part: str) -> bool:
    return len(part.split()) >= 2 and not _initials_only(part)


def _natural_family(part: str) -> str:
    kept = [word for word in part.split() if not _initial_token(word)]
    start = len(kept) - 1
    while start > 0 and _is_particle(kept[start - 1]):
        start -= 1
    return " ".join(kept[start:])


def _is_particle(word: str) -> bool:
    bare = word.rstrip(".")
    return bare == bare.casefold() and bare.casefold() in _PARTICLES


def _initials_only(part: str) -> bool:
    words = part.split()
    return bool(words) and all(_initial_token(word) for word in words)


_INITIAL_SEP = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")


def _initial_token(token: str) -> bool:
    if not token.endswith("."):
        return False
    letters = [piece for piece in _INITIAL_SEP.split(token) if piece]
    return bool(letters) and all(len(piece) == 1 and piece.isalpha() for piece in letters)


def _letters(sources: Sequence[Mapping[str, Any]], style: Mapping[str, Any]) -> dict[str, str]:
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for source in sources:
        ident = _record_id(source)
        if not ident:
            continue
        title = (_clean(source.get("title")) or "").casefold()
        key = (_author_key(source), _base_year(source, style))
        groups.setdefault(key, []).append((title, ident))
    letters: dict[str, str] = {}
    for rows in groups.values():
        seen: list[str] = []
        for _title, ident in sorted(rows):
            if ident not in seen:
                seen.append(ident)
        if len(seen) < 2:
            continue
        for index, ident in enumerate(seen):
            letters[ident] = _letter(index)
    return letters


def _letter(index: int) -> str:
    if 0 <= index < 26:
        return chr(ord("a") + index)
    raise ValueError("Too many works share this author and year.")


def _author_key(source: Mapping[str, Any]) -> str:
    organisation = _organisation_name(source)
    if organisation:
        return "org:" + organisation.casefold()
    identity = _identity_author(source)
    if identity:
        return "person:" + identity.casefold()
    return "title:" + (_clean(source.get("title")) or "").casefold()


def _organisation_name(source: Mapping[str, Any]) -> str:
    """The organisation name when every stored author is an organisation."""
    records = source.get("authors")
    if isinstance(records, (list, tuple)) and records:
        names: list[str] = []
        for record in records:
            if isinstance(record, str):
                if record.strip():
                    return ""
                continue
            if not isinstance(record, Mapping):
                continue
            organisation = record.get("organisation")
            if isinstance(organisation, str) and organisation.strip():
                names.append(organisation.strip())
                continue
            if _clean(record.get("family")) or _clean(record.get("given")):
                return ""
        if names:
            return _join_authors(names)
    raw_author = _clean(source.get("author")) or ""
    if source.get("organisation") is True or _is_plain_organisation(raw_author):
        return raw_author
    return ""


def _base_year(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    return _clean(source.get("year")) or str(style["missing_year"])


def _with_letter(year: str, letter: str) -> str:
    if not letter:
        return year
    if re.fullmatch(r"\d{4}", year):
        return f"{year}{letter}"
    return f"{year} {letter}"


def _year_key(year: str) -> tuple[int, str]:
    match = _YEAR_NUMBER.match(year)
    if match:
        return (int(match.group(1)), year)
    return (10**9, year.casefold())


def _list_key(
    source: Mapping[str, Any], style: Mapping[str, Any]
) -> tuple[str, tuple[int, str], str, str]:
    return (
        _sort_name(source).casefold(),
        _year_key(_base_year(source, style)),
        (_clean(source.get("title")) or "").casefold(),
        _record_id(source),
    )


def _page(marker: Mapping[str, Any]) -> str:
    text = _clean(marker.get("page")) or ""
    return _PAGE_LABEL.sub("", text)


def _page_bit(page: str, style: Mapping[str, Any]) -> str:
    if not page:
        return ""
    label = style["page_range"] if re.search(r"[-–—,]", page) else style["page_single"]
    return f"{label} {page}"


def _index(sources: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    found: dict[str, Mapping[str, Any]] = {}
    for source in sources:
        ident = _record_id(source)
        if ident and ident not in found:
            found[ident] = source
    return found


def _record_id(record: Mapping[str, Any]) -> str:
    for key in ("source_id", "id"):
        ident = _clean(record.get(key))
        if ident:
            return ident
    return ""


def _selected(
    ids: Sequence[str],
    pool: dict[str, Mapping[str, Any]],
    *,
    required: bool,
) -> list[Mapping[str, Any]]:
    chosen: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for ident in ids:
        if not ident or ident in seen:
            continue
        source = pool.get(ident)
        if source is None:
            if required:
                raise ValueError(f"{ident} is not in the list.")
            continue
        seen.add(ident)
        chosen.append(source)
    return chosen


def _clean(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text or None


def _field(paragraph: Any, instruction: str, shown: str) -> None:
    _append(paragraph, _fld("begin"))
    text = OxmlElement("w:instrText")
    text.set(qn("xml:space"), "preserve")
    text.text = instruction
    _append(paragraph, text)
    _append(paragraph, _fld("separate"))
    paragraph.add_run(shown)
    _append(paragraph, _fld("end"))


def _fld(kind: str) -> Any:
    element = OxmlElement("w:fldChar")
    element.set(qn("w:fldCharType"), kind)
    return element


def _append(paragraph: Any, element: Any) -> None:
    run = paragraph.add_run()
    run._r.append(element)


def _text_run(shown: str) -> Any:
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.set(qn("xml:space"), "preserve")
    text.text = shown
    run.append(text)
    return run
