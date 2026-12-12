"""Harvard reference check for the final Word file.

The writer runs this before a stage 10 Word file is treated as done.
The independent reviewer runs the same check and clears only when it is
green. A pass cannot be marked without the check. The writer cannot clear
a reviewer finding.

The check reads Word runs and structured source fields. A markdown string
is not evidence.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from essay_writer.research.sources import TOKEN_MIN, author_year_present, canonical_doi, surname
from essay_writer.workspace.confirm import PERSON_BLOCK, refuse, writer_clears_left
from essay_writer.workspace.state import load_state

HANDBOOK_NAME = "docs/referencing-harvard.md"

_PP = re.compile(
    r"\b(p{1,2})\.\s*"
    r"([0-9]+(?:\s*[-–—]\s*[0-9]+)?(?:\s*,\s*[0-9]+(?:\s*[-–—]\s*[0-9]+)?)*)"
)
_DOI = re.compile(r"\bdoi:\s*(\S+)", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_ACCESSED = re.compile(r"\(Accessed:\s*([^)]*)\)", re.IGNORECASE)
_ARTICLE_IN_PAGES = re.compile(r"\bpp?\.\s*([A-Za-z]\d{2,8}|\d{5,8})\b", re.IGNORECASE)
_AUTHOR_SPLIT = re.compile(r"\s+(?:and|&)\s+", re.IGNORECASE)
_ET_AL_TAIL = re.compile(r"(?:,\s*|\s+)et\s+al\.?\s*$", re.IGNORECASE)
_INITIAL_GAP = re.compile(r"(?<=\b[^\W\d_]\.)\s+(?=[^\W\d_]\.)")
_INSTR_TOKEN = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"|(\S+)')


def _parse_citation_ids(instr: str) -> list[str]:
    """Source ids referenced by one Word CITATION field instruction."""
    tokens: list[tuple[bool, str]] = []
    for match in _INSTR_TOKEN.finditer(instr):
        if match.group(1) is not None:
            tokens.append((True, re.sub(r"\\(.)", r"\1", match.group(1))))
        else:
            tokens.append((False, match.group(2)))
    if len(tokens) < 2 or tokens[0][0] or tokens[0][1].casefold() != "citation":
        return []
    if not tokens[1][0] and tokens[1][1].startswith("\\"):
        return []
    ids: list[str] = [tokens[1][1].strip()]
    idx = 2
    while idx < len(tokens):
        is_quoted, tok = tokens[idx]
        if is_quoted or not tok.startswith("\\"):
            idx += 1
            continue
        flag = tok.casefold()
        has_arg = idx + 1 < len(tokens) and (
            tokens[idx + 1][0] or not tokens[idx + 1][1].startswith("\\")
        )
        if flag == "\\m" and has_arg:
            ids.append(tokens[idx + 1][1].strip())
            idx += 2
        elif flag in {"\\p", "\\l", "\\f", "\\s"} and has_arg:
            idx += 2
        else:
            idx += 1
    return [sid for sid in ids if sid]


def _iter_citation_nodes(element: Any, tags: dict[str, str]) -> list[Any]:
    nodes: list[Any] = []
    for child in element:
        tag = child.tag
        if tag in {tags["r"], tags["fldSimple"]}:
            nodes.append(child)
        elif tag in {tags["hyperlink"], tags["ins"], tags["sdt"], tags["sdtContent"]}:
            nodes.extend(_iter_citation_nodes(child, tags))
    return nodes


def _body_citation_keys(body: list[Any]) -> tuple[set[str], set[str]]:
    """Structured citation keys in the essay body (Word CITATION fields and source markers)."""
    from docx.oxml.ns import qn

    from essay_writer.citations.writer_markers import marker_ids

    tags = {
        "r": qn("w:r"),
        "fldSimple": qn("w:fldSimple"),
        "fldChar": qn("w:fldChar"),
        "fldCharType": qn("w:fldCharType"),
        "instr": qn("w:instr"),
        "instrText": qn("w:instrText"),
        "hyperlink": qn("w:hyperlink"),
        "ins": qn("w:ins"),
        "sdt": qn("w:sdt"),
        "sdtContent": qn("w:sdtContent"),
    }
    field_keys: set[str] = set()
    marker_keys: set[str] = set()

    def record_field_id(raw: str) -> None:
        cleaned = raw.strip()
        if not cleaned:
            return
        field_keys.add(cleaned.casefold())
        doi = canonical_doi(cleaned).rstrip(".,;)")
        if doi:
            field_keys.add(doi)
            field_keys.add(f"doi:{doi}")

    for paragraph in body:
        for short_id in marker_ids(paragraph.text or ""):
            marker_keys.add(short_id.casefold())
        depth = 0
        in_result = False
        instr_parts: list[str] = []
        for node in _iter_citation_nodes(paragraph._p, tags):
            if node.tag == tags["fldSimple"]:
                if depth == 0:
                    for sid in _parse_citation_ids(node.get(tags["instr"]) or ""):
                        record_field_id(sid)
                continue
            for child in node:
                if child.tag == tags["fldChar"]:
                    kind = child.get(tags["fldCharType"])
                    if kind == "begin":
                        if depth == 0:
                            instr_parts.clear()
                            in_result = False
                        depth += 1
                    elif kind == "separate" and depth == 1:
                        in_result = True
                    elif kind == "end" and depth > 0:
                        depth -= 1
                        if depth == 0:
                            for sid in _parse_citation_ids("".join(instr_parts)):
                                record_field_id(sid)
                            instr_parts.clear()
                            in_result = False
                elif child.tag == tags["instrText"]:
                    if depth == 1 and not in_result and child.text:
                        instr_parts.append(child.text)
    return field_keys, marker_keys


def _is_cited_in_body(
    source: dict[str, object],
    prepared: dict[str, object],
    field_keys: set[str],
    marker_keys: set[str],
) -> bool:
    if not field_keys and not marker_keys:
        return False
    for record in (source, prepared):
        short_id = _text(record.get("short_id")).casefold()
        if short_id and (short_id in marker_keys or short_id in field_keys):
            return True
        for key in ("source_id", "id"):
            ident = _text(record.get(key)).casefold()
            if ident and ident in field_keys:
                return True
        doi = canonical_doi(record.get("doi")).rstrip(".,;)")
        if doi and (doi in field_keys or f"doi:{doi}" in field_keys):
            return True
    return False


def claim_reference_pass(seat: str = "writer") -> dict[str, object]:
    """Refuse. A pass exists only after the check runs. The writer cannot mark one."""
    if seat != "reviewer":
        return refuse(
            "harvard-references",
            "The Harvard reference check has not run. A pass cannot be marked. " + PERSON_BLOCK,
            checked=False,
            writer_clears_left=writer_clears_left(),
        )
    return refuse(
        "harvard-references",
        "The independent reviewer cannot clear without running the Harvard reference check.",
        checked=False,
        seat="reviewer",
        next="Run the Harvard reference check, then clear the review.",
    )


def sources_the_file_accounts_for(
    path: Path,
    sources: list[Any],
    essay_id: str | None = None,
) -> list[Any]:
    """Sources this Word file cites or already lines up on its reference list.

    A gathered paper the essay does not cite, and whose line is not in the
    References section, is not a mismatch for this file. A source this
    function returns is still recorded when the check cannot line it up.
    """
    dict_sources = [source for source in sources if isinstance(source, dict)]
    document = _open(path)
    if document is None:
        return dict_sources
    body, references = _split(document)
    if not references:
        return dict_sources
    field_keys, marker_keys = _body_citation_keys(body)
    accounted: list[Any] = []
    for source in dict_sources:
        prepared = _normalized(source, essay_id)
        if _match_paragraph(references, prepared) is not None or _is_cited_in_body(
            source, prepared, field_keys, marker_keys
        ):
            accounted.append(source)
    return accounted


def writer_reference_block(
    essay_id: str,
    path: Path,
    sources: list[Any],
) -> dict[str, object] | None:
    """Run the check. There is no argument that marks a pass."""
    misses = compliance_misses(path, sources, essay_id=essay_id)
    if not misses:
        return None

    return refuse(
        "harvard-references",
        _reason(misses),
        misses=misses,
        checked=True,
        handbook=HANDBOOK_NAME,
        seat="writer",
    )


def clear_reference_findings(
    essay_id: str,
    path: Path,
    *,
    seat: str,
) -> dict[str, object]:
    """Re-run the check. The reviewer clears only when it is green.

    The writer cannot clear a reviewer finding.
    """
    if seat != "reviewer":
        return refuse(
            "seat",
            PERSON_BLOCK,
            cleared=False,
            checked=False,
            writer_clears_left=writer_clears_left(),
        )
    sources = sources_the_file_accounts_for(path, reference_sources(essay_id), essay_id)
    misses = compliance_misses(path, sources, essay_id=essay_id)
    if misses:
        return refuse(
            "harvard-references",
            _reason(misses),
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


def reference_sources(essay_id: str) -> list[dict[str, object]]:
    """Gathered sources for this sequence. A caller list is not a pass.

    When the saved sources has been written, the reviewer reads that list.
    """
    from essay_writer.research.saved_sources import reviewer_sources

    listed = reviewer_sources(essay_id)
    if listed is not None:
        return [row for row in listed if isinstance(row, dict)]
    from essay_writer.word.word_log import pack_sources

    state = load_state(essay_id)
    pack = state.get("saved_pack")
    if not isinstance(pack, dict):
        pack = {}
    rows = pack_sources(essay_id, pack)
    return [row for row in rows if isinstance(row, dict)]


def compliance_misses(
    path: Path,
    sources: list[Any],
    *,
    essay_id: str | None = None,
) -> list[dict[str, str]]:
    """Concrete misses against the Harvard referencing note and the Word runs."""
    misses: list[dict[str, str]] = []
    handbook = _handbook_problem()
    if handbook:
        misses.append({"code": "handbook", "detail": handbook})
    document = _open(path)
    if document is None:
        misses.append(
            {
                "code": "word",
                "detail": "The Word file could not be opened for the Harvard reference check.",
            }
        )
        return misses
    _body, references = _split(document)
    prepared = [_normalized(source, essay_id) for source in sources if isinstance(source, dict)]
    if prepared and not references:
        misses.append(
            {
                "code": "references-section",
                "detail": "The Word file has no References section for the listed sources.",
            }
        )
    elif references:
        for source in prepared:
            paragraph = _match_paragraph(references, source)
            if paragraph is None:
                author = _text(source.get("author")) or _structured_author_text(source)
                year = _text(source.get("year"))
                family = _lead_surname(author)
                label = (
                    family or _text(source.get("title")) or _text(source.get("id")) or "this source"
                )
                if year and family:
                    label = f"{family} ({year})"
                misses.append(
                    {
                        "code": "source-line",
                        "detail": f"Reference for {label} has no matching reference line.",
                    }
                )
                continue
            misses.extend(_source_misses(paragraph, source))
    return misses


def _reason(misses: list[dict[str, str]]) -> str:
    details = [item["detail"] for item in misses if item.get("detail")]
    shown = " ".join(details[:8])
    if not shown:
        return "Harvard reference check failed."
    return f"Harvard reference check failed. {shown}"


def _handbook_problem() -> str | None:
    from essay_writer.citations.referencing_guide import handbook_body

    loaded = handbook_body()
    if loaded is None:
        return f"The Harvard referencing note {HANDBOOK_NAME} could not be read."
    text = loaded[0].casefold()
    if "italic" not in text or "pp." not in text or "doi" not in text:
        return f"The Harvard referencing note {HANDBOOK_NAME} is missing a reference-list rule."
    return None


def _open(path: Path):
    from essay_writer.word.docx_primitives import DOCX_OPEN_ERRORS, open_docx_safe

    if not Path(path).is_file():
        return None
    try:
        return open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return None


_REF_HEADINGS = frozenset({"references", "reference list", "list of references", "bibliography"})


def _split(document) -> tuple[list[Any], list[Any]]:
    from essay_writer.word.docx_primitives import docx_style_names, paragraph_style_name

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


def _normalized(source: dict[str, object], essay_id: str | None) -> dict[str, object]:
    from essay_writer.citations.cite_open import apply_opened_citation

    opened = apply_opened_citation(source, essay_id)
    if not isinstance(opened, dict):
        return dict(source)
    merged = dict(opened)
    if not merged.get("year") and source.get("year"):
        merged["year"] = source["year"]
    return merged


def _text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return ""


def _dois_in(text: str) -> list[str]:
    found: list[str] = []
    for item in _DOI.findall(text):
        norm = canonical_doi(item).rstrip(".,;)")
        if norm:
            found.append(norm)
    return found


def _match_paragraph(paragraphs: list[Any], source: dict[str, object]):
    """The reference line for this source id.

    The line is chosen by the source id's own DOI, stored reference, or
    title. A shared surname and year does not choose a line. Two works
    that share a short form stay on their own lines.
    """
    doi = canonical_doi(source.get("doi")).rstrip(".,;)")
    title = _text(source.get("title"))
    source_id = _text(source.get("id") or source.get("source_id"))
    reference = _text(source.get("reference"))

    def once(hits: list[Any]) -> Any:
        if len(hits) == 1:
            return hits[0]
        return None

    if source_id and len(source_id) >= TOKEN_MIN:
        hit = once(
            [
                paragraph
                for paragraph in paragraphs
                if source_id.casefold() in (paragraph.text or "").casefold()
            ]
        )
        if hit is not None:
            return hit
    if doi:
        hits = [paragraph for paragraph in paragraphs if doi in _dois_in(paragraph.text or "")]
        hit = once(hits)
        if hit is not None:
            return hit
        if title and len(hits) > 1:
            hit = once(
                [
                    paragraph
                    for paragraph in hits
                    if title.casefold() in (paragraph.text or "").casefold()
                ]
            )
            if hit is not None:
                return hit
    if reference:
        wanted = re.sub(r"\s+", " ", reference).strip()
        hit = once(
            [
                paragraph
                for paragraph in paragraphs
                if re.sub(r"\s+", " ", paragraph.text or "").strip() == wanted
            ]
        )
        if hit is not None:
            return hit
    if title and len(title) >= 8:
        folded = title.casefold()
        hit = once(
            [paragraph for paragraph in paragraphs if folded in (paragraph.text or "").casefold()]
        )
        if hit is not None:
            return hit
    family = _lead_surname(_text(source.get("author")) or _structured_author_text(source))
    year = _text(source.get("year"))
    if family and year:
        # One line with this family name and year is that source. Two lines
        # that share the short form stay unmatched and are recorded.
        hit = once(
            [
                paragraph
                for paragraph in paragraphs
                if author_year_present(paragraph.text or "", family, year)
            ]
        )
        if hit is not None:
            return hit
    return None


def _cite_covered(token: str, paragraphs: list[Any], essay_id: str | None = None) -> bool:
    from essay_writer.word.word_references import token_is_covered

    # A stored short form whose Harvard line is already on the list is covered.
    # Otherwise the year is the first bracket after the family name on the line.
    lines = [paragraph.text or "" for paragraph in paragraphs]
    return token_is_covered(token, lines, essay_id)


def _norm_span(value: str) -> str:
    return re.sub(r"\s+", "", value).replace("–", "-").replace("—", "-")


def _norm_doi(value: str) -> str:
    return value.strip().rstrip(".,;)").casefold()


def _norm_url(value: str) -> str:
    return value.strip().rstrip(".,;)")


def _norm_date(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().rstrip(".")


def _norm_name(value: str) -> str:
    from essay_writer.citations.textutil import fold_name

    return re.sub(r"\s+", " ", fold_name(value)).strip().casefold()


def _norm_author_text(value: str) -> str:
    return _INITIAL_GAP.sub("", _norm_name(value))


def _lead_surname(author: str) -> str:
    """Lead author's surname. Keeps single-author and 'Surname, Initials' behavior."""
    if not author:
        return ""
    cleaned = _ET_AL_TAIL.sub("", author.strip()).strip()
    if not cleaned:
        return ""
    if "," in cleaned:
        return surname(cleaned)
    first = _AUTHOR_SPLIT.split(cleaned, maxsplit=1)[0].strip()
    return surname(first)


