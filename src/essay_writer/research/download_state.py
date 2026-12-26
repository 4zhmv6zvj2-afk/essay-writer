"""Shared open-copy download state, canonical saved-PDF matching, and chat links cards."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Required, TypedDict, cast

from essay_writer.research.sources import (
    TOKEN_MIN,
    canonical_doi,
    doi_matches_text_bounded,
    slug,
    token_overlap,
)
from essay_writer.student_voice import say
from essay_writer.workspace.durable import file_lock, replace_text
from essay_writer.workspace.paths import is_link, uploads_dir, work_dir

STATE_NAME = "download-run.json"
_STATE_LOCK = "download-run.json.lock"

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

_COLLISION_SUFFIX = re.compile(r"-\d+$")


class DownloadCandidate(TypedDict, total=False):
    """Normalized open-copy download candidate."""

    url: Required[str]
    doi: str
    title: str
    fallback_urls: list[str]


class SavedPaperRow(TypedDict, total=False):
    """Saved PDF record stored in download-run.json and download run summaries."""

    url: Required[str]
    path: Required[str]
    bucket: Required[str]
    doi: str
    title: str
    read_gaps: list[dict[str, object]]


class DownloadFailureRow(TypedDict, total=False):
    """Classified failed download record stored in download-run.json."""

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
    """Persisted open-copy download state in download-run.json.

    ``failures`` and ``papers`` hold ``DownloadFailureRow`` and ``SavedPaperRow``
    entries; they stay ``list[Any]`` on the persisted record so callers passing
    them to untyped dict helpers remain compatible.
    """

    attempts: dict[str, int]
    seen_urls: list[str]
    failures: list[Any]
    papers: list[Any]
    started_at: str | None
    last_useful_at: str | None
    stopped: bool
    stop_reason: str | None


class DownloadRunSummary(TypedDict):
    """Result returned by run_downloads when a run completes without refusal."""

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


def empty_download_state() -> DownloadStateRecord:
    """Initial empty open-copy download tracking state."""
    return {
        "attempts": {},
        "seen_urls": [],
        "failures": [],
        "papers": [],
        "started_at": None,
        "last_useful_at": None,
        "stopped": False,
        "stop_reason": None,
    }


def download_state_path(essay_id: str) -> Path:
    """Path to the sequence's download-run.json state file."""
    return work_dir(essay_id) / STATE_NAME


@contextmanager
def download_state_lock(essay_id: str) -> Iterator[None]:
    """Exclusive cross-process lock for this sequence's download-run.json."""
    with file_lock(download_state_path(essay_id).with_name(_STATE_LOCK)):
        yield


