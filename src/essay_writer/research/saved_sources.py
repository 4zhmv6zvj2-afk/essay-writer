"""One saved sources for a sequence, written when critical review finishes.

The student research notes, the writer, and the reviewer all read this list.
Each entry keeps the gathered author, year, title, and DOI, the short
in-text citation, and the full Harvard reference line. Those two forms are
stored when the entry is written. Later steps copy them. They do not compose
a second wording. A newer uploaded file is the exception: the opened source,
the research note, and the saved sources all take the new source id, DOI,
author, year, and title, and the stored short form is taken from that refresh.

A saved entry also keeps a short id and structured authors. The short id
is assigned once and is not changed or reused. Authors are copied from the
look-up fields. An empty author list is filled when a later supply brings
an author or structured names. The official refresh fills it only from the
display author on the opened gathered source, because a gathered source
keeps no authors list.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from camp_cite import CitationCluster, CitationItem
from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    get_essay_style,
    normalize_essay_style,
    source_mapping_to_card,
)
from essay_writer.citations.cite_open import printed_pages_for
from essay_writer.citations.harvard import format_reference
from essay_writer.citations.textutil import PAREN, fold_name
from essay_writer.citations.writer_markers import is_reference_line, marker_ids
from essay_writer.research.search_state import load_gather_record, load_search_card
from essay_writer.research.sources import (
    ABSTRACT_FIELDS as KEPT_ON_ABSTRACT,
)
from essay_writer.research.sources import (
    assign_short_ids,
    author_text,
    canonical_doi,
    field_is_known,
    identifier_keys,
    is_retracted_source,
    issued_count,
    part_names,
    same_source,
    short_form,
    stable_source_id,
    stored_authors,
    stored_for_part,
    structured_authors,
    token_matches,
    token_overlap,
)
from essay_writer.research.sources import (
    text as _source_text,
)
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import file_lock, read_json, replace_text, write_json
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import locator_target, work_dir, workspace_root
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.state import load_state

# Fields the Harvard line is built from. The list keeps them so a later check
# reads the same journal, report, or plan the line was printed from.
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
MISSING_NOTE = "The research note for {label} is missing."
FIELD_CONFLICT = (
    "The stored details for {label} do not agree across the opened source, "
    "the research note, and the citation list."
)
NOTE_DETAIL_GAP = "The research note for {label} is missing a stored detail."
EMPTY_GAP = "No gathered source was saved."
NOT_WRITTEN = (
    "The citation list has not been written. The first draft waits until that list is saved."
)
NOTE_UNLISTED = (
    "A gathered research note is not on the citation list. "
    "The first draft waits until every note is listed."
)
ALREADY = "This source was already on the citation list: {label}."


_SOURCES_LOCK = "sources.json.lock"
SOURCES_NAME = "sources.json"
NO_PAPERS = (
    "The catalogs returned no papers for the confirmed question, "
    "so no sourced essay will be written."
)
UNFINISHED = "The gather is not finished."


def sources_path(essay_id: str) -> Path:
    """Path to a sequence's sources.json file."""
    return work_dir(essay_id) / SOURCES_NAME


def sources_path_in(folder: Path) -> Path:
    """Path to sources.json inside a sequence or staging folder."""
    return Path(folder) / SOURCES_NAME


def has_sources_file(folder: Path) -> bool:
    """True when ``folder`` holds a regular sources.json file."""
    path = sources_path_in(folder)
    return path.is_file() and not path.is_symlink()


def read_sources_entries(folder: Path) -> list[dict[str, Any]]:
    """Read raw dict entries from ``folder/sources.json`` without refresh."""
    path = sources_path_in(folder)
    if path.is_symlink():
        return []
    data = read_json(path)
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [dict(item) for item in entries if isinstance(item, dict)]


def _path(essay_id: str) -> Path:
    return sources_path(essay_id)


@contextmanager
def sources_lock(essay_id: str) -> Iterator[None]:
    """Exclusive cross-process lock for this sequence's sources.json."""
    with file_lock(_path(essay_id).with_name(_SOURCES_LOCK)):
        yield


def saved_research_works(essay_id: str) -> bool:
    """True when a gathered source, a source record, or a citation entry exists."""

    state = load_state(essay_id)
    research = state.get("research") if isinstance(state, dict) else None
    if isinstance(research, dict):
        for depth in ("summary", "full"):
            record = research.get(depth)
            sources = record.get("sources") if isinstance(record, dict) else None
            if isinstance(sources, list) and any(isinstance(item, dict) for item in sources):
                return True
    folder = work_dir(essay_id) / "output" / "source-records"
    if folder.is_dir() and any(path.is_file() for path in folder.glob("*.record.json")):
        return True
    entries = read_sources_entries(work_dir(essay_id))
    return bool(entries)


def empty_saved_gather(essay_id: str) -> bool:
    """True when sources.json is on disk and no work was saved."""
    path = sources_path(essay_id)
    if path.is_symlink() or read_json(path) is None:
        return False
    return not saved_research_works(essay_id)


def record_empty_gather(essay_id: str) -> None:
    """Remember an empty gather without writing a sourced saved sources."""
    path = sources_path(essay_id)
    with sources_lock(essay_id):
        if path.is_file():
            return
        write_json(path, _blank(), mkdir=True)


def draft_block_reason(essay_id: str) -> str | None:
    """Why a sourced list or a sourced draft must wait. None when it may proceed."""

    gather = load_gather_record(essay_id)
    if isinstance(gather, dict) and gather.get("blocked") is True:
        note = gather.get("note")
        if isinstance(note, str) and note.strip():
            return note.strip()
        return UNFINISHED
    if empty_saved_gather(essay_id):
        return NO_PAPERS
    return None


def _blank() -> dict[str, Any]:
    return {"written": False, "entries": []}


def _raw(essay_id: str) -> dict[str, Any]:
    data = read_json(_path(essay_id))
    if not isinstance(data, dict):
        return _blank()
    entries = data.get("entries")
    record = _blank()
    record["written"] = data.get("written") is True
    if isinstance(entries, list):
        record["entries"] = [dict(item) for item in entries if isinstance(item, dict)]
    gap = data.get("gap")
    if isinstance(gap, str):
        record["gap"] = gap
    record["short_ids_issued"] = issued_count(data.get("short_ids_issued"))
    return record


def _source_lookup(source: Mapping[str, Any] | None) -> object:
    """Look-up authors on a source. A list or a structured name wins over one display string."""
    if not isinstance(source, Mapping):
        return None
    authors = source.get("authors")
    if isinstance(authors, list) and authors:
        return authors
    if isinstance(authors, dict):
        return authors
    author = source.get("author")
    if isinstance(author, str) and author.strip():
        return author
    return None


