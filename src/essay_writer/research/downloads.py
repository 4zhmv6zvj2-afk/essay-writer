"""Open-copy downloads on a sequence.

essay_search save calls this with OpenAlex and Unpaywall PDF or open-access
addresses. A file is kept only when the response is a real PDF: the content-type
is not HTML, and the bytes carry the %PDF- magic. An HTML abstract page, a 404,
a paywall, or an empty body is classified onto download-list.docx. It is not
saved and it is not a paper. A saved PDF stays off that list. Valid PDFs are
kept, and the rest of
the list still runs. The same cannot-open rows are a links card on the reply.

The same failed address is fetched at most 3 times. If more than 10 minutes
pass with no new PDF, that path stops. Stopping writes annotation.docx and
download-list.docx from the PDFs already saved and names what is still missing.
A later confirm does not fetch those same addresses again.

A PDF body is stored whole on this machine. The 20MB figure is the read chop
in essay_writer.citations.pdf_gaps, not a cut that drops the tail of the file. The fetch
itself goes through safe_url with a 25MiB cap; an over-cap body, a private
host, or a bad redirect is an empty download, never a truncated paper.
"""

from __future__ import annotations

import contextvars
import hashlib
import http.client
import re
import socket
import threading
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from essay_writer import __version__
from essay_writer.citations.pdf_gaps import PART_LIMIT, chop_pdf, pdf_magic, readable_pdf
from essay_writer.domain.progress import report_progress
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    rank_and_filter_candidates,
)
from essay_writer.research import safe_url
from essay_writer.research.download_state import (
    DownloadCandidate,
    DownloadFailureRow,
    DownloadRunSummary,
    DownloadStateRecord,
    SavedPaperRow,
    SavedPdfIndex,
    bucket_label,
    cite_text,
    download_state_lock,
    http_url,
    links_card,
    load_download_state,
    partition_download_list,
    pdf_stem,
    save_download_state,
    web_address,
)
from essay_writer.research.oa_links import extract_html_pdf_url
from essay_writer.research.registry_parse import scrub_registry_text
from essay_writer.research.search_state import (
    enrich_candidate_rows,
    is_retracted_in_index,
    iter_search_card_bucket_hits,
    load_search_card,
    retracted_dois_in_search_card,
    retracted_titles_in_search_card,
)
from essay_writer.research.sources import canonical_doi
from essay_writer.student_voice import say
from essay_writer.word.essay_draft import (
    DownloadDeliverables,
    write_download_deliverables,
)
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import replace_bytes
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    bind_workspace_root,
    bound_workspace_root,
    relative,
    sequence_write_error,
    uploads_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.roll_forward import without_keepers
from essay_writer.workspace.state import guard_damaged_records, load_state

Fetch = Callable[[str], tuple[int, str | None, bytes]]

LEFTOVERS_TOOL = "essay_download_remaining"


STUCK_AFTER = timedelta(minutes=10)
MAX_ATTEMPTS = 3
MAX_PAPER_BYTES = 25 * 1024 * 1024
PAPER_TIMEOUT = 20.0
MAX_CANDIDATES_PER_RUN = 60
MAX_RUN_BYTES = 250 * 1024 * 1024
MAX_DOWNLOAD_WORKERS = 4
MAX_FALLBACK_URLS = 4
USER_AGENT = f"essay-writer/{__version__} (+https://github.com/4zhmv6zvj2-afk/essay-writer)"
DOWNLOAD_ACCEPT = "application/pdf,application/octet-stream;q=0.9,text/html;q=0.8,*/*;q=0.5"

_HOST_LOCKS_GUARD = threading.Lock()
_HOST_LOCKS: dict[str, threading.Lock] = {}
_FETCH_ERRORS = (
    safe_url.Refused,
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    OSError,
    ValueError,
)

_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml", "application/xhtml"})
_PDF_TYPES = frozenset({"application/pdf", "application/x-pdf", "application/octet-stream"})
_PDF_OBJ_RE = re.compile(rb"\b\d+\s+\d+\s+obj\b")
_PAYWALL_MARKERS = (
    "paywall",
    "subscribe to",
    "subscription required",
    "purchase this article",
    "buy this article",
    "rent this article",
    "sign in to download",
    "log in to access",
    "access through your institution",
    "you do not have access to this content",
    "institutional access required",
    "sign in via your institution",
)
_BOT_BLOCKED_MARKERS = (
    "just a moment",
    "cf-chl",
    "attention required",
    "verify you are human",
    "checking your browser",
    "ddos-guard",
    "incapsula",
    "access denied",
    "captcha",
    "bot detection",
    "enable javascript and cookies",
)


