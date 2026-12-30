"""Typed coercion and serialization helpers for CTR 13th optional SourceCard fields."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final, TypedDict

from camp_cite.model import Contributor, SourceCard
from camp_cite.names import (
    is_generational_suffix,
    is_initials_only,
    is_organisation_name,
    is_personal_given_token,
    is_static_order_person_string,
    split_given_dropping_particle,
    split_given_suffix,
    split_natural_person_parts,
    split_trailing_editor_paren,
)


def _merge_suffix_segments(raw_segs: list[str]) -> list[str]:
    segs: list[str] = []
    for seg in raw_segs:
        if is_generational_suffix(seg) and segs:
            segs[-1] = f"{segs[-1]}, {seg}"
        else:
            segs.append(seg)
    return segs


def _is_bare_surname_token(segment: str) -> bool:
    return (
        len(segment.split()) == 1
        and "." not in segment
        and not is_initials_only(segment)
        and not is_generational_suffix(segment)
    )


def _is_given_pair_segment(segment: str) -> bool:
    given_part, _suf = split_given_suffix(segment)
    given_part = given_part.rstrip(",").strip()
    if is_initials_only(given_part):
        return True
    tokens = given_part.split()
    return bool(tokens) and all(is_personal_given_token(tok) for tok in tokens)


def _all_natural_full_names(segs: list[str]) -> bool:
    return all(
        len(seg.split()) >= 2
        and not is_initials_only(seg)
        and split_natural_person_parts(seg) is not None
        for seg in segs
    )


def _pair_initials_segments(segs: list[str]) -> list[str]:
    out: list[str] = []
    idx = 0
    while idx < len(segs):
        if idx + 1 < len(segs):
            given_part, _suf = split_given_suffix(segs[idx + 1])
            if is_initials_only(given_part.rstrip(",").strip()):
                out.append(f"{segs[idx]}, {segs[idx + 1]}")
                idx += 2
                continue
        out.append(segs[idx])
        idx += 1
    return out


def split_comma_author_chunk(chunk: str) -> list[str]:
    """Split a comma-separated author chunk into individual contributor strings."""
    if "," not in chunk:
        return [chunk]
    raw_segs = [seg.strip() for seg in chunk.split(",") if seg.strip()]
    segs = _merge_suffix_segments(raw_segs)
    if len(segs) <= 1:
        return [chunk]
    if len(segs) >= 4 and len(segs) % 2 == 0:
        if all(_is_given_pair_segment(segs[idx]) for idx in range(1, len(segs), 2)):
            return [f"{segs[i]}, {segs[i + 1]}" for i in range(0, len(segs), 2)]
    if len(segs) >= 3 and any(
        is_initials_only(split_given_suffix(seg)[0].rstrip(",").strip()) for seg in segs[1:]
    ):
        return _pair_initials_segments(segs)
    if _all_natural_full_names(segs):
        return segs
    if len(segs) >= 3 and len(segs) % 2 == 1 and all(_is_bare_surname_token(seg) for seg in segs):
        return segs
    return [chunk]


def split_author_string_parts(text: str, conjunction_re: re.Pattern[str]) -> list[str]:
    """Split a plain-text author string into contributor segments across semicolons, conjunctions, and commas."""
    if ";" in text:
        return [p.strip() for p in text.split(";") if p.strip()]
    conj_parts = [
        cleaned
        for raw_part in conjunction_re.split(text)
        if (cleaned := raw_part.strip().rstrip(",").strip())
    ]
    if (
        len(conj_parts) >= 2
        and "," in conj_parts[0]
        and all("," not in p and _is_bare_surname_token(p) for p in conj_parts[1:])
    ):
        first_segs = [seg.strip() for seg in conj_parts[0].split(",") if seg.strip()]
        if len(first_segs) >= 2 and all(_is_bare_surname_token(seg) for seg in first_segs):
            return first_segs + conj_parts[1:]
    parts: list[str] = []
    for part in conj_parts:
        parts.extend(split_comma_author_chunk(part))
    return parts


def strip_author_editor_role(text: str, role: str) -> tuple[str, str]:
    """Strip a trailing ``(ed.)`` / ``(eds)`` marker on an author string and promote role to editor."""
    if role != "author":
        return text, role
    body, ed_marker = split_trailing_editor_paren(text)
    if ed_marker and body:
        return body, "editor"
    return text, role


class CtrOptionalFields(TypedDict):
    """Typed kwargs for the seven CTR 13th optional fields on ``SourceCard``."""

    ctr_section: str
    original_language: str
    reprint_note: str
    medium: str
    recipient: str
    description: str
    in_text_only: bool


_CTR_TEXT_SPECS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("ctr_section", ("ctr_section", "ctrSection"), 40),
    ("original_language", ("original_language", "originalLanguage"), 80),
    ("reprint_note", ("reprint_note", "reprintNote"), 240),
    ("medium", ("medium",), 120),
    ("recipient", ("recipient",), 240),
    ("description", ("description",), 1000),
)

_EXTENDED_TEXT_ATTRS: tuple[str, ...] = (
    "handle",
    "translated_title",
    "part_label",
    "jurisdiction",
    "legal_citation",
    "court",
    "ctr_section",
    "original_language",
    "reprint_note",
    "medium",
    "recipient",
    "description",
)


def apply_extended_and_ctr_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Populate extended handbook and CTR 13th optional fields on a serialized mapping."""
    for attr in _EXTENDED_TEXT_ATTRS:
        val = str(getattr(card, attr)).strip()
        if val:
            out[attr] = val
    if card.descriptors:
        out["descriptors"] = list(card.descriptors)
    if card.in_text_only:
        out["in_text_only"] = True
    if card.source_origin:
        out["source_origin"] = card.source_origin