def _save(essay_id: str, record: dict[str, Any]) -> None:
    """Store the entries as given. An id already on an entry is kept, and a new one takes the next.

    Each shipped caller carries a stored short id and a stored author list into
    this save: ``receive_sources`` through ``_freeze``, and ``_store_list_official``
    and ``attach_note`` with the entries already on disk. So this writes what it
    is handed. An entry's authors come from its own look-up fields, and the
    issue count never goes backwards.
    """
    with sources_lock(essay_id):
        previous = _raw(essay_id)
        issued = issued_count(previous.get("short_ids_issued"))
        issued = max(issued, issued_count(record.get("short_ids_issued")))
        prepared: list[dict[str, Any]] = []
        for item in record.get("entries") or []:
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            entry["authors"] = stored_authors(entry, _source_lookup(entry))
            prepared.append(entry)
        entries, issued = assign_short_ids(prepared, issued)
        stored: dict[str, Any] = {
            "written": record.get("written") is True,
            "entries": entries,
        }
        gap = record.get("gap")
        if isinstance(gap, str) and gap.strip():
            stored["gap"] = gap.strip()
        stored["short_ids_issued"] = issued
        write_json(_path(essay_id), stored, mkdir=True)


def list_written(essay_id: str) -> bool:
    return _raw(essay_id).get("written") is True


def raw_saved_entries(essay_id: str) -> list[dict[str, Any]]:
    """Stored citation-list entries without triggering a newer-file refresh."""
    record = _raw(essay_id)
    if record.get("written") is not True:
        return []
    return [dict(item) for item in record.get("entries") or [] if isinstance(item, dict)]


def _text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return ""


def _plugin_in_text(source: Mapping[str, Any], referencing_style: str) -> str:
    canon = normalize_essay_style(referencing_style)
    raw_id = _text(source.get("source_id") or source.get("id") or source.get("short_id")) or "S1"
    card = source_mapping_to_card(source, source_id=raw_id)
    plugin = get_essay_style(canon)
    plan = plugin.plan_document([card])
    cluster = CitationCluster(
        occurrence_id="list-0",
        form="parenthetical",
        items=(CitationItem(source_id=card.source_id),),
        position_index=0,
    )
    return plugin.render_cluster(cluster, plan).inline_text


def short_in_text(
    author: object,
    year: object,
    *,
    referencing_style: str | None = None,
    source: Mapping[str, Any] | None = None,
) -> str:
    """Short in-text citation stored on the entry. Defaults to Harvard (Cite Them Right, UK)."""
    if referencing_style is None or normalize_essay_style(referencing_style) == "harvard_ctr":
        return short_form({"author": author, "year": year})
    payload: dict[str, Any] = dict(source) if isinstance(source, Mapping) else {}
    if _text(author) and not _text(payload.get("author")):
        payload["author"] = _text(author)
    if _text(year) and not _text(payload.get("year")):
        payload["year"] = _text(year)
    if not _text(payload.get("author")) and not payload.get("authors"):
        return ""
    return _plugin_in_text(payload, referencing_style)


def full_reference(
    source: dict[str, Any],
    *,
    referencing_style: str | None = None,
) -> str:
    """Full reference line stored on the entry. Defaults to Harvard (Cite Them Right, UK)."""
    if referencing_style is None or normalize_essay_style(referencing_style) == "harvard_ctr":
        display_only = {key: value for key, value in source.items() if key != "authors"}
        return format_reference(display_only).text
    formatted, _runs = format_reference_for_style(source, referencing_style=referencing_style)
    return formatted


def _label(entry: dict[str, Any]) -> str:
    shown = _text(entry.get("in_text"))
    if shown:
        return shown
    author = _text(entry.get("author"))
    year = _text(entry.get("year"))
    if author and year:
        return f"{author} ({year})"
    return _text(entry.get("title")) or _text(entry.get("source_id")) or "this source"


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
    if candidate.is_symlink():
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


def review_dir(essay_id: str) -> Path:
    return work_dir(essay_id) / "output" / "reviews"


def note_files(essay_id: str) -> list[Path]:
    folder = review_dir(essay_id)
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("*.md") if path.is_file())


