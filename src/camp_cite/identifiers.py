"""Pure identifier canonicalization and validation helpers (DOI, URL, ISBN, ISSN, PMID, arXiv)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

_DOI_URL = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/)", re.IGNORECASE)
_DOI_LABEL = re.compile(r"^doi:\s*", re.IGNORECASE)
_ISBN_PREFIX = re.compile(r"^isbn(?:[-\s]?(?:10|13))?[:\s]*", re.IGNORECASE)
_ISSN_PREFIX = re.compile(r"^issn[:\s]*", re.IGNORECASE)
_PMID_PREFIX = re.compile(
    r"^(?:pmid[:\s]*|https?://(?:www\.)?pubmed\.ncbi\.nlm\.nih\.gov/)",
    re.IGNORECASE,
)
_ARXIV_PREFIX = re.compile(
    r"^(?:arxiv[:\s]*|https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/)",
    re.IGNORECASE,
)
_ARXIV_MODERN = re.compile(r"^\d{4}\.\d{4,5}(?:v\d+)?$", re.IGNORECASE)
_ARXIV_LEGACY = re.compile(r"^[a-z-]+(?:\.[a-z-]+)?/\d{7}(?:v\d+)?$", re.IGNORECASE)


def _scalar_text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return ""


def canonical_doi(value: object) -> str:
    """DOI with the URL and ``doi:`` label removed, trailing dot dropped, case folded."""
    raw = _scalar_text(value).casefold()
    while raw:
        updated = _DOI_LABEL.sub("", _DOI_URL.sub("", raw)).strip().rstrip(".")
        if updated == raw:
            break
        raw = updated
    if not raw:
        return ""
    if (
        "://" in raw
        or "?" in raw
        or "#" in raw
        or "\\" in raw
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw)
    ):
        return ""
    segments = raw.split("/")
    if any(seg in {"..", "."} for seg in segments):
        return ""
    return raw


def canonical_url(value: object) -> str:
    """Normalize an HTTP/HTTPS URL, stripping default ports and trailing sentence punctuation."""
    raw = _scalar_text(value).rstrip(".,;)")
    if not raw:
        return ""
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        return ""
    hostname = (parts.hostname or "").lower()
    if not hostname or "." not in hostname and hostname != "localhost":
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password is not None:
            userinfo += f":{parts.password}"
        userinfo += "@"
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = f"{userinfo}{host_display}"
    else:
        netloc = f"{userinfo}{host_display}:{port}"
    return urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment))


def _valid_isbn10(digits: str) -> bool:
    if len(digits) != 10:
        return False
    total = 0
    for idx, ch in enumerate(digits):
        if idx == 9 and ch == "X":
            val = 10
        elif ch.isdigit():
            val = int(ch)
        else:
            return False
        total += (10 - idx) * val
    return total % 11 == 0


def _valid_isbn13(digits: str) -> bool:
    if len(digits) != 13 or not digits.isdigit():
        return False
    if not digits.startswith(("978", "979")):
        return False
    total = sum(int(ch) * (1 if idx % 2 == 0 else 3) for idx, ch in enumerate(digits))
    return total % 10 == 0


def normalize_isbn(value: object) -> str:
    """Return a validated compact ISBN-10 or ISBN-13 string, or empty string when invalid."""
    raw = _scalar_text(value)
    if not raw:
        return ""
    cleaned = _ISBN_PREFIX.sub("", raw).strip()
    compact = re.sub(r"[-\s\u2010\u2011\u2013]+", "", cleaned).upper()
    if _valid_isbn13(compact) or _valid_isbn10(compact):
        return compact
    return ""


def normalize_issn(value: object) -> str:
    """Return a validated canonical ``XXXX-XXXX`` ISSN, or empty string when invalid."""
    raw = _scalar_text(value)
    if not raw:
        return ""
    cleaned = _ISSN_PREFIX.sub("", raw).strip()
    compact = re.sub(r"[-\s\u2010\u2011\u2013]+", "", cleaned).upper()
    if len(compact) != 8:
        return ""
    total = 0
    for idx, ch in enumerate(compact):
        if idx == 7 and ch == "X":
            val = 10
        elif ch.isdigit():
            val = int(ch)
        else:
            return ""
        total += (8 - idx) * val
    if total % 11 != 0:
        return ""
    return f"{compact[:4]}-{compact[4:]}"


def normalize_pmid(value: object) -> str:
    """Return a validated PubMed ID digit string, or empty string when invalid."""
    raw = _scalar_text(value)
    if not raw:
        return ""
    cleaned = _PMID_PREFIX.sub("", raw).strip().rstrip("/")
    if cleaned.isdigit() and 1 <= len(cleaned) <= 10 and cleaned != "0":
        return str(int(cleaned))
    return ""


def normalize_arxiv_id(value: object) -> str:
    """Return a validated canonical arXiv identifier, or empty string when invalid."""
    raw = _scalar_text(value)
    if not raw:
        return ""
    cleaned = _ARXIV_PREFIX.sub("", raw).strip().rstrip("/")
    if cleaned.casefold().endswith(".pdf"):
        cleaned = cleaned[:-4]
    if _ARXIV_MODERN.fullmatch(cleaned):
        return cleaned.lower()
    if _ARXIV_LEGACY.fullmatch(cleaned):
        return cleaned.lower()
    return ""
