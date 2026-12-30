"""Placeholder stripping and record-level provenance helpers for Camp Cite."""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Mapping
from typing import Any, Final, Literal

from camp_cite.model import FieldProvenance, SourceCard, SourceOrigin

VALID_SOURCE_ORIGINS: Final[frozenset[str]] = frozenset(
    {"crossref", "openalex", "pdf", "user_entered", "unverified"}
)

_EXACT_PLACEHOLDERS: Final[frozenset[str]] = frozenset(
    {
        "unknown",
        "n/a",
        "na",
        "n.a.",
        "tbd",
        "tba",
        "none",
        "null",
        "nil",
        "not available",
        "not specified",
        "not provided",
        "not given",
        "not applicable",
        "unavailable",
        "unspecified",
        "?",
        "??",
        "???",
        "-",
        "--",
        "---",
        "[unknown]",
        "(unknown)",
        "[n/a]",
        "[none]",
        "[tbd]",
        "[not available]",
        "[not specified]",
    }
)

_BRACKET_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[(?:missing|unknown)(?:\s++[^\]]{1,60})?\]$",
    re.IGNORECASE,
)

CORE_PROVENANCE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "title",
        "authors",
        "editors",
        "published_date",
        "container_title",
        "publisher",
        "doi",
        "url",
    }
)

_HTML_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"<(/?)(a|abbr|b|big|br|cite|code|del|div|em|font|i|ins|kbd|mark|p|q|s|samp|small|span|strong|sub|sup|u|var)"
    r"(?:\s++[A-Za-z_:][\w:.-]*+\s*+=\s*+[^<>]{0,200})?\s*+/?>",
    re.IGNORECASE,
)
_CLOSING_HTML_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</(a|b|i|p|q|s|u)\s*+>",
    re.IGNORECASE,
)
_HTML_ENTITY_RE: Final[re.Pattern[str]] = re.compile(
    r"&(?:#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});"
)


