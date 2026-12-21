"""Pure helpers for extracting and ranking open-access PDF links and mirrors.

All HTML parsing uses stdlib ``html.parser.HTMLParser`` in linear time over a
capped prefix (64 KiB) with zero regex backtracking.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
from typing import Any, Final

MAX_HTML_SCAN_BYTES: Final[int] = 65_536
MAX_OA_URL_LENGTH: Final[int] = 4_096
DEFAULT_OA_URL_LIMIT: Final[int] = 5

_HTTP_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

_OA_REPO_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "pmc.ncbi.nlm.nih.gov",
        "europepmc.org",
        "www.europepmc.org",
        "arxiv.org",
        "export.arxiv.org",
        "biorxiv.org",
        "www.biorxiv.org",
        "medrxiv.org",
        "www.medrxiv.org",
        "zenodo.org",
        "osf.io",
        "hal.science",
        "psyarxiv.com",
        "socarxiv.org",
        "eartharxiv.org",
        "core.ac.uk",
        "philpapers.org",
        "citeseerx.ist.psu.edu",
        "escholarship.org",
        "dash.harvard.edu",
        "dspace.mit.edu",
    }
)
_OA_REPO_HOST_SUFFIXES: Final[tuple[str, ...]] = (
    ".edu",
    ".ac.uk",
    ".arxiv.org",
    ".hal.science",
    ".zenodo.org",
    ".osf.io",
    ".europepmc.org",
)
_OA_REPO_HOST_PREFIXES: Final[tuple[str, ...]] = (
    "repository.",
    "eprints.",
    "dspace.",
    "scholarworks.",
    "pure.",
)


def _clean_http_url(raw: object) -> str | None:
    """Return a clean http(s) URL without control characters or userinfo, or None."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > MAX_OA_URL_LENGTH:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return None
    try:
        parts = urllib.parse.urlsplit(cleaned)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme.casefold() not in _HTTP_SCHEMES:
        return None
    if not parts.hostname or "@" in parts.netloc:
        return None
    return cleaned


def _is_oa_repository_url(url: str) -> bool:
    """True when ``url`` belongs to a known open-access repository or academic host."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").casefold().rstrip(".")
    if not host:
        return False
    if host in _OA_REPO_HOSTS:
        return True
    if host == "ncbi.nlm.nih.gov" and parts.path.casefold().startswith("/pmc"):
        return True
    if host.endswith(_OA_REPO_HOST_SUFFIXES):
        return True
    if host.startswith(_OA_REPO_HOST_PREFIXES):
        return True
    return False


def _canonical_without_fragment(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    return urllib.parse.urlunsplit(
        (parts.scheme.casefold(), parts.netloc, parts.path, parts.query, "")
    )


class _PdfMetaParser(HTMLParser):
    """Extract citation_pdf_url meta tag and alternate application/pdf link tag."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.citation_pdf_url: str | None = None
        self.alternate_pdf_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_name = tag.casefold()
        if tag_name not in {"meta", "link"}:
            return
        attr_map: dict[str, str] = {}
        for name, value in attrs:
            if name and value is not None:
                key = name.casefold()
                if key not in attr_map:
                    attr_map[key] = value
        if tag_name == "meta" and self.citation_pdf_url is None:
            meta_name = attr_map.get("name", "").strip().casefold()
            if meta_name == "citation_pdf_url":
                content = attr_map.get("content", "").strip()
                if content:
                    self.citation_pdf_url = content
        elif tag_name == "link" and self.alternate_pdf_url is None:
            rel_tokens = attr_map.get("rel", "").casefold().split()
            link_type = attr_map.get("type", "").split(";", 1)[0].strip().casefold()
            if "alternate" in rel_tokens and link_type == "application/pdf":
                href = attr_map.get("href", "").strip()
                if href:
                    self.alternate_pdf_url = href


def extract_html_pdf_url(html_bytes: bytes, base_url: str) -> str | None:
    """Extract a resolved PDF URL from HTML ``<meta name="citation_pdf_url">`` or ``<link rel="alternate" type="application/pdf">``.

    Scans at most the first 64 KiB using stdlib ``HTMLParser``. Rejects control
    characters, non-http(s) targets, userinfo, and self-loops.
    """
    if not isinstance(html_bytes, (bytes, bytearray)) or not html_bytes:
        return None
    clean_base = _clean_http_url(base_url)
    if clean_base is None:
        return None
    sample = bytes(html_bytes[:MAX_HTML_SCAN_BYTES]).decode("utf-8", errors="ignore")
    if not sample:
        return None
    parser = _PdfMetaParser()
    try:
        parser.feed(sample)
        parser.close()
    except Exception:
        return None
    base_no_frag = _canonical_without_fragment(clean_base)
    for raw_target in (parser.citation_pdf_url, parser.alternate_pdf_url):
        if not raw_target:
            continue
        stripped = raw_target.strip()
        if not stripped or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in stripped):
            continue
        try:
            joined = urllib.parse.urljoin(clean_base, stripped)
        except ValueError:
            continue
        resolved = _clean_http_url(joined)
        if resolved is None:
            continue
        if resolved == clean_base or _canonical_without_fragment(resolved) == base_no_frag:
            continue
        return resolved
    return None


