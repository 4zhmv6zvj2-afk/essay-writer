"""Stage 4a/4b annotation and critical-review prose validators and format rules."""

from __future__ import annotations

import re
from typing import Any

from camp_cite.coerce import sanitize_text_field
from essay_writer.citations.camp_cite_adapter import (
    format_harvard_author,
    format_reference_for_style,
    normalize_essay_style,
)
from essay_writer.citations.cite_open import (
    lookup_page_covers,
    page_span_printed,
    printed_pages_for,
)
from essay_writer.citations.textutil import WORD, bare_surname, family_name, span_in_gathered_text
from essay_writer.citations.writer_markers import is_reference_line

JOURNAL_SHAPE = (
    "Surname, Initial. (Year) 'Article title', Journal Title, "
    "volume(issue), pp. start\u2013end. Available at: https://doi.org/10.xxxx/xxxxx"
)
BOOK_SHAPE = "Surname, Initial. (Year) Title. Publisher."
WEB_SHAPE = "Organisation (Year) Title. Available at: URL (Accessed: date)."

ANNOTATION_SENTENCES = (
    "Each annotation is a few full sentences after the citation, written so a student can read them aloud: "
    "what the paper did, what it found, and how it helps this assignment. "
    "Keep mark-scheme words the brief uses, and gloss each one in plain English the first time. "
    "Do not delete those words."
)

ANNOTATION_PARTS = (
    "Harvard Referencing annotated bibliography format: the citation line stays exact, then the annotation sentences "
    "(what the paper did, what it found, and how it helps this assignment).",
    "Do not delete those words.",
    "Do not replace that paragraph with a shortened bibliography or a citation line that has no sentences.",
    f"Journal: {JOURNAL_SHAPE}. Book: {BOOK_SHAPE} Web page: {WEB_SHAPE}",
    "A missing page, DOI, volume, journal, publisher, or access date stays blank.",
    "Do not invent it.",
    "The full reference pass is stage 9.",
)
ANNOTATION_FORMAT = " ".join(ANNOTATION_PARTS)

_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')
_PAGE = re.compile(r"\bpp?\.\s*([0-9]+(?:\s*[-–—]\s*[0-9]+)?)")
_INITIAL = re.compile(r"\b([A-Z])\.")
_ABBREV = re.compile(r"\b(?:pp|p|vol|no|fig|Dr|Mr|Ms|Prof)\.", re.IGNORECASE)
_ET_AL = re.compile(r"\bet al\.", re.IGNORECASE)
_BIBLIO_TAIL = re.compile(r"^['‘][^'’]+['’](?:\s*,\s*[^.]*)?\.?$")
_BIBLIO_DOI = re.compile(r"\bDOI:\s*+\S+", re.IGNORECASE)
_BIBLIO_ACCESSED_URL = re.compile(r"\b(?:accessed|viewed)\s++[^\n]{1,60}https?://", re.IGNORECASE)
_BIBLIO_VOL = re.compile(r"\bvol\.\s*+\d", re.IGNORECASE)
_URL_OR_DOI_TOKEN = re.compile(
    r"(?:https?://[^\s<>\"']{4,300}|\bDOI:\s*+10\.\d{4,9}/[^\s<>\"']{1,200})", re.IGNORECASE
)
_ND_TOKEN = re.compile(r"\bn\.d\.", re.IGNORECASE)


