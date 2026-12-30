"""Pure identifier canonicalization and validation helpers (DOI, URL, ISBN, ISSN, PMID, arXiv)."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from typing import Final
from urllib.parse import urlsplit, urlunsplit

from camp_cite.coerce import FORBIDDEN_CONTROL_RANGE

_FORBIDDEN_URL_CONTROL_RE: Final[re.Pattern[str]] = re.compile(
    rf"[\x00-\x1f{FORBIDDEN_CONTROL_RANGE}]"
)
_LEAN_BLANK_FILLERS: Final[frozenset[int]] = frozenset(
    {
        0x00A0,
        0x115F,
        0x1160,
        0x1680,
        0x17B4,
        0x17B5,
        0x200C,
        0x200D,
        0x202F,
        0x205F,
        0x2800,
        0x3000,
        0x3164,
        0xFFA0,
        0xFFFC,
    }
)

MAX_DOI_CHARS: Final[int] = 256
_MAX_DOI_INPUT_CHARS: Final[int] = 2048
_DOI_HOSTS = frozenset({"doi.org", "dx.doi.org", "www.doi.org"})
_DOI_LABEL = re.compile(r"\Adoi:\s*", re.IGNORECASE)
_DOI_LABEL_ASCII_RE: Final[re.Pattern[str]] = re.compile(r"\Adoi: *+", re.IGNORECASE | re.ASCII)
_DOI_PREFIX_STRICT_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:https?://)?(?:dx\.)?doi\.org/(.+)\Z",
    re.IGNORECASE | re.ASCII,
)
_DOI_CANON_HOST_RE: Final[re.Pattern[str]] = re.compile(r"\Ahttps?://(?:dx\.)?doi\.org/(.+)\Z")
_HTTP_SCHEME_STRICT_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(https?)://(.+)\Z", re.IGNORECASE | re.ASCII
)
_AUTH_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[/?#]")
_DOI_REG_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9]{4,}(?:\.[0-9]+)*\Z")
_ILLEGAL_URL_ASCII: Final[frozenset[str]] = frozenset('<>"\\{}|^`')
_IPV6_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF:.")
_DOI_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:https://(?:(?:dx|www)\.)?doi\.org(?::443)?|"
    r"http://(?:(?:dx|www)\.)?doi\.org(?::80)?|"
    r"(?:(?:dx|www)\.)?doi\.org)/(.+)\Z",
    re.IGNORECASE | re.ASCII,
)
_DOI_SAFE_PCT_RE: Final[re.Pattern[str]] = re.compile(r"%(?:2f|28|29|3a|3b)", re.IGNORECASE)
_DOI_SAFE_PCT_MAP: Final[dict[str, str]] = {
    "%2f": "/",
    "%28": "(",
    "%29": ")",
    "%3a": ":",
    "%3b": ";",
}
_DOI_INVISIBLE_TRANS: Final[dict[int, int | None]] = {
    0x200B: None,
    0x200C: None,
    0x200D: None,
    0x2060: None,
    0xFEFF: None,
    **{code: None for code in range(0x80, 0xA0)},
    0x061C: None,
    0x200E: None,
    0x200F: None,
    0x202A: None,
    0x202B: None,
    0x202C: None,
    0x202D: None,
    0x202E: None,
    0x2066: None,
    0x2067: None,
    0x2068: None,
    0x2069: None,
    **{code: None for code in range(0xE0000, 0xE0080)},
}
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


def _extract_doi_url_path(raw: str) -> str | None:
    """Return the DOI path when ``raw`` is a ``doi.org`` or ``dx.doi.org`` URL, else ``None``."""
    text = raw.strip()
    if not text or "\\" in text or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in text):
        return None
    if "://" in text:
        candidate = text
    elif "/" in text and not text.startswith(("/", "//")):
        candidate = f"https://{text}"
    else:
        return None
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        return None
    if (parsed.hostname or "").lower() not in _DOI_HOSTS:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        return None
    if parsed.query or parsed.fragment:
        return None
    path = parsed.path.lstrip("/")
    return path if path else None


def is_doi_url(value: object) -> bool:
    """Return True when ``value`` is a ``doi.org`` or ``dx.doi.org`` URL with a non-empty path."""
    return _extract_doi_url_path(_scalar_text(value)) is not None


def _strip_doi_trailing_punct(raw: str) -> str:
    end = len(raw)
    open_p = raw.count("(")
    close_p = raw.count(")")
    open_b = raw.count("[")
    close_b = raw.count("]")
    while end > 0:
        ch = raw[end - 1]
        if ch in ".,;/":
            end -= 1
        elif ch == ")" and close_p > open_p:
            end -= 1
            close_p -= 1
        elif ch == "]" and close_b > open_b:
            end -= 1
            close_b -= 1
        else:
            break
    return raw[:end]


def canonical_doi(value: object) -> str:
    """Normalise a DOI string to sanitised lowercase bare ``10....`` form (<= 256 chars)."""
    if not isinstance(value, str) or len(value) > _MAX_DOI_INPUT_CHARS:
        return ""
    cleaned = unicodedata.normalize("NFC", value).translate(_DOI_INVISIBLE_TRANS).strip()
    if not cleaned:
        return ""
    for _ in range(6):
        updated = _DOI_LABEL.sub("", cleaned).strip()
        url_match = _DOI_URL_RE.fullmatch(updated)
        if url_match is not None:
            path = url_match.group(1).lstrip("/")
            if "?" in path:
                path = path.split("?", 1)[0]
            if "#" in path:
                path = path.split("#", 1)[0]
            updated = path.strip()
        updated = _DOI_SAFE_PCT_RE.sub(
            lambda m: _DOI_SAFE_PCT_MAP[m.group(0).lower()],
            updated,
        )
        updated = _strip_doi_trailing_punct(updated).strip()
        if updated == cleaned:
            break
        cleaned = updated
        if not cleaned:
            return ""
    cleaned = cleaned.casefold()
    if not cleaned:
        return ""
    if len(cleaned) > MAX_DOI_CHARS:
        cleaned = cleaned[:MAX_DOI_CHARS]
        if any(seg in {".", ".."} for seg in cleaned.split("/")):
            return ""
        cleaned = _strip_doi_trailing_punct(cleaned).strip()
    if (
        not cleaned
        or "://" in cleaned
        or "?" in cleaned
        or "#" in cleaned
        or "\\" in cleaned
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned)
    ):
        return ""
    if any(seg in {".", ".."} for seg in cleaned.split("/")):
        return ""
    return cleaned


def strip_trailing_url_punct(text: str) -> str:
    """Strip trailing sentence punctuation and unmatched closing parentheses from a URL token."""
    raw = text.strip()
    if not raw:
        return ""
    open_p = raw.count("(")
    close_p = raw.count(")")
    end = len(raw)
    while end > 0:
        ch = raw[end - 1]
        if ch in ".,;":
            end -= 1
        elif ch == ")" and close_p > open_p:
            end -= 1
            close_p -= 1
        else:
            break
    return raw[:end]


def canonical_url(value: object) -> str:
    """Normalize an HTTP/HTTPS URL, stripping default ports and trailing sentence punctuation."""
    raw = strip_trailing_url_punct(_scalar_text(value))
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
    if not hostname or ("." not in hostname and hostname != "localhost"):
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


def _is_illegal_url_char(ch: str) -> bool:
    if ch in _ILLEGAL_URL_ASCII:
        return True
    code = ord(ch)
    if code in _LEAN_BLANK_FILLERS or 0x2000 <= code <= 0x200A:
        return True
    if _FORBIDDEN_URL_CONTROL_RE.search(ch) is not None:
        return True
    return ch.isspace()


def _valid_lean_port(port: str) -> bool:
    if not port or port[0] == "0" or len(port) > 5:
        return False
    if not (port.isascii() and port.isdigit()):
        return False
    return 1 <= int(port) <= 65535


def _valid_lean_ipv6(inside: str) -> bool:
    if not inside or any(ch not in _IPV6_CHARS for ch in inside):
        return False
    try:
        ipaddress.IPv6Address(inside)
    except ValueError:
        return False
    return True


def _valid_lean_dns_host(host: str) -> bool:
    if not host or len(host) > 253:
        return False
    for label in host.split("."):
        if not label or len(label) > 63 or label[0] == "-" or label[-1] == "-":
            return False
        if not all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in label):
            return False
    return True


def _valid_lean_authority(auth: str) -> bool:
    if not auth or "@" in auth:
        return False
    if auth.startswith("["):
        end = auth.find("]")
        if end < 0:
            return False
        inside = auth[1:end]
        tail = auth[end + 1 :]
        if not _valid_lean_ipv6(inside):
            return False
        return tail == "" or (tail.startswith(":") and _valid_lean_port(tail[1:]))
    host, sep, port = auth.partition(":")
    if not _valid_lean_dns_host(host):
        return False
    return not sep or _valid_lean_port(port)


def is_valid_lean_url(raw: str) -> bool:
    """Return True when ``raw`` satisfies Lean's ``NormalizedUrl.ofString?`` checks."""
    if not raw or raw.endswith("."):
        return False
    if raw.startswith("https://"):
        rest = raw[8:]
    elif raw.startswith("http://"):
        rest = raw[7:]
    else:
        return False
    if any(_is_illegal_url_char(ch) for ch in rest):
        return False
    auth = _AUTH_SPLIT_RE.split(rest, maxsplit=1)[0]
    return _valid_lean_authority(auth)


