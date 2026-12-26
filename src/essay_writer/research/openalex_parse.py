"""Canonical OpenAlex work parsing, OA link extraction, and pinned-URL validation."""

from __future__ import annotations

import html
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite import page_value_kind
from essay_writer.diagnostics import redaction
from essay_writer.domain.source_identity import sanitize_remote_text
from essay_writer.domain.source_relevance import (
    is_placeholder_abstract,
    sanitize_evidence_text,
)
from essay_writer.research import safe_url
from essay_writer.research.oa_links import clean_http_url, extract_openalex_oa_urls
from essay_writer.research.registry_check import (
    OPENALEX_ALLOWED_HOSTS,
    is_pinned_registry_url,
)
from essay_writer.research.registry_parse import (
    MAX_REGISTRY_CONTRIBUTORS,
    MAX_REGISTRY_FIELD_CHARS,
    MAX_REGISTRY_NAME_CHARS,
    MAX_REGISTRY_TITLE_CHARS,
    UNSAFE_REGISTRY_CHARS_RE,
    clean_registry_str,
    extract_capped_contributors,
    scrub_registry_text,
    year_int,
)
from essay_writer.research.search_helpers import MAX_ABSTRACT_CHARS
from essay_writer.research.sources import canonical_doi, is_retracted_source

OPENALEX_MAX_ABSTRACT_WORDS: Final[int] = 2_000
OPENALEX_MAX_ABSTRACT_WORD_LEN: Final[int] = 200
OPENALEX_MAX_TOPIC_CHARS: Final[int] = 120
DEFAULT_OPENALEX_WORK_SELECT: Final[str] = (
    "id,doi,title,publication_year,cited_by_count,authorships,"
    "primary_location,locations,primary_topic,open_access,best_oa_location,"
    "is_retracted,abstract_inverted_index"
)
_HTTP_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})
_OPENALEX_CITES_FILTER_RE: Final[re.Pattern[str]] = re.compile(r"^cites:W\d{1,15}(?:\|W\d{1,15})*$")


def is_pinned_openalex_url(url: str) -> bool:
    """Return True when ``url`` is pinned strictly to HTTPS ``api.openalex.org/works``."""
    return is_pinned_registry_url(url, allowed_hosts=OPENALEX_ALLOWED_HOSTS, path_prefix="/works")


def validated_openalex_cited_by_url(
    raw_url: object,
    *,
    per_page: int,
    api_key: str | None,
    select: str = DEFAULT_OPENALEX_WORK_SELECT,
) -> str | None:
    """Validate and rebuild an OpenAlex ``cited_by_api_url`` pinned to ``api.openalex.org``."""
    if not isinstance(raw_url, str) or not is_pinned_openalex_url(raw_url):
        return None
    parsed = urllib.parse.urlsplit(raw_url.strip())
    cites_filters = [
        value.strip()
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if key == "filter" and value.strip()
    ]
    if len(cites_filters) != 1:
        return None
    cites_filter = cites_filters[0]
    if _OPENALEX_CITES_FILTER_RE.fullmatch(cites_filter) is None:
        return None
    params: dict[str, Any] = {
        "filter": cites_filter,
        "sort": "cited_by_count:desc",
        "per-page": per_page,
        "select": select,
    }
    if api_key:
        params["api_key"] = api_key
    rebuilt = f"https://api.openalex.org{parsed.path}?" + urllib.parse.urlencode(params)
    if len(rebuilt) > safe_url.MAX_URL_LENGTH:
        return None
    return rebuilt


def _is_safe_oa_url(raw: object, *, extra_secrets: Sequence[str] = ()) -> bool:
    if not isinstance(raw, str):
        return False
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > safe_url.MAX_URL_LENGTH:
        return False
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return False
    if UNSAFE_REGISTRY_CHARS_RE.search(cleaned):
        return False
    try:
        parsed = urllib.parse.urlsplit(cleaned)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme.casefold() not in _HTTP_SCHEMES:
        return False
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return False
    secrets = [item for item in extra_secrets if item]
    folded = cleaned.casefold()
    for secret in secrets:
        if secret in cleaned:
            return False
        if len(secret) >= 4:
            encoded = (
                secret,
                urllib.parse.quote(secret, safe=""),
                urllib.parse.quote_plus(secret),
            )
            if any(variant in cleaned or variant.casefold() in folded for variant in encoded):
                return False
    return redaction.scrub_preserving_paths(cleaned, secrets) == cleaned


