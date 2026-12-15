"""Single author normalization, parsing, initials, and Harvard author formatting engine.

Builds directly on the pure leaf author primitives in ``essay_writer.research.sources``
with zero duplicated particle tables, surname-casing regexes, or person-splitting logic.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from essay_writer.citations.textutil import fold_name
from essay_writer.research.sources import (
    AUTHOR_PARTICLES as PARTICLES,
)
from essay_writer.research.sources import (
    ET_AL_TAIL as _ET_AL,
)
from essay_writer.research.sources import (
    author_year_present,
    is_all_caps_surname_word,
    is_organisation_name,
    is_surname_particle,
    normalize_surname_case,
    split_natural_person,
    surname,
    title_caps_surname_word,
)

__all__ = [
    "PARTICLES",
    "accepted_author_variants",
    "author_identity_key",
    "cite_name",
    "clean_str",
    "clean_text",
    "format_harvard_author",
    "given_initials",
    "join_authors",
    "lead_surname",
    "line_covers_cite",
    "line_names_surname",
    "normalize_author",
    "parse_authors",
    "sort_name",
    "structured_author_text",
]

_CONJUNCTION = re.compile(r"\s+(?:and|&)\s+", re.IGNORECASE)
_CONJUNCTION_CAPTURE = re.compile(r"(\s+(?:and|&)\s+)", re.IGNORECASE)
_HYPHEN_CHARS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-"})
_INITIAL_SEP = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")
_CITE_TOKEN = re.compile(r"(.+),\s*(\d{4}[a-z]?)\Z", re.IGNORECASE)
_TOKEN_ET_AL = re.compile(r"\s+(?:et\.?\s+al\.?|and\s+others)\Z", re.IGNORECASE)
_TRAILING_ED_PAREN = re.compile(r"(?:\s*\(\s*eds?\.?\s*\))+\s*$", re.IGNORECASE)
_TRAILING_AUTHOR_PAREN = re.compile(
    r"(?:\s*(?:\(\s*(?:[Ee][Dd][Ss]?\.?)\s*\)|\(\s*[A-Z][A-Z0-9&.\-]{1,15}\s*\)))+\s*$"
)
_SENTENCE_BREAK = re.compile(r"^.*\b(?!(?:Dr|Mr|Mrs|Ms|Prof|St)\b)[A-Za-zÀ-ÖØ-öø-ÿ]{2,}\.\s+")


def clean_text(value: object) -> str | None:
    """Clean a scalar metadata field into a stripped string or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text or None


def clean_str(value: object) -> str:
    """Clean a scalar metadata field into a stripped string (empty when absent)."""
    return clean_text(value) or ""


def _is_loose_initial_token(token: str) -> bool:
    if not token:
        return False
    pieces = [piece for piece in _INITIAL_SEP.split(token) if piece]
    if not pieces:
        return False
    if "." not in token and len(token) > 1:
        return False
    return all(len(piece) == 1 and piece.isalpha() for piece in pieces)


def _is_loose_initial_part(text: str) -> bool:
    words = text.split()
    return bool(words) and all(_is_loose_initial_token(word) for word in words)


def _is_personal_given_token(token: str) -> bool:
    if _is_loose_initial_token(token):
        return True
    return any(ch.islower() for ch in token)


def _multi_word_natural(part: str) -> bool:
    return len(part.split()) >= 2 and not _is_loose_initial_part(part)


def _normalize_natural_person(chunk: str) -> str:
    stripped = chunk.strip()
    if not stripped or is_organisation_name(stripped):
        return chunk
    words = stripped.split()
    if len(words) < 2:
        return chunk
    start = len(words)
    while start > 0 and is_all_caps_surname_word(words[start - 1]):
        start -= 1
    if start == len(words) or start == 0:
        return chunk
    if not all(_is_personal_given_token(word) for word in words[:start]):
        return chunk
    normalized = words[:start] + [title_caps_surname_word(word) for word in words[start:]]
    return " ".join(normalized)