def content_type_base(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    return value.split(";", 1)[0].strip().casefold()


def _looks_like_html(body: bytes) -> bool:
    sample = body[:4096].lstrip().lower()
    if sample.startswith((b"<!doctype html", b"<html", b"<head", b"<body")):
        return True
    if pdf_magic(body):
        return b"<html" in sample[:800] or b"<!doctype html" in sample[:800]
    return b"<html" in sample or b"<!doctype html" in sample


def _paywall_text(body: bytes) -> bool:
    text = body[:8192].decode("utf-8", errors="ignore").casefold()
    return any(marker in text for marker in _PAYWALL_MARKERS)


def _bot_blocked_text(body: bytes) -> bool:
    text = body[:8192].decode("utf-8", errors="ignore").casefold()
    return any(marker in text for marker in _BOT_BLOCKED_MARKERS)


def _has_valid_pdf_structure(raw: bytes) -> bool:
    if not readable_pdf(raw):
        return False
    has_obj = _PDF_OBJ_RE.search(raw) is not None and b"endobj" in raw
    has_trailer = b"xref" in raw or b"startxref" in raw or b"trailer" in raw
    return has_obj or (has_trailer and b"/Type" in raw[:8192])


def classify_download(status: int, content_type: str | None, body: bytes) -> str:
    """Return paper, html-abstract, 404, paywall, bot-blocked, empty, read-gap, or not-pdf.

    A paper requires HTTP 2xx, PDF magic, complete PDF structure, and a non-HTML
    content-type. HTML served as application/pdf is an HTML abstract page.
    """
    code = int(status or 0)
    raw = body or b""
    kind = content_type_base(content_type)
    if code in {404, 410}:
        return "404"
    if code in {401, 402}:
        return "paywall"
    if code == 403:
        if _paywall_text(raw):
            return "paywall"
        if _bot_blocked_text(raw):
            return "bot-blocked"
        return "paywall"
    if code == 429 and safe_url.is_quota_cap_body(raw):
        return "paywall"
    if not raw.strip():
        return "empty"
    pdf_type = kind in _PDF_TYPES or kind == ""
    is_2xx_pdf = (
        200 <= code < 300
        and pdf_magic(raw)
        and kind not in _HTML_TYPES
        and pdf_type
        and not _looks_like_html(raw)
    )
    if is_2xx_pdf and b"%%EOF" in raw:
        return "paper"
    if _paywall_text(raw):
        return "paywall"
    if kind in _HTML_TYPES or _looks_like_html(raw):
        return "html-abstract"
    if is_2xx_pdf:
        return "read-gap"
    return "not-pdf"


def _scrub_reason(reason: str | None) -> str | None:
    if not isinstance(reason, str) or not reason.strip():
        return None
    cleaned = scrub_registry_text(reason.strip())[:120].strip()
    return cleaned or None


def _classify_fetch_error(exc: BaseException) -> tuple[str, int]:
    """Map fetch exceptions onto scrubbed structured reason strings and optional HTTP status."""
    if isinstance(exc, safe_url.TooLarge):
        return "too-large", 0
    if isinstance(exc, safe_url.BlockedURL):
        text = str(exc)
        if text == safe_url.REDIRECT_COPY:
            return "redirect-limit", 0
        if text == safe_url.DNS_COPY:
            return "dns", 0
        return "blocked-url", 0
    if isinstance(exc, safe_url.GaveUp):
        status = exc.status or 0
        if status == 429:
            return "http-429", 429
        if 500 <= status <= 599:
            return "http-5xx", status
        text = str(exc)
        if text == safe_url.TIMEOUT_COPY:
            return "timeout", status
        if text == safe_url.DNS_COPY:
            return "dns", status
        if text == safe_url.RATE_COPY:
            return "http-429", status or 429
        if text == safe_url.SERVER_COPY:
            return "http-5xx", status
        return "network-error", status
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout", 0
    if isinstance(exc, socket.gaierror):
        return "dns", 0
    if isinstance(exc, urllib.error.HTTPError):
        status = int(exc.code or 0)
        if status == 429:
            return "http-429", 429
        if 500 <= status <= 599:
            return "http-5xx", status
        return (f"http-{status}" if status else "network-error"), status
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        return _classify_fetch_error(exc.reason)
    return "network-error", 0


def _fetch_url_rich(
    url: str,
    *,
    max_bytes: int | None = None,
) -> tuple[int, str | None, bytes, str, str | None]:
    """GET one address returning (status, content_type, body, final_url, reason).

    Uses ephemeral per-call cookies, bounded retries with deadline, and
    scrubbed structured failure reasons.
    """
    cap = MAX_PAPER_BYTES if max_bytes is None else min(MAX_PAPER_BYTES, max(1, int(max_bytes)))
    try:
        with safe_url.open_url(
            url,
            timeout=PAPER_TIMEOUT,
            max_bytes=cap,
            max_attempts=3,
            deadline_seconds=PAPER_TIMEOUT * 2,
            use_ephemeral_cookies=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": DOWNLOAD_ACCEPT,
            },
        ) as response:
            header = response.headers.get("Content-Type") if response.headers is not None else None
            status = int(response.status or 200)
            body = response.read()
            final_url = str(getattr(response, "url", "") or url)
            reason: str | None = None
            if status == 429:
                reason = "http-429"
            elif 500 <= status <= 599:
                reason = "http-5xx"
            elif 400 <= status <= 499:
                reason = f"http-{status}"
            return status, header, body, final_url, _scrub_reason(reason)
    except _FETCH_ERRORS as exc:
        reason, status = _classify_fetch_error(exc)
        return status, None, b"", url, _scrub_reason(reason)


def fetch_url(url: str) -> tuple[int, str | None, bytes]:
    """GET one address. Network failure or a blocked URL is an empty download.

    The address goes through safe_url, so a private host, a bad redirect, or a
    body over the paper cap is an empty download rather than an exception.
    """
    status, header, body, _final_url, _reason = _fetch_url_rich(url)
    return status, header, body


_DEFAULT_FETCH_URL = fetch_url