def _first_sanitized(
    source: Mapping[str, Any],
    keys: tuple[str, ...],
    max_len: int,
    *,
    clean_scalar_fn: Callable[[object], str],
    sanitize_fn: Callable[..., str],
) -> str:
    for key in keys:
        val = sanitize_fn(clean_scalar_fn(source.get(key)), max_len=max_len)
        if val:
            return val
    return ""


def extract_ctr_optional_fields(
    source: Mapping[str, Any],
    *,
    clean_scalar_fn: Callable[[object], str],
    sanitize_fn: Callable[..., str],
    is_truthy_fn: Callable[[object], bool],
) -> CtrOptionalFields:
    """Coerce snake_case and camelCase CTR 13th optional fields from a mapping."""
    values: dict[str, str] = {
        field_name: _first_sanitized(
            source,
            aliases,
            max_len,
            clean_scalar_fn=clean_scalar_fn,
            sanitize_fn=sanitize_fn,
        )
        for field_name, aliases, max_len in _CTR_TEXT_SPECS
    }
    in_text_raw = source.get("in_text_only")
    if in_text_raw is None:
        in_text_raw = source.get("inTextOnly")
    return {
        "ctr_section": values["ctr_section"],
        "original_language": values["original_language"],
        "reprint_note": values["reprint_note"],
        "medium": values["medium"],
        "recipient": values["recipient"],
        "description": values["description"],
        "in_text_only": is_truthy_fn(in_text_raw),
    }


_TRAILING_ABBREV_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|Ph\.D\.|et\s++al\.|etc\.|Inc\.|Ltd\.|Corp\.|Jr\.|Sr\.)$",
    re.IGNORECASE,
)


def strip_trailing_redundant_dots(s: str) -> tuple[str, int]:
    idx = len(s) - 1
    dots = 0
    while idx >= 0:
        ch = s[idx]
        if ch == ".":
            dots += 1
        elif not ch.isspace():
            break
        idx -= 1
    return s[: idx + 1], dots


def collapse_trailing_redundant_dots(text: str) -> str:
    s = text.strip()
    if not s or not s.endswith("."):
        return s
    head, dots = strip_trailing_redundant_dots(s)
    return f"{head}." if dots >= 2 else s