def _normalize_inverted_chunk(chunk: str) -> str:
    stripped = chunk.strip()
    if not stripped or is_organisation_name(stripped):
        return chunk
    trailing_comma = stripped.endswith(",")
    body = stripped[:-1].rstrip() if trailing_comma else stripped
    parts = [part.strip() for part in body.split(",") if part.strip()]
    if not parts:
        return chunk
    if len(parts) == 1:
        result = _normalize_natural_person(parts[0])
    elif len(parts) == 2:
        if _multi_word_natural(parts[0]) and _multi_word_natural(parts[1]):
            result = ", ".join(_normalize_natural_person(part) for part in parts)
        elif (
            not is_organisation_name(parts[0])
            and not is_organisation_name(parts[1])
            and (
                _is_loose_initial_part(parts[1])
                or all(_is_personal_given_token(tok) for tok in parts[1].split())
            )
        ):
            result = f"{normalize_surname_case(parts[0])}, {parts[1]}"
        else:
            return chunk
    elif (
        len(parts) >= 4
        and len(parts) % 2 == 0
        and all(_is_loose_initial_part(parts[index]) for index in range(1, len(parts), 2))
    ):
        updated = list(parts)
        for index in range(0, len(updated), 2):
            if not is_organisation_name(updated[index]):
                updated[index] = normalize_surname_case(updated[index])
        result = ", ".join(updated)
    else:
        result = ", ".join(_normalize_natural_person(part) for part in parts)
    return f"{result}," if trailing_comma else result


def normalize_author(
    text: str,
    *,
    surname_only: bool = False,
    organisation: bool = False,
) -> str:
    """Normalize ALL-CAPS personal surnames into Harvard title case while preserving organisations."""
    if not isinstance(text, str) or not text.strip() or organisation:
        return text
    if surname_only:
        return normalize_surname_case(text)
    stripped = text.strip()
    if is_organisation_name(stripped):
        return text
    suffix = ""
    et_al = _ET_AL.search(stripped)
    if et_al is not None:
        head = stripped[: et_al.start()].strip()
        suffix = et_al.group(0)
    else:
        head = stripped
    if not head:
        return text
    if ";" in head:
        pieces: list[str] = []
        for raw_piece in head.split(";"):
            inner = raw_piece.strip()
            if not inner:
                pieces.append(raw_piece)
                continue
            lead_ws = raw_piece[: len(raw_piece) - len(raw_piece.lstrip())]
            trail_ws = raw_piece[len(raw_piece.rstrip()) :]
            norm = normalize_author(inner, organisation=False)
            pieces.append(f"{lead_ws}{norm}{trail_ws}")
        return ";".join(pieces) + suffix
    if _CONJUNCTION_CAPTURE.search(head):
        tokens = _CONJUNCTION_CAPTURE.split(head)
        rendered: list[str] = []
        for index, token in enumerate(tokens):
            if index % 2 == 1:
                rendered.append(token)
            elif "," in token:
                rendered.append(_normalize_inverted_chunk(token))
            else:
                rendered.append(_normalize_natural_person(token))
        return "".join(rendered) + suffix
    if "," in head:
        return _normalize_inverted_chunk(head) + suffix
    return _normalize_natural_person(head) + suffix


def given_initials(given: str) -> str:
    """Initials for a given-name string, preserving hyphenated initials."""
    parts: list[str] = []
    for token in given.translate(_HYPHEN_CHARS).split():
        if "-" in token:
            subparts: list[str] = []
            for sub in token.split("-"):
                letters = [
                    f"{ch.upper()}."
                    for piece in sub.split(".")
                    if (ch := next((c for c in piece if c.isalpha()), ""))
                ]
                if letters:
                    subparts.append("".join(letters))
            if subparts:
                parts.append("-".join(subparts))
            continue
        for piece in token.split("."):
            ch = next((c for c in piece if c.isalpha()), "")
            if ch:
                parts.append(f"{ch.upper()}.")
    return "".join(parts)


def join_authors(parts: Sequence[str], style: Mapping[str, Any] | None = None) -> str:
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


