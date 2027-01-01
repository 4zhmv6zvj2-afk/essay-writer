"""Frozen view-model dataclasses and protocols for the Sources & Citations view."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from essay_ui._model_helpers import dataclass_to_dict
from essay_ui._sources_card_codec import (
    SourceCitationDiagnostic,
    SourceManualCitation,
)

SOURCES_VIEW_SCHEMA_VERSION: Final[int] = 1

SourceStatus = Literal["cited", "planned", "unused"]
SourceVerificationStatus = Literal[
    "reviewed_supported",
    "review_no_flags",
    "review_flagged",
    "review_outdated",
    "unreviewed",
]


class SupportsToDict(Protocol):
    """Duck-typed protocol for IR models exposing ``to_dict()``."""

    def to_dict(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class EssayProjectOption:
    essay_id: str
    module: str
    title: str
    phase: str
    version_archived: bool
    status_label: str
    read_only: bool
    version_archived_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourceUsageClaim:
    claim_id: str
    section_id: str
    section_heading: str
    rhetorical_move: str
    claim_text: str
    page: str | None
    quote_or_fact: str

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourceUsageSection:
    section_id: str
    heading: str
    pages: tuple[str, ...]
    citation_count: int

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourceDraftCitation:
    section_id: str
    section_heading: str
    sentence_id: str | None
    text: str
    page: str | None
    kind: Literal["sentence", "visual"] = "sentence"
    backing_quote: str = ""
    backing_page: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourceReviewNote:
    section_id: str
    sentence_id: str | None
    severity: str
    essay_claim: str
    source_says: str
    suggested_fix: str

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourceDecisionVerdicts:
    supported: int = 0
    overclaims: int = 0
    contradicted: int = 0
    not_addressed: int = 0
    uncertain: int = 0

    @property
    def total(self) -> int:
        return (
            self.supported
            + self.overclaims
            + self.contradicted
            + self.not_addressed
            + self.uncertain
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "supported": self.supported,
            "overclaims": self.overclaims,
            "contradicted": self.contradicted,
            "not_addressed": self.not_addressed,
            "uncertain": self.uncertain,
            "total": self.total,
        }


@dataclass(frozen=True)
class SourceCardView:
    source_id: str
    status: SourceStatus
    retracted: bool
    missing_pdf: bool
    pdf_file_uri: str | None
    title: str
    authors: tuple[str, ...]
    year: str
    short_citation: str
    doi: str | None
    journal: str | None
    locator: str
    formatted_reference: str
    key_findings: tuple[str, ...]
    planned_claims: tuple[SourceUsageClaim, ...]
    draft_sections: tuple[SourceUsageSection, ...]
    review_notes: tuple[SourceReviewNote, ...]
    quotes: tuple[str, ...]
    printed_pages: tuple[str, ...]
    draft_citations: tuple[SourceDraftCitation, ...] = ()
    verification_status: SourceVerificationStatus | None = None
    decision_verdicts: SourceDecisionVerdicts | None = None
    translated_title: str = ""
    summary_localized: str = ""
    pdf_page_index_map: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
    pdf_total_pages: int | None = None
    title_casing: str = "raw"
    title_casing_advisories: tuple[str, ...] = ()
    citation_style_id: str = ""
    citation_section_rule_id: str = ""
    citation_verdict: str = ""
    source_origin: str = ""
    missing_fields: tuple[str, ...] = ()
    citation_diagnostics: tuple[SourceCitationDiagnostic, ...] = ()
    manual_citation: SourceManualCitation | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class SourcesCounts:
    total: int
    cited: int
    planned: int
    unused: int
    retracted: int
    missing_pdf: int

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DecisionAuditLane:
    stage: str
    provider: str
    model: str
    prompt_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DecisionAuditSummary:
    lanes: tuple[DecisionAuditLane, ...] = ()
    fallback_hop_count: int = 0
    fallback_to_local_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)
