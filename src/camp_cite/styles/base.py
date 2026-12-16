"""Two-pass StylePlugin protocol and optional base helper for Camp Cite."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from camp_cite.model import (
    CheckReport,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleMetadata,
)


@runtime_checkable
class StylePlugin(Protocol):
    """Two-pass document compiler contract for author-date, numeric, and note styles."""

    @property
    def metadata(self) -> StyleMetadata: ...

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan: ...

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation: ...

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]: ...


class BaseStylePlugin:
    """Optional base class providing default capability-gated stubs for check/parse."""

    @property
    def metadata(self) -> StyleMetadata:  # pragma: no cover - abstract contract
        raise NotImplementedError

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:  # pragma: no cover - abstract contract
        raise NotImplementedError

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:  # pragma: no cover - abstract contract
        raise NotImplementedError

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:  # pragma: no cover - abstract contract
        raise NotImplementedError

    def check(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
        references: Sequence[str] = (),
    ) -> CheckReport:
        del cards, clusters, references
        raise NotImplementedError(
            f"Style {self.metadata.style_id!r} does not implement style-specific check()."
        )

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        del text
        raise NotImplementedError(
            f"Style {self.metadata.style_id!r} does not implement parse_citations()."
        )

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        del text
        raise NotImplementedError(
            f"Style {self.metadata.style_id!r} does not implement parse_references()."
        )