def format_harvard_author(author: str, *, organisation: bool = False) -> str:
    """Format personal given-name-first authors as ``Family, Initials.`` while keeping organisations intact."""
    if not isinstance(author, str) or not author.strip():
        return author
    cleaned = author.strip()
    if organisation:
        return cleaned
    normalized = normalize_author(cleaned, organisation=False)
    if is_organisation_name(normalized) or ";" in normalized:
        return normalized
    suffix = ""
    et_al = _ET_AL.search(normalized)
    if et_al is not None:
        head = normalized[: et_al.start()].strip()
        suffix = " et al."
    else:
        head = normalized
    if not head or is_organisation_name(head):
        return normalized
    if "," in head:
        pieces: list[str] = []
        for raw_chunk in _CONJUNCTION.split(head):
            chunk_clean = raw_chunk.strip().rstrip(",").strip()
            if not chunk_clean:
                continue
            if "," not in chunk_clean:
                pieces.append(chunk_clean)
                continue
            subparts = [part.strip() for part in chunk_clean.split(",") if part.strip()]
            if len(subparts) == 2 and (
                _is_loose_initial_part(subparts[1])
                or split_natural_person(subparts[0]) is None
                or split_natural_person(subparts[1]) is None
            ):
                return f"{head}{suffix}" if suffix else normalized
            if len(subparts) < 2 or any(split_natural_person(part) is None for part in subparts):
                return f"{head}{suffix}" if suffix else normalized
            pieces.extend(subparts)
        chunks = pieces
    else:
        chunks = [chunk.strip() for chunk in _CONJUNCTION.split(head) if chunk.strip()]
    if not chunks:
        return normalized
    rendered: list[str] = []
    converted = False
    for chunk in chunks:
        if is_organisation_name(chunk):
            rendered.append(chunk)
            continue
        split = split_natural_person(chunk)
        if split is not None:
            family, given = split
            family = normalize_surname_case(family)
            initials = given_initials(given)
            rendered.append(f"{family}, {initials}" if initials else family)
            converted = True
            continue
        if len(chunk.split()) == 1:
            rendered.append(chunk)
            continue
        return f"{head}{suffix}" if suffix else normalized
    if not converted:
        return f"{head}{suffix}" if suffix else normalized
    return join_authors(rendered) + suffix


def _record_text(record: Mapping[str, Any]) -> str:
    organisation = record.get("organisation")
    if isinstance(organisation, str) and organisation.strip():
        return organisation.strip()
    family = clean_text(record.get("family"))
    given = clean_text(record.get("given"))
    if given and family:
        family = normalize_surname_case(family)
        initials = given_initials(given)
        return f"{family}, {initials}" if initials else family
    return family or ""


def structured_author_text(
    source: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
) -> str:
    """Author text for the reference list when a structured ``authors`` list is stored."""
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
    joined = join_authors(parts, style)
    if has_et_al and joined:
        label = str(style["et_al_label"]) if style is not None else "et al."
        return f"{joined} {label}"
    return joined


def _dotted_initial_token(token: str) -> bool:
    if not token.endswith("."):
        return False
    letters = [piece for piece in _INITIAL_SEP.split(token) if piece]
    return bool(letters) and all(len(piece) == 1 and piece.isalpha() for piece in letters)


def _initials_only(part: str) -> bool:
    words = part.split()
    return bool(words) and all(_dotted_initial_token(word) for word in words)


def _natural_family(part: str) -> str:
    kept = [word for word in part.split() if not _dotted_initial_token(word)]
    start = len(kept) - 1
    while start > 0 and is_surname_particle(kept[start - 1]):
        start -= 1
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
        return parse_authors(left)
    return [_one_author(part) for part in _comma_parts(left)]


def _inverted_pairs(text: str) -> list[str]:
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


def parse_authors(text: str) -> list[str]:
    """Extract ordered family names from a plain author string."""
    stripped = _ET_AL.sub("", text.strip()).strip()
    stripped = _TRAILING_ED_PAREN.sub("", stripped).strip()
    if not stripped:
        return []
    if ";" in stripped:
        return [_one_author(part) for part in stripped.split(";") if part.strip()]
    split = _final_conjunction(stripped)
    if split is not None:
        left, right = split
        if "," in right:
            return _inverted_pairs(left) + [_inverted_family(right)]
        return _authors_before_plain_final(left) + [_one_author(right)]
    return _comma_only(stripped)


def _is_plain_organisation(author: str) -> bool:
    if not author or ";" in author:
        return False
    if is_organisation_name(author):
        return True
    if "," in author:
        return False
    if _CONJUNCTION.search(author) or _ET_AL.search(author):
        return False
    words = author.split()
    return len(words) >= 2 and not _initials_only(author) and split_natural_person(author) is None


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


