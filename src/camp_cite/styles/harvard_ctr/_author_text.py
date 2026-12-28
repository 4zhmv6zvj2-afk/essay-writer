"""Scalar cleaning, initial extraction, surname normalization, and CTR AV title-led helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.coerce import normalize_source_type, sanitize_text_field
from camp_cite.model import SourceType
from camp_cite.names import (
    ET_AL_TAIL as _ET_AL,
)
from camp_cite.names import (
    is_all_caps_surname_word,
    is_generational_suffix,
    is_organisation_name,
    normalize_surname_case,
    split_given_suffix,
    split_natural_person,
    split_trailing_editor_paren,
    title_caps_surname_word,
)
from camp_cite.styles._author_common import normalize_role as _normalize_role

__all__ = [
    "clean_genre_key",
    "clean_str",
    "clean_text",
    "given_initials",
    "is_ctr_film_or_tv_title_led",
    "is_ctr_tv_source",
    "normalize_author",
    "normalize_role_ctr",
]

_CONJUNCTION = re.compile(r"(?<!\s)\s++(?:and|&)\s++", re.IGNORECASE)
_CONJUNCTION_CAPTURE = re.compile(r"((?<!\s)\s++(?:and|&)\s++)", re.IGNORECASE)
_HYPHEN_CHARS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-"})
_INITIAL_SEP = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")
_FILM_GENRES = frozenset({"film", "movie", "motion picture"})
_TV_GENRE_HINTS = ("tv", "television", "broadcast")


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


def _is_valid_inverted_given(fam: str, given_core: str, *, allow_given_words: bool) -> bool:
    if not given_core or is_generational_suffix(given_core):
        return False
    if _is_loose_initial_part(given_core):
        return True
    if not allow_given_words:
        return False
    if not all(_is_personal_given_token(tok) for tok in given_core.split()):
        return False
    return not (
        split_natural_person(fam) is not None and split_natural_person(given_core) is not None
    )


def _is_invalid_inverted_family(fam: str, raw_given: str) -> bool:
    return (
        is_generational_suffix(fam)
        or is_organisation_name(fam)
        or is_organisation_name(raw_given)
        or _is_loose_initial_part(fam)
        or any(ch.isdigit() or ch in "()[]" for ch in fam)
    )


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
        if _is_invalid_inverted_family(fam, raw_given):
            return None
        given_core, inline_suffix = split_given_suffix(raw_given)
        if not _is_valid_inverted_given(fam, given_core, allow_given_words=allow_given_words):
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


def _normalize_two_part_inverted(parts: Sequence[str]) -> str | None:
    given_core, inline_suffix = split_given_suffix(parts[1])
    if not inline_suffix and _multi_word_natural(parts[0]) and _multi_word_natural(parts[1]):
        return ", ".join(_normalize_natural_person(part) for part in parts)
    if _is_valid_two_part_inverted(parts[0], parts[1], given_core):
        return f"{normalize_surname_case(parts[0])}, {parts[1]}"
    return None


def _is_valid_two_part_inverted(first: str, second: str, given_core: str) -> bool:
    if is_organisation_name(first) or is_organisation_name(second):
        return False
    if not given_core or is_generational_suffix(given_core):
        return False
    return _is_loose_initial_part(given_core) or all(
        _is_personal_given_token(tok) for tok in given_core.split()
    )


def _rebuild_inverted_multi(parts: Sequence[str], inv_multi: Sequence[tuple[str, str, str]]) -> str:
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
    return ", ".join(rebuilt)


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
        maybe = _normalize_two_part_inverted(parts)
        if maybe is None:
            return chunk
        result = maybe
    elif (
        len(parts) == 3
        and is_generational_suffix(parts[2])
        and _parse_inverted_sequence(parts, allow_given_words=True) is not None
    ):
        result = f"{normalize_surname_case(parts[0])}, {parts[1]}, {parts[2]}"
    elif (inv_multi := _parse_inverted_sequence(parts, allow_given_words=False)) is not None:
        result = _rebuild_inverted_multi(parts, inv_multi)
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
        return _normalize_semicolon_authors(head) + tail_suffix
    if _CONJUNCTION_CAPTURE.search(head):
        return _normalize_conjunction_authors(head) + tail_suffix
    if "," in head:
        return _normalize_inverted_chunk(head) + tail_suffix
    return _normalize_natural_person(head) + tail_suffix


def _normalize_semicolon_authors(head: str) -> str:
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
    return ";".join(pieces)


def _normalize_conjunction_authors(head: str) -> str:
    tokens = _CONJUNCTION_CAPTURE.split(head)
    rendered: list[str] = []
    for index, token in enumerate(tokens):
        if index % 2 == 1:
            rendered.append(token)
        elif "," in token:
            rendered.append(_normalize_inverted_chunk(token))
        else:
            rendered.append(_normalize_natural_person(token))
    return "".join(rendered)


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


def clean_genre_key(value: object) -> str:
    """Sanitize a genre/descriptor string before branch comparisons."""
    return sanitize_text_field(clean_str(value), max_len=120).strip("[]").strip().casefold()


def normalize_role_ctr(value: object) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return _normalize_role(value, clean_fn=clean_str)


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
    return ("season" in part_low or "series" in part_low) and "episode" in part_low


def is_ctr_film_or_tv_title_led(source: Mapping[str, Any]) -> bool:
    """True when a Harvard CTR audiovisual source is title-led (films & TV programmes/episodes)."""
    raw_type = (clean_str(source.get("source_type")) or clean_str(source.get("type"))).casefold()
    if normalize_source_type(raw_type) != SourceType.AUDIOVISUAL:
        return False
    genre_low = clean_genre_key(source.get("genre"))
    raw_orig = (
        clean_str(source.get("raw_source_type") or source.get("type")).casefold().replace("-", "_")
    )
    if genre_low in _FILM_GENRES or raw_orig in {"film", "movie", "motion_picture"}:
        return True
    if is_ctr_tv_source(source):
        return True
    if "podcast" in genre_low or "video" in genre_low or "webinar" in genre_low:
        return False
    other = source.get("other_contributors")
    if isinstance(other, (list, tuple)) and not clean_text(source.get("container")):
        return any(
            isinstance(item, Mapping) and normalize_role_ctr(item.get("role")) == "director"
            for item in other
        )
    return False
