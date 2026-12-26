"""Two-registry existence verification across Crossref, OpenAlex, and Semantic Scholar."""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Final

from essay_writer import __version__
from essay_writer.research import safe_url
from essay_writer.research.registry_parse import (
    MAX_REGISTRY_TITLE_CHARS,
    crossref_retraction_info,
    first_clean_str,
    registry_title_matches,
    scrub_registry_text,
    year_int,
)
from essay_writer.research.sources import canonical_doi, is_retracted_source, valid_doi
from essay_writer.workspace import setup_store

MAX_LOOKUP_BYTES: Final[int] = 1024 * 1024
USER_AGENT: Final[str] = (
    f"essay-writer/{__version__} (+https://github.com/4zhmv6zvj2-afk/essay-writer)"
)
CROSSREF_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.crossref.org"})
OPENALEX_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.openalex.org"})
SEMANTIC_SCHOLAR_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.semanticscholar.org"})
TWO_REGISTRY_DEFAULT_TIMEOUT: Final[float] = 5.0
TWO_REGISTRY_MAX_TIMEOUT: Final[float] = 30.0
TWO_REGISTRY_MAX_DOI_CHARS: Final[int] = 256
TWO_REGISTRY_MAX_TITLE_CHARS: Final[int] = 300

_OPENALEX_SELECT: Final[str] = "id,doi,title,publication_year,is_retracted"
_S2_FIELDS: Final[str] = "paperId,title,year,externalIds"
_OPENALEX_WORK_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://openalex\.org/)?(W\d{1,15})$",
    re.IGNORECASE,
)


def _env_or_secret(key: str) -> str | None:
    raw = os.environ.get(key, "").strip()
    return raw if raw else setup_store.read_setup_secret(key)


def unpaywall_email() -> str | None:
    return _env_or_secret("ESSAY_WRITER_UNPAYWALL_EMAIL")


def openalex_api_key() -> str | None:
    """OpenAlex key. Keyless use shares a small daily budget for the network IP."""
    return _env_or_secret("OPENALEX_API_KEY")


def crossref_year(item: Mapping[str, Any]) -> int | None:
    for key in ("issued", "published-print", "published-online", "published"):
        value = item.get(key)
        if not isinstance(value, Mapping):
            continue
        parts = value.get("date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
            found = year_int(parts[0][0])
            if found is not None:
                return found
    return None


def openalex_work_id(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    match = _OPENALEX_WORK_ID_RE.fullmatch(raw.strip())
    return match.group(1).upper() if match is not None else None


def clamp_registry_timeout(timeout_seconds: float) -> float:
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
        return TWO_REGISTRY_DEFAULT_TIMEOUT
    try:
        val = float(timeout_seconds)
    except OverflowError:
        return TWO_REGISTRY_DEFAULT_TIMEOUT
    if not math.isfinite(val) or val <= 0.0:
        return TWO_REGISTRY_DEFAULT_TIMEOUT
    return max(0.1, min(val, TWO_REGISTRY_MAX_TIMEOUT))


def is_pinned_registry_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
) -> bool:
    if (
        not isinstance(url, str)
        or not url.strip()
        or len(url) > safe_url.MAX_URL_LENGTH
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url)
    ):
        return False
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.casefold() != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or port not in (None, 443)
    ):
        return False
    if (parsed.hostname or "").casefold().rstrip(".") not in allowed_hosts:
        return False
    path = parsed.path or ""
    path_folded = path.casefold()
    prefix_ok = (
        path.startswith(path_prefix)
        if path_prefix.endswith("/")
        else (path == path_prefix or path.startswith(path_prefix + "/"))
    )
    return (
        prefix_ok
        and "\\" not in path
        and ".." not in path
        and "%2e" not in path_folded
        and "%25" not in path_folded
    )


_JSON_FETCH_ERRORS: Final[tuple[type[BaseException], ...]] = (
    safe_url.Refused,
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    OSError,
    UnicodeDecodeError,
    json.JSONDecodeError,
    RecursionError,
    ValueError,
)