def _parse_time(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _stamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()


def _clock(now: datetime | None) -> datetime:
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment


def _http_url(url: str) -> bool:
    return http_url(url)


def _pdf_name(doi: str | None, url: str, taken: set[str]) -> str:
    stem = pdf_stem(doi, url)
    taken_folded = {item.casefold() for item in taken}
    name = f"{stem}.pdf"
    if name.casefold() not in taken_folded:
        return name
    number = 2
    while f"{stem}-{number}.pdf".casefold() in taken_folded:
        number += 1
    return f"{stem}-{number}.pdf"


def _sibling_pdfs(folder: Path, stem: str) -> list[Path]:
    pattern = re.compile(rf"^{re.escape(stem)}(?:-(\d+))?\.pdf$", re.IGNORECASE)
    matches: list[tuple[int, Path]] = []
    if not folder.is_dir():
        return []
    for entry in folder.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        found = pattern.match(entry.name)
        if found is None:
            continue
        rank = 1 if found.group(1) is None else int(found.group(1))
        matches.append((rank, entry))
    matches.sort(key=lambda item: (item[0], item[1].name))
    return [entry for _rank, entry in matches]


def _matching_sibling_pdf(folder: Path, stem: str, body: bytes) -> Path | None:
    """Return an existing sibling PDF for ``stem`` with byte-identical SHA-256 content."""
    target_digest = hashlib.sha256(body).digest()
    for sibling in _sibling_pdfs(folder, stem):
        try:
            existing_bytes = sibling.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(existing_bytes).digest() == target_digest:
            return sibling
    return None


def _live_papers(essay_id: str, papers: list[SavedPaperRow]) -> list[SavedPaperRow]:
    """Drop a saved path that is missing or no longer a PDF."""
    kept: list[SavedPaperRow] = []
    root = uploads_dir(essay_id).resolve()
    base = workspace_root()
    for item in papers:
        raw = item.get("path")
        if not isinstance(raw, str) or not raw.startswith("uploads/"):
            continue
        target = (base / raw).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        try:
            with target.open("rb") as handle:
                magic = pdf_magic(handle.read(1024))
        except OSError:
            continue
        if magic:
            kept.append(item)
    return kept


def _failure_row(
    candidate: DownloadCandidate,
    bucket: str,
    attempts: int,
    *,
    reason: str | None = None,
    http_status: int = 0,
) -> DownloadFailureRow:
    row: DownloadFailureRow = {"url": candidate["url"], "bucket": bucket, "attempts": attempts}
    if candidate.get("doi"):
        row["doi"] = candidate["doi"]
    if candidate.get("title"):
        row["title"] = candidate["title"]
    scrubbed_reason = _scrub_reason(reason)
    if scrubbed_reason:
        row["reason"] = scrubbed_reason
    if isinstance(http_status, int) and not isinstance(http_status, bool) and http_status > 0:
        row["http_status"] = http_status
    return row


def _upsert_failure(failures: list[DownloadFailureRow], row: DownloadFailureRow) -> None:
    for index, item in enumerate(failures):
        if item.get("url") == row["url"]:
            failures[index] = row
            return
    failures.append(row)


def _next_text(
    failures: Sequence[DownloadFailureRow],
    skipped: Sequence[DownloadCandidate],
    papers: Sequence[SavedPaperRow],
    stopped: bool,
    reason: str | None,
) -> str | None:
    parts: list[str] = []
    for failure in failures:
        parts.append(f"{cite_text(failure)} ({bucket_label(str(failure.get('bucket')))})")
    for candidate in skipped:
        parts.append(f"{cite_text(candidate)} (not fetched)")
    listed = "; ".join(parts) if parts else "nothing further"
    saved = ", ".join(cite_text(paper) for paper in papers) if papers else "none"
    if stopped and reason == "retries":
        return (
            "The same download failed 3 times, so that path has stopped. "
            f"Saved PDFs: {saved}. Still missing: {listed}. "
            "annotation.docx and download-list.docx are written from the files already saved. "
            "Fetch the missing ones from the university library. Do not retry the failed address."
        )
    if stopped and reason == "idle":
        return (
            "No new PDF was saved for more than 10 minutes, so that path has stopped. "
            f"Saved PDFs: {saved}. Still missing: {listed}. "
            "annotation.docx and download-list.docx are written from the files already saved. "
            "Fetch the missing ones from the university library."
        )
    if stopped and reason == "budget":
        return (
            "This download run reached its size limit, so the remaining files were held back. "
            f"Saved PDFs: {saved}. Still missing: {listed}. "
            "annotation.docx and download-list.docx are written from the files already saved. "
            "Fetch the missing ones from the university library or download the remaining files in a new run."
        )
    if failures:
        return (
            f"Some files were not saved and are not papers. Still missing: {listed}. "
            f"Saved PDFs: {saved}. "
            "The download list names each one to fetch from the university library."
        )
    return None


def _result(
    essay_id: str,
    state: DownloadStateRecord,
    *,
    fetched: list[str],
    skipped: list[DownloadCandidate],
    deliverables: DownloadDeliverables,
) -> DownloadRunSummary:
    papers: list[SavedPaperRow] = state["papers"]
    failures: list[DownloadFailureRow] = state["failures"]
    stopped = bool(state.get("stopped"))
    reason = state.get("stop_reason") if stopped else None
    empty_leftovers: list[Mapping[str, object]] = []
    _waiting, failed, held = partition_download_list(failures, skipped, empty_leftovers, papers)
    card_rows: list[Mapping[str, object]] = [*failed, *held]
    return {
        "ok": True,
        "essay_id": essay_id,
        "wrote": bool(deliverables.download_list or deliverables.annotation or papers),
        "papers": papers,
        "failures": failures,
        "skipped": skipped,
        "stopped": stopped,
        "stop_reason": reason,
        "missing": [cite_text(item) for item in failed] + [cite_text(item) for item in held],
        "attempts": state["attempts"],
        "fetched": fetched,
        "download_list": deliverables.download_list,
        "annotation": deliverables.annotation,
        "annotation_chat": deliverables.annotation_chat,
        "papers_zip": deliverables.papers_zip,
        "links": links_card(card_rows),
        "next": _next_text(failed, held, papers, stopped, reason),
    }


def _safe_nonneg_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    return 0


def _merge_download_state(
    disk: DownloadStateRecord,
    local: DownloadStateRecord,
    *,
    fetched: Sequence[str] = (),
) -> DownloadStateRecord:
    """Merge fresh on-disk state with this run's state so concurrent sibling writes survive."""
    fetched_set = set(fetched)
    papers_by_url: dict[str, SavedPaperRow] = {}
    for paper in disk.get("papers") or []:
        url = paper.get("url")
        if isinstance(url, str) and url:
            papers_by_url[url] = paper
    for paper in local.get("papers") or []:
        url = paper.get("url")
        if isinstance(url, str) and url:
            papers_by_url[url] = paper
    merged_papers = list(papers_by_url.values())
    paper_urls = set(papers_by_url)

    failures_by_url: dict[str, DownloadFailureRow] = {}
    for failure in disk.get("failures") or []:
        url = failure.get("url")
        if isinstance(url, str) and url and url not in paper_urls:
            failures_by_url[url] = failure
    for failure in local.get("failures") or []:
        url = failure.get("url")
        if isinstance(url, str) and url and url not in paper_urls:
            existing = failures_by_url.get(url)
            if (
                existing is None
                or url in fetched_set
                or _safe_nonneg_int(failure.get("attempts", 0))
                >= _safe_nonneg_int(existing.get("attempts", 0))
            ):
                failures_by_url[url] = failure
    merged_failures = list(failures_by_url.values())

    disk_attempts = disk.get("attempts") or {}
    local_attempts = local.get("attempts") or {}
    merged_attempts: dict[str, int] = {
        url: max(
            _safe_nonneg_int(disk_attempts.get(url, 0)),
            _safe_nonneg_int(local_attempts.get(url, 0)),
        )
        for url in set(disk_attempts) | set(local_attempts)
    }

    merged_seen = sorted(set(disk.get("seen_urls") or ()) | set(local.get("seen_urls") or ()))

    def _pick_time(left: str | None, right: str | None, *, latest: bool) -> str | None:
        left_dt = _parse_time(left)
        right_dt = _parse_time(right)
        if left_dt is not None and right_dt is not None:
            if latest:
                return left if left_dt >= right_dt else right
            return left if left_dt <= right_dt else right
        return left or right

    started_at = _pick_time(disk.get("started_at"), local.get("started_at"), latest=False)
    last_useful_at = _pick_time(
        disk.get("last_useful_at"), local.get("last_useful_at"), latest=True
    )

    if local.get("stopped"):
        stopped = True
        stop_reason = local.get("stop_reason")
    elif not fetched_set and disk.get("stopped"):
        stopped = True
        stop_reason = disk.get("stop_reason")
    else:
        stopped = False
        stop_reason = None

    return {
        "attempts": merged_attempts,
        "seen_urls": merged_seen,
        "failures": merged_failures,
        "papers": merged_papers,
        "started_at": started_at,
        "last_useful_at": last_useful_at,
        "stopped": stopped,
        "stop_reason": stop_reason,
    }


def _finish_run(
    essay_id: str,
    state: DownloadStateRecord,
    *,
    fetched: list[str],
    skipped: list[DownloadCandidate],
) -> DownloadRunSummary:
    with download_state_lock(essay_id):
        disk = load_download_state(essay_id)
        disk["papers"] = _live_papers(essay_id, disk["papers"])
        merged = _merge_download_state(disk, state, fetched=fetched)
        save_download_state(essay_id, merged)
    deliverables = write_download_deliverables(
        essay_id,
        papers=merged["papers"],
        failures=merged["failures"],
        skipped=skipped,
        stopped=bool(merged.get("stopped")),
    )
    return _result(
        essay_id,
        merged,
        fetched=fetched,
        skipped=skipped,
        deliverables=deliverables,
    )


def _normalise_candidates(candidates: Sequence[Mapping[str, object]]) -> list[DownloadCandidate]:
    chosen: list[DownloadCandidate] = []
    seen: set[str] = set()
    for raw in candidates:
        if not isinstance(raw, dict):
            continue
        url = raw.get("url")
        if not isinstance(url, str) or not url.strip():
            continue
        url = url.strip()
        if url in seen:
            continue
        seen.add(url)
        item: DownloadCandidate = {"url": url}
        doi = raw.get("doi")
        title = raw.get("title")
        if isinstance(doi, str) and doi.strip():
            item["doi"] = doi.strip()
        if isinstance(title, str) and title.strip():
            item["title"] = title.strip()
        raw_fallbacks = raw.get("fallback_urls")
        if isinstance(raw_fallbacks, Sequence) and not isinstance(raw_fallbacks, (str, bytes)):
            clean_fallbacks: list[str] = []
            for entry in raw_fallbacks:
                fb = web_address(entry)
                if fb and fb != url and fb not in clean_fallbacks:
                    clean_fallbacks.append(fb)
                if len(clean_fallbacks) >= MAX_FALLBACK_URLS:
                    break
            if clean_fallbacks:
                item["fallback_urls"] = clean_fallbacks
        chosen.append(item)
    return chosen


def _url_host(url: str) -> str:
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        host = None
    if isinstance(host, str) and host.strip():
        return host.strip().casefold()
    return url.casefold()


def _host_lock(host: str) -> threading.Lock:
    with _HOST_LOCKS_GUARD:
        lock = _HOST_LOCKS.get(host)
        if lock is None:
            lock = threading.Lock()
            _HOST_LOCKS[host] = lock
        return lock


def _call_in_context[T](
    bound_root: Path | None,
    ctx: contextvars.Context,
    fn: Callable[..., T],
    *args: Any,
    **kwargs: Any,
) -> T:
    """Run one worker task with the caller's bound workspace root and contextvars."""

    def _invoke() -> T:
        previous = bound_workspace_root()
        bind_workspace_root(bound_root)
        try:
            return fn(*args, **kwargs)
        finally:
            bind_workspace_root(previous)

    return ctx.run(_invoke)


def _commit_candidate(
    essay_id: str,
    candidate: DownloadCandidate,
    bucket: str,
    body: bytes,
    *,
    state: DownloadStateRecord,
    attempts: dict[str, int],
    paper_urls: set[str],
    fetched: list[str],
    run_bytes: int,
    moment: datetime,
    now: datetime | None,
    live_mark: datetime | None,
    reason: str | None = None,
    http_status: int = 0,
    bytes_read: int | None = None,
) -> tuple[int, datetime | None, bool]:
    """Apply one fetched candidate to state in deterministic input order."""
    url = candidate["url"]
    fetched.append(url)
    run_bytes += len(body) if bytes_read is None else max(len(body), bytes_read)
    if run_bytes > MAX_RUN_BYTES:
        state["stopped"] = True
        state["stop_reason"] = "budget"
        return run_bytes, live_mark, True
    if bucket == "paper":
        saved = _save_pdf(essay_id, candidate, body, state["papers"])
        if saved is None:
            attempts[url] = attempts.get(url, 0) + 1
            _upsert_failure(
                state["failures"],
                _failure_row(
                    candidate,
                    "empty",
                    attempts[url],
                    reason=reason or "invalid-pdf",
                    http_status=http_status,
                ),
            )
        else:
            state["failures"] = [item for item in state["failures"] if item.get("url") != url]
            state["papers"].append(saved)
            paper_urls.add(url)
            stamp_now = moment if now is not None else datetime.now(UTC)
            live_mark = stamp_now
            state["last_useful_at"] = _stamp(stamp_now)
        return run_bytes, live_mark, False
    attempts[url] = attempts.get(url, 0) + 1
    _upsert_failure(
        state["failures"],
        _failure_row(
            candidate,
            bucket,
            attempts[url],
            reason=reason,
            http_status=http_status,
        ),
    )
    return run_bytes, live_mark, False


_CandidateOutcome = tuple[str, bytes, str | None, int, int]


def _run_work_loop(
    essay_id: str,
    work: list[DownloadCandidate],
    *,
    getter: Fetch,
    state: DownloadStateRecord,
    seen: set[str],
    attempts: dict[str, int],
    paper_urls: set[str],
    fetched: list[str],
    skipped: list[DownloadCandidate],
    moment: datetime,
    now: datetime | None,
    initial_live_mark: datetime | None = None,
    use_rich: bool = False,
) -> None:
    """Fetch across distinct hosts with per-host serialization and deterministic commits."""
    live_mark = (
        initial_live_mark
        if initial_live_mark is not None
        else (_parse_time(state.get("last_useful_at")) or _parse_time(state.get("started_at")))
    )
    run_bytes = 0
    saved_new_pdf = False
    total_work = len(work)
    paper_word = "paper" if total_work == 1 else "papers"

    def _emit_checked(checked_count: int) -> None:
        if total_work <= 0:
            return
        saved_count = len(paper_urls)
        pdf_word = "PDF" if saved_count == 1 else "PDFs"
        report_progress(
            checked_count,
            total_work,
            f"Checked {checked_count} of {total_work} {paper_word} ({saved_count} {pdf_word} saved)",
        )

    def _mark_retries_if_all_exhausted(saw_exhausted: bool) -> None:
        if state.get("stopped") or saved_new_pdf or not saw_exhausted:
            return
        if all(
            item["url"] in paper_urls or attempts.get(item["url"], 0) >= MAX_ATTEMPTS
            for item in work
        ):
            state["stopped"] = True
            state["stop_reason"] = "retries"

    fetchable_hosts = {
        _url_host(item["url"])
        for item in work
        if item["url"] not in paper_urls
        and attempts.get(item["url"], 0) < MAX_ATTEMPTS
        and _http_url(item["url"])
    }
    workers = max(1, min(int(MAX_DOWNLOAD_WORKERS), len(fetchable_hosts)))
    if workers <= 1:
        next_idx = 0
        saw_exhausted = False
        while next_idx < len(work):
            if (
                now is None
                and live_mark is not None
                and datetime.now(UTC) - live_mark > STUCK_AFTER
            ):
                state["stopped"] = True
                state["stop_reason"] = "idle"
                break
            candidate = work[next_idx]
            url = candidate["url"]
            if url in paper_urls:
                seen.add(url)
                next_idx += 1
                _emit_checked(next_idx)
                continue
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                seen.add(url)
                saw_exhausted = True
                next_idx += 1
                _emit_checked(next_idx)
                continue
            bucket, body, reason, http_status, bytes_read = _fetch_candidate_with_fallbacks(
                candidate,
                getter,
                use_rich=use_rich,
                remaining_bytes=max(0, MAX_RUN_BYTES - run_bytes),
            )
            before_papers = len(paper_urls)
            run_bytes, live_mark, should_break = _commit_candidate(
                essay_id,
                candidate,
                bucket,
                body,
                state=state,
                attempts=attempts,
                paper_urls=paper_urls,
                fetched=fetched,
                run_bytes=run_bytes,
                moment=moment,
                now=now,
                live_mark=live_mark,
                reason=reason,
                http_status=http_status,
                bytes_read=bytes_read,
            )
            if len(paper_urls) > before_papers:
                saved_new_pdf = True
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                saw_exhausted = True
            if state.get("stop_reason") == "budget":
                break
            seen.add(url)
            next_idx += 1
            _emit_checked(next_idx)
            if should_break:
                break
        _mark_retries_if_all_exhausted(saw_exhausted)
        if next_idx < len(work):
            skipped.extend(item for item in work[next_idx:] if item["url"] not in paper_urls)
        return

    bound_root = bound_workspace_root()
    next_idx = 0
    saw_exhausted = False
    scheduled: set[int] = set()
    results: dict[int, _CandidateOutcome] = {}
    in_flight: dict[Future[_CandidateOutcome], tuple[int, str]] = {}
    busy_hosts: set[str] = set()
    buffered_bytes = 0
    max_buffered = workers * 2
    stopped_loop = False

    def _needs_fetch(idx: int) -> bool:
        url = work[idx]["url"]
        return url not in paper_urls and attempts.get(url, 0) < MAX_ATTEMPTS and _http_url(url)

    def _drain_ready() -> None:
        nonlocal next_idx, run_bytes, live_mark, buffered_bytes, stopped_loop
        nonlocal saw_exhausted, saved_new_pdf
        while next_idx < len(work):
            if (
                now is None
                and live_mark is not None
                and datetime.now(UTC) - live_mark > STUCK_AFTER
            ):
                state["stopped"] = True
                state["stop_reason"] = "idle"
                stopped_loop = True
                return
            candidate = work[next_idx]
            url = candidate["url"]
            if url in paper_urls:
                seen.add(url)
                next_idx += 1
                _emit_checked(next_idx)
                continue
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                seen.add(url)
                saw_exhausted = True
                next_idx += 1
                _emit_checked(next_idx)
                continue
            reason: str | None
            if not _http_url(url):
                bucket, body, reason, http_status, bytes_read = "empty", b"", "blocked-url", 0, 0
            else:
                if next_idx not in results:
                    return
                bucket, body, reason, http_status, bytes_read = results.pop(next_idx)
                buffered_bytes -= max(len(body), bytes_read)
            before_papers = len(paper_urls)
            run_bytes, live_mark, should_break = _commit_candidate(
                essay_id,
                candidate,
                bucket,
                body,
                state=state,
                attempts=attempts,
                paper_urls=paper_urls,
                fetched=fetched,
                run_bytes=run_bytes,
                moment=moment,
                now=now,
                live_mark=live_mark,
                reason=reason,
                http_status=http_status,
                bytes_read=bytes_read,
            )
            if len(paper_urls) > before_papers:
                saved_new_pdf = True
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                saw_exhausted = True
            if state.get("stop_reason") == "budget":
                stopped_loop = True
                return
            seen.add(url)
            next_idx += 1
            _emit_checked(next_idx)
            if should_break:
                stopped_loop = True
                return

    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            while not stopped_loop:
                _drain_ready()
                if stopped_loop or next_idx >= len(work):
                    break
                seen_hosts_in_scan: set[str] = set()
                for idx in range(next_idx, len(work)):
                    if len(in_flight) >= workers:
                        break
                    if idx in scheduled:
                        continue
                    if not _needs_fetch(idx):
                        continue
                    if idx > next_idx and (
                        len(results) >= max_buffered or run_bytes + buffered_bytes > MAX_RUN_BYTES
                    ):
                        break
                    candidate = work[idx]
                    url = candidate["url"]
                    host = _url_host(url)
                    if host in busy_hosts or host in seen_hosts_in_scan:
                        seen_hosts_in_scan.add(host)
                        continue
                    seen_hosts_in_scan.add(host)
                    scheduled.add(idx)
                    busy_hosts.add(host)
                    remaining = max(0, MAX_RUN_BYTES - (run_bytes + buffered_bytes))
                    future = pool.submit(
                        _call_in_context,
                        bound_root,
                        contextvars.copy_context(),
                        _fetch_candidate_with_fallbacks,
                        candidate,
                        getter,
                        use_rich=use_rich,
                        remaining_bytes=remaining,
                    )
                    in_flight[future] = (idx, host)
                if not in_flight:
                    break
                done, _pending = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                for future in done:
                    idx, host = in_flight.pop(future)
                    busy_hosts.discard(host)
                    outcome = future.result()
                    results[idx] = outcome
                    buffered_bytes += max(len(outcome[1]), outcome[4])
        finally:
            for future in in_flight:
                future.cancel()
    _mark_retries_if_all_exhausted(saw_exhausted)
    if next_idx < len(work):
        skipped.extend(item for item in work[next_idx:] if item["url"] not in paper_urls)


def run_downloads(
    essay_id: str,
    candidates: Sequence[Mapping[str, object]],
    *,
    fetch: Fetch | None = None,
    now: datetime | None = None,
    retry_known: bool = False,
) -> DownloadRunSummary | dict[str, object]:
    """Fetch each open copy once. Keep real PDFs. Classify the rest.

    A stopped path does not fetch the same addresses again. A new address
    can still be saved. retry_known fetches leftover addresses already
    stored, still stopping after 3 tries, and does not open a new look-up.
    """
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then try downloading sources again.",
        )

    blocked = guard_write_door(work_dir(essay_id), uploads_dir(essay_id))
    if blocked:
        return blocked
    moment = _clock(now)
    use_rich = fetch is None and fetch_url is _DEFAULT_FETCH_URL
    getter = fetch or fetch_url
    rows = _normalise_candidates(candidates)
    state = load_download_state(essay_id)
    state["papers"] = _live_papers(essay_id, state["papers"])
    fetched: list[str] = []
    skipped: list[DownloadCandidate] = []
    seen = set(state["seen_urls"])
    fresh = [item for item in rows if item["url"] not in seen]
    if retry_known:
        paper_urls = {item["url"] for item in state["papers"]}
        attempts = state["attempts"]
        pending = [
            item
            for item in rows
            if item["url"] not in paper_urls and attempts.get(item["url"], 0) < MAX_ATTEMPTS
        ]
        work = pending[:MAX_CANDIDATES_PER_RUN]
        skipped = [
            item
            for item in rows
            if item["url"] not in paper_urls and attempts.get(item["url"], 0) >= MAX_ATTEMPTS
        ]
        skipped.extend(pending[MAX_CANDIDATES_PER_RUN:])
        if state.get("started_at") is None:
            state["started_at"] = _stamp(moment)
        state["stopped"] = False
        state["stop_reason"] = None
        paper_urls = {item["url"] for item in state["papers"]}
        _run_work_loop(
            essay_id,
            work,
            getter=getter,
            state=state,
            seen=seen,
            attempts=attempts,
            paper_urls=paper_urls,
            fetched=fetched,
            skipped=skipped,
            moment=moment,
            now=now,
            initial_live_mark=moment,
            use_rich=use_rich,
        )
        state["seen_urls"] = sorted(seen)
        state["attempts"] = attempts
        return _finish_run(essay_id, state, fetched=fetched, skipped=skipped)
    if state.get("stopped") and not fresh:
        return _finish_run(essay_id, state, fetched=fetched, skipped=skipped)
    if state.get("stopped") and fresh:
        state["stopped"] = False
        state["stop_reason"] = None

    mark = _parse_time(state.get("last_useful_at")) or _parse_time(state.get("started_at"))
    idle = bool(mark and moment - mark > STUCK_AFTER)
    if idle and not fresh:
        state["stopped"] = True
        state["stop_reason"] = "idle"
        return _finish_run(essay_id, state, fetched=fetched, skipped=skipped)

    if state.get("started_at") is None:
        state["started_at"] = _stamp(moment)
    work = (fresh if idle else rows)[:MAX_CANDIDATES_PER_RUN]
    overflow = (fresh if idle else rows)[MAX_CANDIDATES_PER_RUN:]
    if idle:
        state["stopped"] = False
        state["stop_reason"] = None
        known = {item["url"] for item in state["papers"]} | {
            item["url"] for item in state["failures"]
        }
        skipped = [item for item in rows if item["url"] not in known and item not in work]
    skipped.extend(overflow)

    paper_urls = {item["url"] for item in state["papers"]}
    url_attempts: dict[str, int] = state["attempts"]
    _run_work_loop(
        essay_id,
        work,
        getter=getter,
        state=state,
        seen=seen,
        attempts=url_attempts,
        paper_urls=paper_urls,
        fetched=fetched,
        skipped=skipped,
        moment=moment,
        now=now,
        use_rich=use_rich,
    )

    state["seen_urls"] = sorted(seen)
    state["attempts"] = url_attempts
    return _finish_run(essay_id, state, fetched=fetched, skipped=skipped)


