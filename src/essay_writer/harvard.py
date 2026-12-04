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

from essay_writer.harvard_4a import harvard_4a_line

Form = Literal["parenthetical", "narrative"]
_STYLE = files("essay_writer.runtime").joinpath("cite-them-right.json")
_AND = re.compile(r"\s+and\s+", re.IGNORECASE)
_ET_AL = re.compile(r"\s+et al\.?\s*$", re.IGNORECASE)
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
        lines.append(harvard_4a_line(prepared))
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


def _cite_name(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    if source.get("organisation") is True:
        author = _clean(source.get("author"))
        if author:
            return author
    author = _clean(source.get("author")) or ""
    if not author:
        return _clean(source.get("title")) or ""
    if _ET_AL.search(author):
        names = _family_names(_ET_AL.sub("", author))
        first = names[0] if names else author
        return f"{first} {style['et_al_label']}"
    names = _family_names(author)
    if not names:
        return author
    if len(names) >= int(style["et_al_from"]):
        return f"{names[0]} {style['et_al_label']}"
    if len(names) == 1:
        return names[0]
    joiner = f" {style['author_and']} "
    if len(names) == 2:
        return joiner.join(names)
    return str(style["author_comma"]).join(names[:-1]) + joiner + names[-1]


def _sort_name(source: Mapping[str, Any]) -> str:
    if source.get("organisation") is True:
        return _clean(source.get("author")) or _clean(source.get("title")) or ""
    names = _family_names(_clean(source.get("author")) or "")
    if names:
        return names[0]
    return _clean(source.get("title")) or ""


def _family_names(author: str) -> list[str]:
    chunks = [piece.strip() for piece in _AND.split(author.strip()) if piece.strip()]
    if _surname_list(chunks):
        names: list[str] = []
        for chunk in chunks:
            for part in [piece.strip() for piece in chunk.split(",") if piece.strip()]:
                if not _initials_only(part):
                    names.append(_natural_family(part))
        return [name for name in names if name]
    names = []
    for chunk in chunks:
        if "," in chunk:
            names.extend(_inverted_families(chunk))
        elif not _initials_only(chunk):
            names.append(_natural_family(chunk))
    return [name for name in names if name]


def _surname_list(chunks: list[str]) -> bool:
    """Commas separate surnames when one of the names is only a family name."""
    return any("," not in chunk and " " not in chunk for chunk in chunks)


def _inverted_families(chunk: str) -> list[str]:
    """Family names from one comma-separated chunk.

    An even number of names, with no initials, is a run of inverted pairs.
    The first part of each pair is the family name. Initials stay with the
    surname before them. Any other list is one family name per part.
    """
    parts = [piece.strip() for piece in chunk.split(",") if piece.strip()]
    if parts and not any(_initials_only(part) for part in parts) and len(parts) % 2 == 0:
        return [parts[index] for index in range(0, len(parts), 2)]
    names: list[str] = []
    index = 0
    while index < len(parts):
        if _initials_only(parts[index]):
            index += 1
            continue
        family = parts[index]
        index += 1
        while index < len(parts) and _initials_only(parts[index]):
            index += 1
        names.append(family)
    return names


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


def _initial_token(token: str) -> bool:
    if len(token) == 2 and token[0].isalpha() and token.endswith("."):
        return True
    letters = [piece for piece in token.split(".") if piece]
    return bool(token.endswith(".") and letters) and all(
        len(piece) == 1 and piece.isalpha() for piece in letters
    )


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
    if source.get("organisation") is True:
        return "org:" + (_clean(source.get("author")) or "").casefold()
    author = _clean(source.get("author")) or ""
    if author:
        return "person:" + author.casefold()
    return "title:" + (_clean(source.get("title")) or "").casefold()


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
