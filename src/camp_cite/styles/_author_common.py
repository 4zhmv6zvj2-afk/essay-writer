"""Shared contributor formatting, initials, sorting, and in-text author helpers."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

from camp_cite.model import Contributor
from camp_cite.styles._shared_helpers import clean_str as _clean_str

_LEADING_ARTICLE_RE: Final[re.Pattern[str]] = re.compile(r"^(?:a|an|the)\s++", re.IGNORECASE)
_HYPHEN_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[-\u2010\u2011\u2012\u2013]")
_DOT_SPACE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[.\s]++")
_STACKED_ALL_CAPS_INITIALS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,5}$")
_ASCII_VOWELS: Final[frozenset[str]] = frozenset("AEIOU")
_CJK_HAN_RE: Final[re.Pattern[str]] = re.compile(
    r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ebef]++$"
)


def split_cjk_han_full_name(
    contributor: Contributor,
    *,
    clean_fn: Callable[[str], str] = _clean_str,
) -> str | None:
    """Return ``family + given`` for split CJK Han personal names, else ``None``."""
    if (
        contributor.is_organisation
        or contributor.is_mononym
        or contributor.static_ordering
        or clean_fn(contributor.non_dropping_particle)
        or clean_fn(contributor.dropping_particle)
        or clean_fn(contributor.suffix)
    ):
        return None
    family = "".join(clean_fn(contributor.family).split())
    given = "".join(clean_fn(contributor.given).split())
    if not family or not given:
        return None
    if _CJK_HAN_RE.fullmatch(family) is None or _CJK_HAN_RE.fullmatch(given) is None:
        return None
    return f"{family}{given}"


def probe_creator_sort_key(
    contributor: Contributor,
    *,
    initials_fn: Callable[[str], str],
    fold_fn: Callable[[str], str],
) -> tuple[str, str]:
    """Return a ``(surname, initials)`` probe sort key aligned with Lean wire encoding."""
    if (cjk_name := split_cjk_han_full_name(contributor)) is not None:
        return (fold_fn(cjk_name), "")
    return (
        fold_fn(contributor.literal or contributor.family),
        fold_fn(initials_fn(contributor.given)) if not contributor.is_organisation else "",
    )


def strip_leading_article(text: str) -> str:
    """Drop a leading English article ('a', 'an', 'the') for alphabetical sorting."""
    return _LEADING_ARTICLE_RE.sub("", text.strip(), count=1)


def verified_group_abbreviation(
    contributor: Contributor,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Return the verified organisation abbreviation, or empty string if absent."""
    if not contributor.is_organisation:
        return ""
    return clean_fn(contributor.organisation_abbreviation)


def normalize_role(
    role: object,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return "_".join(clean_fn(role).casefold().replace("-", " ").replace("_", " ").split())


def _is_stacked_initials_token(token: str) -> bool:
    if _STACKED_ALL_CAPS_INITIALS_RE.fullmatch(token) is None:
        return False
    if len(token) == 2:
        return True
    return not any(ch in _ASCII_VOWELS or ch == "Y" for ch in token)


def extract_initial_tokens(
    given: str,
    *,
    dotted: bool,
    expand_stacked: bool,
    clean_fn: Callable[[object], str] = _clean_str,
) -> list[str]:
    """Extract personal initials from ``given``, preserving hyphenated initials (``J.-P.`` / ``J-P``)."""
    raw = clean_fn(given)
    if not raw:
        return []
    suffix = "." if dotted else ""
    out: list[str] = []
    for word in raw.split():
        if _HYPHEN_CHARS_RE.search(word):
            sub_initials: list[str] = []
            for part in _HYPHEN_CHARS_RE.split(word):
                cleaned = part.strip("., ")
                if not cleaned:
                    continue
                letters = [ch for ch in cleaned if ch.isalpha()]
                if letters:
                    sub_initials.append(f"{letters[0].upper()}{suffix}")
            if sub_initials:
                out.append("-".join(sub_initials))
            continue

        if "." in word:
            for piece in (p for p in _DOT_SPACE_SPLIT_RE.split(word) if p):
                if expand_stacked and _is_stacked_initials_token(piece):
                    out.extend(f"{ch}{suffix}" for ch in piece)
                else:
                    letters = [ch for ch in piece if ch.isalpha()]
                    if letters:
                        out.append(f"{letters[0].upper()}{suffix}")
            continue

        if expand_stacked and _is_stacked_initials_token(word):
            out.extend(f"{ch}{suffix}" for ch in word)
            continue

        letters = [ch for ch in word if ch.isalpha()]
        if letters:
            out.append(f"{letters[0].upper()}{suffix}")
    return out