def _flat_harvard_author_text(author: str) -> str:
    """Harvard 'Surname, Initials' form derived from a given-name-first author string."""
    if not author:
        return ""
    from essay_writer.citations.textutil import fold_name
    from essay_writer.research.sources import is_organisation_name, split_natural_person

    cleaned = fold_name(author).strip()
    if is_organisation_name(cleaned):
        return cleaned
    has_et_al = _ET_AL_TAIL.search(cleaned) is not None
    head = _ET_AL_TAIL.sub("", cleaned).strip() if has_et_al else cleaned
    if not head:
        return ""
    if "," in head:
        return f"{head} et al." if has_et_al else ""
    if is_organisation_name(head):
        return f"{head} et al." if has_et_al else head
    chunks = [chunk.strip() for chunk in _AUTHOR_SPLIT.split(head) if chunk.strip()]
    if not chunks:
        return ""
    parts: list[str] = []
    for chunk in chunks:
        split = split_natural_person(chunk)
        if split is not None:
            family, given = split
            initials = _given_initials(given)
            if not initials:
                return ""
            parts.append(f"{family}, {initials}")
            continue
        words = chunk.split()
        if len(words) < 2:
            return ""
        family = words[-1]
        initials = _given_initials(" ".join(words[:-1]))
        if not initials:
            return ""
        parts.append(f"{family}, {initials}")
    joined = _join_authors(parts)
    return f"{joined} et al." if has_et_al and joined else joined


