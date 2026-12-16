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
in essay_writer.citations.cite_open, not a cut that drops the tail of the file. The fetch
itself goes through safe_url with a 25MiB cap; an over-cap body, a private
host, or a bad redirect is an empty download, never a truncated paper.
"""

from __future__ import annotations

import contextvars
import hashlib
import http.client
import re
import threading
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypedDict

from essay_writer.citations.cite_open import PART_LIMIT, chop_pdf, pdf_magic, readable_pdf
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    rank_and_filter_candidates,
)
from essay_writer.research import safe_url
from essay_writer.research.download_state import (
    BUCKET_LABELS,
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
from essay_writer.research.search_state import load_search_card
from essay_writer.research.sources import canonical_doi, is_retracted_source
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


class _GapOnlySave(TypedDict):
    gap_only: Literal[True]
    path: str
    read_gaps: list[dict[str, object]]
    bytes_leave_machine: bool


STUCK_AFTER = timedelta(minutes=10)
MAX_ATTEMPTS = 3
MAX_PAPER_BYTES = 25 * 1024 * 1024
PAPER_TIMEOUT = 20.0
MAX_CANDIDATES_PER_RUN = 60
MAX_RUN_BYTES = 250 * 1024 * 1024
MAX_DOWNLOAD_WORKERS = 4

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
_PAYWALL_MARKERS = (
    "paywall",
    "subscribe to",
    "subscription required",
    "purchase this article",
    "buy this article",
    "rent this article",
    "sign in to download",
    "log in to access",
)
BUCKET_LABELS = BUCKET_LABELS


def content_type_base(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    return value.split(";", 1)[0].strip().casefold()


def _looks_like_html(body: bytes) -> bool:
    sample = body[:4096].lstrip().lower()
    if sample.startswith((b"<!doctype html", b"<html", b"<head", b"<body")):
        return True
    return b"<html" in sample[:800] or b"<!doctype html" in sample[:800]


def _paywall_text(body: bytes) -> bool:
    text = body[:8192].decode("utf-8", errors="ignore").casefold()
    return any(marker in text for marker in _PAYWALL_MARKERS)


def classify_download(status: int, content_type: str | None, body: bytes) -> str:
    """Return paper, html-abstract, 404, paywall, empty, or not-pdf.

    A paper requires PDF magic and a content-type that is not HTML. HTML
    served as application/pdf is an HTML abstract page.
    """
    code = int(status or 0)
    raw = body or b""
    kind = content_type_base(content_type)
    if code in {404, 410}:
        return "404"
    if code in {401, 402, 403}:
        return "paywall"
    if not raw.strip():
        return "empty"
    pdf_type = kind in _PDF_TYPES or kind == ""
    has_pdf_structure = b"%%EOF" in raw or b"endobj" in raw or b"/Type" in raw[:8192]
    # A %PDF- prefix on an HTML or plain-text paywall stub is not a saved PDF;
    # a real structured PDF with %PDF- magic is a paper even if its title mentions paywalls.
    if (
        pdf_magic(raw)
        and kind not in _HTML_TYPES
        and pdf_type
        and not _looks_like_html(raw)
        and (has_pdf_structure or not _paywall_text(raw))
    ):
        return "paper"
    if _paywall_text(raw):
        return "paywall"
    if (
        kind in _HTML_TYPES
        or _looks_like_html(raw)
        or (kind in _PDF_TYPES and _looks_like_html(raw))
    ):
        return "html-abstract"
    return "not-pdf"


def fetch_url(url: str) -> tuple[int, str | None, bytes]:
    """GET one address. Network failure or a blocked URL is an empty download.

    The address goes through safe_url, so a private host, a bad redirect, or a
    body over the paper cap is an empty download rather than an exception.
    """
    try:
        with safe_url.open_url(
            url,
            timeout=PAPER_TIMEOUT,
            max_bytes=MAX_PAPER_BYTES,
            max_attempts=1,
            headers={"User-Agent": "essay-writer"},
        ) as response:
            header = response.headers.get("Content-Type") if response.headers is not None else None
            return int(response.status or 200), header, response.read()
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
    ):
        return 0, None, b""
    return 0, None, b""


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


def _failure_row(candidate: DownloadCandidate, bucket: str, attempts: int) -> DownloadFailureRow:
    row: DownloadFailureRow = {"url": candidate["url"], "bucket": bucket, "attempts": attempts}
    if candidate.get("doi"):
        row["doi"] = candidate["doi"]
    if candidate.get("title"):
        row["title"] = candidate["title"]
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
                or int(failure.get("attempts", 0)) >= int(existing.get("attempts", 0))
            ):
                failures_by_url[url] = failure
    merged_failures = list(failures_by_url.values())

    disk_attempts = disk.get("attempts") or {}
    local_attempts = local.get("attempts") or {}
    merged_attempts: dict[str, int] = {
        url: max(int(disk_attempts.get(url, 0)), int(local_attempts.get(url, 0)))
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
) -> tuple[int, datetime | None, bool]:
    """Apply one fetched candidate to state in deterministic input order."""
    url = candidate["url"]
    fetched.append(url)
    run_bytes += len(body)
    if run_bytes > MAX_RUN_BYTES:
        state["stopped"] = True
        state["stop_reason"] = "budget"
        return run_bytes, live_mark, True
    if bucket == "paper":
        saved = _save_pdf(essay_id, candidate, body, state["papers"])
        if saved is None:
            attempts[url] = attempts.get(url, 0) + 1
            _upsert_failure(state["failures"], _failure_row(candidate, "empty", attempts[url]))
        elif "gap_only" in saved:
            attempts[url] = attempts.get(url, 0) + 1
            row = _failure_row(candidate, "read-gap", attempts[url])
            if isinstance(saved.get("path"), str) and saved["path"]:
                row["path"] = saved["path"]
            gaps = saved.get("read_gaps")
            if isinstance(gaps, list) and gaps:
                row["read_gaps"] = gaps
            _upsert_failure(state["failures"], row)
        else:
            state["failures"] = [item for item in state["failures"] if item.get("url") != url]
            state["papers"].append(saved)
            paper_urls.add(url)
            stamp_now = moment if now is not None else datetime.now(UTC)
            live_mark = stamp_now
            state["last_useful_at"] = _stamp(stamp_now)
        if attempts.get(url, 0) >= MAX_ATTEMPTS:
            state["stopped"] = True
            state["stop_reason"] = "retries"
            return run_bytes, live_mark, True
        return run_bytes, live_mark, False
    attempts[url] = attempts.get(url, 0) + 1
    _upsert_failure(state["failures"], _failure_row(candidate, bucket, attempts[url]))
    if attempts[url] >= MAX_ATTEMPTS:
        state["stopped"] = True
        state["stop_reason"] = "retries"
        return run_bytes, live_mark, True
    return run_bytes, live_mark, False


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
) -> None:
    """Fetch across distinct hosts with per-host serialization and deterministic commits."""
    live_mark = (
        initial_live_mark
        if initial_live_mark is not None
        else (_parse_time(state.get("last_useful_at")) or _parse_time(state.get("started_at")))
    )
    run_bytes = 0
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
                continue
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                seen.add(url)
                state["stopped"] = True
                state["stop_reason"] = "retries"
                next_idx += 1
                continue
            bucket, body = _fetch_bucket(url, getter)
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
            )
            if state.get("stop_reason") == "budget":
                break
            seen.add(url)
            next_idx += 1
            if should_break:
                break
        if next_idx < len(work):
            skipped.extend(item for item in work[next_idx:] if item["url"] not in paper_urls)
        return

    bound_root = bound_workspace_root()
    next_idx = 0
    scheduled: set[int] = set()
    results: dict[int, tuple[str, bytes]] = {}
    in_flight: dict[Future[tuple[str, bytes]], tuple[int, str]] = {}
    busy_hosts: set[str] = set()
    buffered_bytes = 0
    max_buffered = workers * 2
    stopped_loop = False

    def _needs_fetch(idx: int) -> bool:
        url = work[idx]["url"]
        return url not in paper_urls and attempts.get(url, 0) < MAX_ATTEMPTS and _http_url(url)

    def _drain_ready() -> None:
        nonlocal next_idx, run_bytes, live_mark, buffered_bytes, stopped_loop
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
                continue
            if attempts.get(url, 0) >= MAX_ATTEMPTS:
                seen.add(url)
                state["stopped"] = True
                state["stop_reason"] = "retries"
                next_idx += 1
                continue
            if not _http_url(url):
                run_bytes, live_mark, should_break = _commit_candidate(
                    essay_id,
                    candidate,
                    "empty",
                    b"",
                    state=state,
                    attempts=attempts,
                    paper_urls=paper_urls,
                    fetched=fetched,
                    run_bytes=run_bytes,
                    moment=moment,
                    now=now,
                    live_mark=live_mark,
                )
                if state.get("stop_reason") == "budget":
                    stopped_loop = True
                    return
                seen.add(url)
                next_idx += 1
                if should_break:
                    stopped_loop = True
                    return
                continue
            if next_idx not in results:
                return
            bucket, body = results.pop(next_idx)
            buffered_bytes -= len(body)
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
            )
            if state.get("stop_reason") == "budget":
                stopped_loop = True
                return
            seen.add(url)
            next_idx += 1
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
                        url_s = work[idx]["url"]
                        if attempts.get(url_s, 0) + 1 >= MAX_ATTEMPTS and (
                            idx not in results or results[idx][0] != "paper"
                        ):
                            break
                        continue
                    if not _needs_fetch(idx):
                        continue
                    if idx > next_idx and (
                        len(results) >= max_buffered or run_bytes + buffered_bytes > MAX_RUN_BYTES
                    ):
                        break
                    url = work[idx]["url"]
                    host = _url_host(url)
                    if host in busy_hosts or host in seen_hosts_in_scan:
                        seen_hosts_in_scan.add(host)
                        continue
                    seen_hosts_in_scan.add(host)
                    scheduled.add(idx)
                    busy_hosts.add(host)
                    future = pool.submit(
                        _call_in_context,
                        bound_root,
                        contextvars.copy_context(),
                        _fetch_bucket,
                        url,
                        getter,
                    )
                    in_flight[future] = (idx, host)
                    if attempts.get(url, 0) + 1 >= MAX_ATTEMPTS:
                        break
                if not in_flight:
                    break
                done, _pending = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                for future in done:
                    idx, host = in_flight.pop(future)
                    busy_hosts.discard(host)
                    bucket, body = future.result()
                    results[idx] = (bucket, body)
                    buffered_bytes += len(body)
        finally:
            for future in in_flight:
                future.cancel()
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
) -> SavedPaperRow | _GapOnlySave | None:
    if not pdf_magic(body):
        return None
    folder = uploads_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    stem = pdf_stem(candidate.get("doi"), candidate["url"])
    existing = _matching_sibling_pdf(folder, stem, body)
    reused = existing is not None
    if existing is not None:
        path = existing
    else:
        taken = {
            item_path.name.casefold()
            for item_path in folder.iterdir()
            if item_path.is_file() and item_path.suffix.casefold() == ".pdf"
        }
        for item in papers:
            raw = item.get("path")
            if isinstance(raw, str) and raw:
                taken.add(raw.rsplit("/", 1)[-1].casefold())
        name = _pdf_name(candidate.get("doi"), candidate["url"], taken)
        path = folder / name

    if research_file(essay_id, str(path), save=True) is None:
        return None
    if not reused:
        replace_bytes(path, body)

    if not readable_pdf(body) or len(body) > PART_LIMIT:
        chopped = chop_pdf(path)
        gaps = chopped.get("gaps") or []
        readable_parts = chopped.get("parts") or []
        if readable_pdf(body) and len(body) > PART_LIMIT:
            row = _paper_row(candidate, path)
            if gaps:
                row["read_gaps"] = gaps
            return row
        if readable_parts:
            first = readable_parts[0]
            part_path = first.get("path")
            if isinstance(part_path, str):
                row = _paper_row(candidate, Path(part_path))
                if gaps:
                    row["read_gaps"] = gaps
                return row
        return {
            "gap_only": True,
            "path": relative(path),
            "read_gaps": gaps,
            "bytes_leave_machine": False,
        }
    with path.open("rb") as handle:
        saved = handle.read(1024)
    if not pdf_magic(saved):
        path.unlink(missing_ok=True)
        return None
    return _paper_row(candidate, path)


def _enrich_leftovers_from_card(
    card: Mapping[str, Any],
    rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    by_doi: dict[str, Mapping[str, Any]] = {}
    by_url: dict[str, Mapping[str, Any]] = {}
    pdf_urls: set[str] = set()
    oa_urls: set[str] = set()

    for bucket_name in ("openalex", "crossref", "consensus", "papers", "results"):
        bucket = card.get(bucket_name)
        items: Sequence[Any]
        if isinstance(bucket, Mapping):
            raw_items = bucket.get("hits") or bucket.get("items") or bucket.get("results") or ()
            items = (
                raw_items
                if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes))
                else ()
            )
        elif isinstance(bucket, Sequence) and not isinstance(bucket, (str, bytes)):
            items = bucket
        else:
            items = ()
        for hit in items:
            if not isinstance(hit, Mapping) or is_retracted_source(hit):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            if doi_key and doi_key not in by_doi:
                by_doi[doi_key] = hit
            pdf_url = web_address(hit.get("pdf_url"))
            if pdf_url:
                pdf_urls.add(pdf_url)
                by_url.setdefault(pdf_url, hit)
            for oa_key in ("oa_url", "open_access_url"):
                oa_url = web_address(hit.get(oa_key))
                if oa_url:
                    oa_urls.add(oa_url)
                    by_url.setdefault(oa_url, hit)
            raw_url = web_address(hit.get("url"))
            if raw_url:
                by_url.setdefault(raw_url, hit)

    enriched: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = dict(row)
        doi_key = canonical_doi(row.get("doi"))
        row_url = row.get("url", "")
        hit = by_doi.get(doi_key) if doi_key else None
        if hit is None and row_url:
            hit = by_url.get(row_url)
        if hit is not None:
            for field in ("abstract", "primary_topic", "cited_by_count"):
                if field in hit and field not in item:
                    item[field] = hit[field]
            if not item.get("title") and isinstance(hit.get("title"), str) and hit["title"].strip():
                item["title"] = hit["title"].strip()
        hit_pdf_url = web_address(hit.get("pdf_url")) if hit is not None else None
        hit_oa_url = (
            (web_address(hit.get("oa_url")) or web_address(hit.get("open_access_url")))
            if hit is not None
            else None
        )
        if row_url:
            if row_url == hit_pdf_url or row_url in pdf_urls:
                item["pdf_url"] = row_url
            elif row_url == hit_oa_url or row_url in oa_urls:
                item.pop("pdf_url", None)
                item["oa_url"] = row_url
        else:
            if hit_pdf_url:
                item["pdf_url"] = hit_pdf_url
            elif hit_oa_url:
                item["oa_url"] = hit_oa_url
        enriched.append(item)
    return enriched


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

    retracted_dois: set[str] = set()
    for bucket_name in ("openalex", "crossref", "consensus", "papers", "results", "unpaywall"):
        bucket = card.get(bucket_name)
        b_items: Sequence[Any] = ()
        if isinstance(bucket, Mapping):
            raw_b = bucket.get("hits") or bucket.get("items") or bucket.get("results") or ()
            if isinstance(raw_b, Sequence) and not isinstance(raw_b, (str, bytes)):
                b_items = raw_b
        elif isinstance(bucket, Sequence) and not isinstance(bucket, (str, bytes)):
            b_items = bucket
        for hit in b_items:
            if isinstance(hit, Mapping) and is_retracted_source(hit):
                r_doi = canonical_doi(hit.get("doi"))
                if r_doi:
                    retracted_dois.add(r_doi)

    for item in state.get("failures") or []:
        if isinstance(item, dict) and not is_retracted_source(item):
            item_doi = canonical_doi(item.get("doi"))
            if not (item_doi and item_doi in retracted_dois):
                add(item.get("url"), doi=item.get("doi"), title=item.get("title"))
    for item in card.get("unpaywall") or []:
        if isinstance(item, dict) and not is_retracted_source(item):
            item_doi = canonical_doi(item.get("doi"))
            if not (item_doi and item_doi in retracted_dois):
                add(item.get("oa_url"), doi=item.get("doi"))

    for bucket_name in ("openalex", "crossref", "consensus", "papers", "results"):
        bucket = card.get(bucket_name)
        items: Sequence[Any]
        if isinstance(bucket, Mapping):
            raw_items = bucket.get("hits") or bucket.get("items") or bucket.get("results") or ()
            items = (
                raw_items
                if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes))
                else ()
            )
        elif isinstance(bucket, Sequence) and not isinstance(bucket, (str, bytes)):
            items = bucket
        else:
            items = ()
        url_keys = (
            ("pdf_url", "oa_url", "open_access_url")
            if bucket_name in {"openalex", "consensus"}
            else ("pdf_url", "oa_url", "open_access_url", "url")
        )
        for hit in items:
            if not isinstance(hit, Mapping):
                continue
            if is_retracted_source(hit):
                continue
            hit_doi = canonical_doi(hit.get("doi"))
            if hit_doi and hit_doi in retracted_dois:
                continue
            for url_key in url_keys:
                add(hit.get(url_key), doi=hit.get("doi"), title=hit.get("title"))

    if extra_candidates:
        for item in extra_candidates:
            if not isinstance(item, Mapping):
                continue
            if is_retracted_source(item):
                continue
            item_doi = canonical_doi(item.get("doi"))
            if item_doi and item_doi in retracted_dois:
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
                if isinstance(source, dict) and not is_retracted_source(source):
                    src_doi = canonical_doi(source.get("doi"))
                    if not (src_doi and src_doi in retracted_dois):
                        add(source.get("url"), doi=source.get("doi"), title=source.get("title"))

    if relevance_context is None:
        return without_keepers(essay_id, found)

    auto_kept = without_keepers(essay_id, found)
    explicit_kept = without_keepers(essay_id, explicit_found)

    enriched_auto = _enrich_leftovers_from_card(card, auto_kept)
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
