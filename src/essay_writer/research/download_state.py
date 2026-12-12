"""Shared open-copy download state, leftover filtering, and download-list rendering."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Required, TypedDict, cast

from essay_writer.research.sources import TOKEN_MIN, slug, token_overlap
from essay_writer.student_voice import _scrub_paths_in_text, prose_for_surface, say
from essay_writer.word.docx_primitives import document_title, font, save_docx, style_document
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import relative, work_dir
from essay_writer.workspace.records import read_json

STATE_NAME = "download-run.json"
DOWNLOAD_LIST_NAME = "download-list.docx"
ROLL_RECORD = "roll-forward.json"

BUCKET_LABELS = {
    "html-abstract": "HTML abstract page",
    "404": "Not found (404)",
    "paywall": "Paywall",
    "empty": "Empty download",
    "not-pdf": "Not a PDF",
    "leftover": "Still needs a PDF",
    "read-gap": "Part not readable",
}

_URL = re.compile(r"https?://[^\s]+")
_LIST_INTRO = (
    "Leftovers only: sources not already in the papers zip. "
    "Citation lines stay on annotation.docx. "
    "Fetch each file from the university library."
)


class DownloadCandidate(TypedDict, total=False):
    """Normalized open-copy download candidate."""

    url: Required[str]
    doi: str
    title: str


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


def load_download_state(essay_id: str) -> DownloadStateRecord:
    """Load open-copy download state for a sequence, returning defaults on missing or invalid JSON."""
    path = download_state_path(essay_id)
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
        state["failures"] = [
            cast(DownloadFailureRow, item)
            for item in failures
            if isinstance(item, dict) and item.get("url")
        ]
    papers = data.get("papers")
    if isinstance(papers, list):
        state["papers"] = [
            cast(SavedPaperRow, item)
            for item in papers
            if isinstance(item, dict) and item.get("url")
        ]
    started_at = data.get("started_at")
    if isinstance(started_at, str):
        state["started_at"] = started_at
    last_useful_at = data.get("last_useful_at")
    if isinstance(last_useful_at, str):
        state["last_useful_at"] = last_useful_at
    state["stopped"] = bool(data.get("stopped"))
    reason = data.get("stop_reason")
    if reason in {"retries", "idle"}:
        state["stop_reason"] = reason
    return state


def save_download_state(essay_id: str, state: DownloadStateRecord) -> None:
    """Persist open-copy download state to the sequence folder under repo write guards."""
    path = download_state_path(essay_id)
    if research_file(essay_id, str(path), save=True) is None:
        from essay_writer.workspace.known_paths import refuse_repo_write

        refuse_repo_write(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_text(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def http_url(url: str) -> bool:
    """True when a URL uses HTTP or HTTPS with a non-empty host."""
    parsed = urllib.parse.urlparse(url)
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


def pdf_matches_row(pdf: Path, row: Mapping[str, object]) -> bool:
    """True when a PDF filename stem matches a source's doi, title, url, or id slug."""
    stem = slug(pdf.stem)
    if len(stem) < TOKEN_MIN:
        return False
    for key in ("doi", "title", "url", "id"):
        token = slug(row.get(key))
        if len(token) >= TOKEN_MIN and (token in stem or stem in token):
            return True
    return False


def _source_has_pdf(source: Mapping[str, object], saved_pdfs: Sequence[Path]) -> bool:
    saved_names = {path.name.casefold() for path in saved_pdfs}
    locator = source.get("locator")
    if isinstance(locator, str) and locator.lower().endswith(".pdf"):
        name = Path(locator.replace("\\", "/")).name.casefold()
        if name in saved_names:
            return True
    return any(pdf_matches_row(path, source) for path in saved_pdfs)


def _paper_paths(papers: Sequence[Mapping[str, object]]) -> list[Path]:
    paths: list[Path] = []
    for paper in papers:
        raw = paper.get("path")
        if isinstance(raw, str) and raw.lower().endswith(".pdf"):
            paths.append(Path(raw.replace("\\", "/")))
    return paths


def record_is_opened(
    record: Mapping[str, object],
    saved_pdfs: Sequence[Path],
    papers: Sequence[Mapping[str, object]] | None = None,
) -> bool:
    """True when this row already has a saved PDF. Filename or the same doi, title, or URL."""
    opened = [item for item in (papers or []) if isinstance(item, dict)]
    if _source_has_pdf(record, list(saved_pdfs) + _paper_paths(opened)):
        return True
    return any(token_overlap(record, paper) for paper in opened)


def valid_roll_record(data: Mapping[str, object]) -> bool:
    """A new version record carries a papers list, or inherited locks with nothing to pick."""
    papers = data.get("papers")
    if papers is not None and not isinstance(papers, list):
        return False
    return not (papers is None and not data.get("inherited_locks"))


def _as_source(row: Mapping[str, object]) -> dict[str, object]:
    item = dict(row)
    if not isinstance(item.get("url"), str):
        oa = item.get("oa_url")
        if isinstance(oa, str) and oa.strip():
            item["url"] = oa.strip()
    return item


def same_paper(left: Mapping[str, object], right: Mapping[str, object]) -> bool:
    """True when two paper or download rows match by normalised source tokens."""
    return token_overlap(_as_source(left), _as_source(right))


