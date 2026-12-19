"""Pure parsing, JATS/HTML sanitization, retraction detection, and error scrubbing for registry payloads."""

from __future__ import annotations

import math
import re
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from camp_cite import page_value_kind
from essay_writer.diagnostics import redaction
from essay_writer.domain.source_relevance import strip_jats_html
from essay_writer.research.sources import canonical_doi, is_retracted_source, parse_calendar_year

UNSAFE_REGISTRY_CHARS_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
NON_PUBLIC_ADDRESS_RE: Final[re.Pattern[str]] = re.compile(
    r"the host resolves to a non-public address \([^)]*\)"
)
MAX_REGISTRY_CONTRIBUTORS: Final[int] = 100
MAX_REGISTRY_TITLE_CHARS: Final[int] = 2_000
MAX_REGISTRY_NAME_CHARS: Final[int] = 200
MAX_REGISTRY_FIELD_CHARS: Final[int] = 500
_RETRACTION_KINDS: Final[frozenset[str]] = frozenset({"retraction", "withdrawal", "retracted"})
PINNED_LOOKUP_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "api.crossref.org",
        "api.openalex.org",
        "doi.org",
        "api.unpaywall.org",
        "api.semanticscholar.org",
    }
)
PINNED_SEARCH_HOSTS: Final[frozenset[str]] = frozenset(
    {"api.openalex.org", "api.consensus.app", "api.unpaywall.org"}
)


def pinned_hosts_for_url(
    url: str,
    *,
    allowed: frozenset[str] = PINNED_LOOKUP_HOSTS,
) -> frozenset[str] | None:
    """Return a single-host allowlist when ``url`` targets a host in ``allowed``."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        host = (urllib.parse.urlsplit(url.strip()).hostname or "").casefold().rstrip(".")
    except ValueError:
        return None
    if host in allowed:
        return frozenset({host})
    return None


def scrub_registry_text(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Redact secrets and scrub resolved internal/non-public IPs from registry error text."""
    if not isinstance(text, str) or not text:
        return ""
    scrubbed = redaction.scrub(text, [item for item in extra_secrets if item])
    scrubbed = NON_PUBLIC_ADDRESS_RE.sub("the host resolves to a non-public address", scrubbed)
    return redaction.scrub(scrubbed, [item for item in extra_secrets if item])


def clean_registry_str(
    raw: object,
    *,
    max_chars: int = MAX_REGISTRY_FIELD_CHARS,
    strip_markup: bool = False,
) -> str:
    """Require a str, strip control/bidi chars (and optional JATS/HTML), and cap length."""
    if not isinstance(raw, str):
        return ""
    cleaned = UNSAFE_REGISTRY_CHARS_RE.sub("", raw)
    if strip_markup:
        cleaned = strip_jats_html(cleaned)
    else:
        cleaned = cleaned.strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


def first_clean_str(
    raw: object,
    *,
    max_chars: int = MAX_REGISTRY_FIELD_CHARS,
    strip_markup: bool = False,
) -> str:
    """Extract the first non-empty cleaned string from a scalar or heterogeneous list."""
    if isinstance(raw, list):
        for item in raw:
            cleaned = clean_registry_str(item, max_chars=max_chars, strip_markup=strip_markup)
            if cleaned:
                return cleaned
        return ""
    return clean_registry_str(raw, max_chars=max_chars, strip_markup=strip_markup)