def _fetch_bucket(url: str, getter: Fetch) -> tuple[str, bytes]:
    if not _http_url(url):
        return "empty", b""
    try:
        with _host_lock(_url_host(url)):
            status, content_type, body = getter(url)
    except _FETCH_ERRORS:
        return "empty", b""
    return classify_download(status, content_type, body), body or b""


def _invoke_fetch(
    url: str,
    getter: Fetch,
    *,
    use_rich: bool,
    remaining_bytes: int | None = None,
) -> tuple[str, bytes, str, str | None, int]:
    if remaining_bytes is not None and remaining_bytes <= 0:
        return "empty", b"", url, "budget", 0
    if not _http_url(url):
        return "empty", b"", url, "blocked-url", 0
    try:
        with _host_lock(_url_host(url)):
            if use_rich:
                status, content_type, body, final_url, err_reason = _fetch_url_rich(
                    url, max_bytes=remaining_bytes
                )
            else:
                status, content_type, body = getter(url)
                final_url = url
                err_reason = None
    except _FETCH_ERRORS as exc:
        err_msg, err_status = _classify_fetch_error(exc)
        return "empty", b"", url, _scrub_reason(err_msg), err_status
    raw = body or b""
    code = int(status or 0)
    bucket = classify_download(code, content_type, raw)
    reason: str | None = err_reason
    if bucket != "paper" and reason is None and code >= 400:
        reason = f"http-{code}"
    return bucket, raw, final_url or url, _scrub_reason(reason), code


