"""Single author normalization, parsing, initials, and Cite Them Right Harvard author engine."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.coerce import normalize_handle, normalize_source_type, sanitize_text_field
from camp_cite.model import SourceType
from camp_cite.names import (
    AUTHOR_PARTICLES as PARTICLES,
)
from camp_cite.names import (
    ET_AL_TAIL as _ET_AL,
)
from camp_cite.names import (
    author_year_present,
    fold_name,
    fold_sort_text,
    is_all_caps_surname_word,
    is_generational_suffix,
    is_organisation_name,
    is_surname_particle,
    normalize_surname_case,
    split_given_suffix,
    split_natural_person,
    split_natural_person_parts,
    split_trailing_editor_paren,
    strip_trailing_editor_paren,
    surname,
    surname_start_index,
    title_caps_surname_word,
)

__all__ = [
    "PARTICLES",
    "accepted_author_variants",
    "author_identity_key",
    "cite_author_slots",
    "cite_name",
    "clean_str",
    "clean_text",
    "format_cite_slots",
    "format_harvard_author",
    "format_natural_initials_list",
    "given_initials",
    "is_anonymous_periodical",
    "is_ctr_film_or_tv_title_led",
    "join_authors",
    "lead_surname",
    "line_covers_cite",
    "line_names_surname",
    "normalize_author",
    "parse_authors",
    "reference_sort_key",
    "sort_name",
    "structured_author_text",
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

_CONJUNCTION = re.compile(r"(?<!\s)\s++(?:and|&)\s++", re.IGNORECASE)
_CONJUNCTION_CAPTURE = re.compile(r"((?<!\s)\s++(?:and|&)\s++)", re.IGNORECASE)
_HYPHEN_CHARS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-"})
_INITIAL_SEP = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")
_CITE_TOKEN = re.compile(r"(.+),\s*(\d{4}[a-z]?)\Z", re.IGNORECASE)
_TOKEN_ET_AL = re.compile(r"(?<!\s)\s++(?:et\.?\s++al\.?|and\s++others)\Z", re.IGNORECASE)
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


def _format_person_entry(family: str, given: str, suffix: str = "") -> str:
    family_norm = normalize_surname_case(family)
    initials = given_initials(given)
    base = f"{family_norm}, {initials}" if initials else family_norm
    return f"{base}, {suffix}" if suffix else base


def _parse_inverted_sequence(
    parts: Sequence[str],
    *,
    allow_given_words: bool = False,
) -> list[tuple[str, str, str]] | None:
    """Parse comma-separated inverted author parts into ``(family, given, suffix)`` tuples."""
    if len(parts) < 2:
        return None
    out: list[tuple[str, str, str]] = []
    idx = 0
    n = len(parts)
    while idx < n:
        if idx + 1 >= n:
            return None
        fam = parts[idx]
        raw_given = parts[idx + 1]
        if (
            is_generational_suffix(fam)
            or is_organisation_name(fam)
            or is_organisation_name(raw_given)
            or _is_loose_initial_part(fam)
            or any(ch.isdigit() or ch in "()[]" for ch in fam)
        ):
            return None
        given_core, inline_suffix = split_given_suffix(raw_given)
        if not given_core or is_generational_suffix(given_core):
            return None
        valid_given = _is_loose_initial_part(given_core) or (
            allow_given_words
            and all(_is_personal_given_token(tok) for tok in given_core.split())
            and not (
                split_natural_person(fam) is not None
                and split_natural_person(given_core) is not None
            )
        )
        if not valid_given:
            return None
        if inline_suffix:
            out.append((fam, given_core, inline_suffix))
            idx += 2
            continue
        if idx + 2 < n and is_generational_suffix(parts[idx + 2]):
            out.append((fam, given_core, parts[idx + 2]))
            idx += 3
            continue
        out.append((fam, given_core, ""))
        idx += 2
    return out or None


def _normalize_natural_person(chunk: str) -> str:
    stripped = chunk.strip()
    if not stripped or is_organisation_name(stripped):
        return chunk
    words = stripped.split()
    if len(words) < 2:
        return chunk
    suffix = ""
    if len(words) >= 3 and is_generational_suffix(words[-1]):
        suffix = words[-1]
        words = words[:-1]
    start = len(words)
    while start > 0 and is_all_caps_surname_word(words[start - 1]):
        start -= 1
    if start == len(words) or start == 0:
        return chunk
    if not all(_is_personal_given_token(word) for word in words[:start]):
        return chunk
    normalized = words[:start] + [title_caps_surname_word(word) for word in words[start:]]
    if suffix:
        normalized.append(suffix)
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
        given_core, _inline_suffix = split_given_suffix(parts[1])
        if not _inline_suffix and _multi_word_natural(parts[0]) and _multi_word_natural(parts[1]):
            result = ", ".join(_normalize_natural_person(part) for part in parts)
        elif (
            not is_organisation_name(parts[0])
            and not is_organisation_name(parts[1])
            and given_core
            and not is_generational_suffix(given_core)
            and (
                _is_loose_initial_part(given_core)
                or all(_is_personal_given_token(tok) for tok in given_core.split())
            )
        ):
            result = f"{normalize_surname_case(parts[0])}, {parts[1]}"
        else:
            return chunk
    elif (
        len(parts) == 3
        and is_generational_suffix(parts[2])
        and _parse_inverted_sequence(parts, allow_given_words=True) is not None
    ):
        result = f"{normalize_surname_case(parts[0])}, {parts[1]}, {parts[2]}"
    elif (inv_multi := _parse_inverted_sequence(parts, allow_given_words=False)) is not None:
        rebuilt: list[str] = []
        idx = 0
        for fam, _given, _suf in inv_multi:
            rebuilt.append(normalize_surname_case(fam))
            rebuilt.append(parts[idx + 1])
            if idx + 2 < len(parts) and is_generational_suffix(parts[idx + 2]):
                rebuilt.append(parts[idx + 2])
                idx += 3
            else:
                idx += 2
        result = ", ".join(rebuilt)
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
    stripped, ed_suffix = split_trailing_editor_paren(stripped)
    if ed_suffix:
        if not stripped:
            return text
        if is_organisation_name(stripped):
            return f"{stripped}{ed_suffix}"
    suffix = ""
    et_al = _ET_AL.search(stripped)
    if et_al is not None:
        head = stripped[: et_al.start()].strip()
        suffix = et_al.group(0)
    else:
        head = stripped
    if not head:
        return text
    tail_suffix = suffix + ed_suffix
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
        return ";".join(pieces) + tail_suffix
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
        return "".join(rendered) + tail_suffix
    if "," in head:
        return _normalize_inverted_chunk(head) + tail_suffix
    return _normalize_natural_person(head) + tail_suffix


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


def _strip_trailing_conjunctions(text: str) -> str:
    """Strip dangling trailing ``and`` / ``&`` conjunctions (and preceding commas) in O(N) time."""
    end = len(text)
    while end > 0 and text[end - 1].isspace():
        end -= 1
    while end > 0:
        if text[end - 1] == "&":
            conj_start = end - 1
        elif end >= 3 and text[end - 1] in "dD" and text[end - 2] in "nN" and text[end - 3] in "aA":
            conj_start = end - 3
        else:
            break
        if conj_start == 0 or not (text[conj_start - 1].isspace() or text[conj_start - 1] == ","):
            break
        end = conj_start
        while end > 0 and (text[end - 1].isspace() or text[end - 1] == ","):
            end -= 1
    return text[:end]


def _has_ambiguous_comma_join(items: Sequence[str]) -> bool:
    """True when joining ``items[:-1]`` with commas would mimic an inverted ``Family, Given`` pair."""
    if len(items) < 3:
        return False
    prefix = items[:-1]
    for idx in range(len(prefix) - 1):
        first = prefix[idx]
        second = prefix[idx + 1]
        if "," in first or "," in second:
            continue
        if is_organisation_name(first) or is_organisation_name(second):
            continue
        if is_generational_suffix(first) or _is_loose_initial_part(first):
            continue
        if any(ch.isdigit() or ch in "()[]" for ch in first):
            continue
        given_core, _ = split_given_suffix(second)
        if not given_core or is_generational_suffix(given_core):
            continue
        if _is_loose_initial_part(given_core) or all(
            _is_personal_given_token(tok) for tok in given_core.split()
        ):
            return True
    return False


def format_harvard_author(author: str, *, organisation: bool = False) -> str:
    """Format personal authors as ``Family, Initials.`` while keeping organisations intact."""
    if not isinstance(author, str) or not author.strip():
        return author
    cleaned = author.strip()
    if organisation:
        return cleaned
    normalized = normalize_author(cleaned, organisation=False)
    if is_organisation_name(normalized):
        return normalized
    body, ed_suffix = split_trailing_editor_paren(normalized)
    if ed_suffix:
        if not body:
            return normalized
        if is_organisation_name(body):
            return f"{body}{ed_suffix}"
    suffix = ""
    et_al = _ET_AL.search(body)
    if et_al is not None:
        raw_head = body[: et_al.start()].strip()
        head = _strip_trailing_conjunctions(raw_head)
        if head != raw_head:
            head = normalize_author(head, organisation=False)
        suffix = " et al."
    else:
        head = body
    tail_suffix = suffix + ed_suffix
    if not head or is_organisation_name(head):
        return f"{head}{tail_suffix}" if (head and tail_suffix) else normalized
    if ";" in head:
        semi_pieces = [piece.strip() for piece in head.split(";") if piece.strip()]
        if not semi_pieces:
            return normalized
        formatted_pieces = [format_harvard_author(piece) for piece in semi_pieces]
        if _has_ambiguous_comma_join(formatted_pieces):
            return "; ".join(formatted_pieces) + tail_suffix
        return join_authors(formatted_pieces) + tail_suffix
    if "," in head:
        raw_chunks = [c.strip().rstrip(",").strip() for c in _CONJUNCTION.split(head) if c.strip()]
        all_chunks_have_comma = len(raw_chunks) >= 2 and all("," in c for c in raw_chunks)
        rendered_items: list[str] = []
        converted = False
        for chunk_clean in raw_chunks:
            if not chunk_clean:
                continue
            if "," not in chunk_clean:
                if is_organisation_name(chunk_clean):
                    rendered_items.append(chunk_clean)
                    continue
                split = split_natural_person_parts(chunk_clean)
                if split is not None:
                    family, given, gen_suffix = split
                    rendered_items.append(_format_person_entry(family, given, gen_suffix))
                    converted = True
                    continue
                if len(chunk_clean.split()) == 1:
                    rendered_items.append(chunk_clean)
                    continue
                return f"{head}{tail_suffix}" if tail_suffix else normalized
            subparts = [part.strip() for part in chunk_clean.split(",") if part.strip()]
            allow_words = (len(raw_chunks) == 1 and len(subparts) <= 3) or all_chunks_have_comma
            inv = _parse_inverted_sequence(subparts, allow_given_words=allow_words)
            if inv is not None:
                for fam, giv, gen_suffix in inv:
                    entry = _format_person_entry(fam, giv, gen_suffix)
                    rendered_items.append(entry)
                    if entry != f"{normalize_surname_case(fam)}, {giv}":
                        converted = True
                continue
            natural_splits = [split_natural_person_parts(part) for part in subparts]
            if len(subparts) >= 2 and all(item is not None for item in natural_splits):
                for item in natural_splits:
                    if item is not None:
                        family, given, gen_suffix = item
                        rendered_items.append(_format_person_entry(family, given, gen_suffix))
                converted = True
                continue
            return f"{head}{tail_suffix}" if tail_suffix else normalized
        if not rendered_items or not converted or _has_ambiguous_comma_join(rendered_items):
            return f"{head}{tail_suffix}" if tail_suffix else normalized
        return join_authors(rendered_items) + tail_suffix

    chunks = [chunk.strip() for chunk in _CONJUNCTION.split(head) if chunk.strip()]
    if not chunks:
        return normalized
    rendered: list[str] = []
    converted = False
    for chunk in chunks:
        if is_organisation_name(chunk):
            rendered.append(chunk)
            continue
        split = split_natural_person_parts(chunk)
        if split is not None:
            family, given, gen_suffix = split
            rendered.append(_format_person_entry(family, given, gen_suffix))
            converted = True
            continue
        if len(chunk.split()) == 1:
            rendered.append(chunk)
            continue
        return f"{head}{tail_suffix}" if tail_suffix else normalized
    if not converted or _has_ambiguous_comma_join(rendered):
        return f"{head}{tail_suffix}" if tail_suffix else normalized
    return join_authors(rendered) + tail_suffix


def _record_text(record: Mapping[str, Any]) -> str:
    organisation = record.get("organisation")
    if isinstance(organisation, str) and organisation.strip():
        return organisation.strip()
    family = clean_text(record.get("family"))
    given = clean_text(record.get("given"))
    suffix = clean_text(record.get("suffix")) or ""
    if given and family:
        given_core, inline_suffix = split_given_suffix(given)
        if not suffix and inline_suffix:
            given = given_core
            suffix = inline_suffix
        return _format_person_entry(family, given, suffix)
    if family and suffix:
        return f"{family}, {suffix}"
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


def _standalone_editor_source(source: Mapping[str, Any]) -> dict[str, Any] | None:
    """When a standalone work has editors and no authors, return an author-view mapping."""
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


def standalone_editor_author_text(
    source: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
) -> str:
    """Format standalone edited-book editors as ``King, L. and Scott, M. (eds)`` or ``King, L. (ed.)``."""
    ed_view = _standalone_editor_source(source)
    if ed_view is None:
        return ""
    records = ed_view.get("authors")
    if isinstance(records, (list, tuple)) and records:
        text = structured_author_text(ed_view, style)
        if not text:
            return ""
        head, existing_ed = split_trailing_editor_paren(text)
        if existing_ed:
            return text
        label = "(eds)" if len(records) > 1 else "(ed.)"
        return f"{head} {label}"
    raw_ed = clean_text(ed_view.get("author")) or ""
    if not raw_ed:
        return ""
    formatted = format_harvard_author(raw_ed, organisation=source.get("organisation") is True)
    head, existing_ed = split_trailing_editor_paren(formatted)
    if existing_ed:
        return formatted
    count = len(parse_authors(head)) or 1
    label = "(eds)" if count > 1 else "(ed.)"
    return f"{head} {label}"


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
    if not parts:
        return ""
    return parts[0]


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


def parse_authors(text: str) -> list[str]:
    """Extract ordered family names from a plain author string."""
    stripped = _ET_AL.sub("", text.strip()).strip()
    stripped = strip_trailing_editor_paren(stripped)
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
    cleaned = strip_trailing_editor_paren(author)
    if not cleaned:
        return False
    if is_organisation_name(cleaned):
        return True
    if "," in cleaned:
        return False
    if _CONJUNCTION.search(cleaned) or _ET_AL.search(cleaned):
        return False
    words = cleaned.split()
    return len(words) >= 2 and not _initials_only(cleaned) and split_natural_person(cleaned) is None


def is_anonymous_periodical(source: Mapping[str, Any]) -> bool:
    """True when a periodical article has no author and substitutes container-title."""
    if _structured_families(source):
        return False
    if clean_text(source.get("author")):
        return False
    if not clean_text(source.get("container")):
        return False
    src_type = clean_str(source.get("type")).casefold()
    return src_type in _PERIODICAL_TYPES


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


_SPACED_INITIAL_DOT = re.compile(r"\.(?=[A-Z])")


def _spaced_initials(raw_initials: str) -> str:
    if not raw_initials:
        return ""
    return _SPACED_INITIAL_DOT.sub(". ", raw_initials)


def _person_slot_from_text(chunk: str) -> tuple[str, str]:
    cleaned = strip_trailing_editor_paren(chunk.strip())
    if not cleaned:
        return ("", "")
    if is_organisation_name(cleaned):
        return (cleaned, "")
    if "," in cleaned:
        subparts = _comma_parts(cleaned)
        inv = _parse_inverted_sequence(subparts, allow_given_words=True)
        if inv is not None and len(inv) == 1:
            fam, giv, _suf = inv[0]
            return (normalize_surname_case(fam), _spaced_initials(given_initials(giv)))
        family, given = (part.strip() for part in cleaned.split(",", 1))
        if family and given:
            given_core, _suf = split_given_suffix(given)
            return (normalize_surname_case(family), _spaced_initials(given_initials(given_core)))
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, _suf = split
        return (normalize_surname_case(family), _spaced_initials(given_initials(given)))
    return (_one_author(cleaned), "")


_FILM_GENRES = frozenset({"film", "movie", "motion picture"})
_TV_GENRE_HINTS = ("tv", "television", "broadcast")


def clean_genre_key(value: object) -> str:
    """Sanitize a genre/descriptor string before branch comparisons."""
    return sanitize_text_field(clean_str(value), max_len=120).strip("[]").strip().casefold()


def normalize_role_ctr(value: object) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return "_".join(clean_str(value).casefold().replace("-", " ").replace("_", " ").split())


def is_ctr_tv_source(source: Mapping[str, Any]) -> bool:
    """True when a Harvard CTR audiovisual source is a TV programme, episode, or broadcast."""
    raw_type = (clean_str(source.get("source_type")) or clean_str(source.get("type"))).casefold()
    if normalize_source_type(raw_type) != SourceType.AUDIOVISUAL:
        return False
    genre_low = clean_genre_key(source.get("genre"))
    raw_orig = (
        clean_str(source.get("raw_source_type") or source.get("type")).casefold().replace("-", "_")
    )
    if "podcast" in genre_low or raw_orig == "podcast":
        return False
    if any(h in genre_low for h in _TV_GENRE_HINTS) or raw_orig in {
        "tv_programme",
        "tv_episode",
        "broadcast",
    }:
        return True
    part_low = sanitize_text_field(clean_str(source.get("part_label")), max_len=160).casefold()
    if ("season" in part_low or "series" in part_low) and "episode" in part_low:
        return True
    return False


def is_ctr_film_or_tv_title_led(source: Mapping[str, Any]) -> bool:
    """True when a Harvard CTR audiovisual source is title-led (films & TV programmes/episodes)."""
    raw_type = (clean_str(source.get("source_type")) or clean_str(source.get("type"))).casefold()
    stype = normalize_source_type(raw_type)
    if stype != SourceType.AUDIOVISUAL:
        return False
    genre_low = clean_genre_key(source.get("genre"))
    raw_orig = (
        clean_str(source.get("raw_source_type") or source.get("type")).casefold().replace("-", "_")
    )
    if genre_low in _FILM_GENRES or raw_orig in {
        "film",
        "movie",
        "motion_picture",
    }:
        return True
    if is_ctr_tv_source(source):
        return True
    if "podcast" in genre_low or "video" in genre_low or "webinar" in genre_low:
        return False
    other = source.get("other_contributors")
    if isinstance(other, (list, tuple)) and not clean_text(source.get("container")):
        if any(
            isinstance(item, Mapping) and normalize_role_ctr(item.get("role")) == "director"
            for item in other
        ):
            return True
    return False


def _effective_av_or_social_source(source: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return a view of ``source`` with ``other_contributors`` promoted for non-film AV sources."""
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