def _clean(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text or None


def _formatted_author_lead(source: dict[str, Any]) -> str:
    raw = _clean(source.get("author"))
    if not raw:
        return ""
    sanitized = sanitize_text_field(raw)
    if not sanitized:
        return ""
    return (
        format_harvard_author(sanitized, organisation=source.get("organisation") is True)
        .rstrip(".")
        .strip()
    )


def _protect_url_doi_dots(match: re.Match[str]) -> str:
    tok = match.group(0)
    if tok.endswith("."):
        return tok[:-1].replace(".", "\x00") + "."
    return tok.replace(".", "\x00")


def _protect_dots(text: str) -> str:
    text = _URL_OR_DOI_TOKEN.sub(_protect_url_doi_dots, text)
    text = _ND_TOKEN.sub(lambda match: match.group(0).replace(".", "\x00"), text)
    text = _ET_AL.sub("et al\x00", text)
    text = _ABBREV.sub(lambda match: match.group(0)[:-1] + "\x00", text)
    text = _INITIAL.sub(lambda match: match.group(1) + "\x00", text)
    return re.sub(r"(?<=\d)\.(?=\d)", "\x00", text)


def _full_sentences(text: str) -> list[str]:
    protected = _protect_dots(text)
    found: list[str] = []
    for match in re.finditer(r"[^.!?]+[.!?]", protected):
        raw = match.group(0).replace("\x00", ".").strip()
        if len(WORD.findall(raw)) >= 4:
            found.append(raw)
    return found


def _biblio_span(span: str) -> bool:
    text = span.strip()
    if re.search(r"Available at:", text, re.IGNORECASE):
        return True
    if re.search(r"\bpp?\.\s*\d", text, re.IGNORECASE):
        return True
    if (
        _BIBLIO_DOI.search(text) is not None
        or _BIBLIO_ACCESSED_URL.search(text) is not None
        or _BIBLIO_VOL.search(text) is not None
    ):
        return True
    if is_reference_line(text):
        return True
    return _BIBLIO_TAIL.match(text) is not None


def _real_sentences(text: str) -> list[str]:
    return [span for span in _full_sentences(text) if not _biblio_span(span)]


def _drop_in_text(text: str, source: dict[str, Any]) -> str:
    author = _formatted_author_lead(source)
    year = _clean(source.get("year"))
    if not author or not year:
        return text
    surname = author.split(",")[0].strip()
    if not surname:
        return text
    text = re.sub(
        rf"\b{re.escape(surname)}\s*,\s*(?:[A-Z]\.\s*)+\(\s*{re.escape(year)}\s*\)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"\b{re.escape(surname)}\s*,\s*[A-Z]{{1,4}}\s+{re.escape(year)},",
        " ",
        text,
    )
    text = re.sub(
        rf"\b{re.escape(surname)}\s*\(\s*{re.escape(year)}\s*\)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(
        rf"\(\s*{re.escape(surname)}(?:\s*,\s*|\s+){re.escape(year)}\s*\)",
        " ",
        text,
        flags=re.IGNORECASE,
    )


def _cite_only(text: str, source: dict[str, Any], line: str) -> bool:
    if line and line in text:
        return True
    if is_reference_line(text):
        return True
    if re.search(r"Available at:", text, re.IGNORECASE):
        return True
    if re.match(r"^[A-Z][^,\n]{0,80},\s*[A-Z]\.", text) and re.search(r"\(\d{4}\)", text):
        return True
    author = _formatted_author_lead(source)
    year = _clean(source.get("year"))
    if not author or not year:
        return False
    surname = author.split(",")[0].strip()
    if (
        surname
        and re.search(rf"\b{re.escape(surname)}\b", text, flags=re.IGNORECASE)
        and year in text
    ):
        bare = re.sub(r"['’]", " ", _drop_in_text(text, source))
        return len(WORD.findall(bare)) < 4
    return False


def _annotation_shape(
    label: str,
    source: dict[str, Any],
    prose: str,
    *,
    referencing_style: str | None = None,
) -> list[dict[str, str]]:
    """Refuse a fragment or a citation line. Do not score vocabulary."""
    text = " ".join(prose.split())
    if is_reference_line(text) and len(_full_sentences(text)) <= 1:
        return [
            {
                "code": "annotation-prose",
                "reason": (
                    f"{label} is a citation line with no sentences. "
                    "Add a few full sentences a student can read aloud: "
                    "what the paper did, what it found, and how it helps this assignment."
                ),
            }
        ]
    line, _runs = format_reference_for_style(source, referencing_style=referencing_style)
    ctr_line = (
        line
        if normalize_essay_style(referencing_style) == "harvard_ctr"
        else format_reference_for_style(source, referencing_style="harvard_ctr")[0]
    )
    remainder = text
    for candidate_line in (line, ctr_line):
        if candidate_line and candidate_line in remainder:
            remainder = remainder.replace(candidate_line, " ")
    remainder = _drop_in_text(remainder, source)
    if _real_sentences(remainder):
        return []
    if _cite_only(text, source, line or ctr_line):
        return [
            {
                "code": "annotation-prose",
                "reason": (
                    f"{label} is a citation line with no sentences. "
                    "Add a few full sentences a student can read aloud: "
                    "what the paper did, what it found, and how it helps this assignment."
                ),
            }
        ]
    return [
        {
            "code": "annotation-prose",
            "reason": (
                f"{label} needs full sentences. A fragment is not enough. "
                "Say what the paper did, what it found, and how it helps this assignment."
            ),
        }
    ]


def _surname_only(text: str, source: dict[str, Any]) -> bool:
    token = text.strip().rstrip(".!?").strip()
    if not token or _real_sentences(text):
        return False
    if bare_surname(token):
        return True
    author = _formatted_author_lead(source)
    family = family_name(author) if author else ""
    last = family.split()[-1] if family else ""
    if last and re.fullmatch(
        rf"{re.escape(last)}(?:\s*,\s*[A-Z](?:\s*\.)?)*",
        token,
        flags=re.IGNORECASE,
    ):
        return True
    return re.fullmatch(r"[A-Z][A-Za-z'’\-]+", token) is not None


def annotation_note_issue(
    label: str, source: dict[str, Any], prose: str | None
) -> dict[str, str] | None:
    """Refuse an empty annotation body or a surname stub before the file is written."""
    text = prose.strip() if isinstance(prose, str) else ""
    if not text:
        return {
            "code": "annotation-prose",
            "reason": (
                f"{label} has no sentences yet. "
                "Add a few full sentences a student can read aloud: "
                "what the paper did, what it found, and how it helps this assignment."
            ),
        }
    if _surname_only(text, source):
        return {
            "code": "annotation-prose",
            "reason": (
                f"{label} is only a surname. "
                "Add a few full sentences a student can read aloud: "
                "what the paper did, what it found, and how it helps this assignment."
            ),
        }
    return None


def prose_issues(
    label: str,
    source: dict[str, Any],
    gathered: str,
    prose: str,
    *,
    annotation: bool = False,
    essay_id: str | None = None,
    referencing_style: str | None = None,
) -> list[dict[str, Any]]:
    """Refuse any quotation or citation the gathered file does not hold."""
    issues: list[dict[str, Any]] = []
    for match in _QUOTED.finditer(prose):
        span = match.group(1) if match.group(1) is not None else match.group(2)
        if not span_in_gathered_text(span, gathered):
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} quotes text that is not an exact span of the gathered file. "
                        "Leave the quotation out."
                    ),
                }
            )
    folded = gathered.casefold()
    page_matches = list(_PAGE.finditer(prose))
    printed = printed_pages_for(source, essay_id) if page_matches else None
    for match in page_matches:
        page = re.sub(r"\s+", "", match.group(1))
        if printed is not None:
            if page_span_printed(page, printed) or (
                not printed and lookup_page_covers(source, page)
            ):
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"{label} page {page} is not printed in the opened file. Omit the page."
                    ),
                }
            )
            continue
        if page.casefold() not in folded:
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (f"{label} page {page} is not in the gathered text. Omit the page."),
                }
            )
    if annotation:
        issues.extend(_annotation_shape(label, source, prose, referencing_style=referencing_style))
    return issues