def _fetch_with_html_hop(
    url: str,
    getter: Fetch,
    *,
    use_rich: bool,
    attempted_urls: set[str],
    remaining_bytes: int,
) -> _CandidateOutcome:
    """Fetch one URL and, if it returns html-abstract, follow at most one citation_pdf_url hop."""
    if remaining_bytes <= 0:
        return "empty", b"", "budget", 0, 0
    attempted_urls.add(url)
    bucket, body, resolved_url, reason, http_status = _invoke_fetch(
        url, getter, use_rich=use_rich, remaining_bytes=remaining_bytes
    )
    total_bytes = len(body)
    if bucket == "paper" or bucket != "html-abstract" or total_bytes >= remaining_bytes:
        return bucket, body, reason, http_status, total_bytes
    pdf_link = extract_html_pdf_url(body, resolved_url)
    if not pdf_link or pdf_link in attempted_urls or not _http_url(pdf_link):
        return bucket, body, reason, http_status, total_bytes
    attempted_urls.add(pdf_link)
    hop_bucket, hop_body, _hop_url, hop_reason, hop_status = _invoke_fetch(
        pdf_link,
        getter,
        use_rich=use_rich,
        remaining_bytes=remaining_bytes - total_bytes,
    )
    total_bytes += len(hop_body)
    if hop_bucket == "paper":
        return hop_bucket, hop_body, None, hop_status, total_bytes
    if hop_reason == "blocked-url":
        return bucket, body, hop_reason, http_status, total_bytes
    return hop_bucket, hop_body, hop_reason or reason, hop_status or http_status, total_bytes