def normalize_container_title(text: str) -> str:
    """Collapse trailing redundant dots on a container title while preserving abbreviations."""
    s = text.strip()
    if not s or not s.endswith("."):
        return s
    head, dots = strip_trailing_redundant_dots(s)
    if dots < 2:
        return s
    collapsed = f"{head}."
    return collapsed if _TRAILING_ABBREV_RE.search(collapsed) else head.rstrip()


_ATTACHED_PARTICLE_ENDINGS: Final[tuple[str, ...]] = ("-", "\u2010", "'", "\u2019")
_ATTACHED_SURNAME_PARTICLE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:al|el|ul|ben|ibn)[-\u2010]|[dlo]['\u2019])(?=[A-Z\u00C0-\u00D6\u00D8-\u00DE])"
)


def is_author_start_token(token: str) -> bool:
    """True when ``token`` starts with an uppercase/caseless letter or attached particle surname."""
    if not token:
        return False
    first = token[0]
    if first.isalpha() and not first.islower():
        return True
    return _ATTACHED_SURNAME_PARTICLE_RE.match(token) is not None


def join_non_dropping_particle(particle: str, family: str) -> str:
    """Join a surname particle to ``family`` without inserting a space after hyphens or apostrophes."""
    if not particle:
        return family
    if not family:
        return particle
    if particle.endswith(_ATTACHED_PARTICLE_ENDINGS):
        if family.casefold().startswith(particle.casefold()):
            return family
        return f"{particle}{family}"
    if family.casefold().startswith(particle.casefold() + " "):
        return family
    return f"{particle} {family}"


def strip_non_dropping_particle(particle: str, family: str) -> str:
    """Strip a leading ``particle`` off ``family`` matching ``join_non_dropping_particle``."""
    if not particle or not family:
        return family
    if particle.endswith(_ATTACHED_PARTICLE_ENDINGS):
        if family.casefold().startswith(particle.casefold()) and len(family) > len(particle):
            return family[len(particle) :].strip()
        return family
    if family.casefold().startswith(particle.casefold() + " "):
        return family[len(particle) + 1 :].strip()
    return family


def parse_contributor_string(
    cleaned: str,
    *,
    is_org: bool,
    role: str,
) -> Contributor:
    """Parse a sanitized plain-text contributor string into a ``Contributor``."""
    if is_org or is_organisation_name(cleaned):
        return Contributor(family=cleaned, literal=cleaned, is_organisation=True, role=role)
    if "," in cleaned:
        family, rest = (p.strip() for p in cleaned.split(",", 1))
        given, suffix = split_given_suffix(rest)
        given, dropping_particle = split_given_dropping_particle(given)
        return Contributor(
            family=family,
            given=collapse_trailing_redundant_dots(given),
            dropping_particle=dropping_particle,
            suffix=suffix,
            role=role,
        )
    if is_static_order_person_string(cleaned):
        return Contributor(family=cleaned, literal=cleaned, static_ordering=True, role=role)
    split = split_natural_person_parts(cleaned)
    if split is not None:
        family, given, suffix = split
        return Contributor(
            family=family,
            given=collapse_trailing_redundant_dots(given),
            suffix=suffix,
            role=role,
        )
    return Contributor(
        family=cleaned,
        literal=cleaned,
        is_mononym=(len(cleaned.split()) == 1),
        role=role,
    )


def apply_card_id_output_fields(
    card: SourceCard,
    out: dict[str, Any],
    id_fields: tuple[str, ...],
    strip_fn: Callable[[str], str],
) -> None:
    """Copy identifier fields onto a mapping, stripping controls from ``doi`` and ``url``."""
    for attr in id_fields:
        if val := getattr(card, attr).strip():
            if attr in {"doi", "url"}:
                if cleaned_id := strip_fn(val):
                    out[attr] = cleaned_id
            else:
                out[attr] = val
