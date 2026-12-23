"""Pure in-memory formatting, label, support-status, and lookup helpers for saved sources."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from camp_cite import CitationCluster, CitationItem
from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    get_essay_style,
    normalize_essay_style,
    source_mapping_to_card,
)
from essay_writer.citations.writer_markers import is_reference_line
from essay_writer.research.sources import (
    ABSTRACT_FIELDS,
    canonical_doi,
    part_names,
    same_source,
    short_form,
    structured_authors,
)
from essay_writer.research.sources import text as text

_SUPPORT_FIT = re.compile(r"^\s*(?:[-*#]+\s*)?(?:fit|supports)\s*[.:]\s*(.+)$", re.IGNORECASE)
_SUPPORT_SECONDARY = re.compile(
    r"^\s*(?:[-*#]+\s*)?(?:what it adds|aim|aims|findings)\s*[.:]\s*(.+)$", re.IGNORECASE
)
_NOTE_META = re.compile(
    r"^\s*(?:source id|doi|author|year|title|short citation|critical note)\s*[:.]",
    re.IGNORECASE,
)


def plugin_in_text(source: Mapping[str, Any], referencing_style: str) -> str:
    canon = normalize_essay_style(referencing_style)
    raw_id = text(source.get("source_id") or source.get("id") or source.get("short_id")) or "S1"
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
    if text(author) and not text(payload.get("author")):
        payload["author"] = text(author)
    if text(year) and not text(payload.get("year")):
        payload["year"] = text(year)
    if not text(payload.get("author")) and not payload.get("authors"):
        return ""
    return plugin_in_text(payload, referencing_style)


def full_reference(source: dict[str, Any], *, referencing_style: str | None = None) -> str:
    """Full reference line stored on the entry. Defaults to Harvard (Cite Them Right, UK)."""
    payload = (
        {key: value for key, value in source.items() if key != "authors"}
        if normalize_essay_style(referencing_style) == "harvard_ctr"
        else source
    )
    formatted, _runs = format_reference_for_style(payload, referencing_style=referencing_style)
    return formatted


def source_label(entry: dict[str, Any]) -> str:
    if shown := text(entry.get("in_text")):
        return shown
    author, year = text(entry.get("author")), text(entry.get("year"))
    return (
        f"{author} ({year})"
        if author and year
        else (text(entry.get("title")) or text(entry.get("source_id")) or "this source")
    )


def format_student_list(
    presented: Mapping[str, Any], *, referencing_style: str | None = None, empty_gap: str
) -> str:
    lines = ["Citation list"]
    entries = presented["entries"]
    if not entries:
        return "\n".join([*lines, text(presented.get("gap")) or empty_gap])
    canon = normalize_essay_style(referencing_style) if referencing_style is not None else None
    non_ctr = canon is not None and canon != "harvard_ctr"
    for entry in entries:
        in_text = (
            short_in_text(
                entry.get("author"), entry.get("year"), referencing_style=canon, source=entry
            )
            if non_ctr
            else ""
        ) or text(entry.get("in_text"))
        reference = (full_reference(entry, referencing_style=canon) if non_ctr else "") or text(
            entry.get("reference")
        )
        lines.extend(val for val in (in_text, reference) if val)
        if source_id := text(entry.get("source_id")):
            names = part_names(source_id)
            lines.extend((names["part_source"], names["part_note"], names["part_list"]))
        if note_raw := text(entry.get("note")):
            lines.append(f"Research note: {Path(note_raw).name}")
        elif source_id:
            lines.append(f"Research note: {source_id}")
        lines.extend(text(entry.get(key)) for key in ("gap", "conflict") if text(entry.get(key)))
    return "\n".join(lines)


def clean_slot(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("·", "-")).strip()


def first_sentence(value: str) -> str:
    cleaned = clean_slot(value)
    match = re.search(r"(?<=[.!?])\s+", cleaned) if cleaned else None
    return cleaned[: match.start()].strip() if match else cleaned


def entry_authors(entry: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = entry.get("authors")
    if isinstance(raw, list):
        kept = [
            cleaned
            for item in raw
            if isinstance(item, Mapping)
            and (
                (
                    cleaned := {
                        k: str(v).strip()
                        for k, v in item.items()
                        if isinstance(k, str) and isinstance(v, str)
                    }
                ).get("family")
                or cleaned.get("organisation")
                or cleaned.get("given")
            )
        ]
        if kept:
            return kept
    author = text(entry.get("author"))
    return structured_authors(author) if author else []


def writer_label(
    entry: Mapping[str, Any],
    authors: list[dict[str, str]],
    *,
    referencing_style: str | None = None,
) -> str:
    names = [
        n
        for item in authors
        if (n := item.get("family") or item.get("organisation") or item.get("given") or "")
    ]
    year = text(entry.get("year"))
    canon = (
        normalize_essay_style(referencing_style) if referencing_style is not None else "harvard_ctr"
    )
    year_part = f"({year or ('n.d.' if canon in {'harvard_au', 'apa7'} else 'no date')})"
    if not names:
        lead = text(entry.get("title")) or text(entry.get("source_id")) or "untitled source"
    elif len(names) == 1:
        lead = names[0]
    elif len(names) == 2:
        lead = f"{names[0]} and {names[1]}"
    elif len(names) == 3:
        lead = f"{names[0]}, {names[1]} and {names[2]}"
    else:
        lead = f"{names[0]} et al."
    return clean_slot(f"{lead} {year_part}")


def author_count_label(authors: list[dict[str, str]]) -> str:
    if not authors:
        return "0 authors"
    if len(authors) == 1:
        org = authors[0].get("organisation") and not authors[0].get("family")
        return "1 organisation" if org else "1 author"
    return f"{len(authors)} authors"


def note_support_from_body(body: str) -> str:
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in lines:
        if fit := _SUPPORT_FIT.match(line):
            return clean_slot(fit.group(1))
    for line in lines:
        if sec := _SUPPORT_SECONDARY.match(line):
            return first_sentence(sec.group(1))
    for index, line in enumerate(lines):
        if line.startswith("#") or _NOTE_META.match(line):
            continue
        if index == 0 and (
            "Available at:" in line or "doi:" in line.casefold() or is_reference_line(line)
        ):
            continue
        return first_sentence(line)
    return ""


def support_label(
    entry: Mapping[str, Any],
    authors: list[dict[str, str]],
    gathered: Sequence[Mapping[str, Any]] | None,
    *,
    note_support: Callable[[str], str] | None = None,
    load_gathered: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
) -> str:
    if direct := text(entry.get("supports")):
        return clean_slot(direct)
    note_raw = text(entry.get("note"))
    if note_raw and note_support is not None and (from_note := note_support(note_raw)):
        return from_note
    pool = (
        list(load_gathered())
        if gathered is None and load_gathered is not None
        else list(gathered or ())
    )
    for source in pool:
        if not isinstance(source, Mapping) or not same_source(entry, source):
            continue
        for field in ("supports", "annotation", "tied_to"):
            if value := text(source.get(field)):
                return first_sentence(value) if field == "annotation" else clean_slot(value)
    if authors and (title := text(entry.get("title"))):
        return clean_slot(title)
    return "support not noted"


def format_printed_pages(pages: Sequence[object]) -> str:
    tokens = list(dict.fromkeys(tok for page in pages if (tok := text(page))))
    if not tokens:
        return "no printed pages"
    if len(tokens) == 1:
        return f"p. {tokens[0]}"
    if not all(token.isdigit() for token in tokens):
        return "pp. " + ", ".join(tokens)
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


def format_writer_source_line(
    entry: Mapping[str, Any],
    *,
    gathered: Sequence[Mapping[str, Any]] | None = None,
    referencing_style: str | None = None,
    note_support: Callable[[str], str] | None = None,
    load_gathered: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    load_printed_pages: Callable[[], str] | None = None,
) -> str:
    short_id = text(entry.get("short_id")) or text(entry.get("source_id"))
    authors = entry_authors(entry)
    label = writer_label(entry, authors, referencing_style=referencing_style)
    supports = support_label(
        entry, authors, gathered, note_support=note_support, load_gathered=load_gathered
    )
    stored = entry.get("printed_pages")
    printed = (
        load_printed_pages()
        if load_printed_pages is not None
        else (
            format_printed_pages(stored)
            if isinstance(stored, (list, tuple)) and stored
            else "no printed pages"
        )
    )
    return f"{short_id} · {label} · {author_count_label(authors)} · {supports} · {printed}"


def source_id_for_locator(rows: object, raw_locator: str) -> str:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return ""
    for row in rows:
        if isinstance(row, Mapping) and text(row.get("locator")).replace("\\", "/") == raw_locator:
            if ident := text(row.get("source_id")):
                return ident
    return ""


def norm_lookup_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def same_lookup_value(field: str, claimed: str, stored: str) -> bool:
    """True when the claimed value is the one the look-up already stored."""
    if field == "doi":
        norm_stored = canonical_doi(stored)
        return bool(norm_stored) and canonical_doi(claimed) == norm_stored
    return norm_lookup_text(claimed) == norm_lookup_text(stored)


def fields_on_row(row: dict[str, Any]) -> dict[str, str]:
    kept = {
        field: value.strip()
        for field in ABSTRACT_FIELDS
        if isinstance((value := row.get(field)), str) and value.strip()
    }
    if "journal" in kept and "container" not in kept:
        kept["container"] = kept["journal"]
    return kept


def lookup_fields_from_card(stored: Mapping[str, Any] | None, locator: str) -> dict[str, str]:
    if not isinstance(locator, str) or not locator.strip() or not stored:
        return {}
    wanted = locator.strip().replace("\\", "/")
    for key in ("abstract_files", "pdf_files"):
        rows = stored.get(key)
        for row in rows if isinstance(rows, list) else ():
            if (
                isinstance(row, dict)
                and isinstance((found := row.get("locator")), str)
                and found.strip().replace("\\", "/") == wanted
            ):
                return fields_on_row(row)
    return {}
