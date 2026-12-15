"""Harvard reference compliance verification against ReferenceDocument or .docx."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.citations.harvard._authors import (
    accepted_author_variants,
    clean_str,
    lead_surname,
    structured_author_text,
)
from essay_writer.citations.harvard._format import (
    ROMAN_PAGE_PATTERN,
    ReferenceDocument,
    ReferenceParagraph,
    article_label,
    edition_label,
    issue_label,
    needs_accessed_date,
    page_label,
    page_prefix,
    page_value_kind,
    split_chapter_container,
    volume_label,
)
from essay_writer.citations.harvard._style import HANDBOOK_NAME
from essay_writer.citations.textutil import fold_name
from essay_writer.research.sources import TOKEN_MIN, author_year_present, canonical_doi
from essay_writer.runtime_data import handbook_text as packaged_handbook_text

_ARABIC_PAGE_ITEM = r"(?:[A-Za-z]\d+\s*[-–—]\s*[A-Za-z]?\d+|\d+(?:\s*[-–—]\s*[A-Za-z]?\d+)?)"
_ROMAN_PAGE_ITEM = rf"(?:{ROMAN_PAGE_PATTERN}(?:\s*[-–—]\s*{ROMAN_PAGE_PATTERN})*(?![\w\-–—]))"
_PP = re.compile(
    rf"\b(p{{1,2}})\.(?:"
    rf"\s*+({_ARABIC_PAGE_ITEM}(?:\s*,\s*{_ARABIC_PAGE_ITEM})*)"
    rf"|\s++({_ROMAN_PAGE_ITEM}(?:\s*,\s*{_ROMAN_PAGE_ITEM})*)"
    rf"|(?!m\.)({_ROMAN_PAGE_ITEM}(?:\s*,\s*{_ROMAN_PAGE_ITEM})*))"
)
_DOI = re.compile(r"(?:\bdoi:\s*|https?://(?:dx\.)?doi\.org/)(\S+)", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_ACCESSED = re.compile(r"\(Accessed:\s*([^)]*)\)", re.IGNORECASE)
_ARTICLE_IN_PAGES = re.compile(
    r"\bpp?\.\s*([A-Za-z]\d{2,8}|\d{5,8})\b(?!\s*[-–—]\s*[A-Za-z]?\d+)",
    re.IGNORECASE,
)
_INITIAL_GAP = re.compile(r"(?<=\b[^\W\d_]\.)\s+(?=[^\W\d_]\.)")


@dataclass(frozen=True)
class ComplianceMiss:
    """One concrete Harvard referencing miss."""

    code: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class ComplianceReport:
    """Outcome of verifying references against the Harvard referencing guide."""

    ok: bool
    misses: tuple[ComplianceMiss, ...]
    handbook: str = HANDBOOK_NAME

    def miss_dicts(self) -> list[dict[str, str]]:
        return [miss.as_dict() for miss in self.misses]


def _handbook_problem(handbook_text: str | None) -> str | None:
    if handbook_text is None:
        try:
            text = packaged_handbook_text()
        except OSError:
            return f"The Harvard referencing note {HANDBOOK_NAME} could not be read."
    elif not handbook_text:
        return f"The Harvard referencing note {HANDBOOK_NAME} could not be read."
    else:
        text = handbook_text
    folded = text.casefold()
    if "italic" not in folded or "pp." not in folded or "doi" not in folded:
        return f"The Harvard referencing note {HANDBOOK_NAME} is missing a reference-list rule."
    return None


def _dois_in(text: str) -> list[str]:
    found: list[str] = []
    for item in _DOI.findall(text):
        norm = canonical_doi(item).rstrip(".,;)")
        if norm:
            found.append(norm)
    return found


def _norm_span(value: str) -> str:
    return re.sub(r"\s+", "", value).replace("–", "-").replace("—", "-")


def _pp_span(match: re.Match[str]) -> str:
    return _norm_span(match.group(2) or match.group(3) or match.group(4) or "")


def _norm_url(value: str) -> str:
    return value.strip().rstrip(".,;)")


def _norm_date(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().rstrip(".")


def _norm_name(value: str) -> str:
    return re.sub(r"\s+", " ", fold_name(value)).strip().casefold()


def _norm_author_text(value: str) -> str:
    return _INITIAL_GAP.sub("", _norm_name(value))


def _is_cited_in_body(
    source: Mapping[str, Any],
    field_keys: frozenset[str],
    marker_keys: frozenset[str],
) -> bool:
    if not field_keys and not marker_keys:
        return False
    short_id = clean_str(source.get("short_id")).casefold()
    if short_id and (short_id in marker_keys or short_id in field_keys):
        return True
    for key in ("source_id", "id"):
        ident = clean_str(source.get(key)).casefold()
        if ident and ident in field_keys:
            return True
    doi = canonical_doi(source.get("doi")).rstrip(".,;)")
    return bool(doi and (doi in field_keys or f"doi:{doi}" in field_keys))


def _match_paragraph(
    paragraphs: Sequence[ReferenceParagraph],
    source: Mapping[str, Any],
) -> ReferenceParagraph | None:
    """Match the unique reference paragraph for this source."""
    doi = canonical_doi(source.get("doi")).rstrip(".,;)")
    title = clean_str(source.get("title"))
    source_id = clean_str(source.get("id") or source.get("source_id"))
    reference = clean_str(source.get("reference"))

    def once(hits: list[ReferenceParagraph]) -> ReferenceParagraph | None:
        return hits[0] if len(hits) == 1 else None

    if source_id and len(source_id) >= TOKEN_MIN:
        hit = once([p for p in paragraphs if source_id.casefold() in p.text.casefold()])
        if hit is not None:
            return hit
    if doi:
        hits = [p for p in paragraphs if doi in _dois_in(p.text)]
        hit = once(hits)
        if hit is not None:
            return hit
        if title and len(hits) > 1:
            hit = once([p for p in hits if title.casefold() in p.text.casefold()])
            if hit is not None:
                return hit
    if reference:
        wanted = re.sub(r"\s+", " ", reference).strip()
        hit = once([p for p in paragraphs if re.sub(r"\s+", " ", p.text).strip() == wanted])
        if hit is not None:
            return hit
    if title and len(title) >= 8:
        folded = title.casefold()
        hit = once([p for p in paragraphs if folded in p.text.casefold()])
        if hit is not None:
            return hit
    family = lead_surname(clean_str(source.get("author")) or structured_author_text(source))
    year = clean_str(source.get("year"))
    if family and year:
        hit = once([p for p in paragraphs if author_year_present(p.text, family, year)])
        if hit is not None:
            return hit
    return None


def _web_locator_misses(
    text: str,
    source: Mapping[str, Any],
    label: str,
    doi: str,
    container: str,
) -> list[ComplianceMiss]:
    misses: list[ComplianceMiss] = []
    url = clean_str(source.get("url"))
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
                ComplianceMiss(
                    code="url",
                    detail=f"Reference for {label} should show {url}. It shows {shown}.",
                )
            )
        elif any(item not in matched for item in found_urls):
            printed = ", ".join(item for item in found_urls if item not in matched)
            misses.append(
                ComplianceMiss(
                    code="invented-url",
                    detail=(
                        f"Reference for {label} prints {printed}, "
                        "which is not a gathered web address."
                    ),
                )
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
                ComplianceMiss(
                    code="invented-url",
                    detail=(
                        f"Reference for {label} prints {shown}, "
                        "which is not a gathered web address."
                    ),
                )
            )
    accessed = clean_str(source.get("accessed"))
    wanted_date = _norm_date(accessed).casefold()
    found_dates = [_norm_date(item) for item in _ACCESSED.findall(text)]
    vol = volume_label(source.get("volume"))
    iss = issue_label(source.get("issue"))
    art = article_label(source.get("article_number"))
    if not art:
        raw_pg = page_label(source.get("pages"))
        if raw_pg and page_value_kind(raw_pg) == "article":
            art = raw_pg
    web = needs_accessed_date(
        source,
        container=container or None,
        volume=vol,
        issue=iss,
        article_number=art,
        doi=doi or None,
        url=url or None,
    )
    if wanted_date:
        lowered = [item.casefold() for item in found_dates]
        if wanted_date not in lowered:
            if found_dates or (web and not url_missing):
                shown = ", ".join(found_dates) if found_dates else "none"
                misses.append(
                    ComplianceMiss(
                        code="accessed",
                        detail=(
                            f"Reference for {label} should show (Accessed: {accessed}). "
                            f"It shows {shown}."
                        ),
                    )
                )
        elif any(item != wanted_date for item in lowered):
            printed_date = ", ".join(
                item for item, low in zip(found_dates, lowered, strict=False) if low != wanted_date
            )
            misses.append(
                ComplianceMiss(
                    code="invented-accessed",
                    detail=(
                        f"Reference for {label} prints (Accessed: {printed_date}), "
                        "which is not the gathered access date."
                    ),
                )
            )
    elif found_dates:
        shown = ", ".join(found_dates)
        misses.append(
            ComplianceMiss(
                code="invented-accessed",
                detail=(
                    f"Reference for {label} prints (Accessed: {shown}), "
                    "which is not a gathered access date."
                ),
            )
        )
    return misses


def _source_misses(
    paragraph: ReferenceParagraph,
    source: Mapping[str, Any],
) -> list[ComplianceMiss]:
    misses: list[ComplianceMiss] = []
    author = clean_str(source.get("author"))
    listed_author = structured_author_text(source)
    year = clean_str(source.get("year"))
    label = lead_surname(author or listed_author) or "this source"
    if year:
        label = f"{label} ({year})"
    text = paragraph.text
    accepted_authors = accepted_author_variants(source)
    folded_text = _norm_author_text(text)
    if accepted_authors and not any(
        _norm_author_text(item) in folded_text for item in accepted_authors
    ):
        misses.append(
            ComplianceMiss(
                code="author",
                detail=(
                    f"Reference for {label} should show {author or listed_author}, "
                    "not a surname alone."
                ),
            )
        )
    entry_surname = lead_surname(author or listed_author)
    if year and entry_surname and not author_year_present(text, entry_surname, year):
        misses.append(
            ComplianceMiss(
                code="year",
                detail=(
                    f"Reference for {label} should show ({year}) after the author. "
                    "Use the gathered year, not another one."
                ),
            )
        )
    italic = "".join(run.text for run in paragraph.runs if run.italic)
    container = clean_str(source.get("container"))
    if container:
        _chap_prefix, italic_container = split_chapter_container(container)
        if italic_container.casefold() not in italic.casefold():
            misses.append(
                ComplianceMiss(
                    code="journal-italic",
                    detail=f"Journal title {italic_container} is not italic for {label}.",
                )
            )
        title = clean_str(source.get("title"))
        if title:
            lowered = text.casefold()
            folded_title = title.casefold()
            title_at = lowered.find(folded_title)
            container_at = lowered.find(italic_container.casefold())
            if 0 <= title_at < container_at:
                before = lowered[:title_at].rstrip()
                after = lowered[title_at + len(folded_title) :].lstrip()
                if not (before.endswith(("'", "‘")) and after.startswith(("'", "’"))):
                    misses.append(
                        ComplianceMiss(
                            code="article-quotes",
                            detail=f"Article title for {label} needs single quotation marks.",
                        )
                    )
    page_hits = list(_PP.finditer(text))
    printed_pages = [_pp_span(match) for match in page_hits]
    raw_stored_pages = page_label(source.get("pages")) or ""
    stored_pages = raw_stored_pages
    if stored_pages and page_value_kind(stored_pages) == "article":
        stored_pages = ""
    pages = _norm_span(stored_pages)
    expected = page_prefix(pages) if pages else "p."
    if pages and container:
        if pages not in printed_pages:
            shown = ", ".join(printed_pages) if printed_pages else "none"
            misses.append(
                ComplianceMiss(
                    code="pages",
                    detail=f"Reference for {label} should show {expected} {pages}. It shows {shown}.",
                )
            )
        elif any(item != pages for item in printed_pages):
            extra = ", ".join(item for item in printed_pages if item != pages)
            misses.append(
                ComplianceMiss(
                    code="invented-pages",
                    detail=f"Reference for {label} prints pp. {extra}, which is not a gathered page.",
                )
            )
        shown_labels = [match.group(1) + "." for match in page_hits if _pp_span(match) == pages]
        if expected not in shown_labels:
            shown = ", ".join(shown_labels) if shown_labels else "none"
            misses.append(
                ComplianceMiss(
                    code="pages-label",
                    detail=f"Reference for {label} should show {expected} {pages}. It shows {shown}.",
                )
            )
    elif printed_pages and container:
        shown = ", ".join(printed_pages)
        misses.append(
            ComplianceMiss(
                code="invented-pages",
                detail=f"Reference for {label} prints pp. {shown}, which is not a gathered page.",
            )
        )
    vol = volume_label(source.get("volume")) or ""
    iss = issue_label(source.get("issue")) or ""
    if (vol or iss) and container:
        slot = f"{vol}({iss})" if vol and iss else (vol or f"({iss})")
        if slot and slot.casefold() not in text.casefold():
            misses.append(
                ComplianceMiss(
                    code="volume-issue",
                    detail=f"Reference for {label} should show {slot}.",
                )
            )
    edition = edition_label(source.get("edition")) or clean_str(source.get("edition"))
    ordinal = re.search(r"\b(\d+)(st|nd|rd|th)\b", edition, re.IGNORECASE)
    if ordinal:
        wanted = f"{ordinal.group(1)}{ordinal.group(2).lower()} edn"
        if not re.search(rf"\b{wanted}\.?", text, re.IGNORECASE):
            misses.append(
                ComplianceMiss(
                    code="edition",
                    detail=f"Reference for {label} should show {wanted}.",
                )
            )
    article = article_label(source.get("article_number")) or ""
    if not article and raw_stored_pages and page_value_kind(raw_stored_pages) == "article":
        article = raw_stored_pages
    if article and container and not re.search(rf"\b{re.escape(article)}\b", text):
        misses.append(
            ComplianceMiss(
                code="article-number",
                detail=f"Reference for {label} is missing article number {article}.",
            )
        )
    in_pages = _ARTICLE_IN_PAGES.search(text)
    if in_pages:
        misses.append(
            ComplianceMiss(
                code="article-pages",
                detail=(
                    f"Reference for {label} prints {in_pages.group(0)}, "
                    "which is an article number, not a page."
                ),
            )
        )
    if not container:
        title = clean_str(source.get("title"))
        if (
            title
            and title.casefold() in text.casefold()
            and title.casefold() not in italic.casefold()
        ):
            misses.append(
                ComplianceMiss(
                    code="title-italic",
                    detail=f"Title {title} is not italic for {label}.",
                )
            )
        place = clean_str(source.get("place"))
        if place and place.casefold() not in text.casefold():
            misses.append(
                ComplianceMiss(
                    code="place",
                    detail=f"Reference for {label} should show {place}.",
                )
            )
        publisher = clean_str(source.get("publisher"))
        if publisher and publisher.casefold() not in text.casefold():
            misses.append(
                ComplianceMiss(
                    code="publisher",
                    detail=f"Reference for {label} should show {publisher}.",
                )
            )
    found_dois = _dois_in(text)
    doi = canonical_doi(source.get("doi")).rstrip(".,;)")
    if doi:
        if doi not in found_dois:
            shown = ", ".join(found_dois) if found_dois else "none"
            misses.append(
                ComplianceMiss(
                    code="doi",
                    detail=f"Reference for {label} should show doi:{doi}. It shows doi:{shown}.",
                )
            )
        elif any(item != doi for item in found_dois):
            extra = ", ".join(item for item in found_dois if item != doi)
            misses.append(
                ComplianceMiss(
                    code="invented-doi",
                    detail=f"Reference for {label} prints doi:{extra}, which is not a gathered DOI.",
                )
            )
    elif found_dois:
        shown = ", ".join(found_dois)
        misses.append(
            ComplianceMiss(
                code="invented-doi",
                detail=f"Reference for {label} prints doi:{shown}, which is not a gathered DOI.",
            )
        )
    misses.extend(_web_locator_misses(text, source, label, doi, container))
    return misses


def verify_references(
    sources: Sequence[Mapping[str, Any]],
    target: Path | ReferenceDocument,
    *,
    accounted_only: bool = False,
    handbook_text: str | None = None,
) -> ComplianceReport:
    """Verify sources against a .docx Path or an in-memory ReferenceDocument."""
    misses: list[ComplianceMiss] = []
    handbook = _handbook_problem(handbook_text)
    if handbook:
        misses.append(ComplianceMiss(code="handbook", detail=handbook))

    doc: ReferenceDocument | None
    if isinstance(target, Path):
        from essay_writer.citations.harvard._docx import read_reference_document

        doc = read_reference_document(target)
        if doc is None:
            misses.append(
                ComplianceMiss(
                    code="word",
                    detail="The Word file could not be opened for the Harvard reference check.",
                )
            )
            return ComplianceReport(ok=False, misses=tuple(misses), handbook=HANDBOOK_NAME)
    else:
        doc = target

    active_sources = [source for source in sources if isinstance(source, Mapping)]
    references = doc.reference_paragraphs
    if accounted_only and references:
        active_sources = [
            source
            for source in active_sources
            if _match_paragraph(references, source) is not None
            or _is_cited_in_body(source, doc.field_keys, doc.marker_keys)
        ]

    if active_sources and not references:
        misses.append(
            ComplianceMiss(
                code="references-section",
                detail="The Word file has no References section for the listed sources.",
            )
        )
    elif references:
        matched_ids: set[int] = set()
        missing_count = 0
        for source in active_sources:
            paragraph = _match_paragraph(references, source)
            if paragraph is None:
                missing_count += 1
                author = clean_str(source.get("author")) or structured_author_text(source)
                year = clean_str(source.get("year"))
                family = lead_surname(author)
                label = (
                    family
                    or clean_str(source.get("title"))
                    or clean_str(source.get("id"))
                    or "this source"
                )
                if year and family:
                    label = f"{family} ({year})"
                misses.append(
                    ComplianceMiss(
                        code="source-line",
                        detail=f"Reference for {label} has no matching reference line.",
                    )
                )
                continue
            matched_ids.add(id(paragraph))
            misses.extend(_source_misses(paragraph, source))
        if not accounted_only and active_sources:
            unmatched_refs = [para for para in references if id(para) not in matched_ids]
            if len(unmatched_refs) > missing_count:
                for extra_para in unmatched_refs:
                    snippet = re.sub(r"\s+", " ", extra_para.text).strip()[:120]
                    misses.append(
                        ComplianceMiss(
                            code="extra-reference",
                            detail=f"Reference line does not match any saved source: {snippet}",
                        )
                    )
    return ComplianceReport(ok=not misses, misses=tuple(misses), handbook=HANDBOOK_NAME)
