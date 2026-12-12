"""Word References: pack markdown and gathered sources."""

from __future__ import annotations

import re

from essay_writer.citations.reference_line import reference_line, reference_parts
from essay_writer.citations.textutil import fold_name
from essay_writer.workspace.confirm import refuse

PACK_REFERENCES_MARKDOWN = "references_markdown"
_CITE_TOKEN = re.compile(r"(.+),\s*(\d{4}[a-z]?)\Z", re.IGNORECASE)
_ET_AL = re.compile(r"\s+et al\.?\Z", re.IGNORECASE)


def references_markdown_lines(pack: dict[str, object]) -> list[str]:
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


def source_reference_lines(sources: list[object]) -> list[str]:

    lines: list[str] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        line = reference_line(source, apply_opened=True).strip()
        if line:
            lines.append(line)
    return lines


def reference_lines_origin(pack: dict[str, object]) -> str:
    """Where Word reference lines come from. Logging only; the lines are unchanged.

    saved-path: the pack already has reference text.
    generated-path: lines are built from gathered sources.
    """
    if references_markdown_lines(pack):
        return "saved-path"
    return "generated-path"


_QUOTED_TITLE = re.compile(r"['‘][^'’]+['’],\s+")
# A full stop after the year bracket is still the same year. The title follows it.
_YEAR_THEN_TITLE = re.compile(r"\(\d{4}[a-z]?\)\.?\s+")
_STANDALONE_QUOTED = re.compile(r"['‘](.+?)['’]")
_REVIEW_SUBTITLE = re.compile(r"\.\s+[Aa] review\b")
_CONTAINER_BREAK = re.compile(r",\s+(?=pp\.|\d|\()", re.IGNORECASE)
_TITLE_MARK = re.compile(r"[.!?]")
_CHAPTER_LEAD = re.compile(r"^in\s+", re.IGNORECASE)
_EDITOR_END = re.compile(r"\(\s*eds?\.?\s*\)\s*", re.IGNORECASE)
_ABBREVIATION_BEFORE = re.compile(r"(?:\b[A-Z]|\b(?:pp?|vol|no|fig|ed|eds|edn|Dr|Mr|Mrs|Ms|Prof))$")


