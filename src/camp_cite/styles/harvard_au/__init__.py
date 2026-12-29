"""Australian Harvard (UNSW / Classic Australian) referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final, Literal

from camp_cite.model import (
    CheckCoverage,
    CheckIssue,
    CheckReport,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
)
from camp_cite.styles._parse_common import lead_author_key, normalize_year_token, org_acronym
from camp_cite.styles._style_common import (
    build_bibliography_layout,
    render_bibliography_entries,
)
from camp_cite.styles._style_common import (
    validate_citation_form as validate_citation_form,
)
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    ReferenceAuthorYearSplit,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_au._audit import (
    check_unsw_in_text_citation,
    check_unsw_missing_fields,
    check_unsw_reference_entry,
    is_unsw_legal_citation_optional,
    is_unsw_reference_italic_exempt,
    is_unsw_title_led_without_author,
    score_unsw_style_detection,
    split_unsw_reference_author_year,
    unsw_reference_sort_author_key,
    unsw_reference_sort_key,
)
from camp_cite.styles.harvard_au._format import (
    CORE_SUPPORTED_SOURCE_TYPES,
    format_in_text_date,
    format_reference_styled,
    is_supported_source_type,
)
from camp_cite.styles.harvard_au._lean_bridge import (
    check_missing_fields_harvard_au_lean,
    plan_document_harvard_au_lean,
    render_cluster_harvard_au_lean,
)
from camp_cite.styles.harvard_au._parse import (
    parse_citations as _parse_unsw_citations,
)
from camp_cite.styles.harvard_au._parse import (
    parse_references as _parse_unsw_references,
)
from camp_cite.styles.harvard_au._python_plan import (
    plan_document_python,
    render_cluster_python,
)
from camp_cite.styles.harvard_au._style import load_style
from camp_cite.styles.harvard_ctr._lean_decode import (
    plan_lean_subset,
    render_lean_bibliography,
)

__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "HarvardAuPlugin",
    "is_supported_source_type",
    "load_style",
    "validate_citation_form",
]

_UNPAREN_NO_DATE_SLOT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<author>[^'\u2018]{2,180}?)\s++(?P<year>no\s++date(?:\s++[a-z])?),\s++(?P<after>.+)$",
    re.IGNORECASE,
)


class HarvardAuPlugin(BaseStylePlugin):
    """Two-pass Australian Harvard (UNSW / Classic Australian) referencing plugin."""

    def __init__(
        self,
        style: Mapping[str, Any] | None = None,
        *,
        backend: Literal["python", "lean"] = "python",
    ) -> None:
        if backend not in ("python", "lean"):
            raise ValueError(
                f"Unsupported HarvardAuPlugin backend {backend!r}; expected 'python' or 'lean'."
            )
        self._backend: Literal["python", "lean"] = backend
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        default_heading, layout = build_bibliography_layout(
            self._style,
            default_heading_centered=False,
            default_line_spacing=1.5,
            default_page_break_before=False,
            default_space_after_pt=6.0,
        )
        self._metadata = StyleMetadata(
            style_id="harvard_au",
            display_name=str(self._style.get("display_name", "Harvard (Australian / UNSW)")),
            family="author_date",
            aliases=(
                "australian_harvard",
                "au_harvard",
                "harvard_australian",
                "unsw_harvard",
                "harvard_unsw",
                "agps_harvard",
                "harvard_agps",
            ),
            default_heading=default_heading,
            bibliography_layout=layout,
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=True,
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=True,
                supports_original_date=False,
                supports_elided_authors=False,
                in_text_et_al_from=int(self._style.get("et_al_from", 4)),
            ),
            edition=str(self._style.get("edition", "UNSW Sydney Harvard (AGPS-aligned)")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def supports_source_type(self, source_type: str) -> bool:
        """True when UNSW Harvard ships a template for ``source_type``."""
        return is_supported_source_type(source_type)

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        if self._backend == "lean":
            return plan_document_harvard_au_lean(cards, clusters, style_id=self._metadata.style_id)
        return plan_document_python(
            cards, clusters, style_id=self._metadata.style_id, style=self._style
        )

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
        if self._backend == "lean":
            return render_cluster_harvard_au_lean(cluster, plan)
        return render_cluster_python(cluster, plan, style=self._style)

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        if self._backend == "lean":
            return render_lean_bibliography(plan)
        return render_bibliography_entries(
            plan,
            style=self._style,
            format_reference_styled_fn=format_reference_styled,
            format_in_text_date_fn=format_in_text_date,
        )

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        return is_unsw_title_led_without_author(card)

    def _is_legal_citation_optional(self, card: SourceCard) -> bool:
        return is_unsw_legal_citation_optional(card)

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if self._backend == "lean":
            return check_missing_fields_harvard_au_lean(
                card,
                was_bare_offline=was_bare_offline,
                ignore_explicit_no_date=ignore_explicit_no_date,
            )
        missing, notes = super().check_missing_fields(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )
        return check_unsw_missing_fields(card, missing, notes)

    def split_reference_author_year(self, raw: str) -> ReferenceAuthorYearSplit | None:
        unsw_split = split_unsw_reference_author_year(raw)
        if unsw_split is not None:
            return unsw_split
        return super().split_reference_author_year(raw)

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return unsw_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return unsw_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_unsw_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_unsw_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_unsw_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_unsw_style_detection(signals)

    def check(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
        references: Sequence[str] = (),
    ) -> CheckReport:
        """Run standalone UNSW style validation over structured cards/clusters and raw references."""
        issues: list[CheckIssue] = []
        card_ids = {card.source_id for card in cards}
        for cluster in clusters:
            for item in cluster.items:
                if card_ids and item.source_id not in card_ids:
                    issues.append(
                        CheckIssue(
                            code="orphan-citation",
                            severity="error",
                            message=f"Citation item {item.source_id!r} has no matching SourceCard.",
                            location=cluster.occurrence_id,
                            source_id=item.source_id,
                        )
                    )
        for idx, raw_ref in enumerate(references):
            text = " ".join(raw_ref.strip().split())
            if not text:
                continue
            loc = f"References entry #{idx + 1}"
            split = self.split_reference_author_year(text)
            if split is not None:
                author_slot = split.author_slot
                year_raw = split.year_raw
                after_date = split.after_date
                year_norm, raw_status, year_int, _suf = normalize_year_token(year_raw)
                date_status = "in_press" if raw_status == "forthcoming" else raw_status
                has_paren = split.has_paren_year
                has_unparen = split.has_unparen_year
                is_film = split.is_title_led_film
            else:
                no_date_m = _UNPAREN_NO_DATE_SLOT_RE.match(text[:400])
                if no_date_m is not None:
                    author_slot = no_date_m.group("author").strip(" ,")
                    year_raw = no_date_m.group("year").strip()
                    after_date = text[no_date_m.start("after") :].strip()
                    year_norm, raw_status, year_int, _suf = normalize_year_token(year_raw)
                    date_status = "in_press" if raw_status == "forthcoming" else raw_status
                else:
                    author_slot = text.split(".", 1)[0].strip()
                    year_raw = ""
                    after_date = text
                    year_norm = ""
                    date_status = "no_date"
                    year_int = None
                has_paren = False
                has_unparen = False
                is_film = False
            parsed = ParsedReferenceInfo(
                index=idx,
                raw=text,
                author_slot=author_slot,
                after_date=after_date,
                lead_key=lead_author_key(author_slot),
                org_acronym=org_acronym(author_slot),
                year_raw=year_raw,
                year_norm=year_norm,
                date_status=date_status,
                date_year_int=year_int,
                has_italics=False,
                location=loc,
                has_paren_year=has_paren,
                has_unparen_year=has_unparen,
                is_title_led_film=is_film,
            )
            issues.extend(self.check_reference_entry(parsed, from_docx=False))
        verdict: Literal["ready", "needs_input", "refused"] = (
            "needs_input" if any(i.severity in {"error", "warning"} for i in issues) else "ready"
        )
        return CheckReport(
            style_id=self._metadata.style_id,
            verdict=verdict,
            issues=tuple(issues),
            coverage=CheckCoverage(references_scanned=len(references)),
            summary=(
                f"Checked {len(references)} reference(s) in {self._metadata.display_name} "
                f"({len(issues)} issue(s))."
            ),
        )

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_unsw_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_unsw_references(text)
