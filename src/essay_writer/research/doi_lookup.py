"""Pinned, single-attempt exact-DOI registry lookups (5s timeout, strict DOI match)."""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping
from typing import Any, Final

from essay_writer.research import registry_parse, safe_url
from essay_writer.research.id_resolvers import (
    DOI_LOOKUP_TIMEOUT as DOI_LOOKUP_TIMEOUT,
)
from essay_writer.research.id_resolvers import (
    arxiv_lookup as arxiv_lookup,
)
from essay_writer.research.id_resolvers import (
    datacite_doi_lookup as datacite_doi_lookup,
)
from essay_writer.research.id_resolvers import (
    lookup_url_secrets as lookup_url_secrets,
)
from essay_writer.research.id_resolvers import (
    openlibrary_isbn_lookup as openlibrary_isbn_lookup,
)
from essay_writer.research.id_resolvers import (
    pubmed_lookup as pubmed_lookup,
)
from essay_writer.research.openalex_parse import valid_lookup_url
from essay_writer.research.registry_check import (
    CROSSREF_ALLOWED_HOSTS,
    is_pinned_registry_url,
    registry_fetch_json,
    unpaywall_email,
)
from essay_writer.research.sources import canonical_doi, valid_doi

DOI_ORG_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"doi.org"})

FIXTURE_TITLE = "Maritime chokepoints and energy security"
FIXTURE_SAMPLE: dict[str, Any] = {
    "doi": "10.5555/fixture-chokepoint",
    "container": "Journal of Transport Geography",
    "volume": "42",
    "issue": "3",
    "pages": "101-112",
    "publisher": "Elsevier",
    "place": "London",
    "url": "https://doi.org/10.5555/fixture-chokepoint",
}


def fixture_crossref_fetch(query: str) -> dict[str, object]:
    """Return a deterministic offline Crossref payload when ``query`` matches the fixture title."""
    if not registry_parse.title_matches(query, FIXTURE_TITLE):
        return {"message": {"items": []}}
    return {
        "message": {
            "items": [
                {
                    "DOI": FIXTURE_SAMPLE["doi"],
                    "title": [FIXTURE_TITLE],
                    "container-title": [FIXTURE_SAMPLE["container"]],
                    "volume": FIXTURE_SAMPLE["volume"],
                    "issue": FIXTURE_SAMPLE["issue"],
                    "page": FIXTURE_SAMPLE["pages"],
                    "publisher": FIXTURE_SAMPLE["publisher"],
                    "publisher-location": FIXTURE_SAMPLE["place"],
                    "issued": {"date-parts": [[2020]]},
                    "author": [{"family": "Smith"}],
                }
            ]
        }
    }


def crossref_doi_lookup(doi: str) -> dict[str, Any] | None:
    """Direct pinned Crossref ``/works/{doi}`` lookup with strict canonical DOI match."""
    if safe_url.resolver_mode() != "live" or not (cleaned := valid_doi(doi)):
        return None
    expected_doi = canonical_doi(cleaned)
    if not expected_doi:
        return None
    url = f"https://api.crossref.org/works/{urllib.parse.quote(cleaned, safe='')}"
    if email := unpaywall_email():
        url += "?" + urllib.parse.urlencode({"mailto": email})
    if not is_pinned_registry_url(url, allowed_hosts=CROSSREF_ALLOWED_HOSTS, path_prefix="/works/"):
        return None
    payload, _err = registry_fetch_json(
        url,
        allowed_hosts=CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works/",
        timeout_seconds=DOI_LOOKUP_TIMEOUT,
        registry_name="Crossref",
        extra_secrets=lookup_url_secrets(),
    )
    message = payload.get("message") if isinstance(payload, Mapping) else None
    if not isinstance(message, dict):
        return None
    returned_doi = canonical_doi(message.get("DOI"))
    if not returned_doi or returned_doi != expected_doi:
        return None
    return registry_parse.record_from_crossref_message(message)


def doi_org_lookup(doi: str) -> dict[str, Any] | None:
    """Direct pinned ``doi.org/api/handles/{doi}`` URL lookup (5s, single attempt)."""
    if not (cleaned := valid_doi(doi)):
        return None
    mode = safe_url.resolver_mode()
    if mode == "fixture":
        return dict(FIXTURE_SAMPLE) if cleaned == canonical_doi(FIXTURE_SAMPLE["doi"]) else None
    if mode != "live":
        return None
    url = f"https://doi.org/api/handles/{urllib.parse.quote(cleaned)}"
    if not is_pinned_registry_url(
        url, allowed_hosts=DOI_ORG_ALLOWED_HOSTS, path_prefix="/api/handles/"
    ):
        return None
    secrets = lookup_url_secrets()
    payload, _err = registry_fetch_json(
        url,
        allowed_hosts=DOI_ORG_ALLOWED_HOSTS,
        path_prefix="/api/handles/",
        timeout_seconds=DOI_LOOKUP_TIMEOUT,
        registry_name="doi.org",
        extra_secrets=secrets,
    )
    values = payload.get("values") if isinstance(payload, Mapping) else None
    if not isinstance(values, list):
        return None
    for item in values:
        if isinstance(item, dict) and item.get("type") == "URL":
            data = item.get("data", {})
            if isinstance(data, dict) and (
                target := valid_lookup_url(data.get("value"), extra_secrets=secrets)
            ):
                return {"doi": cleaned, "url": target}
    return None