def is_valid_lean_doi(raw: str) -> bool:
    """Return True when ``raw`` satisfies Lean's ``NormalizedUrl.isValidDoi`` without query/fragment."""
    if not is_valid_lean_url(raw):
        return False
    match = _DOI_CANON_HOST_RE.fullmatch(raw)
    if match is None:
        return False
    body = match.group(1)
    if not body.startswith("10.") or "?" in body or "#" in body:
        return False
    reg, sep, suffix = body[3:].partition("/")
    if not sep or not suffix or suffix[0] == "/" or not _DOI_REG_RE.fullmatch(reg):
        return False
    return not any(seg in {".", ".."} for seg in body.split("/"))


def _prepare_lean_url_text(raw: str) -> str | None:
    text = raw.strip(" ")
    if not text or any(_is_illegal_url_char(ch) for ch in text):
        return None
    if text.endswith("..") or text.endswith("/."):
        return None
    if text.endswith("."):
        text = text[:-1]
    return text or None


def normalize_lean_doi(raw: str, *, allow_www_and_default_ports: bool = False) -> str | None:
    """Validate and normalize a DOI string to ``https://doi.org/10....`` without silent stripping."""
    text = raw.strip(" ")
    if not text:
        return None
    text = _DOI_LABEL_ASCII_RE.sub("", text)
    body = _prepare_lean_url_text(text)
    if body is None:
        return None
    pat = _DOI_URL_RE if allow_www_and_default_ports else _DOI_PREFIX_STRICT_RE
    match = pat.fullmatch(body)
    if match is not None:
        body = match.group(1)
    candidate = f"https://doi.org/{body}"
    return candidate if is_valid_lean_doi(candidate) else None


def normalize_lean_http_url(raw: str) -> str | None:
    """Validate an HTTP(S) URL against Lean rules without mutating illegal characters or dot-segments."""
    text = _prepare_lean_url_text(raw)
    if text is None:
        return None
    match = _HTTP_SCHEME_STRICT_RE.fullmatch(text)
    if match is None:
        return None
    candidate = f"{match.group(1).lower()}://{match.group(2)}"
    return candidate if is_valid_lean_url(candidate) else None


def _valid_isbn10(digits: str) -> bool:
    if len(digits) != 10:
        return False
    total = 0
    for idx, ch in enumerate(digits):
        if idx == 9 and ch == "X":
            val = 10
        elif ch.isascii() and ch.isdigit():
            val = int(ch)
        else:
            return False
        total += (10 - idx) * val
    return total % 11 == 0


def _valid_isbn13(digits: str) -> bool:
    if len(digits) != 13 or not (digits.isascii() and digits.isdigit()):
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
        elif ch.isascii() and ch.isdigit():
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
    if cleaned.isascii() and cleaned.isdigit() and 1 <= len(cleaned) <= 10 and cleaned != "0":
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
