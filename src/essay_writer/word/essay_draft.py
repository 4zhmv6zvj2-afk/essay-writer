"""Annotated bibliography and critical review files.

Annotated bibliography confirm delivers annotation.docx for the chat, download-list.docx as Word,
and a zip of real PDFs only. Cannot-open sources are also a links card in that
reply. Critical review confirm delivers one Word file per paper in critical-reviews.zip.
Internal markdown under output/reviews/ stays for stage 5. The bytes are the
same whichever mid office writes them. Draft writes none of these files. The
word dig is not written into them.
"""

from __future__ import annotations

import base64
import io
import os
import posixpath
import re
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from essay_writer.citations.annotation_prose import annotation_note_issue, prose_issues
from essay_writer.citations.camp_cite_adapter import format_reference_for_style
from essay_writer.citations.cite_open import (
    apply_citation_year,
    apply_opened_citation,
    pdf_magic,
    read_gathered_text,
)
from essay_writer.citations.harvard import format_reference
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.research import min_sources as _min_sources
from essay_writer.research import saved_sources as _saved_sources
from essay_writer.research.download_state import (
    bucket_label,
    cite_text,
    download_links,
    download_state_path,
    load_download_state,
    partition_download_list,
    pdf_matches_row,
    record_is_opened,
    save_download_state,
    web_address,
)
from essay_writer.research.min_sources import NO_PAPERS, exhaustion_sentence
from essay_writer.research.papers_to_download import download_hold, rows_for_download
from essay_writer.research.saved_sources import (
    abstract_lookup_fields,
    entry_among,
    note_file,
    record_empty_gather,
    saved_research_works,
    stored_entries,
)
from essay_writer.research.sources import TOKEN_MIN, slug
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.student_voice import (
    annotation_prose,
    prose_for_surface,
    scrub_paths_in_text,
    strip_word_labels,
)
from essay_writer.word import docx_primitives as _docx_primitives
from essay_writer.word.docx_primitives import (
    document_title,
    font,
    hanging_paragraph,
    paragraph,
    paragraph_text,
    save_docx,
    style_document,
)
from essay_writer.word.draft_length import HOUSE_MODEL, student_review_text, trim_model_line
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import (
    NEW_FILE_MODE,
    refuse_repo_write,
    replace_bytes,
    replace_text,
)
from essay_writer.workspace.known_paths import (
    allow_research_path,
    is_roam_root,
    known_recorded_paths,
    research_file,
)
from essay_writer.workspace.paths import relative, uploads_dir, work_dir, workspace_root
from essay_writer.workspace.roll_forward import without_keepers
from essay_writer.workspace.state import load_state

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ZIP_MEDIA = "application/zip"
ANNOTATION_NAME = "annotation.docx"
DOWNLOAD_LIST_NAME = "download-list.docx"
PAPERS_ZIP_NAME = "papers.zip"
REVIEWS_ZIP_NAME = "critical-reviews.zip"
_MD_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_URL = re.compile(r"https?://[^\s]+")
_LIST_INTRO = (
    "Leftovers only: sources not already in the papers zip. "
    "Citation lines stay on annotation.docx. "
    "Fetch each file from the university library."
)


class DownloadDeliverables(NamedTuple):
    """Word and zip deliverables emitted by an open-copy download run."""

    download_list: str | None
    annotation: str | None
    annotation_chat: dict[str, object] | None
    papers_zip: str | None


def chat_docx(path: Path) -> dict[str, Any]:
    """Word file the front office puts in the chat. The bytes match the file on disk."""
    data = path.read_bytes()
    return {
        "name": path.name,
        "path": relative(path),
        "deliver": "chat",
        "media_type": DOCX_MEDIA,
        "docx_base64": base64.b64encode(data).decode("ascii"),
    }


def chat_word_file(path: Path) -> dict[str, object]:
    """Word file the student submits, encoded for chat handoff."""
    return chat_docx(path)


def chat_word_metadata(chat: Mapping[str, Any]) -> dict[str, Any]:
    """Lightweight Word delivery metadata without repeating docx_base64."""
    return {name: value for name, value in chat.items() if name != "docx_base64"}


def attach_word_chat(
    body: dict[str, object], path: Path, *, key: str = "word"
) -> dict[str, object]:
    """Record a student Word file for chat delivery on this tool result.

    The base64 payload lives once on ``body["delivery"][key]`` while
    ``body["chat_docx"]`` retains lightweight metadata so one tool reply
    never serializes identical .docx bytes twice.
    """
    chat = chat_word_file(path)
    body["chat_docx"] = chat_word_metadata(chat)
    delivery = body.get("delivery")
    if not isinstance(delivery, dict):
        delivery = {}
    delivery[key] = chat
    body["delivery"] = delivery
    return chat


def papers_zip_pointer(
    name: str, path: str, *, entries: list[str] | None = None
) -> dict[str, object]:
    """Path-only handoff for papers.zip. No zip_base64 in chat."""
    row: dict[str, object] = {
        "name": name,
        "path": path,
        "deliver": "path",
    }
    if entries is not None:
        row["entries"] = entries
    return row


def write_critical_review_docx(path: Path, prose: str) -> None:
    """One critical-review note as Word for the student zip."""

    prose = student_review_text(prose)
    document = Document()
    style_document(document)
    document.core_properties.title = document_title("Critical review", fallback="Critical review")
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    if prose:
        for line in prose.splitlines():
            if not line.strip():
                continue
            paragraph(document, line.rstrip(), justify=True, clean=False)
    save_docx(path, document)