def cite_author_slots(
    source: Mapping[str, Any],
    style: Mapping[str, Any],
) -> tuple[tuple[tuple[str, str], ...], bool]:
    """Return ``(slots, has_et_al)`` of ``(family_or_org, spaced_initials)`` for disambiguation."""
    del style
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW} or is_ctr_film_or_tv_title_led(
        source
    ):
        return ((), False)
    source = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(source)
    if ed_view is not None:
        source = ed_view
    if is_anonymous_periodical(source):
        return ((), False)

    records = source.get("authors")
    if isinstance(records, (list, tuple)) and records:
        slots: list[tuple[str, str]] = []
        has_et_al = False
        for record in records:
            if isinstance(record, str):
                raw = record.strip()
                if _ET_AL.search(raw) is not None:
                    has_et_al = True
                    raw = _ET_AL.sub("", raw).strip()
                if raw:
                    fam, inits = _person_slot_from_text(normalize_author(raw))
                    if fam:
                        slots.append((fam, inits))
            elif isinstance(record, Mapping):
                if record.get("et_al") is True:
                    has_et_al = True
                org = record.get("organisation")
                if isinstance(org, str) and org.strip():
                    slots.append((org.strip(), ""))
                    continue
                family = clean_text(record.get("family")) or ""
                given = clean_text(record.get("given")) or ""
                if family:
                    if given:
                        given_core, _suf = split_given_suffix(given)
                        slots.append(
                            (
                                normalize_surname_case(family),
                                _spaced_initials(given_initials(given_core)),
                            )
                        )
                    else:
                        slots.append((family, ""))
        return (tuple(slots), has_et_al)

    raw_author = clean_text(source.get("author")) or ""
    if not raw_author:
        return ((), False)
    is_org = source.get("organisation") is True
    if is_org or _is_plain_organisation(raw_author):
        return (((raw_author, ""),), False)
    normalized = strip_trailing_editor_paren(normalize_author(raw_author, organisation=False))
    has_et_al = _ET_AL.search(normalized) is not None
    head = _ET_AL.sub("", normalized).strip() if has_et_al else normalized
    if not head:
        return ((), has_et_al)
    if is_organisation_name(head):
        return (((head, ""),), has_et_al)
    slots = []
    for chunk in _split_identity_authors(head):
        fam, inits = _person_slot_from_text(chunk)
        if fam:
            slots.append((fam, inits))
    return (tuple(slots), has_et_al)