def _drop_empty(parts: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    return [(text, italic) for text, italic in parts if text]


def _title_break_end(rest: str) -> int:
    """Where a work title ends in a saved line.

    A full stop inside an initial (U.S.) or a short abbreviation does not
    end the title. A question mark or exclamation mark does, and it belongs
    to the title. A dot on the end of a title does not belong to it.
    """
    for match in _TITLE_MARK.finditer(rest):
        index = match.start()
        mark = match.group(0)
        if mark in "!?":
            return index + 1
        before = rest[:index]
        after = rest[index + 1 :]
        if _ABBREVIATION_BEFORE.search(before):
            continue
        if before.endswith(tuple("0123456789")) and after[:1].isdigit():
            continue
        return index
    return -1


def _mark_span(line: str, span: str) -> list[tuple[str, bool]] | None:
    """One italic span. The surrounding line stays as saved."""
    if not span.strip():
        return None
    match = re.search(re.escape(span), line, flags=re.IGNORECASE)
    if match is None:
        return None
    return _drop_empty(
        [
            (line[: match.start()], False),
            (line[match.start() : match.end()], True),
            (line[match.end() :], False),
        ]
    )


def _extend_review_subtitle(rest: str, end: int) -> int:
    """A review title may hold a full stop before the words 'a review'.

    The full title has to sit in the italic span, so that stop stays inside it.
    """
    match = _REVIEW_SUBTITLE.match(rest[end:])
    if match is None:
        return end
    return end + match.end()


def _runs_for_known_source(line: str, sources: list[object]) -> list[tuple[str, bool]] | None:
    """Italicise the gathered title or the journal when the saved line differs.

    A long author list does not move the span. A review title that contains a
    full stop, and a management-plan title, are marked in full. A journal
    article keeps the article title in roman and the journal title italic.
    """
    folded = line.casefold()
    chosen = ""
    score = -1
    for source in sources:
        if not isinstance(source, dict):
            continue
        title = str(source.get("title") or "").strip()
        container = str(source.get("container") or "").strip()
        if title and title.casefold() not in folded:
            continue
        if container and container.casefold() in folded:
            span = container
            rank = len(title) + 1
        elif title and not container:
            span = title
            rank = len(title)
        else:
            continue
        if rank > score:
            chosen = span
            score = rank
    if not chosen:
        return None
    return _mark_span(line, chosen)


def runs_for_saved_reference_line(line: str) -> list[tuple[str, bool]]:
    """Italicise the journal or work title in one saved Harvard line.

    The line text stays as saved. A journal title after the quoted article
    is italic. A book, report, or web title after the year is italic. A
    review subtitle after a full stop stays in that italic span. A quoted
    work title with no journal is italic too.
    """
    text = line.strip()
    if not text:
        return []
    quoted = _QUOTED_TITLE.search(text)
    if quoted:
        start = quoted.end()
        rest = text[start:]
        if _CHAPTER_LEAD.match(rest):
            editor = _EDITOR_END.search(rest)
            if editor:
                title_start = editor.end()
                end = _title_break_end(rest[title_start:])
                if end > 0:
                    return _drop_empty(
                        [
                            (text[:start], False),
                            (rest[:title_start], False),
                            (rest[title_start : title_start + end], True),
                            (rest[title_start + end :], False),
                        ]
                    )
        break_at = _CONTAINER_BREAK.search(rest)
        # A dot inside an abbreviation (A.I., U.S.) does not end the
        # journal title. The title-end rule reads that dot the same way it
        # reads one in a book or report title.
        end = break_at.start() if break_at else _title_break_end(rest)
        if end < 0:
            end = len(rest)
        journal = rest[:end]
        if journal.strip():
            return _drop_empty(
                [
                    (text[:start], False),
                    (journal, True),
                    (rest[end:], False),
                ]
            )
    year = _YEAR_THEN_TITLE.search(text)
    if year:
        start = year.end()
        rest = text[start:]
        if rest.startswith(("'", "‘")):
            inner = _STANDALONE_QUOTED.match(rest)
            if inner and inner.group(1).strip():
                opening, closing = inner.span(1)
                return _drop_empty(
                    [
                        (text[:start], False),
                        (rest[:opening], False),
                        (rest[opening:closing], True),
                        (rest[closing:], False),
                    ]
                )
            return [(text, False)]
        end = _title_break_end(rest)
        if end > 0:
            end = _extend_review_subtitle(rest, end)
            return _drop_empty(
                [
                    (text[:start], False),
                    (rest[:end], True),
                    (rest[end:], False),
                ]
            )
    return [(text, False)]


def styled_reference_runs(line: str, sources: list[object]) -> list[tuple[str, bool]]:
    """Runs for one reference line.

    A gathered source whose plain line matches is printed from its parts,
    so the journal title stays italic. Any other saved line is marked here.
    """
    cleaned = line.strip()
    if not cleaned:
        return []

    for source in sources:
        if not isinstance(source, dict):
            continue
        parts = [
            (text, italic) for text, italic in reference_parts(source, apply_opened=True) if text
        ]
        plain = "".join(text for text, _italic in parts).strip()
        if plain == cleaned:
            return parts
    known = _runs_for_known_source(cleaned, sources)
    if known is not None:
        return known
    return runs_for_saved_reference_line(cleaned)


def reference_runs_for_stored(entry: dict[str, object]) -> list[tuple[str, bool]]:
    """Italic runs for one stored citation-list line.

    The stored string keeps the Harvard wording. The title or the journal
    is marked from the fields stored with that line.
    """
    if not isinstance(entry, dict):
        return []
    line = entry.get("reference")
    if not isinstance(line, str) or not line.strip():
        return []
    return styled_reference_runs(line, [entry])


def usable_word_reference_lines(
    sources: list[object],
    pack: dict[str, object],
    essay_id: str | None = None,
) -> list[str]:
    """Lines the Word References section prints.

    When the saved sources has been written, those stored lines are the ones
    printed. Otherwise saved references_markdown wins, and gathered sources
    are the fallback when that markdown is absent.
    """
    ident = essay_id if isinstance(essay_id, str) else ""
    if not ident and isinstance(pack, dict):
        raw = pack.get("essay_id")
        if isinstance(raw, str):
            ident = raw
    if ident:
        from essay_writer.research.saved_sources import stored_reference_lines

        stored = stored_reference_lines(ident, sources, pack)
        if stored is not None:
            return stored
    markdown = references_markdown_lines(pack)
    if markdown:
        return markdown
    return source_reference_lines(sources)


def without_withheld_reference_lines(
    essay_id: str,
    lines: list[str],
    kept_sources: list[object],
) -> list[str]:
    """Drop a reference line for a cite the gate withheld or the student rejected.

    A line that also covers a source still kept stays. The record is not
    changed. A rejected surname counts on its own, so a saved reference list
    that a snapshot restore brought back does not print that paper again.
    """
    from essay_writer.citations.citation_limits import load_record, rejected_names

    record = load_record(essay_id)
    withheld = [
        token.strip()
        for token in (record.get("withheld") or [])
        if isinstance(token, str) and token.strip()
    ]
    rejected = rejected_names(record)
    if (not withheld and not rejected) or not lines:
        return lines
    kept_tokens: list[str] = []
    for source in kept_sources:
        if not isinstance(source, dict):
            continue
        author = source.get("author")
        year = source.get("year")
        if author and year is not None and year != "":
            from essay_writer.citations.textutil import family_name

            kept_tokens.append(f"{family_name(str(author))}, {year}")
    kept: list[str] = []
    for line in lines:
        covers_withheld = any(_line_covers_cite(line, token) for token in withheld)
        covers_rejected = any(_line_names_surname(line, name) for name in rejected)
        covers_kept = any(_line_covers_cite(line, token) for token in kept_tokens)
        if (covers_withheld or covers_rejected) and not covers_kept:
            continue
        kept.append(line)
    return kept


_PAGE_AFTER_YEAR = re.compile(
    r"(\d{4}[a-z]?),\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?"
    r"(?:\s*,\s*\d+(?:\s*[-–—]\s*\d+)?)*"
    r"(?=\s*[,;)])"
)


_NARRATIVE_ET_AL = re.compile(
    r"\b([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)*)\s+et\s+al\.?\s*"
    r"\(\s*(\d{4}[a-z]?)\s*\)"
)


def _cites_without_pages(body: str) -> str:
    """A page locator is read for the page check, not for the author-year pair."""
    return _PAGE_AFTER_YEAR.sub(r"\1", body)


def _readable_cites(body: str) -> str:
    """`Smith et al. (2020)` in brackets so the author-date pair is read."""
    return _NARRATIVE_ET_AL.sub(r"(\1 et al., \2)", body)


def readable_cite_text(body: str) -> str:
    """Read a page locator or a narrative et al. cite as an author-date pair.

    The stored body is not changed. This copy is for reading a citation.
    """
    return _readable_cites(_cites_without_pages(body))


def _section_bodies(sections: list[object]) -> list[str]:
    bodies: list[str] = []
    for section in sections:
        if not isinstance(section, dict):
            continue
        body = section.get("body")
        if isinstance(body, str) and body.strip():
            bodies.append(readable_cite_text(body))
    return bodies


def _cite_display(token: str) -> str | None:
    match = _CITE_TOKEN.fullmatch(token.strip())
    if match is None:
        return None
    name = _ET_AL.sub("", match.group(1)).strip()
    year = match.group(2)
    if not name or not year:
        return None
    return f"({name}, {year})"


def _line_names_surname(line: str, surname: str) -> bool:
    """True when the entry's author zone carries this family name.

    A name printed inside the title is not the author of this entry, so the
    check stops at the entry's first bracket.
    """
    needle = _plain_quotes(str(surname)).casefold().strip()
    if not needle:
        return False
    author_zone = _plain_quotes(line).casefold().split("(", 1)[0]
    return re.search(rf"\b{re.escape(needle)}\b", author_zone) is not None


_SENTENCE_BREAK = re.compile(r"^.*\b(?!(?:Dr|Mr|Mrs|Ms|Prof|St)\b)[A-Za-zÀ-ÖØ-öø-ÿ]{2,}\.\s+")


def _line_covers_cite(line: str, token: str) -> bool:
    shown = _cite_display(token)
    if shown is None:
        return True
    inner = shown[1:-1]
    name, _, year = inner.rpartition(", ")
    name = _SENTENCE_BREAK.sub("", name).strip() or name
    # The entry has to carry the family name that comes first in the text.
    # A joint cite names more than one author, so the first name is the one
    # before the first comma, not the last word of the whole label.
    first = re.split(r"\s+and\s+|\s*&\s*", name, flags=re.IGNORECASE)[0].strip()
    first = first.split(",")[0].strip()
    surname = first.split()[-1].rstrip(".") if first else ""
    if not surname or not year:
        return True
    if not _line_names_surname(line, surname):
        return False
    folded = _plain_quotes(line).casefold()
    # The year is the first bracket after that family name. The names
    # between them may be long. A year after that bracket is not this
    # citation's year.
    pattern = (
        rf"\b{re.escape(_plain_quotes(surname).casefold())}\b"
        rf"[^()\n]*\(\s*{re.escape(year.casefold())}\s*[a-z]?\s*\)"
    )
    return re.search(pattern, folded) is not None


def token_is_covered(token: str, lines: list[str], essay_id: str | None = None) -> bool:
    """True when this citation is already stored, or a reference line covers it.

    A written saved sources uses the stored short form. That entry's Harvard
    line covers the citation. The year does not have to sit near the first
    surname. A token that is not on the list is read from the reference lines.
    An entry with no reference line is covered only when one of those lines
    matches. When the list has not been written, the lines are read directly.
    """
    if isinstance(essay_id, str) and essay_id.strip():
        from essay_writer.research.saved_sources import (
            list_written,
            match_token,
            reference_entries_for_token,
        )

        if list_written(essay_id):
            hits = reference_entries_for_token(essay_id, token)
            if len(hits) == 1:
                entry = match_token(essay_id, token)
                if entry is not None and str(entry.get("reference") or "").strip():
                    return True
            elif hits and all(str(entry.get("reference") or "").strip() for entry in hits):
                # Each work keeps its own stored line. The shared short form
                # does not pick the first work.
                return True
    return any(_line_covers_cite(line, token) for line in lines)


def _plain_quotes(text: str) -> str:
    """One apostrophe and one hyphen, for matching a name and not for printing it.

    A normal hyphen and hyphen U+2010 are the same character in a name.
    """
    return fold_name(text)


def _short_id_source(
    short_id: str,
    essay_id: str | None,
    sources: list[object] | None = None,
) -> dict[str, object] | None:
    from essay_writer.citations.cite_open import source_by_short_id

    ident = essay_id.strip() if isinstance(essay_id, str) else ""
    if ident:
        from essay_writer.research.saved_sources import entry_for_short_id, list_written

        if list_written(ident):
            hit = entry_for_short_id(ident, short_id)
            if hit is not None:
                return hit
            if sources:
                dicts = [item for item in sources if isinstance(item, dict)]
                found = source_by_short_id(short_id, dicts)
                if found is not None:
                    return dict(found)
            from essay_writer.research.saved_sources import load_citation_list

            entries = [
                item
                for item in (load_citation_list(ident).get("entries") or [])
                if isinstance(item, dict) and not item.get("conflict")
            ]
            found = source_by_short_id(short_id, entries)
            return dict(found) if found is not None else None
        if sources:
            dicts = [item for item in sources if isinstance(item, dict)]
            found = source_by_short_id(short_id, dicts)
            if found is not None:
                return dict(found)
        from essay_writer.workspace.state import load_state

        state = load_state(ident)
        pools: list[object] = []
        saved_pack = state.get("saved_pack")
        if isinstance(saved_pack, dict):
            pools.append(saved_pack.get("sources"))
        research = state.get("research")
        if isinstance(research, dict):
            for depth in ("full", "summary"):
                rec = research.get(depth)
                if isinstance(rec, dict):
                    pools.append(rec.get("sources"))
        for pool in pools:
            if not isinstance(pool, list):
                continue
            dicts = [item for item in pool if isinstance(item, dict)]
            found = source_by_short_id(short_id, dicts)
            if found is not None:
                return dict(found)
        return None
    if sources:
        dicts = [item for item in sources if isinstance(item, dict)]
        found = source_by_short_id(short_id, dicts)
        if found is not None:
            return dict(found)
    return None


def _entry_cite_token(entry: dict[str, object]) -> str:
    from essay_writer.research.sources import short_form

    for raw in (entry.get("in_text"), short_form(dict(entry))):
        if not isinstance(raw, str) or not raw.strip():
            continue
        inner = raw.strip()
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1].strip()
        if inner and _cite_display(inner) is not None:
            return inner
    return ""


