"""Read-only citation report for an essay text or a Word file.

The report prints citation checks and stored review fingerprints. It does not
write into the path it is given.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.citations.camp_cite_adapter import (  # noqa: E402
    format_reference_for_style,
    sort_name,
    uncovered_citation_markers,
)
from essay_writer.citations.textutil import (  # noqa: E402
    YEAR,
    decode_stored_text,
    fold_name,
    norm_space,
    same_author_initials,
)
from essay_writer.citations.writer_markers import marker_ids, mask_markers  # noqa: E402
from essay_writer.research.sources import AUTHOR_PARTICLES  # noqa: E402
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore  # noqa: E402
from essay_writer.word.docx_primitives import (  # noqa: E402
    DOCX_OPEN_ERRORS,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
)
from essay_writer.word.render import paragraph_segments  # noqa: E402
from essay_writer.workspace.fingerprint import file_sha256  # noqa: E402

_WORD_HASH_KEYS = ("word_sha256", "word_hash", "docx_sha256", "file_sha256", "essay_docx_sha256")


def _sequence_db_word_hashes(sequence: Path) -> set[str]:
    found: set[str] = set()
    db_path = sequence / SEQUENCE_DB_NAME
    if not db_path.is_file() or db_path.is_symlink():
        return found
    try:
        store = SequenceStore(sequence.name or "sequence", db_path=db_path, read_only=True)
        events = store.list_provenance()
    except Exception:
        return found
    for event in events:
        ev_type = str(event.get("event_type") or "").casefold()
        if ev_type != "compiled" and "review" not in ev_type and "verdict" not in ev_type:
            continue
        details = event.get("details")
        if not isinstance(details, dict):
            continue
        for key in _WORD_HASH_KEYS:
            val = details.get(key)
            if isinstance(val, str) and val.strip():
                found.add(val.strip())
    return found


def _stored_review_word_hashes(sequence: Path) -> set[str]:
    """Read-only lookup of stored Word SHA-256 digests from sequence.db or legacy state.json."""
    found = _sequence_db_word_hashes(sequence)

    state_path = sequence / "state.json"
    if not state_path.is_file():
        return found
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return found
    if not isinstance(state, dict):
        return found
    reviews = state.get("reviews")
    if isinstance(reviews, dict):
        for entry in reviews.values():
            if not isinstance(entry, dict):
                continue
            for key in _WORD_HASH_KEYS:
                val = entry.get(key)
                if isinstance(val, str) and val.strip():
                    found.add(val.strip())
    return found


_REF_HEADINGS = frozenset({"references", "reference list", "list of references", "bibliography"})


def _open(path: Path) -> Any:
    if not Path(path).is_file():
        return None
    try:
        return open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return None


def _split(document: Any) -> tuple[list[Any], list[Any]]:
    style_names = docx_style_names(document)
    body: list[Any] = []
    references: list[Any] = []
    seen = False
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        style = paragraph_style_name(paragraph, style_names)
        heading = style.startswith("Heading")
        normalized = text.casefold().rstrip(": ")
        if not seen and normalized in _REF_HEADINGS:
            seen = True
            continue
        if seen:
            if heading and text and normalized not in _REF_HEADINGS:
                break
            if text:
                references.append(paragraph)
            continue
        if text:
            body.append(paragraph)
    return body, references


_TEXT = frozenset({".md", ".txt"})
_WORD = frozenset({".docx"})
_SUPPORTED = _TEXT | _WORD
_YEAR_IN_BRACKETS = re.compile(rf"\(({YEAR}|no date(?:\s*[a-z])?)\)", re.IGNORECASE)
_LOOSE_YEAR = re.compile(r"\([^()\n]*\b(?:1[5-9]|20)\d{2}[a-z]?\b[^()\n]*\)")
_CITE_YEAR = r"(?:(?:1[5-9]|20)\d{2}[a-z]?|no\s+date(?:\s+[a-z])?)"
_CITE_PIECE = re.compile(rf"^(.+?)[,\s]+({_CITE_YEAR})$", re.IGNORECASE)
_NARRATIVE_VISIBLE = re.compile(
    rf"^(.+?)\s*\(\s*({_CITE_YEAR})(?:,\s*pp?\.\s*[^)]+)?\s*\)$", re.IGNORECASE
)
_NARRATIVE_PAREN = re.compile(rf"\(\s*({_CITE_YEAR})(?:,\s*pp?\.\s*[^()\n]+)?\s*\)", re.IGNORECASE)
_TRAILING_PAGE = re.compile(r",\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?\s*$", re.IGNORECASE)
_TRAILING_ET_AL = re.compile(r"\s+et\s+al\.?\s*$", re.IGNORECASE)
_DOI_PREFIXED = re.compile(r"\bdoi:\s*(\S+)", re.IGNORECASE)
_DOI_BARE = re.compile(r"\b(10\.\d{4,9}/\S+)", re.IGNORECASE)
_CAP_SURNAME = (
    r"(?:(?:van\s+der|van\s+den|von\s+der|de\s+la|van|von|de|del|della|da|di|du|la|le|ibn|bin|af|av|te|ten|ter|zu|zur)\s+)?"
    r"[A-Z\u00C0-\u024F][^\s,();:\[\]]*(?:\s+[A-Z\u00C0-\u024F][^\s,();:\[\]]*){0,2}"
)
_NARRATIVE_ET_AL_TAIL = re.compile(rf"({_CAP_SURNAME})\s+et\s+al\.?$", re.UNICODE)
_NARRATIVE_MULTI_TAIL = re.compile(
    rf"({_CAP_SURNAME})(?:\s*,\s*{_CAP_SURNAME})?\s+(?:and|&)\s+{_CAP_SURNAME}$",
    re.UNICODE,
)
_CANNOT_SEE_REVIEW = "this path cannot see a stored review"
_NON_AUTHOR_WORDS = AUTHOR_PARTICLES | frozenset({"and", "et", "al"})


class _RefInfo(NamedTuple):
    index: int
    line: str
    title_first: bool
    lead: str
    author_zone: str
    year_stem: str
    year_letter: str
    doi: str


def _files(target: Path) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.casefold() in _SUPPORTED else []
    found = [
        path
        for path in target.rglob("*")
        if path.is_file() and path.suffix.casefold() in _SUPPORTED
    ]
    return sorted(found, key=lambda path: path.relative_to(target).as_posix())


def _relative(target: Path, path: Path) -> str:
    if target.is_file():
        return path.name
    return path.relative_to(target).as_posix()


def _sighting_lines(text: str) -> list[str]:
    masked = mask_markers(text)
    found = [norm_space(match.group(0)) for match in _LOOSE_YEAR.finditer(masked)]
    if not found:
        return ["sightings\tnone"]
    return [f"sighting\t{surface}" for surface in found]


def _author_zone(line: str) -> str:
    return norm_space(fold_name(line).split("(", 1)[0])


def _is_quoted_title(text: str) -> bool:
    return len(text) >= 2 and (
        (text.startswith("'") and text.endswith("'"))
        or (text.startswith("‘") and text.endswith("’"))
    )


def _strip_quotes(text: str) -> str:
    if _is_quoted_title(text):
        return text[1:-1].strip()
    return text


def _looks_like_title(text: str) -> bool:
    if _is_quoted_title(text):
        return True
    for raw in text.split():
        word = raw.strip(".,:;!?\"'‘’()[]")
        if not word or not any(ch.isalpha() for ch in word):
            continue
        if word.casefold() in _NON_AUTHOR_WORDS:
            continue
        if word[0].islower():
            return True
    return False


def _paragraph_lead_is_italic(paragraph: object) -> bool:
    runs = getattr(paragraph, "runs", None)
    if not runs:
        return False
    seen = False
    for run in runs:
        text = getattr(run, "text", "") or ""
        if "(" in text:
            before = text.split("(", 1)[0]
            if before.strip():
                if not bool(getattr(run, "italic", False)):
                    return False
                seen = True
            break
        if text.strip():
            if not bool(getattr(run, "italic", False)):
                return False
            seen = True
    return seen


def _strip_leading_article(text: str) -> str:
    for prefix in ("the ", "an ", "a "):
        if text.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix) :]
    return text


def _order_key(line: str, *, title_first: bool = False) -> tuple[str, str, str]:
    author = _author_zone(line)
    if not author:
        lead = _strip_leading_article(_YEAR_IN_BRACKETS.sub("", fold_name(line)).strip().casefold())
    elif title_first or _looks_like_title(author):
        lead = _strip_leading_article(_strip_quotes(author).casefold())
    else:
        lead = sort_name({"author": author}).casefold()
    match = _YEAR_IN_BRACKETS.search(line)
    year = norm_space(match.group(1)).casefold() if match else ""
    return lead, year, norm_space(fold_name(line)).casefold()


def _alphabetical(lines: list[str], title_flags: list[bool] | None = None) -> str:
    flags = title_flags if title_flags is not None else [False] * len(lines)
    keys = [_order_key(line, title_first=flag) for line, flag in zip(lines, flags, strict=True)]
    return "yes" if keys == sorted(keys) else "no"


def _year_stem_and_letter(year: str) -> tuple[str, str]:
    normed = norm_space(year).casefold()
    if normed.startswith("no date"):
        return "no date", normed[len("no date") :].strip()
    return normed[:4], normed[4:]


def _lacks_letter(lines: list[str], title_flags: list[bool] | None = None) -> str:
    flags = title_flags if title_flags is not None else [False] * len(lines)
    parsed: list[tuple[str, str, str]] = []
    for line, title_first in zip(lines, flags, strict=True):
        match = _YEAR_IN_BRACKETS.search(line)
        if match is None:
            continue
        author = _author_zone(line)
        if title_first or _looks_like_title(author):
            continue
        stem, letter = _year_stem_and_letter(match.group(1))
        parsed.append((author, stem, letter))
    seen = [False] * len(parsed)
    lacks = False
    for index, (author, digits, _letter) in enumerate(parsed):
        if seen[index] or not author:
            continue
        group = [index]
        for other in range(index + 1, len(parsed)):
            if seen[other]:
                continue
            other_author, other_digits, _other_letter = parsed[other]
            if other_digits == digits and same_author_initials(author, other_author):
                group.append(other)
        for item in group:
            seen[item] = True
        if len(group) < 2:
            continue
        letters = [parsed[item][2] for item in group]
        if any(not letter for letter in letters) or len(set(letters)) < len(letters):
            lacks = True
    return "yes" if lacks else "no"


def _extract_doi(text: str) -> str:
    raw = text.strip()
    if not raw:
        return ""
    match = _DOI_PREFIXED.search(raw) or _DOI_BARE.search(raw)
    if match is None:
        return ""
    return match.group(1).rstrip(".,;)]").casefold()


def _ref_infos(paragraphs: list[Any], title_flags: list[bool]) -> list[_RefInfo]:
    infos: list[_RefInfo] = []
    for index, (paragraph, title_first) in enumerate(zip(paragraphs, title_flags, strict=True)):
        line = paragraph.text.strip()
        author_zone = _author_zone(line)
        lead, raw_year, _full = _order_key(line, title_first=title_first)
        if _YEAR_IN_BRACKETS.search(line) is not None and raw_year:
            year_stem, year_letter = _year_stem_and_letter(raw_year)
        else:
            year_stem, year_letter = "", ""
        infos.append(
            _RefInfo(
                index=index,
                line=line,
                title_first=title_first,
                lead=lead,
                author_zone=author_zone,
                year_stem=year_stem,
                year_letter=year_letter,
                doi=_extract_doi(line),
            )
        )
    return infos


def _body_parts(body: list[Any]) -> tuple[str, list[tuple[list[tuple[str, str]], str]]]:
    plain_paragraphs: list[str] = []
    fields: list[tuple[list[tuple[str, str]], str]] = []
    for paragraph in body:
        plain_chunks: list[str] = []
        for kind, payload in paragraph_segments(paragraph):
            if kind == "text":
                plain_chunks.append(payload)
            else:
                items, visible = payload
                fields.append((items, visible))
        plain_paragraphs.append("".join(plain_chunks))
    return "\n".join(plain_paragraphs), fields


def _load_saved_sources(path: Path, sequence: Path | None) -> list[dict[str, Any]] | None:
    resolved = path.resolve()
    candidates = [
        *([] if sequence is None else [sequence / "sources.json"]),
        resolved.parent / "sources.json",
        resolved.parent.parent / "sources.json",
    ]
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        entries = data.get("entries") if isinstance(data, dict) else None
        if isinstance(entries, list):
            return [dict(item) for item in entries if isinstance(item, dict)]
    return None


def _lookup_saved_entry(sid: str, saved_sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    key = sid.strip()
    if not key:
        return None
    for entry in saved_sources:
        for field in ("source_id", "short_id", "id"):
            val = entry.get(field)
            if isinstance(val, str) and val.strip() == key:
                return entry
    return None


def _label_matches_ref(label: str, ref: _RefInfo) -> bool:
    cleaned = norm_space(fold_name(_TRAILING_ET_AL.sub("", label))).strip()
    if not cleaned:
        return False
    folded = cleaned.casefold()
    if folded == ref.lead:
        return True
    if ref.author_zone and folded == ref.author_zone.casefold():
        return True
    if not ref.title_first and sort_name({"author": cleaned}).casefold() == ref.lead:
        return True
    return False


def _year_matches_ref(
    year_text: str,
    ref: _RefInfo,
    *,
    allow_unlettered_on_lettered: bool = False,
) -> bool:
    stem, letter = _year_stem_and_letter(year_text)
    if not stem or stem != ref.year_stem:
        return False
    if letter:
        return ref.year_letter == letter
    return ref.year_letter == "" or allow_unlettered_on_lettered


def _cite_matches_ref(label: str, year_text: str, ref: _RefInfo, *, sid_doi: str = "") -> bool:
    if sid_doi and ref.doi and sid_doi != ref.doi:
        return False
    return _label_matches_ref(label, ref) and _year_matches_ref(year_text, ref)


def _parse_cite_piece(piece: str) -> tuple[str, str] | None:
    cleaned = _TRAILING_PAGE.sub("", piece.strip()).strip()
    match = _CITE_PIECE.fullmatch(cleaned)
    if match is None:
        return None
    label = match.group(1).rstrip(", ").strip()
    year = norm_space(match.group(2))
    if not label or not year:
        return None
    return label, year


def _visible_cite_pieces(visible: str) -> list[tuple[str, str]]:
    text = visible.strip()
    if not text:
        return []
    if text.startswith("(") and text.endswith(")"):
        pieces: list[tuple[str, str]] = []
        for part in text[1:-1].split(";"):
            parsed = _parse_cite_piece(part)
            if parsed is not None:
                pieces.append(parsed)
        return pieces
    match = _NARRATIVE_VISIBLE.fullmatch(text)
    if match is not None:
        return [(match.group(1).strip(), norm_space(match.group(2)))]
    return []


def _plain_body_cites(plain_body: str, refs: list[_RefInfo]) -> set[int]:
    if not refs or not plain_body.strip():
        return set()
    masked = mask_markers(plain_body)
    cited: set[int] = set()
    for match in re.finditer(r"\(([^()\n]+)\)", masked):
        inner = match.group(1)
        if not _LOOSE_YEAR.search(f"({inner})"):
            continue
        for part in inner.split(";"):
            parsed = _parse_cite_piece(part)
            if parsed is None:
                continue
            label, year = parsed
            for ref in refs:
                if _cite_matches_ref(label, year, ref):
                    cited.add(ref.index)

    for match in _NARRATIVE_PAREN.finditer(masked):
        year = norm_space(match.group(1))
        line_start = masked.rfind("\n", 0, match.start()) + 1
        raw_prefix = masked[max(line_start, match.start() - 160) : match.start()]
        prefix = norm_space(fold_name(raw_prefix)).rstrip()
        if not prefix:
            continue
        folded_prefix = prefix.casefold()
        et_al_match = _NARRATIVE_ET_AL_TAIL.search(prefix)
        multi_match = None if et_al_match else _NARRATIVE_MULTI_TAIL.search(prefix)
        lead_candidate = (
            et_al_match.group(1)
            if et_al_match is not None
            else (multi_match.group(1) if multi_match is not None else "")
        )
        for ref in refs:
            if not _year_matches_ref(year, ref):
                continue
            if lead_candidate and _label_matches_ref(lead_candidate, ref):
                cited.add(ref.index)
                continue
            if ref.lead and re.search(rf"(?<![\w]){re.escape(ref.lead)}$", folded_prefix):
                cited.add(ref.index)
                continue
            if ref.author_zone and re.search(
                rf"(?<![\w]){re.escape(ref.author_zone.casefold())}$", folded_prefix
            ):
                cited.add(ref.index)
    return cited


def _entry_matching_refs(
    entry: dict[str, Any],
    refs: list[_RefInfo],
    *,
    visible_letter: str = "",
) -> set[int]:
    if not refs:
        return set()
    candidates_text: list[str] = []
    stored_ref = str(entry.get("reference") or "").strip()
    if stored_ref:
        candidates_text.append(norm_space(fold_name(stored_ref)).casefold())
    try:
        built_ref, _runs = format_reference_for_style(dict(entry))
    except Exception:
        built_ref = ""
    if built_ref:
        candidates_text.append(norm_space(fold_name(built_ref)).casefold())
    if candidates_text:
        exact = {
            ref.index
            for ref in refs
            if norm_space(fold_name(ref.line)).casefold() in candidates_text
        }
        if exact:
            return exact

    entry_doi = _extract_doi(str(entry.get("doi") or ""))
    if entry_doi:
        doi_hits = {ref.index for ref in refs if ref.doi == entry_doi}
        if doi_hits:
            return doi_hits

    entry_lead = sort_name(entry).casefold()
    entry_author = norm_space(fold_name(str(entry.get("author") or ""))).casefold()
    raw_year = str(entry.get("year") or "").strip()
    entry_stem, entry_letter = _year_stem_and_letter(raw_year) if raw_year else ("no date", "")
    matched = [
        ref
        for ref in refs
        if (
            (entry_lead and ref.lead == entry_lead)
            or (entry_author and ref.author_zone.casefold() == entry_author)
        )
        and ref.year_stem == entry_stem
        and (not entry_letter or ref.year_letter == entry_letter)
    ]
    if len(matched) > 1:
        title = norm_space(fold_name(str(entry.get("title") or ""))).casefold()
        if title:
            narrowed = [
                ref for ref in matched if title in norm_space(fold_name(ref.line)).casefold()
            ]
            if narrowed:
                matched = narrowed
    if len(matched) > 1 and visible_letter:
        narrowed = [ref for ref in matched if ref.year_letter == visible_letter]
        if narrowed:
            matched = narrowed
    return {ref.index for ref in matched}


def _check_word_fields(
    fields: list[tuple[list[tuple[str, str]], str]],
    refs: list[_RefInfo],
    saved_sources: list[dict[str, Any]] | None,
) -> tuple[list[str], set[int]]:
    missing: list[str] = []
    cited: set[int] = set()
    for items, visible in fields:
        pieces = _visible_cite_pieces(visible)
        if saved_sources is not None:
            visible_letter = ""
            if len(items) == 1 and len(pieces) == 1:
                _, visible_letter = _year_stem_and_letter(pieces[0][1])
            for sid, _page in items:
                entry = _lookup_saved_entry(sid, saved_sources)
                if entry is None:
                    if sid not in missing:
                        missing.append(sid)
                    continue
                matched = _entry_matching_refs(entry, refs, visible_letter=visible_letter)
                if matched:
                    cited.update(matched)
                elif sid not in missing:
                    missing.append(sid)
            continue

        piece_matches = [
            {ref.index for ref in refs if _cite_matches_ref(label, year, ref)}
            for label, year in pieces
        ]
        available = list(range(len(pieces)))
        for sid, _page in items:
            sid_doi = _extract_doi(sid)
            if sid_doi:
                doi_hits = {ref.index for ref in refs if ref.doi == sid_doi}
                if doi_hits:
                    cited.update(doi_hits)
                    for idx in available:
                        if piece_matches[idx] & doi_hits:
                            available.remove(idx)
                            break
                    continue
            chosen_idx: int | None = None
            chosen_hits: set[int] = set()
            folded_sid = fold_name(sid).casefold()
            non_short_sid = len(folded_sid) >= 4 and not re.fullmatch(r"s\d+", folded_sid)
            for idx in available:
                label, year = pieces[idx]
                hits = {
                    ref.index
                    for ref in refs
                    if ref.index in piece_matches[idx]
                    and _cite_matches_ref(label, year, ref, sid_doi=sid_doi)
                }
                if not hits:
                    continue
                if non_short_sid and any(
                    folded_sid in fold_name(refs[ref_idx].line).casefold() for ref_idx in hits
                ):
                    chosen_idx = idx
                    chosen_hits = hits
                    break
                if chosen_idx is None:
                    chosen_idx = idx
                    chosen_hits = hits
            if chosen_idx is not None:
                cited.update(chosen_hits)
                available.remove(chosen_idx)
            elif sid not in missing:
                missing.append(sid)
    return missing, cited


def _owning_sequence(path: Path) -> Path | None:
    current = path.resolve().parent
    for parent in (current, *current.parents):
        if (
            (parent / "sequence.db").is_file()
            or (parent / "state.json").is_file()
            or (parent / ".drafts").is_dir()
        ):
            return parent
    return None


def _word_lines(path: Path, sequence: Path | None) -> list[str]:
    digest = file_sha256(path)
    document = _open(path)
    if document is None:
        opened = ["opened\tno", "sightings\tnone"]
    else:
        body, references = _split(document)
        plain_body, fields = _body_parts(body)
        opened = ["opened\tyes", *_sighting_lines(plain_body)]
        reference_paragraphs = [paragraph for paragraph in references if paragraph.text.strip()]
        reference_lines = [paragraph.text.strip() for paragraph in reference_paragraphs]
        title_flags = [_paragraph_lead_is_italic(paragraph) for paragraph in reference_paragraphs]
        refs = _ref_infos(reference_paragraphs, title_flags)
        saved_sources = _load_saved_sources(path, sequence)
        if reference_lines:
            opened.append(f"references-alphabetical\t{_alphabetical(reference_lines, title_flags)}")
            opened.append(
                f"same-author-same-year-lacks-letter\t{_lacks_letter(reference_lines, title_flags)}"
            )
        else:
            opened.append("references-alphabetical\tabsent")
            opened.append("same-author-same-year-lacks-letter\tabsent")
        field_gaps, cited_refs = _check_word_fields(fields, refs, saved_sources)
        marker_gaps = uncovered_citation_markers(
            saved_sources or (),
            reference_lines,
            [plain_body],
        )
        gaps = list(dict.fromkeys([*field_gaps, *marker_gaps]))
        if gaps:
            opened.extend(f"citation-without-entry\t{gap}" for gap in gaps)
        else:
            opened.append("citation-without-entry\tnone")
        if reference_lines:
            if saved_sources is not None:
                for short_id in marker_ids(plain_body):
                    entry = _lookup_saved_entry(short_id, saved_sources)
                    if entry is not None:
                        cited_refs.update(_entry_matching_refs(entry, refs))
            cited_refs.update(_plain_body_cites(plain_body, refs))
            uncited = [norm_space(ref.line) for ref in refs if ref.index not in cited_refs]
            if uncited:
                opened.extend(f"entry-without-citation\t{line}" for line in uncited)
            else:
                opened.append("entry-without-citation\tnone")
        else:
            opened.append("entry-without-citation\tabsent")
    if sequence is None:
        stored: set[str] = set()
        review_visible = False
    else:
        stored = _stored_review_word_hashes(sequence)
        review_visible = True
    match = digest in stored
    opened.append(f"file-fingerprint\t{digest}")
    if not review_visible:
        opened.append(f"stored-review-fingerprint\t{_CANNOT_SEE_REVIEW}")
    elif match:
        opened.append(f"stored-review-fingerprint\t{digest}")
    elif stored:
        opened.extend(f"stored-review-fingerprint\t{item}" for item in sorted(stored))
    else:
        opened.append("stored-review-fingerprint\tabsent")
    opened.append(f"fingerprint-match\t{'yes' if match else 'no'}")
    return opened


def _text_lines(path: Path) -> list[str]:
    try:
        text = decode_stored_text(path.read_bytes())
    except (OSError, UnicodeError):
        return ["opened\tno", "sightings\tnone"]
    return ["opened\tyes", *_sighting_lines(text)]


def _one(target: Path, path: Path) -> str:
    lines = [f"file\t{_relative(target, path)}"]
    if path.suffix.casefold() in _WORD:
        lines.extend(_word_lines(path, _owning_sequence(path)))
    else:
        lines.extend(_text_lines(path))
    return "\n".join(lines)


def render(target: Path) -> str:
    """The report for one file or for every essay text and Word file under a folder."""
    if target.is_file() and target.suffix.casefold() not in _SUPPORTED:
        return f"file\t{target.name}\nskipped\tthis file was skipped\n"
    paths = _files(target)
    if not paths:
        return "files\tnone\n"
    body = "\n\n".join(_one(target, path) for path in paths)
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report citation checks and stored fingerprints. The path is not changed."
    )
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    target = args.path
    if not target.exists():
        print(f"No such file: {target}", file=sys.stderr)
        return 1
    sys.stdout.write(render(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
