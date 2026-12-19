"""Two-pass StylePlugin protocol, audit/detection context models, and base helper for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Final, Protocol, runtime_checkable

from camp_cite.coerce import normalize_source_type
from camp_cite.model import (
    CheckIssue,
    CheckReport,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    SourceType,
    StyleMetadata,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._parse_common import (
    parse_reference_author_slot,
    strip_sort_prefix,
    strip_trailing_bracket_qual,
)

_EMBEDDED_YEAR_SIMPLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)(?:1[5-9]\d{2}|20\d{2})(?!\d)"
)
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s*+[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_TRAILING_COURT_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\([^()]{2,80}\b(1[5-9]\d{2}|20\d{2})[a-z]?\s*+\)\.?$"
)
_CASE_V_RE: Final[re.Pattern[str]] = re.compile(r"\bv\.?\s++[A-Z]")


# ---------------------------------------------------------------------------
# Shared Immutable Context / Input Models for Polymorphic Style Hooks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReferenceAuthorYearSplit:
    """Result of splitting a raw reference-list line into author/title slot, year, and remainder."""

    author_slot: str
    year_raw: str
    after_date: str
    has_paren_year: bool = False
    has_unparen_year: bool = False
    is_title_led_film: bool = False
    alt_year_raws: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedReferenceInfo:
    """Parsed structural view of a raw reference-list line passed to plugin sort/check hooks."""

    index: int
    raw: str
    author_slot: str
    after_date: str
    lead_key: str
    org_acronym: str
    year_raw: str
    year_norm: str
    date_status: str  # "dated" | "no_date" | "in_press"
    date_year_int: int | None
    has_italics: bool
    location: str
    is_corporate_author: bool = False
    has_paren_year: bool = False
    has_unparen_year: bool = False
    is_title_led_film: bool = False
    alt_year_norms: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExtractedCitationInfo:
    """One extracted in-text citation passed to a plugin's ``check_in_text_citation`` hook."""

    raw: str
    form: str  # "parenthetical" | "narrative"
    author_text: str
    lead_key: str
    year_norm: str
    year_raw: str
    locator_raw: str
    location: str
    is_secondary: bool = False
    secondary_connector: str = ""
    is_collapsed_continuation: bool = False
    has_author_year_comma: bool = False
    etal_italic: bool | None = None


@dataclass(frozen=True)
class InTextCheckContext:
    """Document-level reference context supplied to ``check_in_text_citation``."""

    colliding_lead_years: frozenset[tuple[str, str]] = frozenset()
    org_ref_keys: frozenset[str] = frozenset()
    title_led_film_keys: frozenset[str] = frozenset()
    ref_author_counts: Mapping[tuple[str, str], int] = MappingProxyType({})


@dataclass(frozen=True)
class DetectionReferenceLine:
    """Pre-scanned reference-line cues supplied to ``score_style_detection``."""

    raw: str
    has_paren_date: bool = False
    has_unparen_date: bool = False
    paren_date_token: str = ""
    author_slot: str = ""
    is_legal_reporter: bool = False


@dataclass(frozen=True)
class StyleDetectionSignals:
    """Style-neutral document cues supplied to each convertible plugin's ``score_style_detection``."""

    cit_amp: int = 0
    cit_and: int = 0
    narrative_amp: int = 0
    cit_as_cited_in: int = 0
    cit_cited_in: int = 0
    cit_no_date: int = 0
    cit_nd: int = 0
    cit_no_comma: int = 0
    cit_with_comma: int = 0
    cit_no_comma_case_count: int = 0
    jurisdiction_tails: tuple[str, ...] = ()
    total_author_year_cits: int = 0
    body_texts: tuple[str, ...] = ()
    reference_lines: tuple[str, ...] = ()
    parsed_ref_lines: tuple[DetectionReferenceLine, ...] = ()


@dataclass(frozen=True)
class StyleDetectionScore:
    """Per-plugin compatibility and evidence score returned by ``score_style_detection``."""

    body_compatible: bool = True
    body_score: int = 0
    has_body_signal: bool = False
    exclusive_body: bool = False
    ref_strong: int = 0
    ref_soft: int = 0


# ---------------------------------------------------------------------------
# StylePlugin Protocol & BaseStylePlugin Defaults
# ---------------------------------------------------------------------------