def fetch_json_object(
    url: str,
    *,
    timeout: float,
    max_bytes: int = MAX_LOOKUP_BYTES,
    allowed_hosts: frozenset[str] | None = None,
    extra_secrets: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, int, str | None]:
    """GET one JSON object through ``safe_url``; returns ``(payload, status, error_detail)``."""
    try:
        with safe_url.open_url(
            url,
            timeout=timeout,
            deadline_seconds=timeout,
            max_bytes=max_bytes,
            headers={"User-Agent": USER_AGENT},
            max_attempts=1,
            allowed_hosts=allowed_hosts,
        ) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status < 200 or status >= 300:
                return None, status, None
            payload = json.loads(response.read().decode("utf-8"))
    except _JSON_FETCH_ERRORS as exc:
        detail = scrub_registry_text(str(exc), extra_secrets=extra_secrets).strip()
        return None, 0, detail[:220]
    if not isinstance(payload, dict):
        return None, status, "unexpected payload"
    return payload, status, None


def registry_fetch_json(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    path_prefix: str,
    timeout_seconds: float,
    registry_name: str,
    extra_secrets: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    if not is_pinned_registry_url(url, allowed_hosts=allowed_hosts, path_prefix=path_prefix):
        return None, f"{registry_name}: refused unpinned URL."
    payload, status, err = fetch_json_object(
        url,
        timeout=clamp_registry_timeout(timeout_seconds),
        allowed_hosts=allowed_hosts,
        extra_secrets=extra_secrets,
    )
    if payload is not None:
        return payload, None
    if status == 404:
        return None, None
    if status:
        return (
            None,
            f"{registry_name}: HTTP {status}."
            if err is None
            else f"{registry_name}: unexpected payload.",
        )
    return None, f"{registry_name}: {err or 'lookup failed.'}"


def _nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _crossref_is_retracted(item: Mapping[str, Any]) -> bool:
    return crossref_retraction_info(item)[0]


@dataclass(frozen=True)
class _RegistryCall:
    name: str
    allowed_hosts: frozenset[str]
    url: str
    path_prefix: str
    rows_of: Callable[[Mapping[str, Any]], object]
    title_of: Callable[[Mapping[str, Any]], object]
    year_of: Callable[[Mapping[str, Any]], int | None]
    retracted_check: Callable[[Mapping[str, Any]], bool]
    doi_extract: Callable[[Mapping[str, Any]], tuple[Mapping[str, Any], str, bool] | None]


def _run_registry_call(
    spec: _RegistryCall,
    *,
    cleaned_doi: str,
    cleaned_title: str,
    wanted_year: int | None,
    timeout_seconds: float,
    extra_secrets: Sequence[str],
) -> tuple[bool, bool, str | None]:
    payload, err = registry_fetch_json(
        spec.url,
        allowed_hosts=spec.allowed_hosts,
        path_prefix=spec.path_prefix,
        timeout_seconds=timeout_seconds,
        registry_name=spec.name,
        extra_secrets=extra_secrets,
    )
    if payload is None:
        return False, False, err
    if cleaned_doi:
        extracted = spec.doi_extract(payload)
        if extracted is None:
            return False, False, None
        record, returned_doi, has_identity = extracted
        if (returned_doi and returned_doi != cleaned_doi) or (
            not returned_doi and not has_identity
        ):
            return False, False, None
        return True, spec.retracted_check(record), None
    rows = spec.rows_of(payload)
    if not isinstance(rows, list):
        return False, False, None
    for row in rows:
        if not isinstance(row, Mapping) or not registry_title_matches(
            cleaned_title, spec.title_of(row)
        ):
            continue
        if wanted_year is not None and spec.year_of(row) != wanted_year:
            continue
        return True, spec.retracted_check(row), None
    return False, False, None


def _crossref_doi_extract(payload: Mapping[str, Any]) -> tuple[Mapping[str, Any], str, bool] | None:
    message = payload.get("message")
    if not isinstance(message, Mapping):
        return None
    titles = message.get("title")
    has_title = isinstance(titles, list) and any(_nonempty_str(t) for t in titles)
    return message, canonical_doi(message.get("DOI")), has_title


def _crossref_spec(doi: str, title: str, email: str | None) -> _RegistryCall:
    if doi:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"
        if email:
            url += "?" + urllib.parse.urlencode({"mailto": email})
        prefix = "/works/"
    else:
        params: dict[str, Any] = {
            "query.title": title,
            "rows": 5,
            "select": "DOI,title,issued,updated-by,relation",
        }
        if email:
            params["mailto"] = email
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
        prefix = "/works"
    return _RegistryCall(
        name="Crossref",
        allowed_hosts=CROSSREF_ALLOWED_HOSTS,
        url=url,
        path_prefix=prefix,
        rows_of=lambda p: (
            p["message"].get("items") if isinstance(p.get("message"), Mapping) else None
        ),
        title_of=lambda r: first_clean_str(
            r.get("title"), max_chars=MAX_REGISTRY_TITLE_CHARS, strip_markup=True
        ),
        year_of=crossref_year,
        retracted_check=_crossref_is_retracted,
        doi_extract=_crossref_doi_extract,
    )


def _openalex_spec(doi: str, title: str, api_key: str | None) -> _RegistryCall:
    params: dict[str, Any] = {"select": _OPENALEX_SELECT}
    if api_key:
        params["api_key"] = api_key
    if doi:
        url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/')}?{urllib.parse.urlencode(params)}"
        prefix = "/works/"
    else:
        params.update({"search": title, "per-page": 5})
        url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
        prefix = "/works"
    return _RegistryCall(
        name="OpenAlex",
        allowed_hosts=OPENALEX_ALLOWED_HOSTS,
        url=url,
        path_prefix=prefix,
        rows_of=lambda p: p.get("results"),
        title_of=lambda r: r.get("title"),
        year_of=lambda r: year_int(r.get("publication_year")),
        retracted_check=is_retracted_source,
        doi_extract=lambda p: (
            p,
            canonical_doi(p.get("doi")),
            bool(openalex_work_id(p.get("id")) or _nonempty_str(p.get("title"))),
        ),
    )


def _s2_doi_extract(payload: Mapping[str, Any]) -> tuple[Mapping[str, Any], str, bool]:
    ext_ids = payload.get("externalIds")
    returned_doi = canonical_doi(ext_ids.get("DOI")) if isinstance(ext_ids, Mapping) else ""
    has_identity = _nonempty_str(payload.get("paperId")) or _nonempty_str(payload.get("title"))
    return payload, returned_doi, has_identity


def _s2_spec(doi: str, title: str) -> _RegistryCall:
    if doi:
        url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{urllib.parse.quote(doi, safe='/')}?{urllib.parse.urlencode({'fields': _S2_FIELDS})}"
        prefix = "/graph/v1/paper/"
    else:
        url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(
            {"query": title, "limit": 5, "fields": _S2_FIELDS}
        )
        prefix = "/graph/v1/paper/search"
    return _RegistryCall(
        name="Semantic Scholar",
        allowed_hosts=SEMANTIC_SCHOLAR_ALLOWED_HOSTS,
        url=url,
        path_prefix=prefix,
        rows_of=lambda p: p.get("data"),
        title_of=lambda r: r.get("title"),
        year_of=lambda r: year_int(r.get("year")),
        retracted_check=is_retracted_source,
        doi_extract=_s2_doi_extract,
    )


def _empty_result(*, offline_skipped: bool, badge: str) -> dict[str, Any]:
    return {
        "checked_registries": [],
        "confirmed_registries": [],
        "two_of_three_confirmed": False,
        "retracted_by_registry": False,
        "retracted_registries": [],
        "offline_skipped": offline_skipped,
        "requests_made": 0,
        "errors": [],
        "badge": badge,
    }


def _registry_badge(confirmed: list[str], retracted: list[str]) -> str:
    if retracted:
        if retracted == ["OpenAlex"] and "Crossref" in confirmed:
            return (
                "Flagged as retracted in OpenAlex (Crossref confirmed the work with no retraction "
                "notice) — do not cite; Essay Writer blocks this source automatically and cannot "
                "override the block (OpenAlex occasionally flags corrections or expressions of "
                "concern as retractions)"
            )
        if retracted == ["OpenAlex"]:
            return (
                "Flagged as retracted in OpenAlex — do not cite; Essay Writer blocks this source "
                "automatically and cannot override the block"
            )
        return f"Flagged as retracted in {' + '.join(retracted)} — do not cite"
    if len(confirmed) >= 2:
        return f"Confirmed in {' + '.join(confirmed)}"
    if len(confirmed) == 1:
        return f"Only found in {confirmed[0]} — double-check this source"
    return "Not confirmed in public registries — verify this source manually"


def check_two_registry_existence(
    *,
    doi: str | None = None,
    title: str | None = None,
    year: str | int | None = None,
    timeout_seconds: float = TWO_REGISTRY_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Check Crossref, OpenAlex, and Semantic Scholar via single-host pinned HTTPS calls."""
    if safe_url.resolver_mode() != "live":
        return _empty_result(offline_skipped=True, badge="Registry check skipped offline")
    raw_doi = doi.strip() if isinstance(doi, str) else ""
    cleaned_doi = valid_doi(raw_doi) if raw_doi else ""
    if len(cleaned_doi) > TWO_REGISTRY_MAX_DOI_CHARS:
        cleaned_doi = ""
    raw_title = title.strip() if isinstance(title, str) else ""
    cleaned_title = re.sub(r"\s+", " ", raw_title)[:TWO_REGISTRY_MAX_TITLE_CHARS].strip()
    if not cleaned_doi and not cleaned_title:
        return _empty_result(
            offline_skipped=False,
            badge="Not confirmed in public registries — verify this source manually",
        )
    wanted_year = year_int(year)
    effective_timeout = clamp_registry_timeout(timeout_seconds)
    api_key = openalex_api_key()
    email = unpaywall_email()
    extra_secrets = tuple(value for value in (api_key, email) if value)

    def _submit(spec: _RegistryCall) -> tuple[bool, bool, str | None]:
        return _run_registry_call(
            spec,
            cleaned_doi=cleaned_doi,
            cleaned_title=cleaned_title,
            wanted_year=wanted_year,
            timeout_seconds=effective_timeout,
            extra_secrets=extra_secrets,
        )

    cr_spec = _crossref_spec(cleaned_doi, cleaned_title, email)
    oa_spec = _openalex_spec(cleaned_doi, cleaned_title, api_key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        cr_future = pool.submit(_submit, cr_spec)
        oa_future = pool.submit(_submit, oa_spec)
        results: list[tuple[str, tuple[bool, bool, str | None]]] = [
            ("Crossref", cr_future.result()),
            ("OpenAlex", oa_future.result()),
        ]
    checked = ["Crossref", "OpenAlex"]
    confirmed = [name for name, (found, _ret, _err) in results if found]
    if len(confirmed) < 2:
        checked.append("Semantic Scholar")
        results.append(("Semantic Scholar", _submit(_s2_spec(cleaned_doi, cleaned_title))))
        if results[-1][1][0]:
            confirmed.append("Semantic Scholar")
    confirmed_sorted = sorted(confirmed)
    retracted_sorted = sorted({name for name, (_found, ret, _err) in results if ret})
    errors = [err for _name, (_found, _ret, err) in results if err]
    return {
        "checked_registries": checked,
        "confirmed_registries": confirmed_sorted,
        "two_of_three_confirmed": len(confirmed_sorted) >= 2,
        "retracted_by_registry": bool(retracted_sorted),
        "retracted_registries": retracted_sorted,
        "offline_skipped": False,
        "requests_made": len(checked),
        "errors": errors,
        "badge": _registry_badge(confirmed_sorted, retracted_sorted),
    }