def _read_note(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _norm_official(value: str, key: str) -> str:
    if key == "doi":
        return canonical_doi(value)
    return re.sub(r"\s+", " ", value).strip().casefold()


def _official_from_source(source: dict[str, Any]) -> dict[str, str]:
    return {
        "source_id": _text(source.get("id")),
        "doi": _text(source.get("doi")),
        "author": _text(source.get("author")),
        "year": _text(source.get("year")),
        "title": _text(source.get("title")),
    }


def _official_from_entry(entry: dict[str, Any]) -> dict[str, str]:
    return {key: _text(entry.get(key)) for key in _OFFICIAL}


def _note_record_path(note_raw: str, essay_id: str | None = None) -> Path | None:
    """The note's own record. It is not stored inside the saved sources."""
    if not note_raw.strip():
        return None
    path = _resolve_note(note_raw, essay_id)
    if path is None:
        return None
    return path.with_name(f"{path.stem}.record.json")


def _source_record_path(essay_id: str, source_id: str) -> Path | None:
    """The opened source's own record. It is not stored inside the saved sources."""
    ident = source_id.strip().replace("\\", "_").replace("/", "_")
    if not ident or ident in {".", ".."}:
        return None
    return work_dir(essay_id) / "output" / "source-records" / f"{ident}.record.json"


def _present_official(data: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    return {key: _text(data.get(key)) for key in _OFFICIAL if key in data}


def _file_digest(locator: str, essay_id: str | None = None) -> str:
    if not locator.strip():
        return ""
    if essay_id:
        try:
            _kind, target = locator_target(essay_id, locator)
        except ValueError:
            return ""
        path = target
    else:
        path = _resolve_note(locator)
    if path is None or path.is_symlink() or not path.is_file():
        return ""
    try:
        return file_sha256(path)
    except OSError:
        return ""


def _source_payload(official: dict[str, str], locator: str, digest: str) -> dict[str, str]:
    body = {key: _text(official.get(key)) for key in _OFFICIAL}
    body["locator"] = locator
    body["file_sha256"] = digest
    return body


def _ensure_note_record(
    note_raw: str, official: dict[str, str], essay_id: str | None = None
) -> None:
    """Store the note's own copy when the note is written.

    A later heading is not read, and a stored field is not replaced from it.
    """
    record_path = _note_record_path(note_raw, essay_id)
    if record_path is None:
        return
    current = read_json(record_path)
    data = current if isinstance(current, dict) else {}
    stored: dict[str, str] = {}
    changed = not record_path.is_file()
    for key in _OFFICIAL:
        if key in data:
            stored[key] = _text(data.get(key))
            continue
        stored[key] = _text(official.get(key))
        changed = True
    if changed:
        write_json(record_path, stored, mkdir=True)


def _ensure_source_record(essay_id: str, source: dict[str, Any]) -> None:
    """Store the opened source's own copy once. A later edit does not move it."""
    path = _source_record_path(essay_id, _text(source.get("id")))
    if path is None or path.is_file():
        return
    locator = _text(source.get("locator"))
    payload = _source_payload(
        _official_from_source(source), locator, _file_digest(locator, essay_id)
    )
    write_json(path, payload, mkdir=True)


def _load_source_record(essay_id: str, source_id: str) -> dict[str, Any] | None:
    path = _source_record_path(essay_id, source_id)
    if path is None or not path.is_file():
        return None
    data = read_json(path)
    return data if isinstance(data, dict) else None


def _opened_source(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """The opened source for this entry. Heading text is not used.

    The source id is the link. A stored id that no longer matches is still the
    opened file when the locator is the one on the list, so that id can disagree.
    """
    source_id = _text(entry.get("source_id"))
    locator = _text(entry.get("locator"))
    found_id = None
    found_locator = None
    pool = all_gathered(essay_id) if gathered is None else gathered
    for source in pool:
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


def _refresh_official(entry: dict[str, Any], opened: dict[str, Any]) -> dict[str, str]:
    """Official fields for a newer file. The note heading is not read."""
    official = _official_from_source(opened)
    if not official["source_id"]:
        official["source_id"] = _text(entry.get("source_id"))
    return official


def _store_source_official(
    essay_id: str,
    official: dict[str, str],
    locator: str,
    digest: str,
) -> bool:
    path = _source_record_path(essay_id, official["source_id"])
    if path is None:
        return False
    write_json(path, _source_payload(official, locator, digest), mkdir=True)
    return True


def _store_note_official(
    note_raw: str, official: dict[str, str], essay_id: str | None = None
) -> bool:
    record_path = _note_record_path(note_raw, essay_id)
    if record_path is None:
        return False
    write_json(record_path, {key: official[key] for key in _OFFICIAL}, mkdir=True)
    return True


def _store_list_official(
    essay_id: str,
    entry: dict[str, Any],
    official: dict[str, str],
    opened: dict[str, Any],
    locator: str,
) -> dict[str, str] | None:
    """Write the list's own copy, including the short form taken from the refresh.

    The entry keeps the short id and the author list already on disk. The save
    that follows reads the entry's own display author, so an empty list fills
    from that author and a stored list is kept. The opened gathered source
    keeps no authors list, so structured names are not read here.
    """
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries = [dict(item) for item in record.get("entries") or []]
        source_id = _text(entry.get("source_id"))
        previous_locator = _text(entry.get("locator"))
        found = None
        for item in entries:
            if source_id and _text(item.get("source_id")) == source_id:
                found = item
                break
        if found is None:
            for item in entries:
                if previous_locator and _text(item.get("locator")) == previous_locator:
                    found = item
                    break
        if found is None:
            return None
        for key in _OFFICIAL:
            found[key] = official[key]
        if locator:
            found["locator"] = locator
        found["in_text"] = short_in_text(official["author"], official["year"])
        basis = dict(opened)
        basis["id"] = official["source_id"]
        for key in _OFFICIAL:
            if key != "source_id":
                basis[key] = official[key]
        found["reference"] = full_reference(basis)
        for key in _PRINT_FIELDS:
            found[key] = _text(opened.get(key))
        record["entries"] = entries
        _save(essay_id, record)
        stored = {key: _text(found.get(key)) for key in _OFFICIAL}
        stored["in_text"] = _text(found.get("in_text"))
        stored["reference"] = _text(found.get("reference"))
        stored["locator"] = _text(found.get("locator"))
        return stored


def _refresh_source_record(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, str] | None]:
    """The opened source's stored details, and the list copy when a newer file refreshed it.

    A published source does not change on its own. A newer file refreshes the
    opened source, the research note, and the saved sources together. The note
    heading is not read. A record that cannot be written stays as it was.
    """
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
    official = _refresh_official(entry, opened)
    if not _store_source_official(essay_id, official, locator, digest):
        return _present_official(stored), None
    _store_note_official(_text(entry.get("note")), official, essay_id)
    listed = _store_list_official(essay_id, entry, official, opened, locator)
    return {key: official[key] for key in _OFFICIAL}, listed


def _fill_note_gaps(
    note_raw: str, source_fields: dict[str, str], label: str, essay_id: str | None = None
) -> str:
    """Fill a missing note detail from the stored source. A heading is not read.

    A detail the source does not have yet stays a gap. It is not a conflict.
    """
    record_path = _note_record_path(note_raw, essay_id)
    if record_path is None:
        return NOTE_DETAIL_GAP.format(label=label)
    current = read_json(record_path)
    data = current if isinstance(current, dict) else {}
    fields = _present_official(data)
    changed = not record_path.is_file()
    for key in _OFFICIAL:
        if key in fields:
            continue
        if key not in source_fields:
            continue
        fields[key] = source_fields[key]
        changed = True
    if changed and fields:
        kept = {key: fields[key] for key in _OFFICIAL if key in fields}
        write_json(record_path, kept, mkdir=True)
    if any(key not in fields for key in _OFFICIAL):
        return NOTE_DETAIL_GAP.format(label=label)
    return ""


def _fields_conflict(
    entry: dict[str, Any],
    source_fields: dict[str, str],
    note_raw: str,
    essay_id: str | None = None,
) -> str:
    """Name a conflict when the stored copies disagree. A missing note detail is not one."""
    record_path = _note_record_path(note_raw, essay_id)
    note = _present_official(read_json(record_path) if record_path is not None else None)
    listed = _official_from_entry(entry)
    for key in _OFFICIAL:
        if key not in note:
            continue
        sides = [listed[key], note[key]]
        if key in source_fields:
            sides.append(source_fields[key])
        norms = [_norm_official(value, key) for value in sides]
        if any(item != norms[0] for item in norms[1:]):
            return FIELD_CONFLICT.format(label=_label(entry))
    return ""


def _part_names(source_id: str) -> dict[str, str]:
    """The opened file, the note, and the list entry, named with the role at the back."""
    return part_names(source_id)


def _present_entry(
    essay_id: str,
    entry: dict[str, Any],
    gathered: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    shown = {key: entry.get(key, "") for key in _FROZEN}
    shown["note"] = _text(entry.get("note"))
    short_id = _text(entry.get("short_id"))
    if short_id:
        shown["short_id"] = short_id
    raw_authors = entry.get("authors")
    shown["authors"] = (
        [dict(item) for item in raw_authors if isinstance(item, dict)]
        if isinstance(raw_authors, list)
        else []
    )
    source_id = _text(shown.get("source_id"))
    if source_id:
        shown.update(_part_names(source_id))
    path = _resolve_note(shown["note"], essay_id) if shown["note"] else None
    conflict = ""
    gap = ""
    if path is None or not path.is_file():
        gap = MISSING_NOTE.format(label=_label(shown))
    else:
        source_fields, listed = _refresh_source_record(essay_id, shown, gathered=gathered)
        if listed is not None:
            for key in (*_OFFICIAL, "in_text", "reference", "locator"):
                shown[key] = listed[key]
            if _text(shown.get("source_id")):
                shown.update(_part_names(_text(shown.get("source_id"))))
        gap = _fill_note_gaps(shown["note"], source_fields, _label(shown), essay_id)
        conflict = _fields_conflict(shown, source_fields, shown["note"], essay_id)
    retracted = is_retracted_source(entry)
    if retracted:
        shown["retracted"] = True
        notice = _text(entry.get("retraction_doi"))
        if notice:
            shown["retraction_doi"] = notice
        gap = f"{_label(shown)} has been retracted and cannot be used."
    shown["gap"] = gap
    shown["conflict"] = conflict
    shown["usable"] = not gap and not conflict and not retracted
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
    """Normalized relative locator path, including bare ``loc:`` identifiers."""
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
    if norm in {"", "."}:
        return ""
    return norm.casefold()


def _same_entry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """True when two entries or sources name the same work by identity or canonical locator."""
    if same_source(left, right):
        return True
    left_doi = canonical_doi(left.get("doi"))
    right_doi = canonical_doi(right.get("doi"))
    if left_doi and right_doi and left_doi != right_doi:
        return False
    left_loc = _canonical_locator(left)
    right_loc = _canonical_locator(right)
    return bool(left_loc and right_loc and left_loc == right_loc)


def _is_bare_placeholder(source: Mapping[str, Any]) -> bool:
    """True when a row has no bibliographic metadata at all (bare locator stub)."""
    raw_authors = source.get("authors")
    has_authors = isinstance(raw_authors, list) and any(
        (isinstance(item, str) and item.strip())
        or (isinstance(item, Mapping) and any(item.values()))
        for item in raw_authors
    )
    if has_authors:
        return False
    return not any(
        _text(source.get(field)) for field in ("author", "year", "title", "doi", "url", "reference")
    )


def _is_stale_summary_stub(source: Mapping[str, Any]) -> bool:
    """True for a blank or bare ``loc:`` summary stub without verified metadata."""
    if _is_bare_placeholder(source):
        return True
    ident = _text(source.get("source_id") or source.get("id")).casefold()
    if not ident.startswith("loc:"):
        return False
    return not any(_text(source.get(field)) for field in ("author", "year", "doi", "reference"))


def _match(entries: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, Any] | None:
    """The entry that names this work. A shared title is not enough."""
    for entry in entries:
        if _same_entry(entry, source):
            return entry
    return None


def _entry_from_source(
    source: dict[str, Any],
    note: str,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    author = _text(source.get("author"))
    year = _text(source.get("year"))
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
    }
    for key in _PRINT_FIELDS:
        entry[key] = _text(source.get(key))
    if is_retracted_source(source):
        entry["retracted"] = True
        retraction_doi = _text(source.get("retraction_doi"))
        if retraction_doi:
            entry["retraction_doi"] = retraction_doi
    return entry


_CORE_ENRICH_FIELDS = ("author", "year", "title")
_BIBLIO_ENRICH_FIELDS = ("locator", "doi", *_PRINT_FIELDS)
_VERIFIED_MARKS = frozenset({"lookup", "file", "opened", "note"})
_ET_AL_AUTHOR_RE = re.compile(r"(?i)\bet\s+al\.?(?:\s|$)")
_DUP_PDF_SUFFIX_RE = re.compile(r"-\d+$")


def _explicitly_verified(record: Mapping[str, Any], field: str) -> bool:
    """True when ``field_sources`` records verified provenance (lookup, file, opened, note)."""
    if _text(record.get("conflict")):
        return False
    raw = record.get("field_sources")
    if not isinstance(raw, Mapping):
        return False
    mark = raw.get(field)
    return isinstance(mark, str) and mark in _VERIFIED_MARKS


def _is_model_marked(record: Mapping[str, Any], field: str) -> bool:
    raw = record.get("field_sources")
    return isinstance(raw, Mapping) and raw.get(field) == "model"


def _is_duplicate_copy_locator(existing: str, incoming: str) -> bool:
    """True when existing is a '-N.pdf' duplicate of incoming's canonical '.pdf' in the same dir."""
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
    if left_ext.casefold() != ".pdf" or right_ext.casefold() != ".pdf":
        return False
    if not _DUP_PDF_SUFFIX_RE.search(left_stem):
        return False
    return _DUP_PDF_SUFFIX_RE.sub("", left_stem).casefold() == right_stem.casefold()


def _should_repair_degraded(
    key: str, existing: str, incoming: Mapping[str, Any], candidate: str
) -> bool:
    """True when a populated frozen field is structurally degraded and incoming repairs it."""
    if not existing or not candidate or _is_model_marked(incoming, key):
        return False
    if key == "author":
        return bool(_ET_AL_AUTHOR_RE.search(existing)) and not bool(
            _ET_AL_AUTHOR_RE.search(candidate)
        )
    if key == "title":
        if "\n" not in existing and "\r" not in existing:
            return False
        collapsed_existing = " ".join(existing.split()).casefold()
        collapsed_candidate = " ".join(candidate.split()).casefold()
        return (
            "\n" not in candidate
            and "\r" not in candidate
            and (
                collapsed_existing == collapsed_candidate or _explicitly_verified(incoming, "title")
            )
        )
    if key == "locator":
        return _is_duplicate_copy_locator(existing, candidate)
    return False


def _freeze(previous: dict[str, Any], note: str) -> dict[str, Any]:
    """Keep the stored citation. A later supply does not rewrite author, year, or wording."""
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
    if not isinstance(incoming, Mapping) or _text(incoming.get("conflict")):
        return kept, enriched_official, repaired_from
    if is_retracted_source(incoming):
        kept["retracted"] = True
        notice = _text(incoming.get("retraction_doi"))
        if notice:
            kept["retraction_doi"] = notice
    if not _text(kept.get("source_id")):
        incoming_id = _text(incoming.get("id") or incoming.get("source_id"))
        if incoming_id:
            kept["source_id"] = incoming_id
            enriched_official["source_id"] = incoming_id
    enriched_biblio = False
    for key in (*_CORE_ENRICH_FIELDS, *_BIBLIO_ENRICH_FIELDS):
        existing = _text(kept.get(key))
        raw_value = _text(incoming.get(key))
        if not raw_value and key == "author":
            raw_value = author_text(incoming)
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
        if not field_is_known(incoming, key):
            continue
        if key in _CORE_ENRICH_FIELDS and not _explicitly_verified(incoming, key):
            continue
        value = raw_value
        if not value:
            continue
        kept[key] = value
        if key != "locator":
            enriched_biblio = True
        if key in _OFFICIAL:
            enriched_official[key] = value
    if enriched_biblio:
        if (
            not _text(kept.get("in_text"))
            or "author" in enriched_official
            or "year" in enriched_official
        ):
            rebuilt_short = short_in_text(
                kept.get("author"),
                kept.get("year"),
                referencing_style=referencing_style,
                source=kept,
            )
            if rebuilt_short:
                kept["in_text"] = rebuilt_short
        basis: dict[str, Any] = dict(kept)
        basis["id"] = _text(kept.get("source_id"))
        if incoming.get("organisation") and not basis.get("organisation"):
            basis["organisation"] = incoming.get("organisation")
        rebuilt_ref = full_reference(basis, referencing_style=referencing_style)
        if rebuilt_ref:
            kept["reference"] = rebuilt_ref
    return kept, enriched_official, repaired_from


def _sync_official_records(
    essay_id: str,
    entry: Mapping[str, Any],
    enriched_official: dict[str, str],
    repaired_from: Mapping[str, str] | None = None,
) -> None:
    """Sync empty or repaired degraded official slots on sibling source/note records.

    Updates a sibling slot only when it is empty or matches the pre-repair degraded
    value recorded in ``repaired_from``, preserving detection of external tampering.
    """
    if not enriched_official:
        return
    repaired = repaired_from or {}

    def _should_update(current: str, key: str) -> bool:
        if not current:
            return True
        previous_degraded = repaired.get(key)
        if not previous_degraded:
            return False
        return _norm_official(current, key) == _norm_official(previous_degraded, key)

    source_id = _text(entry.get("source_id"))
    source_path = _source_record_path(essay_id, source_id) if source_id else None
    if source_path is not None and source_path.is_file():
        data = read_json(source_path)
        if isinstance(data, dict):
            changed = False
            for key, value in enriched_official.items():
                if _should_update(_text(data.get(key)), key):
                    data[key] = value
                    changed = True
            if changed:
                write_json(source_path, data, mkdir=True)
    note_path = _note_record_path(_text(entry.get("note")), essay_id)
    if note_path is not None and note_path.is_file():
        data = read_json(note_path)
        if isinstance(data, dict):
            changed = False
            for key, value in enriched_official.items():
                if _should_update(_text(data.get(key)), key):
                    data[key] = value
                    changed = True
            if changed:
                write_json(note_path, data, mkdir=True)


def all_gathered(essay_id: str) -> list[dict[str, Any]]:
    """Every gathered source on the full and summary research records.

    Full research takes precedence over summary when both name the same work,
    and stale bare-locator summary stubs are omitted once full supplies sources.
    """

    state = load_state(essay_id)
    research = state.get("research") if isinstance(state, dict) else None
    found: list[dict[str, Any]] = []
    if not isinstance(research, dict):
        return found
    full_record = research.get("full")
    raw_full = full_record.get("sources") if isinstance(full_record, dict) else None
    has_full = isinstance(raw_full, list) and any(isinstance(item, dict) for item in raw_full)
    for depth in ("full", "summary"):
        record = research.get(depth)
        if not isinstance(record, dict):
            continue
        sources = record.get("sources")
        if not isinstance(sources, list):
            continue
        for item in sources:
            if not isinstance(item, dict):
                continue
            if depth == "summary" and has_full and _is_stale_summary_stub(item):
                continue
            if _match(found, item) is None:
                found.append(item)
    return found


def _paper_matches_entry(entry: Mapping[str, Any], paper: Mapping[str, Any]) -> bool:
    """True when a saved-sources entry corresponds to a roll-forward paper row."""
    probe = dict(paper)
    raw_path = probe.get("path")
    if isinstance(raw_path, str) and raw_path.strip() and not _text(probe.get("locator")):
        probe["locator"] = raw_path.strip().replace("\\", "/")
    if not isinstance(probe.get("url"), str):
        oa = probe.get("oa_url")
        if isinstance(oa, str) and oa.strip():
            probe["url"] = oa.strip()
    entry_doi = canonical_doi(entry.get("doi"))
    paper_doi = canonical_doi(probe.get("doi"))
    if entry_doi and paper_doi and entry_doi != paper_doi:
        return False
    if _same_entry(entry, probe):
        return True
    entry_copy = dict(entry)
    if not _text(entry_copy.get("id")) and _text(entry_copy.get("source_id")):
        entry_copy["id"] = _text(entry_copy.get("source_id"))
    return token_overlap(entry_copy, probe)


def _unlink_review_copy(note_raw: str, essay_id: str) -> None:
    """Remove a dropped entry's copied review markdown and sibling files under reviews/."""
    note_path = _resolve_note(note_raw, essay_id)
    if note_path is None:
        return
    base = review_dir(essay_id).resolve()
    candidates = (
        note_path,
        note_path.with_name(f"{note_path.stem}.record.json"),
        note_path.with_suffix(".docx"),
    )
    for candidate in candidates:
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(base):
            continue
        candidate.unlink(missing_ok=True)


def prune_dropped_source(essay_id: str, paper: Mapping[str, Any]) -> bool:
    """Remove a dropped or replaced paper from this sequence's sources.json and reviews/.

    Preserves ``short_ids_issued`` so removed short ids are never reused, and
    never touches files outside this sequence's folder (such as shared uploads/).
    """
    if not _path(essay_id).is_file():
        return False
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries = list(record.get("entries") or [])
        kept: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        for entry in entries:
            if _paper_matches_entry(entry, paper):
                removed.append(entry)
            else:
                kept.append(entry)
        if not removed:
            return False
        updated: dict[str, Any] = {
            "written": record.get("written") is True,
            "entries": kept,
            "short_ids_issued": record.get("short_ids_issued"),
        }
        gap = record.get("gap")
        if isinstance(gap, str) and gap.strip():
            updated["gap"] = gap.strip()
        _save(essay_id, updated)
    kept_notes = {
        resolved
        for item in kept
        if (resolved := _resolve_note(_text(item.get("note")), essay_id)) is not None
    }
    for entry in removed:
        note_raw = _text(entry.get("note"))
        if not note_raw:
            continue
        resolved = _resolve_note(note_raw, essay_id)
        if resolved is not None and resolved not in kept_notes:
            _unlink_review_copy(note_raw, essay_id)
    return True


def entry_among(entries: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, Any] | None:
    """The entry in this batch that names the same gathered source."""
    return _match(entries, source)


def stored_entries(essay_id: str) -> list[dict[str, Any]]:
    """Raw stored entries from sources.json in a single disk read."""
    return list(_raw(essay_id).get("entries") or [])


def matching_entry(essay_id: str, source: dict[str, Any]) -> dict[str, Any] | None:
    """The stored entry for this source, or None when the list does not have it yet."""
    if not isinstance(source, dict):
        return None
    return _match(stored_entries(essay_id), source)


def note_file(entry: dict[str, Any] | None, essay_id: str | None = None) -> Path | None:
    """The research note a stored entry points at."""
    if not isinstance(entry, dict):
        return None
    raw = _text(entry.get("note"))
    if not raw:
        return None
    return _resolve_note(raw, essay_id)


def receive_sources(
    essay_id: str,
    sources: list[dict[str, Any]],
    notes: dict[str, str],
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    """Add gathered sources to the one list. A source already listed keeps its entry and its note.

    ``notes`` maps a source id to the research-note path written for this supply.
    An empty supply still records the list, with the gap visible.
    """
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries: list[dict[str, Any]] = [dict(item) for item in record.get("entries") or []]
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
                index = entries.index(previous)
                entries[index] = replacement
                if enriched_official:
                    enriched_records.append((replacement, enriched_official, repaired_from))
                already.append(ALREADY.format(label=_label(replacement)))
                continue
            ident = _text(source.get("id"))
            added = _entry_from_source(
                source, notes.get(ident, ""), referencing_style=referencing_style
            )
            added["authors"] = stored_authors(added, _source_lookup(source))
            entries.append(added)
        gathered_rows = all_gathered(essay_id)
        for source in gathered_rows:
            if _match(entries, source) is not None:
                continue
            if _is_bare_placeholder(source) or (incoming_rows and _is_stale_summary_stub(source)):
                continue
            ident = _text(source.get("id"))
            added = _entry_from_source(
                source, notes.get(ident, ""), referencing_style=referencing_style
            )
            added["authors"] = stored_authors(added, _source_lookup(source))
            entries.append(added)
        remembered: list[dict[str, Any]] = [*incoming_rows, *gathered_rows]
        for source in remembered:
            _ensure_source_record(essay_id, source)
        for entry in entries:
            _ensure_note_record(_text(entry.get("note")), _official_from_entry(entry), essay_id)
        for entry, enriched_official, repaired_from in enriched_records:
            _sync_official_records(essay_id, entry, enriched_official, repaired_from)
        gap = ""
        if not entries:
            gap = EMPTY_GAP
        saved = {"written": True, "entries": entries, "gap": gap}
        _save(essay_id, saved)
    presented = load_citation_list(essay_id)
    presented["already"] = already
    return presented


def uncovered_notes(essay_id: str) -> list[str]:
    """Research notes on disk that no list entry points at."""
    listed = {
        Path(_text(entry.get("note"))).name
        for entry in _raw(essay_id).get("entries") or []
        if _text(entry.get("note"))
    }
    return [path.name for path in note_files(essay_id) if path.name not in listed]


def unfinished_stage_reason(essay_id: str) -> str | None:
    """Critical review is unfinished while a gathered note has no list entry."""
    if uncovered_notes(essay_id):
        return (
            "A gathered research note is not on the citation list. "
            "This step is not finished until every note is listed."
        )
    return None


def first_write_block(essay_id: str) -> dict[str, Any] | None:
    """Refuse the first draft when the list is missing, or a note is not on it.

    A gather that is still short of its floor, or that came back empty, or that
    stopped because a look-up was refused, also waits. A finished short gather
    does not.
    """

    waiting = draft_block_reason(essay_id)
    if waiting:
        return refuse(
            "saved-sources",
            waiting,
            next="Wait for the saved sources list to finish writing, then try this step again.",
            stored=False,
            advanced=False,
        )
    if all_gathered(essay_id) and not list_written(essay_id):
        return refuse(
            "saved-sources",
            NOT_WRITTEN,
            next="Complete the critical review step to write the saved sources list, then try again.",
            stored=False,
            advanced=False,
        )
    if uncovered_notes(essay_id):
        return refuse(
            "saved-sources",
            NOTE_UNLISTED,
            next="Add every gathered source note to the saved sources list before continuing.",
            stored=False,
            advanced=False,
        )
    if list_written(essay_id):
        named = [
            _text(entry.get("conflict"))
            for entry in load_citation_list(essay_id)["entries"]
            if _text(entry.get("conflict"))
        ]
        if named:
            return refuse(
                "saved-sources",
                " ".join(named),
                next="Resolve the conflicting source details above, then save the step again.",
                stored=False,
                advanced=False,
            )
    return None


def _usable(essay_id: str) -> list[dict[str, Any]] | None:
    """Usable entries, or None when the list has not been written.

    An empty list is returned as an empty list, so a missing source is not filled
    from a second name match.
    """
    if not list_written(essay_id):
        return None
    return [
        entry for entry in load_citation_list(essay_id)["entries"] if entry.get("usable") is True
    ]


def usable_sources(essay_id: str) -> list[dict[str, Any]] | None:
    """Writer gate. Usable entries only. None when critical review has not written the list."""
    rows = _usable(essay_id)
    if rows is None:
        return None
    sources: list[dict[str, Any]] = []
    for entry in rows:
        row = {
            "id": entry.get("source_id"),
            "short_id": entry.get("short_id", ""),
            "authors": entry.get("authors", []),
            "author": entry.get("author"),
            "year": entry.get("year"),
            "title": entry.get("title"),
            "doi": entry.get("doi"),
            "locator": entry.get("locator"),
            "in_text": entry.get("in_text"),
            "reference": entry.get("reference"),
        }
        for key in _PRINT_FIELDS:
            value = _text(entry.get(key))
            if value:
                row[key] = value
        sources.append(row)
    return sources


def _wording_matches(token: str, entry: dict[str, Any]) -> bool:
    """Alternate wording matching is removed; only source id or stored short form matches."""
    del token, entry
    return False


def _stored_for_part(part: str, rows: list[dict[str, Any]]) -> str | None:
    """The stored short form for this parenthesis part."""
    return stored_for_part(part, rows, _wording_matches)


def use_stored_short_form(essay_id: str, text: str) -> str:
    """Replace an in-essay citation with the short form stored on its list entry.

    The entry is found by source id. A different wording is not kept. Nothing
    is copied from a research-note heading.
    """
    if not isinstance(text, str) or not text:
        return text
    rows = _usable(essay_id)
    if not rows:
        return text

    def replace(match: re.Match[str]) -> str:
        parts = [part.strip() for part in match.group(1).split(";") if part.strip()]
        if not parts:
            return match.group(0)
        rewritten: list[str] = []
        changed = False
        for part in parts:
            stored = _stored_for_part(part, rows)
            if stored is None:
                rewritten.append(part)
                continue
            rewritten.append(stored)
            if fold_name(part).casefold() != fold_name(stored).casefold():
                changed = True
        if not changed:
            return match.group(0)
        return "(" + "; ".join(rewritten) + ")"

    return PAREN.sub(replace, text)


def reference_entries_for_token(essay_id: str, token: str) -> list[dict[str, Any]]:
    """List entries this token names, keyed by source id.

    A source id returns that one entry. The stored short form is next, and it
    beats a co-author wording. When several works store that form, every one
    of those entries is returned and none of them is chosen as the match.
    Another wording is used only when it names exactly one stored form.
    """
    rows = _usable(essay_id)
    if not rows:
        return []
    folded = fold_name(token).casefold().strip().rstrip(".")
    by_id = [entry for entry in rows if folded in identifier_keys(entry)]
    if len(by_id) == 1:
        return by_id
    if len(by_id) > 1:
        return []
    short = [entry for entry in rows if token_matches(folded, entry)]
    if short:
        return short
    return [entry for entry in rows if _wording_matches(folded, entry)]


def match_token(essay_id: str, token: str) -> dict[str, Any] | None:
    """The one list entry for this token. None when the token is not one work.

    Look-up uses the source id. A short form is used only when it is stored
    for a single work. A shared short form does not return the first work.
    """
    hits = reference_entries_for_token(essay_id, token)
    if len(hits) == 1:
        return hits[0]
    return None


def entry_for_short_id(essay_id: str, short_id: str) -> dict[str, Any] | None:
    """The one usable list entry matching this short id (e.g. 'S1'), or None."""
    target = short_id.strip() if isinstance(short_id, str) else ""
    if not target:
        return None
    rows = _usable(essay_id)
    if not rows:
        return None
    hits = [entry for entry in rows if _text(entry.get("short_id")) == target]
    return hits[0] if len(hits) == 1 else None


def match_source(essay_id: str, source: dict[str, Any]) -> dict[str, Any] | None:
    if not list_written(essay_id):
        return None
    return _match(load_citation_list(essay_id)["entries"], source)


def stored_in_text(essay_id: str, source: dict[str, Any]) -> str | None:
    """The short citation stored for this source. None when the list does not list it."""
    if not list_written(essay_id):
        return None
    entry = _match(
        [item for item in load_citation_list(essay_id)["entries"] if item.get("usable")], source
    )
    if entry is None:
        return None
    text = _text(entry.get("in_text"))
    return text or None


def stored_reference_lines(
    essay_id: str,
    sources: list[object],
    pack: dict[str, object],
) -> list[str] | None:
    """Reference lines for citations actually used, copied from the list.

    None when the list has not been written, so an older file keeps its own lines.
    """
    rows = _usable(essay_id)
    if rows is None:
        return None

    ids: list[str] = []
    seen_ids: set[str] = set()
    sections = pack.get("sections") if isinstance(pack, dict) else None
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            body = section.get("body")
            if isinstance(body, str):
                for short_id in marker_ids(body):
                    target = short_id.strip()
                    if target and target not in seen_ids:
                        seen_ids.add(target)
                        ids.append(target)
    lines: list[str] = []
    seen: set[str] = set()
    if ids:
        by_short_id: dict[str, list[dict[str, Any]]] = {}
        for entry in rows:
            sid = _text(entry.get("short_id"))
            if sid:
                by_short_id.setdefault(sid, []).append(entry)
        for short_id in ids:
            hits = by_short_id.get(short_id) or []
            found_entry = hits[0] if len(hits) == 1 else None
            line = _text(found_entry.get("reference")) if found_entry else ""
            if line and line not in seen:
                seen.add(line)
                lines.append(line)
        return lines if lines else None
    for source in sources:
        if not isinstance(source, dict):
            continue
        matched = _match(rows, source)
        if matched is None:
            continue
        line = _text(matched.get("reference"))
        if line and line not in seen:
            seen.add(line)
            lines.append(line)
    if lines:
        return lines
    return None


def reviewer_sources(essay_id: str) -> list[dict[str, Any]] | None:
    """The same entries the writer uses. None when the list has not been written."""
    return usable_sources(essay_id)


def research_note_for(essay_id: str, source_id: str, *, seat: str) -> dict[str, Any]:
    """Read the note an entry points at. The writer and the reviewer do not create one."""
    del seat
    presented = load_citation_list(essay_id)
    found = None
    for entry in presented["entries"]:
        if _text(entry.get("source_id")) == source_id.strip():
            found = entry
            break
    if found is None:
        return {"found": False, "text": "", "gap": "", "invented": False}
    path = _resolve_note(_text(found.get("note")), essay_id) if _text(found.get("note")) else None
    return {
        "found": True,
        "text": _read_note(path),
        "gap": _text(found.get("gap")),
        "conflict": _text(found.get("conflict")),
        "usable": found.get("usable") is True,
        "invented": False,
    }


def attach_note(essay_id: str, source_id: str, prose: str) -> dict[str, Any]:
    """Point the existing entry at a note the caller wrote. Author and year stay as stored."""
    with sources_lock(essay_id):
        record = _raw(essay_id)
        entries = [dict(item) for item in record.get("entries") or []]
        target = None
        for entry in entries:
            if _text(entry.get("source_id")) == source_id.strip():
                target = entry
                break
        if target is None:
            return refuse(
                "saved-sources",
                "That source is not in the saved sources. Nothing was written.",
                wrote=False,
                next="Add that source to the saved sources, then try this step again.",
            )
        note = _text(target.get("note"))
        if not note:
            return refuse(
                "saved-sources",
                "That saved-sources entry has no research note to point at. Nothing was written.",
                wrote=False,
                next="Add a research note for that source, then try again.",
            )
        path = _resolve_note(note, essay_id)
        if path is None:
            return refuse(
                "saved-sources",
                "That saved-sources entry points outside this essay's reviews folder. Nothing was written.",
                wrote=False,
                next="Use a research note inside this essay's reviews folder.",
            )
        replace_text(path, prose if prose.endswith("\n") else prose + "\n", mkdir=True)
        _ensure_note_record(note, _official_from_entry(target), essay_id)
        _save(essay_id, {"written": True, "entries": entries, "gap": record.get("gap") or ""})
    shown = load_citation_list(essay_id)
    shown["wrote"] = True
    shown["invented"] = False
    return shown


def student_list_text(
    essay_id: str,
    *,
    referencing_style: str | None = None,
) -> str:
    """Plain list for the research notes the student already receives."""
    presented = load_citation_list(essay_id)
    lines = ["Citation list"]
    entries = presented["entries"]
    if not entries:
        lines.append(_text(presented.get("gap")) or EMPTY_GAP)
        return "\n".join(lines)
    canon = normalize_essay_style(referencing_style) if referencing_style is not None else None
    for entry in entries:
        if canon is not None and canon != "harvard_ctr":
            in_text = short_in_text(
                entry.get("author"),
                entry.get("year"),
                referencing_style=canon,
                source=entry,
            ) or _text(entry.get("in_text"))
            reference = full_reference(entry, referencing_style=canon) or _text(
                entry.get("reference")
            )
        else:
            in_text = _text(entry.get("in_text"))
            reference = _text(entry.get("reference"))
        if in_text:
            lines.append(in_text)
        if reference:
            lines.append(reference)
        source_id = _text(entry.get("source_id"))
        if source_id:
            names = _part_names(source_id)
            lines.append(names["part_source"])
            lines.append(names["part_note"])
            lines.append(names["part_list"])
        note_name = Path(_text(entry.get("note"))).name if _text(entry.get("note")) else ""
        if note_name:
            lines.append(f"Research note: {note_name}")
        elif _text(entry.get("source_id")):
            lines.append(f"Research note: {_text(entry.get('source_id'))}")
        if _text(entry.get("gap")):
            lines.append(_text(entry.get("gap")))
        if _text(entry.get("conflict")):
            lines.append(_text(entry.get("conflict")))
    return "\n".join(lines)


_SUPPORT_FIT = re.compile(r"^\s*(?:[-*#]+\s*)?(?:fit|supports)\s*[.:]\s*(.+)$", re.IGNORECASE)
_SUPPORT_SECONDARY = re.compile(
    r"^\s*(?:[-*#]+\s*)?(?:what it adds|aim|aims|findings)\s*[.:]\s*(.+)$", re.IGNORECASE
)
_NOTE_META = re.compile(
    r"^\s*(?:source id|doi|author|year|title|short citation|critical note)\s*[:.]",
    re.IGNORECASE,
)


def _clean_slot(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("·", "-")).strip()


def _first_sentence(value: str) -> str:
    cleaned = _clean_slot(value)
    if not cleaned:
        return ""
    match = re.search(r"(?<=[.!?])\s+", cleaned)
    return cleaned[: match.start()].strip() if match else cleaned


def _entry_authors(entry: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = entry.get("authors")
    if isinstance(raw, list):
        kept = [
            {
                k: str(v).strip()
                for k, v in item.items()
                if isinstance(k, str) and isinstance(v, str)
            }
            for item in raw
            if isinstance(item, Mapping)
        ]
        kept = [
            item
            for item in kept
            if item.get("family") or item.get("organisation") or item.get("given")
        ]
        if kept:
            return kept
    author = _text(entry.get("author"))
    if author:
        return structured_authors(author)
    return []


def _writer_label(
    entry: Mapping[str, Any],
    authors: list[dict[str, str]],
    *,
    referencing_style: str | None = None,
) -> str:
    names = [
        item.get("family") or item.get("organisation") or item.get("given") or ""
        for item in authors
    ]
    names = [name for name in names if name]
    year = _text(entry.get("year"))
    canon = (
        normalize_essay_style(referencing_style) if referencing_style is not None else "harvard_ctr"
    )
    missing_lbl = "n.d." if canon in {"harvard_au", "apa7"} else "no date"
    year_part = f"({year})" if year else f"({missing_lbl})"
    if names:
        if len(names) == 1:
            lead = names[0]
        elif len(names) == 2:
            lead = f"{names[0]} and {names[1]}"
        elif len(names) == 3:
            lead = f"{names[0]}, {names[1]} and {names[2]}"
        else:
            lead = f"{names[0]} et al."
        return _clean_slot(f"{lead} {year_part}")
    title = _text(entry.get("title")) or _text(entry.get("source_id")) or "untitled source"
    return _clean_slot(f"{title} {year_part}")


def _author_count_label(authors: list[dict[str, str]]) -> str:
    count = len(authors)
    if count == 0:
        return "0 authors"
    if count == 1:
        if authors[0].get("organisation") and not authors[0].get("family"):
            return "1 organisation"
        return "1 author"
    return f"{count} authors"


def _note_support(note_raw: str, essay_id: str | None = None) -> str:
    if not note_raw:
        return ""
    body = _read_note(_resolve_note(note_raw, essay_id))
    if not body.strip():
        return ""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in lines:
        fit = _SUPPORT_FIT.match(line)
        if fit:
            return _clean_slot(fit.group(1))
    for line in lines:
        sec = _SUPPORT_SECONDARY.match(line)
        if sec:
            return _first_sentence(sec.group(1))
    for index, line in enumerate(lines):
        if line.startswith("#") or _NOTE_META.match(line):
            continue
        if index == 0 and (
            "Available at:" in line or "doi:" in line.casefold() or is_reference_line(line)
        ):
            continue
        return _first_sentence(line)
    return ""


def _support_label(
    essay_id: str,
    entry: Mapping[str, Any],
    authors: list[dict[str, str]],
    gathered: Sequence[Mapping[str, Any]] | None,
) -> str:
    direct = _text(entry.get("supports"))
    if direct:
        return _clean_slot(direct)
    from_note = _note_support(_text(entry.get("note")), essay_id)
    if from_note:
        return from_note
    pool = all_gathered(essay_id) if gathered is None else list(gathered)
    for source in pool:
        if not isinstance(source, Mapping):
            continue
        if not same_source(entry, source):
            continue
        for field in ("supports", "annotation", "tied_to"):
            value = _text(source.get(field))
            if value:
                return _first_sentence(value) if field == "annotation" else _clean_slot(value)
    if authors:
        title = _text(entry.get("title"))
        if title:
            return _clean_slot(title)
    return "support not noted"


def _format_printed_pages(pages: Sequence[object]) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for page in pages:
        token = _text(page)
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)
    if not tokens:
        return "no printed pages"
    if len(tokens) == 1:
        return f"p. {tokens[0]}"
    if all(token.isdigit() for token in tokens):
        numbers = sorted({int(token) for token in tokens})
        if len(numbers) == 1:
            return f"p. {numbers[0]}"
        ranges: list[str] = []
        start = end = numbers[0]
        for number in numbers[1:]:
            if number == end + 1:
                end = number
            else:
                ranges.append(f"{start}-{end}" if start != end else str(start))
                start = end = number
        ranges.append(f"{start}-{end}" if start != end else str(start))
        return "pp. " + ", ".join(ranges)
    return "pp. " + ", ".join(tokens)


def _printed_pages_label(essay_id: str, entry: Mapping[str, Any]) -> str:
    stored = entry.get("printed_pages")
    if isinstance(stored, (list, tuple)) and stored:
        return _format_printed_pages(stored)

    opened = printed_pages_for(dict(entry), essay_id)
    if opened:
        return _format_printed_pages(opened)
    return "no printed pages"


def writer_source_line(
    essay_id: str,
    entry: Mapping[str, Any],
    *,
    gathered: Sequence[Mapping[str, Any]] | None = None,
    referencing_style: str | None = None,
) -> str:
    """One saved source in the named-id form shown to the writing model."""
    short_id = _text(entry.get("short_id")) or _text(entry.get("source_id"))
    authors = _entry_authors(entry)
    label = _writer_label(entry, authors, referencing_style=referencing_style)
    count = _author_count_label(authors)
    supports = _support_label(essay_id, entry, authors, gathered)
    printed = _printed_pages_label(essay_id, entry)
    return f"{short_id} · {label} · {count} · {supports} · {printed}"


def writer_sources_lines(
    essay_id: str,
    *,
    referencing_style: str | None = None,
) -> list[str]:
    """Saved sources for this sequence in named-id form for the writing model."""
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


def writer_sources_text(essay_id: str) -> str:
    """Multiline saved-sources block for the writing model, or empty when none exist."""
    return "\n".join(writer_sources_lines(essay_id))


def saved_source_id(essay_id: str, locator: str) -> str:
    """The id already stored for this file, or empty when this is the first sight."""
    raw = _source_text(locator).replace("\\", "/")
    if not _source_text(essay_id) or not raw:
        return ""
    root = work_dir(essay_id)
    listed = read_json(root / "sources.json")
    if isinstance(listed, dict):
        for entry in listed.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            if _source_text(entry.get("locator")).replace("\\", "/") != raw:
                continue
            ident = _source_text(entry.get("source_id"))
            if ident:
                return ident
    folder = root / "output" / "source-records"
    if not folder.is_dir():
        return ""
    for path in sorted(folder.glob("*.record.json")):
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        if _source_text(data.get("locator")).replace("\\", "/") != raw:
            continue
        ident = _source_text(data.get("source_id"))
        if ident:
            return ident
    return ""


def source_ids_for(records: list[dict[str, Any]]) -> list[str]:
    """One stable id per record, in the same order as ``records``.

    Reordering the records does not change the id of a paper. Two papers
    that are not the same work do not receive one id. The same work keeps
    one id, including when it is listed twice.
    """
    return [stable_source_id(record) for record in records]


def _norm_lookup_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def same_lookup_value(field: str, claimed: str, stored: str) -> bool:
    """True when the claimed value is the one the look-up already stored."""
    if field == "doi":
        norm_stored = canonical_doi(stored)
        return bool(norm_stored) and canonical_doi(claimed) == norm_stored
    return _norm_lookup_text(claimed) == _norm_lookup_text(stored)


def _fields_on_row(row: dict[str, Any]) -> dict[str, str]:
    kept: dict[str, str] = {}
    for field in KEPT_ON_ABSTRACT:
        value = row.get(field)
        if isinstance(value, str) and value.strip():
            kept[field] = value.strip()
    if "journal" in kept and "container" not in kept:
        kept["container"] = kept["journal"]
    return kept


def _matching_lookup_row(rows: object, wanted: str) -> dict[str, str] | None:
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        found = row.get("locator")
        if not isinstance(found, str) or found.strip().replace("\\", "/") != wanted:
            continue
        return _fields_on_row(row)
    return None


def abstract_lookup_fields(essay_id: str, locator: str) -> dict[str, str]:
    """Bibliographic fields stored when this file was saved from a look-up.

    A saved abstract and a kept PDF use the same record. Only fields the
    look-up returned are present. Nothing is invented.
    """

    if not isinstance(locator, str) or not locator.strip():
        return {}
    wanted = locator.strip().replace("\\", "/")
    stored = load_search_card(essay_id)
    if not stored:
        return {}
    for key in ("abstract_files", "pdf_files"):
        matched = _matching_lookup_row(stored.get(key), wanted)
        if matched is not None:
            return matched
    return {}