def _rank_and_dedupe_oa_urls(
    entries: Sequence[tuple[int, int, str]],
    *,
    limit: int,
) -> list[str]:
    """Order by (tier, original_index), deduplicate, and cap to ``limit``."""
    if limit <= 0 or not entries:
        return []
    ordered = sorted(entries, key=lambda item: (item[0], item[1]))
    seen: set[str] = set()
    out: list[str] = []
    for _tier, _idx, url in ordered:
        if url in seen:
            continue
        seen.add(url)
        out.append(url)
        if len(out) >= limit:
            break
    return out


def _append_pdf_and_landing(
    entries: list[tuple[int, int, str]],
    *,
    pdf_url: object,
    landing_url: object,
    allow_landing: bool = True,
    next_index: list[int],
) -> None:
    clean_pdf = _clean_http_url(pdf_url)
    if clean_pdf is not None:
        tier = 0 if _is_oa_repository_url(clean_pdf) else 1
        entries.append((tier, next_index[0], clean_pdf))
        next_index[0] += 1
        return
    if not allow_landing:
        return
    clean_landing = _clean_http_url(landing_url)
    if clean_landing is not None:
        tier = 2 if _is_oa_repository_url(clean_landing) else 3
        entries.append((tier, next_index[0], clean_landing))
        next_index[0] += 1


def extract_openalex_oa_urls(
    work: Mapping[str, Any],
    *,
    limit: int = DEFAULT_OA_URL_LIMIT,
) -> list[str]:
    """Extract prioritized, deduplicated OA mirror URLs from an OpenAlex work payload.

    Priority tiers:
      0. Direct PDF URLs on known OA repositories / academic hosts
      1. Other direct ``pdf_url`` entries (``best_oa_location``, then ``locations``)
      2. ``open_access.oa_url`` and OA repository landing pages (only when no PDF URL exists on that location)
      3. Publisher OA landing pages (only when OA and no PDF URL exists on that location)
    """
    if not isinstance(work, Mapping) or limit <= 0:
        return []
    entries: list[tuple[int, int, str]] = []
    next_index = [0]

    open_access = work.get("open_access")
    oa_flag = open_access.get("is_oa") if isinstance(open_access, Mapping) else None

    best = work.get("best_oa_location")
    if isinstance(best, Mapping):
        best_flag = best.get("is_oa")
        allow_best_landing = best_flag is True or (best_flag is None and oa_flag is not False)
        _append_pdf_and_landing(
            entries,
            pdf_url=best.get("pdf_url"),
            landing_url=best.get("landing_page_url"),
            allow_landing=allow_best_landing,
            next_index=next_index,
        )

    locations = work.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if not isinstance(loc, Mapping):
                continue
            has_pdf = _clean_http_url(loc.get("pdf_url")) is not None
            if not has_pdf and loc.get("is_oa") is not True:
                continue
            _append_pdf_and_landing(
                entries,
                pdf_url=loc.get("pdf_url"),
                landing_url=loc.get("landing_page_url"),
                allow_landing=loc.get("is_oa") is True,
                next_index=next_index,
            )

    if isinstance(open_access, Mapping) and oa_flag is not False:
        oa_url = _clean_http_url(open_access.get("oa_url"))
        if oa_url is not None:
            entries.append((2, next_index[0], oa_url))
            next_index[0] += 1

    return _rank_and_dedupe_oa_urls(entries, limit=limit)


def extract_unpaywall_oa_urls(
    payload: Mapping[str, Any],
    *,
    limit: int = DEFAULT_OA_URL_LIMIT,
) -> list[str]:
    """Extract prioritized, deduplicated OA mirror URLs from an Unpaywall payload.

    Priority tiers:
      0. Direct ``url_for_pdf`` on known OA repositories / academic hosts
      1. Other direct ``url_for_pdf`` entries (``best_oa_location``, then ``oa_locations``)
      2. Repository landing pages
      3. Publisher OA landing pages
    """
    if not isinstance(payload, Mapping) or limit <= 0:
        return []
    entries: list[tuple[int, int, str]] = []
    next_index = [0]

    best = payload.get("best_oa_location")
    if isinstance(best, Mapping):
        _append_pdf_and_landing(
            entries,
            pdf_url=best.get("url_for_pdf"),
            landing_url=best.get("url_for_landing_page") or best.get("url"),
            next_index=next_index,
        )

    oa_locations = payload.get("oa_locations")
    if isinstance(oa_locations, list):
        for loc in oa_locations:
            if not isinstance(loc, Mapping):
                continue
            _append_pdf_and_landing(
                entries,
                pdf_url=loc.get("url_for_pdf"),
                landing_url=loc.get("url_for_landing_page") or loc.get("url"),
                next_index=next_index,
            )

    return _rank_and_dedupe_oa_urls(entries, limit=limit)