_HYPHEN_CHARS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-"})


def _given_initials(given: str) -> str:
    """Initials for a given-name string, preserving hyphenated initials."""
    parts: list[str] = []
    for token in given.translate(_HYPHEN_CHARS).split():
        if "-" in token:
            subparts: list[str] = []
            for sub in token.split("-"):
                letters = [
                    f"{ch.upper()}."
                    for piece in sub.split(".")
                    if (ch := next((c for c in piece if c.isalpha()), ""))
                ]
                if letters:
                    subparts.append("".join(letters))
            if subparts:
                parts.append("-".join(subparts))
            continue
        for piece in token.split("."):
            ch = next((c for c in piece if c.isalpha()), "")
            if ch:
                parts.append(f"{ch.upper()}.")
    return "".join(parts)


def _join_authors(parts: list[str]) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + f" and {parts[-1]}"


def _structured_author_text(source: dict[str, object]) -> str:
    """Joined author string matching how structured ``authors`` lists are formatted."""
    records = source.get("authors")
    if not isinstance(records, (list, tuple)) or not records:
        return ""
    parts: list[str] = []
    has_et_al = False
    for record in records:
        if isinstance(record, str):
            raw = record.strip()
            if _ET_AL_TAIL.search(raw) is not None:
                has_et_al = True
                raw = _ET_AL_TAIL.sub("", raw).strip()
            piece = raw
        elif isinstance(record, dict):
            if record.get("et_al") is True:
                has_et_al = True
            organisation = _text(record.get("organisation"))
            if organisation:
                piece = organisation
            else:
                family = _text(record.get("family"))
                given = _text(record.get("given"))
                if given and family:
                    initials = _given_initials(given)
                    piece = f"{family}, {initials}" if initials else family
                else:
                    piece = family
        else:
            continue
        if piece:
            parts.append(piece)
    joined = _join_authors(parts)
    return f"{joined} et al." if has_et_al and joined else joined


