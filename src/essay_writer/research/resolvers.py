"""Free public look-ups for gathered sources only. not in the sources on misses."""

from __future__ import annotations

import html
import http.client
import inspect
import json
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
from collections import deque
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Final

from camp_cite import page_value_kind
from decision_model import DecisionFallbackTracker
from essay_writer import __version__
from essay_writer.brief.programme import FREE_RESOLVERS, PAID_RESOLVERS
from essay_writer.decisions.rerank import rerank_search_candidates
from essay_writer.diagnostics import redaction
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    normalized_title_key,
    rank_snowball_candidates,
    sanitize_evidence_text,
)
from essay_writer.domain.study_quality import assess_study_quality
from essay_writer.research import safe_url
from essay_writer.research.sources import (
    ET_AL_TAIL,
    canonical_doi,
    structured_authors,
    surname,
    valid_doi,
)
from essay_writer.workspace import setup_store

MAX_LOOKUP_BYTES = 1024 * 1024
LOOKUP_TIMEOUT = 15.0
USER_AGENT = f"essay-writer/{__version__} (+https://github.com/4zhmv6zvj2-afk/essay-writer)"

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
    if _normalize_title(gathered_title) == _normalize_title(record_title):
        return True
    norm_gathered = _normalize_registry_title(gathered_title)
    return bool(norm_gathered) and norm_gathered == _normalize_registry_title(record_title)


def _doi_in_text(doi: str, text: str) -> bool:
    needle = canonical_doi(doi)
    if not needle:
        return False
    folded = text.casefold()
    if needle in folded:
        return True
    compact = re.sub(r"\s+", "", needle)
    return bool(compact) and compact in re.sub(r"\s+", "", folded)


_UNSAFE_REGISTRY_CHARS_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
_MAX_REGISTRY_CONTRIBUTORS: Final[int] = 100
_MAX_REGISTRY_TITLE_CHARS: Final[int] = 2_000
_MAX_REGISTRY_NAME_CHARS: Final[int] = 200
_MAX_REGISTRY_FIELD_CHARS: Final[int] = 500


def _clean_registry_str(raw: object, *, max_chars: int = _MAX_REGISTRY_FIELD_CHARS) -> str:
    """Require a str, strip XML-illegal control/bidi chars, and cap length."""
    if not isinstance(raw, str):
        return ""
    cleaned = _UNSAFE_REGISTRY_CHARS_RE.sub("", raw).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


def _extract_capped_contributors(
    raw: object,
    extract_one: Callable[[Mapping[str, Any]], str],
    *,
    limit: int = _MAX_REGISTRY_CONTRIBUTORS,
) -> list[str]:
    """Bound contributor lists to ``limit`` while preserving the final contributor."""
    if not isinstance(raw, list):
        return []
    head: list[str] = []
    last_head_idx = -1
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        entry = extract_one(item)
        if not entry:
            continue
        head.append(entry)
        last_head_idx = idx
        if len(head) >= limit:
            break
    if len(head) < limit or last_head_idx >= len(raw) - 1:
        return head
    for idx in range(len(raw) - 1, last_head_idx, -1):
        item = raw[idx]
        if not isinstance(item, Mapping):
            continue
        tail = extract_one(item)
        if tail:
            return [*head[: limit - 1], tail]
    return head


def crossref_retraction_info(message: Mapping[str, Any]) -> tuple[bool, str]:
    """Return (True, notice_doi) when Crossref updated-by marks a work retracted."""
    updates = message.get("updated-by")
    if not isinstance(updates, list):
        return False, ""
    for item in updates:
        if not isinstance(item, Mapping):
            continue
        kind = _clean_registry_str(item.get("type"), max_chars=_MAX_REGISTRY_NAME_CHARS).casefold()
        label = _clean_registry_str(
            item.get("label"), max_chars=_MAX_REGISTRY_NAME_CHARS
        ).casefold()
        if kind == "retraction" or label == "retraction":
            notice_doi = _clean_registry_str(item.get("DOI"), max_chars=_MAX_REGISTRY_FIELD_CHARS)
            return True, notice_doi
    return False, ""


