"""Shared personal-name token, initial, generational-suffix, and folding primitives."""

from __future__ import annotations

import re

_INITIAL_SPLIT = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")

ROMAN_SUFFIXES = frozenset({"II", "III", "IV", "VI", "VII", "VIII"})
GENERATIONAL_SUFFIXES = ROMAN_SUFFIXES | frozenset({"Jr", "Jr.", "Sr", "Sr."})


def fold_name(text: str) -> str:
    """Match a name when the only difference is an apostrophe or hyphen U+2010."""
    return text.replace("\u2019", "'").replace("\u2018", "'").replace("\u2010", "-")


def is_initial_token(token: str) -> bool:
    """True when ``token`` is a single uppercase initial or dotted initials (e.g. ``J.``, ``J.A.``)."""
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


def is_initials_only(value: str) -> bool:
    """True when every whitespace-delimited token in ``value`` is an initial token."""
    words = value.split()
    return bool(words) and all(is_initial_token(word) for word in words)


def is_generational_suffix(token: str) -> bool:
    """True when ``token`` is a personal generational suffix (e.g. ``Jr.``, ``Sr.``, ``III``)."""
    return token.strip() in GENERATIONAL_SUFFIXES


def split_given_suffix(value: str) -> tuple[str, str]:
    """Split a trailing generational suffix off a given-name/initials segment."""
    words = value.strip().split()
    if len(words) >= 2 and is_generational_suffix(words[-1]):
        return " ".join(words[:-1]).rstrip(",").strip(), words[-1]
    return value.strip(), ""


def is_personal_given_token(token: str) -> bool:
    """True when ``token`` looks like a personal given name or initial."""
    if not token or any(ch.isdigit() or ch in "()[]" for ch in token):
        return False
    if is_initial_token(token):
        return True
    return any(ch.islower() for ch in token)
