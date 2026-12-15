"""Backwards-compatible Harvard formatting facade and Essay Writer document data types."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from camp_cite.model import TextRun as CampTextRun
from camp_cite.pages import (
    ROMAN_PAGE_PATTERN,
    page_label,
    page_prefix,
    page_value_kind,
)
from camp_cite.styles.harvard_ctr import (
    article_label,
    doi_label,
    edition_label,
    issue_label,
    needs_accessed_date,
    split_chapter_container,
    volume_label,
)
from camp_cite.styles.harvard_ctr import (
    format_reference_styled as _camp_format_reference_styled,
)
from camp_cite.styles.harvard_ctr import (
    italicize_et_al_runs as _camp_italicize_et_al_runs,
)
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.sources import canonical_doi

__all__ = [
    "ROMAN_PAGE_PATTERN",
    "ReferenceDocument",
    "ReferenceEntry",
    "ReferenceParagraph",
    "StyledLine",
    "TextRun",
    "article_label",
    "doi_label",
    "edition_label",
    "format_reference",
    "format_reference_styled",
    "issue_label",
    "italicize_et_al_runs",
    "needs_accessed_date",
    "page_label",
    "page_prefix",
    "page_value_kind",
    "split_chapter_container",
    "volume_label",
]


class TextRun(NamedTuple):
    """One plain or italic text run in a formatted Harvard reference line."""

    text: str
    italic: bool = False


@dataclass(frozen=True)
class StyledLine:
    """A formatted Harvard reference line paired with its exact italic/roman runs."""

    text: str
    runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class ReferenceEntry:
    """One sorted, disambiguated reference-list entry produced by HarvardCatalog."""

    source_id: str
    year_display: str
    text: str
    runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class ReferenceParagraph:
    """One paragraph in the References section with its plain text and styled runs."""

    text: str
    runs: tuple[TextRun, ...] = ()


@dataclass(frozen=True)
class ReferenceDocument:
    """In-memory representation of a document's body citations and reference paragraphs."""

    body_paragraphs: tuple[str, ...] = ()
    reference_paragraphs: tuple[ReferenceParagraph, ...] = ()
    field_keys: frozenset[str] = frozenset()
    marker_keys: frozenset[str] = frozenset()

    @classmethod
    def from_entries(
        cls,
        entries: Sequence[ReferenceEntry | StyledLine],
        *,
        body_paragraphs: Sequence[str] = (),
        field_keys: Sequence[str] = (),
        marker_keys: Sequence[str] = (),
    ) -> ReferenceDocument:
        """Build an in-memory ReferenceDocument directly from rendered entries or styled lines."""
        bodies = tuple(p for p in body_paragraphs if isinstance(p, str) and p.strip())
        markers: set[str] = {
            k.strip().casefold() for k in marker_keys if isinstance(k, str) and k.strip()
        }
        for para in bodies:
            for short_id in marker_ids(para):
                markers.add(short_id.casefold())
        fields: set[str] = set()
        for raw in field_keys:
            if not isinstance(raw, str) or not raw.strip():
                continue
            cleaned = raw.strip()
            fields.add(cleaned.casefold())
            doi = canonical_doi(cleaned).rstrip(".,;)")
            if doi:
                fields.add(doi)
                fields.add(f"doi:{doi}")
        ref_paras = tuple(
            ReferenceParagraph(text=entry.text, runs=entry.runs)
            for entry in entries
            if entry.text.strip()
        )
        return cls(
            body_paragraphs=bodies,
            reference_paragraphs=ref_paras,
            field_keys=frozenset(fields),
            marker_keys=frozenset(markers),
        )


def _to_legacy_runs(runs: Sequence[CampTextRun]) -> tuple[TextRun, ...]:
    return tuple(TextRun(run.text, run.italic) for run in runs)


def italicize_et_al_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Split roman runs containing ``et al.`` so ``et al.`` renders in italics."""
    converted = tuple(CampTextRun(run.text, italic=run.italic) for run in runs)
    return _to_legacy_runs(_camp_italicize_et_al_runs(converted))


def format_reference_styled(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
    year_override: str | None = None,
    style: Mapping[str, Any] | None = None,
) -> StyledLine:
    """Build a styled Harvard reference line (text + italic runs) in a single pass."""
    styled = _camp_format_reference_styled(
        source,
        missing_year=missing_year,
        year_override=year_override,
        style=style,
    )
    return StyledLine(text=styled.text, runs=_to_legacy_runs(styled.runs))


def format_reference(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
) -> StyledLine:
    """Format one source mapping into a styled Harvard reference line."""
    return format_reference_styled(source, missing_year=missing_year)
