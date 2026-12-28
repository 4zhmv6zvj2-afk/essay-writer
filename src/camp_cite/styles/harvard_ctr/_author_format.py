"""Problem 2 Harvard author formatting and accepted-variant matching helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.names import (
    ET_AL_TAIL as _ET_AL,
)
from camp_cite.names import (
    fold_name,
    is_generational_suffix,
    is_organisation_name,
    normalize_surname_case,
    split_given_suffix,
    split_natural_person_parts,
    split_trailing_editor_paren,
)
from camp_cite.styles.harvard_ctr._author_text import (
    _CONJUNCTION,
    _format_person_entry,
    _is_loose_initial_part,
    _is_personal_given_token,
    _parse_inverted_sequence,
    clean_str,
    clean_text,
    given_initials,
    normalize_author,
)

__all__ = [
    "accepted_author_variants",
    "format_harvard_author",
]


def _join_authors(parts: Sequence[str], style: Mapping[str, Any] | None = None) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    and_word = str(style["author_and"]) if style is not None else "and"
    comma = str(style["author_comma"]) if style is not None else ", "
    if len(parts) == 2:
        return f"{parts[0]} {and_word} {parts[1]}"
    return comma.join(parts[:-1]) + f" {and_word} " + parts[-1]


def _strip_trailing_conjunctions(text: str) -> str:
    end = len(text)
    while end > 0 and text[end - 1].isspace():
        end -= 1
    while end > 0:
        if text[end - 1] == "&":
            conj_start = end - 1
        elif end >= 3 and text[end - 1] in "dD" and text[end - 2] in "nN" and text[end - 3] in "aA":
            conj_start = end - 3
        else:
            break
        if conj_start == 0 or not (text[conj_start - 1].isspace() or text[conj_start - 1] == ","):
            break
        end = conj_start
        while end > 0 and (text[end - 1].isspace() or text[end - 1] == ","):
            end -= 1
    return text[:end]


def _has_ambiguous_comma_join(items: Sequence[str]) -> bool:
    if len(items) < 3:
        return False
    prefix = items[:-1]
    for idx in range(len(prefix) - 1):
        first = prefix[idx]
        second = prefix[idx + 1]
        if "," in first or "," in second:
            continue
        if is_organisation_name(first) or is_organisation_name(second):
            continue
        if is_generational_suffix(first) or _is_loose_initial_part(first):
            continue
        if any(ch.isdigit() or ch in "()[]" for ch in first):
            continue
        given_core, _ = split_given_suffix(second)
        if not given_core or is_generational_suffix(given_core):
            continue
        if _is_loose_initial_part(given_core) or all(
            _is_personal_given_token(tok) for tok in given_core.split()
        ):
            return True
    return False


def _format_no_comma_chunk(chunk: str) -> tuple[str | None, bool]:
    if is_organisation_name(chunk):
        return (chunk, False)
    split = split_natural_person_parts(chunk)
    if split is not None:
        family, given, gen_suffix = split
        return (_format_person_entry(family, given, gen_suffix), True)
    if len(chunk.split()) == 1:
        return (chunk, False)
    return (None, False)


def _format_comma_chunk(
    chunk_clean: str,
    *,
    single_chunk: bool,
    all_chunks_have_comma: bool,
) -> tuple[list[str], bool] | None:
    if "," not in chunk_clean:
        item_str, was_conv = _format_no_comma_chunk(chunk_clean)
        if item_str is None:
            return None
        return ([item_str], was_conv)
    subparts = [part.strip() for part in chunk_clean.split(",") if part.strip()]
    allow_words = (single_chunk and len(subparts) <= 3) or all_chunks_have_comma
    inv = _parse_inverted_sequence(subparts, allow_given_words=allow_words)
    if inv is not None:
        rendered: list[str] = []
        converted = False
        for fam, giv, gen_suffix in inv:
            entry = _format_person_entry(fam, giv, gen_suffix)
            rendered.append(entry)
            if entry != f"{normalize_surname_case(fam)}, {giv}":
                converted = True
        return (rendered, converted)
    natural_splits = [split_natural_person_parts(part) for part in subparts]
    if len(subparts) >= 2 and all(item is not None for item in natural_splits):
        return ([_format_person_entry(*item) for item in natural_splits if item is not None], True)
    return None


def _format_comma_authors(head: str, fallback: str, tail_suffix: str) -> str:
    raw_chunks = [c.strip().rstrip(",").strip() for c in _CONJUNCTION.split(head) if c.strip()]
    all_chunks_have_comma = len(raw_chunks) >= 2 and all("," in c for c in raw_chunks)
    rendered_items: list[str] = []
    converted = False
    for chunk_clean in raw_chunks:
        if not chunk_clean:
            continue
        parsed = _format_comma_chunk(
            chunk_clean,
            single_chunk=(len(raw_chunks) == 1),
            all_chunks_have_comma=all_chunks_have_comma,
        )
        if parsed is None:
            return fallback
        chunk_items, chunk_converted = parsed
        rendered_items.extend(chunk_items)
        converted = converted or chunk_converted
    if not rendered_items or not converted or _has_ambiguous_comma_join(rendered_items):
        return fallback
    return _join_authors(rendered_items) + tail_suffix


def _format_plain_authors(head: str, normalized: str, fallback: str, tail_suffix: str) -> str:
    chunks = [chunk.strip() for chunk in _CONJUNCTION.split(head) if chunk.strip()]
    if not chunks:
        return normalized
    rendered: list[str] = []
    converted = False
    for chunk in chunks:
        item_str, was_conv = _format_no_comma_chunk(chunk)
        if item_str is None:
            return fallback
        rendered.append(item_str)
        converted = converted or was_conv
    if not converted or _has_ambiguous_comma_join(rendered):
        return fallback
    return _join_authors(rendered) + tail_suffix


def _split_author_head_and_tail(normalized: str) -> tuple[str, str, bool]:
    body, ed_suffix = split_trailing_editor_paren(normalized)
    if ed_suffix and (not body or is_organisation_name(body)):
        return (body, ed_suffix, True)
    suffix = ""
    et_al = _ET_AL.search(body)
    if et_al is not None:
        raw_head = body[: et_al.start()].strip()
        head = _strip_trailing_conjunctions(raw_head)
        if head != raw_head:
            head = normalize_author(head, organisation=False)
        suffix = " et al."
    else:
        head = body
    return (head, suffix + ed_suffix, False)


def format_harvard_author(author: str, *, organisation: bool = False) -> str:
    """Format personal authors as ``Family, Initials.`` while keeping organisations intact."""
    if not isinstance(author, str) or not author.strip():
        return author
    cleaned = author.strip()
    if organisation:
        return cleaned
    normalized = normalize_author(cleaned, organisation=False)
    if is_organisation_name(normalized):
        return normalized
    head, tail_suffix, is_org_ed = _split_author_head_and_tail(normalized)
    if is_org_ed:
        return f"{head}{tail_suffix}" if head else normalized
    fallback = f"{head}{tail_suffix}" if tail_suffix else normalized
    if not head or is_organisation_name(head):
        return f"{head}{tail_suffix}" if (head and tail_suffix) else normalized
    if ";" in head:
        semi_pieces = [piece.strip() for piece in head.split(";") if piece.strip()]
        if not semi_pieces:
            return normalized
        formatted_pieces = [format_harvard_author(piece) for piece in semi_pieces]
        if _has_ambiguous_comma_join(formatted_pieces):
            return "; ".join(formatted_pieces) + tail_suffix
        return _join_authors(formatted_pieces) + tail_suffix
    if "," in head:
        return _format_comma_authors(head, fallback, tail_suffix)
    return _format_plain_authors(head, normalized, fallback, tail_suffix)


def _parse_record_mapping(
    record: Mapping[str, Any], *, strip_suffix: bool = False
) -> tuple[bool, str, str, str, bool]:
    has_et_al = record.get("et_al") is True
    org = record.get("organisation")
    if isinstance(org, str) and org.strip():
        return (True, org.strip(), "", "", has_et_al)
    family = clean_text(record.get("family")) or ""
    given = clean_text(record.get("given")) or ""
    suffix = clean_text(record.get("suffix")) or ""
    if given and family:
        given_core, inline_suffix = split_given_suffix(given)
        if strip_suffix or (not suffix and inline_suffix):
            given = given_core
            suffix = suffix or inline_suffix
    return (False, family, given, suffix, has_et_al)


def _record_text(record: Mapping[str, Any]) -> str:
    is_org, family, given, suffix, _has_et_al = _parse_record_mapping(record)
    if is_org:
        return family
    if given and family:
        return _format_person_entry(family, given, suffix)
    if family and suffix:
        return f"{family}, {suffix}"
    return family


def _structured_author_text(
    source: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
) -> str:
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return ""
    parts: list[str] = []
    has_et_al = False
    for record in records:
        if isinstance(record, str):
            raw = record.strip()
            if _ET_AL.search(raw) is not None:
                has_et_al = True
                raw = _ET_AL.sub("", raw).strip()
            if raw:
                parts.append(format_harvard_author(raw))
        elif isinstance(record, Mapping):
            if record.get("et_al") is True:
                has_et_al = True
            piece = _record_text(record)
            if piece:
                parts.append(piece)
    joined = _join_authors(parts, style)
    if has_et_al and joined:
        label = str(style["et_al_label"]) if style is not None else "et al."
        return f"{joined} {label}"
    return joined


def _flat_harvard_author_fallback(author: str) -> str:
    if not author:
        return ""
    cleaned = fold_name(author).strip()
    if is_organisation_name(cleaned):
        return cleaned
    has_et_al = _ET_AL.search(cleaned) is not None
    head = _ET_AL.sub("", cleaned).strip() if has_et_al else cleaned
    if not head:
        return ""
    if "," in head:
        return f"{head} et al." if has_et_al else ""
    if is_organisation_name(head):
        return f"{head} et al." if has_et_al else head
    chunks = [chunk.strip() for chunk in _CONJUNCTION.split(head) if chunk.strip()]
    if not chunks:
        return ""
    parts: list[str] = []
    for chunk in chunks:
        split = split_natural_person_parts(chunk)
        if split is not None:
            family, given, gen_suffix = split
            initials = given_initials(given)
            if not initials:
                return ""
            parts.append(
                f"{family}, {initials}, {gen_suffix}" if gen_suffix else f"{family}, {initials}"
            )
            continue
        words = chunk.split()
        if len(words) < 2:
            return ""
        family = words[-1]
        initials = given_initials(" ".join(words[:-1]))
        if not initials:
            return ""
        parts.append(f"{family}, {initials}")
    joined = _join_authors(parts)
    return f"{joined} et al." if has_et_al and joined else joined


def accepted_author_variants(source: Mapping[str, Any]) -> tuple[str, ...]:
    """Author renderings accepted on a reference line for compliance verification."""
    raw_author = clean_str(source.get("author"))
    listed_author = _structured_author_text(source)
    is_org = source.get("organisation") is True
    formatted_author = format_harvard_author(raw_author, organisation=is_org) if raw_author else ""
    fallback_author = "" if is_org else _flat_harvard_author_fallback(raw_author)
    return tuple(
        dict.fromkeys(
            item for item in (raw_author, listed_author, formatted_author, fallback_author) if item
        )
    )
