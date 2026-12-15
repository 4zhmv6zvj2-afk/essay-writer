"""Free public look-ups for gathered sources only. not in the sources on misses."""

from __future__ import annotations

import http.client
import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any

from essay_writer import __version__
from essay_writer.brief.programme import FREE_RESOLVERS, PAID_RESOLVERS
from essay_writer.citations.harvard import page_value_kind
from essay_writer.research import safe_url
from essay_writer.research.sources import canonical_doi, valid_doi
from essay_writer.workspace import setup_store

MAX_LOOKUP_BYTES = 1024 * 1024
LOOKUP_TIMEOUT = 15.0
USER_AGENT = f"essay-writer/{__version__} (+https://github.com/4zhmv6zvj2-afk/essay-writer)"

RESOLVER_FILLABLE = (
    "doi",
    "container",
    "volume",
    "issue",
    "pages",
    "article_number",
    "publisher",
    "place",
    "url",
    "accessed",
)

LookupRecord = dict[str, str]
ResolverCall = dict[str, str]
EnrichResult = tuple[list[dict[str, Any]], list[ResolverCall], dict[str, Any]]

# Saved Crossref-style sample for tests (no live network).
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


def resolver_mode() -> str:
    return os.environ.get("ESSAY_WRITER_RESOLVERS", "live").strip().casefold() or "live"


def _lookup_json(url: str) -> dict[str, Any] | None:
    """GET one look-up URL through safe_url. A refusal, an HTTP error, or a miss is None."""
    try:
        with safe_url.open_url(
            url,
            timeout=LOOKUP_TIMEOUT,
            max_bytes=MAX_LOOKUP_BYTES,
            headers={"User-Agent": USER_AGENT},
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                return None
            payload = json.loads(response.read().decode("utf-8"))
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def unpaywall_email() -> str | None:

    raw = os.environ.get("ESSAY_WRITER_UNPAYWALL_EMAIL", "").strip()
    if raw:
        return raw
    return setup_store.read_setup_secret("ESSAY_WRITER_UNPAYWALL_EMAIL")


def openalex_api_key() -> str | None:
    """OpenAlex key. Keyless use shares a small daily budget for the network IP."""

    raw = os.environ.get("OPENALEX_API_KEY", "").strip()
    if raw:
        return raw
    return setup_store.read_setup_secret("OPENALEX_API_KEY")


def _paid_name(text: str) -> str | None:
    lowered = text.casefold()
    for name in PAID_RESOLVERS:
        if name in lowered:
            return name
    return None


def refuse_paid_resolver(name: object) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    return _paid_name(name)


def _normalize_title(title: str) -> str:
    collapsed = re.sub(r"\s+", " ", title.strip().casefold())
    return collapsed


def _title_matches(gathered_title: str, record_title: str) -> bool:
    return _normalize_title(gathered_title) == _normalize_title(record_title)


def _doi_in_text(doi: str, text: str) -> bool:
    needle = canonical_doi(doi)
    if not needle:
        return False
    folded = text.casefold()
    if needle in folded:
        return True
    compact = re.sub(r"\s+", "", needle)
    return bool(compact) and compact in re.sub(r"\s+", "", folded)


def crossref_retraction_info(message: Mapping[str, Any]) -> tuple[bool, str]:
    """Return (True, notice_doi) when Crossref updated-by marks a work retracted."""
    updates = message.get("updated-by")
    if not isinstance(updates, list):
        return False, ""
    for item in updates:
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("type") or "").strip().casefold()
        label = str(item.get("label") or "").strip().casefold()
        if kind == "retraction" or label == "retraction":
            notice_doi = str(item.get("DOI") or "").strip()
            return True, notice_doi
    return False, ""


