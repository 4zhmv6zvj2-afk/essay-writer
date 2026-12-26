"""Free public look-ups for gathered sources only. not in the sources on misses."""

from __future__ import annotations

import json as json
import re
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from essay_writer.research import registry_parse, safe_url
from essay_writer.research.oa_links import extract_unpaywall_oa_urls
from essay_writer.research.openalex_parse import record_from_openalex_work, valid_lookup_url
from essay_writer.research.registry_check import (
    MAX_LOOKUP_BYTES as MAX_LOOKUP_BYTES,
)
from essay_writer.research.registry_check import (
    USER_AGENT as USER_AGENT,
)
from essay_writer.research.registry_check import (
    check_two_registry_existence as check_two_registry_existence,
)
from essay_writer.research.registry_check import crossref_year as _crossref_year
from essay_writer.research.registry_check import fetch_json_object
from essay_writer.research.registry_check import openalex_api_key as openalex_api_key
from essay_writer.research.registry_check import unpaywall_email as unpaywall_email
from essay_writer.research.registry_parse import (
    crossref_retraction_info as crossref_retraction_info,
)
from essay_writer.research.registry_parse import pinned_hosts_for_url
from essay_writer.research.sources import (
    ET_AL_TAIL,
    canonical_doi,
    structured_authors,
    surname,
    valid_doi,
)

_exact_crossref_title = registry_parse.exact_crossref_title
_normalize_registry_title = registry_parse.normalize_registry_title
_record_from_crossref_message = registry_parse.record_from_crossref_message
_title_matches = registry_parse.title_matches
_year_int = registry_parse.year_int

LOOKUP_TIMEOUT = 15.0
RESOLVER_FILLABLE = (
    "doi",
    "container",
    "container_title_short",
    "subtitle",
    "volume",
    "issue",
    "pages",
    "article_number",
    "publisher",
    "place",
    "institution",
    "url",
    "accessed",
    "published_date",
    "source_type",
    "isbn",
    "issn",
    "editors",
    "translators",
)
LookupRecord = dict[str, Any]
ResolverCall = dict[str, str]
EnrichResult = tuple[list[dict[str, Any]], list[ResolverCall], dict[str, Any]]

FIXTURE_TITLE = "Maritime chokepoints and energy security"
FIXTURE_SAMPLE: LookupRecord = {
    "doi": "10.5555/fixture-chokepoint",
    "container": "Journal of Transport Geography",
    "volume": "42",
    "issue": "3",
    "pages": "101-112",
    "publisher": "Elsevier",
    "place": "London",
    "url": "https://doi.org/10.5555/fixture-chokepoint",
}
OPPOSING_MARKERS = (
    "opposing view",
    "counterargument",
    "counter-argument",
    "critics argue",
    "on the other hand",
)
_CROSSREF_SELECT = (
    "DOI,type,title,subtitle,container-title,short-container-title,volume,issue,page,"
    "article-number,publisher,publisher-location,institution,ISBN,ISSN,issued,"
    "published-print,published-online,published,author,editor,translator,updated-by,relation"
)
_CROSSREF_BOOK_REPORT_FILTER = (
    "type:book,type:book-chapter,type:report,type:proceedings-article,"
    "type:monograph,type:edited-book,type:posted-content"
)

resolver_mode = safe_url.resolver_mode


def _lookup_json(url: str) -> dict[str, Any] | None:
    """GET one look-up URL through safe_url. A refusal, an HTTP error, or a miss is None."""
    if safe_url.resolver_mode() != "live":
        return None
    payload, _status, _err = fetch_json_object(
        url,
        timeout=LOOKUP_TIMEOUT,
        max_bytes=MAX_LOOKUP_BYTES,
        allowed_hosts=pinned_hosts_for_url(url),
    )
    return payload


def _doi_in_text(doi: str, text: str) -> bool:
    needle = canonical_doi(doi)
    if not needle:
        return False
    folded = text.casefold()
    if needle in folded:
        return True
    compact = re.sub(r"\s+", "", needle)
    return bool(compact) and compact in re.sub(r"\s+", "", folded)


def _name_key(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text).casefold() if ch.isalpha())


def _surname(author: object) -> str | None:
    if isinstance(author, dict):
        return next(
            (
                v.strip()
                for k in ("family", "name", "literal")
                if isinstance((v := author.get(k)), str) and v.strip()
            ),
            None,
        )
    if isinstance(author, (list, tuple)):
        return next((found for item in author if (found := _surname(item))), None)
    if isinstance(author, str) and (cleaned := ET_AL_TAIL.sub("", author.strip()).strip()):
        if parsed := structured_authors(cleaned):
            first = parsed[0]
            for key in ("family", "organisation"):
                val = first.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return surname(cleaned) or None
    return None