def _source_misses(paragraph, source: dict[str, object]) -> list[dict[str, str]]:
    misses: list[dict[str, str]] = []
    author = _text(source.get("author"))
    listed_author = _structured_author_text(source)
    year = _text(source.get("year"))
    label = _lead_surname(author or listed_author) or "this source"
    if year:
        label = f"{label} ({year})"
    text = paragraph.text or ""
    harvard_author = "" if source.get("organisation") else _flat_harvard_author_text(author)
    accepted_authors = tuple(
        dict.fromkeys(item for item in (author, listed_author, harvard_author) if item)
    )
    folded_text = _norm_author_text(text)
    if accepted_authors and not any(
        _norm_author_text(item) in folded_text for item in accepted_authors
    ):
        misses.append(
            {
                "code": "author",
                "detail": (
                    f"Reference for {label} should show {author or listed_author}, "
                    "not a surname alone."
                ),
            }
        )
    entry_surname = _lead_surname(author or listed_author)
    if year and entry_surname and not author_year_present(text, entry_surname, year):
        misses.append(
            {
                "code": "year",
                "detail": (
                    f"Reference for {label} should show ({year}) after the author. "
                    "Use the gathered year, not another one."
                ),
            }
        )
    container = _text(source.get("container"))
    if container:
        italic = "".join(run.text or "" for run in paragraph.runs if run.italic)
        if container.casefold() not in italic.casefold():
            misses.append(
                {
                    "code": "journal-italic",
                    "detail": f"Journal title {container} is not italic for {label}.",
                }
            )
        # The article title is in single quotation marks and is not italic.
        # A saved line may carry its own title, so only a title printed
        # before the journal is read for its quote shape.
        title = _text(source.get("title"))
        if title:
            lowered = text.casefold()
            title_at = lowered.find(title.casefold())
            container_at = lowered.find(container.casefold())
            if 0 <= title_at < container_at:
                before = text[:title_at].rstrip()
                after = text[title_at + len(title) :].lstrip()
                if not (before.endswith(("'", "‘")) and after.startswith(("'", "’"))):
                    misses.append(
                        {
                            "code": "article-quotes",
                            "detail": (f"Article title for {label} needs single quotation marks."),
                        }
                    )
    page_hits = list(_PP.finditer(text))
    printed_pages = [_norm_span(match.group(2)) for match in page_hits]
    stored_pages = re.sub(r"^pp?\.\s*", "", _text(source.get("pages")), flags=re.IGNORECASE)
    pages = _norm_span(stored_pages)
    expected = "pp." if re.search(r"[-–—,]", pages) else "p."
    if pages and container:
        # The printer writes a page range only on the journal branch. A book
        # or web line keeps the page field blank rather than inventing one.
        if pages not in printed_pages:
            shown = ", ".join(printed_pages) if printed_pages else "none"
            misses.append(
                {
                    "code": "pages",
                    "detail": (
                        f"Reference for {label} should show {expected} {pages}. It shows {shown}."
                    ),
                }
            )
        elif any(item != pages for item in printed_pages):
            extra = ", ".join(item for item in printed_pages if item != pages)
            misses.append(
                {
                    "code": "invented-pages",
                    "detail": f"Reference for {label} prints pp. {extra}, which is not a gathered page.",
                }
            )
        shown_labels = [
            match.group(1) + "." for match in page_hits if _norm_span(match.group(2)) == pages
        ]
        if expected not in shown_labels:
            shown = ", ".join(shown_labels) if shown_labels else "none"
            misses.append(
                {
                    "code": "pages-label",
                    "detail": (
                        f"Reference for {label} should show {expected} {pages}. It shows {shown}."
                    ),
                }
            )
    elif printed_pages and container:
        shown = ", ".join(printed_pages)
        misses.append(
            {
                "code": "invented-pages",
                "detail": f"Reference for {label} prints pp. {shown}, which is not a gathered page.",
            }
        )
    volume = _text(source.get("volume"))
    issue = _text(source.get("issue"))
    if (volume or issue) and container:
        # The printer writes the volume(issue) slot only on the journal branch.
        vol = re.sub(r"^vol(?:ume)?\.?\s*", "", volume, flags=re.IGNORECASE).strip()
        iss = re.sub(r"^(?:no\.?|issue)\s*", "", issue, flags=re.IGNORECASE).strip()
        if iss.startswith("(") and iss.endswith(")"):
            iss = iss[1:-1].strip()
        slot = f"{vol}({iss})" if vol and iss else (vol or f"({iss})")
        if slot and slot.casefold() not in text.casefold():
            misses.append(
                {
                    "code": "volume-issue",
                    "detail": f"Reference for {label} should show {slot}.",
                }
            )
    edition = _text(source.get("edition"))
    ordinal = re.search(r"\b(\d+)(st|nd|rd|th)\b", edition, re.IGNORECASE)
    if ordinal:
        wanted = f"{ordinal.group(1)}{ordinal.group(2).lower()} edn"
        if not re.search(rf"\b{wanted}\.?", text, re.IGNORECASE):
            misses.append(
                {
                    "code": "edition",
                    "detail": f"Reference for {label} should show {wanted}.",
                }
            )
    article = _text(source.get("article_number"))
    if article and container and not re.search(rf"\b{re.escape(article)}\b", text):
        misses.append(
            {
                "code": "article-number",
                "detail": f"Reference for {label} is missing article number {article}.",
            }
        )
    in_pages = _ARTICLE_IN_PAGES.search(text)
    if in_pages:
        misses.append(
            {
                "code": "article-pages",
                "detail": (
                    f"Reference for {label} prints {in_pages.group(0)}, "
                    "which is an article number, not a page."
                ),
            }
        )
    if not container:
        # A journal branch prints the volume slot, not a place or publisher.
        # A book, report, or web title is italic. A saved line may carry its
        # own title, so only the gathered title's italics are read here.
        title = _text(source.get("title"))
        if title and title.casefold() in text.casefold():
            italic = "".join(run.text or "" for run in paragraph.runs if run.italic)
            if title.casefold() not in italic.casefold():
                misses.append(
                    {
                        "code": "title-italic",
                        "detail": f"Title {title} is not italic for {label}.",
                    }
                )
        place = _text(source.get("place"))
        if place and place.casefold() not in text.casefold():
            misses.append(
                {
                    "code": "place",
                    "detail": f"Reference for {label} should show {place}.",
                }
            )
        publisher = _text(source.get("publisher"))
        if publisher and publisher.casefold() not in text.casefold():
            misses.append(
                {
                    "code": "publisher",
                    "detail": f"Reference for {label} should show {publisher}.",
                }
            )
    found_dois = [_norm_doi(item) for item in _DOI.findall(text)]
    doi = canonical_doi(source.get("doi")).rstrip(".,;)")
    if doi:
        if doi not in found_dois:
            shown = ", ".join(found_dois) if found_dois else "none"
            misses.append(
                {
                    "code": "doi",
                    "detail": f"Reference for {label} should show doi:{doi}. It shows doi:{shown}.",
                }
            )
        elif any(item != doi for item in found_dois):
            extra = ", ".join(item for item in found_dois if item != doi)
            misses.append(
                {
                    "code": "invented-doi",
                    "detail": f"Reference for {label} prints doi:{extra}, which is not a gathered DOI.",
                }
            )
    elif found_dois:
        # A DOI is never invented, whether the entry is a journal line or a
        # book or web line. Only the journal branch used to read this.
        shown = ", ".join(found_dois)
        misses.append(
            {
                "code": "invented-doi",
                "detail": f"Reference for {label} prints doi:{shown}, which is not a gathered DOI.",
            }
        )
    misses.extend(_web_locator_misses(text, source, label, doi, container))
    return misses