def _fetch_candidate_with_fallbacks(
    candidate: DownloadCandidate,
    getter: Fetch,
    *,
    use_rich: bool,
    remaining_bytes: int,
) -> _CandidateOutcome:
    """Fetch primary URL (+ single HTML PDF meta hop), then up to MAX_FALLBACK_URLS mirrors."""
    if remaining_bytes <= 0:
        return "empty", b"", "budget", 0, 0
    primary_url = candidate["url"]
    attempted_urls: set[str] = set()
    outcome = _fetch_with_html_hop(
        primary_url,
        getter,
        use_rich=use_rich,
        attempted_urls=attempted_urls,
        remaining_bytes=remaining_bytes,
    )
    bucket, body, reason, http_status, total_bytes = outcome
    if bucket == "paper" or total_bytes >= remaining_bytes:
        return outcome
    raw_fallbacks = candidate.get("fallback_urls") or ()
    fallbacks: list[str] = []
    for entry in raw_fallbacks:
        fb = web_address(entry)
        if fb and fb != primary_url and fb not in fallbacks:
            fallbacks.append(fb)
        if len(fallbacks) >= MAX_FALLBACK_URLS:
            break
    for fb_url in fallbacks:
        if total_bytes >= remaining_bytes:
            break
        if fb_url in attempted_urls:
            continue
        fb_bucket, fb_body, fb_reason, fb_status, fb_bytes = _fetch_with_html_hop(
            fb_url,
            getter,
            use_rich=use_rich,
            attempted_urls=attempted_urls,
            remaining_bytes=max(0, remaining_bytes - total_bytes),
        )
        total_bytes += fb_bytes
        if fb_bucket == "paper":
            return fb_bucket, fb_body, None, fb_status, total_bytes
        if reason is None and fb_reason is not None:
            reason = fb_reason
        if http_status == 0 and fb_status > 0:
            http_status = fb_status
    return bucket, body, reason, http_status, total_bytes