def valid_lookup_url(raw: object, *, extra_secrets: Sequence[str] = ()) -> str | None:
    """Return a clean, BiDi-free, secret-free http(s) lookup URL or None."""
    cleaned = clean_http_url(raw)
    if not cleaned or UNSAFE_REGISTRY_CHARS_RE.search(cleaned):
        return None
    secrets = tuple(s for s in extra_secrets if s)
    return cleaned if _is_safe_oa_url(cleaned, extra_secrets=secrets) else None


def openalex_oa_pdf_url(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
    limit: int = 5,
) -> str | None:
    """Return the highest-priority safe OpenAlex OA URL, delegating to ``oa_links``."""
    return next(
        (
            candidate
            for candidate in extract_openalex_oa_urls(work, limit=limit)
            if _is_safe_oa_url(candidate, extra_secrets=extra_secrets)
        ),
        None,
    )


def openalex_oa_urls(
    work: Mapping[str, Any],
    *,
    limit: int = 5,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Extract ``oa_url``, ``pdf_url``, and ranked ``oa_urls`` mirrors from an OpenAlex work."""
    out: dict[str, Any] = {}
    for container, src_key, dst_key in (
        (work.get("open_access"), "oa_url", "oa_url"),
        (work.get("best_oa_location"), "pdf_url", "pdf_url"),
    ):
        if isinstance(container, Mapping) and _is_safe_oa_url(
            raw_url := container.get(src_key), extra_secrets=extra_secrets
        ):
            out[dst_key] = str(raw_url).strip()
    mirrors = [
        candidate
        for candidate in extract_openalex_oa_urls(work, limit=limit)
        if _is_safe_oa_url(candidate, extra_secrets=extra_secrets)
    ]
    if mirrors:
        out["oa_urls"] = mirrors
    return out


def openalex_oa_url(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> str | None:
    """Free-PDF address via ``oa_links``, falling back to safe ``primary_location.landing_page_url``."""
    safe_oa = openalex_oa_pdf_url(work, extra_secrets=extra_secrets)
    if safe_oa:
        return safe_oa
    primary = work.get("primary_location")
    if isinstance(primary, Mapping):
        landing = primary.get("landing_page_url")
        if _is_safe_oa_url(landing, extra_secrets=extra_secrets):
            return str(landing).strip()
    return None


def openalex_abstract_from_index(
    index: object,
    *,
    max_words: int = OPENALEX_MAX_ABSTRACT_WORDS,
    max_word_len: int = OPENALEX_MAX_ABSTRACT_WORD_LEN,
    max_chars: int = MAX_ABSTRACT_CHARS,
    extra_secrets: Sequence[str] = (),
    drop_placeholder: bool = False,
) -> str:
    """Rebuild an OpenAlex abstract from its inverted index with markup and secret scrubbing."""
    if max_words <= 0 or max_word_len <= 0 or max_chars <= 0:
        return ""
    if not isinstance(index, Mapping) or not index:
        return ""
    placed: list[tuple[int, str]] = []
    for word, positions in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(positions, list):
            continue
        raw_word = html.unescape(word.strip())
        if len(raw_word) > max_word_len:
            sanitized_word = sanitize_remote_text(raw_word)
            raw_word = scrub_registry_text(sanitized_word, extra_secrets=extra_secrets)[
                :max_word_len
            ]
        clean_word = raw_word.strip()
        if not clean_word:
            continue
        for pos in positions:
            if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
                continue
            placed.append((pos, clean_word))
            if len(placed) >= max_words:
                break
        if len(placed) >= max_words:
            break
    if not placed:
        return ""
    placed.sort(key=lambda item: item[0])
    rebuilt = sanitize_remote_text(" ".join(word for _pos, word in placed))
    if not rebuilt:
        return ""
    scrubbed = scrub_registry_text(rebuilt, extra_secrets=extra_secrets)
    final = sanitize_remote_text(scrubbed)[:max_chars].strip()
    if not final or (drop_placeholder and is_placeholder_abstract(final)):
        return ""
    return final


def _clean_and_scrub(
    raw: object,
    max_chars: int = MAX_REGISTRY_NAME_CHARS,
    *,
    strip: bool = False,
    extra_secrets: Sequence[str] = (),
) -> str:
    if not isinstance(raw, str) or not raw:
        return ""
    # Scrub at full cleaned length before capping so secrets straddling max_chars cannot leak.
    cleaned = clean_registry_str(raw, max_chars=len(raw), strip_markup=strip)
    if not cleaned:
        return ""
    return scrub_registry_text(cleaned, extra_secrets=extra_secrets)[:max_chars].rstrip()


def openalex_author_entry(item: Mapping[str, Any], *, extra_secrets: Sequence[str] = ()) -> str:
    """Extract and sanitize one author display name from an OpenAlex authorship entry."""
    author = item.get("author")
    raw_name: object = ""
    if isinstance(author, Mapping):
        raw_name = author.get("display_name") or author.get("name") or ""
        name = _clean_and_scrub(raw_name, strip=True, extra_secrets=extra_secrets)
        if name:
            return name
        raw_given = author.get("given")
        raw_family = author.get("family")
        given = (
            clean_registry_str(raw_given, max_chars=len(raw_given), strip_markup=True)
            if isinstance(raw_given, str)
            else ""
        )
        family = (
            clean_registry_str(raw_family, max_chars=len(raw_family), strip_markup=True)
            if isinstance(raw_family, str)
            else ""
        )
        combined = f"{given} {family}" if given and family else (family or given)
        if combined:
            return scrub_registry_text(combined, extra_secrets=extra_secrets)[
                :MAX_REGISTRY_NAME_CHARS
            ].rstrip()
    elif isinstance(author, str):
        if name := _clean_and_scrub(author, strip=True, extra_secrets=extra_secrets):
            return name
    return _clean_and_scrub(item.get("raw_author_name"), strip=True, extra_secrets=extra_secrets)


def openalex_authors(
    work: Mapping[str, Any],
    *,
    limit: int = MAX_REGISTRY_CONTRIBUTORS,
    preserve_last: bool = True,
    extra_secrets: Sequence[str] = (),
) -> list[str]:
    """Extract sanitized author names from an OpenAlex work payload."""
    if preserve_last:
        return extract_capped_contributors(
            work.get("authorships"),
            lambda item: openalex_author_entry(item, extra_secrets=extra_secrets),
            limit=limit,
        )
    raw = work.get("authorships")
    if not isinstance(raw, list) or limit <= 0:
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, Mapping) and (
            cleaned := openalex_author_entry(item, extra_secrets=extra_secrets)
        ):
            names.append(cleaned)
            if len(names) >= limit:
                break
    return names


def openalex_journal(work: Mapping[str, Any], *, extra_secrets: Sequence[str] = ()) -> str | None:
    """Extract the sanitized primary journal/venue name from an OpenAlex work payload."""
    primary = work.get("primary_location")
    source_info = primary.get("source") if isinstance(primary, Mapping) else None
    if not isinstance(source_info, Mapping):
        return None
    cleaned = _clean_and_scrub(
        source_info.get("display_name"),
        MAX_REGISTRY_FIELD_CHARS,
        strip=True,
        extra_secrets=extra_secrets,
    )
    return cleaned or None


def _biblio_value(raw: object, *, extra_secrets: Sequence[str] = ()) -> str:
    if isinstance(raw, bool) or raw is None:
        return ""
    text = str(raw) if isinstance(raw, int) else raw
    return _clean_and_scrub(text, strip=True, extra_secrets=extra_secrets)


def openalex_biblio_fields(
    work: Mapping[str, Any], *, extra_secrets: Sequence[str] = ()
) -> dict[str, str]:
    """Extract sanitized ``journal``, ``volume``, ``issue``, and ``pages`` from an OpenAlex work."""
    out: dict[str, str] = {}
    if journal := openalex_journal(work, extra_secrets=extra_secrets):
        out["journal"] = journal
    biblio = work.get("biblio")
    if isinstance(biblio, Mapping):
        for key in ("volume", "issue"):
            if val := _biblio_value(biblio.get(key), extra_secrets=extra_secrets):
                out[key] = val
        first_s = _biblio_value(biblio.get("first_page"), extra_secrets=extra_secrets)
        last_s = _biblio_value(biblio.get("last_page"), extra_secrets=extra_secrets)
        page_val = (
            f"{first_s}-{last_s}"
            if (first_s and last_s and first_s != last_s)
            else (first_s or last_s)
        )
        if page_val:
            out["pages"] = page_val
    return out


def openalex_cited_by_count(work: Mapping[str, Any]) -> int | None:
    """Return a non-negative integer citation count, or ``None`` when absent or invalid."""
    raw = work.get("cited_by_count")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None


def openalex_primary_topic(
    work: Mapping[str, Any],
    *,
    max_chars: int = OPENALEX_MAX_TOPIC_CHARS,
    extra_secrets: Sequence[str] = (),
) -> str:
    """Extract and sanitize ``primary_topic`` (dict ``display_name`` or plain string)."""
    raw = work.get("primary_topic")
    topic_name: object = raw.get("display_name") if isinstance(raw, Mapping) else raw
    if not isinstance(topic_name, str) or not topic_name.strip():
        return ""
    sanitized = sanitize_remote_text(topic_name)
    if not sanitized:
        return ""
    return sanitize_evidence_text(
        scrub_registry_text(sanitized, extra_secrets=extra_secrets), max_chars=max_chars
    )


def record_from_openalex_work(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Convert an OpenAlex work payload into a normalized lookup record."""
    record: dict[str, Any] = {}
    if doi := canonical_doi(
        _clean_and_scrub(work.get("doi"), MAX_REGISTRY_FIELD_CHARS, extra_secrets=extra_secrets)
    ):
        record["doi"] = doi
    if title := (
        _clean_and_scrub(
            work.get("title"),
            MAX_REGISTRY_TITLE_CHARS,
            strip=True,
            extra_secrets=extra_secrets,
        )
        or _clean_and_scrub(
            work.get("display_name"),
            MAX_REGISTRY_TITLE_CHARS,
            strip=True,
            extra_secrets=extra_secrets,
        )
    ):
        record["title"] = title
    if authors := openalex_authors(work, extra_secrets=extra_secrets):
        record["authors"] = authors
    if raw_type := (
        _clean_and_scrub(work.get("type_crossref"), extra_secrets=extra_secrets)
        or _clean_and_scrub(work.get("type"), extra_secrets=extra_secrets)
    ):
        record["source_type"] = raw_type
    if pub_date := _clean_and_scrub(work.get("publication_date"), extra_secrets=extra_secrets):
        record["published_date"] = pub_date
    pub_year = year_int(work.get("publication_year"))
    if pub_year is not None and 1000 <= pub_year <= 2100:
        record["year"] = str(pub_year)
    biblio = openalex_biblio_fields(work, extra_secrets=extra_secrets)
    if biblio.get("journal"):
        record["container"] = biblio["journal"]
    for key in ("volume", "issue"):
        if biblio.get(key):
            record[key] = biblio[key]
    if page_val := biblio.get("pages"):
        record["article_number" if page_value_kind(page_val) == "article" else "pages"] = page_val
    primary = work.get("primary_location")
    source = primary.get("source") if isinstance(primary, Mapping) else None
    if isinstance(source, Mapping):
        if short_name := _clean_and_scrub(
            source.get("abbreviated_title"), strip=True, extra_secrets=extra_secrets
        ):
            record["container_title_short"] = short_name
        raw_issn = source.get("issn")
        issn_val = _clean_and_scrub(source.get("issn_l"), extra_secrets=extra_secrets)
        if not issn_val:
            if isinstance(raw_issn, list):
                issn_val = next(
                    (
                        cleaned
                        for item in raw_issn
                        if (cleaned := _clean_and_scrub(item, extra_secrets=extra_secrets))
                    ),
                    "",
                )
            else:
                issn_val = _clean_and_scrub(raw_issn, extra_secrets=extra_secrets)
        if issn_val:
            record["issn"] = issn_val
        if host_org := _clean_and_scrub(
            source.get("host_organization_name"), strip=True, extra_secrets=extra_secrets
        ):
            record["publisher"] = host_org
    if oa_url := _clean_and_scrub(
        openalex_oa_url(work, extra_secrets=extra_secrets),
        MAX_REGISTRY_TITLE_CHARS,
        extra_secrets=extra_secrets,
    ):
        record["url"] = oa_url
    if is_retracted_source(work):
        record["retracted"] = "true"
    return record