def _has_author_surname(candidates: Iterable[object], wanted: str) -> bool:
    return any((name := _surname(item)) and _name_key(name) == wanted for item in candidates)


def _match_crossref_items(
    items: list[Any],
    query: str,
    wanted_year: int | None,
    wanted_author: str,
) -> LookupRecord | None:
    if not items:
        return None
    if wanted_year is None and not wanted_author:
        matches = [item for item in items if _exact_crossref_title(item, query)]
        return _record_from_crossref_message(matches[0]) if len(matches) == 1 else None
    for item in items:
        if not _exact_crossref_title(item, query):
            continue
        if wanted_year is not None and _crossref_year(item) != wanted_year:
            continue
        authors = item.get("author")
        if wanted_author and not (
            isinstance(authors, list) and _has_author_surname(authors, wanted_author)
        ):
            continue
        return _record_from_crossref_message(item)
    return None


def _crossref_items(payload: object) -> list[Any]:
    if not isinstance(payload, Mapping):
        return []
    message = payload.get("message")
    raw_items = message.get("items") if isinstance(message, Mapping) else None
    return raw_items if isinstance(raw_items, list) else []


def crossref_doi_lookup(doi: str) -> LookupRecord | None:
    """Direct Crossref /works/{doi} lookup for metadata and Retraction Watch updates."""
    if safe_url.resolver_mode() != "live" or not (cleaned := valid_doi(doi)):
        return None
    url = f"https://api.crossref.org/works/{urllib.parse.quote(cleaned, safe='')}"
    if email := unpaywall_email():
        url += "?" + urllib.parse.urlencode({"mailto": email})
    payload = _lookup_json(url)
    message = payload.get("message") if isinstance(payload, Mapping) else None
    return _record_from_crossref_message(message) if isinstance(message, dict) else None


def crossref_lookup(
    query: str,
    *,
    fetch: Callable[[str], dict[str, Any]] | None = None,
    year: object = None,
    author: object = None,
) -> LookupRecord | None:
    """One exact Crossref match, checked against the gathered year and author."""
    wanted_year = _year_int(year)
    family = _surname(author)
    wanted_author = _name_key(family) if family else ""
    if fetch is not None:
        return _match_crossref_items(
            _crossref_items(fetch(query)), query, wanted_year, wanted_author
        )
    if safe_url.resolver_mode() != "live":
        return None
    terms = [
        *([] if not family else [family]),
        query,
        *([] if wanted_year is None else [str(wanted_year)]),
    ]
    base_params: dict[str, Any] = {
        "query.bibliographic": " ".join(terms),
        "rows": 5,
        "select": _CROSSREF_SELECT,
    }
    if email := unpaywall_email():
        base_params["mailto"] = email
    filters: tuple[str | None, ...] = (
        ("type:journal-article", _CROSSREF_BOOK_REPORT_FILTER)
        if (wanted_year is not None or wanted_author)
        else (None,)
    )
    for type_filter in filters:
        params = {**base_params, **({"filter": type_filter} if type_filter is not None else {})}
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
        if matched := _match_crossref_items(
            _crossref_items(_lookup_json(url)), query, wanted_year, wanted_author
        ):
            return matched
    return None


def fixture_crossref_fetch(query: str) -> dict[str, object]:
    if not _title_matches(query, FIXTURE_TITLE):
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


def _lookup_url_secrets(email: str = "") -> tuple[str, ...]:
    return tuple(s for s in (email.strip(), unpaywall_email() or "", openalex_api_key() or "") if s)


def openalex_lookup(
    query: str,
    *,
    year: object = None,
    author: object = None,
) -> LookupRecord | None:
    """One exact OpenAlex match, checked against the gathered year and author."""
    if safe_url.resolver_mode() != "live":
        return None
    wanted_year = _year_int(year)
    family = _surname(author)
    wanted_author = _name_key(family) if family else ""
    params: dict[str, Any] = {"search": query, "per_page": 3}
    if key := openalex_api_key():
        params["api_key"] = key
    payload = _lookup_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params))
    raw_results = payload.get("results") if isinstance(payload, Mapping) else None
    if not isinstance(raw_results, list):
        return None
    rows = raw_results if (wanted_year is not None or wanted_author) else raw_results[:1]
    for work in rows:
        if not isinstance(work, dict):
            continue
        title = work.get("title")
        if not isinstance(title, str) or not _title_matches(query, title):
            continue
        if wanted_year is not None and _year_int(work.get("publication_year")) != wanted_year:
            continue
        if wanted_author:
            authorships = work.get("authorships")
            displays = [
                a.get("display_name") if isinstance(a, dict) else a
                for item in (authorships if isinstance(authorships, list) else ())
                if isinstance(item, dict) and (a := item.get("author")) is not None
            ]
            if not _has_author_surname(displays, wanted_author):
                continue
        return record_from_openalex_work(work, extra_secrets=_lookup_url_secrets())
    return None