def _paper_row(candidate: DownloadCandidate, path: Path) -> SavedPaperRow:
    row: SavedPaperRow = {"url": candidate["url"], "path": relative(path), "bucket": "paper"}
    if candidate.get("doi"):
        row["doi"] = candidate["doi"]
    if candidate.get("title"):
        row["title"] = candidate["title"]
    return row


def _save_pdf(
    essay_id: str,
    candidate: DownloadCandidate,
    body: bytes,
    papers: Sequence[SavedPaperRow],
) -> SavedPaperRow | None:
    if not pdf_magic(body) or not _has_valid_pdf_structure(body):
        return None
    folder = uploads_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    clean_doi = canonical_doi(candidate.get("doi")) or None
    stem = pdf_stem(clean_doi, candidate["url"])
    existing = _matching_sibling_pdf(folder, stem, body)
    reused = existing is not None
    if existing is not None:
        path = existing
    else:
        taken = {
            item_path.name.casefold()
            for item_path in folder.iterdir()
            if (item_path.is_file() or item_path.is_symlink())
            and item_path.suffix.casefold() == ".pdf"
        }
        for item in papers:
            raw = item.get("path")
            if isinstance(raw, str) and raw:
                taken.add(raw.rsplit("/", 1)[-1].casefold())
        name = _pdf_name(clean_doi, candidate["url"], taken)
        path = folder / name

    if research_file(essay_id, str(path), save=True) is None:
        return None
    if not reused:
        replace_bytes(path, body)

    if len(body) > PART_LIMIT:
        chopped = chop_pdf(path)
        gaps = chopped.get("gaps") or []
        row = _paper_row(candidate, path)
        if gaps:
            row["read_gaps"] = gaps
        return row
    with path.open("rb") as handle:
        saved = handle.read(1024)
    if not pdf_magic(saved):
        if not reused:
            path.unlink(missing_ok=True)
        return None
    return _paper_row(candidate, path)