def chat_zip(path: Path) -> dict[str, Any]:
    """Zip the front office puts in the chat. The bytes match the file on disk."""
    data = path.read_bytes()
    return {
        "name": path.name,
        "path": relative(path),
        "deliver": "chat",
        "media_type": ZIP_MEDIA,
        "zip_base64": base64.b64encode(data).decode("ascii"),
    }


def _output(essay_id: str) -> Path:
    return work_dir(essay_id) / "output"


def _md_name(paper_id: str) -> str:
    cleaned = _MD_NAME.sub("-", paper_id).strip(".-") or "paper"
    return f"{cleaned}.md"


def _docx_name(paper_id: str) -> str:
    cleaned = _MD_NAME.sub("-", paper_id).strip(".-") or "paper"
    return f"{cleaned}.docx"


def _unique_zip_name(stem: str, suffix: str, taken: set[str]) -> str:
    name = f"{stem}{suffix}"
    if name not in taken:
        taken.add(name)
        return name
    counter = 2
    while f"{stem}-{counter}{suffix}" in taken:
        counter += 1
    name = f"{stem}-{counter}{suffix}"
    taken.add(name)
    return name


def write_annotation_docx(
    path: Path,
    entries: list[dict[str, Any]],
    *,
    empty_note: str,
) -> None:
    """Annotated bibliography. Exact citation line, then the full sentences."""

    document = Document()
    style_document(document)
    document.core_properties.title = document_title(
        "Annotated bibliography",
        fallback="Annotated bibliography",
    )
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    heading = document.add_heading(strip_word_labels("Annotated bibliography"), level=1)
    heading.paragraph_format.line_spacing = 1.5
    for run in heading.runs:
        font(run, 14, bold=True)
    if not entries:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.line_spacing = 1.5
        note = paragraph.add_run(strip_word_labels(empty_note))
        font(note, 12)
    for entry in entries:
        citation = hanging_paragraph(document)
        for text, italic in entry["parts"]:
            piece = citation.add_run(prose_for_surface(text, "annotation"))
            font(piece, 12, italic=italic)
        prose = entry.get("paragraph")
        if isinstance(prose, str) and prose.strip():
            written_text = annotation_prose(prose.strip())
            citation_text = "".join(text for text, _italic in entry["parts"]).strip()
            if written_text.strip() and written_text.strip() != citation_text:
                body = document.add_paragraph()
                body.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                body.paragraph_format.line_spacing = 1.5
                body.paragraph_format.space_after = Pt(12)
                written = body.add_run(written_text)
                font(written, 12)
    save_docx(path, document)


def _is_pdf_file(path: Path) -> bool:
    if path.suffix.lower() != ".pdf" or path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return pdf_magic(head)


def write_papers_zip(path: Path, candidates: list[Path]) -> list[str]:
    """Real PDFs only. Markdown and any other file stay out of the zip."""
    members: list[tuple[str, Path]] = []
    taken: set[str] = set()
    for candidate in candidates:
        if not _is_pdf_file(candidate):
            continue
        name = candidate.name
        stem = candidate.stem
        suffix = 2
        while name in taken:
            name = f"{stem}-{suffix}.pdf"
            suffix += 1
        taken.add(name)
        members.append((name, candidate))
    target = Path(path)
    refuse_repo_write(target)
    if target.is_symlink():
        raise OSError(f"{target.name} cannot be a symlink.")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(fd)
    temporary = Path(tmp_name)
    replaced = False
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, candidate in members:
                archive.write(candidate, arcname=name)
        with temporary.open("rb") as written:
            os.fsync(written.fileno())
        os.chmod(temporary, NEW_FILE_MODE)
        os.replace(temporary, target)
        replaced = True
    finally:
        if not replaced:
            temporary.unlink(missing_ok=True)
    return [name for name, _candidate in members]


def _leftover_sentence(item: Mapping[str, object]) -> str:
    label = bucket_label(str(item.get("bucket") or "leftover"))
    cite = cite_text(item)
    url = web_address(item.get("url"))
    if url and url not in cite:
        return f"{label}. {cite}. {url}. Fetch a PDF for this gathered source."
    return f"{label}. {cite}. Fetch a PDF for this gathered source."


def _list_line(text: str) -> str:
    """Student Word line. Titles stay. House labels and private paths do not."""
    return prose_for_surface(scrub_paths_in_text(text), "annotation")


def _add_hyperlink(paragraph_obj: Any, url: str, text: str) -> None:

    relation = paragraph_obj.part.relate_to(url, RT.HYPERLINK, is_external=True)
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
    paragraph_obj._p.append(hyperlink)


def _write_download_line(
    document: Any, text: str, *, bold: bool = False, hang: bool = False, size: int = 12
) -> None:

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

    document = Document()
    style_document(document)
    document.core_properties.title = document_title(
        "Sources to download",
        fallback="Sources to download",
    )
    for index, (text, bold, hang) in enumerate(lines):
        _write_download_line(
            document, text, bold=bold, hang=hang, size=14 if index == 0 and bold else 12
        )
    save_docx(path, document)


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
    path = _output(essay_id) / DOWNLOAD_LIST_NAME
    save_download_docx(path, lines)
    return relative(path)


