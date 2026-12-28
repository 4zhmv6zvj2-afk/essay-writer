"""Problem 2 Harvard author lookup, sort-name, lead-surname, and citation-coverage helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.coerce import MAX_CONTRIBUTOR_COUNT, normalize_handle, normalize_source_type
from camp_cite.model import SourceType
from camp_cite.names import (
    ET_AL_TAIL as _ET_AL,
)
from camp_cite.names import (
    author_year_present,
    fold_name,
    is_generational_suffix,
    is_organisation_name,
    normalize_surname_case,
    split_natural_person,
    strip_trailing_editor_paren,
    surname,
    surname_start_index,
)
from camp_cite.styles.harvard_ctr._author_text import (
    _CONJUNCTION,
    _INITIAL_SEP,
    _parse_inverted_sequence,
    clean_str,
    clean_text,
    is_ctr_film_or_tv_title_led,
    normalize_author,
    normalize_role_ctr,
)

__all__ = [
    "clean_str",
    "clean_text",
    "is_ctr_film_or_tv_title_led",
    "lead_surname",
    "line_covers_cite",
    "normalize_author",
    "sort_name",
]

_CHAPTER_TYPES = frozenset({"chapter", "book-chapter", "incollection"})
_PERIODICAL_TYPES = frozenset(
    {
        "article-journal",
        "journal-article",
        "article-newspaper",
        "newspaper",
        "article-magazine",
        "magazine",
    }
)
_CITE_TOKEN = re.compile(r"(.+),\s*(\d{4}[a-z]?)\Z", re.IGNORECASE)
_TOKEN_ET_AL = re.compile(r"(?<!\s)\s++(?:et\.?\s++al\.?|and\s++others)\Z", re.IGNORECASE)
_SINGLE_TRAILING_AUTHOR_PAREN = re.compile(
    r"\(\s*+(?:[Ee][Dd][Ss]?\.?|[A-Z][A-Z0-9&.\-]{1,15})\s*+\)"
)
_SENTENCE_BREAK = re.compile(r"^.*\b(?!(?:Dr|Mr|Mrs|Ms|Prof|St)\b)[A-Za-zÀ-ÖØ-öø-ÿ]{2,}\.\s+")


def _dotted_initial_token(token: str) -> bool:
    if not token.endswith("."):
        return False
    letters = [piece for piece in _INITIAL_SEP.split(token) if piece]
    return bool(letters) and all(len(piece) == 1 and piece.isalpha() for piece in letters)


def _initials_only(part: str) -> bool:
    words = part.split()
    return bool(words) and all(_dotted_initial_token(word) for word in words)


def _natural_family(part: str) -> str:
    raw_words = part.split()
    had_leading_initials = bool(raw_words) and _dotted_initial_token(raw_words[0])
    kept = [word for word in raw_words if not _dotted_initial_token(word)]
    while len(kept) > 1 and is_generational_suffix(kept[-1]):
        kept.pop()
    if not kept:
        return ""
    start = surname_start_index(kept, has_leading_given=had_leading_initials)
    return " ".join(kept[start:])


def _comma_parts(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _one_author(text: str) -> str:
    text = text.strip()
    if _initials_only(text):
        return text
    if "," in text:
        return _comma_parts(text)[0]
    return _natural_family(text)


def _multi_word(part: str) -> bool:
    return len(part.split()) >= 2 and not _initials_only(part)


def _parse_before_plain_final(left: str) -> list[str]:
    if not left:
        return []
    parts = _comma_parts(left)
    inv = _parse_inverted_sequence(parts, allow_given_words=(len(parts) <= 3))
    if inv is not None and any(suf for _fam, _given, suf in inv):
        return [fam for fam, _given, _suf in inv]
    return [_one_author(part) for part in parts]


def _inverted_pairs(text: str) -> list[str]:
    parts = _comma_parts(text)
    if not parts:
        return []
    if len(parts) == 1:
        return [_one_author(parts[0])]
    inv = _parse_inverted_sequence(parts, allow_given_words=(len(parts) <= 3))
    if inv is not None:
        return [fam for fam, _given, _suf in inv]
    names: list[str] = []
    idx = 0
    while idx < len(parts):
        if idx + 1 < len(parts):
            names.append(parts[idx])
            if idx + 2 < len(parts) and is_generational_suffix(parts[idx + 2]):
                idx += 3
            else:
                idx += 2
            continue
        if names and is_generational_suffix(parts[idx]):
            break
        names.append(_one_author(parts[idx]))
        idx += 1
    return names


def _inverted_family(text: str) -> str:
    parts = _comma_parts(text)
    return parts[0] if parts else ""


def _comma_only(text: str) -> list[str]:
    parts = _comma_parts(text)
    if not parts:
        return []
    if len(parts) == 1:
        return [_one_author(parts[0])]
    inv = _parse_inverted_sequence(parts, allow_given_words=(len(parts) <= 3))
    if inv is not None:
        return [fam for fam, _given, _suf in inv]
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


def _parse_authors(text: str) -> list[str]:
    stripped = _ET_AL.sub("", text.strip()).strip()
    stripped = strip_trailing_editor_paren(stripped)
    if not stripped:
        return []
    if ";" in stripped:
        return [_one_author(part) for part in stripped.split(";") if part.strip()][
            :MAX_CONTRIBUTOR_COUNT
        ]
    matches = list(_CONJUNCTION.finditer(stripped))
    if not matches:
        return _comma_only(stripped)[:MAX_CONTRIBUTOR_COUNT]
    last_right = stripped[matches[-1].end() :].strip()
    if "," in last_right:
        left = stripped[: matches[-1].start()].strip()
        return (_inverted_pairs(left) + [_inverted_family(last_right)])[:MAX_CONTRIBUTOR_COUNT]
    tail_reversed: list[str] = [_one_author(last_right)]
    left_end = matches[-1].start()
    for match in reversed(matches[:-1]):
        if len(tail_reversed) >= MAX_CONTRIBUTOR_COUNT:
            return list(reversed(tail_reversed))
        seg = stripped[match.end() : left_end].strip()
        if "," in seg:
            tail_reversed.append(_inverted_family(seg))
            left = stripped[: match.start()].strip()
            return (_inverted_pairs(left) + list(reversed(tail_reversed)))[:MAX_CONTRIBUTOR_COUNT]
        tail_reversed.append(_one_author(seg))
        left_end = match.start()
    left = stripped[:left_end].strip()
    head_names = _parse_before_plain_final(left) if left else []
    return (head_names + list(reversed(tail_reversed)))[:MAX_CONTRIBUTOR_COUNT]


def _is_plain_organisation(author: str) -> bool:
    if not author or ";" in author:
        return False
    cleaned = strip_trailing_editor_paren(author)
    if not cleaned:
        return False
    if is_organisation_name(cleaned):
        return True
    if "," in cleaned or _CONJUNCTION.search(cleaned) or _ET_AL.search(cleaned):
        return False
    words = cleaned.split()
    return len(words) >= 2 and not _initials_only(cleaned) and split_natural_person(cleaned) is None


def _structured_name(record: Mapping[str, Any]) -> str:
    organisation = record.get("organisation")
    if isinstance(organisation, str) and organisation.strip():
        return organisation.strip()
    family = clean_text(record.get("family")) or ""
    if family and clean_text(record.get("given")):
        return normalize_surname_case(family)
    return family


def _structured_families(source: Mapping[str, Any]) -> list[str] | None:
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return None
    names: list[str] = []
    for record in records:
        if isinstance(record, str):
            cleaned = _ET_AL.sub("", record.strip()).strip()
            name = _one_author(normalize_author(cleaned)) if cleaned else ""
        elif isinstance(record, Mapping):
            name = _structured_name(record)
        else:
            continue
        if name:
            names.append(name)
    return names


def _standalone_editor_source(source: Mapping[str, Any]) -> dict[str, Any] | None:
    if _structured_families(source) or clean_text(source.get("author")):
        return None
    if clean_text(source.get("container")):
        return None
    if clean_str(source.get("type")).casefold() in _CHAPTER_TYPES:
        return None
    raw_editors = source.get("editors")
    if isinstance(raw_editors, (list, tuple)) and raw_editors:
        return {**source, "authors": raw_editors}
    raw_editor = clean_text(source.get("editor"))
    if raw_editor:
        return {**source, "author": raw_editor}
    return None


def _effective_av_or_social_source(source: Mapping[str, Any]) -> Mapping[str, Any]:
    raw_type = (clean_str(source.get("source_type")) or clean_str(source.get("type"))).casefold()
    stype = normalize_source_type(raw_type)
    if stype == SourceType.AUDIOVISUAL and not is_ctr_film_or_tv_title_led(source):
        if not _structured_families(source) and not clean_text(source.get("author")):
            other = source.get("other_contributors")
            if isinstance(other, (list, tuple)) and other:
                promoted = [
                    item
                    for item in other
                    if not (
                        isinstance(item, Mapping)
                        and normalize_role_ctr(item.get("role")) == "executive_producer"
                    )
                ]
                chosen = promoted or list(other)
                if chosen:
                    return {**source, "authors": chosen}
    return source


def _is_anonymous_periodical(source: Mapping[str, Any]) -> bool:
    if _structured_families(source) or clean_text(source.get("author")):
        return False
    if not clean_text(source.get("container")):
        return False
    return clean_str(source.get("type")).casefold() in _PERIODICAL_TYPES


def _special_sort_label(
    source: Mapping[str, Any],
) -> tuple[SourceType, str | None, Mapping[str, Any]]:
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        label = clean_text(source.get("title")) or clean_text(source.get("legal_citation")) or ""
        return (stype, label, source)
    if is_ctr_film_or_tv_title_led(source):
        label = clean_text(source.get("title")) or clean_text(source.get("container")) or ""
        return (stype, label, source)
    effective = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(effective)
    if ed_view is not None:
        effective = ed_view
    if _is_anonymous_periodical(effective):
        return (stype, clean_text(effective.get("container")) or "", effective)
    return (stype, None, effective)


def sort_name(source: Mapping[str, Any]) -> str:
    """Lead author or title sort key for alphabetical ordering."""
    stype, special_label, source = _special_sort_label(source)
    if special_label is not None:
        return special_label
    structured = _structured_families(source)
    raw_author = clean_text(source.get("author")) or ""
    if (
        not structured
        and raw_author
        and (source.get("organisation") is True or _is_plain_organisation(raw_author))
    ):
        return raw_author
    if not structured and source.get("organisation") is True:
        return clean_text(source.get("title")) or ""
    author = _ET_AL.sub("", normalize_author(raw_author)).strip()
    names = structured if structured else _parse_authors(author)
    if names:
        return names[0]
    if stype == SourceType.SOCIAL_MEDIA:
        handle = normalize_handle(clean_str(source.get("handle")))
        if handle:
            return handle.lstrip("@")
    return clean_text(source.get("title")) or ""


def lead_surname(author: str) -> str:
    """Lead author's surname, preserving single-author and inverted 'Surname, Initials' behavior."""
    if not author:
        return ""
    cleaned = _ET_AL.sub("", author.strip()).strip()
    if cleaned.endswith(")"):
        candidate = cleaned
        while candidate.endswith(")"):
            open_idx = candidate.rfind("(")
            if open_idx < 0:
                break
            if _SINGLE_TRAILING_AUTHOR_PAREN.fullmatch(candidate[open_idx:]) is None:
                break
            updated = candidate[:open_idx].rstrip()
            if not updated:
                break
            candidate = updated
        cleaned = candidate
    if not cleaned:
        return ""
    if "," in cleaned:
        return surname(cleaned)
    first = _CONJUNCTION.split(cleaned, maxsplit=1)[0].strip()
    return surname(first)


def _line_names_surname(line: str, target_surname: str) -> bool:
    needle = fold_name(str(target_surname)).casefold().strip()
    if not needle:
        return False
    author_zone = fold_name(line).casefold().split("(", 1)[0]
    return re.search(rf"\b{re.escape(needle)}\b", author_zone) is not None


def _cite_display(token: str) -> str | None:
    match = _CITE_TOKEN.fullmatch(token.strip())
    if match is None:
        return None
    name = _TOKEN_ET_AL.sub("", match.group(1)).strip()
    year = match.group(2)
    if not name or not year:
        return None
    return f"({name}, {year})"


def line_covers_cite(line: str, token: str) -> bool:
    """True when one reference line covers an ``Author, YYYY`` citation token."""
    shown = _cite_display(token)
    if shown is None:
        return True
    inner = shown[1:-1]
    name, _, year = inner.rpartition(", ")
    name = _SENTENCE_BREAK.sub("", name).strip() or name
    first = _CONJUNCTION.split(name)[0].strip()
    first = first.split(",")[0].strip()
    lead = first.split()[-1].rstrip(".") if first else ""
    if not lead or not year:
        return True
    if not _line_names_surname(line, lead):
        return False
    return author_year_present(line, lead, year)