def cite_name(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    """In-text author label for one source."""
    structured = _structured_families(source)
    raw_author = clean_text(source.get("author")) or ""
    if (
        not structured
        and raw_author
        and (source.get("organisation") is True or _is_plain_organisation(raw_author))
    ):
        return raw_author
    author = raw_author
    if not structured and author:
        author = normalize_author(author)
    if not structured and author and _ET_AL.search(author):
        names = parse_authors(_ET_AL.sub("", author))
        first = names[0] if names else author
        return f"{first} {style['et_al_label']}"
    names = structured if structured else parse_authors(author)
    if not names:
        return author or clean_text(source.get("title")) or ""
    if (structured and _structured_has_et_al(source)) or len(names) >= int(style["et_al_from"]):
        return f"{names[0]} {style['et_al_label']}"
    if len(names) == 1:
        return names[0]
    joiner = f" {style['author_and']} "
    if len(names) == 2:
        return joiner.join(names)
    return str(style["author_comma"]).join(names[:-1]) + joiner + names[-1]


def sort_name(source: Mapping[str, Any]) -> str:
    """Lead author or title sort key for alphabetical ordering."""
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
    names = structured if structured else parse_authors(author)
    if names:
        return names[0]
    return clean_text(source.get("title")) or ""


def _normalize_person_string(text: str) -> str:
    cleaned = text.strip()
    if not cleaned or _CONJUNCTION.search(cleaned) or ";" in cleaned or cleaned.count(",") != 1:
        return cleaned
    family, given = (part.strip() for part in cleaned.split(",", 1))
    if family and given:
        return f"{given} {family}"
    return cleaned


def _organisation_name(source: Mapping[str, Any]) -> str:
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
            if clean_text(record.get("family")) or clean_text(record.get("given")):
                return ""
        if names:
            return join_authors(names)
    raw_author = clean_text(source.get("author")) or ""
    if source.get("organisation") is True or _is_plain_organisation(raw_author):
        return raw_author
    return ""


def _canonical_person_identity(text: str) -> str:
    """Normalize a personal author to ``family, initials`` so ``Smith, J.`` matches ``John Smith``."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    if is_organisation_name(cleaned):
        return cleaned
    if "," in cleaned:
        family, given = (part.strip() for part in cleaned.split(",", 1))
        if family and given:
            family_norm = normalize_surname_case(family)
            initials = given_initials(given)
            return f"{family_norm}, {initials}" if initials else family_norm
    split = split_natural_person(cleaned)
    if split is not None:
        family, given = split
        family_norm = normalize_surname_case(family)
        initials = given_initials(given)
        return f"{family_norm}, {initials}" if initials else family_norm
    return _normalize_person_string(cleaned)


def _split_identity_authors(text: str) -> list[str]:
    """Split a flat author string into individual author chunks for identity matching."""
    if ";" in text:
        return [piece.strip() for piece in text.split(";") if piece.strip()]
    chunks: list[str] = []
    for raw in _CONJUNCTION.split(text):
        piece = raw.strip().rstrip(",").strip()
        if not piece:
            continue
        if is_organisation_name(piece) or "," not in piece:
            chunks.append(piece)
            continue
        subparts = [p.strip() for p in piece.split(",") if p.strip()]
        if (
            len(subparts) >= 4
            and len(subparts) % 2 == 0
            and all(_is_loose_initial_part(subparts[i]) for i in range(1, len(subparts), 2))
        ):
            chunks.extend(f"{subparts[i]}, {subparts[i + 1]}" for i in range(0, len(subparts), 2))
        elif len(subparts) >= 2 and all(
            not _is_loose_initial_part(p) and split_natural_person(p) is not None for p in subparts
        ):
            chunks.extend(subparts)
        else:
            chunks.append(piece)
    return chunks


def _identity_author(source: Mapping[str, Any]) -> str:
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
                piece = _canonical_person_identity(normalize_author(raw)) if raw else ""
            elif isinstance(record, Mapping):
                if record.get("et_al") is True:
                    has_et_al = True
                organisation = record.get("organisation")
                if isinstance(organisation, str) and organisation.strip():
                    piece = organisation.strip()
                else:
                    family = clean_text(record.get("family"))
                    given = clean_text(record.get("given"))
                    if given and family:
                        family_norm = normalize_surname_case(family)
                        initials = given_initials(given)
                        piece = f"{family_norm}, {initials}" if initials else family_norm
                    else:
                        piece = family or ""
            else:
                continue
            if piece:
                parts.append(piece)
        if not parts:
            return ""
        if has_et_al or len(parts) >= 4:
            return f"{parts[0]} et al."
        return " and ".join(parts)
    author = clean_text(source.get("author")) or ""
    if not author:
        return ""
    is_org = source.get("organisation") is True
    author = normalize_author(author, organisation=is_org)
    has_et_al = _ET_AL.search(author) is not None
    head = _ET_AL.sub("", author).strip() if has_et_al else author
    if not head:
        return ""
    if is_org or is_organisation_name(head):
        return f"{head} et al." if has_et_al else head
    parts = [
        ident
        for chunk in _split_identity_authors(head)
        if (ident := _canonical_person_identity(chunk))
    ]
    if not parts:
        return ""
    if has_et_al or len(parts) >= 4:
        return f"{parts[0]} et al."
    return " and ".join(parts)


def author_identity_key(source: Mapping[str, Any]) -> str:
    """Identity key grouping works by the same author for year-letter disambiguation."""
    organisation = _organisation_name(source)
    if organisation:
        return "org:" + organisation.casefold()
    identity = _identity_author(source)
    if identity:
        return "person:" + identity.casefold()
    return "title:" + (clean_text(source.get("title")) or "").casefold()


def lead_surname(author: str) -> str:
    """Lead author's surname, preserving single-author and inverted 'Surname, Initials' behavior."""
    if not author:
        return ""
    cleaned = _ET_AL.sub("", author.strip()).strip()
    stripped = _TRAILING_AUTHOR_PAREN.sub("", cleaned).strip()
    if stripped:
        cleaned = stripped
    if not cleaned:
        return ""
    if "," in cleaned:
        return surname(cleaned)
    first = _CONJUNCTION.split(cleaned, maxsplit=1)[0].strip()
    return surname(first)


def _flat_harvard_author_fallback(author: str) -> str:
    if not author:
        return ""
    cleaned = fold_name(author).strip()
    if is_organisation_name(cleaned):
        return cleaned
    has_et_al = _ET_AL.search(cleaned) is not None
    head = _ET_AL.sub("", cleaned).strip() if has_et_al else cleaned
    if not head:
        return ""
    if "," in head:
        return f"{head} et al." if has_et_al else ""
    if is_organisation_name(head):
        return f"{head} et al." if has_et_al else head
    chunks = [chunk.strip() for chunk in _CONJUNCTION.split(head) if chunk.strip()]
    if not chunks:
        return ""
    parts: list[str] = []
    for chunk in chunks:
        split = split_natural_person(chunk)
        if split is not None:
            family, given = split
            initials = given_initials(given)
            if not initials:
                return ""
            parts.append(f"{family}, {initials}")
            continue
        words = chunk.split()
        if len(words) < 2:
            return ""
        family = words[-1]
        initials = given_initials(" ".join(words[:-1]))
        if not initials:
            return ""
        parts.append(f"{family}, {initials}")
    joined = join_authors(parts)
    return f"{joined} et al." if has_et_al and joined else joined


def accepted_author_variants(source: Mapping[str, Any]) -> tuple[str, ...]:
    """Author renderings accepted on a reference line for compliance verification."""
    raw_author = clean_str(source.get("author"))
    listed_author = structured_author_text(source)
    is_org = source.get("organisation") is True
    formatted_author = format_harvard_author(raw_author, organisation=is_org) if raw_author else ""
    fallback_author = "" if is_org else _flat_harvard_author_fallback(raw_author)
    return tuple(
        dict.fromkeys(
            item for item in (raw_author, listed_author, formatted_author, fallback_author) if item
        )
    )


def line_names_surname(line: str, target_surname: str) -> bool:
    """True when the entry's author zone (before the first parenthesis) names this surname."""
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
    if not line_names_surname(line, lead):
        return False
    return author_year_present(line, lead, year)