def format_cite_slots(
    slots: Sequence[tuple[str, str]],
    *,
    shown_count: int,
    initial_positions: set[int] | frozenset[int],
    has_et_al: bool,
    style: Mapping[str, Any],
) -> str:
    """Format in-text Harvard CTR authors from ``slots`` with optional initial/et-al disambiguation."""
    if not slots:
        return ""
    k = max(1, min(shown_count, len(slots)))
    names = [
        f"{inits} {fam}" if (idx in initial_positions and inits) else fam
        for idx, (fam, inits) in enumerate(slots[:k])
    ]
    if k < len(slots) or has_et_al:
        if len(names) == 1:
            return f"{names[0]} {style['et_al_label']}"
        return str(style["author_comma"]).join(names) + f" {style['et_al_label']}"
    if len(names) == 1:
        return names[0]
    joiner = f" {style['author_and']} "
    if len(names) == 2:
        return joiner.join(names)
    return str(style["author_comma"]).join(names[:-1]) + joiner + names[-1]


def cite_name(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    """In-text author label for one source."""
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return (
            clean_text(source.get("short_title"))
            or clean_text(source.get("title"))
            or clean_text(source.get("legal_citation"))
            or ""
        )
    if is_ctr_film_or_tv_title_led(source):
        return (
            clean_text(source.get("short_title"))
            or clean_text(source.get("title"))
            or clean_text(source.get("container"))
            or ""
        )
    source = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(source)
    if ed_view is not None:
        source = ed_view
    if is_anonymous_periodical(source):
        return clean_text(source.get("container")) or ""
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
        if stype == SourceType.SOCIAL_MEDIA:
            handle = normalize_handle(clean_str(source.get("handle")))
            if handle:
                return handle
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
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return clean_text(source.get("title")) or clean_text(source.get("legal_citation")) or ""
    if is_ctr_film_or_tv_title_led(source):
        return clean_text(source.get("title")) or clean_text(source.get("container")) or ""
    source = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(source)
    if ed_view is not None:
        source = ed_view
    if is_anonymous_periodical(source):
        return clean_text(source.get("container")) or ""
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
    if stype == SourceType.SOCIAL_MEDIA:
        handle = normalize_handle(clean_str(source.get("handle")))
        if handle:
            return handle.lstrip("@")
    return clean_text(source.get("title")) or ""


def _demote_surname_particles(family: str) -> tuple[str, str]:
    """Split leading lowercase particles for CSL ``demote-non-dropping-particle='sort-only'``."""
    words = family.split()
    if len(words) <= 1:
        return (fold_sort_text(family), "")
    idx = 0
    while idx < len(words) - 1 and is_surname_particle(words[idx]):
        idx += 1
    if idx == 0:
        return (fold_sort_text(family), "")
    return (
        fold_sort_text(" ".join(words[idx:])),
        fold_sort_text(" ".join(words[:idx])),
    )


def _person_sort_tuple(text: str) -> tuple[str, str, str]:
    cleaned = strip_trailing_editor_paren(text)
    if not cleaned:
        return ("", "", "")
    if is_organisation_name(cleaned):
        return (fold_sort_text(cleaned), "", "")
    if "," in cleaned:
        subparts = _comma_parts(cleaned)
        inv = _parse_inverted_sequence(subparts, allow_given_words=True)
        if inv is not None and len(inv) == 1:
            fam, giv, _suf = inv[0]
            main, particle = _demote_surname_particles(normalize_surname_case(fam))
            return (main, particle, fold_sort_text(given_initials(giv)))
        family, given = (part.strip() for part in cleaned.split(",", 1))
        if family and given:
            given_core, _suf = split_given_suffix(given)
            main, particle = _demote_surname_particles(normalize_surname_case(family))
            return (main, particle, fold_sort_text(given_initials(given_core)))
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, _suf = split
        main, particle = _demote_surname_particles(normalize_surname_case(family))
        return (main, particle, fold_sort_text(given_initials(given)))
    main, particle = _demote_surname_particles(normalize_surname_case(cleaned))
    return (main, particle, "")


def reference_sort_key(
    source: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
) -> tuple[tuple[str, str, str], int, tuple[tuple[str, str, str], ...]]:
    """Structured A-Z sort key: folded diacritics, demoted particles, and full author-group order."""
    del style
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        lead = clean_text(source.get("title")) or clean_text(source.get("legal_citation")) or ""
        return ((fold_sort_text(lead), "", ""), 1, ())
    if is_ctr_film_or_tv_title_led(source):
        lead = clean_text(source.get("title")) or clean_text(source.get("container")) or ""
        return ((fold_sort_text(lead), "", ""), 1, ())
    source = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(source)
    if ed_view is not None:
        source = ed_view
    if is_anonymous_periodical(source):
        container = clean_text(source.get("container")) or ""
        return ((fold_sort_text(container), "", ""), 1, ())
    records = source.get("authors")
    if isinstance(records, (list, tuple)) and records:
        tuples: list[tuple[str, str, str]] = []
        has_et_al = False
        for record in records:
            if isinstance(record, str):
                raw = record.strip()
                if _ET_AL.search(raw) is not None:
                    has_et_al = True
                    raw = _ET_AL.sub("", raw).strip()
                if raw:
                    tuples.append(_person_sort_tuple(normalize_author(raw)))
            elif isinstance(record, Mapping):
                if record.get("et_al") is True:
                    has_et_al = True
                org = record.get("organisation")
                if isinstance(org, str) and org.strip():
                    tuples.append((fold_sort_text(org.strip()), "", ""))
                else:
                    family = clean_text(record.get("family")) or ""
                    given = clean_text(record.get("given")) or ""
                    if family:
                        if given:
                            given_core, _suf = split_given_suffix(given)
                            main, particle = _demote_surname_particles(
                                normalize_surname_case(family)
                            )
                            tuples.append(
                                (main, particle, fold_sort_text(given_initials(given_core)))
                            )
                        else:
                            main, particle = _demote_surname_particles(family)
                            tuples.append((main, particle, ""))
        if tuples:
            count = 4 if has_et_al and len(tuples) < 4 else len(tuples)
            return (tuples[0], count, tuple(tuples[1:]))
    raw_author = clean_text(source.get("author")) or ""
    if raw_author:
        is_org = source.get("organisation") is True
        if is_org or _is_plain_organisation(raw_author):
            return ((fold_sort_text(raw_author), "", ""), 1, ())
        norm = normalize_author(raw_author, organisation=False)
        norm = strip_trailing_editor_paren(norm)
        has_et_al = _ET_AL.search(norm) is not None
        head = _ET_AL.sub("", norm).strip() if has_et_al else norm
        if head:
            if is_organisation_name(head):
                return ((fold_sort_text(head), "", ""), 4 if has_et_al else 1, ())
            chunks = _split_identity_authors(head)
            tuples = [_person_sort_tuple(chunk) for chunk in chunks if chunk.strip()]
            if tuples:
                count = 4 if has_et_al and len(tuples) < 4 else len(tuples)
                return (tuples[0], count, tuple(tuples[1:]))
    if stype == SourceType.SOCIAL_MEDIA:
        handle = normalize_handle(clean_str(source.get("handle")))
        if handle:
            sort_h = handle.lstrip("@")
            if sort_h.casefold().startswith(("u/", "r/")):
                sort_h = sort_h[2:]
            return ((fold_sort_text(sort_h), "", ""), 1, ())
    title = clean_text(source.get("title")) or ""
    return ((fold_sort_text(title), "", ""), 1, ())


def _format_natural_initial_person(chunk: str) -> str:
    cleaned = chunk.strip()
    if not cleaned:
        return ""
    if is_organisation_name(cleaned):
        return cleaned
    if "," in cleaned:
        subparts = _comma_parts(cleaned)
        inv = _parse_inverted_sequence(subparts, allow_given_words=True)
        if inv is not None and len(inv) == 1:
            fam, giv, gen_suffix = inv[0]
            fam_norm = normalize_surname_case(fam)
            inits = given_initials(giv)
            base = f"{inits} {fam_norm}" if inits else fam_norm
            return f"{base} {gen_suffix}" if gen_suffix else base
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, gen_suffix = split
        fam_norm = normalize_surname_case(family)
        inits = given_initials(given)
        base = f"{inits} {fam_norm}" if inits else fam_norm
        return f"{base} {gen_suffix}" if gen_suffix else base
    return cleaned


def format_natural_initials_list(
    raw: object,
    style: Mapping[str, Any] | None = None,
) -> tuple[str, int]:
    """Format editor/translator names as ``Initial. Surname`` and return ``(text, count)``."""
    if isinstance(raw, (list, tuple)):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                parts.append(_format_natural_initial_person(normalize_author(item.strip())))
            elif isinstance(item, Mapping):
                org = item.get("organisation")
                if isinstance(org, str) and org.strip():
                    parts.append(org.strip())
                    continue
                family = clean_text(item.get("family")) or ""
                given = clean_text(item.get("given")) or ""
                suffix = clean_text(item.get("suffix")) or ""
                if family and given:
                    given_core, inline_suffix = split_given_suffix(given)
                    eff_suffix = suffix or inline_suffix
                    inits = given_initials(given_core)
                    fam_norm = normalize_surname_case(family)
                    base = f"{inits} {fam_norm}" if inits else fam_norm
                    parts.append(f"{base} {eff_suffix}" if eff_suffix else base)
                elif family:
                    parts.append(family)
        parts = [p for p in parts if p]
        return (join_authors(parts, style), len(parts))
    text = clean_text(raw)
    if not text:
        return ("", 0)
    if is_organisation_name(text):
        return (text, 1)
    chunks = _split_identity_authors(normalize_author(text))
    parts = [_format_natural_initial_person(chunk) for chunk in chunks if chunk.strip()]
    parts = [p for p in parts if p]
    return (join_authors(parts, style), len(parts))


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
    """Normalize a personal author to ``family, initials[, suffix]``."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    if is_organisation_name(cleaned):
        return cleaned
    if "," in cleaned:
        subparts = _comma_parts(cleaned)
        inv = _parse_inverted_sequence(subparts, allow_given_words=True)
        if inv is not None and len(inv) == 1:
            fam, giv, gen_suffix = inv[0]
            return _format_person_entry(fam, giv, gen_suffix)
        family, given = (part.strip() for part in cleaned.split(",", 1))
        if family and given:
            given_core, inline_suffix = split_given_suffix(given)
            return _format_person_entry(family, given_core, inline_suffix)
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, gen_suffix = split
        return _format_person_entry(family, given, gen_suffix)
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
        inv = _parse_inverted_sequence(subparts, allow_given_words=(len(subparts) <= 3))
        if inv is not None:
            chunks.extend(
                f"{fam}, {giv}, {suf}" if suf else f"{fam}, {giv}" for fam, giv, suf in inv
            )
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
                    gen_suffix = clean_text(record.get("suffix")) or ""
                    if given and family:
                        given_core, inline_suffix = split_given_suffix(given)
                        if not gen_suffix and inline_suffix:
                            given = given_core
                            gen_suffix = inline_suffix
                        piece = _format_person_entry(family, given, gen_suffix)
                    else:
                        piece = (
                            f"{family}, {gen_suffix}" if family and gen_suffix else (family or "")
                        )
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
    author = strip_trailing_editor_paren(author)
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
    stype = normalize_source_type(
        clean_str(source.get("source_type")) or clean_str(source.get("type"))
    )
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        lead = clean_text(source.get("title")) or clean_text(source.get("legal_citation")) or ""
        return "legal:" + lead.casefold()
    if is_ctr_film_or_tv_title_led(source):
        lead = clean_text(source.get("title")) or clean_text(source.get("container")) or ""
        return "title:" + lead.casefold()
    source = _effective_av_or_social_source(source)
    ed_view = _standalone_editor_source(source)
    if ed_view is not None:
        source = ed_view
    if is_anonymous_periodical(source):
        return "periodical:" + (clean_text(source.get("container")) or "").casefold()
    organisation = _organisation_name(source)
    if organisation:
        return "org:" + organisation.casefold()
    identity = _identity_author(source)
    if identity:
        return "person:" + identity.casefold()
    if stype == SourceType.SOCIAL_MEDIA:
        handle = normalize_handle(clean_str(source.get("handle")))
        if handle:
            return "handle:" + handle.casefold()
    return "title:" + (clean_text(source.get("title")) or "").casefold()


def lead_surname(author: str) -> str:
    """Lead author's surname, preserving single-author and inverted 'Surname, Initials' behavior."""
    if not author:
        return ""
    cleaned = _ET_AL.sub("", author.strip()).strip()
    if cleaned.endswith(")"):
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
        split = split_natural_person_parts(chunk)
        if split is not None:
            family, given, gen_suffix = split
            initials = given_initials(given)
            if not initials:
                return ""
            parts.append(
                f"{family}, {initials}, {gen_suffix}" if gen_suffix else f"{family}, {initials}"
            )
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
