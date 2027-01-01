"""Typed download state records, URL/stem helpers, and chat links-card formatting."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any, Required, TypedDict

from essay_writer.research.sources import canonical_doi
from essay_writer.student_voice import say

BUCKET_LABELS = {
    "html-abstract": "HTML abstract page",
    "404": "Not found (404)",
    "paywall": "Paywall",
    "bot-blocked": "Blocked automated download (try opening in browser)",
    "empty": "Empty download",
    "not-pdf": "Not a PDF",
    "leftover": "Still needs a PDF",
    "read-gap": "Part not readable",
}


class DownloadCandidate(TypedDict, total=False):
    url: Required[str]
    doi: str
    title: str
    fallback_urls: list[str]


class SavedPaperRow(TypedDict, total=False):
    url: Required[str]
    path: Required[str]
    bucket: Required[str]
    doi: str
    title: str
    read_gaps: list[dict[str, object]]


class DownloadFailureRow(TypedDict, total=False):
    url: Required[str]
    bucket: Required[str]
    attempts: Required[int]
    doi: str
    title: str
    path: str
    reason: str
    http_status: int
    read_gaps: list[dict[str, object]]


class DownloadStateRecord(TypedDict):
    attempts: dict[str, int]
    seen_urls: list[str]
    failures: list[Any]
    papers: list[Any]
    started_at: str | None
    last_useful_at: str | None
    stopped: bool
    stop_reason: str | None


class DownloadRunSummary(TypedDict):
    ok: bool
    essay_id: str
    wrote: bool
    papers: list[SavedPaperRow]
    failures: list[DownloadFailureRow]
    skipped: list[DownloadCandidate]
    stopped: bool
    stop_reason: str | None
    missing: list[str]
    attempts: dict[str, int]
    fetched: list[str]
    download_list: str | None
    annotation: str | None
    annotation_chat: dict[str, object] | None
    papers_zip: str | None
    links: dict[str, object]
    next: str | None


def http_url(url: str) -> bool:
    """True when a URL uses HTTP or HTTPS with a non-empty host."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def bucket_label(bucket: str) -> str:
    return BUCKET_LABELS.get(bucket, bucket)


def cite_text(item: Mapping[str, object]) -> str:
    for key in ("doi", "title", "url"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Untitled download"


def web_address(value: object) -> str:
    if not isinstance(value, str):
        return ""
    token = value.strip()
    return token if http_url(token) else ""


def doi_url(value: object) -> str:
    """A doi.org address the row already carries. A bare DOI is not a URL."""
    if not isinstance(value, str):
        return ""
    token = value.strip()
    lower = token.casefold()
    if lower.startswith("https://doi.org/"):
        return token
    if lower.startswith("http://doi.org/"):
        return "https://doi.org/" + token.split("doi.org/", 1)[-1]
    return ""


def row_url(item: Mapping[str, object]) -> str:
    return web_address(item.get("url")) or doi_url(item.get("doi"))


def pdf_stem(doi: str | None, url: str) -> str:
    """Canonical filename stem (without ``.pdf``) for a downloaded open-copy PDF."""
    canon_doi = canonical_doi(doi) if isinstance(doi, str) else ""
    stem = canon_doi or (doi.strip() if isinstance(doi, str) and doi.strip() else "") or url
    stem = re.sub(r"^https?://", "", stem, flags=re.IGNORECASE)
    return re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:80] or "download"


def links_card(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Chat card for sources that still need a PDF. Title, cite, and URL."""
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        url = row_url(item)
        cite = say(cite_text(item)) or cite_text(item)
        title_raw = item.get("title")
        title = title_raw.strip() if isinstance(title_raw, str) and title_raw.strip() else cite
        title = say(title) or title
        key = (url or cite).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        entry = {
            "title": title,
            "cite": cite,
            "label": bucket_label(str(item.get("bucket") or "leftover")),
            **({"url": url} if url else {}),
        }
        items.append(entry)
    text = (
        "These sources still need a PDF. Each line has the title and a link. "
        "Fetch the file from the university library."
        if items
        else "Nothing is waiting on this list."
    )
    return {
        "deliver": "chat",
        "kind": "links",
        "name": "Sources to download",
        "text": say(text),
        "items": items,
    }