def _web_locator_misses(
    text: str,
    source: dict[str, object],
    label: str,
    doi: str,
    container: str,
) -> list[dict[str, str]]:
    """A printed web address and access date must be the gathered ones."""
    misses: list[dict[str, str]] = []
    url = _text(source.get("url"))
    wanted_url = _norm_url(url)
    found_urls = [_norm_url(item) for item in _URL.findall(text)]
    url_missing = False
    if wanted_url:
        matched = [
            item
            for item in found_urls
            if item == wanted_url or (doi and (item == _norm_url(doi) or doi in item.casefold()))
        ]
        if not matched and not doi:
            url_missing = True
            shown = ", ".join(found_urls) if found_urls else "none"
            misses.append(
                {
                    "code": "url",
                    "detail": f"Reference for {label} should show {url}. It shows {shown}.",
                }
            )
        elif any(item not in matched for item in found_urls):
            printed = ", ".join(item for item in found_urls if item not in matched)
            misses.append(
                {
                    "code": "invented-url",
                    "detail": (
                        f"Reference for {label} prints {printed}, "
                        "which is not a gathered web address."
                    ),
                }
            )
    else:
        extra = [
            item
            for item in found_urls
            if not (doi and (item == _norm_url(doi) or doi in item.casefold()))
        ]
        if extra:
            shown = ", ".join(extra)
            misses.append(
                {
                    "code": "invented-url",
                    "detail": (
                        f"Reference for {label} prints {shown}, "
                        "which is not a gathered web address."
                    ),
                }
            )
    accessed = _text(source.get("accessed"))
    wanted_date = _norm_date(accessed).casefold()
    found_dates = [_norm_date(item) for item in _ACCESSED.findall(text)]
    # A place or publisher on a web entry does not cancel the access date.
    # Only a journal container keeps the line off the web branch.
    web = bool(url) and not container
    if wanted_date:
        lowered = [item.casefold() for item in found_dates]
        if wanted_date not in lowered:
            if found_dates or (web and not url_missing):
                shown = ", ".join(found_dates) if found_dates else "none"
                misses.append(
                    {
                        "code": "accessed",
                        "detail": (
                            f"Reference for {label} should show (Accessed: {accessed}). "
                            f"It shows {shown}."
                        ),
                    }
                )
        elif any(item != wanted_date for item in lowered):
            printed_date = ", ".join(
                item for item, low in zip(found_dates, lowered, strict=False) if low != wanted_date
            )
            misses.append(
                {
                    "code": "invented-accessed",
                    "detail": (
                        f"Reference for {label} prints (Accessed: {printed_date}), "
                        "which is not the gathered access date."
                    ),
                }
            )
    elif found_dates:
        shown = ", ".join(found_dates)
        misses.append(
            {
                "code": "invented-accessed",
                "detail": (
                    f"Reference for {label} prints (Accessed: {shown}), "
                    "which is not a gathered access date."
                ),
            }
        )
    return misses
