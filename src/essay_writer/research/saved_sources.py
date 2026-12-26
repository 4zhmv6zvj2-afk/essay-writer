"""One saved sources for a sequence, written when critical review finishes.

The student research notes, the writer, and the reviewer all read this list.
Each entry keeps the gathered author, year, title, and DOI, the short
in-text citation, and the full Harvard reference line. Those two forms are
stored when the entry is written. Later steps copy them. They do not compose
a second wording. A newer uploaded file is the exception: the opened source,
the research note, and the saved sources all take the new source id, DOI,
author, year, and title, and the stored short form is taken from that refresh.
"""

from __future__ import annotations

import posixpath
import re
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from essay_writer.citations.citation_grounding import printed_pages_for
from essay_writer.research import saved_sources_format as _fmt
from essay_writer.research.saved_sources_format import (
    full_reference,
    short_in_text,
)
from essay_writer.research.saved_sources_format import (
    same_lookup_value as same_lookup_value,
)
from essay_writer.research.search_state import (
    iter_research_sources,
    load_gather_record,
    load_search_card,
)
from essay_writer.research.sources import (
    assign_short_ids,
    author_text,
    canonical_doi,
    field_is_known,
    is_retracted_source,
    issued_count,
    legacy_source_record_stem,
    part_names,
    propagate_retraction,
    safe_source_record_stem,
    same_source,
    stored_authors,
)
from essay_writer.workspace.durable import file_lock, read_json, write_json
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import is_link, locator_target, work_dir, workspace_root
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES

_PRINT_FIELDS = (
    "container",
    "place",
    "publisher",
    "volume",
    "issue",
    "pages",
    "url",
    "accessed",
    "edition",
    "article_number",
)
_FROZEN = (
    "source_id",
    "locator",
    "author",
    "year",
    "title",
    "doi",
    "in_text",
    "reference",
    *_PRINT_FIELDS,
)
_OFFICIAL = ("source_id", "doi", "author", "year", "title")
_CORE_ENRICH_FIELDS = ("author", "year", "title")
_BIBLIO_ENRICH_FIELDS = ("locator", "doi", *_PRINT_FIELDS)
_VERIFIED_MARKS = frozenset({"lookup", "file", "opened", "note"})
_ET_AL_AUTHOR_RE = re.compile(r"(?i)\bet\s+al\.?(?:\s|$)")
_DUP_PDF_SUFFIX_RE = re.compile(r"-\d+$")

MISSING_NOTE = "The research note for {label} is missing."
FIELD_CONFLICT = (
    "The stored details for {label} do not agree across the opened source, "
    "the research note, and the citation list."
)
NOTE_DETAIL_GAP = "The research note for {label} is missing a stored detail."
EMPTY_GAP = "No gathered source was saved."
ALREADY = "This source was already on the citation list: {label}."

_SOURCES_LOCK = "sources.json.lock"
SOURCES_NAME = "sources.json"
NO_PAPERS = (
    "The catalogs returned no papers for the confirmed question, "
    "so no sourced essay will be written."
)
UNFINISHED = "The gather is not finished."

_text = _fmt.text
_label = _fmt.source_label


def sources_path(essay_id: str) -> Path:
    """Path to a sequence's sources.json file."""
    return work_dir(essay_id) / SOURCES_NAME


def sources_path_in(folder: Path) -> Path:
    """Path to sources.json inside a sequence or staging folder."""
    return Path(folder) / SOURCES_NAME


def read_sources_entries(folder: Path) -> list[dict[str, Any]]:
    """Read raw dict entries from ``folder/sources.json`` without refresh."""
    path = sources_path_in(folder)
    if is_link(path):
        return []
    data = read_json(path)
    entries = data.get("entries") if isinstance(data, dict) else None
    return (
        [dict(item) for item in entries if isinstance(item, dict)]
        if isinstance(entries, list)
        else []
    )


@contextmanager
def sources_lock(essay_id: str) -> Iterator[None]:
    """Exclusive cross-process lock for this sequence's sources.json."""
    with file_lock(sources_path(essay_id).with_name(_SOURCES_LOCK)):
        yield