def _record_from_crossref_message(message: dict[str, Any]) -> LookupRecord:
    record: LookupRecord = {}
    doi = message.get("DOI")
    if isinstance(doi, str) and doi.strip():
        record["doi"] = doi.strip()
    for key, field in (
        ("container-title", "container"),
        ("volume", "volume"),
        ("issue", "issue"),
        ("page", "pages"),
        ("publisher", "publisher"),
        ("publisher-location", "place"),
    ):
        value = message.get(key)
        if isinstance(value, list) and value and isinstance(value[0], str):
            record[field] = value[0].strip()
        elif isinstance(value, str) and value.strip():
            record[field] = value.strip()
    page = record.pop("pages", None)
    article = message.get("article-number")
    if isinstance(article, str) and article.strip():
        record["article_number"] = article.strip()
    if isinstance(page, str) and page.strip():
        kind = page_value_kind(page)
        if kind == "article" and "article_number" not in record:
            record["article_number"] = page.strip()
        elif kind != "article":
            record["pages"] = page.strip()
    if record.get("doi"):
        record["url"] = f"https://doi.org/{record['doi']}"
    retracted, notice_doi = crossref_retraction_info(message)
    if retracted:
        record["retracted"] = "true"
        if notice_doi:
            record["retraction_doi"] = notice_doi
    return record


def _name_key(text: str) -> str:
    """Letters only, accent-folded, for a surname comparison."""
    folded = unicodedata.normalize("NFKD", text)
    return "".join(char for char in folded.casefold() if char.isalpha())


def _surname(author: object) -> str | None:
    """One author's family name from a string, a list, or a Crossref author object."""
    if isinstance(author, dict):
        for key in ("family", "name", "literal"):
            value = author.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None
    if isinstance(author, (list, tuple)):
        for item in author:
            found = _surname(item)
            if found:
                return found
        return None
    if isinstance(author, str) and author.strip():
        value = author.strip()
        if "," in value:
            return value.split(",", 1)[0].strip() or None
        parts = value.split()
        return parts[-1] if parts else None
    return None


