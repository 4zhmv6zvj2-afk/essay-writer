"""Pinned-HTTPS, single-attempt, strict-ID-matching free public registry resolvers."""

from __future__ import annotations

import http.client
import urllib.error
import urllib.parse
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.identifiers import (
    canonical_doi,
    normalize_arxiv_id,
    normalize_isbn,
    normalize_pmid,
)
from essay_writer.research import safe_url
from essay_writer.research.id_resolvers_parse import (
    parse_arxiv_atom_xml,
    record_from_datacite,
    record_from_openlibrary,
    record_from_pubmed,
)
from essay_writer.research.registry_check import (
    MAX_LOOKUP_BYTES,
    USER_AGENT,
    is_pinned_registry_url,
    openalex_api_key,
    registry_fetch_json,
    unpaywall_email,
)
from essay_writer.research.registry_parse import scrub_registry_text
from essay_writer.research.sources import valid_doi

DOI_LOOKUP_TIMEOUT: Final[float] = 5.0
DATACITE_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.datacite.org"})
OPENLIBRARY_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"openlibrary.org"})
ARXIV_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"export.arxiv.org"})
PUBMED_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"eutils.ncbi.nlm.nih.gov"})

_XML_FETCH_ERRORS: Final[tuple[type[BaseException], ...]] = (
    safe_url.Refused,
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    OSError,
    UnicodeDecodeError,
    ValueError,
)


def lookup_url_secrets(email: str = "") -> tuple[str, ...]:
    return tuple(s for s in (email.strip(), unpaywall_email() or "", openalex_api_key() or "") if s)


def datacite_doi_lookup(doi: str) -> dict[str, Any] | None:
    """Direct pinned DataCite ``/dois/{doi}`` lookup with strict canonical DOI match."""
    if safe_url.resolver_mode() != "live" or not (cleaned := valid_doi(doi)):
        return None
    expected_doi = canonical_doi(cleaned)
    if not expected_doi:
        return None
    url = f"https://api.datacite.org/dois/{urllib.parse.quote(cleaned, safe='')}"
    if not is_pinned_registry_url(url, allowed_hosts=DATACITE_ALLOWED_HOSTS, path_prefix="/dois/"):
        return None
    secrets = lookup_url_secrets()
    payload, _err = registry_fetch_json(
        url,
        allowed_hosts=DATACITE_ALLOWED_HOSTS,
        path_prefix="/dois/",
        timeout_seconds=DOI_LOOKUP_TIMEOUT,
        registry_name="DataCite",
        extra_secrets=secrets,
    )
    if not isinstance(payload, Mapping):
        return None
    return record_from_datacite(payload, expected_doi=expected_doi, extra_secrets=secrets)


def openlibrary_isbn_lookup(isbn: str) -> dict[str, Any] | None:
    """Direct pinned OpenLibrary ``/api/books`` ISBN lookup with exact bibkey match."""
    if safe_url.resolver_mode() != "live":
        return None
    cleaned_isbn = normalize_isbn(isbn)
    if not cleaned_isbn:
        return None
    url = f"https://openlibrary.org/api/books?bibkeys=ISBN:{cleaned_isbn}&format=json&jscmd=data"
    if not is_pinned_registry_url(
        url, allowed_hosts=OPENLIBRARY_ALLOWED_HOSTS, path_prefix="/api/books"
    ):
        return None
    secrets = lookup_url_secrets()
    payload, _err = registry_fetch_json(
        url,
        allowed_hosts=OPENLIBRARY_ALLOWED_HOSTS,
        path_prefix="/api/books",
        timeout_seconds=DOI_LOOKUP_TIMEOUT,
        registry_name="OpenLibrary",
        extra_secrets=secrets,
    )
    if not isinstance(payload, Mapping):
        return None
    return record_from_openlibrary(payload, expected_isbn=cleaned_isbn, extra_secrets=secrets)


def _fetch_arxiv_xml(url: str, *, extra_secrets: tuple[str, ...]) -> str | None:
    try:
        with safe_url.open_url(
            url,
            timeout=DOI_LOOKUP_TIMEOUT,
            deadline_seconds=DOI_LOOKUP_TIMEOUT,
            max_bytes=MAX_LOOKUP_BYTES,
            headers={"User-Agent": USER_AGENT},
            max_attempts=1,
            allowed_hosts=ARXIV_ALLOWED_HOSTS,
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                return None
            raw_bytes = response.read()
            if not isinstance(raw_bytes, bytes) or len(raw_bytes) > MAX_LOOKUP_BYTES:
                return None
            return raw_bytes.decode("utf-8")
    except _XML_FETCH_ERRORS as exc:
        _ = scrub_registry_text(str(exc), extra_secrets=extra_secrets)
        return None


def arxiv_lookup(arxiv_id: str) -> dict[str, Any] | None:
    """Direct pinned arXiv Atom XML lookup with DOCTYPE/ENTITY refusal and strict ID match."""
    if safe_url.resolver_mode() != "live":
        return None
    cleaned_id = normalize_arxiv_id(arxiv_id)
    if not cleaned_id:
        return None
    url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(cleaned_id, safe='')}"
    if not is_pinned_registry_url(url, allowed_hosts=ARXIV_ALLOWED_HOSTS, path_prefix="/api/query"):
        return None
    secrets = lookup_url_secrets()
    xml_text = _fetch_arxiv_xml(url, extra_secrets=secrets)
    if not xml_text:
        return None
    return parse_arxiv_atom_xml(xml_text, expected_id=cleaned_id, extra_secrets=secrets)


def pubmed_lookup(pmid: str) -> dict[str, Any] | None:
    """Direct pinned PubMed ESummary JSON lookup with strict PMID match."""
    if safe_url.resolver_mode() != "live":
        return None
    cleaned_pmid = normalize_pmid(pmid)
    if not cleaned_pmid:
        return None
    url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        f"?db=pubmed&id={cleaned_pmid}&retmode=json"
    )
    if not is_pinned_registry_url(
        url,
        allowed_hosts=PUBMED_ALLOWED_HOSTS,
        path_prefix="/entrez/eutils/esummary.fcgi",
    ):
        return None
    secrets = lookup_url_secrets()
    payload, _err = registry_fetch_json(
        url,
        allowed_hosts=PUBMED_ALLOWED_HOSTS,
        path_prefix="/entrez/eutils/esummary.fcgi",
        timeout_seconds=DOI_LOOKUP_TIMEOUT,
        registry_name="PubMed",
        extra_secrets=secrets,
    )
    if not isinstance(payload, Mapping):
        return None
    return record_from_pubmed(payload, expected_pmid=cleaned_pmid, extra_secrets=secrets)