def load_download_state(
    essay_id: str | None = None,
    *,
    folder: Path | None = None,
) -> DownloadStateRecord:
    """Load open-copy download state for a sequence or folder, returning defaults on missing or invalid JSON."""
    if folder is not None:
        path = folder / STATE_NAME
    elif essay_id is not None:
        path = download_state_path(essay_id)
    else:
        return empty_download_state()
    state = empty_download_state()
    if not path.is_file():
        return state
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return state
    if not isinstance(data, dict):
        return state
    attempts = data.get("attempts")
    if isinstance(attempts, dict):
        state["attempts"] = {
            str(key): int(value)
            for key, value in attempts.items()
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0
        }
    seen = data.get("seen_urls")
    if isinstance(seen, list):
        state["seen_urls"] = [item for item in seen if isinstance(item, str)]
    failures = data.get("failures")
    if isinstance(failures, list):
        clean_failures: list[DownloadFailureRow] = []
        for item in failures:
            if not isinstance(item, dict):
                continue
            raw_url = item.get("url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                continue
            cleaned = dict(item)
            raw_attempts = cleaned.get("attempts", 0)
            if isinstance(raw_attempts, bool) or not isinstance(raw_attempts, int):
                cleaned["attempts"] = 0
            elif raw_attempts < 0:
                cleaned["attempts"] = 0
            clean_failures.append(cast(DownloadFailureRow, cleaned))
        state["failures"] = clean_failures
    papers = data.get("papers")
    if isinstance(papers, list):
        state["papers"] = [
            cast(SavedPaperRow, item)
            for item in papers
            if isinstance(item, dict)
            and isinstance(item.get("url"), str)
            and bool(item["url"].strip())
        ]
    started_at = data.get("started_at")
    if isinstance(started_at, str):
        state["started_at"] = started_at
    last_useful_at = data.get("last_useful_at")
    if isinstance(last_useful_at, str):
        state["last_useful_at"] = last_useful_at
    state["stopped"] = bool(data.get("stopped"))
    reason = data.get("stop_reason")
    if reason in {"retries", "idle", "budget"}:
        state["stop_reason"] = reason
    return state


def save_download_state(essay_id: str, state: DownloadStateRecord) -> None:
    """Persist open-copy download state to the sequence folder under repo write guards."""
    path = download_state_path(essay_id)
    if is_link(path):
        return
    with download_state_lock(essay_id):
        if is_link(path):
            return
        replace_text(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n", mkdir=True)


def http_url(url: str) -> bool:
    """True when a URL uses HTTP or HTTPS with a non-empty host."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def bucket_label(bucket: str) -> str:
    """Human-readable label for a download failure or leftover bucket."""
    return BUCKET_LABELS.get(bucket, bucket)


def cite_text(item: Mapping[str, object]) -> str:
    """Best display string for a candidate download row."""
    for key in ("doi", "title", "url"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Untitled download"


def web_address(value: object) -> str:
    """Return a clean HTTP/HTTPS URL string or empty string."""
    if not isinstance(value, str):
        return ""
    token = value.strip()
    if http_url(token):
        return token
    return ""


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
    """Best direct HTTP URL on a download row, falling back to its doi.org link."""
    direct = web_address(item.get("url"))
    if direct:
        return direct
    return doi_url(item.get("doi"))


def pdf_stem(doi: str | None, url: str) -> str:
    """Canonical filename stem (without ``.pdf``) for a downloaded open-copy PDF."""
    canon_doi = canonical_doi(doi) if isinstance(doi, str) else ""
    stem = canon_doi or (doi.strip() if isinstance(doi, str) and doi.strip() else "") or url
    stem = re.sub(r"^https?://", "", stem, flags=re.IGNORECASE)
    return re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:80] or "download"


def _base_pdf_stem(filename: str) -> str:
    stem = Path(filename.replace("\\", "/")).stem.casefold()
    return _COLLISION_SUFFIX.sub("", stem)


_GENERIC_PDF_FILENAMES = frozenset(
    {
        "article.pdf",
        "download.pdf",
        "document.pdf",
        "file.pdf",
        "fulltext.pdf",
        "index.pdf",
        "main.pdf",
        "manuscript.pdf",
        "paper.pdf",
        "pdf.pdf",
        "report.pdf",
        "viewcontent.pdf",
    }
)


def _url_pdf_filename(url: str) -> str:
    try:
        raw_path = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    except ValueError:
        return ""
    name = raw_path.rsplit("/", 1)[-1].strip().casefold()
    if name.endswith(".pdf") and name not in _GENERIC_PDF_FILENAMES:
        return name
    return ""


def pdf_matches_row(pdf: Path, row: Mapping[str, object]) -> bool:
    """True when a PDF filename stem matches a source's doi, title, url, or id slug."""
    if pdf.name.casefold() in _GENERIC_PDF_FILENAMES:
        return False
    stem = slug(pdf.stem)
    if len(stem) < TOKEN_MIN:
        return False
    base_stem_raw = _base_pdf_stem(pdf.name)
    base_slug = slug(base_stem_raw)
    raw_doi = row.get("doi")
    if isinstance(raw_doi, str) and raw_doi.strip():
        canon = canonical_doi(raw_doi)
        if canon:
            canon_slug = slug(canon)
            if len(canon_slug) >= TOKEN_MIN and (
                stem == canon_slug
                or base_slug == canon_slug
                or doi_matches_text_bounded(canon, pdf.stem)
            ):
                return True
        else:
            token = slug(raw_doi)
            if len(token) >= TOKEN_MIN and (stem == token or base_slug == token):
                return True
    raw_id = row.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        id_doi = canonical_doi(raw_id) if raw_id.strip().casefold().startswith("doi:") else ""
        if id_doi:
            id_slug = slug(id_doi)
            if len(id_slug) >= TOKEN_MIN and (
                stem == id_slug
                or base_slug == id_slug
                or doi_matches_text_bounded(id_doi, pdf.stem)
            ):
                return True
        else:
            token = slug(raw_id)
            if len(token) >= TOKEN_MIN and (stem == token or base_slug == token):
                return True
    for key in ("title", "url"):
        token = slug(row.get(key))
        if len(token) < TOKEN_MIN:
            continue
        if stem == token or token in stem:
            return True
        if stem in token and len(stem) >= 12 and (len(stem) / len(token)) >= 0.45:
            return True
    return False


class SavedPdfIndex:
    """Canonical matcher for PDFs already saved on disk or recorded in download state."""

    def __init__(
        self,
        saved_pdfs: Sequence[Path] = (),
        papers: Sequence[Mapping[str, object]] | None = None,
    ) -> None:
        self._papers: tuple[Mapping[str, object], ...] = tuple(
            item for item in (papers or ()) if isinstance(item, Mapping)
        )
        pdfs: list[Path] = list(saved_pdfs)
        urls: set[str] = set()
        dois: set[str] = set()
        filenames: set[str] = {path.name.casefold() for path in saved_pdfs if path.name}
        pdf_known_dois: dict[str, str] = {}

        for item in self._papers:
            for key in ("url", "oa_url", "pdf_url"):
                raw_url = web_address(item.get(key))
                if raw_url:
                    urls.add(raw_url)
            doi_key = canonical_doi(item.get("doi"))
            if doi_key:
                dois.add(doi_key)
            for key in ("path", "locator"):
                raw_path = item.get(key)
                if isinstance(raw_path, str) and raw_path.strip().casefold().endswith(".pdf"):
                    pdf_path = Path(raw_path.strip().replace("\\", "/"))
                    pdfs.append(pdf_path)
                    if pdf_path.name:
                        folded_name = pdf_path.name.casefold()
                        filenames.add(folded_name)
                        if doi_key:
                            pdf_known_dois[folded_name] = doi_key

        self._pdfs: tuple[Path, ...] = tuple(pdfs)
        self._pdf_known_dois: dict[str, str] = pdf_known_dois
        self._urls: frozenset[str] = frozenset(urls)
        self._dois: frozenset[str] = frozenset(dois)
        self._filenames: frozenset[str] = frozenset(filenames)
        self._base_stems: frozenset[str] = frozenset(
            _base_pdf_stem(name) for name in filenames if name
        )

    @classmethod
    def for_sequence(
        cls,
        essay_id: str,
        *,
        state: Mapping[str, object] | None = None,
        card: Mapping[str, object] | None = None,
    ) -> SavedPdfIndex:
        """Build an index from download-run state, optional search card, and uploads/ PDFs."""
        loaded_state: Mapping[str, object] = (
            load_download_state(essay_id) if state is None else state
        )
        paper_rows: list[Mapping[str, object]] = []
        raw_papers = loaded_state.get("papers")
        if isinstance(raw_papers, list):
            paper_rows.extend(item for item in raw_papers if isinstance(item, Mapping))
        if isinstance(card, Mapping):
            downloads_block = card.get("downloads")
            if isinstance(downloads_block, Mapping):
                card_papers = downloads_block.get("papers")
                if isinstance(card_papers, list):
                    paper_rows.extend(item for item in card_papers if isinstance(item, Mapping))
            pdf_files = card.get("pdf_files")
            if isinstance(pdf_files, list):
                paper_rows.extend(item for item in pdf_files if isinstance(item, Mapping))

        good_paper_names: set[str] = set()
        for item in paper_rows:
            for key in ("path", "locator"):
                raw_path = item.get(key)
                if isinstance(raw_path, str) and raw_path.strip():
                    good_paper_names.add(Path(raw_path.strip().replace("\\", "/")).name.casefold())

        gap_failed_names: set[str] = set()
        gap_failed_stems: set[str] = set()
        raw_failures = loaded_state.get("failures")
        if isinstance(raw_failures, list):
            for fail in raw_failures:
                if not isinstance(fail, Mapping) or fail.get("bucket") != "read-gap":
                    continue
                fail_path = fail.get("path")
                if isinstance(fail_path, str) and fail_path.strip():
                    gap_failed_names.add(Path(fail_path.strip().replace("\\", "/")).name.casefold())
                f_doi = canonical_doi(fail.get("doi"))
                f_url = web_address(fail.get("url"))
                if f_doi or f_url:
                    gap_failed_stems.add(pdf_stem(f_doi or None, f_url).casefold())

        saved_pdfs: list[Path] = []
        folder = uploads_dir(essay_id)
        if folder.is_dir():
            for pdf_path in folder.glob("*.pdf"):
                if not pdf_path.is_file():
                    continue
                folded_name = pdf_path.name.casefold()
                if folded_name not in good_paper_names and (
                    folded_name in gap_failed_names
                    or _base_pdf_stem(folded_name) in gap_failed_stems
                ):
                    continue
                saved_pdfs.append(pdf_path)
        return cls(saved_pdfs, paper_rows)

    def matches(self, record: Mapping[str, object]) -> bool:
        """True when ``record`` already matches a saved PDF by URL, DOI, filename, stem, or tokens."""
        candidate_urls: list[str] = []
        for key in ("url", "oa_url", "pdf_url"):
            raw_url = web_address(record.get(key))
            if raw_url:
                if raw_url in self._urls:
                    return True
                candidate_urls.append(raw_url)
        url_text = candidate_urls[0] if candidate_urls else ""

        doi_key = canonical_doi(record.get("doi")) or (canonical_doi(url_text) if url_text else "")
        if doi_key and doi_key in self._dois:
            return True

        for key in ("locator", "path"):
            raw_path = record.get(key)
            if isinstance(raw_path, str) and raw_path.strip().casefold().endswith(".pdf"):
                name = Path(raw_path.strip().replace("\\", "/")).name.casefold()
                if name in self._filenames:
                    return True

        if doi_key or url_text:
            candidate_stem = pdf_stem(doi_key or None, url_text).casefold()
            if f"{candidate_stem}.pdf" in self._filenames or candidate_stem in self._base_stems:
                return True

        for raw_url in candidate_urls:
            url_name = _url_pdf_filename(raw_url)
            if url_name and (
                url_name in self._filenames or _base_pdf_stem(url_name) in self._base_stems
            ):
                return True

        for path in self._pdfs:
            known_doi = self._pdf_known_dois.get(path.name.casefold())
            if doi_key and known_doi and known_doi != doi_key:
                continue
            if pdf_matches_row(path, record):
                return True
        for paper in self._papers:
            paper_doi = canonical_doi(paper.get("doi"))
            if doi_key and paper_doi and paper_doi != doi_key:
                continue
            if token_overlap(record, paper):
                return True
        return False


def record_is_opened(
    record: Mapping[str, object],
    saved_pdfs: Sequence[Path],
    papers: Sequence[Mapping[str, object]] | None = None,
) -> bool:
    """True when this row already has a saved PDF. Filename or the same doi, title, or URL."""
    return SavedPdfIndex(saved_pdfs, papers).matches(record)


def partition_download_list[
    FailureT: Mapping[str, object],
    SkippedT: Mapping[str, object],
    LeftoverT: Mapping[str, object],
](
    failures: Sequence[FailureT],
    skipped: Sequence[SkippedT],
    leftovers: Sequence[LeftoverT] | None = None,
    opened: Sequence[Mapping[str, object]] | None = None,
    pdfs: Sequence[Path] | None = None,
) -> tuple[list[LeftoverT], list[FailureT], list[SkippedT]]:
    """Cannot-open rows only. A saved PDF is not a leftover."""
    index = SavedPdfIndex(pdfs or (), opened)

    def keep(item: Mapping[str, object]) -> bool:
        return not index.matches(item)

    failed: list[FailureT] = [item for item in failures if isinstance(item, dict) and keep(item)]
    held: list[SkippedT] = [item for item in skipped if isinstance(item, dict) and keep(item)]
    blocked: list[Mapping[str, object]] = [*failed, *held]
    waiting: list[LeftoverT] = [
        item
        for item in (leftovers or [])
        if isinstance(item, dict)
        and keep(item)
        and not any(token_overlap(item, other) for other in blocked)
    ]
    return waiting, failed, held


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
        }
        if url:
            entry["url"] = url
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


def download_links(
    failures: Sequence[Mapping[str, object]],
    skipped: Sequence[Mapping[str, object]],
    leftovers: Sequence[Mapping[str, object]] | None = None,
    *,
    opened: Sequence[Mapping[str, object]] | None = None,
    pdfs: Sequence[Path] | None = None,
) -> dict[str, object]:
    """Build a deduplicated links chat card for waiting, failed, and held downloads."""
    waiting, failed, held = partition_download_list(failures, skipped, leftovers, opened, pdfs)
    combined: list[Mapping[str, object]] = [*waiting, *failed, *held]
    return links_card(combined)