def write_download_deliverables(
    essay_id: str,
    *,
    papers: Sequence[Mapping[str, object]],
    failures: Sequence[Mapping[str, object]],
    skipped: Sequence[Mapping[str, object]],
    stopped: bool,
) -> DownloadDeliverables:
    """Write download-list.docx, stop-path annotation.docx, and papers.zip for a download run."""
    download_list: str | None = None
    annotation: str | None = None
    annotation_chat: dict[str, object] | None = None
    if stopped or failures:
        download_list = write_download_list(essay_id, failures, skipped, opened=papers)
    if stopped:
        annotation_path = _output(essay_id) / ANNOTATION_NAME
        download_annotation(annotation_path, cast(list[dict[str, Any]], list(papers)), essay_id)
        annotation = relative(annotation_path)
        if annotation_path.is_file():
            annotation_chat = chat_docx(annotation_path)
    paper_paths = [
        workspace_root() / raw.strip()
        for item in papers
        for raw in [item.get("path")]
        if isinstance(raw, str) and raw.strip()
    ]
    papers_zip: str | None = None
    if paper_paths:
        zip_path = _output(essay_id) / PAPERS_ZIP_NAME
        write_papers_zip(zip_path, paper_paths)
        papers_zip = relative(zip_path)
    return DownloadDeliverables(
        download_list=download_list,
        annotation=annotation,
        annotation_chat=annotation_chat,
        papers_zip=papers_zip,
    )


def _write_zip(path: Path, members: list[tuple[str, bytes]]) -> None:
    target = Path(path)
    refuse_repo_write(target)
    if target.is_symlink():
        raise OSError(f"{target.name} cannot be a symlink.")
    target.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members:
            archive.writestr(name, payload)
    replace_bytes(target, buffer.getvalue())


def _matches_failure(source: dict[str, Any], row: dict[str, Any]) -> bool:
    for key in ("doi", "title", "url"):
        left = slug(source.get(key))
        right = slug(row.get(key))
        if len(left) >= TOKEN_MIN and left == right:
            return True
    locator = source.get("locator")
    if isinstance(locator, str):
        stem = slug(Path(locator.replace("\\", "/")).stem)
        url = slug(row.get("url"))
        title = slug(row.get("title"))
        if len(stem) >= TOKEN_MIN and (stem == url or stem == title or (url and stem in url)):
            return True
    return False