def _year_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("issued", "published-print", "published-online", "published"):
        value = item.get(key)
        if not isinstance(value, dict):
            continue
        parts = value.get("date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
            found = _year_int(parts[0][0])
            if found is not None:
                return found
    return None


def _crossref_has_author(item: dict[str, Any], wanted: str) -> bool:
    authors = item.get("author")
    if not isinstance(authors, list):
        return False
    for author in authors:
        name = _surname(author)
        if name and _name_key(name) == wanted:
            return True
    return False


_CROSSREF_SELECT = (
    "DOI,title,container-title,volume,issue,page,article-number,"
    "publisher,publisher-location,issued,author,updated-by"
)
_CROSSREF_BOOK_REPORT_FILTER = "type:book,type:book-chapter,type:report"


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
        if len(matches) != 1:
            return None
        return _record_from_crossref_message(matches[0])
    for item in items:
        if not _exact_crossref_title(item, query):
            continue
        if wanted_year is not None and _crossref_year(item) != wanted_year:
            continue
        if wanted_author and not _crossref_has_author(item, wanted_author):
            continue
        return _record_from_crossref_message(item)
    return None


def crossref_doi_lookup(doi: str) -> LookupRecord | None:
    """Direct Crossref /works/{doi} lookup for metadata and Retraction Watch updates."""
    if resolver_mode() == "fixture":
        return None
    cleaned = valid_doi(doi)
    if not cleaned:
        return None
    url = f"https://api.crossref.org/works/{urllib.parse.quote(cleaned, safe='')}"
    email = unpaywall_email()
    if email:
        url += "?" + urllib.parse.urlencode({"mailto": email})
    payload = _lookup_json(url)
    if payload is None:
        return None
    message = payload.get("message")
    if not isinstance(message, dict):
        return None
    return _record_from_crossref_message(message)


def crossref_lookup(
    query: str,
    *,
    fetch: Callable[[str], dict[str, Any]] | None = None,
    year: object = None,
    author: object = None,
) -> LookupRecord | None:
    """One exact Crossref match, checked against the gathered year and author.

    With no year or author, every returned row is read and a row is accepted
    only when it is the only exact title. With either one, the query carries
    the citation so Crossref ranks the work above recommendation rows, and
    every returned row must also agree on what is known. A same-title work
    from another year or author is not a match.
    """
    wanted_year = _year_int(year)
    surname = _surname(author)
    wanted_author = _name_key(surname) if surname else ""
    if fetch is not None:
        payload = fetch(query)
        message = payload.get("message")
        items = message.get("items", []) if isinstance(message, dict) else []
        return _match_crossref_items(items, query, wanted_year, wanted_author)

    terms = [query]
    if surname:
        terms.insert(0, surname)
    if wanted_year is not None:
        terms.append(str(wanted_year))
    base_params: dict[str, Any] = {
        "query.bibliographic": " ".join(terms),
        "rows": 5,
        "select": _CROSSREF_SELECT,
    }
    email = unpaywall_email()
    if email:
        # Documented polite pool: add the contact email to the request.
        base_params["mailto"] = email

    if wanted_year is not None or wanted_author:
        # Dataset rows ("Faculty Opinions recommendation of ...") crowd the
        # real work out of the first page. Try journal articles first, then
        # fall back to books, book chapters, and reports on a miss.
        filters: tuple[str | None, ...] = (
            "type:journal-article",
            _CROSSREF_BOOK_REPORT_FILTER,
        )
    else:
        filters = (None,)

    for type_filter in filters:
        params = dict(base_params)
        if type_filter is not None:
            params["filter"] = type_filter
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
        fetched = _lookup_json(url)
        if fetched is None:
            continue
        message = fetched.get("message")
        items = message.get("items", []) if isinstance(message, dict) else []
        matched = _match_crossref_items(items, query, wanted_year, wanted_author)
        if matched is not None:
            return matched
    return None


def _exact_crossref_title(item: object, query: str) -> bool:
    if not isinstance(item, dict):
        return False
    titles = item.get("title") or []
    title = titles[0] if titles else ""
    return isinstance(title, str) and _title_matches(query, title)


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


def _openalex_has_author(work: dict[str, Any], wanted: str) -> bool:
    authorships = work.get("authorships")
    if not isinstance(authorships, list):
        return False
    for item in authorships:
        if not isinstance(item, dict):
            continue
        author = item.get("author")
        display = author.get("display_name") if isinstance(author, dict) else author
        name = _surname(display)
        if name and _name_key(name) == wanted:
            return True
    return False


def _record_from_openalex_work(work: dict[str, Any]) -> LookupRecord:
    record: LookupRecord = {}
    doi = canonical_doi(work.get("doi"))
    if doi:
        record["doi"] = doi
    primary = work.get("primary_location") or {}
    if isinstance(primary, dict):
        source = primary.get("source") or {}
        if isinstance(source, dict):
            name = source.get("display_name")
            if isinstance(name, str) and name.strip():
                record["container"] = name.strip()
    oa_url = openalex_oa_url(work)
    if oa_url:
        record["url"] = oa_url
    if work.get("is_retracted") is True:
        record["retracted"] = "true"
    return record


def openalex_lookup(
    query: str,
    *,
    year: object = None,
    author: object = None,
) -> LookupRecord | None:
    """One exact OpenAlex match, checked against the gathered year and author.

    With no year or author, only the first row is read. With either one, a
    same-title work from another year or author is not a match, including
    when it is the first row.
    """
    # OpenAlex is optional enrichment; fixture mode returns nothing (Crossref carries tests).
    if resolver_mode() == "fixture":
        return None
    wanted_year = _year_int(year)
    surname = _surname(author)
    wanted_author = _name_key(surname) if surname else ""
    params = {"search": query, "per_page": 3}
    key = openalex_api_key()
    if key:
        params["api_key"] = key
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    payload = _lookup_json(url)
    if payload is None:
        return None
    results = payload.get("results") or []
    rows = results if (wanted_year is not None or wanted_author) else results[:1]
    for work in rows:
        if not isinstance(work, dict):
            continue
        title = work.get("title") or ""
        if not isinstance(title, str) or not _title_matches(query, title):
            continue
        if wanted_year is not None and _year_int(work.get("publication_year")) != wanted_year:
            continue
        if wanted_author and not _openalex_has_author(work, wanted_author):
            continue
        return _record_from_openalex_work(work)
    return None


def doi_org_lookup(doi: str) -> LookupRecord | None:
    cleaned = valid_doi(doi)
    if not cleaned:
        return None
    if resolver_mode() == "fixture":
        if cleaned == canonical_doi(FIXTURE_SAMPLE["doi"]):
            return dict(FIXTURE_SAMPLE)
        return None
    url = f"https://doi.org/api/handles/{urllib.parse.quote(cleaned)}"
    payload = _lookup_json(url)
    if payload is None:
        return None
    values = payload.get("values") or []
    for item in values:
        if isinstance(item, dict) and item.get("type") == "URL":
            data = item.get("data", {})
            if isinstance(data, dict):
                value = data.get("value")
                if isinstance(value, str) and value.strip():
                    return {"doi": cleaned, "url": value.strip()}
    return None


def unpaywall_doi_url(doi: str, email: str) -> str:
    """DOI lookup. GET /v2/search is retired and is not used."""
    cleaned = valid_doi(doi, strict_prefix=False)
    if not cleaned:
        raise ValueError("Invalid DOI for Unpaywall lookup.")
    return (
        "https://api.unpaywall.org/v2/"
        + urllib.parse.quote(cleaned, safe="")
        + "?"
        + urllib.parse.urlencode({"email": email})
    )


def openalex_oa_url(work: dict[str, Any]) -> str | None:
    """Free-PDF address from best_oa_location, then the primary landing page."""
    best = work.get("best_oa_location")
    if isinstance(best, dict):
        pdf = best.get("pdf_url")
        if isinstance(pdf, str) and pdf.strip():
            return pdf.strip()
        landing = best.get("landing_page_url")
        if isinstance(landing, str) and landing.strip():
            return landing.strip()
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        landing = primary.get("landing_page_url")
        if isinstance(landing, str) and landing.strip():
            return landing.strip()
    return None


def unpaywall_lookup(doi: str, email: str) -> LookupRecord | None:
    cleaned = valid_doi(doi, strict_prefix=False)
    if not cleaned:
        return None
    if resolver_mode() == "fixture":
        if cleaned == canonical_doi(FIXTURE_SAMPLE["doi"]):
            return {"url": "https://example.org/fixture-open-access.pdf"}
        return None
    url = unpaywall_doi_url(cleaned, email)
    payload = _lookup_json(url)
    if payload is None:
        return None
    best = payload.get("best_oa_location") or {}
    if isinstance(best, dict):
        landing = best.get("url_for_landing_page") or best.get("url")
        if isinstance(landing, str) and landing.strip():
            return {"url": landing.strip()}
    return None


def _merge_record(target: LookupRecord, incoming: LookupRecord) -> None:
    for key, value in incoming.items():
        if key in RESOLVER_FILLABLE and isinstance(value, str) and value.strip():
            if key not in target:
                target[key] = value.strip()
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
    mode = resolver_mode()
    if mode == "off":
        return None, calls

    fetch = fixture_crossref_fetch if mode == "fixture" else None

    crossref_matched_doi = ""
    if title:
        looked_up = title.strip()
        if fetch:
            # Fixture mode: the sample row is the answer, so the gathered
            # author and year are not checked against it.
            record = crossref_lookup(looked_up, fetch=fetch)
        else:
            record = crossref_lookup(looked_up, year=year, author=author)
        if record:
            calls.append({"name": "crossref", "looked_up": looked_up, "result": "matched"})
            _merge_record(merged, record)
            crossref_matched_doi = canonical_doi(record.get("doi"))
        else:
            calls.append({"name": "crossref", "looked_up": looked_up, "result": "missed"})
        oa = openalex_lookup(looked_up, year=year, author=author)
        if oa:
            calls.append({"name": "openalex", "looked_up": looked_up, "result": "matched"})
            _merge_record(merged, oa)
        else:
            calls.append({"name": "openalex", "looked_up": looked_up, "result": "missed"})

    doi_key = doi_in_file or merged.get("doi")
    if doi_key:
        looked_up = canonical_doi(doi_key) or doi_key.strip()
        if mode != "fixture" and canonical_doi(looked_up) != crossref_matched_doi:
            cr_doi = crossref_doi_lookup(looked_up)
            if cr_doi:
                calls.append({"name": "crossref", "looked_up": looked_up, "result": "matched"})
                _merge_record(merged, cr_doi)
            else:
                calls.append({"name": "crossref", "looked_up": looked_up, "result": "missed"})
        record = doi_org_lookup(looked_up)
        if record:
            calls.append({"name": "doi.org", "looked_up": looked_up, "result": "matched"})
            _merge_record(merged, record)
        else:
            calls.append({"name": "doi.org", "looked_up": looked_up, "result": "missed"})
        email = unpaywall_email()
        if email:
            record = unpaywall_lookup(looked_up, email)
            if record:
                calls.append({"name": "unpaywall", "looked_up": looked_up, "result": "matched"})
                _merge_record(merged, record)
            else:
                calls.append({"name": "unpaywall", "looked_up": looked_up, "result": "missed"})
        elif mode != "off":
            calls.append(
                {
                    "name": "unpaywall",
                    "looked_up": looked_up,
                    "result": "missed",
                    "reason": "email not configured",
                }
            )

    if not merged:
        return None, calls
    return merged, calls


def _gathered_title_or_doi(source: dict[str, Any], text: str) -> tuple[str | None, str | None]:
    title = source.get("title")
    title_text = title.strip() if isinstance(title, str) and title.strip() else None
    matched_title: str | None = None
    matched_doi: str | None = None
    folded = text.casefold()
    if title_text and title_text.casefold() in folded:
        matched_title = title_text
    else:
        for line in text.splitlines():
            cleaned = line.strip()
            if cleaned.casefold() in folded and len(cleaned) > 12 and " " in cleaned:
                if title_text and _normalize_title(cleaned) == _normalize_title(title_text):
                    matched_title = title_text
                    break
    for field in ("doi",):
        value = source.get(field)
        if isinstance(value, str) and value.strip() and _doi_in_text(value, text):
            matched_doi = value.strip()
            break
    return matched_title, matched_doi


def apply_lookup_fields(
    source: dict[str, Any],
    text: str,
) -> tuple[dict[str, Any], list[ResolverCall], dict[str, str]]:
    """Fill blank resolver fields when the gathered text supports a match."""
    title, doi_in_file = _gathered_title_or_doi(source, text)
    needs_fill = any(field not in source for field in RESOLVER_FILLABLE)
    needs_retraction_check = source.get("retracted") is not True
    if (not needs_fill and not needs_retraction_check) or (title is None and doi_in_file is None):
        return source, [], {}

    record, calls = _lookup_chain(
        title, doi_in_file, year=source.get("year"), author=source.get("author")
    )
    provenance: dict[str, str] = dict(source.get("field_sources") or {})
    updated = dict(source)
    if not record:
        return updated, calls, provenance

    for field in RESOLVER_FILLABLE:
        if field in updated:
            continue
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            updated[field] = value.strip()
            provenance[field] = "lookup"
    if record.get("retracted") == "true":
        updated["retracted"] = True
        provenance["retracted"] = "lookup"
        notice = record.get("retraction_doi")
        if isinstance(notice, str) and notice.strip():
            updated["retraction_doi"] = notice.strip()
            provenance["retraction_doi"] = "lookup"
    if provenance:
        updated["field_sources"] = provenance
    return updated, calls, provenance


def enrich_sources(sources: list[dict[str, Any]], texts: dict[str, str]) -> EnrichResult:
    """Fill blank resolver fields. The third value is what this pass showed.

    Those fills belong on the draft card. They are not a confirm fingerprint.
    A later pass that fills a field this pass missed does not change file hashes.
    """
    enriched: list[dict[str, Any]] = []
    all_calls: list[ResolverCall] = []
    resolver_digest: dict[str, Any] = {}
    for source in sources:
        text = texts.get(source["locator"], "")
        updated, calls, _provenance = apply_lookup_fields(source, text)
        enriched.append(updated)
        all_calls.extend(calls)
        resolver_digest[source["id"]] = {
            field: updated[field] for field in RESOLVER_FILLABLE if field in updated
        }
    return enriched, all_calls, resolver_digest


def find_opposing_point(sources: list[dict[str, Any]], texts: dict[str, str]) -> dict[str, object]:
    for source in sources:
        text = texts.get(source["locator"], "")
        lowered = text.casefold()
        for marker in OPPOSING_MARKERS:
            if marker not in lowered:
                continue
            start = lowered.index(marker)
            snippet = text[start : start + 240].strip()
            return {
                "found": True,
                "source_id": source["id"],
                "quote": snippet,
            }
    return {"found": False, "note": "no opposing point was found in gathered sources"}


def field_provenance(source: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    explicit = source.get("field_sources") or {}
    for field in (*("author", "title", "year", "quote"), *RESOLVER_FILLABLE):
        if field not in source:
            continue
        if field in explicit:
            mapping[field] = explicit[field]
        elif field in RESOLVER_FILLABLE and explicit.get(field) == "lookup":
            mapping[field] = "lookup"
        else:
            mapping[field] = "file"
    for field, origin in explicit.items():
        if field in source:
            mapping[field] = origin
    return mapping


def allowed_free_resolver(name: str) -> bool:
    return name.strip().casefold() in FREE_RESOLVERS