def doi_org_lookup(doi: str) -> LookupRecord | None:
    if not (cleaned := valid_doi(doi)):
        return None
    mode = safe_url.resolver_mode()
    if mode == "fixture":
        return dict(FIXTURE_SAMPLE) if cleaned == canonical_doi(FIXTURE_SAMPLE["doi"]) else None
    if mode != "live":
        return None
    payload = _lookup_json(f"https://doi.org/api/handles/{urllib.parse.quote(cleaned)}")
    values = payload.get("values") if isinstance(payload, Mapping) else None
    if not isinstance(values, list):
        return None
    secrets = _lookup_url_secrets()
    for item in values:
        if isinstance(item, dict) and item.get("type") == "URL":
            data = item.get("data", {})
            if isinstance(data, dict) and (
                target := valid_lookup_url(data.get("value"), extra_secrets=secrets)
            ):
                return {"doi": cleaned, "url": target}
    return None


def unpaywall_doi_url(doi: str, email: str) -> str:
    """DOI lookup. GET /v2/search is retired and is not used."""
    cleaned = valid_doi(doi, strict_prefix=False)
    if not cleaned:
        raise ValueError("Invalid DOI for Unpaywall lookup.")
    return (
        f"https://api.unpaywall.org/v2/{urllib.parse.quote(cleaned, safe='')}?"
        + urllib.parse.urlencode({"email": email})
    )


def unpaywall_lookup(doi: str, email: str) -> LookupRecord | None:
    if not (cleaned := valid_doi(doi, strict_prefix=False)):
        return None
    mode = safe_url.resolver_mode()
    if mode == "fixture":
        return (
            {"url": "https://example.org/fixture-open-access.pdf"}
            if cleaned == canonical_doi(FIXTURE_SAMPLE["doi"])
            else None
        )
    if mode != "live" or (payload := _lookup_json(unpaywall_doi_url(cleaned, email))) is None:
        return None
    secrets = _lookup_url_secrets(email)
    mirrors = [
        m
        for raw in extract_unpaywall_oa_urls(payload, limit=5)
        if (m := valid_lookup_url(raw, extra_secrets=secrets))
    ]
    best = payload.get("best_oa_location")
    if isinstance(best, dict) and (
        clean_landing := valid_lookup_url(
            best.get("url_for_landing_page") or best.get("url"), extra_secrets=secrets
        )
    ):
        record: LookupRecord = {"url": clean_landing}
        if mirrors and (len(mirrors) > 1 or mirrors[0] != clean_landing):
            record["oa_urls"] = mirrors
        return record
    return {"url": mirrors[0], "oa_urls": mirrors} if mirrors else None


def _copy_lookup_value(value: object) -> str | list[str] | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()] or None
    return None


def _merge_record(target: LookupRecord, incoming: LookupRecord) -> None:
    for key in RESOLVER_FILLABLE:
        if key not in target and (copied := _copy_lookup_value(incoming.get(key))) is not None:
            target[key] = copied
    if incoming.get("retracted") == "true":
        target["retracted"] = "true"
    notice = incoming.get("retraction_doi")
    if isinstance(notice, str) and notice.strip() and "retraction_doi" not in target:
        target["retraction_doi"] = notice.strip()


def _lookup_chain(
    title: str | None,
    doi_in_file: str | None,
    *,
    year: object = None,
    author: object = None,
) -> tuple[LookupRecord | None, list[ResolverCall]]:
    calls: list[ResolverCall] = []
    merged: LookupRecord = {}
    mode = safe_url.resolver_mode()
    if mode not in {"live", "fixture"}:
        return None, calls
    fetch = fixture_crossref_fetch if mode == "fixture" else None

    def _record_step(name: str, looked_up: str, rec: LookupRecord | None) -> LookupRecord | None:
        calls.append(
            {"name": name, "looked_up": looked_up, "result": "matched" if rec else "missed"}
        )
        if rec:
            _merge_record(merged, rec)
        return rec

    crossref_matched_doi = ""
    if title:
        looked_up = title.strip()
        rec = (
            crossref_lookup(looked_up, fetch=fetch)
            if fetch
            else crossref_lookup(looked_up, year=year, author=author)
        )
        if matched := _record_step("crossref", looked_up, rec):
            crossref_matched_doi = canonical_doi(matched.get("doi"))
        _record_step("openalex", looked_up, openalex_lookup(looked_up, year=year, author=author))

    if doi_key := (doi_in_file or merged.get("doi")):
        looked_up = canonical_doi(doi_key) or doi_key.strip()
        if mode != "fixture" and canonical_doi(looked_up) != crossref_matched_doi:
            _record_step("crossref", looked_up, crossref_doi_lookup(looked_up))
        _record_step("doi.org", looked_up, doi_org_lookup(looked_up))
        if email := unpaywall_email():
            _record_step("unpaywall", looked_up, unpaywall_lookup(looked_up, email))
        else:
            calls.append(
                {
                    "name": "unpaywall",
                    "looked_up": looked_up,
                    "result": "missed",
                    "reason": "email not configured",
                }
            )
    return (merged or None), calls