def _crossref_person_entry(item: Mapping[str, Any]) -> str:
    family = _clean_registry_str(item.get("family"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    given = _clean_registry_str(item.get("given"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    if family and given:
        combined = f"{family}, {given}"
        return combined[:_MAX_REGISTRY_NAME_CHARS].rstrip()
    if family:
        return family
    return _clean_registry_str(
        item.get("name"), max_chars=_MAX_REGISTRY_NAME_CHARS
    ) or _clean_registry_str(item.get("literal"), max_chars=_MAX_REGISTRY_NAME_CHARS)


def _crossref_people_list(raw: object) -> list[str]:
    """Extract verified Crossref contributor entries as 'Family, Given' (or literal/name)."""
    return _extract_capped_contributors(raw, _crossref_person_entry)


def _crossref_published_date(message: Mapping[str, Any]) -> str:
    """Extract verified ISO date (YYYY-MM-DD, YYYY-MM, or YYYY) from Crossref date-parts."""
    for key in ("issued", "published-print", "published-online", "published"):
        value = message.get(key)
        if not isinstance(value, Mapping):
            continue
        parts = value.get("date-parts")
        if not (isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]):
            continue
        row = parts[0]
        year = _year_int(row[0])
        if year is None or not (1000 <= year <= 2100):
            continue
        month = _year_int(row[1]) if len(row) >= 2 else None
        day = _year_int(row[2]) if len(row) >= 3 else None
        if month is not None and 1 <= month <= 12:
            if day is not None and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d}"
            return f"{year:04d}-{month:02d}"
        return f"{year:04d}"
    return ""


def _crossref_institution_name(raw: object) -> str:
    cleaned = _clean_registry_str(raw, max_chars=_MAX_REGISTRY_NAME_CHARS)
    if cleaned:
        return cleaned
    if isinstance(raw, Mapping):
        name = _clean_registry_str(raw.get("name"), max_chars=_MAX_REGISTRY_NAME_CHARS)
        if name:
            return name
    if isinstance(raw, list):
        for item in raw:
            found = _crossref_institution_name(item)
            if found:
                return found
    return ""


def _record_from_crossref_message(message: dict[str, Any]) -> LookupRecord:
    record: LookupRecord = {}
    doi = _clean_registry_str(message.get("DOI"), max_chars=_MAX_REGISTRY_FIELD_CHARS)
    if doi:
        record["doi"] = doi
    for key, field, limit in (
        ("title", "title", _MAX_REGISTRY_TITLE_CHARS),
        ("container-title", "container", _MAX_REGISTRY_FIELD_CHARS),
        ("short-container-title", "container_title_short", _MAX_REGISTRY_NAME_CHARS),
        ("subtitle", "subtitle", _MAX_REGISTRY_TITLE_CHARS),
        ("volume", "volume", _MAX_REGISTRY_NAME_CHARS),
        ("issue", "issue", _MAX_REGISTRY_NAME_CHARS),
        ("page", "pages", _MAX_REGISTRY_NAME_CHARS),
        ("publisher", "publisher", _MAX_REGISTRY_NAME_CHARS),
        ("publisher-location", "place", _MAX_REGISTRY_NAME_CHARS),
        ("edition-number", "edition", _MAX_REGISTRY_NAME_CHARS),
        ("edition", "edition", _MAX_REGISTRY_NAME_CHARS),
        ("ISBN", "isbn", _MAX_REGISTRY_NAME_CHARS),
        ("ISSN", "issn", _MAX_REGISTRY_NAME_CHARS),
        ("type", "source_type", _MAX_REGISTRY_NAME_CHARS),
    ):
        if field in record:
            continue
        value = message.get(key)
        raw_val = value[0] if isinstance(value, list) and value else value
        cleaned = _clean_registry_str(raw_val, max_chars=limit)
        if cleaned:
            record[field] = cleaned
    inst = _crossref_institution_name(message.get("institution"))
    if inst:
        record["institution"] = inst
    pub_date = _crossref_published_date(message)
    if pub_date:
        record["published_date"] = pub_date
    authors = _crossref_people_list(message.get("author"))
    if authors:
        record["authors"] = authors
    editors = _crossref_people_list(message.get("editor"))
    if editors:
        record["editors"] = editors
    translators = _crossref_people_list(message.get("translator"))
    if translators:
        record["translators"] = translators
    page = record.pop("pages", None)
    article = _clean_registry_str(message.get("article-number"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    if article:
        record["article_number"] = article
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
        cleaned = ET_AL_TAIL.sub("", author.strip()).strip()
        if not cleaned:
            return None
        parsed = structured_authors(cleaned)
        if parsed:
            first = parsed[0]
            for key in ("family", "organisation"):
                val = first.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        lead = surname(cleaned)
        return lead or None
    return None


def _year_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and cleaned.isascii() and cleaned.isdigit() and len(cleaned) <= 4:
            return int(cleaned)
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
    "DOI,type,title,subtitle,container-title,short-container-title,volume,issue,page,"
    "article-number,publisher,publisher-location,institution,ISBN,ISSN,issued,"
    "published-print,published-online,published,author,editor,translator,updated-by"
)
_CROSSREF_BOOK_REPORT_FILTER = (
    "type:book,type:book-chapter,type:report,type:proceedings-article,"
    "type:monograph,type:edited-book,type:posted-content"
)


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


def _openalex_author_entry(item: Mapping[str, Any]) -> str:
    author = item.get("author")
    name = ""
    if isinstance(author, Mapping):
        name = _clean_registry_str(author.get("display_name"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    elif isinstance(author, str):
        name = _clean_registry_str(author, max_chars=_MAX_REGISTRY_NAME_CHARS)
    if not name:
        name = _clean_registry_str(item.get("raw_author_name"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    return name


def _openalex_authors_list(work: Mapping[str, Any]) -> list[str]:
    return _extract_capped_contributors(work.get("authorships"), _openalex_author_entry)


def _record_from_openalex_work(work: dict[str, Any]) -> LookupRecord:
    record: LookupRecord = {}
    doi = canonical_doi(_clean_registry_str(work.get("doi"), max_chars=_MAX_REGISTRY_FIELD_CHARS))
    if doi:
        record["doi"] = doi
    title = _clean_registry_str(
        work.get("title"), max_chars=_MAX_REGISTRY_TITLE_CHARS
    ) or _clean_registry_str(work.get("display_name"), max_chars=_MAX_REGISTRY_TITLE_CHARS)
    if title:
        record["title"] = title
    authors = _openalex_authors_list(work)
    if authors:
        record["authors"] = authors
    raw_type = _clean_registry_str(
        work.get("type_crossref"), max_chars=_MAX_REGISTRY_NAME_CHARS
    ) or _clean_registry_str(work.get("type"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    if raw_type:
        record["source_type"] = raw_type
    pub_date = _clean_registry_str(work.get("publication_date"), max_chars=_MAX_REGISTRY_NAME_CHARS)
    if pub_date:
        record["published_date"] = pub_date
    pub_year = _year_int(work.get("publication_year"))
    if pub_year is not None and 1000 <= pub_year <= 2100:
        record["year"] = str(pub_year)
    biblio = work.get("biblio")
    if isinstance(biblio, dict):
        vol = _clean_registry_str(biblio.get("volume"), max_chars=_MAX_REGISTRY_NAME_CHARS)
        if vol:
            record["volume"] = vol
        iss = _clean_registry_str(biblio.get("issue"), max_chars=_MAX_REGISTRY_NAME_CHARS)
        if iss:
            record["issue"] = iss
        first_s = _clean_registry_str(biblio.get("first_page"), max_chars=_MAX_REGISTRY_NAME_CHARS)
        last_s = _clean_registry_str(biblio.get("last_page"), max_chars=_MAX_REGISTRY_NAME_CHARS)
        if first_s and last_s and first_s != last_s:
            page_val = f"{first_s}-{last_s}"
        else:
            page_val = first_s or last_s
        if page_val:
            if page_value_kind(page_val) == "article":
                record["article_number"] = page_val
            else:
                record["pages"] = page_val
    primary = work.get("primary_location") or {}
    if isinstance(primary, dict):
        source = primary.get("source") or {}
        if isinstance(source, dict):
            name = _clean_registry_str(
                source.get("display_name"), max_chars=_MAX_REGISTRY_FIELD_CHARS
            )
            if name:
                record["container"] = name
            short_name = _clean_registry_str(
                source.get("abbreviated_title"), max_chars=_MAX_REGISTRY_NAME_CHARS
            )
            if short_name:
                record["container_title_short"] = short_name
            issn_val = _clean_registry_str(source.get("issn_l"), max_chars=_MAX_REGISTRY_NAME_CHARS)
            if not issn_val:
                issn_list = source.get("issn")
                if isinstance(issn_list, list) and issn_list:
                    issn_val = _clean_registry_str(issn_list[0], max_chars=_MAX_REGISTRY_NAME_CHARS)
            if issn_val:
                record["issn"] = issn_val
            host_org = _clean_registry_str(
                source.get("host_organization_name"), max_chars=_MAX_REGISTRY_NAME_CHARS
            )
            if host_org:
                record["publisher"] = host_org
    oa_url = _clean_registry_str(openalex_oa_url(work), max_chars=_MAX_REGISTRY_TITLE_CHARS)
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
        if key not in RESOLVER_FILLABLE or key in target:
            continue
        if isinstance(value, str) and value.strip():
            target[key] = value.strip()
        elif isinstance(value, list):
            cleaned_list = [
                item.strip() for item in value if isinstance(item, str) and item.strip()
            ]
            if cleaned_list:
                target[key] = cleaned_list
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
    collapsed = re.sub(r"\s+", " ", folded)
    if title_text and (
        title_text.casefold() in folded
        or _normalize_title(title_text) in collapsed
        or _normalize_registry_title(title_text) in _normalize_registry_title(collapsed)
    ):
        matched_title = title_text
    else:
        for line in text.splitlines():
            cleaned = line.strip()
            if cleaned.casefold() in folded and len(cleaned) > 12 and " " in cleaned:
                if title_text and _title_matches(cleaned, title_text):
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
        elif isinstance(value, list):
            cleaned_list = [
                item.strip() for item in value if isinstance(item, str) and item.strip()
            ]
            if cleaned_list:
                updated[field] = cleaned_list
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


_OPENALEX_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.openalex.org"})
_SNOWBALL_MAX_SEEDS: Final[int] = 3
_SNOWBALL_MAX_REQUESTS: Final[int] = 7
_SNOWBALL_MAX_REFS_PER_SEED: Final[int] = 60
_SNOWBALL_MAX_BATCH_REFS: Final[int] = 25
_SNOWBALL_MAX_RESULTS: Final[int] = 20
_SNOWBALL_MAX_AUTHORS: Final[int] = 12
_SNOWBALL_MAX_ABSTRACT_WORDS: Final[int] = 500
_SNOWBALL_MAX_ABSTRACT_WORD_LEN: Final[int] = 120
_SNOWBALL_MAX_ABSTRACT_CHARS: Final[int] = 4_000
_SNOWBALL_MAX_SNIPPET_CHARS: Final[int] = 250
_SNOWBALL_MAX_TOPIC_CHARS: Final[int] = 120
MAX_ABSTRACT_CHARS: Final[int] = 20_000
_SNOWBALL_SEED_SELECT: Final[str] = (
    "id,doi,title,publication_year,cited_by_count,referenced_works,"
    "cited_by_api_url,authorships,primary_location,open_access,best_oa_location,is_retracted"
)
_SNOWBALL_WORK_SELECT: Final[str] = (
    "id,doi,title,publication_year,cited_by_count,authorships,"
    "primary_location,primary_topic,open_access,best_oa_location,is_retracted,abstract_inverted_index"
)
_OPENALEX_WORK_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://openalex\.org/)?(W\d{1,15})$",
    re.IGNORECASE,
)


def _openalex_work_id(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    match = _OPENALEX_WORK_ID_RE.fullmatch(raw.strip())
    if match is None:
        return None
    return match.group(1).upper()


def _scrub_snowball_text(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    if not isinstance(text, str) or not text:
        return ""
    return redaction.scrub(text, [item for item in extra_secrets if item])


def _is_pinned_openalex_url(url: str) -> bool:
    if not isinstance(url, str) or not url.strip() or len(url) > safe_url.MAX_URL_LENGTH:
        return False
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme.casefold() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    if host not in _OPENALEX_ALLOWED_HOSTS:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False
    path = parsed.path or ""
    if not path.startswith("/works"):
        return False
    if "\\" in path or ".." in path or "%2e" in path.casefold():
        return False
    return True


def _validated_openalex_cited_by_url(
    raw_url: object,
    *,
    per_page: int,
    api_key: str | None,
) -> str | None:
    """Validate and rebuild an OpenAlex ``cited_by_api_url`` pinned strictly to ``api.openalex.org``."""
    if not isinstance(raw_url, str) or not _is_pinned_openalex_url(raw_url):
        return None
    parsed = urllib.parse.urlsplit(raw_url.strip())
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    cites_filter = ""
    for key, value in query_pairs:
        if key == "filter" and value.strip():
            cites_filter = value.strip()
            break
    if not cites_filter:
        return None
    params: dict[str, Any] = {
        "filter": cites_filter,
        "sort": "cited_by_count:desc",
        "per-page": per_page,
        "select": _SNOWBALL_WORK_SELECT,
    }
    if api_key:
        params["api_key"] = api_key
    rebuilt = f"https://api.openalex.org{parsed.path}?" + urllib.parse.urlencode(params)
    if len(rebuilt) > safe_url.MAX_URL_LENGTH:
        return None
    return rebuilt


def _snowball_fetch_json(
    url: str,
    *,
    extra_secrets: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    """GET one OpenAlex snowball URL through ``safe_url`` with strict ``api.openalex.org`` host pinning."""
    if not _is_pinned_openalex_url(url):
        return None, "Refused non-OpenAlex URL."
    try:
        with safe_url.open_url(
            url,
            timeout=LOOKUP_TIMEOUT,
            max_bytes=MAX_LOOKUP_BYTES,
            headers={"User-Agent": USER_AGENT},
            allowed_hosts=_OPENALEX_ALLOWED_HOSTS,
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                return None, f"OpenAlex returned HTTP {status}."
            payload = json.loads(response.read().decode("utf-8"))
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        detail = _scrub_snowball_text(str(exc), extra_secrets=extra_secrets).strip()
        return None, (detail[:220] or "OpenAlex lookup failed.")
    if not isinstance(payload, dict):
        return None, "OpenAlex returned an unexpected payload."
    return payload, None


def _snowball_abstract_from_index(
    index: object,
    *,
    extra_secrets: Sequence[str] = (),
) -> str:
    if not isinstance(index, Mapping) or not index:
        return ""
    placed: list[tuple[int, str]] = []
    for word, positions in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(positions, list):
            continue
        clean_word = html.unescape(word.strip())[:_SNOWBALL_MAX_ABSTRACT_WORD_LEN].strip()
        if not clean_word:
            continue
        for pos in positions:
            if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
                continue
            placed.append((pos, clean_word))
            if len(placed) >= _SNOWBALL_MAX_ABSTRACT_WORDS:
                break
        if len(placed) >= _SNOWBALL_MAX_ABSTRACT_WORDS:
            break
    if not placed:
        return ""
    placed.sort(key=lambda item: item[0])
    rebuilt = re.sub(r"\s+", " ", " ".join(word for _pos, word in placed))[
        :_SNOWBALL_MAX_ABSTRACT_CHARS
    ].strip()
    return _scrub_snowball_text(rebuilt, extra_secrets=extra_secrets)


def _snowball_oa_pdf_url(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> str | None:
    candidates: list[object] = []
    best = work.get("best_oa_location")
    if isinstance(best, Mapping):
        candidates.append(best.get("pdf_url"))
    open_access = work.get("open_access")
    if isinstance(open_access, Mapping) and open_access.get("is_oa"):
        candidates.append(open_access.get("oa_url"))
    for raw in candidates:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > safe_url.MAX_URL_LENGTH:
            continue
        try:
            parsed = urllib.parse.urlsplit(cleaned)
        except ValueError:
            continue
        if parsed.scheme.casefold() not in {"http", "https"}:
            continue
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            continue
        if any(secret and secret in cleaned for secret in extra_secrets):
            continue
        if (
            redaction.scrub_preserving_paths(cleaned, [item for item in extra_secrets if item])
            != cleaned
        ):
            continue
        return cleaned
    return None


def _snowball_authors(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> list[str]:
    authorships = work.get("authorships")
    if not isinstance(authorships, list):
        return []
    names: list[str] = []
    for item in authorships:
        if not isinstance(item, Mapping):
            continue
        author = item.get("author")
        raw_name = author.get("display_name") if isinstance(author, Mapping) else author
        if not isinstance(raw_name, str):
            continue
        cleaned = _scrub_snowball_text(
            re.sub(r"\s+", " ", html.unescape(raw_name)).strip(),
            extra_secrets=extra_secrets,
        )
        if cleaned:
            names.append(cleaned)
        if len(names) >= _SNOWBALL_MAX_AUTHORS:
            break
    return names


def _snowball_journal(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> str | None:
    primary = work.get("primary_location")
    if not isinstance(primary, Mapping):
        return None
    source_info = primary.get("source")
    if not isinstance(source_info, Mapping):
        return None
    name = source_info.get("display_name")
    if not isinstance(name, str) or not name.strip():
        return None
    cleaned = _scrub_snowball_text(
        re.sub(r"\s+", " ", html.unescape(name)).strip(),
        extra_secrets=extra_secrets,
    )
    return cleaned or None


def _snowball_cited_by_count(work: Mapping[str, Any]) -> int:
    raw = work.get("cited_by_count")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return 0


def _snowball_primary_topic(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
) -> str:
    raw = work.get("primary_topic")
    topic_name: object = raw.get("display_name") if isinstance(raw, Mapping) else raw
    if not isinstance(topic_name, str) or not topic_name.strip():
        return ""
    scrubbed = _scrub_snowball_text(topic_name, extra_secrets=extra_secrets)
    return sanitize_evidence_text(scrubbed, max_chars=_SNOWBALL_MAX_TOPIC_CHARS)


def _snowball_work_record_with_abstract(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
    co_citation_count: int = 0,
) -> tuple[dict[str, Any], str] | None:
    if work.get("is_retracted") is True:
        return None
    raw_title = work.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        return None
    title = _scrub_snowball_text(
        re.sub(r"\s+", " ", html.unescape(raw_title)).strip(),
        extra_secrets=extra_secrets,
    )
    if not title:
        return None
    year = _year_int(work.get("publication_year"))
    doi = canonical_doi(work.get("doi")) or None
    cited_by_count = _snowball_cited_by_count(work)
    raw_abstract = _snowball_abstract_from_index(
        work.get("abstract_inverted_index"),
        extra_secrets=extra_secrets,
    )
    abstract_full = sanitize_evidence_text(raw_abstract, max_chars=_SNOWBALL_MAX_ABSTRACT_CHARS)
    abstract_snippet = sanitize_evidence_text(abstract_full, max_chars=_SNOWBALL_MAX_SNIPPET_CHARS)
    primary_topic = _snowball_primary_topic(work, extra_secrets=extra_secrets)
    safe_co_cites = (
        co_citation_count
        if isinstance(co_citation_count, int)
        and not isinstance(co_citation_count, bool)
        and co_citation_count >= 0
        else 0
    )
    record: dict[str, Any] = {
        "title": title,
        "authors": _snowball_authors(work, extra_secrets=extra_secrets),
        "year": year,
        "doi": doi,
        "journal": _snowball_journal(work, extra_secrets=extra_secrets),
        "cited_by_count": cited_by_count,
        "oa_pdf_url": _snowball_oa_pdf_url(work, extra_secrets=extra_secrets),
        "primary_topic": primary_topic,
        "abstract_snippet": abstract_snippet,
        "co_citation_count": safe_co_cites,
        "study_quality": assess_study_quality(
            title=title,
            text=abstract_full,
            year=year,
            cited_by_count=cited_by_count,
        ),
    }
    return record, abstract_full


def _snowball_work_record(
    work: Mapping[str, Any],
    *,
    extra_secrets: Sequence[str] = (),
    co_citation_count: int = 0,
) -> dict[str, Any] | None:
    built = _snowball_work_record_with_abstract(
        work,
        extra_secrets=extra_secrets,
        co_citation_count=co_citation_count,
    )
    return built[0] if built is not None else None


def _snowball_dedupe_key(work: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    doi = record.get("doi")
    if isinstance(doi, str) and doi:
        return f"doi:{doi.casefold()}"
    work_id = _openalex_work_id(work.get("id"))
    if work_id:
        return f"oa:{work_id}"
    return f"title:{_normalize_title(str(record.get('title') or ''))}"


def _clamp_snowball_limit(value: int, default: int = 8) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(0, min(value, _SNOWBALL_MAX_RESULTS))


def _select_cocited_batch_ids(
    per_seed_refs: Sequence[tuple[int, Sequence[str]]],
    *,
    seed_work_ids: set[str],
    max_batch: int = _SNOWBALL_MAX_BATCH_REFS,
) -> tuple[list[str], dict[str, int]]:
    """Select up to ``max_batch`` backward reference IDs fairly across seeds by co-citation."""
    filtered_per_seed: list[tuple[int, list[str]]] = []
    co_citation_counts: dict[str, int] = {}
    earliest_seed_rank: dict[str, int] = {}
    first_seed_index: dict[str, int] = {}
    first_ref_index: dict[str, int] = {}

    for seed_idx, refs in per_seed_refs:
        kept_refs = [rid for rid in refs if rid not in seed_work_ids]
        filtered_per_seed.append((seed_idx, kept_refs))
        for ref_idx, rid in enumerate(kept_refs):
            co_citation_counts[rid] = co_citation_counts.get(rid, 0) + 1
            if rid not in earliest_seed_rank or ref_idx < earliest_seed_rank[rid]:
                earliest_seed_rank[rid] = ref_idx
            if rid not in first_seed_index:
                first_seed_index[rid] = seed_idx
                first_ref_index[rid] = ref_idx

    if not co_citation_counts or max_batch <= 0:
        return [], co_citation_counts

    # Reserve 1 slot per seed (earliest reference not yet reserved) so no single seed hogs all slots.
    reserved: list[str] = []
    reserved_set: set[str] = set()
    for _seed_idx, kept_refs in filtered_per_seed:
        for rid in kept_refs:
            if rid not in reserved_set:
                reserved_set.add(rid)
                reserved.append(rid)
                break
        if len(reserved) >= max_batch:
            break

    remaining = [rid for rid in co_citation_counts if rid not in reserved_set]
    remaining.sort(
        key=lambda rid: (
            -co_citation_counts[rid],
            earliest_seed_rank[rid],
            first_seed_index[rid],
            first_ref_index[rid],
        )
    )
    selected = [*reserved, *remaining[: max(0, max_batch - len(reserved))]]
    selected.sort(
        key=lambda rid: (
            -co_citation_counts[rid],
            earliest_seed_rank[rid],
            first_seed_index[rid],
            first_ref_index[rid],
        )
    )
    return selected, co_citation_counts


def _rank_snowball_bucket(
    entries: list[tuple[dict[str, Any], str]],
    *,
    relevance_context: RelevanceContext | None,
    limit: int,
    is_prior: bool,
    decision_reranker: Callable[..., Any] | None = None,
    sentinel_out: dict[str, bool] | None = None,
    fallback_tracker: DecisionFallbackTracker | None = None,
    provenance_out: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if limit <= 0 or not entries:
        return []
    if relevance_context is None:
        records = [rec for rec, _full_abs in entries]
        if is_prior:
            records.sort(
                key=lambda item: (
                    -int(item["cited_by_count"]),
                    int(item["year"]) if isinstance(item["year"], int) else 9999,
                    str(item["title"]).casefold(),
                )
            )
        else:
            records.sort(
                key=lambda item: (
                    -int(item["cited_by_count"]),
                    -(int(item["year"]) if isinstance(item["year"], int) else 0),
                    str(item["title"]).casefold(),
                )
            )
        return records[:limit]

    scoring_inputs = [
        ({**rec, "abstract": full_abs} if full_abs else dict(rec)) for rec, full_abs in entries
    ]
    rerank_fn = decision_reranker if decision_reranker is not None else rerank_search_candidates
    rerank_kwargs: dict[str, Any] = {
        "skip_off_topic": False,
        "prefer_cocitation": True,
        "is_live": lambda: resolver_mode() == "live",
    }
    if sentinel_out is not None:
        if decision_reranker is None:
            rerank_kwargs["sentinel_out"] = sentinel_out
        else:
            sig = inspect.signature(rerank_fn)
            if "sentinel_out" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                rerank_kwargs["sentinel_out"] = sentinel_out
    bucket_provenance: dict[str, Any] = {}
    if fallback_tracker is not None:
        if decision_reranker is None:
            rerank_kwargs["fallback_tracker"] = fallback_tracker
        else:
            sig = inspect.signature(rerank_fn)
            if "fallback_tracker" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                rerank_kwargs["fallback_tracker"] = fallback_tracker
    if provenance_out is not None:
        if decision_reranker is None:
            rerank_kwargs["provenance_out"] = bucket_provenance
        else:
            sig = inspect.signature(rerank_fn)
            if "provenance_out" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                rerank_kwargs["provenance_out"] = bucket_provenance
    reranked = rerank_fn(
        scoring_inputs,
        relevance_context,
        **rerank_kwargs,
    )
    if provenance_out is not None and bucket_provenance:
        prov_items = provenance_out.setdefault("providers_used", [])
        for item in bucket_provenance.get("providers_used") or ():
            if item not in prov_items:
                prov_items.append(item)
        hop_items = provenance_out.setdefault("fallback_hops", [])
        for hop in bucket_provenance.get("fallback_hops") or ():
            if hop not in hop_items:
                hop_items.append(hop)
    if reranked is not None:
        out: list[dict[str, Any]] = []
        for cand, outcome in reranked[:limit]:
            cand.pop("abstract", None)
            cand["relevance_band"] = outcome.verdict.band
            cand["matched_terms"] = list(outcome.verdict.matched_terms[:10])
            if outcome.decision_applied:
                dec_meta: dict[str, Any] = {
                    "band": outcome.verdict.band,
                    "study_type": outcome.study_type,
                    "demoted": outcome.demoted,
                    "check_needed": outcome.check_needed,
                    "reason": outcome.verdict.reason,
                    "offers_counter_evidence": outcome.offers_counter_evidence,
                }
                if outcome.offers_counter_evidence:
                    dec_meta["advisory_badge"] = "Offers counter-evidence / limitations"
                cand["decision"] = dec_meta
            out.append(cand)
        return out

    ranked = rank_snowball_candidates(scoring_inputs, relevance_context)
    out = []
    for cand, verdict in ranked[:limit]:
        cand.pop("abstract", None)
        cand["relevance_band"] = verdict.band
        cand["matched_terms"] = list(verdict.matched_terms[:10])
        out.append(cand)
    return out


def openalex_snowball(
    seed_dois: Sequence[str],
    *,
    max_prior: int = 8,
    max_later: int = 8,
    seed_titles: Sequence[Mapping[str, Any]] | None = None,
    relevance_context: RelevanceContext | None = None,
    exclude_dois: Collection[str] = (),
    exclude_titles: Collection[str] = (),
    decision_reranker: Callable[..., Any] | None = None,
    provenance_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Free OpenAlex backward + forward citation snowballing from up to 3 seeds.

    Uses only OpenAlex's free public API via ``safe_url`` with strict
    ``api.openalex.org`` host pinning, excludes retracted works, seed papers, and
    caller-excluded saved papers, deduplicates across seeds, ranks co-cited
    classics fairly across all 3 seeds, and caps total outbound HTTP requests at 7.
    """
    prior_limit = _clamp_snowball_limit(max_prior, default=8)
    later_limit = _clamp_snowball_limit(max_later, default=8)

    cleaned_seeds: list[str] = []
    seen_seed_dois: set[str] = set()
    for raw_doi in seed_dois:
        cleaned = valid_doi(raw_doi)
        if not cleaned or cleaned in seen_seed_dois:
            continue
        seen_seed_dois.add(cleaned)
        cleaned_seeds.append(cleaned)
        if len(cleaned_seeds) >= _SNOWBALL_MAX_SEEDS:
            break

    cleaned_title_seeds: list[tuple[str, str, int | None]] = []
    seen_seed_title_keys: set[str] = set()
    remaining_seed_slots = _SNOWBALL_MAX_SEEDS - len(cleaned_seeds)
    if remaining_seed_slots > 0 and seed_titles:
        for item in seed_titles:
            if not isinstance(item, Mapping):
                continue
            raw_title = item.get("title")
            if not isinstance(raw_title, str) or not raw_title.strip():
                continue
            clean_title = re.sub(r"\s+", " ", raw_title).strip()[:_TWO_REGISTRY_MAX_TITLE_CHARS]
            norm_title = normalized_title_key(clean_title)
            if not norm_title or norm_title in seen_seed_title_keys:
                continue
            seen_seed_title_keys.add(norm_title)
            cleaned_title_seeds.append((clean_title, norm_title, _year_int(item.get("year"))))
            if len(cleaned_title_seeds) >= remaining_seed_slots:
                break

    mode = resolver_mode()
    if mode in {"fixture", "off"} or (not cleaned_seeds and not cleaned_title_seeds):
        return {
            "mode": mode,
            "seed_dois": cleaned_seeds,
            "seeds": [],
            "prior_classics": [],
            "later_responses": [],
            "requests_made": 0,
            "errors": [],
        }

    excluded_doi_set: set[str] = {key for raw in exclude_dois if (key := canonical_doi(raw))}
    excluded_title_set: set[str] = {
        key for raw in exclude_titles if (key := normalized_title_key(raw))
    }

    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = [value for value in (api_key, email) if value]

    requests_made = 0
    errors: list[str] = []
    resolved_seeds: list[dict[str, Any]] = []
    seed_work_ids: set[str] = set()
    seed_doi_keys: set[str] = set(cleaned_seeds)
    seed_title_keys: set[str] = set(seen_seed_title_keys)
    per_seed_refs: list[tuple[int, list[str]]] = []
    forward_targets: list[tuple[int, str]] = []

    def _ingest_seed_payload(
        payload: Mapping[str, Any],
        *,
        fallback_doi: str | None,
        fallback_title: str,
    ) -> None:
        work_id = _openalex_work_id(payload.get("id"))
        returned_doi = canonical_doi(payload.get("doi"))
        if work_id and work_id in seed_work_ids:
            return
        if returned_doi and fallback_doi is None and returned_doi in seed_doi_keys:
            return
        if work_id:
            seed_work_ids.add(work_id)
        if returned_doi:
            seed_doi_keys.add(returned_doi)

        raw_title = payload.get("title")
        seed_title = (
            _scrub_snowball_text(
                re.sub(r"\s+", " ", html.unescape(raw_title)).strip(),
                extra_secrets=extra_secrets,
            )
            if isinstance(raw_title, str) and raw_title.strip()
            else fallback_title
        )
        norm_seed_title = normalized_title_key(seed_title)
        if norm_seed_title:
            seed_title_keys.add(norm_seed_title)

        seed_cited = _snowball_cited_by_count(payload)
        seed_idx = len(resolved_seeds)
        resolved_seeds.append(
            {
                "openalex_id": work_id,
                "doi": returned_doi or fallback_doi,
                "title": seed_title,
                "year": _year_int(payload.get("publication_year")),
                "cited_by_count": seed_cited,
                "is_retracted": payload.get("is_retracted") is True,
            }
        )

        raw_refs = payload.get("referenced_works")
        seed_refs: list[str] = []
        seen_in_seed: set[str] = set()
        if isinstance(raw_refs, list):
            for raw_ref in raw_refs[:_SNOWBALL_MAX_REFS_PER_SEED]:
                ref_id = _openalex_work_id(raw_ref)
                if not ref_id or ref_id in seen_in_seed:
                    continue
                seen_in_seed.add(ref_id)
                seed_refs.append(ref_id)
        per_seed_refs.append((seed_idx, seed_refs))

        raw_cited_by_url = payload.get("cited_by_api_url")
        if isinstance(raw_cited_by_url, str) and raw_cited_by_url.strip():
            forward_targets.append((seed_cited, raw_cited_by_url.strip()))

    for seed_doi in cleaned_seeds:
        if requests_made >= _SNOWBALL_MAX_REQUESTS:
            break
        seed_params: dict[str, Any] = {"select": _SNOWBALL_SEED_SELECT}
        if api_key:
            seed_params["api_key"] = api_key
        seed_url = (
            "https://api.openalex.org/works/https://doi.org/"
            + urllib.parse.quote(seed_doi, safe="/")
            + "?"
            + urllib.parse.urlencode(seed_params)
        )
        requests_made += 1
        payload, err = _snowball_fetch_json(seed_url, extra_secrets=extra_secrets)
        if payload is None:
            if err:
                errors.append(f"Seed {seed_doi}: {err}")
            continue
        _ingest_seed_payload(payload, fallback_doi=seed_doi, fallback_title=seed_doi)

    for clean_title, norm_title, wanted_year in cleaned_title_seeds:
        if requests_made >= _SNOWBALL_MAX_REQUESTS:
            break
        title_params: dict[str, Any] = {
            "search": clean_title,
            "per-page": 3,
            "select": _SNOWBALL_SEED_SELECT,
        }
        if api_key:
            title_params["api_key"] = api_key
        title_url = "https://api.openalex.org/works?" + urllib.parse.urlencode(title_params)
        requests_made += 1
        payload, err = _snowball_fetch_json(title_url, extra_secrets=extra_secrets)
        if payload is None:
            if err:
                errors.append(f"Seed title lookup: {err}")
            continue
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            continue
        matched_work: Mapping[str, Any] | None = None
        for candidate_work in raw_results:
            if not isinstance(candidate_work, Mapping):
                continue
            cand_title = candidate_work.get("title")
            if not isinstance(cand_title, str) or not cand_title.strip():
                continue
            title_ok = normalized_title_key(cand_title) == norm_title or _registry_title_matches(
                clean_title, cand_title
            )
            if not title_ok:
                continue
            if (
                wanted_year is not None
                and _year_int(candidate_work.get("publication_year")) != wanted_year
            ):
                continue
            matched_work = candidate_work
            break
        if matched_work is not None:
            _ingest_seed_payload(matched_work, fallback_doi=None, fallback_title=clean_title)

    def _is_seed_or_excluded(
        work: Mapping[str, Any], record: Mapping[str, Any] | None = None
    ) -> bool:
        wid = _openalex_work_id(work.get("id"))
        if wid and wid in seed_work_ids:
            return True
        wdoi = canonical_doi(work.get("doi"))
        if wdoi and (wdoi in seed_doi_keys or wdoi in excluded_doi_set):
            return True
        if record is not None:
            rdoi = canonical_doi(record.get("doi"))
            if rdoi and (rdoi in seed_doi_keys or rdoi in excluded_doi_set):
                return True
            rtitle = normalized_title_key(record.get("title"))
            if rtitle and (rtitle in seed_title_keys or rtitle in excluded_title_set):
                return True
        return False

    prior_entries: list[tuple[dict[str, Any], str]] = []
    seen_candidate_keys: set[str] = set()

    batch_ref_ids, co_citation_counts = _select_cocited_batch_ids(
        per_seed_refs,
        seed_work_ids=seed_work_ids,
        max_batch=_SNOWBALL_MAX_BATCH_REFS,
    )
    if prior_limit > 0 and batch_ref_ids and requests_made < _SNOWBALL_MAX_REQUESTS:
        batch_per_page = len(batch_ref_ids)
        batch_params: dict[str, Any] = {
            "filter": "openalex:" + "|".join(batch_ref_ids),
            "sort": "cited_by_count:desc",
            "per-page": batch_per_page,
            "select": _SNOWBALL_WORK_SELECT,
        }
        if api_key:
            batch_params["api_key"] = api_key
        batch_url = "https://api.openalex.org/works?" + urllib.parse.urlencode(batch_params)
        requests_made += 1
        batch_payload, batch_err = _snowball_fetch_json(batch_url, extra_secrets=extra_secrets)
        if batch_payload is None:
            if batch_err:
                errors.append(f"Earlier classics batch: {batch_err}")
        else:
            raw_results = batch_payload.get("results")
            if isinstance(raw_results, list):
                for work in raw_results:
                    if not isinstance(work, Mapping) or _is_seed_or_excluded(work):
                        continue
                    wid = _openalex_work_id(work.get("id"))
                    co_cites = max(1, co_citation_counts.get(wid, 1) if wid else 1)
                    built = _snowball_work_record_with_abstract(
                        work,
                        extra_secrets=extra_secrets,
                        co_citation_count=co_cites,
                    )
                    if built is None:
                        continue
                    record, full_abs = built
                    if _is_seed_or_excluded(work, record):
                        continue
                    dedupe_key = _snowball_dedupe_key(work, record)
                    if dedupe_key in seen_candidate_keys:
                        continue
                    seen_candidate_keys.add(dedupe_key)
                    prior_entries.append((record, full_abs))

    sentinel_out: dict[str, bool] = {}
    fallback_tracker = DecisionFallbackTracker()
    prior_classics = _rank_snowball_bucket(
        prior_entries,
        relevance_context=relevance_context,
        limit=prior_limit,
        is_prior=True,
        decision_reranker=decision_reranker,
        sentinel_out=sentinel_out,
        fallback_tracker=fallback_tracker,
        provenance_out=provenance_out,
    )

    later_entries: list[tuple[dict[str, Any], str]] = []
    if later_limit > 0 and forward_targets and requests_made < _SNOWBALL_MAX_REQUESTS:
        forward_targets.sort(key=lambda item: -item[0])
        forward_per_page = min(max(later_limit * 2, 10), _SNOWBALL_MAX_BATCH_REFS)
        for _seed_cited, raw_cited_url in forward_targets:
            if requests_made >= _SNOWBALL_MAX_REQUESTS:
                break
            validated_url = _validated_openalex_cited_by_url(
                raw_cited_url,
                per_page=forward_per_page,
                api_key=api_key,
            )
            if validated_url is None:
                errors.append("Skipped cited_by_api_url outside api.openalex.org.")
                continue
            requests_made += 1
            fwd_payload, fwd_err = _snowball_fetch_json(validated_url, extra_secrets=extra_secrets)
            if fwd_payload is None:
                if fwd_err:
                    errors.append(f"Newer responses lookup: {fwd_err}")
                continue
            raw_results = fwd_payload.get("results")
            if isinstance(raw_results, list):
                for work in raw_results:
                    if not isinstance(work, Mapping) or _is_seed_or_excluded(work):
                        continue
                    built = _snowball_work_record_with_abstract(
                        work,
                        extra_secrets=extra_secrets,
                        co_citation_count=0,
                    )
                    if built is None:
                        continue
                    record, full_abs = built
                    if _is_seed_or_excluded(work, record):
                        continue
                    dedupe_key = _snowball_dedupe_key(work, record)
                    if dedupe_key in seen_candidate_keys:
                        continue
                    seen_candidate_keys.add(dedupe_key)
                    later_entries.append((record, full_abs))

    later_responses = _rank_snowball_bucket(
        later_entries,
        relevance_context=relevance_context,
        limit=later_limit,
        is_prior=False,
        decision_reranker=decision_reranker,
        sentinel_out=sentinel_out,
        fallback_tracker=fallback_tracker,
        provenance_out=provenance_out,
    )

    out_payload: dict[str, Any] = {
        "mode": mode,
        "seed_dois": cleaned_seeds,
        "seeds": resolved_seeds,
        "prior_classics": prior_classics,
        "later_responses": later_responses,
        "requests_made": requests_made,
        "errors": errors,
    }
    if sentinel_out.get("prompt_injection_detected") is True:
        out_payload["untrusted_source_warning"] = True
    fallback_hint = fallback_tracker.build_hint()
    if fallback_hint is not None:
        out_payload["decision_fallback"] = fallback_hint
    return out_payload


_CROSSREF_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.crossref.org"})
_SEMANTIC_SCHOLAR_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.semanticscholar.org"})
_TWO_REGISTRY_DEFAULT_TIMEOUT: Final[float] = 5.0
_TWO_REGISTRY_MAX_TIMEOUT: Final[float] = 30.0
_TWO_REGISTRY_MAX_DOI_CHARS: Final[int] = 256
_TWO_REGISTRY_MAX_TITLE_CHARS: Final[int] = 300
_TWO_REGISTRY_HTML_TAG_RE: Final[re.Pattern[str]] = re.compile(r"<[^>]{1,40}>")


def _clamp_registry_timeout(timeout_seconds: float) -> float:
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
        return _TWO_REGISTRY_DEFAULT_TIMEOUT
    val = float(timeout_seconds)
    if not math.isfinite(val) or val <= 0.0:
        return _TWO_REGISTRY_DEFAULT_TIMEOUT
    return max(0.1, min(val, _TWO_REGISTRY_MAX_TIMEOUT))


def _is_pinned_registry_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
) -> bool:
    if not isinstance(url, str) or not url.strip() or len(url) > safe_url.MAX_URL_LENGTH:
        return False
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme.casefold() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    if host not in allowed_hosts:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False
    path = parsed.path or ""
    if not path.startswith(path_prefix):
        return False
    if "\\" in path or ".." in path or "%2e" in path.casefold():
        return False
    return True


def _registry_fetch_json(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
    timeout_seconds: float,
    registry_name: str,
    extra_secrets: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    if not _is_pinned_registry_url(url, allowed_hosts=allowed_hosts, path_prefix=path_prefix):
        return None, f"{registry_name}: refused unpinned URL."
    try:
        with safe_url.open_url(
            url,
            timeout=timeout_seconds,
            max_bytes=MAX_LOOKUP_BYTES,
            headers={"User-Agent": USER_AGENT},
            max_attempts=1,
            allowed_hosts=allowed_hosts,
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status == 404:
                return None, None
            if status < 200 or status >= 300:
                return None, f"{registry_name}: HTTP {status}."
            payload = json.loads(response.read().decode("utf-8"))
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        detail = _scrub_snowball_text(str(exc), extra_secrets=extra_secrets).strip()
        return None, f"{registry_name}: {detail[:220] or 'lookup failed.'}"
    if not isinstance(payload, dict):
        return None, f"{registry_name}: unexpected payload."
    return payload, None


def _normalize_registry_title(title: str) -> str:
    unescaped = html.unescape(title)
    no_tags = _TWO_REGISTRY_HTML_TAG_RE.sub("", unescaped)
    return re.sub(r"\s+", " ", no_tags).strip().rstrip(".").casefold()


def _registry_title_matches(wanted: str, candidate: object) -> bool:
    if not isinstance(candidate, str) or not candidate.strip():
        return False
    if _title_matches(wanted, candidate):
        return True
    norm_wanted = _normalize_registry_title(wanted)
    return bool(norm_wanted) and norm_wanted == _normalize_registry_title(candidate)


def _check_crossref_registry(
    *,
    cleaned_doi: str,
    cleaned_title: str,
    wanted_year: int | None,
    timeout_seconds: float,
    email: str | None,
    extra_secrets: Sequence[str],
) -> tuple[bool, bool, str | None]:
    if cleaned_doi:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(cleaned_doi, safe='')}"
        if email:
            url += "?" + urllib.parse.urlencode({"mailto": email})
        payload, err = _registry_fetch_json(
            url,
            allowed_hosts=_CROSSREF_ALLOWED_HOSTS,
            path_prefix="/works/",
            timeout_seconds=timeout_seconds,
            registry_name="Crossref",
            extra_secrets=extra_secrets,
        )
        if payload is None:
            return False, False, err
        message = payload.get("message")
        if not isinstance(message, Mapping):
            return False, False, None
        returned_doi = canonical_doi(message.get("DOI"))
        if returned_doi and returned_doi != cleaned_doi:
            return False, False, None
        titles = message.get("title")
        has_title = isinstance(titles, list) and any(
            isinstance(t, str) and t.strip() for t in titles
        )
        if not returned_doi and not has_title:
            return False, False, None
        retracted, _notice = crossref_retraction_info(message)
        return True, retracted, None

    params: dict[str, Any] = {
        "query.title": cleaned_title,
        "rows": 5,
        "select": "DOI,title,issued,updated-by",
    }
    if email:
        params["mailto"] = email
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    payload, err = _registry_fetch_json(
        url,
        allowed_hosts=_CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works",
        timeout_seconds=timeout_seconds,
        registry_name="Crossref",
        extra_secrets=extra_secrets,
    )
    if payload is None:
        return False, False, err
    message = payload.get("message")
    items = message.get("items") if isinstance(message, Mapping) else None
    if not isinstance(items, list):
        return False, False, None
    for item in items:
        if not isinstance(item, Mapping):
            continue
        titles = item.get("title")
        item_title = titles[0] if isinstance(titles, list) and titles else ""
        if not _registry_title_matches(cleaned_title, item_title):
            continue
        if wanted_year is not None and _crossref_year(dict(item)) != wanted_year:
            continue
        retracted, _notice = crossref_retraction_info(item)
        return True, retracted, None
    return False, False, None


def _check_openalex_registry(
    *,
    cleaned_doi: str,
    cleaned_title: str,
    wanted_year: int | None,
    timeout_seconds: float,
    api_key: str | None,
    extra_secrets: Sequence[str],
) -> tuple[bool, bool, str | None]:
    if cleaned_doi:
        params: dict[str, Any] = {"select": "id,doi,title,publication_year,is_retracted"}
        if api_key:
            params["api_key"] = api_key
        url = (
            "https://api.openalex.org/works/https://doi.org/"
            + urllib.parse.quote(cleaned_doi, safe="/")
            + "?"
            + urllib.parse.urlencode(params)
        )
        payload, err = _registry_fetch_json(
            url,
            allowed_hosts=_OPENALEX_ALLOWED_HOSTS,
            path_prefix="/works/",
            timeout_seconds=timeout_seconds,
            registry_name="OpenAlex",
            extra_secrets=extra_secrets,
        )
        if payload is None:
            return False, False, err
        returned_doi = canonical_doi(payload.get("doi"))
        if returned_doi and returned_doi != cleaned_doi:
            return False, False, None
        has_id_or_title = bool(
            _openalex_work_id(payload.get("id"))
            or (isinstance(payload.get("title"), str) and payload["title"].strip())
        )
        if not returned_doi and not has_id_or_title:
            return False, False, None
        return True, payload.get("is_retracted") is True, None

    params = {
        "search": cleaned_title,
        "per-page": 5,
        "select": "id,doi,title,publication_year,is_retracted",
    }
    if api_key:
        params["api_key"] = api_key
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    payload, err = _registry_fetch_json(
        url,
        allowed_hosts=_OPENALEX_ALLOWED_HOSTS,
        path_prefix="/works",
        timeout_seconds=timeout_seconds,
        registry_name="OpenAlex",
        extra_secrets=extra_secrets,
    )
    if payload is None:
        return False, False, err
    results = payload.get("results")
    if not isinstance(results, list):
        return False, False, None
    for work in results:
        if not isinstance(work, Mapping):
            continue
        if not _registry_title_matches(cleaned_title, work.get("title")):
            continue
        if wanted_year is not None and _year_int(work.get("publication_year")) != wanted_year:
            continue
        return True, work.get("is_retracted") is True, None
    return False, False, None


def _check_semantic_scholar_registry(
    *,
    cleaned_doi: str,
    cleaned_title: str,
    wanted_year: int | None,
    timeout_seconds: float,
    extra_secrets: Sequence[str],
) -> tuple[bool, bool, str | None]:
    if cleaned_doi:
        url = (
            "https://api.semanticscholar.org/graph/v1/paper/DOI:"
            + urllib.parse.quote(cleaned_doi, safe="/")
            + "?"
            + urllib.parse.urlencode({"fields": "paperId,title,year,externalIds"})
        )
        payload, err = _registry_fetch_json(
            url,
            allowed_hosts=_SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
            path_prefix="/graph/v1/paper/",
            timeout_seconds=timeout_seconds,
            registry_name="Semantic Scholar",
            extra_secrets=extra_secrets,
        )
        if payload is None:
            return False, False, err
        ext_ids = payload.get("externalIds")
        returned_doi = canonical_doi(ext_ids.get("DOI")) if isinstance(ext_ids, Mapping) else ""
        if returned_doi and returned_doi != cleaned_doi:
            return False, False, None
        has_identity = bool(
            (isinstance(payload.get("paperId"), str) and payload["paperId"].strip())
            or (isinstance(payload.get("title"), str) and payload["title"].strip())
        )
        if not returned_doi and not has_identity:
            return False, False, None
        retracted = payload.get("isRetracted") is True or payload.get("is_retracted") is True
        return True, retracted, None

    params = {
        "query": cleaned_title,
        "limit": 5,
        "fields": "paperId,title,year,externalIds",
    }
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    payload, err = _registry_fetch_json(
        url,
        allowed_hosts=_SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
        path_prefix="/graph/v1/paper/search",
        timeout_seconds=timeout_seconds,
        registry_name="Semantic Scholar",
        extra_secrets=extra_secrets,
    )
    if payload is None:
        return False, False, err
    rows = payload.get("data")
    if not isinstance(rows, list):
        return False, False, None
    for paper in rows:
        if not isinstance(paper, Mapping):
            continue
        if not _registry_title_matches(cleaned_title, paper.get("title")):
            continue
        if wanted_year is not None and _year_int(paper.get("year")) != wanted_year:
            continue
        retracted = paper.get("isRetracted") is True or paper.get("is_retracted") is True
        return True, retracted, None
    return False, False, None


def check_two_registry_existence(
    *,
    doi: str | None = None,
    title: str | None = None,
    year: str | int | None = None,
    timeout_seconds: float = _TWO_REGISTRY_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Check free public registries (Crossref, OpenAlex, Semantic Scholar) for existence.

    Uses ``safe_url.open_url`` with explicit single-host pinning and ``max_attempts=1``,
    validates DOIs via ``valid_doi()`` (never letting malformed DOIs enter a URL path),
    respects ``fixture``/``off`` resolver modes with zero network calls, and stops early
    once two registries confirm existence (at most 3 HTTP requests per source).
    """
    if resolver_mode() in {"fixture", "off"}:
        return {
            "checked_registries": [],
            "confirmed_registries": [],
            "two_of_three_confirmed": False,
            "retracted_by_registry": False,
            "retracted_registries": [],
            "offline_skipped": True,
            "requests_made": 0,
            "errors": [],
            "badge": "Registry check skipped offline",
        }

    raw_doi = doi.strip() if isinstance(doi, str) else ""
    cleaned_doi = valid_doi(raw_doi) if raw_doi else ""
    if len(cleaned_doi) > _TWO_REGISTRY_MAX_DOI_CHARS:
        cleaned_doi = ""

    raw_title = title.strip() if isinstance(title, str) else ""
    cleaned_title = re.sub(r"\s+", " ", raw_title)[:_TWO_REGISTRY_MAX_TITLE_CHARS].strip()
    wanted_year = _year_int(year)
    effective_timeout = _clamp_registry_timeout(timeout_seconds)

    if not cleaned_doi and not cleaned_title:
        return {
            "checked_registries": [],
            "confirmed_registries": [],
            "two_of_three_confirmed": False,
            "retracted_by_registry": False,
            "retracted_registries": [],
            "offline_skipped": False,
            "requests_made": 0,
            "errors": [],
            "badge": "Not confirmed in public registries — verify this source manually",
        }

    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = tuple(value for value in (api_key, email) if value)

    checked: list[str] = ["Crossref", "OpenAlex"]
    confirmed: list[str] = []
    retracted_in: list[str] = []
    errors: list[str] = []
    requests_made = 2

    # Run the two primary registries concurrently (2 confirmations are always required),
    # then assemble results in deterministic Crossref -> OpenAlex order.
    with ThreadPoolExecutor(max_workers=2) as pool:
        crossref_future = pool.submit(
            _check_crossref_registry,
            cleaned_doi=cleaned_doi,
            cleaned_title=cleaned_title,
            wanted_year=wanted_year,
            timeout_seconds=effective_timeout,
            email=email,
            extra_secrets=extra_secrets,
        )
        openalex_future = pool.submit(
            _check_openalex_registry,
            cleaned_doi=cleaned_doi,
            cleaned_title=cleaned_title,
            wanted_year=wanted_year,
            timeout_seconds=effective_timeout,
            api_key=api_key,
            extra_secrets=extra_secrets,
        )
        primary_results = (
            ("Crossref", crossref_future.result()),
            ("OpenAlex", openalex_future.result()),
        )

    for registry_name, (found, is_retracted, err) in primary_results:
        if err:
            errors.append(err)
        if found:
            confirmed.append(registry_name)
        if is_retracted:
            retracted_in.append(registry_name)

    if len(confirmed) < 2:
        checked.append("Semantic Scholar")
        requests_made += 1
        s2_found, s2_retracted, s2_err = _check_semantic_scholar_registry(
            cleaned_doi=cleaned_doi,
            cleaned_title=cleaned_title,
            wanted_year=wanted_year,
            timeout_seconds=effective_timeout,
            extra_secrets=extra_secrets,
        )
        if s2_err:
            errors.append(s2_err)
        if s2_found:
            confirmed.append("Semantic Scholar")
        if s2_retracted:
            retracted_in.append("Semantic Scholar")

    confirmed_sorted = sorted(confirmed)
    retracted_sorted = sorted(set(retracted_in))
    retracted_by_registry = bool(retracted_sorted)
    two_of_three_confirmed = len(confirmed_sorted) >= 2

    if retracted_by_registry:
        if retracted_sorted == ["OpenAlex"] and "Crossref" in confirmed_sorted:
            badge = (
                "Flagged as retracted in OpenAlex (Crossref confirmed the work with no retraction "
                "notice) — do not cite; Essay Writer blocks this source automatically and cannot "
                "override the block (OpenAlex occasionally flags corrections or expressions of "
                "concern as retractions)"
            )
        elif retracted_sorted == ["OpenAlex"]:
            badge = (
                "Flagged as retracted in OpenAlex — do not cite; Essay Writer blocks this source "
                "automatically and cannot override the block"
            )
        else:
            badge = f"Flagged as retracted in {' + '.join(retracted_sorted)} — do not cite"
    elif two_of_three_confirmed:
        badge = f"Confirmed in {' + '.join(confirmed_sorted)}"
    elif len(confirmed_sorted) == 1:
        badge = f"Only found in {confirmed_sorted[0]} — double-check this source"
    else:
        badge = "Not confirmed in public registries — verify this source manually"

    return {
        "checked_registries": checked,
        "confirmed_registries": confirmed_sorted,
        "two_of_three_confirmed": two_of_three_confirmed,
        "retracted_by_registry": retracted_by_registry,
        "retracted_registries": retracted_sorted,
        "offline_skipped": False,
        "requests_made": requests_made,
        "errors": errors,
        "badge": badge,
    }


_BACKFILL_TIMEOUT_SECONDS: Final[float] = 5.0
_BACKFILL_DEFAULT_DEADLINE_SECONDS: Final[float] = 10.0
_BACKFILL_MAX_WORKERS: Final[int] = 4


def _clean_backfilled_abstract(raw: object, *, extra_secrets: Sequence[str] = ()) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    sanitized = sanitize_evidence_text(raw, max_chars=MAX_ABSTRACT_CHARS + 256)
    if not sanitized:
        return ""
    scrubbed = _scrub_snowball_text(sanitized, extra_secrets=extra_secrets)
    return sanitize_evidence_text(scrubbed, max_chars=MAX_ABSTRACT_CHARS)


def _is_rate_limit_signal(err: object, exc: BaseException | None = None) -> bool:
    if isinstance(exc, urllib.error.HTTPError) and int(exc.code or 0) == 429:
        return True
    if exc is not None:
        msg = str(exc)
        if "429" in msg or safe_url.RATE_COPY in msg:
            return True
    if isinstance(err, int) and not isinstance(err, bool) and err == 429:
        return True
    if isinstance(err, str) and ("429" in err or safe_url.RATE_COPY in err):
        return True
    return False


def _backfill_fetch_one(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
    registry_name: str,
    extra_secrets: Sequence[str],
    fetch_json: Callable[[str, frozenset[str]], Any] | None,
    timeout_seconds: float = _BACKFILL_TIMEOUT_SECONDS,
) -> tuple[Mapping[str, Any] | None, bool]:
    if not _is_pinned_registry_url(url, allowed_hosts=allowed_hosts, path_prefix=path_prefix):
        return None, False
    if fetch_json is None:
        payload, err = _registry_fetch_json(
            url,
            allowed_hosts=allowed_hosts,
            path_prefix=path_prefix,
            timeout_seconds=timeout_seconds,
            registry_name=registry_name,
            extra_secrets=extra_secrets,
        )
        return payload, _is_rate_limit_signal(err)
    try:
        raw = fetch_json(url, allowed_hosts)
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
        return None, _is_rate_limit_signal(None, exc)
    if isinstance(raw, tuple) and len(raw) == 2:
        raw_payload, raw_err = raw
        rate_limited = _is_rate_limit_signal(raw_err)
        if isinstance(raw_payload, Mapping):
            return raw_payload, rate_limited
        return None, rate_limited
    if isinstance(raw, Mapping):
        return raw, False
    return None, False


def _extract_crossref_backfill_abstract(
    payload: Mapping[str, Any] | None,
    *,
    extra_secrets: Sequence[str],
) -> str:
    if not isinstance(payload, Mapping):
        return ""
    message = payload.get("message")
    if not isinstance(message, Mapping):
        return ""
    return _clean_backfilled_abstract(message.get("abstract"), extra_secrets=extra_secrets)


def _extract_s2_backfill_abstract(
    payload: Mapping[str, Any] | None,
    *,
    extra_secrets: Sequence[str],
) -> tuple[str, str | None]:
    if not isinstance(payload, Mapping):
        return "", None
    found_abs = _clean_backfilled_abstract(payload.get("abstract"), extra_secrets=extra_secrets)
    if found_abs:
        return found_abs, None
    tldr = payload.get("tldr")
    if isinstance(tldr, Mapping):
        tldr_text = _clean_backfilled_abstract(tldr.get("text"), extra_secrets=extra_secrets)
        if tldr_text:
            return tldr_text, "semantic_scholar_tldr"
    return "", None


def backfill_missing_abstracts(
    hits: Sequence[dict[str, Any]],
    *,
    max_lookups: int = 5,
    fetch_json: Callable[[str, frozenset[str]], Any] | None = None,
    deadline_seconds: float = _BACKFILL_DEFAULT_DEADLINE_SECONDS,
) -> int:
    """Bounded in-place abstract backfill for hits with missing abstracts and valid DOIs.

    Skips immediately unless ``resolver_mode() == "live"``. Prioritizes higher-cited
    hits, caps total HTTP lookups at ``max_lookups`` (default 5) and wall-clock time
    at ``deadline_seconds`` (default 10s), tries Crossref first then Semantic Scholar
    (``abstract`` or ``tldr.text``) via priority-preserving concurrent waves, and stops
    Semantic Scholar immediately for the remainder of the batch on HTTP 429.
    """
    if resolver_mode() != "live":
        return 0
    if isinstance(max_lookups, bool) or not isinstance(max_lookups, int) or max_lookups <= 0:
        return 0
    if not hits:
        return 0
    if (
        isinstance(deadline_seconds, bool)
        or not isinstance(deadline_seconds, (int, float))
        or not math.isfinite(float(deadline_seconds))
    ):
        effective_deadline = _BACKFILL_DEFAULT_DEADLINE_SECONDS
    else:
        effective_deadline = float(deadline_seconds)
    if effective_deadline <= 0.0:
        return 0

    candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for idx, hit in enumerate(hits):
        if not isinstance(hit, dict):
            continue
        if str(hit.get("abstract") or "").strip():
            continue
        cleaned_doi = valid_doi(hit.get("doi"))
        if not cleaned_doi or len(cleaned_doi) > _TWO_REGISTRY_MAX_DOI_CHARS:
            continue
        candidates.append((_snowball_cited_by_count(hit), idx, cleaned_doi, hit))
    if not candidates:
        return 0

    candidates.sort(key=lambda item: (-item[0], item[1]))
    unique_dois: list[str] = list(dict.fromkeys(doi for _cited, _idx, doi, _hit in candidates))

    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = tuple(value for value in (api_key, email) if value)

    def _crossref_url(doi: str) -> str:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"
        if email:
            url += "?" + urllib.parse.urlencode({"mailto": email})
        return url

    def _s2_url(doi: str) -> str:
        return (
            "https://api.semanticscholar.org/graph/v1/paper/DOI:"
            + urllib.parse.quote(doi, safe="/")
            + "?"
            + urllib.parse.urlencode({"fields": "abstract,tldr"})
        )

    lookups_used = 0
    s2_rate_limited = False
    next_doi_idx = 0
    pending_s2: deque[str] = deque()
    resolved_by_doi: dict[str, tuple[str, str | None]] = {}
    deadline = time.monotonic() + effective_deadline
    pool: ThreadPoolExecutor | None = None

    try:
        while lookups_used < max_lookups:
            remaining_time = deadline - time.monotonic()
            if remaining_time <= 0.0:
                break

            remaining = max_lookups - lookups_used
            has_s2_work = not s2_rate_limited and bool(pending_s2)
            unstarted_dois = len(unique_dois) - next_doi_idx
            if not has_s2_work and unstarted_dois <= 0:
                break

            s2_doi: str | None = None
            if has_s2_work:
                # Reserve 1 lookup for every already-missed higher-priority DOI before
                # scheduling lower-priority Crossref lookups, and run at most 1 S2 call
                # per wave so HTTP 429 immediately halts all subsequent S2 calls.
                spare = remaining - len(pending_s2)
                s2_doi = pending_s2.popleft()
                cr_budget = (spare + 1) // 2 if spare > 0 else 0
                batch_cr = min(cr_budget, _BACKFILL_MAX_WORKERS - 1, unstarted_dois)
            elif s2_rate_limited:
                batch_cr = min(remaining, _BACKFILL_MAX_WORKERS, unstarted_dois)
            else:
                batch_cr = min((remaining + 1) // 2, _BACKFILL_MAX_WORKERS, unstarted_dois)

            cr_batch = unique_dois[next_doi_idx : next_doi_idx + batch_cr]
            next_doi_idx += len(cr_batch)
            wave_size = (1 if s2_doi is not None else 0) + len(cr_batch)
            if wave_size <= 0:
                break

            lookups_used += wave_size
            req_timeout = min(_BACKFILL_TIMEOUT_SECONDS, max(0.05, remaining_time))

            s2_result: tuple[Mapping[str, Any] | None, bool] | None = None
            cr_results: list[tuple[str, tuple[Mapping[str, Any] | None, bool]]] = []

            if wave_size == 1:
                if s2_doi is not None:
                    s2_result = _backfill_fetch_one(
                        _s2_url(s2_doi),
                        allowed_hosts=_SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
                        path_prefix="/graph/v1/paper/",
                        registry_name="Semantic Scholar",
                        extra_secrets=extra_secrets,
                        fetch_json=fetch_json,
                        timeout_seconds=req_timeout,
                    )
                else:
                    only_doi = cr_batch[0]
                    cr_results.append(
                        (
                            only_doi,
                            _backfill_fetch_one(
                                _crossref_url(only_doi),
                                allowed_hosts=_CROSSREF_ALLOWED_HOSTS,
                                path_prefix="/works/",
                                registry_name="Crossref",
                                extra_secrets=extra_secrets,
                                fetch_json=fetch_json,
                                timeout_seconds=req_timeout,
                            ),
                        )
                    )
            else:
                if pool is None:
                    pool = ThreadPoolExecutor(max_workers=min(_BACKFILL_MAX_WORKERS, max_lookups))
                s2_future: Future[tuple[Mapping[str, Any] | None, bool]] | None = None
                if s2_doi is not None:
                    s2_future = pool.submit(
                        _backfill_fetch_one,
                        _s2_url(s2_doi),
                        allowed_hosts=_SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
                        path_prefix="/graph/v1/paper/",
                        registry_name="Semantic Scholar",
                        extra_secrets=extra_secrets,
                        fetch_json=fetch_json,
                        timeout_seconds=req_timeout,
                    )
                cr_futures: list[tuple[str, Future[tuple[Mapping[str, Any] | None, bool]]]] = [
                    (
                        doi,
                        pool.submit(
                            _backfill_fetch_one,
                            _crossref_url(doi),
                            allowed_hosts=_CROSSREF_ALLOWED_HOSTS,
                            path_prefix="/works/",
                            registry_name="Crossref",
                            extra_secrets=extra_secrets,
                            fetch_json=fetch_json,
                            timeout_seconds=req_timeout,
                        ),
                    )
                    for doi in cr_batch
                ]
                if s2_future is not None:
                    s2_result = s2_future.result()
                for doi, fut in cr_futures:
                    cr_results.append((doi, fut.result()))

            if s2_doi is not None and s2_result is not None:
                s2_payload, s2_rl = s2_result
                if s2_rl:
                    s2_rate_limited = True
                    pending_s2.clear()
                    resolved_by_doi[s2_doi] = ("", None)
                else:
                    resolved_by_doi[s2_doi] = _extract_s2_backfill_abstract(
                        s2_payload,
                        extra_secrets=extra_secrets,
                    )

            for doi, (cr_payload, _cr_rl) in cr_results:
                found_abs = _extract_crossref_backfill_abstract(
                    cr_payload,
                    extra_secrets=extra_secrets,
                )
                if found_abs:
                    resolved_by_doi[doi] = (found_abs, None)
                elif not s2_rate_limited:
                    pending_s2.append(doi)
                    resolved_by_doi[doi] = ("", None)
                else:
                    resolved_by_doi[doi] = ("", None)
    finally:
        if pool is not None:
            pool.shutdown(wait=True)

    filled = 0
    for _cited, _idx, cleaned_doi, hit in candidates:
        resolved = resolved_by_doi.get(cleaned_doi)
        if not resolved:
            continue
        found_abs, found_source = resolved
        if found_abs:
            hit["abstract"] = found_abs
            if found_source:
                hit["abstract_source"] = found_source
            filled += 1

    return filled