def saved_research_works(essay_id: str) -> bool:
    """True when a gathered source, a source record, or a citation entry exists."""
    if any(True for _ in iter_research_sources(essay_id)):
        return True
    folder = work_dir(essay_id) / "output" / "source-records"
    if folder.is_dir() and any(path.is_file() for path in folder.glob("*.record.json")):
        return True
    return bool(read_sources_entries(work_dir(essay_id)))


def empty_saved_gather(essay_id: str) -> bool:
    """True when sources.json is on disk and no work was saved."""
    path = sources_path(essay_id)
    if is_link(path) or read_json(path) is None:
        return False
    return not saved_research_works(essay_id)


def record_empty_gather(essay_id: str) -> None:
    """Remember an empty gather without writing a sourced saved sources."""
    path = sources_path(essay_id)
    with sources_lock(essay_id):
        if not path.is_file():
            write_json(path, _blank(), mkdir=True)


def draft_block_reason(essay_id: str) -> str | None:
    """Why a sourced list or a sourced draft must wait. None when it may proceed."""
    gather = load_gather_record(essay_id)
    if isinstance(gather, dict) and gather.get("blocked") is True:
        return _text(gather.get("note")) or UNFINISHED
    return NO_PAPERS if empty_saved_gather(essay_id) else None


def _blank() -> dict[str, Any]:
    return {"written": False, "entries": []}


def _raw(essay_id: str) -> dict[str, Any]:
    data = read_json(sources_path(essay_id))
    if not isinstance(data, dict):
        return _blank()
    entries = data.get("entries")
    record: dict[str, Any] = {
        "written": data.get("written") is True,
        "entries": [dict(i) for i in entries if isinstance(i, dict)]
        if isinstance(entries, list)
        else [],
        "short_ids_issued": issued_count(data.get("short_ids_issued")),
    }
    if isinstance((gap := data.get("gap")), str):
        record["gap"] = gap
    return record


def _source_lookup(source: Mapping[str, Any] | None) -> object:
    """Look-up authors on a source. A list or a structured name wins over one display string."""
    if not isinstance(source, Mapping):
        return None
    authors = source.get("authors")
    if (isinstance(authors, list) and authors) or isinstance(authors, dict):
        return authors
    author = source.get("author")
    return author if isinstance(author, str) and author.strip() else None


def _save(essay_id: str, record: dict[str, Any]) -> None:
    with sources_lock(essay_id):
        previous = _raw(essay_id)
        issued = max(
            issued_count(previous.get("short_ids_issued")),
            issued_count(record.get("short_ids_issued")),
        )
        prepared: list[dict[str, Any]] = []
        for item in record.get("entries") or ():
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            entry["authors"] = stored_authors(entry, _source_lookup(entry))
            prepared.append(entry)
        entries, issued = assign_short_ids(prepared, issued)
        stored: dict[str, Any] = {
            "written": record.get("written") is True,
            "entries": entries,
            "short_ids_issued": issued,
        }
        if gap := _text(record.get("gap")):
            stored["gap"] = gap
        write_json(sources_path(essay_id), stored, mkdir=True)


def list_written(essay_id: str) -> bool:
    return _raw(essay_id).get("written") is True


def raw_saved_entries(essay_id: str) -> list[dict[str, Any]]:
    """Stored citation-list entries without triggering a newer-file refresh."""
    record = _raw(essay_id)
    if record.get("written") is not True:
        return []
    return [dict(item) for item in record.get("entries") or () if isinstance(item, dict)]


def review_dir(essay_id: str) -> Path:
    return work_dir(essay_id) / "output" / "reviews"