def keepers(essay_id: str) -> list[dict[str, object]]:
    """Saved parent papers marked as keep on the sequence's roll-forward record."""
    record = read_json(work_dir(essay_id) / ROLL_RECORD, validate=valid_roll_record)
    if record is None:
        return []
    return [
        item
        for item in record.get("papers") or []
        if isinstance(item, dict) and item.get("choice") == "keep"
    ]


def without_keepers[T](essay_id: str, rows: Sequence[T] | None) -> list[T]:
    """Drop leftover rows that name a kept paper. Other rows stay."""
    if not isinstance(rows, list):
        return []
    kept = keepers(essay_id)
    if not kept:
        return list(rows)
    found: list[T] = []
    for row in rows:
        if isinstance(row, dict) and any(same_paper(row, paper) for paper in kept):
            continue
        found.append(row)
    return found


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
    opened_rows = [item for item in (opened or []) if isinstance(item, dict)]
    saved = list(pdfs or [])

    def keep(item: Mapping[str, object]) -> bool:
        return not record_is_opened(item, saved, opened_rows)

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


def _leftover_sentence(item: Mapping[str, object]) -> str:
    label = bucket_label(str(item.get("bucket") or "leftover"))
    cite = cite_text(item)
    url = web_address(item.get("url"))
    if url and url not in cite:
        return f"{label}. {cite}. {url}. Fetch a PDF for this gathered source."
    return f"{label}. {cite}. Fetch a PDF for this gathered source."


def _list_line(text: str) -> str:
    """Student Word line. Titles stay. House labels and private paths do not."""
    return prose_for_surface(_scrub_paths_in_text(text), "annotation")


def _add_hyperlink(paragraph, url: str, text: str) -> None:
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    relation = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relation)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    for attribute in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(attribute), "Arial")
    props.append(fonts)
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), "24")
    props.append(size)
    size_cs = OxmlElement("w:szCs")
    size_cs.set(qn("w:val"), "24")
    props.append(size_cs)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    props.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    props.append(underline)
    run.append(props)
    node = OxmlElement("w:t")
    node.set(qn("xml:space"), "preserve")
    node.text = text
    run.append(node)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _write_line(
    document, text: str, *, bold: bool = False, hang: bool = False, size: int = 12
) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    cleaned = _list_line(text)
    if not cleaned:
        return
    if len(document.paragraphs) == 1 and not document.paragraphs[0].text:
        para = document.paragraphs[0]
    else:
        para = document.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = 1.5
    if hang:
        para.paragraph_format.left_indent = Inches(0.5)
        para.paragraph_format.first_line_indent = Inches(-0.5)
        para.paragraph_format.space_after = Pt(8)
    cursor = 0
    for match in _URL.finditer(cleaned):
        if match.start() > cursor:
            run = para.add_run(cleaned[cursor : match.start()])
            font(run, size, bold=bold)
        raw = match.group(0)
        href = raw.rstrip(".,;:")
        tail = raw[len(href) :]
        if href:
            _add_hyperlink(para, href, href)
        if tail:
            run = para.add_run(tail)
            font(run, size, bold=bold)
        cursor = match.end()
    if cursor < len(cleaned):
        run = para.add_run(cleaned[cursor:])
        font(run, size, bold=bold)


def save_download_docx(path: Path, lines: list[tuple[str, bool, bool]]) -> None:
    """Write download-list lines to a styled Word document."""
    from docx import Document

    document = Document()
    style_document(document)
    document.core_properties.title = document_title(
        "Sources to download",
        fallback="Sources to download",
    )
    for index, (text, bold, hang) in enumerate(lines):
        _write_line(document, text, bold=bold, hang=hang, size=14 if index == 0 and bold else 12)
    save_docx(path, document)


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


def write_download_list(
    essay_id: str,
    failures: Sequence[Mapping[str, object]],
    skipped: Sequence[Mapping[str, object]],
    *,
    leftovers: Sequence[Mapping[str, object]] | None = None,
    opened: Sequence[Mapping[str, object]] | None = None,
    pdfs: Sequence[Path] | None = None,
) -> str:
    """Write download-list.docx for non-keeper leftover, failed, and un-fetched rows."""
    failures = without_keepers(essay_id, failures)
    skipped = without_keepers(essay_id, skipped)
    leftovers = without_keepers(essay_id, leftovers)
    waiting, failed, held = partition_download_list(failures, skipped, leftovers, opened, pdfs)
    lines: list[tuple[str, bool, bool]] = [
        ("Sources to download", True, False),
        (_LIST_INTRO, False, False),
    ]
    if not waiting and not failed and not held:
        lines.append(("Nothing is waiting on this list.", False, False))
    for item in waiting:
        lines.append((_leftover_sentence(item), False, True))
    for item in failed:
        lines.append(
            (
                f"{bucket_label(str(item.get('bucket')))}. {cite_text(item)}. {item.get('url', '')}. "
                "This file was not saved and is not a paper.",
                False,
                True,
            ),
        )
    for item in held:
        lines.append(
            (
                f"Not fetched. {cite_text(item)}. {item.get('url', '')}. "
                "The download path stopped before this file was fetched. It is not a paper.",
                False,
                True,
            ),
        )
    path = work_dir(essay_id) / "output" / DOWNLOAD_LIST_NAME
    save_download_docx(path, lines)
    return relative(path)