def leftover_addresses(
    essay_id: str,
    *,
    extra_candidates: Sequence[Mapping[str, Any]] | None = None,
    relevance_context: RelevanceContext | None = None,
) -> list[dict[str, str]]:
    """Free-alt addresses already stored for leftovers. Nothing is looked up."""

    state = load_download_state(essay_id)
    card = load_search_card(essay_id)

    saved_index = SavedPdfIndex.for_sequence(essay_id, state=state, card=card)
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    explicit_found: list[dict[str, str]] = []
    explicit_seen: set[str] = set()

    def add(
        url: object,
        *,
        target: list[dict[str, str]] | None = None,
        target_seen: set[str] | None = None,
        **meta: object,
    ) -> None:
        dest = found if target is None else target
        dest_seen = seen if target_seen is None else target_seen
        text = web_address(url)
        if not text or text in dest_seen:
            return
        row: dict[str, str] = {"url": text}
        for key, value in meta.items():
            if isinstance(value, str) and value.strip():
                row[key] = value.strip()
        if saved_index.matches(row):
            return
        dest_seen.add(text)
        dest.append(row)

    retracted_dois = retracted_dois_in_search_card(card)
    retracted_titles = retracted_titles_in_search_card(card)

    for item in state.get("failures") or []:
        if isinstance(item, dict) and not is_retracted_in_index(
            item, retracted_dois, retracted_titles
        ):
            add(item.get("url"), doi=item.get("doi"), title=item.get("title"))

    for bucket_name, hit in iter_search_card_bucket_hits(card):
        if is_retracted_in_index(hit, retracted_dois, retracted_titles):
            continue
        url_keys: tuple[str, ...] = (
            ("pdf_url", "oa_url", "open_access_url", "url")
            if bucket_name in {"crossref", "papers", "results"}
            else ("pdf_url", "oa_url", "open_access_url")
        )
        for url_key in url_keys:
            add(hit.get(url_key), doi=hit.get("doi"), title=hit.get("title"))
        raw_oa_urls = hit.get("oa_urls")
        if isinstance(raw_oa_urls, list):
            for mirror_url in raw_oa_urls:
                add(mirror_url, doi=hit.get("doi"), title=hit.get("title"))

    if extra_candidates:
        for item in extra_candidates:
            raw_item: object = item
            if not isinstance(raw_item, Mapping):
                continue
            if is_retracted_in_index(item, retracted_dois, retracted_titles):
                continue
            for url_key in ("pdf_url", "oa_url", "open_access_url", "url"):
                if relevance_context is None:
                    add(item.get(url_key), doi=item.get("doi"), title=item.get("title"))
                else:
                    add(
                        item.get(url_key),
                        target=explicit_found,
                        target_seen=explicit_seen,
                        doi=item.get("doi"),
                        title=item.get("title"),
                    )

    research = load_state(essay_id).get("research") or {}
    if isinstance(research, dict):
        for depth in ("summary", "full"):
            record = research.get(depth)
            if not isinstance(record, dict):
                continue
            for source in record.get("sources") or []:
                if isinstance(source, dict) and not is_retracted_in_index(
                    source, retracted_dois, retracted_titles
                ):
                    add(source.get("url"), doi=source.get("doi"), title=source.get("title"))

    if relevance_context is None:
        return without_keepers(essay_id, found)

    auto_kept = without_keepers(essay_id, found)
    explicit_kept = without_keepers(essay_id, explicit_found)

    enriched_auto = enrich_candidate_rows(card, auto_kept)
    ranked_auto = rank_and_filter_candidates(
        enriched_auto,
        relevance_context,
        dedupe_by_doi=True,
    )
    merged: list[dict[str, str]] = []
    merged_urls: set[str] = set()
    for row in explicit_kept:
        if row["url"] not in merged_urls:
            merged_urls.add(row["url"])
            merged.append(row)
    for row in ranked_auto:
        url = str(row.get("url") or "")
        if not url or url in merged_urls:
            continue
        merged_urls.add(url)
        clean_row: dict[str, str] = {"url": url}
        if isinstance(row.get("doi"), str) and row["doi"].strip():
            clean_row["doi"] = row["doi"].strip()
        if isinstance(row.get("title"), str) and row["title"].strip():
            clean_row["title"] = row["title"].strip()
        merged.append(clean_row)
    return merged


@guard_damaged_records
def download_leftovers(
    essay_id: str,
    step: str | None = None,
    *,
    fetch: Fetch | None = None,
    extra_candidates: Sequence[Mapping[str, Any]] | None = None,
    relevance_context: RelevanceContext | None = None,
) -> dict[str, object]:
    """Preview lists stored remaining addresses. Save fetches those addresses through ``fetch``."""
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to download remaining sources again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase
    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    rows = leftover_addresses(
        essay_id,
        extra_candidates=extra_candidates,
        relevance_context=relevance_context,
    )
    payload = {"essay_id": essay_id, "urls": [item["url"] for item in rows]}
    fingerprint = {"urls": payload["urls"]}
    body: dict[str, Any] = {
        "ok": True,
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "leftovers": rows,
        "lookup": False,
        "invent_forbid": True,
    }
    if not rows:
        body["next"] = say(
            "No leftover free-alternative address is already stored. Nothing was fetched."
        )
        if step == SAVE:
            body["ok"] = True
        return body
    if step == PREVIEW:
        body["digest"] = save_draft(essay_id, LEFTOVERS_TOOL, payload, fingerprint)
        body["next"] = say(
            "These leftover free alternatives were already found. "
            "Say yes to fetch them. No new look-up is opened."
        )
        return body
    ready = confirm_ready(essay_id, LEFTOVERS_TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["wrote"] = False
        return ready
    fetched = run_downloads(essay_id, rows, fetch=fetch, retry_known=True)
    body["downloads"] = fetched
    body["wrote"] = bool(fetched.get("wrote"))
    body["stored"] = True
    body["digest"] = ready["digest"]
    saved = fetched.get("papers") or []
    if saved:
        body["next"] = say(
            "Leftover free alternatives already found were fetched. Only a real PDF is kept."
        )
    else:
        body["next"] = say("The stored leftover addresses were fetched. No new PDF was saved.")
    consume_draft(essay_id, LEFTOVERS_TOOL, payload)
    return body


@guard_damaged_records
def essay_download_leftovers(
    essay_id: str,
    step: str | None = None,
    *,
    extra_candidates: Sequence[Mapping[str, Any]] | None = None,
    relevance_context: RelevanceContext | None = None,
) -> dict[str, object]:
    """Preview lists stored remaining addresses. Save fetches those addresses only."""
    return download_leftovers(
        essay_id,
        step,
        extra_candidates=extra_candidates,
        relevance_context=relevance_context,
    )