def _resolve_note(raw: str, essay_id: str | None = None) -> Path | None:
    """Resolve a research-note path strictly inside review_dir(essay_id) (or Essay-writer)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    cleaned = raw.strip().replace("\\", "/")
    if "\x00" in cleaned:
        return None
    raw_parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if not raw_parts or any(part == ".." for part in raw_parts):
        return None
    base = (
        review_dir(essay_id).resolve()
        if essay_id
        else (workspace_root() / "Essay-writer").resolve()
    )
    raw_path = Path(cleaned)
    candidate = raw_path if raw_path.is_absolute() else workspace_root() / cleaned
    if is_link(candidate):
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(base):
        return None
    rel_parts = resolved.relative_to(base).parts
    if not rel_parts or any(part.startswith(".") for part in rel_parts):
        return None
    if resolved.name.casefold() in SETUP_SENSITIVE_FILES:
        return None
    return resolved


def _read_note(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _norm_official(value: str, key: str) -> str:
    return canonical_doi(value) if key == "doi" else re.sub(r"\s+", " ", value).strip().casefold()


def _official_from_source(source: dict[str, Any]) -> dict[str, str]:
    return {
        "source_id": _text(source.get("id")),
        **{key: _text(source.get(key)) for key in _OFFICIAL if key != "source_id"},
    }


def _official_from_entry(entry: dict[str, Any]) -> dict[str, str]:
    return {key: _text(entry.get(key)) for key in _OFFICIAL}


def _note_record_path(note_raw: str, essay_id: str | None = None) -> Path | None:
    if not note_raw.strip():
        return None
    path = _resolve_note(note_raw, essay_id)
    return path.with_name(f"{path.stem}.record.json") if path is not None else None


def _record_path_with_stem(
    essay_id: str, source_id: str, stem_fn: Callable[[str], str | None]
) -> Path | None:
    ident = stem_fn(source_id)
    return (
        (work_dir(essay_id) / "output" / "source-records" / f"{ident}.record.json")
        if ident
        else None
    )


def _source_record_path(essay_id: str, source_id: str) -> Path | None:
    return _record_path_with_stem(essay_id, source_id, safe_source_record_stem)


def _existing_source_record_path(essay_id: str, source_id: str) -> Path | None:
    path = _source_record_path(essay_id, source_id)
    if path is not None and path.is_file():
        return path
    if sys.platform != "win32":
        legacy = _record_path_with_stem(essay_id, source_id, legacy_source_record_stem)
        if legacy is not None and legacy != path and legacy.is_file():
            return legacy
    return None


def _present_official(data: dict[str, Any] | None) -> dict[str, str]:
    return (
        {key: _text(data.get(key)) for key in _OFFICIAL if key in data}
        if isinstance(data, dict)
        else {}
    )


def _file_digest(locator: str, essay_id: str | None = None) -> str:
    if not locator.strip():
        return ""
    if essay_id:
        try:
            _kind, path = locator_target(essay_id, locator)
        except ValueError:
            return ""
    else:
        path = _resolve_note(locator)
    if path is None or is_link(path) or not path.is_file():
        return ""
    try:
        return file_sha256(path)
    except OSError:
        return ""


def _source_payload(official: dict[str, str], locator: str, digest: str) -> dict[str, str]:
    return {
        **{key: _text(official.get(key)) for key in _OFFICIAL},
        "locator": locator,
        "file_sha256": digest,
    }


def _fill_note_record(
    note_raw: str,
    incoming: Mapping[str, str],
    essay_id: str | None = None,
    *,
    only_present_keys: bool = False,
) -> dict[str, str] | None:
    record_path = _note_record_path(note_raw, essay_id)
    if record_path is None:
        return None
    current = read_json(record_path)
    fields = _present_official(current if isinstance(current, dict) else None)
    changed = not record_path.is_file()
    for key in _OFFICIAL:
        if key in fields:
            continue
        if only_present_keys and key not in incoming:
            continue
        fields[key] = _text(incoming.get(key))
        changed = True
    if changed and (fields or not only_present_keys):
        write_json(record_path, {k: fields[k] for k in _OFFICIAL if k in fields}, mkdir=True)
    return fields


def _ensure_note_record(
    note_raw: str, official: dict[str, str], essay_id: str | None = None
) -> None:
    _fill_note_record(note_raw, official, essay_id, only_present_keys=False)


def _ensure_source_record(essay_id: str, source: dict[str, Any]) -> None:
    source_id = _text(source.get("id"))
    path = _source_record_path(essay_id, source_id)
    if path is None or _existing_source_record_path(essay_id, source_id) is not None:
        return
    locator = _text(source.get("locator"))
    write_json(
        path,
        _source_payload(_official_from_source(source), locator, _file_digest(locator, essay_id)),
        mkdir=True,
    )


def _load_source_record(essay_id: str, source_id: str) -> dict[str, Any] | None:
    path = _existing_source_record_path(essay_id, source_id)
    data = read_json(path) if path is not None else None
    return data if isinstance(data, dict) else None


def _opened_source(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    source_id = _text(entry.get("source_id"))
    locator = _text(entry.get("locator"))
    found_id = found_locator = None
    for source in all_gathered(essay_id) if gathered is None else gathered:
        if source_id and _text(source.get("id")) == source_id and found_id is None:
            found_id = source
        if locator and _text(source.get("locator")) == locator and found_locator is None:
            found_locator = source
    if found_locator is not None and _text(found_locator.get("id")) != source_id:
        return found_locator
    if found_id is not None:
        found_loc = _text(found_id.get("locator"))
        if (
            locator
            and found_loc
            and found_loc.replace("\\", "/").casefold() != locator.replace("\\", "/").casefold()
        ):
            return None
        return found_id
    return found_locator


def _store_list_official(
    essay_id: str,
    entry: dict[str, Any],
    official: dict[str, str],
    opened: dict[str, Any],
    locator: str,
) -> dict[str, str] | None:
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries = [dict(item) for item in record.get("entries") or ()]
        source_id, previous_locator = _text(entry.get("source_id")), _text(entry.get("locator"))
        found = next(
            (i for i in entries if source_id and _text(i.get("source_id")) == source_id), None
        ) or next(
            (
                i
                for i in entries
                if previous_locator and _text(i.get("locator")) == previous_locator
            ),
            None,
        )
        if found is None:
            return None
        found.update({key: official[key] for key in _OFFICIAL})
        if locator:
            found["locator"] = locator
        propagate_retraction(found, opened)
        style = (
            _text(record.get("referencing_style")) or _text(found.get("referencing_style")) or None
        )
        found["in_text"] = short_in_text(
            official["author"], official["year"], referencing_style=style, source=found
        )
        basis = {
            **opened,
            "id": official["source_id"],
            **{k: official[k] for k in _OFFICIAL if k != "source_id"},
        }
        found["reference"] = full_reference(basis, referencing_style=style)
        for key in _PRINT_FIELDS:
            found[key] = _text(opened.get(key))
        record["entries"] = entries
        _save(essay_id, record)
        return {
            key: _text(found.get(key)) for key in (*_OFFICIAL, "in_text", "reference", "locator")
        }


def _refresh_source_record(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, str] | None]:
    source_id = _text(entry.get("source_id"))
    opened = _opened_source(essay_id, entry, gathered=gathered)
    stored = _load_source_record(essay_id, source_id)
    if stored is None and opened is not None:
        _ensure_source_record(essay_id, opened)
        stored = _load_source_record(essay_id, source_id)
    if not isinstance(stored, dict):
        return {}, None
    if opened is None:
        return _present_official(stored), None
    locator = _text(opened.get("locator")) or _text(stored.get("locator"))
    digest = _file_digest(locator, essay_id)
    if not digest or digest == _text(stored.get("file_sha256")):
        return _present_official(stored), None
    official = _official_from_source(opened)
    if not official["source_id"]:
        official["source_id"] = source_id
    target_path = _source_record_path(essay_id, official["source_id"])
    if target_path is None:
        return _present_official(stored), None
    write_json(target_path, _source_payload(official, locator, digest), mkdir=True)
    if note_path := _note_record_path(_text(entry.get("note")), essay_id):
        write_json(note_path, {key: official[key] for key in _OFFICIAL}, mkdir=True)
    listed = _store_list_official(essay_id, entry, official, opened, locator)
    return {key: official[key] for key in _OFFICIAL}, listed


def _fill_note_gaps(
    note_raw: str, source_fields: dict[str, str], label: str, essay_id: str | None = None
) -> str:
    fields = _fill_note_record(note_raw, source_fields, essay_id, only_present_keys=True)
    if fields is None or any(key not in fields for key in _OFFICIAL):
        return NOTE_DETAIL_GAP.format(label=label)
    return ""


def _fields_conflict(
    entry: dict[str, Any],
    source_fields: dict[str, str],
    note_raw: str,
    essay_id: str | None = None,
) -> str:
    record_path = _note_record_path(note_raw, essay_id)
    note = _present_official(read_json(record_path) if record_path is not None else None)
    listed = _official_from_entry(entry)
    for key in _OFFICIAL:
        if key not in note:
            continue
        sides = [listed[key], note[key], *([source_fields[key]] if key in source_fields else [])]
        norms = [_norm_official(value, key) for value in sides]
        if any(item != norms[0] for item in norms[1:]):
            return FIELD_CONFLICT.format(label=_label(entry))
    return ""


def _present_entry(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    shown: dict[str, Any] = {key: entry.get(key, "") for key in _FROZEN}
    shown["note"] = _text(entry.get("note"))
    if short_id := _text(entry.get("short_id")):
        shown["short_id"] = short_id
    raw_authors = entry.get("authors")
    shown["authors"] = (
        [dict(item) for item in raw_authors if isinstance(item, dict)]
        if isinstance(raw_authors, list)
        else []
    )
    if source_id := _text(shown.get("source_id")):
        shown.update(part_names(source_id))
    path = _resolve_note(shown["note"], essay_id) if shown["note"] else None
    conflict = gap = ""
    if path is None or not path.is_file():
        gap = MISSING_NOTE.format(label=_label(shown))
    else:
        source_fields, listed = _refresh_source_record(essay_id, shown, gathered=gathered)
        if listed is not None:
            for key in (*_OFFICIAL, "in_text", "reference", "locator"):
                shown[key] = listed[key]
            if refreshed_id := _text(shown.get("source_id")):
                shown.update(part_names(refreshed_id))
        gap = _fill_note_gaps(shown["note"], source_fields, _label(shown), essay_id)
        conflict = _fields_conflict(shown, source_fields, shown["note"], essay_id)
    retracted = is_retracted_source(entry)
    if retracted:
        shown["retracted"] = True
        if notice := _text(entry.get("retraction_doi")):
            shown["retraction_doi"] = notice
        gap = f"{_label(shown)} has been retracted and cannot be used."
    shown.update(gap=gap, conflict=conflict, usable=(not gap and not conflict and not retracted))
    return shown


def load_citation_list(essay_id: str) -> dict[str, Any]:
    """The shared list. Bibliographic fields stay as stored. Gaps are read, not invented."""
    record = _raw(essay_id)
    raw_entries = record.get("entries") or []
    gathered = all_gathered(essay_id) if raw_entries else []
    entries = [_present_entry(essay_id, item, gathered=gathered) for item in raw_entries]
    gap = _text(record.get("gap"))
    if record.get("written") is True and not entries and not gap:
        gap = EMPTY_GAP
    return {"written": record.get("written") is True, "gap": gap, "entries": entries}


def _canonical_locator(record: Mapping[str, Any]) -> str:
    raw = _text(record.get("locator"))
    if not raw:
        for field in ("source_id", "id"):
            ident = _text(record.get(field))
            if ident.casefold().startswith("loc:"):
                raw = ident[4:].strip()
                break
    if not raw:
        return ""
    norm = posixpath.normpath(raw.replace("\\", "/")).lstrip("/")
    return "" if norm in {"", "."} else norm.casefold()


def _same_entry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    if same_source(left, right):
        return True
    left_doi, right_doi = canonical_doi(left.get("doi")), canonical_doi(right.get("doi"))
    if left_doi and right_doi and left_doi != right_doi:
        return False
    left_loc, right_loc = _canonical_locator(left), _canonical_locator(right)
    return bool(left_loc and right_loc and left_loc == right_loc)


def _is_bare_placeholder(source: Mapping[str, Any]) -> bool:
    raw_authors = source.get("authors")
    if isinstance(raw_authors, list) and any(
        (isinstance(item, str) and item.strip())
        or (isinstance(item, Mapping) and any(item.values()))
        for item in raw_authors
    ):
        return False
    return not any(
        _text(source.get(field)) for field in ("author", "year", "title", "doi", "url", "reference")
    )


def _is_stale_summary_stub(source: Mapping[str, Any]) -> bool:
    if _is_bare_placeholder(source):
        return True
    ident = _text(source.get("source_id") or source.get("id")).casefold()
    return ident.startswith("loc:") and not any(
        _text(source.get(field)) for field in ("author", "year", "doi", "reference")
    )


def _match(entries: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, Any] | None:
    return next((entry for entry in entries if _same_entry(entry, source)), None)


def _entry_from_source(
    source: dict[str, Any],
    note: str,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    author, year = _text(source.get("author")), _text(source.get("year"))
    entry: dict[str, Any] = {
        "source_id": _text(source.get("id")),
        "locator": _text(source.get("locator")),
        "author": author,
        "year": year,
        "title": _text(source.get("title")),
        "doi": _text(source.get("doi")),
        "in_text": short_in_text(author, year, referencing_style=referencing_style, source=source),
        "reference": full_reference(source, referencing_style=referencing_style),
        "note": note,
        **{key: _text(source.get(key)) for key in _PRINT_FIELDS},
    }
    propagate_retraction(entry, source)
    return entry


def _explicitly_verified(record: Mapping[str, Any], field: str) -> bool:
    if _text(record.get("conflict")):
        return False
    raw = record.get("field_sources")
    return (
        isinstance(raw, Mapping)
        and isinstance((mark := raw.get(field)), str)
        and mark in _VERIFIED_MARKS
    )


def _is_model_marked(record: Mapping[str, Any], field: str) -> bool:
    raw = record.get("field_sources")
    return isinstance(raw, Mapping) and raw.get(field) == "model"


def _is_duplicate_copy_locator(existing: str, incoming: str) -> bool:
    left = posixpath.normpath(existing.replace("\\", "/")).lstrip("/")
    right = posixpath.normpath(incoming.replace("\\", "/")).lstrip("/")
    if not left or not right or left.casefold() == right.casefold():
        return False
    left_dir, left_name = posixpath.split(left)
    right_dir, right_name = posixpath.split(right)
    if left_dir.casefold() != right_dir.casefold():
        return False
    left_stem, left_ext = posixpath.splitext(left_name)
    right_stem, right_ext = posixpath.splitext(right_name)
    return (
        left_ext.casefold() == ".pdf"
        and right_ext.casefold() == ".pdf"
        and bool(_DUP_PDF_SUFFIX_RE.search(left_stem))
        and _DUP_PDF_SUFFIX_RE.sub("", left_stem).casefold() == right_stem.casefold()
    )


def _should_repair_degraded(
    key: str, existing: str, incoming: Mapping[str, Any], candidate: str
) -> bool:
    if not existing or not candidate or _is_model_marked(incoming, key):
        return False
    if key == "author":
        return bool(_ET_AL_AUTHOR_RE.search(existing)) and not bool(
            _ET_AL_AUTHOR_RE.search(candidate)
        )
    if key == "title":
        if (
            ("\n" not in existing and "\r" not in existing)
            or "\n" in candidate
            or "\r" in candidate
        ):
            return False
        return " ".join(existing.split()).casefold() == " ".join(
            candidate.split()
        ).casefold() or _explicitly_verified(incoming, "title")
    return key == "locator" and _is_duplicate_copy_locator(existing, candidate)


def _freeze(previous: dict[str, Any], note: str) -> dict[str, Any]:
    kept = dict(previous)
    for key in _FROZEN:
        kept[key] = previous.get(key, "")
    kept["note"] = note or _text(previous.get("note"))
    return kept


def _enrich_frozen(
    previous: dict[str, Any],
    note: str,
    incoming: Mapping[str, Any],
    *,
    referencing_style: str | None = None,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    """Keep populated frozen fields intact while filling previously empty verified fields."""
    kept = _freeze(previous, note)
    enriched_official: dict[str, str] = {}
    repaired_from: dict[str, str] = {}
    propagate_retraction(kept, previous, incoming)
    if not isinstance(incoming, Mapping) or _text(incoming.get("conflict")):
        return kept, enriched_official, repaired_from
    if not _text(kept.get("source_id")) and (
        incoming_id := _text(incoming.get("id") or incoming.get("source_id"))
    ):
        kept["source_id"] = enriched_official["source_id"] = incoming_id
    enriched_biblio = False
    for key in (*_CORE_ENRICH_FIELDS, *_BIBLIO_ENRICH_FIELDS):
        existing = _text(kept.get(key))
        raw_value = _text(incoming.get(key)) or (author_text(incoming) if key == "author" else "")
        if existing:
            if not _should_repair_degraded(key, existing, incoming, raw_value):
                if key == "title" and ("\n" in existing or "\r" in existing):
                    kept["title"] = " ".join(existing.split())
                    enriched_biblio = True
                continue
            value = " ".join(raw_value.split()) if key == "title" else raw_value
            kept[key] = value
            if key == "author":
                kept.pop("authors", None)
            if key != "locator":
                enriched_biblio = True
            if key in _OFFICIAL:
                enriched_official[key] = value
                repaired_from[key] = existing
            continue
        if not raw_value or not field_is_known(incoming, key):
            continue
        if key in _CORE_ENRICH_FIELDS and not _explicitly_verified(incoming, key):
            continue
        kept[key] = raw_value
        if key != "locator":
            enriched_biblio = True
        if key in _OFFICIAL:
            enriched_official[key] = raw_value
    if enriched_biblio:
        if (
            not _text(kept.get("in_text"))
            or "author" in enriched_official
            or "year" in enriched_official
        ):
            if rebuilt_short := short_in_text(
                kept.get("author"),
                kept.get("year"),
                referencing_style=referencing_style,
                source=kept,
            ):
                kept["in_text"] = rebuilt_short
        basis: dict[str, Any] = {**kept, "id": _text(kept.get("source_id"))}
        if incoming.get("organisation") and not basis.get("organisation"):
            basis["organisation"] = incoming.get("organisation")
        if rebuilt_ref := full_reference(basis, referencing_style=referencing_style):
            kept["reference"] = rebuilt_ref
    return kept, enriched_official, repaired_from


def _sync_official_records(
    essay_id: str,
    entry: Mapping[str, Any],
    enriched_official: dict[str, str],
    repaired_from: Mapping[str, str] | None = None,
) -> None:
    if not enriched_official:
        return
    repaired = repaired_from or {}

    def _should_update(current: str, key: str) -> bool:
        if not current:
            return True
        prev = repaired.get(key)
        return bool(prev) and _norm_official(current, key) == _norm_official(prev or "", key)

    source_id = _text(entry.get("source_id"))
    paths = (
        _existing_source_record_path(essay_id, source_id) if source_id else None,
        _note_record_path(_text(entry.get("note")), essay_id),
    )
    for record_path in paths:
        if record_path is None or not record_path.is_file():
            continue
        data = read_json(record_path)
        if not isinstance(data, dict):
            continue
        changed = False
        for key, value in enriched_official.items():
            if _should_update(_text(data.get(key)), key):
                data[key] = value
                changed = True
        if changed:
            write_json(record_path, data, mkdir=True)


def all_gathered(essay_id: str) -> list[dict[str, Any]]:
    """Every gathered source on the full and summary research records."""
    rows = list(iter_research_sources(essay_id, depths=("full", "summary")))
    has_full = any(depth == "full" for depth, _ in rows)
    found: list[dict[str, Any]] = []
    for depth, item in rows:
        if depth == "summary" and has_full and _is_stale_summary_stub(item):
            continue
        existing = _match(found, item)
        if existing is None:
            found.append(item)
        elif is_retracted_source(item) and not is_retracted_source(existing):
            updated = dict(existing)
            propagate_retraction(updated, item)
            found[found.index(existing)] = updated
    return found


def entry_among(entries: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, Any] | None:
    return _match(entries, source)


def stored_entries(essay_id: str) -> list[dict[str, Any]]:
    return list(_raw(essay_id).get("entries") or ())


def note_file(entry: dict[str, Any] | None, essay_id: str | None = None) -> Path | None:
    if not isinstance(entry, dict) or not (raw := _text(entry.get("note"))):
        return None
    return _resolve_note(raw, essay_id)


def _new_saved_entry(
    source: dict[str, Any], notes: Mapping[str, str], referencing_style: str | None
) -> dict[str, Any]:
    added = _entry_from_source(
        source, notes.get(_text(source.get("id")), ""), referencing_style=referencing_style
    )
    added["authors"] = stored_authors(added, _source_lookup(source))
    return added


def receive_sources(
    essay_id: str,
    sources: list[dict[str, Any]],
    notes: dict[str, str],
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    """Add gathered sources to the one list. A source already listed keeps its entry and its note."""
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries: list[dict[str, Any]] = [dict(item) for item in record.get("entries") or ()]
        already: list[str] = []
        enriched_records: list[tuple[dict[str, Any], dict[str, str], dict[str, str]]] = []
        incoming_rows = [item for item in sources if isinstance(item, dict)]
        for source in incoming_rows:
            previous = _match(entries, source)
            note = notes.get(_text(source.get("id")), "")
            if previous is not None:
                kept_note = _text(previous.get("note")) or note
                replacement, enriched_official, repaired_from = _enrich_frozen(
                    previous, kept_note, source, referencing_style=referencing_style
                )
                author_basis = replacement if "author" in enriched_official else previous
                replacement["authors"] = stored_authors(author_basis, _source_lookup(source))
                entries[entries.index(previous)] = replacement
                if enriched_official:
                    enriched_records.append((replacement, enriched_official, repaired_from))
                already.append(ALREADY.format(label=_label(replacement)))
                continue
            entries.append(_new_saved_entry(source, notes, referencing_style))
        gathered_rows = all_gathered(essay_id)
        for source in gathered_rows:
            if _match(entries, source) is not None:
                continue
            if _is_bare_placeholder(source) or (incoming_rows and _is_stale_summary_stub(source)):
                continue
            entries.append(_new_saved_entry(source, notes, referencing_style))
        for source in (*incoming_rows, *gathered_rows):
            _ensure_source_record(essay_id, source)
        for entry in entries:
            _ensure_note_record(_text(entry.get("note")), _official_from_entry(entry), essay_id)
        for entry, enriched_official, repaired_from in enriched_records:
            _sync_official_records(essay_id, entry, enriched_official, repaired_from)
        _save(essay_id, {"written": True, "entries": entries, "gap": "" if entries else EMPTY_GAP})
    presented = load_citation_list(essay_id)
    presented["already"] = already
    return presented


def student_list_text(essay_id: str, *, referencing_style: str | None = None) -> str:
    return _fmt.format_student_list(
        load_citation_list(essay_id), referencing_style=referencing_style, empty_gap=EMPTY_GAP
    )


def _note_support(note_raw: str, essay_id: str | None = None) -> str:
    body = _read_note(_resolve_note(note_raw, essay_id)) if note_raw else ""
    return _fmt.note_support_from_body(body) if body else ""


def _printed_pages_label(essay_id: str, entry: Mapping[str, Any]) -> str:
    stored = entry.get("printed_pages")
    if isinstance(stored, (list, tuple)) and stored:
        return _fmt.format_printed_pages(stored)
    opened = printed_pages_for(dict(entry), essay_id)
    return _fmt.format_printed_pages(opened) if opened else "no printed pages"


def writer_source_line(
    essay_id: str,
    entry: Mapping[str, Any],
    *,
    gathered: Sequence[Mapping[str, Any]] | None = None,
    referencing_style: str | None = None,
) -> str:
    return _fmt.format_writer_source_line(
        entry,
        gathered=gathered,
        referencing_style=referencing_style,
        note_support=lambda note_raw: _note_support(note_raw, essay_id),
        load_gathered=lambda: all_gathered(essay_id),
        load_printed_pages=lambda: _printed_pages_label(essay_id, entry),
    )


def writer_sources_lines(essay_id: str, *, referencing_style: str | None = None) -> list[str]:
    if not list_written(essay_id):
        return []
    entries = _raw(essay_id).get("entries") or []
    gathered = all_gathered(essay_id)
    return [
        writer_source_line(essay_id, entry, gathered=gathered, referencing_style=referencing_style)
        for entry in entries
        if isinstance(entry, dict)
        and _text(entry.get("short_id"))
        and not is_retracted_source(entry)
    ]


def saved_source_id(essay_id: str, locator: str) -> str:
    """The id already stored for this file, or empty when this is the first sight."""
    raw = _text(locator).replace("\\", "/")
    if not _text(essay_id) or not raw:
        return ""
    root = work_dir(essay_id)
    listed = read_json(root / "sources.json")
    if isinstance(listed, dict) and (
        found := _fmt.source_id_for_locator(listed.get("entries"), raw)
    ):
        return found
    folder = root / "output" / "source-records"
    if not folder.is_dir():
        return ""
    for path in sorted(folder.glob("*.record.json")):
        if found := _fmt.source_id_for_locator([read_json(path)], raw):
            return found
    return ""


def abstract_lookup_fields(essay_id: str, locator: str) -> dict[str, str]:
    if not isinstance(locator, str) or not locator.strip():
        return {}
    return _fmt.lookup_fields_from_card(load_search_card(essay_id), locator)