def _short_id_is_covered(
    short_id: str,
    lines: list[str],
    essay_id: str | None,
    sources: list[object] | None = None,
) -> bool:
    entry = _short_id_source(short_id, essay_id, sources)
    if entry is None:
        return False
    stored_ref = str(entry.get("reference") or "").strip()
    cleaned_lines = [line.strip() for line in lines if isinstance(line, str) and line.strip()]
    if not cleaned_lines:
        if isinstance(essay_id, str) and essay_id.strip():
            from essay_writer.research.saved_sources import list_written

            return list_written(essay_id) and bool(stored_ref)
        return False
    if stored_ref and any(line == stored_ref for line in cleaned_lines):
        return True
    candidate = _entry_cite_token(entry)
    if candidate and any(_line_covers_cite(line, candidate) for line in cleaned_lines):
        return True
    generated = reference_line(dict(entry), apply_opened=True).strip()
    if generated and any(line == generated for line in cleaned_lines):
        return True
    return False


def cite_reference_gaps(
    lines: list[str],
    sections: list[object],
    essay_id: str | None = None,
    *,
    sources: list[object] | None = None,
) -> list[str]:
    """In-text source markers that the saved sources and the reference lines do not cover."""
    from essay_writer.citations.writer_markers import marker_ids

    missing: list[str] = []
    seen: set[str] = set()
    for section in sections:
        if not isinstance(section, dict):
            continue
        body = section.get("body")
        if not isinstance(body, str) or not body.strip():
            continue
        for short_id in marker_ids(body):
            if short_id in seen:
                continue
            seen.add(short_id)
            if _short_id_is_covered(short_id, lines, essay_id, sources):
                continue
            missing.append(f"[@{short_id}]")
    return missing


def empty_references_refusal(
    sources: list[object], pack: dict[str, object]
) -> dict[str, object] | None:
    if usable_word_reference_lines(sources, pack):
        return None

    return refuse(
        "empty-references",
        ("The References section has no entries. Add reference lines before this step can close."),
        wrote=False,
    )


def stage10_reference_block(
    sources: list[object],
    pack: dict[str, object],
    sections: list[object],
) -> dict[str, object] | None:
    """Close gate: no heading-only References, and every in-text cite is listed."""
    ident = ""
    if isinstance(pack, dict):
        raw = pack.get("essay_id")
        if isinstance(raw, str):
            ident = raw
    lines = usable_word_reference_lines(sources, pack, ident or None)
    if not lines:
        # A written list with no line for these citations leaves the lines
        # already on the saved draft. Those lines are not invented.
        lines = references_markdown_lines(pack)
    if not lines:
        return empty_references_refusal(sources, pack)
    gaps = cite_reference_gaps(lines, sections, ident or None, sources=sources)
    if not gaps:
        return None

    shown = ", ".join(gaps[:5])
    return refuse(
        "references-cites",
        (
            "The References list does not include every citation in the text. "
            f"Add a line for {shown} before this step can close."
        ),
        wrote=False,
    )