def extract_capped_contributors(
    raw: object,
    extract_one: Callable[[Mapping[str, Any]], str],
    *,
    limit: int = MAX_REGISTRY_CONTRIBUTORS,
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


def year_int(value: object) -> int | None:
    """Parse an ASCII integer or calendar year (handles whole floats and ISO date strings)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and cleaned.isascii() and cleaned.isdigit() and len(cleaned) <= 4:
            return int(cleaned)
        parsed = parse_calendar_year(cleaned)
        if parsed:
            return int(parsed)
    return None


def crossref_retraction_info(message: Mapping[str, Any]) -> tuple[bool, str]:
    """Return (True, notice_doi) when Crossref updated-by or relation marks a work retracted/withdrawn."""
    updates = message.get("updated-by")
    if isinstance(updates, list):
        for item in updates:
            if not isinstance(item, Mapping):
                continue
            kind = clean_registry_str(
                item.get("type"), max_chars=MAX_REGISTRY_NAME_CHARS
            ).casefold()
            label = clean_registry_str(
                item.get("label"), max_chars=MAX_REGISTRY_NAME_CHARS
            ).casefold()
            if kind in _RETRACTION_KINDS or label in _RETRACTION_KINDS:
                raw_notice = clean_registry_str(item.get("DOI"), max_chars=MAX_REGISTRY_FIELD_CHARS)
                return True, canonical_doi(raw_notice) or raw_notice
    relation = message.get("relation")
    if isinstance(relation, Mapping):
        retracted_by = relation.get("is-retracted-by")
        if isinstance(retracted_by, list) and retracted_by:
            for rel in retracted_by:
                if isinstance(rel, Mapping):
                    raw_id = clean_registry_str(rel.get("id"), max_chars=MAX_REGISTRY_FIELD_CHARS)
                    return True, canonical_doi(raw_id) or raw_id
            return True, ""
    return False, ""


def crossref_person_entry(item: Mapping[str, Any]) -> str:
    family = clean_registry_str(
        item.get("family"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )
    given = clean_registry_str(
        item.get("given"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )
    if family and given:
        combined = f"{family}, {given}"
        return combined[:MAX_REGISTRY_NAME_CHARS].rstrip()
    if family:
        return family
    return clean_registry_str(
        item.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    ) or clean_registry_str(
        item.get("literal"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
    )


def crossref_people_list(raw: object) -> list[str]:
    """Extract verified Crossref contributor entries as 'Family, Given' (or literal/name)."""
    return extract_capped_contributors(raw, crossref_person_entry)


def crossref_published_date(message: Mapping[str, Any]) -> str:
    """Extract verified ISO date (YYYY-MM-DD, YYYY-MM, or YYYY) from Crossref date-parts."""
    for key in ("issued", "published-print", "published-online", "published"):
        value = message.get(key)
        if not isinstance(value, Mapping):
            continue
        parts = value.get("date-parts")
        if not (isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]):
            continue
        row = parts[0]
        year = year_int(row[0])
        if year is None or not (1000 <= year <= 2100):
            continue
        month = year_int(row[1]) if len(row) >= 2 else None
        day = year_int(row[2]) if len(row) >= 3 else None
        if month is not None and 1 <= month <= 12:
            if day is not None and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d}"
            return f"{year:04d}-{month:02d}"
        return f"{year:04d}"
    return ""


def crossref_institution_name(raw: object) -> str:
    cleaned = clean_registry_str(raw, max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True)
    if cleaned:
        return cleaned
    if isinstance(raw, Mapping):
        name = clean_registry_str(
            raw.get("name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        )
        if name:
            return name
    if isinstance(raw, list):
        for item in raw:
            found = crossref_institution_name(item)
            if found:
                return found
    return ""


_CROSSREF_MARKUP_FIELDS: Final[frozenset[str]] = frozenset(
    {"title", "container", "container_title_short", "subtitle", "publisher", "place"}
)


def record_from_crossref_message(message: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {}
    raw_doi = clean_registry_str(message.get("DOI"), max_chars=MAX_REGISTRY_FIELD_CHARS)
    doi = canonical_doi(raw_doi)
    if doi:
        record["doi"] = doi
    for key, field, limit in (
        ("title", "title", MAX_REGISTRY_TITLE_CHARS),
        ("container-title", "container", MAX_REGISTRY_FIELD_CHARS),
        ("short-container-title", "container_title_short", MAX_REGISTRY_NAME_CHARS),
        ("subtitle", "subtitle", MAX_REGISTRY_TITLE_CHARS),
        ("volume", "volume", MAX_REGISTRY_NAME_CHARS),
        ("issue", "issue", MAX_REGISTRY_NAME_CHARS),
        ("page", "pages", MAX_REGISTRY_NAME_CHARS),
        ("publisher", "publisher", MAX_REGISTRY_NAME_CHARS),
        ("publisher-location", "place", MAX_REGISTRY_NAME_CHARS),
        ("edition-number", "edition", MAX_REGISTRY_NAME_CHARS),
        ("edition", "edition", MAX_REGISTRY_NAME_CHARS),
        ("ISBN", "isbn", MAX_REGISTRY_NAME_CHARS),
        ("ISSN", "issn", MAX_REGISTRY_NAME_CHARS),
        ("type", "source_type", MAX_REGISTRY_NAME_CHARS),
    ):
        if field in record:
            continue
        cleaned = first_clean_str(
            message.get(key),
            max_chars=limit,
            strip_markup=field in _CROSSREF_MARKUP_FIELDS,
        )
        if cleaned:
            record[field] = cleaned
    inst = crossref_institution_name(message.get("institution"))
    if inst:
        record["institution"] = inst
    pub_date = crossref_published_date(message)
    if pub_date:
        record["published_date"] = pub_date
    authors = crossref_people_list(message.get("author"))
    if authors:
        record["authors"] = authors
    editors = crossref_people_list(message.get("editor"))
    if editors:
        record["editors"] = editors
    translators = crossref_people_list(message.get("translator"))
    if translators:
        record["translators"] = translators
    page = record.pop("pages", None)
    article = clean_registry_str(message.get("article-number"), max_chars=MAX_REGISTRY_NAME_CHARS)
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


def normalize_registry_title(title: str) -> str:
    """Strip JATS/HTML markup in O(N), collapse whitespace, drop trailing dot, and casefold."""
    no_tags = strip_jats_html(title)
    return re.sub(r"\s+", " ", no_tags).strip().rstrip(".").casefold()


def title_matches(gathered_title: str, record_title: str) -> bool:
    if re.sub(r"\s+", " ", gathered_title.strip().casefold()) == re.sub(
        r"\s+", " ", record_title.strip().casefold()
    ):
        return True
    norm_gathered = normalize_registry_title(gathered_title)
    return bool(norm_gathered) and norm_gathered == normalize_registry_title(record_title)


def registry_title_matches(wanted: str, candidate: object) -> bool:
    if not isinstance(candidate, str) or not candidate.strip():
        return False
    return title_matches(wanted, candidate)


def exact_crossref_title(item: object, query: str) -> bool:
    if not isinstance(item, Mapping):
        return False
    title = first_clean_str(
        item.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    )
    return bool(title) and title_matches(query, title)


def openalex_author_entry(item: Mapping[str, Any]) -> str:
    author = item.get("author")
    name = ""
    if isinstance(author, Mapping):
        name = clean_registry_str(
            author.get("display_name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        )
    elif isinstance(author, str):
        name = clean_registry_str(author, max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True)
    if not name:
        name = clean_registry_str(
            item.get("raw_author_name"), max_chars=MAX_REGISTRY_NAME_CHARS, strip_markup=True
        )
    return name


def openalex_authors_list(work: Mapping[str, Any]) -> list[str]:
    return extract_capped_contributors(work.get("authorships"), openalex_author_entry)


def openalex_oa_url(work: Mapping[str, Any]) -> str | None:
    """Free-PDF address from best_oa_location, then the primary landing page."""
    best = work.get("best_oa_location")
    if isinstance(best, Mapping):
        pdf = best.get("pdf_url")
        if isinstance(pdf, str) and pdf.strip():
            return pdf.strip()
        landing = best.get("landing_page_url")
        if isinstance(landing, str) and landing.strip():
            return landing.strip()
    primary = work.get("primary_location")
    if isinstance(primary, Mapping):
        landing = primary.get("landing_page_url")
        if isinstance(landing, str) and landing.strip():
            return landing.strip()
    return None


def record_from_openalex_work(work: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {}
    doi = canonical_doi(clean_registry_str(work.get("doi"), max_chars=MAX_REGISTRY_FIELD_CHARS))
    if doi:
        record["doi"] = doi
    title = clean_registry_str(
        work.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    ) or clean_registry_str(
        work.get("display_name"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
    )
    if title:
        record["title"] = title
    authors = openalex_authors_list(work)
    if authors:
        record["authors"] = authors
    raw_type = clean_registry_str(
        work.get("type_crossref"), max_chars=MAX_REGISTRY_NAME_CHARS
    ) or clean_registry_str(work.get("type"), max_chars=MAX_REGISTRY_NAME_CHARS)
    if raw_type:
        record["source_type"] = raw_type
    pub_date = clean_registry_str(work.get("publication_date"), max_chars=MAX_REGISTRY_NAME_CHARS)
    if pub_date:
        record["published_date"] = pub_date
    pub_year = year_int(work.get("publication_year"))
    if pub_year is not None and 1000 <= pub_year <= 2100:
        record["year"] = str(pub_year)
    biblio = work.get("biblio")
    if isinstance(biblio, Mapping):
        vol = clean_registry_str(biblio.get("volume"), max_chars=MAX_REGISTRY_NAME_CHARS)
        if vol:
            record["volume"] = vol
        iss = clean_registry_str(biblio.get("issue"), max_chars=MAX_REGISTRY_NAME_CHARS)
        if iss:
            record["issue"] = iss
        first_s = clean_registry_str(biblio.get("first_page"), max_chars=MAX_REGISTRY_NAME_CHARS)
        last_s = clean_registry_str(biblio.get("last_page"), max_chars=MAX_REGISTRY_NAME_CHARS)
        page_val = (
            f"{first_s}-{last_s}"
            if (first_s and last_s and first_s != last_s)
            else (first_s or last_s)
        )
        if page_val:
            if page_value_kind(page_val) == "article":
                record["article_number"] = page_val
            else:
                record["pages"] = page_val
    primary = work.get("primary_location")
    if isinstance(primary, Mapping):
        source = primary.get("source")
        if isinstance(source, Mapping):
            name = clean_registry_str(
                source.get("display_name"), max_chars=MAX_REGISTRY_FIELD_CHARS, strip_markup=True
            )
            if name:
                record["container"] = name
            short_name = clean_registry_str(
                source.get("abbreviated_title"),
                max_chars=MAX_REGISTRY_NAME_CHARS,
                strip_markup=True,
            )
            if short_name:
                record["container_title_short"] = short_name
            issn_val = clean_registry_str(source.get("issn_l"), max_chars=MAX_REGISTRY_NAME_CHARS)
            if not issn_val:
                issn_val = first_clean_str(source.get("issn"), max_chars=MAX_REGISTRY_NAME_CHARS)
            if issn_val:
                record["issn"] = issn_val
            host_org = clean_registry_str(
                source.get("host_organization_name"),
                max_chars=MAX_REGISTRY_NAME_CHARS,
                strip_markup=True,
            )
            if host_org:
                record["publisher"] = host_org
    oa_url = clean_registry_str(openalex_oa_url(work), max_chars=MAX_REGISTRY_TITLE_CHARS)
    if oa_url:
        record["url"] = oa_url
    if is_retracted_source(work):
        record["retracted"] = "true"
    return record
