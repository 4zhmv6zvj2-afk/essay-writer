"""Pure Cite Them Right Harvard Referencing core facade for Essay Writer.

Delegates in-text citation rendering, year-letter disambiguation, A-Z sorting,
and reference-list assembly directly to ``camp_cite.styles.harvard_ctr.HarvardCtrPlugin``,
while keeping ``@S#`` marker coverage, withheld/rejected line filtering, handbook
compliance verification, and lazy ``.docx`` reading on the Essay Writer side.

Zero ``python-docx``, ``cite_open``, ``saved_sources``, ``citation_limits``,
``workspace``, or ``word`` imports at package load time.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from camp_cite.model import (
    CitationCluster as CampCitationCluster,
)
from camp_cite.model import (
    CitationItem as CampCitationItem,
)
from camp_cite.model import (
    DocumentCitationPlan,
    SecondaryRef,
)
from camp_cite.pages import parse_locator
from camp_cite.styles.harvard_ctr import (
    HarvardCtrPlugin,
    mapping_to_source_card,
    validate_citation_form,
)
from essay_writer.citations.harvard._authors import (
    cite_name as cite_name,
)
from essay_writer.citations.harvard._authors import (
    clean_str,
    clean_text,
    line_covers_cite,
    line_names_surname,
    normalize_author,
    sort_name,
)
from essay_writer.citations.harvard._authors import (
    reference_sort_key as reference_sort_key,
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
from essay_writer.research.sources import family_name, short_form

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


def _canonical_id(record: Mapping[str, Any]) -> str:
    for key in ("source_id", "id", "short_id"):
        ident = clean_text(record.get(key))
        if ident:
            return ident
    return ""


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


def _build_camp_item(
    canon: str,
    raw_page: object,
    primary_author: object,
    primary_year: object,
) -> CampCitationItem:
    locator = parse_locator(raw_page) if raw_page != "" else None
    p_author = clean_text(primary_author)
    p_year = clean_text(primary_year)
    secondary = SecondaryRef(author=p_author, year=p_year) if (p_author and p_year) else None
    return CampCitationItem(source_id=canon, locator=locator, secondary_of=secondary)


class HarvardCatalog:
    """Indexed Cite Them Right catalog delegating citation and bibliography assembly to ``HarvardCtrPlugin``."""

    def __init__(
        self,
        *,
        sources: tuple[Mapping[str, Any], ...],
        keyed_sources: tuple[tuple[str, Mapping[str, Any]], ...],
        pool: dict[str, tuple[str, Mapping[str, Any]]],
        plugin: HarvardCtrPlugin,
        plan: DocumentCitationPlan,
        style: Mapping[str, Any],
    ) -> None:
        self._sources = sources
        self._keyed_sources = keyed_sources
        self._pool = pool
        self._plugin = plugin
        self._plan = plan
        self._style = style
        self._exact_styled: dict[str, StyledLine] | None = None
        self._cite_cache: dict[tuple[Any, ...], str] = {}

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

        cards = tuple(
            mapping_to_source_card(source, source_id=canon) for canon, source in keyed_sources
        )
        plugin = HarvardCtrPlugin(style=resolved_style)

        if cited_ids is None:
            plan = plugin.plan_document(cards)
        else:
            chosen_items: list[CampCitationItem] = []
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
                chosen_items.append(CampCitationItem(source_id=found[0]))
            plan = plugin.plan_document(
                cards,
                (CampCitationCluster("__cited__", "parenthetical", tuple(chosen_items)),),
            )

        return cls(
            sources=clean_sources,
            keyed_sources=tuple(keyed_sources),
            pool=pool,
            plugin=plugin,
            plan=plan,
            style=resolved_style,
        )

    def _lookup_canon(self, ident: str) -> str:
        found = self._pool.get(ident)
        if found is None:
            raise ValueError(f"{ident} is not in the list.")
        return found[0]

    def cite(
        self,
        markers: CitationSpan | Mapping[str, Any] | Sequence[Mapping[str, Any]],
    ) -> str:
        """Render one in-text citation (parenthetical, narrative, or multi-work bracket)."""
        if isinstance(markers, Mapping):
            canon = self._lookup_canon(_canonical_id(markers))
            form = validate_citation_form(markers.get("form"))
            item = _build_camp_item(
                canon,
                markers.get("page"),
                markers.get("primary_author"),
                markers.get("primary_year"),
            )
            cluster = CampCitationCluster("cite", form, (item,))
            return self._plugin.render_cluster(cluster, self._plan).inline_text

        if isinstance(markers, Sequence):
            if not markers:
                return ""
            camp_items: list[CampCitationItem] = []
            first_form: Form = "parenthetical"
            for idx, marker in enumerate(markers):
                if not isinstance(marker, Mapping):
                    raise TypeError(
                        "markers must be a CitationSpan, mapping, or sequence of mappings."
                    )
                canon = self._lookup_canon(_canonical_id(marker))
                item_form = validate_citation_form(marker.get("form"))
                if idx == 0:
                    first_form = item_form
                camp_items.append(
                    _build_camp_item(
                        canon,
                        marker.get("page"),
                        marker.get("primary_author"),
                        marker.get("primary_year"),
                    )
                )
            cluster_form: Form = first_form if len(camp_items) == 1 else "parenthetical"
            cluster = CampCitationCluster("cite", cluster_form, tuple(camp_items))
            return self._plugin.render_cluster(cluster, self._plan).inline_text

        if hasattr(markers, "form") and hasattr(markers, "items"):
            span_items = markers.items
            if not span_items:
                return ""
            span_form = validate_citation_form(markers.form)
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
            camp_items = [
                _build_camp_item(
                    self._lookup_canon(clean_text(span_item.source_id) or ""),
                    span_item.page,
                    getattr(span_item, "primary_author", None),
                    getattr(span_item, "primary_year", None),
                )
                for span_item in span_items
            ]
            cluster = CampCitationCluster("cite", span_form, tuple(camp_items))
            rendered = self._plugin.render_cluster(cluster, self._plan).inline_text
            self._cite_cache[cache_key] = rendered
            return rendered

        raise TypeError("markers must be a CitationSpan, mapping, or sequence of mappings.")

    def reference_entries(
        self,
        ids: Sequence[str] | None = None,
    ) -> tuple[ReferenceEntry, ...]:
        """Return A-Z sorted ReferenceEntry objects with styled runs in one pass."""
        if ids is None:
            plan = self._plan
        else:
            chosen_ids = [self._lookup_canon(ident) for ident in ids if ident]
            plan = self._plugin.plan_subset(self._plan, chosen_ids)

        return tuple(
            ReferenceEntry(
                source_id="" if entry.source_id.startswith("__anon_") else entry.source_id,
                year_display=entry.year_display,
                text=entry.text,
                runs=tuple(TextRun(run.text, run.italic) for run in entry.runs),
            )
            for entry in self._plugin.render_bibliography(plan)
        )

    def _build_exact_styled(self) -> dict[str, StyledLine]:
        if self._exact_styled is None:
            table: dict[str, StyledLine] = {}
            all_ids = [canon for canon, _src in self._keyed_sources]
            all_plan = self._plugin.plan_subset(self._plan, all_ids)
            for entry in self._plugin.render_bibliography(all_plan):
                if entry.text and entry.text not in table:
                    table[entry.text] = StyledLine(
                        text=entry.text,
                        runs=tuple(TextRun(run.text, run.italic) for run in entry.runs),
                    )
            for _canon, source in self._keyed_sources:
                plain_styled = format_reference_styled(source, style=self._style)
                if plain_styled.text and plain_styled.text not in table:
                    table[plain_styled.text] = plain_styled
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
                sub_plan = self._plugin.plan_subset(self._plan, [found[0]])
                lettered_entries = self._plugin.render_bibliography(sub_plan)
                if lettered_entries and any(
                    line == lettered_entries[0].text for line in cleaned_lines
                ):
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