def abstract_only_ids(
    sources: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    saved_pdfs: list[Path],
    papers: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Classified abstracts stay off the bibliography until a PDF is opened."""
    banned: set[str] = set()
    abstracts = [item for item in failures if item.get("bucket") == "html-abstract"]
    for source in sources:
        if record_is_opened(source, saved_pdfs, papers):
            continue
        if any(_matches_failure(source, item) for item in abstracts):
            banned.add(str(source.get("id")))
    return banned


def bibliography_leftovers(
    sources: list[dict[str, Any]],
    saved_pdfs: list[Path],
    papers: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Gathered sources on the bibliography that do not yet have a saved PDF."""
    rows: list[dict[str, Any]] = []
    for source in sources:
        if record_is_opened(source, saved_pdfs, papers):
            continue
        row: dict[str, Any] = {
            "bucket": "leftover",
            "title": source.get("title") or source.get("id"),
        }
        if source.get("author"):
            row["author"] = source["author"]
        if source.get("year"):
            row["year"] = source["year"]
        if source.get("doi"):
            row["doi"] = source["doi"]
        if source.get("id"):
            row["id"] = source["id"]
        url = source.get("url")
        if isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")):
            row["url"] = url.strip()
        rows.append(row)
    return rows


def gathered_pdfs(essay_id: str, sources: list[dict[str, Any]]) -> list[Path]:
    """PDF paths already saved for this essay. A markdown upload is not a paper."""

    found: list[Path] = []
    seen: set[Path] = set()

    def add(raw: object) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return

        decision = allow_research_path(essay_id, raw.strip())
        if decision.get("allowed") is not True:
            return
        path = Path(str(decision["path"]))
        if path in seen:
            return
        seen.add(path)
        if _is_pdf_file(path):
            found.append(path)

    for source in sources:
        locator = source.get("locator")
        if isinstance(locator, str) and locator.lower().endswith(".pdf"):
            add(locator)
    for item in load_download_state(essay_id).get("papers") or []:
        if isinstance(item, dict):
            add(item.get("path"))
    return found


def _pdf_path(essay_id: str, raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw.lower().endswith(".pdf"):
        return None

    path = research_file(essay_id, raw.strip())
    if path is None or not path.is_file():
        return None
    return path


def _with_pdf_year(essay_id: str, source: dict[str, Any]) -> dict[str, Any]:

    pdf = _pdf_path(essay_id, source.get("locator")) or _pdf_path(essay_id, source.get("path"))
    if pdf is None:
        return source
    return apply_opened_citation(apply_citation_year(source, pdf), essay_id)


def _kept_paragraph(source: dict[str, Any], notes: dict[str, str]) -> str | None:
    """The stored sentences. A missing note does not become a second citation line."""
    note = notes.get(source["id"]) if isinstance(notes, dict) else None
    if not isinstance(note, str) or not note.strip():
        stored = source.get("annotation")
        note = stored if isinstance(stored, str) else None
    if not isinstance(note, str) or not note.strip():
        return None
    return note.strip()


def essay_referencing_style(essay_id: str | None) -> str:
    """Return the saved contract referencing style for ``essay_id`` (default ``harvard_ctr``)."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return "harvard_ctr"
    try:
        store = SequenceStore(essay_id.strip(), read_only=True)
        if not store.exists():
            return "harvard_ctr"
        contract = store.load_contract()
        return contract.referencing_style if contract is not None else "harvard_ctr"
    except Exception:
        return "harvard_ctr"


def _format_citation_for_style(
    source: Mapping[str, Any], *, referencing_style: str
) -> tuple[str, tuple[tuple[str, bool], ...]]:
    if referencing_style == "harvard_ctr":
        styled = format_reference(source)
        return styled.text, tuple(styled.runs)
    return format_reference_for_style(source, referencing_style=referencing_style)


def _entries(
    essay_id: str, sources: list[dict[str, Any]], notes: dict[str, str]
) -> list[dict[str, Any]]:
    style = essay_referencing_style(essay_id)
    entries: list[dict[str, Any]] = []
    for source in sources:
        cited = _with_pdf_year(essay_id, source)
        _text, runs = _format_citation_for_style(cited, referencing_style=style)
        entries.append(
            {
                "parts": list(runs),
                "paragraph": _kept_paragraph(source, notes),
            }
        )
    return entries


def _norm_source_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().casefold()


def _norm_source_locator(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    norm = posixpath.normpath(value.strip().replace("\\", "/")).lstrip("/")
    if norm in {"", "."}:
        return ""
    return norm.casefold()


def _merge_source_records(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Overlay non-empty fields from incoming onto existing without mutating either."""
    merged = dict(existing)
    for key, value in incoming.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            if key not in merged:
                merged[key] = value
            continue
        if isinstance(value, (list, dict)) and not value:
            if key not in merged:
                merged[key] = value
            continue
        merged[key] = value
    return merged


def bibliography_sources(essay_id: str) -> list[dict[str, Any]]:
    """Gathered sources already stored for this sequence. Nothing is invented."""

    found: list[dict[str, Any]] = []
    by_id: dict[str, int] = {}
    by_locator: dict[str, int] = {}
    research = load_state(essay_id).get("research") or {}
    if isinstance(research, dict):
        for depth in ("summary", "full"):
            record = research.get(depth)
            if not isinstance(record, dict):
                continue
            sources = record.get("sources")
            if not isinstance(sources, list):
                continue
            for item in sources:
                if not isinstance(item, dict):
                    continue
                id_key = _norm_source_id(item.get("id"))
                if not id_key:
                    continue
                loc_key = _norm_source_locator(item.get("locator"))
                match_idx = by_id.get(id_key)
                if match_idx is None and loc_key:
                    match_idx = by_locator.get(loc_key)
                if match_idx is None:
                    match_idx = len(found)
                    found.append(dict(item))
                else:
                    found[match_idx] = _merge_source_records(found[match_idx], item)
                by_id[id_key] = match_idx
                if loc_key:
                    by_locator[loc_key] = match_idx
                merged_loc = _norm_source_locator(found[match_idx].get("locator"))
                if merged_loc:
                    by_locator.setdefault(merged_loc, match_idx)
    if found:
        return found
    for paper in load_download_state(essay_id).get("papers") or []:
        if not isinstance(paper, dict):
            continue
        ident = paper.get("title") or paper.get("path") or paper.get("url")
        if not isinstance(ident, str) or not ident.strip():
            continue
        row: dict[str, Any] = {"id": ident.strip()}
        for key in ("title", "doi", "url", "author", "year", "path"):
            value = paper.get(key)
            if isinstance(value, str) and value.strip():
                row[key] = value.strip()
        if isinstance(paper.get("path"), str):
            row["locator"] = paper["path"]
            for key, value in abstract_lookup_fields(essay_id, paper["path"]).items():
                if value and not row.get(key):
                    row[key] = value
        found.append(row)
    if found:
        return found
    for pdf in gathered_pdfs(essay_id, []):
        locator = relative(pdf)
        row = {
            "id": pdf.stem,
            "title": pdf.stem,
            "locator": locator,
        }
        for key, value in abstract_lookup_fields(essay_id, locator).items():
            if value and (not row.get(key) or (key == "title" and row[key] == pdf.stem)):
                row[key] = value
        found.append(row)
    return found


def real_4a_bibliography(essay_id: str) -> bool:
    """True when annotated bibliography has an annotation and at least one gathered source."""
    annotation = _output(essay_id) / ANNOTATION_NAME
    if not annotation.is_file() or annotation.stat().st_size == 0:
        return False
    return bool(bibliography_sources(essay_id))


def _gathered_texts(essay_id: str, sources: list[dict[str, Any]]) -> dict[str, str]:

    texts: dict[str, str] = {}
    for source in sources:
        locator = source.get("locator")
        if not isinstance(locator, str) or not locator.strip():
            continue
        decision = allow_research_path(essay_id, locator.strip(), save=False)
        if not decision.get("allowed") or decision.get("kind") not in {
            "kb1",
            "uploads",
            "workflow",
        }:
            continue
        path = research_file(essay_id, locator.strip())
        if path is None:
            continue
        try:
            texts[locator] = read_gathered_text(path, essay_id)
        except (OSError, ValueError):
            continue
    return texts


def _supplied_note(source: dict[str, Any], notes: dict[str, str]) -> tuple[str, bool]:
    """Return the stored note and whether the caller actually supplied one.

    A missing note stays optional for older citation-line writers. An empty
    string, or a surname stub, was supplied and is not a real annotation.
    """
    ident = source.get("id")
    if isinstance(notes, dict) and isinstance(ident, str) and ident in notes:
        raw = notes.get(ident)
        return (raw if isinstance(raw, str) else ""), True
    if "annotation" in source and isinstance(source.get("annotation"), str):
        return source.get("annotation") or "", True
    return "", False


def ship_annotation_issues(
    essay_id: str,
    sources: list[dict[str, Any]],
    notes: dict[str, str],
) -> list[dict[str, str]]:
    """Same annotation bar as essay_research_summary. Refuse stubs before writing files."""
    texts = _gathered_texts(essay_id, sources)
    issues: list[dict[str, str]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        ident = source.get("id")
        prose, explicit = _supplied_note(source, notes)
        if not explicit:
            continue
        locator = source.get("locator")
        gathered = texts.get(locator, "") if isinstance(locator, str) else ""
        label = f"{ident or 'source'} annotation"
        stub = annotation_note_issue(label, source, prose)
        if stub:
            issues.append(stub)
            continue
        issues.extend(
            prose_issues(
                label,
                source,
                gathered,
                prose.strip(),
                annotation=True,
                essay_id=essay_id,
                referencing_style=essay_referencing_style(essay_id),
            )
        )
    return issues


def ship_4a(essay_id: str, sources: list[dict[str, Any]], notes: dict[str, str]) -> dict[str, Any]:
    """Write the annotated bibliography pack. Called only after confirm."""

    folder = _output(essay_id)
    state = load_download_state(essay_id)
    pdfs = gathered_pdfs(essay_id, sources)
    papers = folder / PAPERS_ZIP_NAME
    opened = [item for item in (state.get("papers") or []) if isinstance(item, dict)]
    saved_urls = {item.get("url") for item in opened}
    failures = [
        item
        for item in (state.get("failures") or [])
        if isinstance(item, dict)
        and item.get("url") not in saved_urls
        and not record_is_opened(item, pdfs, opened)
    ]
    hidden = abstract_only_ids(sources, failures, pdfs, opened)
    bibliography = [source for source in sources if str(source.get("id")) not in hidden]
    issues = ship_annotation_issues(essay_id, bibliography, notes)
    if issues:
        first = issues[0]
        return refuse(
            str(first.get("code") or "annotation-prose"),
            str(first.get("reason") or "The annotation needs full sentences."),
            next=(
                "Rewrite the annotation notes in complete sentences using your gathered sources, "
                "then try again."
            ),
            wrote=False,
        )
    names = write_papers_zip(papers, pdfs)
    annotation = folder / ANNOTATION_NAME
    write_annotation_docx(
        annotation,
        _entries(essay_id, bibliography, notes),
        empty_note="No gathered source is on this bibliography.",
    )
    leftovers = bibliography_leftovers(bibliography, pdfs, opened)

    held = download_hold(essay_id, sources)
    failures = rows_for_download(essay_id, failures, sources)
    leftovers = rows_for_download(essay_id, leftovers, sources)
    listed = write_download_list(
        essay_id,
        failures,
        [],
        leftovers=leftovers,
        opened=opened,
        pdfs=pdfs,
    )
    delivered: dict[str, Any] = {
        "stage": "annotated-bibliography",
        "annotation": chat_docx(annotation),
        "download_list": {
            "name": DOWNLOAD_LIST_NAME,
            "path": listed,
            "format": "docx",
        },
        "papers_zip": papers_zip_pointer(PAPERS_ZIP_NAME, relative(papers), entries=names),
        "links": download_links(failures, [], leftovers, opened=opened, pdfs=pdfs),
    }
    if held is not None:
        delivered["download_ready"] = False
        delivered["return_to"] = held["return_to"]
        delivered["download_set"] = []
        delivered["next"] = held["next"]
    return delivered


def _review_body(essay_id: str, source: dict[str, Any], supplied: str | None) -> str:
    """The review note saved on disk. A student can open it, so it names no model.

    A marker already in the note stays here. The Word copy strips that line.
    """

    line, _runs = _format_citation_for_style(
        _with_pdf_year(essay_id, source),
        referencing_style=essay_referencing_style(essay_id),
    )
    if supplied:
        body = supplied.strip()
        if line not in body:
            body = f"{line}\n\n{body}"
        text = body if body.endswith("\n") else body + "\n"
    else:
        quote = source.get("quote")
        if isinstance(quote, str) and quote.strip():
            text = f'{line}\n\n"{quote.strip()}"\n'
        else:
            text = f"{line}\n"
    cleaned, _dropped = trim_model_line(prose_for_surface(text, "review"))
    return cleaned


def open_critical_markdown(path: Path, essay_id: str | None = None) -> str:
    """Read the critical review markdown from disk. The note is not kept from memory alone."""
    if path.is_symlink():
        return ""
    if essay_id:
        if research_file(essay_id, str(path)) is None:
            return ""
    return path.read_text(encoding="utf-8")


def _supplied_prose(supplied: dict[str, str] | None, source: dict[str, Any]) -> str | None:
    if supplied is None:
        return None
    prose = supplied.get(source["id"])
    if isinstance(prose, str) and prose.strip():
        return prose
    return None


def ship_4b(
    essay_id: str,
    sources: list[dict[str, Any]],
    supplied: dict[str, str] | None,
) -> dict[str, Any]:
    """One Word file per paper in the zip. Markdown on disk is for stage 5 only.

    When supplied is None, an existing output/reviews markdown is kept and that
    text is zipped. A citation-line stub is written only when that file is
    absent. A source already on the saved sources keeps that note. Critical review
    confirm uses this same call. The saved sources is written at the end.
    """

    blocked = _min_sources.draft_block(essay_id)
    if not blocked:
        incoming = [item for item in sources if isinstance(item, dict) and item.get("id")]
        if not incoming and not saved_research_works(essay_id):
            record_empty_gather(essay_id)
            blocked = NO_PAPERS
    if blocked:
        return {
            "stage": "critical-review",
            "reviews": [],
            "citation_list": {"written": False, "entries": []},
            "student_note": blocked,
            "blocked": True,
        }
    folder = _output(essay_id) / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    reviews_root = folder.resolve()

    def _in_reviews(candidate: Path | None, *, suffix: str) -> Path | None:
        if candidate is None or candidate.is_symlink():
            return None
        if candidate.suffix.casefold() != suffix:
            return None
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(reviews_root):
            return None
        rel = resolved.relative_to(reviews_root).parts
        if not rel or any(part.startswith(".") for part in rel):
            return None
        return resolved

    existing_entries = stored_entries(essay_id)
    planned: list[dict[str, Any]] = []
    notes: dict[str, str] = {}
    claimed: list[dict[str, Any]] = []
    md_taken: set[str] = set()
    zip_names: set[str] = set()
    for source in sources:
        if not isinstance(source, dict) or not source.get("id"):
            continue
        paper_id = str(source["id"])
        previous = entry_among(existing_entries, source) or entry_among(claimed, source)
        reuse = _in_reviews(
            note_file(previous, essay_id) if previous is not None else None, suffix=".md"
        )
        if previous is not None and reuse is not None:
            prose = _supplied_prose(supplied, source)
            opened = ""
            if reuse.is_file() and prose is None:
                opened = open_critical_markdown(reuse, essay_id)
            elif prose is not None and research_file(essay_id, str(reuse), save=True) is not None:
                reuse.parent.mkdir(parents=True, exist_ok=True)
                replace_text(reuse, _review_body(essay_id, source, prose))
                opened = open_critical_markdown(reuse, essay_id)
            if reuse.is_file():
                notes[paper_id] = relative(reuse)
                claimed.append(dict(previous))
                docx_name = _unique_zip_name(reuse.stem, ".docx", zip_names)
                planned.append(
                    {"source": source, "md": reuse, "opened": opened, "docx_name": docx_name}
                )
            continue
        md_stem = _MD_NAME.sub("-", paper_id).strip(".-") or "paper"
        md_name = _unique_zip_name(md_stem, ".md", md_taken)
        docx_name = _unique_zip_name(md_stem, ".docx", zip_names)
        md_path = folder / md_name
        if research_file(essay_id, str(md_path), save=True) is None:
            continue
        prose = _supplied_prose(supplied, source)
        if supplied is None and md_path.is_file():
            opened = open_critical_markdown(md_path, essay_id)
        else:
            replace_text(md_path, _review_body(essay_id, source, prose))
            opened = open_critical_markdown(md_path, essay_id)
        note = relative(md_path)
        notes[paper_id] = note
        claimed.append(
            {
                "source_id": paper_id,
                "locator": source.get("locator") or "",
                "doi": source.get("doi") or "",
                "title": source.get("title") or "",
                "note": note,
            }
        )
        planned.append({"source": source, "md": md_path, "opened": opened, "docx_name": docx_name})
    active_style = essay_referencing_style(essay_id)
    style_kwargs: dict[str, Any] = (
        {"referencing_style": active_style} if active_style != "harvard_ctr" else {}
    )
    presented = _saved_sources.receive_sources(
        essay_id,
        [item for item in sources if isinstance(item, dict)],
        notes,
        **style_kwargs,
    )
    presented["writer_sources"] = _saved_sources.writer_sources_lines(essay_id, **style_kwargs)
    list_text = (
        _saved_sources.student_list_text(essay_id, **style_kwargs)
        if presented.get("written") is True
        else ""
    )
    members: list[tuple[str, bytes]] = []
    files: list[dict[str, object]] = []
    written_docx: set[str] = set()
    for item in planned:
        opened = item["opened"]
        if not isinstance(opened, str) or not opened.strip():
            continue
        docx_name = str(item["docx_name"])
        if docx_name in written_docx:
            continue
        md_path = item["md"]
        docx_path = _in_reviews(md_path.with_name(docx_name), suffix=".docx")
        if docx_path is None or research_file(essay_id, str(docx_path), save=True) is None:
            continue
        prose = opened.rstrip() + "\n\n" + list_text + "\n"
        write_critical_review_docx(docx_path, prose)
        written_docx.add(docx_name)
        members.append((docx_name, docx_path.read_bytes()))
        source = item["source"]
        files.append(
            {
                "paper_id": source["id"],
                "name": docx_name,
                "path": relative(docx_path),
                "markdown_path": relative(md_path),
                "opened": True,
                "model": HOUSE_MODEL,
            }
        )
    archive = _output(essay_id) / REVIEWS_ZIP_NAME
    _write_zip(archive, members)
    mac_copy = copy_deliverable_to_mac(archive)
    messages = [item for item in presented.get("already") or [] if isinstance(item, str) and item]
    short = exhaustion_sentence(essay_id)
    if short:
        messages.insert(0, short)
    if not presented.get("entries"):
        gap = presented.get("gap")
        if isinstance(gap, str) and gap.strip():
            messages.insert(0, gap.strip())
    student_note = " ".join(messages)
    return {
        "stage": "critical-review",
        "reviews": files,
        "reviews_zip": {
            "name": REVIEWS_ZIP_NAME,
            "path": relative(archive),
            "entries": [name for name, _payload in members],
            "chat": chat_zip(archive),
        },
        "mac_copy": mac_copy,
        "citation_list": presented,
        "student_note": student_note,
    }


def _pdfs_under(folder: Path | None) -> list[Path]:

    if folder is None or not folder.is_dir() or is_roam_root(folder):
        return []
    found: list[Path] = []
    for path in folder.rglob("*.pdf"):
        if not path.is_file() or path.name.startswith("."):
            continue
        if is_roam_root(path):
            continue
        if _is_pdf_file(path):
            found.append(path)
    return found


def _list_rows(essay_id: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    state = load_download_state(essay_id)
    opened = [item for item in (state.get("papers") or []) if isinstance(item, dict)]
    pdfs = gathered_pdfs(essay_id, sources)
    rows: list[dict[str, Any]] = []
    for item in state.get("failures") or []:
        if isinstance(item, dict) and not record_is_opened(item, pdfs, opened):
            rows.append(item)
    hidden = abstract_only_ids(sources, rows, pdfs, opened)
    visible = [source for source in sources if str(source.get("id")) not in hidden]
    rows.extend(bibliography_leftovers(visible, pdfs, opened))

    return rows_for_download(essay_id, rows, sources)


def _norm_citation_line(text: str) -> str:
    return " ".join(text.split()).casefold()


def _append_citations(
    essay_id: str,
    annotation: Path,
    papers: Sequence[Mapping[str, Any]],
) -> None:
    """Append missing Harvard citation lines in one open/save pass with hanging indent and italics."""

    style = essay_referencing_style(essay_id)
    styled_entries: list[tuple[tuple[tuple[str, bool], ...], str]] = []
    for paper in papers:
        if not isinstance(paper, Mapping):
            continue
        cited = _with_pdf_year(essay_id, dict(paper))
        _text, runs = _format_citation_for_style(cited, referencing_style=style)
        rendered = "".join(prose_for_surface(text, "annotation") for text, _italic in runs)
        norm_key = _norm_citation_line(rendered)
        if not norm_key:
            continue
        styled_entries.append((runs, norm_key))
    if not styled_entries:
        return
    if not annotation.is_file():
        seen_new: set[str] = set()
        fresh: list[dict[str, Any]] = []
        for runs, norm_key in styled_entries:
            if norm_key in seen_new:
                continue
            seen_new.add(norm_key)
            fresh.append({"parts": list(runs), "paragraph": None})
        write_annotation_docx(
            annotation,
            fresh,
            empty_note="No gathered source is on this bibliography.",
        )
        return
    document = _docx_primitives.open_docx_safe(annotation)
    existing = [_norm_citation_line(paragraph_text(para)) for para in document.paragraphs]
    added = False
    for runs, norm_key in styled_entries:
        if any(norm_key == line or norm_key in line for line in existing):
            continue
        citation = hanging_paragraph(document)
        for text, italic in runs:
            piece = prose_for_surface(text, "annotation")
            if piece:
                run = citation.add_run(piece)
                font(run, 12, italic=italic)
        existing.append(norm_key)
        added = True
    if added:
        save_docx(annotation, document)


def _append_citation(essay_id: str, annotation: Path, paper: dict[str, Any]) -> None:
    """Add one Harvard citation line. An existing paragraph on that line stays."""
    _append_citations(essay_id, annotation, [paper])


def _refresh_4a(
    essay_id: str, sources: list[dict[str, Any]], papers: list[dict[str, Any]]
) -> dict[str, Any]:
    pdfs = gathered_pdfs(essay_id, sources)
    archive = _output(essay_id) / PAPERS_ZIP_NAME
    names = write_papers_zip(archive, pdfs)
    state = load_download_state(essay_id)
    opened = [item for item in (state.get("papers") or []) if isinstance(item, dict)]
    saved_urls = {item.get("url") for item in opened}
    failures = [
        item
        for item in (state.get("failures") or [])
        if isinstance(item, dict)
        and item.get("url") not in saved_urls
        and not record_is_opened(item, pdfs, opened)
    ]
    hidden = abstract_only_ids(sources, failures, pdfs, opened)
    bibliography = [source for source in sources if str(source.get("id")) not in hidden]
    annotation = _output(essay_id) / ANNOTATION_NAME
    if not annotation.is_file():
        notes = {
            source["id"]: source["annotation"]
            for source in bibliography
            if isinstance(source.get("annotation"), str) and isinstance(source.get("id"), str)
        }
        write_annotation_docx(
            annotation,
            _entries(essay_id, bibliography, notes),
            empty_note="No gathered source is on this bibliography.",
        )
    _append_citations(essay_id, annotation, [paper for paper in papers if isinstance(paper, dict)])
    leftovers = bibliography_leftovers(bibliography, pdfs, opened)

    failures = rows_for_download(essay_id, failures, sources)
    leftovers = rows_for_download(essay_id, leftovers, sources)
    listed = write_download_list(
        essay_id,
        failures,
        [],
        leftovers=leftovers,
        opened=opened,
        pdfs=pdfs,
    )
    return {
        "annotation": relative(annotation),
        "papers_zip": relative(archive),
        "download_list": listed,
        "zip_entries": names,
        "still_listed": [_cite_row(item) for item in leftovers]
        + [_cite_row(item) for item in failures],
    }


def _cite_row(item: dict[str, Any]) -> str:
    for key in ("title", "doi", "url", "id"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Untitled download"


def reconcile_before_4b(
    essay_id: str,
    *,
    documents: Path | None = None,
) -> dict[str, Any]:
    """Compare the download list with PDFs on known paths.

    Product folders (uploads and the sequence workflow) are read. A PDF
    outside those folders is opened only when its path is already named on
    the download list, the annotation, or a known project file. Home, whole
    Documents, and whole Volumes are not searched. The papers zip is not the
    inventory. A listed source that now has a PDF is copied onto the essay
    disk when it was outside the sequence, then annotation.docx and the
    papers zip are rewritten.
    """
    research = load_state(essay_id).get("research") or {}
    summary = research.get("summary") if isinstance(research, dict) else None
    sources = []
    if isinstance(summary, dict) and isinstance(summary.get("sources"), list):
        sources = [item for item in summary["sources"] if isinstance(item, dict)]
    rows = _list_rows(essay_id, sources)
    named_documents = None if documents is None or is_roam_root(documents) else documents
    seen: set[Path] = set()
    found: list[tuple[Path, str]] = []

    def _take(path: Path, where: str) -> None:
        decision = allow_research_path(essay_id, str(path))
        if decision.get("allowed") is not True:
            return
        resolved = path.resolve()
        if resolved in seen or not _is_pdf_file(path):
            return
        seen.add(resolved)
        found.append((path, where))

    for path in _pdfs_under(uploads_dir(essay_id)) + _pdfs_under(work_dir(essay_id)):
        _take(path, "disk")
    for path in known_recorded_paths(essay_id):
        if not path.is_file():
            continue
        where = "disk"
        under_product = False
        for folder in (uploads_dir(essay_id), work_dir(essay_id)):
            try:
                path.resolve().relative_to(folder.resolve())
                under_product = True
            except (OSError, ValueError):
                continue
        if not under_product:
            where = "Documents"
        elif named_documents is not None:
            try:
                path.resolve().relative_to(named_documents.resolve())
                where = "Documents"
            except (OSError, ValueError):
                where = "disk"
        _take(path, where)
    state = load_download_state(essay_id)
    matched: list[dict[str, str]] = []
    papers = list(state.get("papers") or [])
    known_paths = {item.get("path") for item in papers if isinstance(item, dict)}
    for pdf, where in found:
        hit = next((row for row in rows if pdf_matches_row(pdf, row)), None)
        if hit is None:
            continue
        dest = pdf
        if where == "Documents":
            folder = uploads_dir(essay_id)
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / pdf.name
            if dest.resolve() != pdf.resolve():
                replace_bytes(dest, pdf.read_bytes())
        rel = relative(dest)
        if rel not in known_paths:
            row: dict[str, Any] = {"path": rel, "bucket": "paper", "url": hit.get("url") or rel}
            if hit.get("doi"):
                row["doi"] = hit["doi"]
            if hit.get("title"):
                row["title"] = hit["title"]
            papers.append(row)
            known_paths.add(rel)
        url = hit.get("url")
        if isinstance(url, str):
            state["failures"] = [
                item
                for item in state.get("failures") or []
                if not (isinstance(item, dict) and item.get("url") == url)
            ]
        matched.append({"name": pdf.name, "where": where})
    state["papers"] = papers
    existed = download_state_path(essay_id).is_file()
    blank = (
        not state.get("papers")
        and not state.get("failures")
        and not state.get("attempts")
        and not state.get("seen_urls")
    )
    if existed or not blank:
        save_download_state(essay_id, state)
    refreshed = _refresh_4a(essay_id, sources, papers) if matched else None
    if refreshed is None:
        still = [_cite_row(item) for item in rows]
    else:
        still = refreshed["still_listed"]
    option_c = "Download leftovers first"
    return {
        "checked": "disk-and-documents",
        "zip_only": False,
        "matched": matched,
        "still_listed": still,
        "refreshed": None
        if refreshed is None
        else {
            "annotation": refreshed["annotation"],
            "papers_zip": refreshed["papers_zip"],
            "download_list": refreshed["download_list"],
        },
        "option_c": option_c,
    }


def download_annotation(
    path: Path, papers: list[dict[str, Any]], essay_id: str | None = None
) -> None:
    """Stop-path Word file. Same citation line. Failed downloads are not entries."""
    style = essay_referencing_style(essay_id)
    cited = [_with_pdf_year(essay_id or "", item) for item in papers]
    entries = [
        {
            "parts": list(_format_citation_for_style(item, referencing_style=style)[1]),
            "paragraph": None,
        }
        for item in cited
    ]
    write_annotation_docx(path, entries, empty_note="No PDF was saved.")


def annotation_notes(sources: list[dict[str, object]]) -> dict[str, str]:
    """Annotation text already stored on each source. Nothing is written."""
    notes: dict[str, str] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        ident = source.get("id")
        note = source.get("annotation")
        if isinstance(ident, str) and isinstance(note, str):
            notes[ident] = note
    return notes


def deliver_bibliography(essay_id: str) -> dict[str, object] | None:
    """Write the annotated bibliography pack from sources already stored. None when the list is empty."""
    sources = bibliography_sources(essay_id)
    if not sources:
        return None
    return ship_4a(essay_id, sources, annotation_notes(sources))


def deliver_critical_reviews(essay_id: str) -> dict[str, object] | None:
    """Write the critical review zip from sources already stored. None when the list is empty."""
    sources = bibliography_sources(essay_id)
    if not sources:
        return None
    return ship_4b(essay_id, sources, None)


def deliver_saved_sources(essay_id: str) -> bool:
    """Write the annotated bibliography and critical review files from sources already stored. False when none are stored.

    ship_4b is called with supplied None, so an existing review markdown stays.
    Sequence copy does not call this.
    """
    sources = bibliography_sources(essay_id)
    if not sources:
        return False
    notes = annotation_notes(sources)
    delivered_4a = ship_4a(essay_id, sources, notes)
    if (
        not isinstance(delivered_4a, dict)
        or delivered_4a.get("ok") is False
        or bool(delivered_4a.get("refused"))
    ):
        return False
    ship_4b(essay_id, sources, None)
    return True
