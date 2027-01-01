"""Immutable core data models and callback protocols for Camp Cite."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, Protocol, runtime_checkable

CitationForm = Literal["parenthetical", "narrative", "note"]
CitationPlacement = Literal["inline", "after_punctuation", "footnote"]
DateStatus = Literal["published", "in_press", "forthcoming", "advance_online", "no_date"]
HeadingAlignment = Literal["left", "center", "right"]
PaperSize = Literal["a4", "letter"]
TableStyle = Literal["academic_rules", "grid"]
IssueSeverity = Literal["error", "warning", "info"]
LocatorKind = Literal[
    "page",
    "page_range",
    "paragraph",
    "chapter",
    "section",
    "figure",
    "table",
    "line",
    "timestamp",
    "statute_section",
    "other",
]
StyleFamily = Literal["author_date", "numeric", "note"]
TitleCasing = Literal["raw", "sentence", "title"]
SourceOrigin = Literal["crossref", "openalex", "pdf", "user_entered", "unverified"]
Verdict = Literal["ready", "needs_input", "refused"]
ParseConfidence = Literal["high", "medium", "low"] | float


class SourceType(StrEnum):
    """Canonical bibliographic source types (all 17 official-handbook templates)."""

    JOURNAL_ARTICLE = "journal_article"
    BOOK = "book"
    BOOK_CHAPTER = "book_chapter"
    REPORT = "report"
    THESIS = "thesis"
    WEBPAGE = "webpage"
    NEWS_ARTICLE = "news_article"
    PREPRINT = "preprint"
    OTHER = "other"
    CONFERENCE_PAPER = "conference_paper"
    DATASET = "dataset"
    SOFTWARE = "software"
    SOCIAL_MEDIA = "social_media"
    LEGISLATION = "legislation"
    CASE_LAW = "case_law"
    STANDARD = "standard"
    AUDIOVISUAL = "audiovisual"


class FieldProvenance(StrEnum):
    """Origin of a bibliographic field value on a SourceCard."""

    PDF = "pdf"
    CROSSREF = "crossref"
    OPENALEX = "openalex"
    PARSED_REFERENCE = "parsed_reference"
    USER_SUPPLIED = "user_supplied"
    INFERRED = "inferred"


def _freeze_mapping(raw: Mapping[Any, Any]) -> Mapping[Any, Any]:
    if isinstance(raw, MappingProxyType):
        return raw
    return MappingProxyType(dict(raw))


@dataclass(frozen=True)
class TextRun:
    """One formatted text span in a rendered citation or bibliography entry."""

    text: str
    italic: bool = False
    bold: bool = False
    superscript: bool = False
    small_caps: bool = False


@dataclass(frozen=True)
class StyledText:
    """Sequence of styled text runs with plain-text convenience access."""

    runs: tuple[TextRun, ...] = ()

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)

    @classmethod
    def plain(cls, text: str) -> StyledText:
        if not text:
            return cls(())
        return cls((TextRun(text),))

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True)
class Locator:
    """Structured pinpoint locator inside a cited source."""

    kind: LocatorKind
    value: str
    end_value: str | None = None
    raw: str = ""


@dataclass(frozen=True)
class SecondaryRef:
    """Primary work referenced indirectly through a secondary source ('cited in')."""

    author: str
    year: str = ""
    locator: Locator | None = None
    title: str = ""


@dataclass(frozen=True)
class CitationItem:
    """One cited work inside a citation cluster."""

    source_id: str
    locator: Locator | None = None
    prefix: str = ""
    suffix: str = ""
    secondary_of: SecondaryRef | None = None


@dataclass(frozen=True)
class CitationCluster:
    """One in-text or footnote citation occurrence containing one or more cited items."""

    occurrence_id: str
    form: CitationForm
    items: tuple[CitationItem, ...]
    position_index: int = 0
    suppress_author: bool = False
    suppress_date: bool = False


@dataclass(frozen=True)
class Contributor:
    """Structured person or organisation contributor."""

    family: str = ""
    given: str = ""
    non_dropping_particle: str = ""
    dropping_particle: str = ""
    suffix: str = ""
    literal: str = ""
    is_organisation: bool = False
    organisation_abbreviation: str | None = None
    parent_organisation: str | None = None
    is_mononym: bool = False
    static_ordering: bool = False
    role: str = "author"


@dataclass(frozen=True)
class PartialDate:
    """Status-aware calendar date or date range."""

    year: int | None = None
    month: int | None = None
    day: int | None = None
    end_year: int | None = None
    end_month: int | None = None
    end_day: int | None = None
    season: str | None = None
    status: DateStatus = "published"
    circa: bool = False
    raw: str = ""


@dataclass(frozen=True)
class SourceCard:
    """Universal, style-neutral bibliographic record ('Collect Rich Once, Convert Freely')."""

    source_id: str
    source_type: SourceType | str = SourceType.OTHER
    raw_source_type: str = ""
    language: str = ""
    # Structured contributors
    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()
    translators: tuple[Contributor, ...] = ()
    other_contributors: tuple[Contributor, ...] = ()
    has_et_al: bool = False
    # Status-aware dates
    published_date: PartialDate | None = None
    accessed_date: PartialDate | None = None
    original_date: PartialDate | None = None
    is_dynamic_web: bool = False
    # Titles & casing protection
    title: str = ""
    subtitle: str = ""
    original_title: str = ""
    short_title: str = ""
    container_title: str = ""
    container_title_short: str = ""
    container_title_short_scheme: str = ""
    collection_title: str = ""
    volume_title: str = ""
    title_casing: TitleCasing = "raw"
    # Publication & container metadata
    volume: str = ""
    issue: str = ""
    supplement: str = ""
    pages: str = ""
    article_number: str = ""
    edition: str = ""
    publisher: str = ""
    publisher_place: str = ""
    institution: str = ""
    genre: str = ""
    report_number: str = ""
    version: str = ""
    archive: str = ""
    archive_id: str = ""
    conference_name: str = ""
    conference_location: str = ""
    conference_date: PartialDate | None = None
    # Extended handbook metadata (social media, audiovisual, legal, standards)
    handle: str = ""
    descriptors: tuple[str, ...] = ()
    translated_title: str = ""
    part_label: str = ""
    jurisdiction: str = ""
    legal_citation: str = ""
    court: str = ""
    ctr_section: str = ""
    original_language: str = ""
    reprint_note: str = ""
    medium: str = ""
    recipient: str = ""
    description: str = ""
    in_text_only: bool = False
    # Identifiers & retraction
    doi: str = ""
    url: str = ""
    isbn: str = ""
    issn: str = ""
    pmid: str = ""
    pmcid: str = ""
    arxiv_id: str = ""
    retracted: bool = False
    retraction_doi: str | None = None
    # Provenance & extensibility
    source_origin: SourceOrigin | Literal[""] = ""
    field_provenance: Mapping[str, FieldProvenance | str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    extra: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        raw_descriptors: object = self.descriptors
        if not isinstance(raw_descriptors, tuple):
            object.__setattr__(self, "descriptors", tuple(self.descriptors))
        object.__setattr__(self, "field_provenance", _freeze_mapping(self.field_provenance))
        object.__setattr__(self, "extra", _freeze_mapping(self.extra))


@dataclass(frozen=True)
class StyleCapabilities:
    """Feature flags advertised by a StylePlugin."""

    supports_parse: bool = False
    supports_check: bool = False
    supports_convert: bool = False
    supports_secondary_citations: bool = True
    supports_disambiguation_letters: bool = True
    supports_group_abbreviations: bool = False
    supports_original_date: bool = False
    supports_elided_authors: bool = False
    in_text_et_al_from: int = 0


@dataclass(frozen=True)
class BibliographyLayout:
    """Fallback References layout used only when an assignment brief is silent."""

    heading_alignment: HeadingAlignment = "left"
    heading_bold: bool = True
    line_spacing: float = 1.5
    page_break_before: bool = False
    hanging_indent_inches: float = 0.5
    space_after_pt: float = 6.0


@dataclass(frozen=True)
class DocumentLayout:
    """Fallback Word document layout used only when an assignment brief is silent."""

    paper_size: PaperSize = "a4"
    margin_cm: float = 2.54
    line_spacing: float = 1.5
    font_name: str = "Arial"
    body_pt: int = 12
    heading_sizes_pt: tuple[int, int, int] = (14, 13, 12)
    heading_alignments: tuple[HeadingAlignment, HeadingAlignment, HeadingAlignment] = (
        "left",
        "left",
        "left",
    )
    heading_italics: tuple[bool, bool, bool] = (False, False, True)
    table_style: TableStyle = "academic_rules"


@dataclass(frozen=True)
class StyleMetadata:
    """Identity, handbook display name, and layout defaults for a style plugin."""

    style_id: str
    display_name: str
    family: StyleFamily
    aliases: tuple[str, ...] = ()
    default_heading: str = "References"
    bibliography_layout: BibliographyLayout = field(default_factory=BibliographyLayout)
    document_layout: DocumentLayout = field(default_factory=DocumentLayout)
    capabilities: StyleCapabilities = field(default_factory=StyleCapabilities)
    edition: str = ""
    source: str = ""


@dataclass(frozen=True)
class DocumentCitationPlan:
    """Pass 1 output carrying document-wide disambiguation, numbering, note state, and ordering."""

    style_id: str
    cards: Mapping[str, SourceCard]
    bibliography_order: tuple[str, ...] = ()
    year_suffixes: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    author_initial_disambiguation: frozenset[str] = frozenset()
    appearance_numbers: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
    group_first_mention: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    cluster_note_state: Mapping[str, Mapping[str, Any]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    extra: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "cards", _freeze_mapping(self.cards))
        object.__setattr__(self, "year_suffixes", _freeze_mapping(self.year_suffixes))
        object.__setattr__(self, "appearance_numbers", _freeze_mapping(self.appearance_numbers))
        object.__setattr__(self, "group_first_mention", _freeze_mapping(self.group_first_mention))
        frozen_notes = {
            key: _freeze_mapping(value) for key, value in self.cluster_note_state.items()
        }
        object.__setattr__(self, "cluster_note_state", _freeze_mapping(frozen_notes))
        object.__setattr__(self, "extra", _freeze_mapping(self.extra))


@dataclass(frozen=True)
class RenderedCitation:
    """Pass 2 rendered output for one CitationCluster."""

    inline_runs: tuple[TextRun, ...]
    note_runs: tuple[TextRun, ...] = ()
    placement: CitationPlacement = "inline"
    replaces_sentence_author: bool = False

    @property
    def inline_text(self) -> str:
        return "".join(run.text for run in self.inline_runs)

    @property
    def note_text(self) -> str:
        return "".join(run.text for run in self.note_runs)


@dataclass(frozen=True)
class ReferenceEntry:
    """One sorted, disambiguated bibliography entry produced by a StylePlugin."""

    source_id: str
    text: str
    runs: tuple[TextRun, ...]
    year_display: str = ""
    label: str = ""


@dataclass(frozen=True)
class ParseCandidate:
    """Structured candidate returned by style citation/reference parsers (never blindly trusted)."""

    raw_text: str
    kind: Literal["citation", "reference"]
    confidence: ParseConfidence
    start: int = 0
    end: int = 0
    card: SourceCard | None = None
    cluster: CitationCluster | None = None
    warnings: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "extra", _freeze_mapping(self.extra))


@dataclass(frozen=True)
class CheckCoverage:
    """Explicit report of what parts of a document were scanned vs. skipped."""

    body_paragraphs_scanned: int = 0
    tables_scanned: int = 0
    references_scanned: int = 0
    footnotes_scanned: int = 0
    text_boxes_skipped: int = 0
    citation_manager_fields_detected: int = 0
    pdf_page_checks_run: bool = False
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckIssue:
    """One formatting, completeness, or verification finding."""

    code: str
    severity: IssueSeverity
    message: str
    location: str = ""
    source_id: str = ""
    suggestion: str = ""


@dataclass(frozen=True)
class CheckReport:
    """Structured outcome of checking a draft or reference list."""

    style_id: str
    verdict: Verdict
    issues: tuple[CheckIssue, ...] = ()
    coverage: CheckCoverage = field(default_factory=CheckCoverage)
    summary: str = ""


@dataclass(frozen=True)
class ConvertReport:
    """Structured outcome of converting citations and references between styles."""

    source_style_id: str
    target_style_id: str
    verdict: Verdict
    prose_words_changed: int = 0
    citations_converted: int = 0
    citations_unchanged_for_review: int = 0
    references_converted: int = 0
    references_unchanged_for_review: int = 0
    fields_enriched_online: int = 0
    citations_updated: int = 0
    items_left_unchanged: int = 0
    issues: tuple[CheckIssue, ...] = ()
    coverage: CheckCoverage = field(default_factory=CheckCoverage)
    before_you_submit: tuple[str, ...] = ()
    checklist: tuple[str, ...] = ()
    preview_examples: tuple[tuple[str, str], ...] = ()
    converted_text: str = ""
    output_docx: str = ""
    output_path: str = ""
    used_online_lookup: bool = False
    summary: str = ""


@runtime_checkable
class MetadataResolver(Protocol):
    """Optional injected resolver for DOI or bibliographic metadata lookups (offline by default)."""

    def resolve_doi(self, doi: str) -> SourceCard | None: ...

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]: ...


@runtime_checkable
class SourceVerifier(Protocol):
    """Optional injected verifier for external PDF/page/quote verification."""

    def verify_citation(
        self,
        card: SourceCard,
        locator: Locator | None = None,
        quote: str = "",
    ) -> tuple[CheckIssue, ...]: ...
