"""Pure Cite Them Right Harvard Referencing core package.

Provides ``HarvardCatalog`` for indexed in-text citations, A-Z sorted &
disambiguated reference entries (with styled runs in one pass), saved-line
styling, withheld/rejected filtering, marker coverage checks, and compliance
verification (against in-memory ``ReferenceDocument`` or lazily-opened ``.docx``).

Zero ``python-docx``, ``cite_open``, ``saved_sources``, ``citation_limits``,
``workspace``, or ``word`` imports at package load time.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Never, Protocol

from essay_writer.citations.harvard._authors import (
    author_identity_key,
    cite_name,
    clean_str,
    clean_text,
    line_covers_cite,
    line_names_surname,
    normalize_author,
    reference_sort_key,
    sort_name,
)
from essay_writer.citations.harvard._format import (
    ReferenceDocument,
    ReferenceEntry,
    ReferenceParagraph,
    StyledLine,
    TextRun,
    format_reference,
    format_reference_styled,
    page_value_kind,
)
from essay_writer.citations.harvard._runs import style_reference_line
from essay_writer.citations.harvard._style import HANDBOOK_NAME, load_style
from essay_writer.citations.harvard._verify import (
    ComplianceMiss,
    ComplianceReport,
    verify_references,
)
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.sources import family_name, fold_sort_text, short_form

__all__ = [
    "HANDBOOK_NAME",
    "CitationItem",
    "CitationSpan",
    "ComplianceMiss",
    "ComplianceReport",
    "Form",
    "HarvardCatalog",
    "ReferenceDocument",
    "ReferenceEntry",
    "ReferenceParagraph",
    "StyledLine",
    "TextRun",
    "format_reference",
    "load_style",
    "normalize_author",
    "page_value_kind",
    "sort_name",
    "style_reference_line",
]

Form = Literal["parenthetical", "narrative"]
_PAGE_LABEL = re.compile(r"^pp?\.\s*", re.IGNORECASE)
_NON_PAGE_LOCATOR = re.compile(
    r"^(?:chs?\.|chapters?|paras?\.|paragraphs?|figs?\.|figures?|secs?\.|sections?|"
    r"tabs?\.|tables?|ss?\.|ll?\.|lines?|pts?\.|parts?|vols?\.|volumes?|"
    r"nos?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?|apps?\.|appendices?|"
    r"fns?\.|n\.)\s+\S",
    re.IGNORECASE,
)
_YEAR_NUMBER = re.compile(r"(\d{4})")


class CitationItem(Protocol):
    @property
    def source_id(self) -> str: ...

    @property
    def page(self) -> str: ...


class CitationSpan(Protocol):
    @property
    def form(self) -> str: ...

    @property
    def items(self) -> Sequence[CitationItem]: ...


class _CiteItem:
    __slots__ = (
        "form",
        "index",
        "name",
        "page_bit",
        "primary_author",
        "primary_year",
        "sort_name",
        "year",
    )

    def __init__(
        self,
        index: int,
        form: Form,
        name: str,
        sort_name_val: str,
        year: str,
        page_bit: str,
        primary_author: str | None = None,
        primary_year: str | None = None,
    ) -> None:
        self.index = index
        self.form = form
        self.name = name
        self.sort_name = sort_name_val
        self.year = year
        self.page_bit = page_bit
        self.primary_author = primary_author
        self.primary_year = primary_year


def _canonical_id(record: Mapping[str, Any]) -> str:
    for key in ("source_id", "id", "short_id"):
        ident = clean_text(record.get(key))
        if ident:
            return ident
    return ""


def _base_year(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    return clean_text(source.get("year")) or str(style["missing_year"])


def _with_letter(year: str, letter: str) -> str:
    if not letter:
        return year
    if re.fullmatch(r"\d{4}", year):
        return f"{year}{letter}"
    return f"{year} {letter}"


def _year_key(year: str) -> tuple[int, str]:
    match = _YEAR_NUMBER.match(year)
    if match:
        return (int(match.group(1)), year)
    return (10**9, year.casefold())


def _letter(index: int) -> str:
    if 0 <= index < 26:
        return chr(ord("a") + index)
    raise ValueError("Too many works share this author and year.")


def _compute_letters(
    sources: Sequence[tuple[str, Mapping[str, Any]]],
    style: Mapping[str, Any],
) -> dict[str, str]:
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for ident, source in sources:
        if not ident:
            continue
        title = fold_sort_text(clean_text(source.get("title")) or "")
        key = (author_identity_key(source), _base_year(source, style))
        groups.setdefault(key, []).append((title, ident))
    letters: dict[str, str] = {}
    for rows in groups.values():
        seen: list[str] = []
        for _title, ident in sorted(rows):
            if ident not in seen:
                seen.append(ident)
        if len(seen) < 2:
            continue
        for index, ident in enumerate(seen):
            letters[ident] = _letter(index)
    return letters


def _form(raw: object) -> Form:
    value = raw or "parenthetical"
    if value == "parenthetical":
        return "parenthetical"
    if value == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def _inside(
    name: str,
    year: str,
    page_bit: str,
    *,
    primary_author: str | None = None,
    primary_year: str | None = None,
) -> str:
    text = f"{name}, {year}" if name else year
    if page_bit:
        text = f"{text}, {page_bit}"
    if primary_author and primary_year:
        return f"{primary_author}, {primary_year}, cited in {text}"
    return text


def _render_single(
    form: Form,
    name: str,
    year: str,
    page_bit: str,
    *,
    primary_author: str | None = None,
    primary_year: str | None = None,
) -> str:
    inside = _inside(
        name,
        year,
        page_bit,
        primary_author=primary_author,
        primary_year=primary_year,
    )
    if (primary_author and primary_year) or form == "parenthetical" or not name:
        return f"({inside})"
    if form == "narrative":
        if page_bit:
            return f"{name} ({year}, {page_bit})"
        return f"{name} ({year})"
    unexpected: Never = form
    raise ValueError(unexpected)


def _page_bit(raw_page: object, style: Mapping[str, Any]) -> str:
    if raw_page == "":
        return ""
    text = clean_text(raw_page) or ""
    if not text:
        return ""
    if _NON_PAGE_LOCATOR.match(text):
        return text
    page = _PAGE_LABEL.sub("", text)
    if not page:
        return ""
    label = style["page_range"] if re.search(r"[-–—,]", page) else style["page_single"]
    return f"{label} {page}"


def _entry_cite_token(entry: Mapping[str, Any]) -> str:
    for raw in (entry.get("in_text"), short_form(dict(entry))):
        if not isinstance(raw, str) or not raw.strip():
            continue
        inner = raw.strip()
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1].strip()
        if inner and re.fullmatch(r"(.+),\s*(\d{4}[a-z]?)", inner, re.IGNORECASE):
            return inner
    return ""


class HarvardCatalog:
    """Indexed Cite Them Right catalog with single-pass disambiguation and styling."""

    def __init__(
        self,
        *,
        sources: tuple[Mapping[str, Any], ...],
        keyed_sources: tuple[tuple[str, Mapping[str, Any]], ...],
        pool: dict[str, tuple[str, Mapping[str, Any]]],
        cited: tuple[tuple[str, Mapping[str, Any]], ...],
        letters: dict[str, str],
        style: Mapping[str, Any],
    ) -> None:
        self._sources = sources
        self._keyed_sources = keyed_sources
        self._pool = pool
        self._cited = cited
        self._letters = letters
        self._style = style
        self._exact_styled: dict[str, StyledLine] | None = None
        self._cite_cache: dict[tuple[Any, ...], str] = {}
        self._source_cite_meta: dict[str, tuple[str, str, str]] = {}

    @classmethod
    def from_sources(
        cls,
        sources: Sequence[Mapping[str, Any]],
        *,
        cited_ids: Sequence[str] | None = None,
        style: Mapping[str, Any] | None = None,
    ) -> HarvardCatalog:
        """Build a catalog indexing source_id, id, and short_id with year-letter disambiguation."""
        resolved_style = dict(style) if style is not None else load_style()
        clean_sources = tuple(source for source in sources if isinstance(source, Mapping))
        pool: dict[str, tuple[str, Mapping[str, Any]]] = {}
        keyed_sources: list[tuple[str, Mapping[str, Any]]] = []
        seen_canon: set[str] = set()

        for index, source in enumerate(clean_sources):
            canon = _canonical_id(source)
            internal_key = canon or f"__anon_{index}"
            if canon:
                if canon in seen_canon:
                    continue
                seen_canon.add(canon)
            entry = (internal_key, source)
            keyed_sources.append(entry)
            for key in ("source_id", "id", "short_id"):
                alias = clean_text(source.get(key))
                if alias and alias not in pool:
                    pool[alias] = entry

        if cited_ids is None:
            chosen = list(keyed_sources)
        else:
            chosen = []
            seen_chosen: set[str] = set()
            for ident in cited_ids:
                if not ident:
                    continue
                found = pool.get(ident)
                if found is None:
                    raise ValueError(f"{ident} is not in the list.")
                if found[0] in seen_chosen:
                    continue
                seen_chosen.add(found[0])
                chosen.append(found)

        letters = _compute_letters(chosen, resolved_style)
        return cls(
            sources=clean_sources,
            keyed_sources=tuple(keyed_sources),
            pool=pool,
            cited=tuple(chosen),
            letters=letters,
            style=resolved_style,
        )

    def _resolve_marker_rows(
        self,
        markers: CitationSpan | Mapping[str, Any] | Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        if isinstance(markers, Mapping):
            return [dict(markers)]
        if isinstance(markers, Sequence):
            return [dict(m) for m in markers]
        if hasattr(markers, "form") and hasattr(markers, "items"):
            span_form = markers.form
            return [
                {
                    "source_id": item.source_id,
                    "form": span_form,
                    "page": item.page,
                    "primary_author": getattr(item, "primary_author", None),
                    "primary_year": getattr(item, "primary_year", None),
                }
                for item in markers.items
            ]
        raise TypeError("markers must be a CitationSpan, mapping, or sequence of mappings.")

    def _source_meta(self, canon: str, source: Mapping[str, Any]) -> tuple[str, str, str]:
        meta = self._source_cite_meta.get(canon)
        if meta is None:
            year = _with_letter(
                _base_year(source, self._style),
                self._letters.get(canon, ""),
            )
            meta = (cite_name(source, self._style), sort_name(source), year)
            self._source_cite_meta[canon] = meta
        return meta

    def cite(
        self,
        markers: CitationSpan | Mapping[str, Any] | Sequence[Mapping[str, Any]],
    ) -> str:
        """Render one in-text citation (parenthetical, narrative, or multi-work bracket)."""
        cache_key: tuple[Any, ...] | None = None
        if isinstance(markers, Mapping):
            ident = _canonical_id(markers)
            found = self._pool.get(ident)
            if found is None:
                raise ValueError(f"{ident} is not in the list.")
            canon, source = found
            meta_fast = self._source_cite_meta.get(canon)
            if meta_fast is not None:
                c_name, _, year = meta_fast
            else:
                year = _with_letter(
                    _base_year(source, self._style),
                    self._letters.get(canon, ""),
                )
                c_name = cite_name(source, self._style)
            return _render_single(
                _form(markers.get("form")),
                c_name,
                year,
                _page_bit(markers.get("page"), self._style),
                primary_author=clean_text(markers.get("primary_author")) or None,
                primary_year=clean_text(markers.get("primary_year")) or None,
            )
        if isinstance(markers, Sequence) or not (
            hasattr(markers, "form") and hasattr(markers, "items")
        ):
            rows = self._resolve_marker_rows(markers)
            if not rows:
                return ""
            items: list[_CiteItem] = []
            for index, marker in enumerate(rows):
                ident = _canonical_id(marker)
                found = self._pool.get(ident)
                if found is None:
                    raise ValueError(f"{ident} is not in the list.")
                canon, source = found
                c_name, s_name, year = self._source_meta(canon, source)
                primary_author = clean_text(marker.get("primary_author")) or None
                primary_year = clean_text(marker.get("primary_year")) or None
                items.append(
                    _CiteItem(
                        index,
                        _form(marker.get("form")),
                        c_name,
                        s_name,
                        year,
                        _page_bit(marker.get("page"), self._style),
                        primary_author=primary_author,
                        primary_year=primary_year,
                    )
                )
        else:
            span_items = markers.items
            if not span_items:
                return ""
            span_form = _form(markers.form)
            cache_key = (
                span_form,
                tuple(
                    (
                        item.source_id,
                        item.page,
                        getattr(item, "primary_author", None),
                        getattr(item, "primary_year", None),
                    )
                    for item in span_items
                ),
            )
            cached = self._cite_cache.get(cache_key)
            if cached is not None:
                return cached
            items = []
            for index, span_item in enumerate(span_items):
                ident = clean_text(span_item.source_id) or ""
                found = self._pool.get(ident)
                if found is None:
                    raise ValueError(f"{ident} is not in the list.")
                canon, source = found
                c_name, s_name, year = self._source_meta(canon, source)
                primary_author = clean_text(getattr(span_item, "primary_author", None)) or None
                primary_year = clean_text(getattr(span_item, "primary_year", None)) or None
                items.append(
                    _CiteItem(
                        index,
                        span_form,
                        c_name,
                        s_name,
                        year,
                        _page_bit(span_item.page, self._style),
                        primary_author=primary_author,
                        primary_year=primary_year,
                    )
                )
        if len(items) > 1:
            items.sort(
                key=lambda item: (
                    _year_key(item.primary_year or item.year),
                    fold_sort_text(item.primary_author or item.sort_name),
                    item.index,
                )
            )
        if len(items) == 1:
            item = items[0]
            rendered = _render_single(
                item.form,
                item.name,
                item.year,
                item.page_bit,
                primary_author=item.primary_author,
                primary_year=item.primary_year,
            )
        else:
            insides = [
                _inside(
                    item.name,
                    item.year,
                    item.page_bit,
                    primary_author=item.primary_author,
                    primary_year=item.primary_year,
                )
                for item in items
            ]
            rendered = "(" + str(self._style["citation_separator"]).join(insides) + ")"
        if cache_key is not None:
            self._cite_cache[cache_key] = rendered
        return rendered

    def reference_entries(
        self,
        ids: Sequence[str] | None = None,
    ) -> tuple[ReferenceEntry, ...]:
        """Return A-Z sorted ReferenceEntry objects with styled runs in one pass."""
        if ids is None:
            chosen = list(self._cited)
        else:
            chosen = []
            seen: set[str] = set()
            for ident in ids:
                if not ident:
                    continue
                found = self._pool.get(ident)
                if found is None:
                    raise ValueError(f"{ident} is not in the list.")
                if found[0] in seen:
                    continue
                seen.add(found[0])
                chosen.append(found)
        ordered = sorted(
            chosen,
            key=lambda pair: (
                reference_sort_key(pair[1], self._style),
                _year_key(_base_year(pair[1], self._style)),
                fold_sort_text(clean_text(pair[1].get("title")) or ""),
                pair[0],
            ),
        )
        entries: list[ReferenceEntry] = []
        for canon, source in ordered:
            year_display = self._source_meta(canon, source)[2]
            styled = format_reference_styled(
                source,
                year_override=year_display,
                style=self._style,
            )
            public_id = "" if canon.startswith("__anon_") else canon
            entries.append(
                ReferenceEntry(
                    source_id=public_id,
                    year_display=year_display,
                    text=styled.text,
                    runs=styled.runs,
                )
            )
        return tuple(entries)

    def _build_exact_styled(self) -> dict[str, StyledLine]:
        if self._exact_styled is None:
            table: dict[str, StyledLine] = {}
            for canon, source in self._keyed_sources:
                plain_styled = format_reference_styled(source, style=self._style)
                if plain_styled.text and plain_styled.text not in table:
                    table[plain_styled.text] = plain_styled
                year_display = _with_letter(
                    _base_year(source, self._style),
                    self._letters.get(canon, ""),
                )
                lettered = format_reference_styled(
                    source,
                    year_override=year_display,
                    style=self._style,
                )
                if lettered.text and lettered.text not in table:
                    table[lettered.text] = lettered
            self._exact_styled = table
        return self._exact_styled

    def style_saved_line(self, line: str) -> StyledLine:
        """Return a StyledLine with italic runs for a saved reference line."""
        return style_reference_line(
            line,
            self._sources,
            exact_lookup=self._build_exact_styled(),
        )

    def filter_lines(
        self,
        lines: Sequence[str],
        *,
        withheld_tokens: Iterable[str] = (),
        rejected_surnames: Iterable[str] = (),
    ) -> list[str]:
        """Drop reference lines for withheld cites or rejected surnames unless a kept source matches."""
        withheld = [t.strip() for t in withheld_tokens if isinstance(t, str) and t.strip()]
        rejected = [n.strip() for n in rejected_surnames if isinstance(n, str) and n.strip()]
        if (not withheld and not rejected) or not lines:
            return list(lines)
        kept_tokens: list[str] = []
        for source in self._sources:
            author = source.get("author")
            year = source.get("year")
            if author and year is not None and year != "":
                kept_tokens.append(f"{family_name(str(author))}, {year}")
        kept: list[str] = []
        for line in lines:
            covers_withheld = any(line_covers_cite(line, token) for token in withheld)
            covers_rejected = any(line_names_surname(line, name) for name in rejected)
            covers_kept = any(line_covers_cite(line, token) for token in kept_tokens)
            if (covers_withheld or covers_rejected) and not covers_kept:
                continue
            kept.append(line)
        return kept

    def uncovered_markers(
        self,
        lines: Sequence[str],
        body_paragraphs: Sequence[str],
        *,
        stored_references: Mapping[str, str] | None = None,
    ) -> list[str]:
        """Return ``[@S#]`` markers in body_paragraphs not covered by reference lines or stored_references."""
        cleaned_lines = [line.strip() for line in lines if isinstance(line, str) and line.strip()]
        missing: list[str] = []
        seen: set[str] = set()
        for para in body_paragraphs:
            if not isinstance(para, str) or not para.strip():
                continue
            for short_id in marker_ids(para):
                if short_id in seen:
                    continue
                seen.add(short_id)
                if self._short_id_covered(short_id, cleaned_lines, stored_references):
                    continue
                missing.append(f"[@{short_id}]")
        return missing

    def _short_id_covered(
        self,
        short_id: str,
        cleaned_lines: Sequence[str],
        stored_references: Mapping[str, str] | None,
    ) -> bool:
        found = self._pool.get(short_id)
        source = found[1] if found is not None else None
        stored_ref = ""
        if stored_references is not None and short_id in stored_references:
            stored_ref = clean_str(stored_references.get(short_id))
        if not stored_ref and source is not None:
            stored_ref = clean_str(source.get("reference"))
        if source is None and not stored_ref:
            return False
        if not cleaned_lines:
            return stored_references is not None and bool(stored_ref)
        if stored_ref and any(line == stored_ref for line in cleaned_lines):
            return True
        if source is not None:
            candidate = _entry_cite_token(source)
            if candidate and any(line_covers_cite(line, candidate) for line in cleaned_lines):
                return True
            generated = format_reference_styled(source, style=self._style).text
            if generated and any(line == generated for line in cleaned_lines):
                return True
            if found is not None:
                year_display = _with_letter(
                    _base_year(source, self._style),
                    self._letters.get(found[0], ""),
                )
                lettered = format_reference_styled(
                    source,
                    year_override=year_display,
                    style=self._style,
                ).text
                if lettered and any(line == lettered for line in cleaned_lines):
                    return True
        return False

    def verify(
        self,
        target: Path | ReferenceDocument,
        *,
        accounted_only: bool = False,
        handbook_text: str | None = None,
    ) -> ComplianceReport:
        """Verify catalog sources against a .docx Path (opened lazily once) or ReferenceDocument."""
        return verify_references(
            self._sources,
            target,
            accounted_only=accounted_only,
            handbook_text=handbook_text,
        )