@runtime_checkable
class StylePlugin(Protocol):
    """Two-pass document compiler and polymorphic audit/detection contract for referencing styles."""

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

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]: ...

    def split_reference_author_year(self, raw: str) -> ReferenceAuthorYearSplit | None: ...

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]: ...

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]: ...

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]: ...

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool: ...

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]: ...

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore: ...

    def prepare_converted_card(
        self,
        card: SourceCard,
        *,
        has_elided_authors: bool = False,
    ) -> SourceCard: ...

    def format_ambiguous_et_al_message(
        self,
        raw_citation: str,
        *,
        location: str,
        target_style: StyleMetadata,
    ) -> str: ...

    def elided_author_source_label(self) -> str: ...

    def check_conversion_warnings(
        self,
        card: SourceCard,
        *,
        source_style: StyleMetadata,
        has_elided_authors: bool = False,
        elided_source_label: str = "",
    ) -> tuple[tuple[CheckIssue, ...], tuple[str, ...]]: ...

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]: ...

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]: ...


class BaseStylePlugin:
    """Base class providing sensible style-neutral defaults for all ``StylePlugin`` hooks."""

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

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        """Override when this style treats a specific card (e.g. film/AV) as title-led without authors."""
        del card
        return False

    def _is_legal_citation_optional(self, card: SourceCard) -> bool:
        """Override when this style treats a legal card as complete without ``legal_citation``."""
        del card
        return False

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return style-neutral ``(missing_field_names, before_you_submit_items)`` for ``card``.

        Subclasses override to add handbook-specific field requirements (such as city of
        publication, accessed dates, or fallback template notices).
        """
        missing: list[str] = []
        checklist: list[str] = []
        label = card.source_id
        stype = normalize_source_type(card.source_type)

        if card.retracted:
            notice = f" (notice DOI: {card.retraction_doi})" if card.retraction_doi else ""
            checklist.append(
                f"{label}: This work is flagged as retracted{notice} — verify whether it should be cited."
            )

        if was_bare_offline:
            checklist.append(
                f"{label}: Generated offline from an identifier/title only — supply full bibliographic details or enable online lookup."
            )

        is_legal = stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
        has_creator = bool(
            card.authors
            or card.editors
            or (
                stype == SourceType.AUDIOVISUAL and (card.other_contributors or card.handle.strip())
            )
            or (stype == SourceType.SOCIAL_MEDIA and card.handle.strip())
        )
        if not is_legal and not self._is_title_led_without_author(card) and not has_creator:
            missing.append("authors")
            if stype in {SourceType.WEBPAGE, SourceType.NEWS_ARTICLE, SourceType.SOCIAL_MEDIA}:
                checklist.append(
                    f"{label}: No author or organisation provided — confirm whether an author or organisation should be credited."
                )
            else:
                checklist.append(
                    f"{label}: Missing author or organisation name — add the author(s) before submitting."
                )

        has_embedded_legal_year = is_legal and (
            bool(card.legal_citation.strip()) or bool(_EMBEDDED_YEAR_SIMPLE_RE.search(card.title))
        )
        has_conf_date = (
            stype == SourceType.CONFERENCE_PAPER
            and card.conference_date is not None
            and card.conference_date.year is not None
        )
        if (
            not has_embedded_legal_year
            and not has_conf_date
            and (
                card.published_date is None
                or (card.published_date.status == "no_date" and not ignore_explicit_no_date)
            )
        ):
            missing.append("year")
            checklist.append(
                f"{label}: Missing publication year — confirm the date or verify that 'no date' / 'n.d.' is intended."
            )

        if not card.title.strip() and not (is_legal and card.legal_citation.strip()):
            missing.append("title")
            checklist.append(f"{label}: Missing title — add the full title of the work.")

        if stype == SourceType.JOURNAL_ARTICLE:
            if not card.container_title.strip():
                missing.append("journal")
                checklist.append(f"{label}: Missing journal name.")
            is_unpublished_status = (
                card.published_date is not None
                and card.published_date.status
                in {
                    "in_press",
                    "forthcoming",
                    "advance_online",
                }
            )
            if not card.volume.strip() and not card.doi.strip() and not is_unpublished_status:
                missing.append("volume")
                checklist.append(
                    f"{label}: Missing volume/pages or DOI — check the published article details."
                )
        elif stype == SourceType.BOOK:
            if not card.publisher.strip():
                missing.append("publisher")
                checklist.append(f"{label}: Missing publisher name.")
        elif stype == SourceType.BOOK_CHAPTER:
            if not card.container_title.strip():
                missing.append("book_title")
                checklist.append(f"{label}: Missing edited book title for this book chapter.")
            if not card.editors:
                missing.append("editors")
                checklist.append(f"{label}: Missing book editor(s) for this chapter.")
            if not card.pages.strip():
                missing.append("pages")
                checklist.append(f"{label}: Missing chapter page range.")
            if not card.publisher.strip():
                missing.append("publisher")
                checklist.append(f"{label}: Missing publisher name.")
        elif stype == SourceType.SOCIAL_MEDIA:
            if not card.url.strip() and not card.doi.strip():
                missing.append("url")
                checklist.append(
                    f"{label}: Missing URL for social media post — unarchived/ephemeral posts without a recoverable URL are generally treated as in-text personal communications rather than reference-list entries."
                )
        elif is_legal:
            if not card.legal_citation.strip() and not self._is_legal_citation_optional(card):
                missing.append("legal_citation")
                checklist.append(
                    f"{label}: Missing official statutory, neutral, reporter, or docket citation ('legal_citation') — verify against the primary legal source."
                )
        elif stype == SourceType.THESIS:
            if not card.institution.strip() and not card.publisher.strip():
                missing.append("institution")
                checklist.append(f"{label}: Missing awarding university/institution.")

        return tuple(missing), tuple(checklist)

    def split_reference_author_year(self, raw: str) -> ReferenceAuthorYearSplit | None:
        """Split a raw reference line on a standard parenthesized ``(YYYY)`` date slot."""
        paren_m = _REF_DATE_PAREN_RE.search(raw)
        if paren_m is None:
            return None
        author_slot = raw[: paren_m.start()].strip(" .,")
        after_date = raw[paren_m.end() :].lstrip(" .")
        year_raw = paren_m.group(1)
        alt_years: list[str] = []
        # For legal cases with both an earlier docket year and a trailing court/decision year,
        # prefer the trailing decision year and retain the docket year as an alternate.
        if _CASE_V_RE.search(author_slot):
            trail_m = _TRAILING_COURT_YEAR_RE.search(raw)
            if trail_m is not None:
                trail_yr = trail_m.group(1)
                if trail_yr and trail_yr.casefold() != year_raw.strip().casefold():
                    if year_raw.strip():
                        alt_years.append(year_raw.strip())
                    year_raw = trail_yr
        return ReferenceAuthorYearSplit(
            author_slot=author_slot,
            year_raw=year_raw,
            after_date=after_date,
            has_paren_year=True,
            has_unparen_year=False,
            alt_year_raws=tuple(alt_years),
        )

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        """Return a style-neutral alphabetical author sort key for a raw reference author slot."""
        cleaned_slot = strip_trailing_bracket_qual(author_slot).strip()
        is_handle_or_quoted = cleaned_slot.startswith(
            ("@", "'", "\u2018")
        ) or cleaned_slot.casefold().startswith(("u/", "r/"))
        contribs, _is_ed, _has_et_al, _warns = (
            ((), False, False, ())
            if is_handle_or_quoted
            else parse_reference_author_slot(cleaned_slot)
        )
        if contribs:
            return tuple(
                (fold_sort_text(strip_sort_prefix(c.literal or c.family)), "")
                if c.is_organisation
                else (fold_sort_text(strip_sort_prefix(c.family)), fold_sort_text(c.given))
                for c in contribs
            )
        return ((fold_sort_text(strip_sort_prefix(cleaned_slot)), ""),)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        """Return the style's alphabetical-order sort tuple for one parsed reference entry."""
        if ref.date_status == "dated" and ref.date_year_int is not None:
            date_key: tuple[int, int, str] = (0, ref.date_year_int, ref.year_norm)
        else:
            date_key = (1, 0, ref.year_norm)
        return (
            self.reference_sort_author_key(ref.author_slot),
            date_key,
            fold_sort_text(ref.after_date),
        )

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        """Return style-specific findings for one extracted in-text citation."""
        del citation, context
        return ()

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        """True when ``ref`` is legitimately roman-only (no italics required) in this style."""
        del ref
        return False

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        """Return style-specific findings for one parsed reference-list entry."""
        del ref, from_docx
        return ()

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        """Score how well a document's signals match this style during ``convert(source_style='auto')``."""
        del signals
        return StyleDetectionScore()

    def prepare_converted_card(
        self,
        card: SourceCard,
        *,
        has_elided_authors: bool = False,
    ) -> SourceCard:
        """Adjust a parsed card before target-style rendering (e.g. collapsing elided author lists)."""
        if (
            has_elided_authors
            and not self.metadata.capabilities.supports_elided_authors
            and card.authors
        ):
            return replace(card, authors=card.authors[:1], has_et_al=True)
        return card

    def _conversion_et_al_label(self) -> str:
        """Concise handbook label used in ``ambiguous-et-al-expansion`` warnings."""
        return self.metadata.display_name

    def format_ambiguous_et_al_message(
        self,
        raw_citation: str,
        *,
        location: str,
        target_style: StyleMetadata,
    ) -> str:
        """Format the warning emitted when this source style's ``et al.`` cannot safely expand."""
        src_cutoff = self.metadata.capabilities.in_text_et_al_from
        tgt_cutoff = target_style.capabilities.in_text_et_al_from
        if src_cutoff > 0 and tgt_cutoff == src_cutoff + 1:
            count_clause = (
                f"the source has {src_cutoff} authors (list all {src_cutoff}) "
                f"or {tgt_cutoff}+ authors ('et al.')"
            )
        else:
            count_clause = f"the source has fewer than {tgt_cutoff} authors or {tgt_cutoff}+ authors ('et al.')"
        label = self._conversion_et_al_label()
        return (
            f"Left {raw_citation} untouched at {location}: {label} 'et al.' cannot be "
            f"safely expanded to {target_style.display_name} without knowing whether "
            f"{count_clause}."
        )

    def elided_author_source_label(self) -> str:
        """Concise handbook label used when this source style's references elide middle authors."""
        return self.metadata.display_name

    def check_conversion_warnings(
        self,
        card: SourceCard,
        *,
        source_style: StyleMetadata,
        has_elided_authors: bool = False,
        elided_source_label: str = "",
    ) -> tuple[tuple[CheckIssue, ...], tuple[str, ...]]:
        """Return ``(issues, before_you_submit_notes)`` for style-pair conversion caveats."""
        issues: list[CheckIssue] = []
        notes: list[str] = []
        target_name = self.metadata.display_name

        if has_elided_authors and not self.metadata.capabilities.supports_elided_authors:
            src_label = elided_source_label or source_style.display_name
            elided_msg = (
                f"{card.source_id}: Source {src_label} reference elides middle authors "
                f"('...' / '. . .') which cannot be reconstructed offline for {target_name}."
            )
            notes.append(elided_msg)
            issues.append(
                CheckIssue(
                    code="elided-author-list",
                    severity="warning",
                    message=elided_msg,
                    location=f"Reference {card.source_id}",
                    source_id=card.source_id,
                    suggestion="Verify whether all authors should be restored from the original publication or kept as 'et al.'.",
                )
            )

        if (
            not self.metadata.capabilities.supports_original_date
            and card.original_date is not None
            and (card.original_date.year is not None or card.original_date.raw.strip())
        ):
            orig = card.original_date
            if orig.year is not None:
                prefix = "ca. " if orig.circa else ""
                orig_label = (
                    f"{prefix}{orig.year}\u2013{orig.end_year}"
                    if orig.end_year is not None and orig.end_year != orig.year
                    else f"{prefix}{orig.year}"
                )
            else:
                orig_label = orig.raw.strip()
            orig_msg = (
                f"{card.source_id}: Original publication date ({orig_label}) is not "
                f"rendered in {target_name} — verify whether the original work "
                "date should be noted manually."
            )
            notes.append(orig_msg)
            issues.append(
                CheckIssue(
                    code="original-date-omitted",
                    severity="warning",
                    message=orig_msg,
                    location=f"Reference {card.source_id}",
                    source_id=card.source_id,
                    suggestion="Note the original publication date manually if required by your brief.",
                )
            )

        return tuple(issues), tuple(notes)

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
