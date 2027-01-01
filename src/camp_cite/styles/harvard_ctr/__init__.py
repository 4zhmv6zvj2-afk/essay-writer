"""UK Cite Them Right Harvard referencing style plugin backed by ``camp-cite-cli``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.model import (
    BibliographyLayout,
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
)
from camp_cite.styles._style_common import (
    build_document_layout,
)
from camp_cite.styles._style_common import (
    validate_citation_form as validate_citation_form,
)
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_ctr._author_format import (
    accepted_author_variants,
    format_harvard_author,
)
from camp_cite.styles.harvard_ctr._author_helpers import (
    lead_surname,
    line_covers_cite,
    sort_name,
)
from camp_cite.styles.harvard_ctr._author_text import (
    clean_str,
    clean_text,
    given_initials,
    normalize_author,
)
from camp_cite.styles.harvard_ctr._common import (
    StyledLine,
    edition_label,
    italicize_et_al_runs,
    split_chapter_container,
)
from camp_cite.styles.harvard_ctr._lean_bridge import (
    check_missing_fields_lean,
    format_reference_lean,
    plan_document_lean,
    render_cluster_lean,
)
from camp_cite.styles.harvard_ctr._lean_decode import (
    lean_diagnostics_to_missing_fields,
    plan_lean_subset,
    render_lean_bibliography,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_citations as _parse_harvard_citations,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_references as _parse_harvard_references,
)
from camp_cite.styles.harvard_ctr._raw_check import (
    check_ctr_in_text_citation,
    check_ctr_reference_entry,
    ctr_reference_sort_author_key,
    ctr_reference_sort_key,
    is_ctr_reference_italic_exempt,
    is_ctr_title_led_without_author,
    score_ctr_style_detection,
)
from camp_cite.styles.harvard_ctr._saved_line_runs import (
    mark_span,
    runs_for_saved_line,
    style_reference_line,
)
from camp_cite.styles.harvard_ctr._style import load_style
from camp_cite.styles.harvard_ctr.source_adapter import (
    mapping_to_source_card,
    source_card_to_mapping,
)

__all__ = [
    "HarvardCtrPlugin",
    "StyledLine",
    "accepted_author_variants",
    "clean_str",
    "clean_text",
    "edition_label",
    "format_harvard_author",
    "format_reference",
    "format_reference_styled",
    "given_initials",
    "italicize_et_al_runs",
    "lead_surname",
    "line_covers_cite",
    "load_style",
    "mapping_to_source_card",
    "mark_span",
    "normalize_author",
    "runs_for_saved_line",
    "sort_name",
    "source_card_to_mapping",
    "split_chapter_container",
    "style_reference_line",
    "validate_citation_form",
]


def format_reference_styled(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
) -> StyledLine:
    """Format one UK Cite Them Right source mapping via the Lean kernel into a ``StyledLine``."""
    styled = format_reference_lean(source, missing_year=missing_year, strict=True)
    if styled is None:
        raise ValueError("Lean camp-cite-cli did not return a formatted reference.")
    return styled


def format_reference(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
) -> StyledLine:
    """Format one UK Cite Them Right source mapping via the Lean kernel."""
    return format_reference_styled(source, missing_year=missing_year)


class HarvardCtrPlugin(BaseStylePlugin):
    """Lean-backed UK Cite Them Right Harvard referencing plugin."""

    def __init__(
        self,
        style: Mapping[str, Any] | None = None,
        *,
        list_all_authors_in_refs: bool = True,
        strict_accessed_date: bool = False,
        force_accessed_with_doi: bool = False,
    ) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        self._list_all_authors_in_refs = bool(list_all_authors_in_refs)
        self._strict_accessed_date = bool(strict_accessed_date)
        self._force_accessed_with_doi = bool(force_accessed_with_doi)
        self._metadata = StyleMetadata(
            style_id="harvard_ctr",
            display_name="Harvard (Cite Them Right, UK)",
            family="author_date",
            aliases=(
                "harvard",
                "harvard_ctr",
                "cite_them_right",
                "harvard-ctr",
                "cite-them-right",
                "harvard (cite them right, uk)",
                "cite them right harvard",
            ),
            default_heading="References",
            bibliography_layout=BibliographyLayout(
                heading_alignment="left",
                heading_bold=True,
                line_spacing=1.5,
                page_break_before=False,
                hanging_indent_inches=0.5,
                space_after_pt=6.0,
            ),
            document_layout=build_document_layout(self._style),
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=False,
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=False,
                supports_original_date=False,
                supports_elided_authors=False,
                in_text_et_al_from=int(self._style.get("et_al_from", 4)),
            ),
            edition=str(self._style.get("edition", "")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        return plan_document_lean(
            cards,
            clusters,
            list_all_authors_in_refs=self._list_all_authors_in_refs,
            strict_accessed_date=self._strict_accessed_date,
            force_accessed_with_doi=self._force_accessed_with_doi,
            style_id=self._metadata.style_id,
        )

    def plan_subset(
        self,
        plan: DocumentCitationPlan,
        source_ids: Sequence[str],
    ) -> DocumentCitationPlan:
        """Build a bibliography sub-plan for ``source_ids`` preserving ``plan.year_suffixes``."""
        return plan_lean_subset(plan, source_ids)

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        return render_cluster_lean(cluster, plan)

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        return render_lean_bibliography(plan)

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        return is_ctr_title_led_without_author(card)

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return check_missing_fields_lean(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
            list_all_authors_in_refs=self._list_all_authors_in_refs,
            strict_accessed_date=self._strict_accessed_date,
            force_accessed_with_doi=self._force_accessed_with_doi,
        )

    def missing_fields_from_diagnostics(
        self,
        card: SourceCard,
        diagnostics: Sequence[CheckIssue],
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return lean_diagnostics_to_missing_fields(
            card,
            diagnostics,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return ctr_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return ctr_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_ctr_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_ctr_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_ctr_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_ctr_style_detection(signals)

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_references(text)