def _raw_for(source: dict[str, Any], raw: list[object] | None) -> dict[str, object] | None:
    if not raw:
        return None
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_id = _clean(item.get("id"))
        if raw_id and raw_id == source.get("id"):
            return item
        locator = item.get("locator")
        if isinstance(locator, str) and locator.strip().replace("\\", "/") == source.get("locator"):
            return item
    return None


def annotation_notes(
    kept: list[dict[str, Any]],
    raw: list[object] | None,
    texts: dict[str, str],
    *,
    essay_id: str | None = None,
    referencing_style: str | None = None,
) -> tuple[dict[str, str], list[dict[str, str]]]:
    notes: dict[str, str] = {}
    issues: list[dict[str, str]] = []
    for source in kept:
        item = _raw_for(source, raw)
        if item is None or "annotation" not in item or item.get("annotation") is None:
            continue
        note = item.get("annotation")
        label = f"{source['id']} annotation"
        if not isinstance(note, str) or not note.strip():
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": f"{label} must be the paragraph after the citation, or omitted.",
                }
            )
            continue
        prose = note.strip()
        issues.extend(
            prose_issues(
                label,
                source,
                texts.get(source["locator"], ""),
                prose,
                annotation=True,
                essay_id=essay_id,
                referencing_style=referencing_style,
            )
        )
        notes[source["id"]] = prose
    return notes, issues


def review_markdowns(
    kept: list[dict[str, Any]],
    reviews: object,
    texts: dict[str, str],
    *,
    essay_id: str | None = None,
    referencing_style: str | None = None,
) -> tuple[dict[str, str] | None, list[dict[str, str]]]:
    """One markdown per paper when reviews are sent. None keeps a gathered-quote note."""
    if reviews is None:
        return None, []
    if not isinstance(reviews, list):
        return None, [
            {
                "code": "critical-review",
                "reason": "Critical review needs one markdown per paper.",
            }
        ]
    by_id = {source["id"]: source for source in kept}
    found: dict[str, str] = {}
    issues: list[dict[str, str]] = []
    for index, item in enumerate(reviews):
        label = f"reviews[{index}]"
        if not isinstance(item, dict):
            issues.append(
                {
                    "code": "critical-review",
                    "reason": f"{label} must be one paper and its markdown.",
                }
            )
            continue
        paper_id = _clean(item.get("paper_id"))
        markdown = item.get("markdown")
        if paper_id is None:
            issues.append({"code": "critical-review", "reason": f"{label} needs a paper id."})
            continue
        if paper_id in found:
            issues.append(
                {
                    "code": "critical-review",
                    "reason": f"Critical review keeps one markdown per paper. {paper_id} has more than one.",
                }
            )
            continue
        source = by_id.get(paper_id)
        if source is None:
            issues.append(
                {
                    "code": "critical-review",
                    "reason": f"{paper_id} is not a gathered paper. Do not invent a note for it.",
                }
            )
            continue
        if not isinstance(markdown, str) or not markdown.strip():
            issues.append(
                {
                    "code": "critical-review",
                    "reason": f"{label} needs the markdown for {paper_id}.",
                }
            )
            continue
        prose = markdown.strip()
        issues.extend(
            prose_issues(
                f"{paper_id} markdown",
                source,
                texts.get(source["locator"], ""),
                prose,
                essay_id=essay_id,
                referencing_style=referencing_style,
            )
        )
        found[paper_id] = prose
    if issues:
        return None, issues
    missing = [source["id"] for source in kept if source["id"] not in found]
    if missing:
        return None, [
            {
                "code": "critical-review",
                "reason": (
                    "Critical review needs one markdown per paper. Missing "
                    + ", ".join(missing)
                    + "."
                ),
            }
        ]
    return found, []
