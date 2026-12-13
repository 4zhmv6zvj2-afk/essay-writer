"""Sequence and Reviewer Seat adapter for Harvard referencing gates."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from essay_writer.citations.citation_limits import load_record, rejected_names
from essay_writer.citations.cite_open import apply_opened_citation
from essay_writer.citations.harvard import (
    HANDBOOK_NAME,
    HarvardCatalog,
    ReferenceDocument,
    format_reference,
)
from essay_writer.citations.referencing_guide import handbook_body
from essay_writer.research.saved_sources import (
    load_citation_list,
    reviewer_sources,
    stored_reference_lines,
)
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
)
from essay_writer.word.word_log import pack_sources
from essay_writer.workspace.confirm import PERSON_BLOCK, refuse, writer_clears_left
from essay_writer.workspace.state import load_state

PACK_REFERENCES_MARKDOWN = "references_markdown"


def _essay_id(pack: Mapping[str, Any] | None, essay_id: str | None) -> str:
    if isinstance(essay_id, str) and essay_id.strip():
        return essay_id.strip()
    if isinstance(pack, Mapping):
        raw = pack.get("essay_id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _pack_markdown_lines(pack: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(pack, Mapping):
        return []
    raw = pack.get(PACK_REFERENCES_MARKDOWN)
    if isinstance(raw, str):
        return [line.strip() for line in raw.splitlines() if line.strip()]
    if not isinstance(raw, list):
        return []
    lines: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            lines.append(item.strip())
    return lines


def _prepare_source(
    source: Mapping[str, Any],
    essay_id: str | None = None,
    *,
    opened_citation_fn: Callable[[dict[str, Any], str | None], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    raw = dict(source)
    opener = opened_citation_fn if opened_citation_fn is not None else apply_opened_citation
    opened = opener(raw, essay_id)
    if not isinstance(opened, Mapping):
        return raw
    merged = dict(opened)
    for key in ("year", "short_id", "source_id", "id", "doi"):
        if not merged.get(key) and raw.get(key):
            merged[key] = raw[key]
    return merged


def _sequence_sources(essay_id: str) -> list[dict[str, Any]]:
    listed = reviewer_sources(essay_id)
    if listed is not None:
        return [dict(row) for row in listed if isinstance(row, Mapping)]
    state = load_state(essay_id)
    pack = state.get("saved_pack")
    if not isinstance(pack, dict):
        pack = {}
    rows = pack_sources(essay_id, pack)
    return [dict(row) for row in rows if isinstance(row, Mapping)]


def _handbook_text() -> str:
    loaded = handbook_body()
    if loaded is None:
        return ""
    return loaded[0]


def _reason(misses: Sequence[Mapping[str, str]]) -> str:
    details = [item["detail"] for item in misses if item.get("detail")]
    shown = " ".join(details[:8])
    if not shown:
        return "Harvard reference check failed."
    return f"Harvard reference check failed. {shown}"


def _unique_short_id_rows(rows: Sequence[object]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    dicts: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, Mapping):
            continue
        row = dict(item)
        dicts.append(row)
        raw_short = row.get("short_id")
        if isinstance(raw_short, str) and raw_short.strip():
            key = raw_short.strip()
            counts[key] = counts.get(key, 0) + 1
    out: list[dict[str, Any]] = []
    for row in dicts:
        raw_short = row.get("short_id")
        if (
            isinstance(raw_short, str)
            and raw_short.strip()
            and counts.get(raw_short.strip(), 0) > 1
        ):
            row.pop("short_id", None)
        out.append(row)
    return out


def _marker_catalog_inputs(
    essay_id: str,
    sources: Sequence[object],
) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """Assemble candidate sources and stored_references map for marker coverage checks."""
    pool_rows: list[dict[str, Any]] = []
    seen_short: set[str] = set()
    stored_refs: dict[str, str] | None = None

    def add_tier(rows: Sequence[object], *, record_stored: bool = False) -> None:
        for row in _unique_short_id_rows(rows):
            raw_short = row.get("short_id")
            short_id = raw_short.strip() if isinstance(raw_short, str) and raw_short.strip() else ""
            if short_id and short_id in seen_short:
                continue
            prepared = _prepare_source(row, essay_id or None)
            if short_id:
                seen_short.add(short_id)
                if record_stored and stored_refs is not None:
                    stored_refs[short_id] = str(prepared.get("reference") or "").strip()
            pool_rows.append(prepared)

    if essay_id:
        loaded = load_citation_list(essay_id)
        if loaded.get("written") is True:
            stored_refs = {}
            entries = [item for item in (loaded.get("entries") or []) if isinstance(item, dict)]
            usable_by_short: dict[str, list[dict[str, Any]]] = {}
            for entry in entries:
                if entry.get("usable") is not True:
                    continue
                raw_short = entry.get("short_id")
                if isinstance(raw_short, str) and raw_short.strip():
                    usable_by_short.setdefault(raw_short.strip(), []).append(entry)
            usable_entries: list[dict[str, Any]] = []
            for entry in entries:
                raw_short = entry.get("short_id")
                if isinstance(raw_short, str) and raw_short.strip():
                    hits = usable_by_short.get(raw_short.strip()) or []
                    if len(hits) == 1:
                        usable_entries.append(hits[0])
            add_tier(usable_entries, record_stored=True)
            add_tier(sources, record_stored=True)
            non_conflict = [item for item in entries if not item.get("conflict")]
            add_tier(non_conflict, record_stored=True)
            return pool_rows, stored_refs

    add_tier(sources)
    if essay_id:
        state = load_state(essay_id)
        saved_pack = state.get("saved_pack")
        if isinstance(saved_pack, dict) and isinstance(saved_pack.get("sources"), list):
            add_tier(saved_pack["sources"])
        research = state.get("research")
        if isinstance(research, dict):
            for depth in ("full", "summary"):
                rec = research.get(depth)
                if isinstance(rec, dict) and isinstance(rec.get("sources"), list):
                    add_tier(rec["sources"])
    return pool_rows, stored_refs


def resolve_sequence_references(
    sources: Sequence[object],
    pack: Mapping[str, Any],
    *,
    essay_id: str | None = None,
    drop_withheld: bool = True,
    include_saved_sources: bool = True,
    opened_citation_fn: Callable[[dict[str, Any], str | None], Mapping[str, Any]] | None = None,
) -> list[str]:
    """Resolve the Word References lines for a sequence, applying withheld/rejected filters."""
    ident = _essay_id(pack, essay_id)
    dict_sources = [dict(s) for s in sources if isinstance(s, Mapping)]
    lines: list[str] | None = None
    if include_saved_sources and ident:
        stored = stored_reference_lines(
            ident,
            list(sources),
            dict(pack) if isinstance(pack, Mapping) else {},
        )
        if stored is not None:
            lines = list(stored)
    if lines is None:
        markdown = _pack_markdown_lines(pack)
        if markdown:
            lines = markdown
        else:
            generated: list[str] = []
            for source in dict_sources:
                text = format_reference(
                    _prepare_source(
                        source,
                        ident or None,
                        opened_citation_fn=opened_citation_fn,
                    )
                ).text
                if text:
                    generated.append(text)
            lines = generated
    if drop_withheld and ident and lines:
        record = load_record(ident)
        withheld = [
            token.strip()
            for token in (record.get("withheld") or [])
            if isinstance(token, str) and token.strip()
        ]
        rejected = rejected_names(record)
        if withheld or rejected:
            catalog = HarvardCatalog.from_sources(dict_sources)
            lines = catalog.filter_lines(
                lines,
                withheld_tokens=withheld,
                rejected_surnames=rejected,
            )
    return lines


def stage10_reference_block(
    sources: Sequence[object],
    pack: Mapping[str, Any],
    sections: Sequence[object],
    *,
    essay_id: str | None = None,
) -> dict[str, object] | None:
    """Close gate: refuse heading-only References or any in-text marker missing a reference line."""
    ident = _essay_id(pack, essay_id)
    lines = resolve_sequence_references(
        sources,
        pack,
        essay_id=ident or None,
        drop_withheld=False,
        include_saved_sources=True,
    )
    if not lines:
        lines = _pack_markdown_lines(pack)
    if not lines:
        return refuse(
            "empty-references",
            (
                "The References section has no entries. "
                "Add reference lines before this step can close."
            ),
            next="Add Harvard reference entries for your cited sources, then try again.",
            wrote=False,
        )
    body_paragraphs = [
        section["body"]
        for section in sections
        if isinstance(section, Mapping)
        and isinstance(section.get("body"), str)
        and section["body"].strip()
    ]
    pool_rows, stored_refs = _marker_catalog_inputs(ident, sources)
    catalog = HarvardCatalog.from_sources(pool_rows)
    gaps = catalog.uncovered_markers(lines, body_paragraphs, stored_references=stored_refs)
    if not gaps:
        return None
    shown = ", ".join(gaps[:5])
    return refuse(
        "references-cites",
        (
            "The References list does not include every citation in the text. "
            f"Add a line for {shown} before this step can close."
        ),
        next="Add the missing reference entries listed above, then try again.",
        wrote=False,
    )


def _open_reference_document(path: Path) -> ReferenceDocument | None:
    """Open a .docx file once via open_docx_safe and project it into ReferenceDocument."""
    target = Path(path)
    if not target.is_file():
        return None
    try:
        document = open_docx_safe(target)
    except DOCX_OPEN_ERRORS:
        return None
    from essay_writer.citations.harvard._docx import project_docx

    return project_docx(
        document,
        style_names=docx_style_names(document),
        paragraph_style_fn=paragraph_style_name,
    )


def _unopenable_misses(handbook_text: str) -> list[dict[str, str]]:
    misses: list[dict[str, str]] = []
    folded = handbook_text.casefold()
    if not handbook_text:
        misses.append(
            {
                "code": "handbook",
                "detail": f"The Harvard referencing note {HANDBOOK_NAME} could not be read.",
            }
        )
    elif "italic" not in folded or "pp." not in folded or "doi" not in folded:
        misses.append(
            {
                "code": "handbook",
                "detail": f"The Harvard referencing note {HANDBOOK_NAME} is missing a reference-list rule.",
            }
        )
    misses.append(
        {
            "code": "word",
            "detail": "The Word file could not be opened for the Harvard reference check.",
        }
    )
    return misses


def check_writer_references(
    essay_id: str,
    path: Path,
    *,
    sources: Sequence[object] | None = None,
) -> dict[str, object] | None:
    """Run the Harvard compliance check for the writer seat, opening the .docx once via open_docx_safe."""
    raw_sources = (
        _sequence_sources(essay_id)
        if sources is None
        else [dict(item) for item in sources if isinstance(item, Mapping)]
    )
    prepared = [_prepare_source(item, essay_id) for item in raw_sources]
    hb_text = _handbook_text()
    doc = _open_reference_document(Path(path))
    if doc is None:
        misses = _unopenable_misses(hb_text)
        return refuse(
            "harvard-references",
            _reason(misses),
            next="Build a readable Word file first, then run the reference check again.",
            misses=misses,
            checked=True,
            handbook=HANDBOOK_NAME,
            seat="writer",
        )
    catalog = HarvardCatalog.from_sources(prepared)
    report = catalog.verify(
        doc,
        accounted_only=True,
        handbook_text=hb_text,
    )
    if report.ok:
        return None
    misses = report.miss_dicts()
    return refuse(
        "harvard-references",
        _reason(misses),
        next="Fix the Harvard reference issues listed above, then rebuild the Word file.",
        misses=misses,
        checked=True,
        handbook=HANDBOOK_NAME,
        seat="writer",
    )


def clear_review_references(
    essay_id: str,
    path: Path,
    *,
    seat: str,
) -> dict[str, object]:
    """Enforce Reviewer Seat before disk I/O, then verify the .docx once via open_docx_safe."""
    if seat != "reviewer":
        return refuse(
            "seat",
            PERSON_BLOCK,
            next="Wait for the independent review to clear the references.",
            cleared=False,
            checked=False,
            writer_clears_left=writer_clears_left(),
        )
    prepared = [_prepare_source(item, essay_id) for item in _sequence_sources(essay_id)]
    hb_text = _handbook_text()
    doc = _open_reference_document(Path(path))
    if doc is None:
        misses = _unopenable_misses(hb_text)
        return refuse(
            "harvard-references",
            _reason(misses),
            next="Open a readable Word file first, then run the independent reference check again.",
            misses=misses,
            cleared=False,
            checked=True,
            handbook=HANDBOOK_NAME,
            seat="reviewer",
        )
    catalog = HarvardCatalog.from_sources(prepared)
    report = catalog.verify(
        doc,
        accounted_only=True,
        handbook_text=hb_text,
    )
    if not report.ok:
        misses = report.miss_dicts()
        return refuse(
            "harvard-references",
            _reason(misses),
            next="Fix the Harvard reference issues listed above, then run the independent review again.",
            misses=misses,
            cleared=False,
            checked=True,
            handbook=HANDBOOK_NAME,
            seat="reviewer",
        )
    return {
        "ok": True,
        "cleared": True,
        "checked": True,
        "seat": "reviewer",
        "misses": [],
        "handbook": HANDBOOK_NAME,
    }