def strip_html_tags(value: str) -> str:
    """Remove safe inline HTML formatting tags while keeping math comparisons intact."""
    closed_single = {m.group(1).casefold() for m in _CLOSING_HTML_TAG_RE.finditer(value)}
    cleaned = value
    for _ in range(3):

        def _repl(match: re.Match[str], *, cur: str = cleaned) -> str:
            is_close = bool(match.group(1))
            tag = match.group(2).casefold()
            raw_tok = match.group(0)
            if not is_close and len(tag) == 1 and "=" not in raw_tok and tag not in closed_single:
                pos = match.start()
                if pos > 0 and cur[pos - 1].isalnum() and not (pos >= 2 and cur[pos - 2] == "<"):
                    return raw_tok
            return ""

        updated = _HTML_TAG_RE.sub(_repl, cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def decode_safe_html_entities(value: str) -> str:
    """Decode HTML entities except angle brackets and control codepoints."""

    def _repl(match: re.Match[str]) -> str:
        ent = match.group(0)
        if ent.startswith("&#"):
            body = ent[3:-1] if ent[2] in "xX" else ent[2:-1]
            base = 16 if ent[2] in "xX" else 10
            code = int(body, base)
            if code == 0 or (0x80 <= code <= 0x9F):
                return ""
        decoded = html.unescape(ent)
        if decoded in {"<", ">"}:
            return ent
        return decoded

    return _HTML_ENTITY_RE.sub(_repl, value)


def is_placeholder_value(value: str) -> bool:
    """Return True when ``value`` is an explicit missing-metadata placeholder token."""
    collapsed = " ".join(value.split()).strip()
    if not collapsed:
        return False
    folded = collapsed.casefold()
    if folded in _EXACT_PLACEHOLDERS:
        return True
    return _BRACKET_PLACEHOLDER_RE.fullmatch(collapsed) is not None


def strip_placeholder_text(value: str) -> str:
    """Return ``""`` when ``value`` is an explicit placeholder string, else ``value``."""
    return "" if is_placeholder_value(value) else value


def normalize_source_origin(raw: object) -> SourceOrigin | Literal[""]:
    """Coerce an optional source_origin token into a canonical value or ``""``."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().casefold()
    if cleaned == "crossref":
        return "crossref"
    if cleaned == "openalex":
        return "openalex"
    if cleaned == "pdf":
        return "pdf"
    if cleaned == "user_entered":
        return "user_entered"
    if cleaned == "unverified":
        return "unverified"
    return ""


def _norm_prov_token(raw: FieldProvenance | str) -> str:
    return str(raw).strip().casefold()


_VERIFIED_PROVENANCE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        FieldProvenance.CROSSREF,
        FieldProvenance.OPENALEX,
        FieldProvenance.PDF,
        "datacite",
        "openlibrary",
        "arxiv",
        "pubmed",
        "doi_org",
    }
)


def has_unverified_inferred_core_fields(card: SourceCard) -> bool:
    """True when core bibliographic fields rely on ``inferred`` provenance without confirmed origin."""
    explicit = normalize_source_origin(card.source_origin)
    if explicit == "unverified":
        return True
    if explicit in {"crossref", "openalex", "pdf", "user_entered"}:
        return False
    if any(
        _norm_prov_token(v) in _VERIFIED_PROVENANCE_TOKENS for v in card.field_provenance.values()
    ):
        return False
    for key, val in card.field_provenance.items():
        if key in CORE_PROVENANCE_FIELDS and _norm_prov_token(val) == FieldProvenance.INFERRED:
            return True
    return False


def derive_source_origin(card: SourceCard) -> SourceOrigin:
    """Collapse a SourceCard's explicit origin or field_provenance into one record-level origin."""
    explicit = normalize_source_origin(card.source_origin)
    if explicit:
        return explicit
    if has_unverified_inferred_core_fields(card):
        return "unverified"
    values = {_norm_prov_token(v) for v in card.field_provenance.values()}
    if FieldProvenance.CROSSREF in values:
        return "crossref"
    if FieldProvenance.OPENALEX in values:
        return "openalex"
    if FieldProvenance.PDF in values:
        return "pdf"
    if (
        FieldProvenance.USER_SUPPLIED in values
        or "user_entered" in values
        or bool(values & _VERIFIED_PROVENANCE_TOKENS)
    ):
        return "user_entered"
    if FieldProvenance.INFERRED in values:
        return "unverified"
    return "user_entered"


def extract_legacy_extra(
    source: Mapping[str, Any],
    *,
    has_structured_authors: bool,
    authors_deduped: bool,
    is_org: bool,
    editors_deduped: bool,
    translators_deduped: bool,
    extra: dict[str, str],
    clean_scalar_fn: Callable[[object], str],
    clean_bib_fn: Callable[..., str],
    max_free_len: int,
    max_date_len: int,
) -> None:
    """Populate legacy string-form author/editor/year/locator keys in ``extra``."""
    if not has_structured_authors and not authors_deduped and source.get("author") is not None:
        cleaned_legacy_author = clean_bib_fn(
            clean_scalar_fn(source.get("author")), max_len=max_free_len
        )
        if cleaned_legacy_author:
            extra["legacy_author"] = cleaned_legacy_author
    if is_org and not has_structured_authors:
        extra["legacy_organisation"] = "true"
    for plural, single, deduped in (
        ("editors", "editor", editors_deduped),
        ("translators", "translator", translators_deduped),
    ):
        if (
            not deduped
            and not isinstance(source.get(plural), (list, tuple))
            and isinstance(source.get(single), str)
        ):
            cleaned_legacy = clean_bib_fn(clean_scalar_fn(source.get(single)), max_len=max_free_len)
            if cleaned_legacy:
                extra[f"legacy_{single}"] = cleaned_legacy
    if "published_date_struct" not in source:
        raw_year_str = clean_bib_fn(clean_scalar_fn(source.get("year")), max_len=max_date_len)
        if raw_year_str:
            extra["legacy_year"] = raw_year_str
        raw_pub_str = clean_bib_fn(
            clean_scalar_fn(source.get("published_date")) or clean_scalar_fn(source.get("date")),
            max_len=max_date_len,
        )
        if raw_pub_str:
            extra["legacy_published_date"] = raw_pub_str
    raw_locator = clean_bib_fn(clean_scalar_fn(source.get("locator")), max_len=240)
    if raw_locator:
        extra["legacy_locator"] = raw_locator
