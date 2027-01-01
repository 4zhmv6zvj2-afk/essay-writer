"""Personal-author, DOI, and publisher matching helpers for gathered sources."""

from __future__ import annotations

import re
import unicodedata

from essay_writer.citations.textutil import fold_name
from essay_writer.research.sources import (
    canonical_doi,
    is_organisation_name,
    split_natural_person,
    structured_authors,
)

_BV_SUFFIX = re.compile(r"\b(?:b\.\s*v\.?|bv\.?)(?![a-z0-9])")


def norm_personal_piece(value: str) -> str:
    return (
        unicodedata.normalize("NFC", fold_name(value))
        .strip()
        .rstrip(".")
        .strip()
        .casefold()
        .replace("i\u0307", "i")
    )


def norm_bv_text(value: str) -> str:
    collapsed = (
        re.sub(r"\s+", " ", unicodedata.normalize("NFC", fold_name(value))).strip().casefold()
    )
    return _BV_SUFFIX.sub("bv", collapsed)


def doi_in_gathered_text(raw_doi: str, folded: str, no_space_folded: str) -> bool:
    canon = canonical_doi(raw_doi)
    if not canon:
        return raw_doi.casefold() in folded
    if canon in folded:
        return True
    compact = re.sub(r"\s+", "", canon)
    return bool(compact) and compact in no_space_folded


def fold_for_author_match(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text)
    return (
        unicodedata.normalize("NFC", fold_name(collapsed))
        .replace("\u2011", "-")
        .replace("\u0130", "I")
        .replace("i\u0307", "i")
    )


def _surname_pattern(surname: str, *, require_cap: bool) -> str:
    if not require_cap:
        return rf"(?i:{re.escape(surname)})"
    parts = surname.split()
    if not parts:
        return rf"(?i:{re.escape(surname)})"
    last = parts[-1]
    last_pat = f"{re.escape(last[0].upper())}(?i:{re.escape(last[1:])})"
    if len(parts) == 1:
        return last_pat
    prefix = " ".join(parts[:-1])
    return rf"(?i:{re.escape(prefix)}\s+){last_pat}"


def _given_sequence_pattern(tokens: list[str], *, inverted: bool) -> str:
    pieces: list[str] = []
    last_idx = len(tokens) - 1
    for idx, tok in enumerate(tokens):
        is_last = idx == last_idx
        if len(tok) == 1:
            upper = re.escape(tok.upper())
            if is_last and inverted:
                pieces.append(rf"{upper}(?:\.|[^\W\d_]*)")
            else:
                pieces.append(rf"(?:{upper}\.[\s\-]*|{upper}[^\W\d_]*[\s\-]+)")
        else:
            escaped = re.escape(tok)
            if is_last and inverted:
                pieces.append(rf"(?i:{escaped})")
            else:
                pieces.append(rf"(?i:{escaped})[\s\-]+")
    return "".join(pieces)


def _person_in_gathered_text(given: list[str], surname: str, collapsed_text: str) -> bool:
    if not given or not surname:
        return False
    initials_only = all(len(tok) == 1 for tok in given)
    surname_pat = _surname_pattern(surname, require_cap=initials_only)
    given_first = _given_sequence_pattern(given, inverted=False)
    middle = r"(?:(?!(?i:and)\b)[^\W\d_]+\.?[\s\-]+){0,1}" if len(given) == 1 else ""
    natural_pat = rf"(?<![^\W\d_]){given_first}{middle}{surname_pat}(?![^\W\d_])"
    if re.search(natural_pat, collapsed_text) is not None:
        return True
    given_inv = _given_sequence_pattern(given, inverted=True)
    inverted_pat = rf"(?<![^\W\d_]){surname_pat},\s*{given_inv}(?![^\W\d_])"
    return re.search(inverted_pat, collapsed_text) is not None


def multi_author_in_gathered_text(claimed: str, collapsed_text: str) -> bool:
    people = _parse_personal_authors(claimed)
    if not people:
        return False
    return all(
        _person_in_gathered_text(given, surname, collapsed_text) for given, surname in people
    )


def _tokenize_given(given: str) -> list[str]:
    cleaned = norm_personal_piece(given)
    if not cleaned:
        return []
    tokens: list[str] = []
    for raw_part in re.split(r"[\s.\-]+", cleaned):
        part = raw_part.strip(",;:")
        if not part:
            continue
        if not any(ch.isalpha() for ch in part):
            return []
        tokens.append(part)
    return tokens


def _personal_pair(family_raw: str, given_raw: str) -> tuple[list[str], str] | None:
    if is_organisation_name(f"{family_raw}, {given_raw}") or is_organisation_name(family_raw):
        return None
    surname = norm_personal_piece(family_raw)
    given = _tokenize_given(given_raw)
    if not surname or not given or not any(ch.isalpha() for ch in surname):
        return None
    return given, surname


def _split_dual_natural_person(family: str, given: str) -> list[tuple[list[str], str]] | None:
    left_nat = split_natural_person(family)
    right_nat = split_natural_person(given)
    if left_nat is None or right_nat is None:
        return None
    pair: list[tuple[list[str], str]] = []
    for nat_family, nat_given in (left_nat, right_nat):
        person = _personal_pair(nat_family, nat_given)
        if person is None:
            return None
        pair.append(person)
    return pair


def _parse_personal_authors(raw: str) -> list[tuple[list[str], str]] | None:
    text = raw.strip()
    if not text:
        return None
    if ";" in text:
        normalized = "; ".join(
            re.sub(r"^(?:and|&)\s+", "", part.strip(), flags=re.IGNORECASE)
            for part in text.split(";")
            if part.strip()
        )
    else:
        normalized = text
    parsed = structured_authors(normalized)
    if not parsed or any(item.get("et_al") is True for item in parsed):
        return None
    people: list[tuple[list[str], str]] = []
    for item in parsed:
        if item.get("organisation"):
            return None
        family = item.get("family")
        given = item.get("given")
        if not isinstance(family, str) or not isinstance(given, str):
            return None
        if len(parsed) == 1 and ";" not in normalized:
            dual = _split_dual_natural_person(family, given)
            if dual is not None:
                people.extend(dual)
                continue
        person = _personal_pair(family, given)
        if person is None:
            return None
        people.append(person)
    return people or None


def _given_token_compatible(left: str, right: str) -> bool:
    if left == right:
        return True
    if len(left) == 1 and right.startswith(left):
        return True
    return len(right) == 1 and left.startswith(right)


def reconcilable_personal_author(claimed: str, remembered: str) -> bool:
    """True when claimed and remembered name the same personal authors in order
    with exact (case-insensitive, accent-aware) surnames and compatible
    given-name/initial abbreviations or expansions."""
    left = _parse_personal_authors(claimed)
    right = _parse_personal_authors(remembered)
    if left is None or right is None or len(left) != len(right):
        return False
    for (left_given, left_surname), (right_given, right_surname) in zip(left, right, strict=True):
        if left_surname != right_surname:
            return False
        short, long = (
            (left_given, right_given)
            if len(left_given) <= len(right_given)
            else (right_given, left_given)
        )
        if not short:
            return False
        if not all(_given_token_compatible(a, b) for a, b in zip(short, long, strict=False)):
            return False
    return True