def _gathered_title_or_doi(source: dict[str, Any], text: str) -> tuple[str | None, str | None]:
    raw_title = source.get("title")
    title_text = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
    matched_title: str | None = None
    folded = text.casefold()
    collapsed = re.sub(r"\s+", " ", folded)
    if title_text:
        if (
            title_text.casefold() in folded
            or re.sub(r"\s+", " ", title_text.casefold()) in collapsed
            or _normalize_registry_title(title_text) in _normalize_registry_title(collapsed)
            or any(
                len(line) > 12 and " " in line and _title_matches(line, title_text)
                for raw_line in text.splitlines()
                if (line := raw_line.strip())
            )
        ):
            matched_title = title_text
    raw_doi = source.get("doi")
    matched_doi = (
        raw_doi.strip()
        if isinstance(raw_doi, str) and raw_doi.strip() and _doi_in_text(raw_doi, text)
        else None
    )
    return matched_title, matched_doi


def apply_lookup_fields(
    source: dict[str, Any],
    text: str,
) -> tuple[dict[str, Any], list[ResolverCall], dict[str, str]]:
    """Fill blank resolver fields when the gathered text supports a match."""
    title, doi_in_file = _gathered_title_or_doi(source, text)
    needs_work = (
        any(f not in source for f in RESOLVER_FILLABLE) or source.get("retracted") is not True
    )
    if not needs_work or (title is None and doi_in_file is None):
        return source, [], {}
    record, calls = _lookup_chain(
        title, doi_in_file, year=source.get("year"), author=source.get("author")
    )
    provenance: dict[str, str] = dict(source.get("field_sources") or {})
    updated = dict(source)
    if not record:
        return updated, calls, provenance
    for field in RESOLVER_FILLABLE:
        if field not in updated and (copied := _copy_lookup_value(record.get(field))) is not None:
            updated[field] = copied
            provenance[field] = "lookup"
    if record.get("retracted") == "true":
        updated["retracted"] = True
        provenance["retracted"] = "lookup"
        if isinstance((notice := record.get("retraction_doi")), str) and notice.strip():
            updated["retraction_doi"] = notice.strip()
            provenance["retraction_doi"] = "lookup"
    if provenance:
        updated["field_sources"] = provenance
    return updated, calls, provenance


def enrich_sources(sources: list[dict[str, Any]], texts: dict[str, str]) -> EnrichResult:
    """Fill blank resolver fields. The third value is what this pass showed."""
    enriched: list[dict[str, Any]] = []
    all_calls: list[ResolverCall] = []
    resolver_digest: dict[str, Any] = {}
    for source in sources:
        updated, calls, _provenance = apply_lookup_fields(source, texts.get(source["locator"], ""))
        enriched.append(updated)
        all_calls.extend(calls)
        resolver_digest[source["id"]] = {f: updated[f] for f in RESOLVER_FILLABLE if f in updated}
    return enriched, all_calls, resolver_digest


def find_opposing_point(sources: list[dict[str, Any]], texts: dict[str, str]) -> dict[str, object]:
    for source in sources:
        text = texts.get(source["locator"], "")
        lowered = text.casefold()
        for marker in OPPOSING_MARKERS:
            if marker in lowered:
                start = lowered.index(marker)
                return {
                    "found": True,
                    "source_id": source["id"],
                    "quote": text[start : start + 240].strip(),
                }
    return {"found": False, "note": "no opposing point was found in gathered sources"}


def field_provenance(source: dict[str, Any]) -> dict[str, str]:
    explicit = source.get("field_sources") or {}
    mapping = {
        field: explicit.get(field, "file")
        for field in ("author", "title", "year", "quote", *RESOLVER_FILLABLE)
        if field in source
    }
    for field, origin in explicit.items():
        if field in source:
            mapping[field] = origin
    return mapping
