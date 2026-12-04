"""Live writing-path checks for marker-only citations and model reference lines.

The writing model cites saved sources with source markers only:
`[@S3]`, `[@S3, p. 12]`, `[@S3, pp. 12-14]`, `[@S3; @S7]`, and `@S3` when
the author is the subject. Author-year citation text and model-supplied
reference lines are refused so the model retries; the tool does not fall
back to reading prose. Ordinary dates such as `(1922)` never block.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_ITEM = re.compile(r"@S([1-9]\d*)(?:,\s*(p|pp)\.\s+(\d+(?:\s*[-–—]\s*\d+)?))?\Z")
_NARRATIVE_MARKER = re.compile(r"@S([1-9]\d*)")
_MODEL_REF_KEYS = ("references_markdown", "references", "bibliography", "reference_list")
_REF_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.)]?\s*)?"
    r"(?:references|reference\s+list|bibliography|works\s+cited)(?:\*\*|__)?\s*:?\s*$",
    re.IGNORECASE,
)
_YEAR_CORE = r"(?:1[6-9]|20)\d{2}[a-z]?"
_YEAR_OR_ND = rf"(?:{_YEAR_CORE}|no\s+date|n\.d\.)"
_REF_ENTRY_INITIALS = re.compile(
    rf"^\s*[^\W\d_][^\n()]{{0,120}},\s*[A-Z]\.(?:[A-Z]\.|[\s\-]*[A-Z]\.)*"
    rf"[^\n()]{{0,200}}\(\s*{_YEAR_OR_ND}\s*\)\s+"
    r"(?:['\"\u2018\u2019\u201c\u201d]|[^\n]*(?:,\s*\d+\s*\(|,\s*pp?\.\s*\d|\bAvailable\s+at:|\bdoi:|\bhttps?://))",
    re.UNICODE | re.IGNORECASE,
)
_REF_ENTRY_AVAILABLE = re.compile(
    rf"\(\s*{_YEAR_OR_ND}\s*\)[^\n]*\bAvailable\s+at:\s*(?:doi:|https?://)",
    re.IGNORECASE,
)
_PAREN_SPAN = re.compile(r"\(([^()\n]+)\)")
_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"spring|summer|autumn|fall|winter)"
)
_PURE_DATE_PART = re.compile(
    rf"^(?:(?:in|since|from|before|after|until|by|to|up\s+to|through|during|around|circa|"
    rf"c\.|between|as\s+of|accessed:?)\s+)?(?:{_MONTHS}\s+)?(?:\d{{1,2}}\s+{_MONTHS}\s+)?"
    rf"(?:1[6-9]|20)\d{{2}}(?:\s*(?:[-–—/]|to|and)\s*(?:{_MONTHS}\s+)?"
    rf"(?:\d{{1,2}}\s+{_MONTHS}\s+)?(?:\d{{1,4}}))?$",
    re.IGNORECASE,
)
_PAREN_AUTHOR_YEAR = re.compile(
    rf"^(?:(?:see|e\.g\.|cf\.|citing|quoted\s+in|cited\s+in)\s+)?"
    rf"(?P<author>[^\W\d_][^\n();]*?)(?:,\s*|\s+)(?P<year>{_YEAR_OR_ND})"
    rf"(?:\s*,\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?)?$",
    re.UNICODE | re.IGNORECASE,
)
_NARRATIVE_YEAR_BRACKET = re.compile(
    rf"\(\s*(?P<year>{_YEAR_OR_ND})(?P<page>\s*,\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?)?\s*\)",
    re.IGNORECASE,
)
_NAME_WORD = (
    r"[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u017E][^\W\d_]*(?:[-'\u2010\u2011\u2019][^\W\d_]+)*"
)
_EXPLICIT_NARRATIVE_BEFORE = re.compile(
    rf"(?:{_NAME_WORD}\s+et\s+al\.?|"
    rf"{_NAME_WORD}(?:\s*,\s*{_NAME_WORD})*\s+(?:and|&)\s+{_NAME_WORD}|"
    rf"{_NAME_WORD},\s*[A-Z]\.(?:\s*[A-Z]\.)*)\s*$",
    re.UNICODE,
)
_TITLE_PREFIX = re.compile(rf"\b(?:Dr|Prof|Mr|Mrs|Ms)\.?\s+{_NAME_WORD}\s*$", re.UNICODE)
_CAP_TAIL = re.compile(rf"(?:{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}})\s*$", re.UNICODE)
_NON_AUTHOR_WORDS = frozenset(
    (
        "act agreement april august autumn bank basin bill brief budget census chapter charter "
        "city code compact conference convention council court crisis december declaration delta "
        "directive downturn draft drought earthquake edition fall february figure flood forum "
        "framework friday fund guide handbook hurricane index initiative january journal july "
        "june law list manual march may model monday note november october order outbreak "
        "pandemic plan policy press program programme project protocol recession regulation "
        "report review river rule saturday sea section september spring standard state states "
        "strategy study summer summit sunday survey table thursday times treaty tuesday union "
        "update version war wednesday winter"
    ).split()
)


@dataclass(frozen=True)
class MarkerIssue:
    code: str
    reason: str
    found: tuple[str, ...] = ()


def _broken_end(text: str, index: int) -> int:
    end = index + 2
    while end < len(text) and not text[end].isspace() and text[end] not in "[]":
        end += 1
    return end


def _parse_bracket_items(inside: str) -> tuple[str, ...] | None:
    parts = [part.strip() for part in inside.split(";")]
    if not parts or any(not part for part in parts):
        return None
    ids: list[str] = []
    for part in parts:
        match = _ITEM.fullmatch(part)
        if match is None:
            return None
        label, page = match.group(2), match.group(3) or ""
        if (label == "p" and not page.isdigit()) or (
            label == "pp" and re.search(r"[-–—]", page) is None
        ):
            return None
        ids.append(f"S{match.group(1)}")
    return tuple(ids)


def extract_markers(text: str) -> tuple[list[tuple[int, int, tuple[str, ...]]], list[str]]:
    """Return `(valid_spans, broken_markers)` for one text string."""
    spans: list[tuple[int, int, tuple[str, ...]]] = []
    broken: list[str] = []
    index, length = 0, len(text)
    while index < length:
        bracket, at = text.find("[", index), text.find("@", index)
        if bracket < 0 and at < 0:
            break
        if at >= 0 and (bracket < 0 or at < bracket):
            if at > 0 and text[at - 1].isalnum():
                index = at + 1
                continue
            match = _NARRATIVE_MARKER.match(text, at)
            if match is not None:
                end = match.end()
                if end < length and text[end].isalnum():
                    bad_end = _broken_end(text, at)
                    broken.append(text[at:bad_end])
                    index = bad_end
                else:
                    spans.append((at, end, (f"S{match.group(1)}",)))
                    index = end
                continue
            if text.startswith("@S", at):
                bad_end = _broken_end(text, at)
                broken.append(text[at:bad_end])
                index = bad_end
            else:
                index = at + 1
            continue
        end = text.find("]", bracket + 1)
        chunk_end = length if end < 0 else end + 1
        chunk = text[bracket:chunk_end]
        if "@S" not in chunk:
            index = bracket + 1 if end < 0 else chunk_end
            continue
        if end < 0:
            broken.append(chunk)
            break
        items = _parse_bracket_items(text[bracket + 1 : end])
        if items is None:
            broken.append(chunk)
        else:
            spans.append((bracket, chunk_end, items))
        index = chunk_end
    return spans, broken


def has_markers(text: str) -> bool:
    """True when the text contains at least one valid source marker."""
    return isinstance(text, str) and "@S" in text and bool(extract_markers(text)[0])


def _mask_spans(text: str, spans: Sequence[tuple[int, int, tuple[str, ...]]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end, _ids in spans:
        for pos in range(start, min(end, len(chars))):
            chars[pos] = " "
    return "".join(chars)


def marker_ids(text: str) -> list[str]:
    """Ordered unique short ids (`S1`, ...) from valid source markers in text."""
    if not isinstance(text, str) or "@S" not in text:
        return []
    spans, _broken = extract_markers(text)
    return list(dict.fromkeys(ident for _start, _end, ids in spans for ident in ids))


def mask_markers(text: str) -> str:
    """Replace valid source markers in text with spaces for prose checks."""
    if not isinstance(text, str) or "@S" not in text:
        return text if isinstance(text, str) else ""
    return _mask_spans(text, extract_markers(text)[0])


def _reference_hits(text: str) -> list[str]:
    hits: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if _REF_HEADING.fullmatch(line):
            hits.append(line)
        elif _REF_ENTRY_INITIALS.match(line) or _REF_ENTRY_AVAILABLE.search(line):
            hits.append(line[:120])
    return hits


def _known_author_keys(sources: Sequence[Mapping[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for entry in sources:
        raw_authors = entry.get("authors")
        if isinstance(raw_authors, list):
            for item in raw_authors:
                if isinstance(item, Mapping):
                    for field in ("family", "organisation"):
                        val = item.get(field)
                        if isinstance(val, str) and val.strip():
                            keys.add(val.strip().casefold())
        author = entry.get("author")
        if isinstance(author, str) and author.strip():
            for chunk in re.split(r"\s*(?:&|\band\b|,)\s*", author.strip(), flags=re.IGNORECASE):
                cleaned = chunk.strip().rstrip(".")
                if len(cleaned) >= 2 and not re.fullmatch(r"[A-Z]\.?", cleaned):
                    keys.add(cleaned.casefold())
                    keys.add(cleaned.split()[-1].casefold())
    return keys


def _is_paren_author_year(part: str) -> bool:
    cleaned = " ".join(part.split()).strip()
    if not cleaned or _PURE_DATE_PART.fullmatch(cleaned):
        return False
    match = _PAREN_AUTHOR_YEAR.fullmatch(cleaned)
    if match is None:
        return False
    words = [w.strip(".,;:") for w in match.group("author").split() if w.strip(".,;:")]
    if not words or not any(word[0].isupper() for word in words):
        return False
    return not all(word.casefold() in _NON_AUTHOR_WORDS for word in words)


def _author_year_hits(masked_text: str, sources: Sequence[Mapping[str, Any]]) -> list[str]:
    hits: list[str] = []
    seen: set[str] = set()

    def record(surface: str) -> None:
        cleaned = " ".join(surface.split()).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            hits.append(cleaned)

    for match in _PAREN_SPAN.finditer(masked_text):
        parts = [part.strip() for part in match.group(1).split(";") if part.strip()]
        if parts and any(_is_paren_author_year(part) for part in parts):
            record(match.group(0))

    known_authors = _known_author_keys(sources)
    for match in _NARRATIVE_YEAR_BRACKET.finditer(masked_text):
        line_start = masked_text.rfind("\n", 0, match.start()) + 1
        clause = re.split(r"[.?!;:]\s+", masked_text[line_start : match.start()])[-1]
        if not clause.strip():
            continue
        for pattern in (_EXPLICIT_NARRATIVE_BEFORE, _TITLE_PREFIX):
            found = pattern.search(clause)
            if found is not None:
                record(f"{found.group(0).strip()} {match.group(0)}")
                break
        else:
            tail = _CAP_TAIL.search(clause)
            if tail is None:
                continue
            phrase = tail.group(0).strip()
            words = phrase.split()
            folded = [w.casefold() for w in words]
            year_text = match.group("year").strip()
            if (
                match.group("page")
                or re.fullmatch(r"\d{4}[a-z]", year_text)
                or year_text.casefold() in {"no date", "n.d."}
                or phrase.casefold() in known_authors
                or (len(words) <= 2 and folded[-1] in known_authors)
                or (len(words) == 1 and folded[0] not in _NON_AUTHOR_WORDS)
            ):
                record(f"{phrase} {match.group(0)}")
    return hits


def _short_id_counts(sources: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in sources:
        ident = entry.get("short_id")
        if isinstance(ident, str) and ident.strip():
            counts[ident.strip()] = counts.get(ident.strip(), 0) + 1
    return counts


def check_writer_text(
    text: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
) -> MarkerIssue | None:
    """Check one model-written text for reference lines, bad markers, or author-year citations."""
    if not isinstance(text, str) or not text.strip():
        return None
    ref_hits = _reference_hits(text)
    if ref_hits:
        return MarkerIssue(
            code="references-from-model",
            reason=(
                "Do not supply a reference list or reference lines. "
                "The tool builds References from sources.json. "
                "Remove the reference lines and retry with source markers only."
            ),
            found=tuple(ref_hits[:5]),
        )
    spans, broken = extract_markers(text)
    if broken:
        shown = ", ".join(broken[:5])
        return MarkerIssue(
            code="source-marker",
            reason=(
                f"Source marker syntax is not readable ({shown}). "
                "Use [@S3], [@S3, p. 12], [@S3, pp. 12-14], [@S3; @S7], or @S3 and retry."
            ),
            found=tuple(broken[:5]),
        )
    if require_known_ids and spans:
        counts = _short_id_counts(sources)
        unknown = list(
            dict.fromkeys(
                ident for _s, _e, ids in spans for ident in ids if counts.get(ident, 0) != 1
            )
        )
        if unknown:
            shown = ", ".join(unknown[:5])
            return MarkerIssue(
                code="source-marker",
                reason=(
                    f"Unknown source marker id: {shown}. "
                    "Cite only saved source ids from sources.json and retry."
                ),
                found=tuple(unknown[:5]),
            )
    if forbid_author_year or spans:
        author_year = _author_year_hits(_mask_spans(text, spans), sources)
        if author_year:
            shown = ", ".join(author_year[:5])
            return MarkerIssue(
                code="author-year",
                reason=(
                    f"Author-year citation text is not allowed ({shown}). "
                    "Write saved source markers only ([@S3], [@S3, p. 12], [@S3; @S7], or @S3) and retry."
                ),
                found=tuple(author_year[:5]),
            )
    return None


def _has_non_empty_value(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(
            (isinstance(item, str) and bool(item.strip()))
            or (isinstance(item, dict) and bool(item))
            for item in value
        )
    return isinstance(value, dict) and bool(value)


def check_writer_pack(
    pack: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
) -> MarkerIssue | None:
    """Check a model-supplied pack for reference lines, bad markers, or author-year text."""
    for key in _MODEL_REF_KEYS:
        if key in pack and _has_non_empty_value(pack.get(key)):
            return MarkerIssue(
                code="references-from-model",
                reason=(
                    f"Do not supply {key} from the model. "
                    "The tool builds References from sources.json. "
                    "Remove the reference lines and retry with source markers only."
                ),
                found=(key,),
            )
    sections = pack.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, Mapping):
                continue
            heading = section.get("heading")
            if isinstance(heading, str) and _REF_HEADING.fullmatch(heading.strip()):
                return MarkerIssue(
                    code="references-from-model",
                    reason=(
                        "Do not include a References section from the model. "
                        "The tool builds References from sources.json. "
                        "Remove that section and retry with source markers only."
                    ),
                    found=(heading.strip(),),
                )
            body = section.get("body")
            if isinstance(body, str) and body.strip():
                issue = check_writer_text(
                    body,
                    sources,
                    require_known_ids=require_known_ids,
                    forbid_author_year=forbid_author_year,
                )
                if issue is not None:
                    return issue
    return None
