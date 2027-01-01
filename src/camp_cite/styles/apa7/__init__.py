"""APA 7th Edition referencing style plugin backed by ``camp-cite-cli``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    DocumentLayout,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
)
from camp_cite.styles._style_common import (
    build_bibliography_layout,
    build_document_layout,
)
from camp_cite.styles._style_common import (
    validate_citation_form as validate_citation_form,
)
from camp_cite.styles.apa7._classify import (
    CORE_SUPPORTED_SOURCE_TYPES as CORE_SUPPORTED_SOURCE_TYPES,
)
from camp_cite.styles.apa7._classify import (
    RESERVED_SOURCE_TYPES as RESERVED_SOURCE_TYPES,
)
from camp_cite.styles.apa7._classify import (
    is_supported_source_type as is_supported_source_type,
)
from camp_cite.styles.apa7._lean_bridge import (
    check_missing_fields_apa_lean,
    plan_document_apa_lean,
    render_cluster_apa_lean,
)
from camp_cite.styles.apa7._lean_decode import apa_lean_diagnostics_to_missing_fields
from camp_cite.styles.apa7._parse import (
    parse_citations as _parse_apa7_citations,
)
from camp_cite.styles.apa7._parse import (
    parse_references as _parse_apa7_references,
)
from camp_cite.styles.apa7._raw_check import (
    apa_reference_sort_author_key,
    apa_reference_sort_key,
    check_apa_in_text_citation,
    check_apa_reference_entry,
    is_apa_reference_italic_exempt,
    score_apa_style_detection,
)
from camp_cite.styles.apa7._style import load_style
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_ctr._lean_decode import (
    plan_lean_subset,
    render_lean_bibliography,
)

__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "RESERVED_SOURCE_TYPES",
    "Apa7Plugin",
    "is_supported_source_type",
    "load_style",
    "validate_citation_form",
]


class Apa7Plugin(BaseStylePlugin):
    """Lean-backed APA 7th Edition referencing plugin."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        default_heading, layout = build_bibliography_layout(
            self._style,
            default_heading_centered=True,
            default_line_spacing=2.0,
            default_page_break_before=True,
            default_space_after_pt=0.0,
        )
        doc_layout = build_document_layout(
            self._style,
            default=DocumentLayout(
                paper_size="letter",
                margin_cm=2.54,
                line_spacing=2.0,
                font_name="Arial",
                body_pt=11,
                heading_sizes_pt=(11, 11, 11),
                heading_alignments=("center", "left", "left"),
                heading_italics=(False, False, True),
                table_style="academic_rules",
            ),
        )
        self._metadata = StyleMetadata(
            style_id="apa7",
            display_name=str(self._style.get("display_name", "APA 7th Edition")),
            family="author_date",
            aliases=(
                "apa",
                "apa7",
                "apa_7",
                "apa 7",
                "apa 7th",
                "apa 7th edition",
            ),
            default_heading=default_heading,
            bibliography_layout=layout,
            document_layout=doc_layout,
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=False,
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=True,
                supports_original_date=True,
                supports_elided_authors=True,
                in_text_et_al_from=int(self._style.get("et_al_from", 3)),
            ),
            edition=str(self._style.get("edition", "APA 7th Edition")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def supports_source_type(self, source_type: str) -> bool:
        """True when APA 7th ships a verified template (or ``other`` fallback) for ``source_type``."""
        return is_supported_source_type(source_type)

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        return plan_document_apa_lean(cards, clusters, style_id=self._metadata.style_id)

    def plan_subset(
        self,
        plan: DocumentCitationPlan,
        source_ids: Sequence[str],
    ) -> DocumentCitationPlan:
        subset = plan_lean_subset(plan, source_ids)
        if plan.group_first_mention:
            return replace(subset, group_first_mention=plan.group_first_mention)
        return subset

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        return render_cluster_apa_lean(cluster, plan)

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        return render_lean_bibliography(plan)

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return check_missing_fields_apa_lean(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )

    def missing_fields_from_diagnostics(
        self,
        card: SourceCard,
        diagnostics: Sequence[CheckIssue],
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return apa_lean_diagnostics_to_missing_fields(
            card,
            diagnostics,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return apa_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return apa_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_apa_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_apa_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_apa_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_apa_style_detection(signals)

    def _conversion_et_al_label(self) -> str:
        return "APA"

    def elided_author_source_label(self) -> str:
        return "APA 7th"

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_apa7_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_apa7_references(text)
