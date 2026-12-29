"""Pure, zero-I/O versioned Intermediate Representation (IR) for essay-writer vNext.

Every model is an immutable frozen dataclass with strict runtime validation,
deterministic canonical JSON serialization, and SHA-256 content hashing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

import essay_writer.domain.ir_primitives as _p
from essay_writer.domain.ir_primitives import DEFAULT_REFERENCING_STYLE as DEFAULT_REFERENCING_STYLE
from essay_writer.domain.ir_primitives import MAX_CHART_ROWS as MAX_CHART_ROWS
from essay_writer.domain.ir_primitives import MAX_CHART_SERIES as MAX_CHART_SERIES
from essay_writer.domain.ir_primitives import MAX_CHART_TEXT_CHARS as MAX_CHART_TEXT_CHARS
from essay_writer.domain.ir_primitives import MAX_CHARTS_PER_DOC as MAX_CHARTS_PER_DOC
from essay_writer.domain.ir_primitives import SCHEMA_VERSION as SCHEMA_VERSION
from essay_writer.domain.ir_primitives import SOURCE_ID_RE as SOURCE_ID_RE
from essay_writer.domain.ir_primitives import ChartType as ChartType
from essay_writer.domain.ir_primitives import GateGroup as GateGroup
from essay_writer.domain.ir_primitives import GateSeverity as GateSeverity
from essay_writer.domain.ir_primitives import Genre as Genre
from essay_writer.domain.ir_primitives import ReferencingStyle as ReferencingStyle
from essay_writer.domain.ir_primitives import RevisionActor as RevisionActor
from essay_writer.domain.ir_primitives import RhetoricalMove as RhetoricalMove
from essay_writer.domain.ir_primitives import SeedKind as SeedKind
from essay_writer.domain.ir_primitives import SentenceOrigin as SentenceOrigin
from essay_writer.domain.ir_primitives import TicketStatus as TicketStatus
from essay_writer.domain.ir_primitives import VisualKind as VisualKind
from essay_writer.domain.ir_primitives import VoiceMode as VoiceMode
from essay_writer.domain.ir_primitives import WordBand as WordBand
from essay_writer.domain.ir_primitives import canonical_json as canonical_json
from essay_writer.domain.ir_primitives import content_sha256 as content_sha256
from essay_writer.domain.ir_primitives import is_valid_source_id as is_valid_source_id
from essay_writer.domain.ir_primitives import (
    normalize_referencing_style as normalize_referencing_style,
)
from essay_writer.domain.ir_primitives import parse_chart_numeric_cell as parse_chart_numeric_cell


@dataclass(frozen=True)
class CoverSpec(_p.IRModel):
    required_fields: tuple[str, ...]
    optional_fields: tuple[str, ...] = ()
    title_required: bool = True
    registration_required: bool = False
    layout_justified: bool = True
    anonymous_marking: bool = False
    field_values: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        req = _p.require_str_tuple(self.required_fields, "required_fields")
        opt = _p.require_str_tuple(self.optional_fields, "optional_fields")
        _p.require_bool(self.title_required, "title_required")
        _p.require_bool(self.registration_required, "registration_required")
        _p.require_bool(self.layout_justified, "layout_justified")
        _p.require_bool(self.anonymous_marking, "anonymous_marking")
        fv = _p.normalize_field_values(self.field_values, "field_values")
        object.__setattr__(self, "required_fields", req)
        object.__setattr__(self, "optional_fields", opt)
        object.__setattr__(self, "field_values", fv)

    def field_values_map(self) -> Mapping[str, str]:
        return MappingProxyType(dict(self.field_values))

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_fields": list(self.required_fields),
            "optional_fields": list(self.optional_fields),
            "title_required": self.title_required,
            "registration_required": self.registration_required,
            "layout_justified": self.layout_justified,
            "anonymous_marking": self.anonymous_marking,
            "field_values": {k: v for k, v in self.field_values},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CoverSpec:
        m = _p.require_mapping(data, "CoverSpec")
        return cls(
            required_fields=tuple(_p.require_key(m, "required_fields", "CoverSpec")),
            optional_fields=tuple(m.get("optional_fields", ())),
            title_required=m.get("title_required", True),
            registration_required=m.get("registration_required", False),
            layout_justified=m.get("layout_justified", True),
            anonymous_marking=m.get("anonymous_marking", False),
            field_values=_p.normalize_field_values(m.get("field_values", ()), "field_values"),
        )


@dataclass(frozen=True)
class RubricRow(_p.IRModel):
    criterion: str
    weight_percent: float
    top_band_description: str

    def __post_init__(self) -> None:
        _p.require_str(self.criterion, "criterion")
        weight = _p.require_float(
            self.weight_percent, "weight_percent", min_value=0.0, max_value=100.0
        )
        _p.require_str(self.top_band_description, "top_band_description", allow_empty=True)
        object.__setattr__(self, "weight_percent", weight)

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion": self.criterion,
            "weight_percent": self.weight_percent,
            "top_band_description": self.top_band_description,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RubricRow:
        m = _p.require_mapping(data, "RubricRow")
        return cls(
            criterion=_p.require_key(m, "criterion", "RubricRow"),
            weight_percent=_p.require_key(m, "weight_percent", "RubricRow"),
            top_band_description=_p.require_key(m, "top_band_description", "RubricRow"),
        )


@dataclass(frozen=True)
class AssignmentContract(_p.IRModel):
    brief_sha256: str
    rubric_sha256: str | None
    genre: Genre
    question: str
    word_band: WordBand
    cover_spec: CoverSpec
    required_headings: tuple[str, ...]
    rubric_criteria: tuple[RubricRow, ...]
    gather_floor: int
    schema_version: int = SCHEMA_VERSION
    referencing_style: ReferencingStyle = DEFAULT_REFERENCING_STYLE
    question_localized: str = ""
    title_localized: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.brief_sha256, "brief_sha256")
        _p.require_optional_str(self.rubric_sha256, "rubric_sha256", allow_empty=False)
        _p.require_enum(self.genre, _p.VALID_GENRES, "genre")
        _p.require_str(self.question, "question")
        _p.require_str(self.question_localized, "question_localized", allow_empty=True)
        _p.require_str(self.title_localized, "title_localized", allow_empty=True)
        if not isinstance(self.word_band, WordBand):
            raise TypeError(f"word_band must be WordBand, got {type(self.word_band).__name__}")
        if not isinstance(self.cover_spec, CoverSpec):
            raise TypeError(f"cover_spec must be CoverSpec, got {type(self.cover_spec).__name__}")
        headings = _p.require_str_tuple(self.required_headings, "required_headings")
        criteria = _p.require_typed_tuple(self.rubric_criteria, RubricRow, "rubric_criteria")
        _p.require_int(self.gather_floor, "gather_floor", min_value=1)
        version = _p.require_int(self.schema_version, "schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {SCHEMA_VERSION}, got {version}")
        style = normalize_referencing_style(self.referencing_style)
        object.__setattr__(self, "required_headings", headings)
        object.__setattr__(self, "rubric_criteria", criteria)
        object.__setattr__(self, "referencing_style", style)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "brief_sha256": self.brief_sha256,
            "rubric_sha256": self.rubric_sha256,
            "genre": self.genre,
            "question": self.question,
            "word_band": self.word_band.to_dict(),
            "cover_spec": self.cover_spec.to_dict(),
            "required_headings": list(self.required_headings),
            "rubric_criteria": [row.to_dict() for row in self.rubric_criteria],
            "gather_floor": self.gather_floor,
        }
        if self.referencing_style != DEFAULT_REFERENCING_STYLE:
            payload["referencing_style"] = self.referencing_style
        if self.question_localized:
            payload["question_localized"] = self.question_localized
        if self.title_localized:
            payload["title_localized"] = self.title_localized
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AssignmentContract:
        m = _p.require_mapping(data, "AssignmentContract")
        raw_criteria = _p.require_sequence(
            _p.require_key(m, "rubric_criteria", "AssignmentContract"), "rubric_criteria"
        )
        raw_style = m.get("referencing_style")
        ref_style: ReferencingStyle = (
            DEFAULT_REFERENCING_STYLE
            if raw_style is None
            else normalize_referencing_style(raw_style)
        )
        return cls(
            brief_sha256=_p.require_key(m, "brief_sha256", "AssignmentContract"),
            rubric_sha256=m.get("rubric_sha256"),
            genre=_p.require_key(m, "genre", "AssignmentContract"),
            question=_p.require_key(m, "question", "AssignmentContract"),
            word_band=WordBand.from_dict(_p.require_key(m, "word_band", "AssignmentContract")),
            cover_spec=CoverSpec.from_dict(_p.require_key(m, "cover_spec", "AssignmentContract")),
            required_headings=tuple(_p.require_key(m, "required_headings", "AssignmentContract")),
            rubric_criteria=tuple(RubricRow.from_dict(row) for row in raw_criteria),
            gather_floor=_p.require_key(m, "gather_floor", "AssignmentContract"),
            schema_version=m.get("schema_version", SCHEMA_VERSION),
            referencing_style=ref_style,
            question_localized=(
                "" if m.get("question_localized") is None else m.get("question_localized", "")
            ),
            title_localized=(
                "" if m.get("title_localized") is None else m.get("title_localized", "")
            ),
        )


@dataclass(frozen=True)
class StylometricProfile(_p.IRModel):
    mode: VoiceMode
    sample_hashes: tuple[str, ...]
    sentence_len_mean: float
    sentence_len_std: float
    clause_depth_mean: float
    nominalization_rate: float
    discourse_marker_rate: float
    passive_voice_ratio: float
    integral_citation_ratio: float
    long_word_rate: float
    scrubbed_excerpts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _p.require_enum(self.mode, _p.VALID_VOICE_MODES, "mode")
        hashes = _p.require_str_tuple(self.sample_hashes, "sample_hashes")
        excerpts = _p.require_str_tuple(
            self.scrubbed_excerpts, "scrubbed_excerpts", allow_empty_items=True
        )
        slm = _p.require_float(self.sentence_len_mean, "sentence_len_mean", min_value=0.0)
        sls = _p.require_float(self.sentence_len_std, "sentence_len_std", min_value=0.0)
        cdm = _p.require_float(self.clause_depth_mean, "clause_depth_mean", min_value=0.0)
        nom = _p.require_float(self.nominalization_rate, "nominalization_rate", min_value=0.0)
        dmr = _p.require_float(self.discourse_marker_rate, "discourse_marker_rate", min_value=0.0)
        pvr = _p.require_float(
            self.passive_voice_ratio, "passive_voice_ratio", min_value=0.0, max_value=1.0
        )
        icr = _p.require_float(
            self.integral_citation_ratio, "integral_citation_ratio", min_value=0.0, max_value=1.0
        )
        lwr = _p.require_float(
            self.long_word_rate, "long_word_rate", min_value=0.0, max_value=100.0
        )
        object.__setattr__(self, "sample_hashes", hashes)
        object.__setattr__(self, "scrubbed_excerpts", excerpts)
        object.__setattr__(self, "sentence_len_mean", slm)
        object.__setattr__(self, "sentence_len_std", sls)
        object.__setattr__(self, "clause_depth_mean", cdm)
        object.__setattr__(self, "nominalization_rate", nom)
        object.__setattr__(self, "discourse_marker_rate", dmr)
        object.__setattr__(self, "passive_voice_ratio", pvr)
        object.__setattr__(self, "integral_citation_ratio", icr)
        object.__setattr__(self, "long_word_rate", lwr)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "sample_hashes": list(self.sample_hashes),
            "sentence_len_mean": self.sentence_len_mean,
            "sentence_len_std": self.sentence_len_std,
            "clause_depth_mean": self.clause_depth_mean,
            "nominalization_rate": self.nominalization_rate,
            "discourse_marker_rate": self.discourse_marker_rate,
            "passive_voice_ratio": self.passive_voice_ratio,
            "integral_citation_ratio": self.integral_citation_ratio,
            "long_word_rate": self.long_word_rate,
            "scrubbed_excerpts": list(self.scrubbed_excerpts),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StylometricProfile:
        m = _p.require_mapping(data, "StylometricProfile")
        return cls(
            mode=_p.require_key(m, "mode", "StylometricProfile"),
            sample_hashes=tuple(_p.require_key(m, "sample_hashes", "StylometricProfile")),
            sentence_len_mean=_p.require_key(m, "sentence_len_mean", "StylometricProfile"),
            sentence_len_std=_p.require_key(m, "sentence_len_std", "StylometricProfile"),
            clause_depth_mean=_p.require_key(m, "clause_depth_mean", "StylometricProfile"),
            nominalization_rate=_p.require_key(m, "nominalization_rate", "StylometricProfile"),
            discourse_marker_rate=_p.require_key(m, "discourse_marker_rate", "StylometricProfile"),
            passive_voice_ratio=_p.require_key(m, "passive_voice_ratio", "StylometricProfile"),
            integral_citation_ratio=_p.require_key(
                m, "integral_citation_ratio", "StylometricProfile"
            ),
            long_word_rate=_p.require_key(m, "long_word_rate", "StylometricProfile"),
            scrubbed_excerpts=tuple(m.get("scrubbed_excerpts", ())),
        )


@dataclass(frozen=True)
class EvidenceSpanRef(_p.IRModel):
    source_id: str
    page: str | None = None
    quote_or_fact: str = ""

    def __post_init__(self) -> None:
        _p.require_source_id(self.source_id, "source_id")
        _p.require_optional_str(self.page, "page", allow_empty=True)
        _p.require_str(self.quote_or_fact, "quote_or_fact", allow_empty=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "page": self.page,
            "quote_or_fact": self.quote_or_fact,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvidenceSpanRef:
        m = _p.require_mapping(data, "EvidenceSpanRef")
        return cls(
            source_id=_p.require_key(m, "source_id", "EvidenceSpanRef"),
            page=m.get("page"),
            quote_or_fact=m.get("quote_or_fact", ""),
        )


@dataclass(frozen=True)
class EvidenceRecord(_p.IRModel):
    source_id: str
    title: str
    authors: tuple[str, ...]
    year: str
    doi: str | None = None
    locator: str = ""
    printed_pages: tuple[str, ...] = ()
    quotes: tuple[str, ...] = ()
    key_findings: tuple[str, ...] = ()
    retracted: bool = False
    file_sha256: str = ""
    journal: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    publisher: str | None = None
    place: str | None = None
    edition: str | None = None
    url: str | None = None
    accessed: str | None = None
    source_type: str | None = None
    editors: tuple[str, ...] = ()
    translators: tuple[str, ...] = ()
    published_date: str = ""
    article_number: str = ""
    subtitle: str = ""
    container_title_short: str = ""
    institution: str = ""
    genre: str = ""
    report_number: str = ""
    organisation_abbreviation: str = ""
    is_dynamic_web: bool = False
    isbn: str = ""
    issn: str = ""
    pmid: str = ""
    arxiv_id: str = ""
    version: str = ""
    archive: str = ""
    original_date: str = ""
    original_title: str = ""
    short_title: str = ""
    handle: str = ""
    descriptors: tuple[str, ...] = ()
    translated_title: str = ""
    summary_localized: str = ""
    part_label: str = ""
    jurisdiction: str = ""
    legal_citation: str = ""
    court: str = ""
    archive_id: str = ""
    conference_name: str = ""
    conference_location: str = ""
    conference_date: str = ""
    other_contributors: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        _p.require_source_id(self.source_id, "source_id")
        legal_cit = _p.require_str(self.legal_citation, "legal_citation", allow_empty=True)
        _p.require_str(self.title, "title", allow_empty=bool(legal_cit.strip()))
        authors = _p.require_str_tuple(self.authors, "authors")
        _p.require_str(self.year, "year", allow_empty=True)
        _p.require_optional_str(self.doi, "doi", allow_empty=True)
        _p.require_str(self.locator, "locator", allow_empty=True)
        pages = _p.require_str_tuple(self.printed_pages, "printed_pages")
        quotes = _p.require_str_tuple(self.quotes, "quotes", allow_empty_items=True)
        findings = _p.require_str_tuple(self.key_findings, "key_findings", allow_empty_items=True)
        _p.require_bool(self.retracted, "retracted")
        sha = _p.require_str(self.file_sha256, "file_sha256", allow_empty=True)
        if sha and not _p.SHA256_RE.match(sha):
            raise ValueError(f"file_sha256 must be a 64-char lowercase hex SHA-256, got {sha!r}")
        _p.require_optional_str(self.journal, "journal", allow_empty=True)
        _p.require_optional_str(self.volume, "volume", allow_empty=True)
        _p.require_optional_str(self.issue, "issue", allow_empty=True)
        _p.require_optional_str(self.pages, "pages", allow_empty=True)
        _p.require_optional_str(self.publisher, "publisher", allow_empty=True)
        _p.require_optional_str(self.place, "place", allow_empty=True)
        _p.require_optional_str(self.edition, "edition", allow_empty=True)
        _p.require_optional_str(self.url, "url", allow_empty=True)
        _p.require_optional_str(self.accessed, "accessed", allow_empty=True)
        _p.require_optional_str(self.source_type, "source_type", allow_empty=True)
        editors = _p.require_str_tuple(self.editors, "editors")
        translators = _p.require_str_tuple(self.translators, "translators")
        _p.require_str(self.published_date, "published_date", allow_empty=True)
        _p.require_str(self.article_number, "article_number", allow_empty=True)
        _p.require_str(self.subtitle, "subtitle", allow_empty=True)
        _p.require_str(self.container_title_short, "container_title_short", allow_empty=True)
        _p.require_str(self.institution, "institution", allow_empty=True)
        _p.require_str(self.genre, "genre", allow_empty=True)
        _p.require_str(self.report_number, "report_number", allow_empty=True)
        _p.require_str(
            self.organisation_abbreviation, "organisation_abbreviation", allow_empty=True
        )
        _p.require_bool(self.is_dynamic_web, "is_dynamic_web")
        _p.require_str(self.isbn, "isbn", allow_empty=True)
        _p.require_str(self.issn, "issn", allow_empty=True)
        _p.require_str(self.pmid, "pmid", allow_empty=True)
        _p.require_str(self.arxiv_id, "arxiv_id", allow_empty=True)
        _p.require_str(self.version, "version", allow_empty=True)
        _p.require_str(self.archive, "archive", allow_empty=True)
        _p.require_str(self.original_date, "original_date", allow_empty=True)
        _p.require_str(self.original_title, "original_title", allow_empty=True)
        _p.require_str(self.short_title, "short_title", allow_empty=True)
        _p.require_str(self.handle, "handle", allow_empty=True)
        descriptors = _p.require_str_tuple(self.descriptors, "descriptors")
        _p.require_str(self.translated_title, "translated_title", allow_empty=True)
        _p.require_str(self.summary_localized, "summary_localized", allow_empty=True)
        _p.require_str(self.part_label, "part_label", allow_empty=True)
        _p.require_str(self.jurisdiction, "jurisdiction", allow_empty=True)
        _p.require_str(self.court, "court", allow_empty=True)
        _p.require_str(self.archive_id, "archive_id", allow_empty=True)
        _p.require_str(self.conference_name, "conference_name", allow_empty=True)
        _p.require_str(self.conference_location, "conference_location", allow_empty=True)
        _p.require_str(self.conference_date, "conference_date", allow_empty=True)
        other_pairs: list[tuple[str, str]] = []
        raw_other: object = self.other_contributors
        if isinstance(raw_other, (str, bytes)) or not isinstance(raw_other, Sequence):
            raise TypeError(
                f"other_contributors must be a sequence of (name, role) pairs, got {type(self.other_contributors).__name__}"
            )
        for idx, entry in enumerate(raw_other):
            raw_entry: object = entry
            if isinstance(raw_entry, Mapping):
                c_name = _p.require_str(
                    raw_entry.get("name", ""), f"other_contributors[{idx}].name"
                )
                c_role = _p.require_str(
                    raw_entry.get("role", "contributor"), f"other_contributors[{idx}].role"
                )
                other_pairs.append((c_name, c_role))
            elif (
                isinstance(entry, Sequence)
                and not isinstance(entry, (str, bytes))
                and len(entry) == 2
            ):
                c_name = _p.require_str(entry[0], f"other_contributors[{idx}][0]")
                c_role = _p.require_str(entry[1], f"other_contributors[{idx}][1]")
                other_pairs.append((c_name, c_role))
            else:
                raise TypeError(f"other_contributors[{idx}] must be a (name, role) pair or mapping")
        object.__setattr__(self, "authors", authors)
        object.__setattr__(self, "printed_pages", pages)
        object.__setattr__(self, "quotes", quotes)
        object.__setattr__(self, "key_findings", findings)
        object.__setattr__(self, "editors", editors)
        object.__setattr__(self, "translators", translators)
        object.__setattr__(self, "descriptors", descriptors)
        object.__setattr__(self, "other_contributors", tuple(other_pairs))

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_id": self.source_id,
            "title": self.title,
            "authors": list(self.authors),
            "year": self.year,
            "doi": self.doi,
            "locator": self.locator,
            "printed_pages": list(self.printed_pages),
            "quotes": list(self.quotes),
            "key_findings": list(self.key_findings),
            "retracted": self.retracted,
            "file_sha256": self.file_sha256,
            "journal": self.journal,
            "volume": self.volume,
            "issue": self.issue,
            "pages": self.pages,
            "publisher": self.publisher,
            "place": self.place,
            "edition": self.edition,
            "url": self.url,
            "accessed": self.accessed,
            "source_type": self.source_type,
        }
        if self.editors:
            payload["editors"] = list(self.editors)
        if self.translators:
            payload["translators"] = list(self.translators)
        if self.published_date:
            payload["published_date"] = self.published_date
        if self.article_number:
            payload["article_number"] = self.article_number
        if self.subtitle:
            payload["subtitle"] = self.subtitle
        if self.container_title_short:
            payload["container_title_short"] = self.container_title_short
        if self.institution:
            payload["institution"] = self.institution
        if self.genre:
            payload["genre"] = self.genre
        if self.report_number:
            payload["report_number"] = self.report_number
        if self.organisation_abbreviation:
            payload["organisation_abbreviation"] = self.organisation_abbreviation
        if self.is_dynamic_web:
            payload["is_dynamic_web"] = True
        if self.isbn:
            payload["isbn"] = self.isbn
        if self.issn:
            payload["issn"] = self.issn
        if self.pmid:
            payload["pmid"] = self.pmid
        if self.arxiv_id:
            payload["arxiv_id"] = self.arxiv_id
        if self.version:
            payload["version"] = self.version
        if self.archive:
            payload["archive"] = self.archive
        if self.original_date:
            payload["original_date"] = self.original_date
        if self.original_title:
            payload["original_title"] = self.original_title
        if self.short_title:
            payload["short_title"] = self.short_title
        if self.handle:
            payload["handle"] = self.handle
        if self.descriptors:
            payload["descriptors"] = list(self.descriptors)
        if self.translated_title:
            payload["translated_title"] = self.translated_title
        if self.summary_localized:
            payload["summary_localized"] = self.summary_localized
        if self.part_label:
            payload["part_label"] = self.part_label
        if self.jurisdiction:
            payload["jurisdiction"] = self.jurisdiction
        if self.legal_citation:
            payload["legal_citation"] = self.legal_citation
        if self.court:
            payload["court"] = self.court
        if self.archive_id:
            payload["archive_id"] = self.archive_id
        if self.conference_name:
            payload["conference_name"] = self.conference_name
        if self.conference_location:
            payload["conference_location"] = self.conference_location
        if self.conference_date:
            payload["conference_date"] = self.conference_date
        if self.other_contributors:
            payload["other_contributors"] = [
                {"name": name, "role": role} for name, role in self.other_contributors
            ]
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvidenceRecord:
        m = _p.require_mapping(data, "EvidenceRecord")

        def _opt_str(key: str) -> str:
            val = m.get(key)
            return "" if val is None else val

        def _opt_tuple(key: str) -> tuple[Any, ...]:
            val = m.get(key)
            if val is None:
                return ()
            if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
                raise TypeError(f"{key} must be a sequence, got {type(val).__name__}")
            return tuple(val)

        return cls(
            source_id=_p.require_key(m, "source_id", "EvidenceRecord"),
            title=_p.require_key(m, "title", "EvidenceRecord"),
            authors=tuple(_p.require_key(m, "authors", "EvidenceRecord")),
            year=_p.require_key(m, "year", "EvidenceRecord"),
            doi=m.get("doi"),
            locator=m.get("locator", ""),
            printed_pages=tuple(m.get("printed_pages", ())),
            quotes=tuple(m.get("quotes", ())),
            key_findings=tuple(m.get("key_findings", ())),
            retracted=m.get("retracted", False),
            file_sha256=m.get("file_sha256", ""),
            journal=m.get("journal"),
            volume=m.get("volume"),
            issue=m.get("issue"),
            pages=m.get("pages"),
            publisher=m.get("publisher"),
            place=m.get("place"),
            edition=m.get("edition"),
            url=m.get("url"),
            accessed=m.get("accessed"),
            source_type=m.get("source_type"),
            editors=tuple(m.get("editors") or ()),
            translators=tuple(m.get("translators") or ()),
            published_date=_opt_str("published_date"),
            article_number=_opt_str("article_number"),
            subtitle=_opt_str("subtitle"),
            container_title_short=_opt_str("container_title_short"),
            institution=_opt_str("institution"),
            genre=_opt_str("genre"),
            report_number=_opt_str("report_number"),
            organisation_abbreviation=_opt_str("organisation_abbreviation"),
            is_dynamic_web=m.get("is_dynamic_web", False),
            isbn=_opt_str("isbn"),
            issn=_opt_str("issn"),
            pmid=_opt_str("pmid"),
            arxiv_id=_opt_str("arxiv_id"),
            version=_opt_str("version"),
            archive=_opt_str("archive"),
            original_date=_opt_str("original_date"),
            original_title=_opt_str("original_title"),
            short_title=_opt_str("short_title"),
            handle=_opt_str("handle"),
            descriptors=_opt_tuple("descriptors"),
            translated_title=_opt_str("translated_title"),
            summary_localized=_opt_str("summary_localized"),
            part_label=_opt_str("part_label"),
            jurisdiction=_opt_str("jurisdiction"),
            legal_citation=_opt_str("legal_citation"),
            court=_opt_str("court"),
            archive_id=_opt_str("archive_id"),
            conference_name=_opt_str("conference_name"),
            conference_location=_opt_str("conference_location"),
            conference_date=_opt_str("conference_date"),
            other_contributors=_opt_tuple("other_contributors"),
        )


@dataclass(frozen=True)
class EvidenceCatalog(_p.IRModel):
    records: tuple[EvidenceRecord, ...]
    catalog_sha256: str = ""
    _index: Mapping[str, EvidenceRecord] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        recs = _p.require_typed_tuple(self.records, EvidenceRecord, "records")
        index: dict[str, EvidenceRecord] = {}
        for rec in recs:
            if rec.source_id in index:
                raise ValueError(f"duplicate source_id in EvidenceCatalog: {rec.source_id!r}")
            index[rec.source_id] = rec
        object.__setattr__(self, "records", recs)
        object.__setattr__(self, "_index", MappingProxyType(index))
        raw_hash = _p.require_str(self.catalog_sha256, "catalog_sha256", allow_empty=True)
        computed = content_sha256({"records": [r.to_dict() for r in recs]})
        if not raw_hash:
            object.__setattr__(self, "catalog_sha256", computed)
        else:
            if not _p.SHA256_RE.match(raw_hash):
                raise ValueError(f"catalog_sha256 must be a 64-char hex sha256, got {raw_hash!r}")
            if raw_hash != computed:
                raise ValueError(f"catalog_sha256 mismatch: expected {computed}, got {raw_hash}")

    def get(self, source_id: str) -> EvidenceRecord | None:
        return self._index.get(source_id)

    def by_id(self, source_id: str) -> EvidenceRecord:
        return self._index[source_id]

    def __contains__(self, source_id: object) -> bool:
        return isinstance(source_id, str) and source_id in self._index

    def source_ids(self) -> tuple[str, ...]:
        return tuple(rec.source_id for rec in self.records)

    def active_records(self) -> tuple[EvidenceRecord, ...]:
        return tuple(rec for rec in self.records if not rec.retracted)

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": [rec.to_dict() for rec in self.records],
            "catalog_sha256": self.catalog_sha256,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvidenceCatalog:
        m = _p.require_mapping(data, "EvidenceCatalog")
        raw_records = _p.require_sequence(
            _p.require_key(m, "records", "EvidenceCatalog"), "records"
        )
        return cls(
            records=tuple(EvidenceRecord.from_dict(r) for r in raw_records),
            catalog_sha256=m.get("catalog_sha256", ""),
        )


@dataclass(frozen=True)
class ClaimNode(_p.IRModel):
    claim_id: str
    section_id: str
    claim_text: str
    rhetorical_move: RhetoricalMove
    evidence_refs: tuple[EvidenceSpanRef, ...]
    student_note: str | None = None
    claim_text_localized: str = ""
    heading_localized: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.claim_id, "claim_id")
        _p.require_str(self.section_id, "section_id")
        _p.require_str(self.claim_text, "claim_text")
        _p.require_enum(self.rhetorical_move, _p.VALID_RHETORICAL_MOVES, "rhetorical_move")
        refs = _p.require_typed_tuple(self.evidence_refs, EvidenceSpanRef, "evidence_refs")
        _p.require_optional_str(self.student_note, "student_note", allow_empty=True)
        _p.require_str(self.claim_text_localized, "claim_text_localized", allow_empty=True)
        _p.require_str(self.heading_localized, "heading_localized", allow_empty=True)
        object.__setattr__(self, "evidence_refs", refs)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "claim_id": self.claim_id,
            "section_id": self.section_id,
            "claim_text": self.claim_text,
            "rhetorical_move": self.rhetorical_move,
            "evidence_refs": [ref.to_dict() for ref in self.evidence_refs],
            "student_note": self.student_note,
        }
        if self.claim_text_localized:
            payload["claim_text_localized"] = self.claim_text_localized
        if self.heading_localized:
            payload["heading_localized"] = self.heading_localized
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ClaimNode:
        m = _p.require_mapping(data, "ClaimNode")
        raw_refs = _p.require_sequence(
            _p.require_key(m, "evidence_refs", "ClaimNode"), "evidence_refs"
        )
        return cls(
            claim_id=_p.require_key(m, "claim_id", "ClaimNode"),
            section_id=_p.require_key(m, "section_id", "ClaimNode"),
            claim_text=_p.require_key(m, "claim_text", "ClaimNode"),
            rhetorical_move=_p.require_key(m, "rhetorical_move", "ClaimNode"),
            evidence_refs=tuple(EvidenceSpanRef.from_dict(r) for r in raw_refs),
            student_note=m.get("student_note"),
            claim_text_localized=(
                "" if m.get("claim_text_localized") is None else m.get("claim_text_localized", "")
            ),
            heading_localized=(
                "" if m.get("heading_localized") is None else m.get("heading_localized", "")
            ),
        )


@dataclass(frozen=True)
class ClaimGraph(_p.IRModel):
    thesis_or_purpose: str
    nodes: tuple[ClaimNode, ...]

    def __post_init__(self) -> None:
        _p.require_str(self.thesis_or_purpose, "thesis_or_purpose")
        nodes = _p.require_typed_tuple(self.nodes, ClaimNode, "nodes")
        seen: set[str] = set()
        for node in nodes:
            if node.claim_id in seen:
                raise ValueError(f"duplicate claim_id in ClaimGraph: {node.claim_id!r}")
            seen.add(node.claim_id)
        object.__setattr__(self, "nodes", nodes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "thesis_or_purpose": self.thesis_or_purpose,
            "nodes": [node.to_dict() for node in self.nodes],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ClaimGraph:
        m = _p.require_mapping(data, "ClaimGraph")
        raw_nodes = _p.require_sequence(_p.require_key(m, "nodes", "ClaimGraph"), "nodes")
        return cls(
            thesis_or_purpose=_p.require_key(m, "thesis_or_purpose", "ClaimGraph"),
            nodes=tuple(ClaimNode.from_dict(n) for n in raw_nodes),
        )


@dataclass(frozen=True)
class CitationAnchor(_p.IRModel):
    source_id: str
    page: str | None = None
    raw_marker: str = ""
    primary_author: str | None = None
    primary_year: str | None = None

    def __post_init__(self) -> None:
        _p.require_source_id(self.source_id, "source_id")
        _p.require_optional_str(self.page, "page", allow_empty=True)
        _p.require_str(self.raw_marker, "raw_marker", allow_empty=True)
        _p.require_optional_str(self.primary_author, "primary_author", allow_empty=False)
        _p.require_optional_str(self.primary_year, "primary_year", allow_empty=False)
        if (self.primary_author is None) != (self.primary_year is None):
            raise ValueError(
                "primary_author and primary_year must either both be set or both be None"
            )

    @property
    def is_secondary(self) -> bool:
        return self.primary_author is not None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "source_id": self.source_id,
            "page": self.page,
            "raw_marker": self.raw_marker,
        }
        if self.primary_author is not None:
            out["primary_author"] = self.primary_author
        if self.primary_year is not None:
            out["primary_year"] = self.primary_year
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CitationAnchor:
        m = _p.require_mapping(data, "CitationAnchor")
        return cls(
            source_id=_p.require_key(m, "source_id", "CitationAnchor"),
            page=m.get("page"),
            raw_marker=m.get("raw_marker", ""),
            primary_author=m.get("primary_author"),
            primary_year=m.get("primary_year"),
        )


@dataclass(frozen=True)
class StudentSeedNote(_p.IRModel):
    note_id: str
    section_id: str
    kind: SeedKind
    raw_text: str
    citation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _p.require_str(self.note_id, "note_id")
        _p.require_str(self.section_id, "section_id")
        _p.require_enum(self.kind, _p.VALID_SEED_KINDS, "kind")
        _p.require_str(self.raw_text, "raw_text")
        cids = _p.require_str_tuple(self.citation_ids, "citation_ids")
        for cid in cids:
            _p.require_source_id(cid, "citation_ids[]")
        object.__setattr__(self, "citation_ids", cids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "note_id": self.note_id,
            "section_id": self.section_id,
            "kind": self.kind,
            "raw_text": self.raw_text,
            "citation_ids": list(self.citation_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StudentSeedNote:
        m = _p.require_mapping(data, "StudentSeedNote")
        return cls(
            note_id=_p.require_key(m, "note_id", "StudentSeedNote"),
            section_id=_p.require_key(m, "section_id", "StudentSeedNote"),
            kind=_p.require_key(m, "kind", "StudentSeedNote"),
            raw_text=_p.require_key(m, "raw_text", "StudentSeedNote"),
            citation_ids=tuple(m.get("citation_ids", ())),
        )


@dataclass(frozen=True)
class SentenceUnit(_p.IRModel):
    sentence_id: str
    text: str
    origin: SentenceOrigin
    locked_citations: tuple[CitationAnchor, ...] = ()
    source_note_id: str | None = None
    source_note_text: str | None = None

    def __post_init__(self) -> None:
        _p.require_str(self.sentence_id, "sentence_id")
        _p.require_str(self.text, "text")
        _p.require_enum(self.origin, _p.VALID_SENTENCE_ORIGINS, "origin")
        anchors = _p.require_typed_tuple(self.locked_citations, CitationAnchor, "locked_citations")
        _p.require_optional_str(self.source_note_id, "source_note_id", allow_empty=False)
        _p.require_optional_str(self.source_note_text, "source_note_text", allow_empty=True)
        object.__setattr__(self, "locked_citations", anchors)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentence_id": self.sentence_id,
            "text": self.text,
            "origin": self.origin,
            "locked_citations": [anchor.to_dict() for anchor in self.locked_citations],
            "source_note_id": self.source_note_id,
            "source_note_text": self.source_note_text,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SentenceUnit:
        m = _p.require_mapping(data, "SentenceUnit")
        raw_anchors = _p.require_sequence(m.get("locked_citations", ()), "locked_citations")
        return cls(
            sentence_id=_p.require_key(m, "sentence_id", "SentenceUnit"),
            text=_p.require_key(m, "text", "SentenceUnit"),
            origin=_p.require_key(m, "origin", "SentenceUnit"),
            locked_citations=tuple(CitationAnchor.from_dict(a) for a in raw_anchors),
            source_note_id=m.get("source_note_id"),
            source_note_text=m.get("source_note_text"),
        )


@dataclass(frozen=True)
class VisualBlock(_p.IRModel):
    visual_id: str
    kind: VisualKind
    label: str
    label_citations: tuple[CitationAnchor, ...] = ()
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    chart_type: ChartType = ""
    x_label: str = ""
    y_label: str = ""
    caption: str = ""
    source_note: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.visual_id, "visual_id")
        _p.require_enum(self.kind, _p.VALID_VISUAL_KINDS, "kind")
        _p.require_str(self.label, "label")
        cites = _p.require_typed_tuple(self.label_citations, CitationAnchor, "label_citations")
        headers = _p.require_str_tuple(self.headers, "headers", allow_empty_items=True)
        raw_rows: object = self.rows
        if isinstance(raw_rows, (str, bytes)) or not isinstance(raw_rows, Sequence):
            raise TypeError(f"rows must be a sequence of rows, got {type(self.rows).__name__}")
        clean_rows: list[tuple[str, ...]] = []
        expected_cols = len(headers) if headers else None
        for idx, row in enumerate(self.rows):
            cells = _p.require_str_tuple(row, f"rows[{idx}]", allow_empty_items=True)
            if expected_cols is None:
                expected_cols = len(cells)
            elif len(cells) != expected_cols:
                raise ValueError(f"rows[{idx}] has {len(cells)} cells, expected {expected_cols}")
            clean_rows.append(cells)
        chart_type = _p.require_str(self.chart_type, "chart_type", allow_empty=True)
        if chart_type not in _p.VALID_CHART_TYPES:
            raise ValueError(
                f"chart_type must be one of {sorted(_p.VALID_CHART_TYPES)}, got {chart_type!r}"
            )
        if chart_type and self.kind != "figure":
            raise ValueError(f"chart_type {chart_type!r} is only valid when kind == 'figure'")
        _p.require_str(self.x_label, "x_label", allow_empty=True)
        _p.require_str(self.y_label, "y_label", allow_empty=True)
        _p.require_str(self.caption, "caption", allow_empty=True)
        _p.require_str(self.source_note, "source_note", allow_empty=True)
        object.__setattr__(self, "label_citations", cites)
        object.__setattr__(self, "headers", headers)
        object.__setattr__(self, "rows", tuple(clean_rows))

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "visual_id": self.visual_id,
            "kind": self.kind,
            "label": self.label,
            "label_citations": [c.to_dict() for c in self.label_citations],
            "headers": list(self.headers),
            "rows": [list(row) for row in self.rows],
        }
        if self.chart_type:
            payload["chart_type"] = self.chart_type
        if self.x_label:
            payload["x_label"] = self.x_label
        if self.y_label:
            payload["y_label"] = self.y_label
        if self.caption:
            payload["caption"] = self.caption
        if self.source_note:
            payload["source_note"] = self.source_note
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VisualBlock:
        m = _p.require_mapping(data, "VisualBlock")
        raw_cites = _p.require_sequence(m.get("label_citations", ()), "label_citations")
        raw_rows = _p.require_sequence(m.get("rows", ()), "rows")

        def _opt_str(key: str) -> Any:
            val = m.get(key)
            return "" if val is None else val

        return cls(
            visual_id=_p.require_key(m, "visual_id", "VisualBlock"),
            kind=_p.require_key(m, "kind", "VisualBlock"),
            label=_p.require_key(m, "label", "VisualBlock"),
            label_citations=tuple(CitationAnchor.from_dict(c) for c in raw_cites),
            headers=tuple(m.get("headers", ())),
            rows=tuple(tuple(row) for row in raw_rows),
            chart_type=_opt_str("chart_type"),
            x_label=_opt_str("x_label"),
            y_label=_opt_str("y_label"),
            caption=_opt_str("caption"),
            source_note=_opt_str("source_note"),
        )


@dataclass(frozen=True)
class SectionIR(_p.IRModel):
    section_id: str
    heading: str
    heading_locked_by_outline: bool
    paragraphs: tuple[tuple[SentenceUnit, ...], ...]
    visuals: tuple[VisualBlock, ...] = ()

    def __post_init__(self) -> None:
        _p.require_str(self.section_id, "section_id")
        _p.require_str(self.heading, "heading", allow_empty=True)
        _p.require_bool(self.heading_locked_by_outline, "heading_locked_by_outline")
        raw_paragraphs: object = self.paragraphs
        if isinstance(raw_paragraphs, (str, bytes)) or not isinstance(raw_paragraphs, Sequence):
            raise TypeError(
                f"paragraphs must be a sequence of paragraphs, got {type(self.paragraphs).__name__}"
            )
        clean_paras = tuple(
            _p.require_typed_tuple(para, SentenceUnit, f"paragraphs[{idx}]")
            for idx, para in enumerate(self.paragraphs)
        )
        visuals = _p.require_typed_tuple(self.visuals, VisualBlock, "visuals")
        object.__setattr__(self, "paragraphs", clean_paras)
        object.__setattr__(self, "visuals", visuals)

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "heading": self.heading,
            "heading_locked_by_outline": self.heading_locked_by_outline,
            "paragraphs": [[unit.to_dict() for unit in para] for para in self.paragraphs],
            "visuals": [v.to_dict() for v in self.visuals],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SectionIR:
        m = _p.require_mapping(data, "SectionIR")
        raw_paras = _p.require_sequence(_p.require_key(m, "paragraphs", "SectionIR"), "paragraphs")
        raw_visuals = _p.require_sequence(m.get("visuals", ()), "visuals")
        return cls(
            section_id=_p.require_key(m, "section_id", "SectionIR"),
            heading=_p.require_key(m, "heading", "SectionIR"),
            heading_locked_by_outline=_p.require_key(m, "heading_locked_by_outline", "SectionIR"),
            paragraphs=tuple(tuple(SentenceUnit.from_dict(u) for u in para) for para in raw_paras),
            visuals=tuple(VisualBlock.from_dict(v) for v in raw_visuals),
        )


@dataclass(frozen=True)
class RevisionDiff(_p.IRModel):
    revision: int
    section_id: str
    actor: RevisionActor
    summary: str
    timestamp_utc: str

    def __post_init__(self) -> None:
        _p.require_int(self.revision, "revision", min_value=0)
        _p.require_str(self.section_id, "section_id")
        _p.require_enum(self.actor, _p.VALID_ACTORS, "actor")
        _p.require_str(self.summary, "summary")
        _p.require_str(self.timestamp_utc, "timestamp_utc")

    def to_dict(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "section_id": self.section_id,
            "actor": self.actor,
            "summary": self.summary,
            "timestamp_utc": self.timestamp_utc,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RevisionDiff:
        m = _p.require_mapping(data, "RevisionDiff")
        return cls(
            revision=_p.require_key(m, "revision", "RevisionDiff"),
            section_id=_p.require_key(m, "section_id", "RevisionDiff"),
            actor=_p.require_key(m, "actor", "RevisionDiff"),
            summary=_p.require_key(m, "summary", "RevisionDiff"),
            timestamp_utc=_p.require_key(m, "timestamp_utc", "RevisionDiff"),
        )


@dataclass(frozen=True)
class ManuscriptIR(_p.IRModel):
    sequence_id: str
    revision: int
    contract_sha256: str
    evidence_sha256: str
    title: str
    sections: tuple[SectionIR, ...]
    rejected_source_ids: tuple[str, ...] = ()
    seed_notes: tuple[StudentSeedNote, ...] = ()
    student_revision_log: tuple[RevisionDiff, ...] = ()
    ir_sha256: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.sequence_id, "sequence_id")
        _p.require_int(self.revision, "revision", min_value=0)
        _p.require_str(self.contract_sha256, "contract_sha256", allow_empty=True)
        _p.require_str(self.evidence_sha256, "evidence_sha256", allow_empty=True)
        _p.require_str(self.title, "title", allow_empty=True)
        sections = _p.require_typed_tuple(self.sections, SectionIR, "sections")
        rejected = _p.require_str_tuple(self.rejected_source_ids, "rejected_source_ids")
        for sid in rejected:
            _p.require_source_id(sid, "rejected_source_ids[]")
        seeds = _p.require_typed_tuple(self.seed_notes, StudentSeedNote, "seed_notes")
        rev_log = _p.require_typed_tuple(
            self.student_revision_log, RevisionDiff, "student_revision_log"
        )
        object.__setattr__(self, "sections", sections)
        object.__setattr__(self, "rejected_source_ids", rejected)
        object.__setattr__(self, "seed_notes", seeds)
        object.__setattr__(self, "student_revision_log", rev_log)

        raw_hash = _p.require_str(self.ir_sha256, "ir_sha256", allow_empty=True)
        computed = content_sha256(self._content_payload())
        if not raw_hash:
            object.__setattr__(self, "ir_sha256", computed)
        else:
            if not _p.SHA256_RE.match(raw_hash):
                raise ValueError(f"ir_sha256 must be a 64-char hex sha256, got {raw_hash!r}")
            if raw_hash != computed:
                raise ValueError(f"ir_sha256 mismatch: expected {computed}, got {raw_hash}")

    def _content_payload(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "sequence_id": self.sequence_id,
            "revision": self.revision,
            "contract_sha256": self.contract_sha256,
            "evidence_sha256": self.evidence_sha256,
            "title": self.title,
            "sections": [sec.to_dict() for sec in self.sections],
            "rejected_source_ids": list(self.rejected_source_ids),
            "seed_notes": [seed.to_dict() for seed in self.seed_notes],
            "student_revision_log": [diff.to_dict() for diff in self.student_revision_log],
        }

    def content_sha256(self) -> str:
        return self.ir_sha256

    def to_dict(self) -> dict[str, Any]:
        payload = self._content_payload()
        payload["ir_sha256"] = self.ir_sha256
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ManuscriptIR:
        m = _p.require_mapping(data, "ManuscriptIR")
        raw_sections = _p.require_sequence(
            _p.require_key(m, "sections", "ManuscriptIR"), "sections"
        )
        raw_seeds = _p.require_sequence(m.get("seed_notes", ()), "seed_notes")
        raw_log = _p.require_sequence(m.get("student_revision_log", ()), "student_revision_log")
        return cls(
            sequence_id=_p.require_key(m, "sequence_id", "ManuscriptIR"),
            revision=_p.require_key(m, "revision", "ManuscriptIR"),
            contract_sha256=m.get("contract_sha256", ""),
            evidence_sha256=m.get("evidence_sha256", ""),
            title=_p.require_key(m, "title", "ManuscriptIR"),
            sections=tuple(SectionIR.from_dict(s) for s in raw_sections),
            rejected_source_ids=tuple(m.get("rejected_source_ids", ())),
            seed_notes=tuple(StudentSeedNote.from_dict(n) for n in raw_seeds),
            student_revision_log=tuple(RevisionDiff.from_dict(d) for d in raw_log),
            ir_sha256=m.get("ir_sha256", ""),
        )


@dataclass(frozen=True)
class GateFinding(_p.IRModel):
    code: str
    severity: GateSeverity
    gate_group: GateGroup
    message: str
    section_id: str | None = None
    sentence_id: str | None = None
    excerpt: str = ""
    remediation: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.code, "code")
        _p.require_enum(self.severity, _p.VALID_SEVERITIES, "severity")
        _p.require_enum(self.gate_group, _p.VALID_GATE_GROUPS, "gate_group")
        _p.require_str(self.message, "message")
        _p.require_optional_str(self.section_id, "section_id", allow_empty=False)
        _p.require_optional_str(self.sentence_id, "sentence_id", allow_empty=False)
        _p.require_str(self.excerpt, "excerpt", allow_empty=True)
        _p.require_str(self.remediation, "remediation", allow_empty=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "gate_group": self.gate_group,
            "message": self.message,
            "section_id": self.section_id,
            "sentence_id": self.sentence_id,
            "excerpt": self.excerpt,
            "remediation": self.remediation,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GateFinding:
        m = _p.require_mapping(data, "GateFinding")
        return cls(
            code=_p.require_key(m, "code", "GateFinding"),
            severity=_p.require_key(m, "severity", "GateFinding"),
            gate_group=_p.require_key(m, "gate_group", "GateFinding"),
            message=_p.require_key(m, "message", "GateFinding"),
            section_id=m.get("section_id"),
            sentence_id=m.get("sentence_id"),
            excerpt=m.get("excerpt", ""),
            remediation=m.get("remediation", ""),
        )


@dataclass(frozen=True)
class RevisionTicket(_p.IRModel):
    ticket_id: str
    section_id: str
    sentence_id: str | None
    reason: str
    excerpt: str
    suggested_action: str
    status: TicketStatus = "open"
    student_response: str | None = None

    def __post_init__(self) -> None:
        _p.require_str(self.ticket_id, "ticket_id")
        _p.require_str(self.section_id, "section_id")
        _p.require_optional_str(self.sentence_id, "sentence_id", allow_empty=False)
        _p.require_str(self.reason, "reason")
        _p.require_str(self.excerpt, "excerpt", allow_empty=True)
        _p.require_str(self.suggested_action, "suggested_action")
        _p.require_enum(self.status, _p.VALID_TICKET_STATUSES, "status")
        _p.require_optional_str(self.student_response, "student_response", allow_empty=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "section_id": self.section_id,
            "sentence_id": self.sentence_id,
            "reason": self.reason,
            "excerpt": self.excerpt,
            "suggested_action": self.suggested_action,
            "status": self.status,
            "student_response": self.student_response,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RevisionTicket:
        m = _p.require_mapping(data, "RevisionTicket")
        return cls(
            ticket_id=_p.require_key(m, "ticket_id", "RevisionTicket"),
            section_id=_p.require_key(m, "section_id", "RevisionTicket"),
            sentence_id=m.get("sentence_id"),
            reason=_p.require_key(m, "reason", "RevisionTicket"),
            excerpt=m.get("excerpt", ""),
            suggested_action=_p.require_key(m, "suggested_action", "RevisionTicket"),
            status=m.get("status", "open"),
            student_response=m.get("student_response"),
        )


@dataclass(frozen=True)
class ClaimSupportNote(_p.IRModel):
    """Independent reviewer note checking whether a cited sentence matches the opened paper."""

    section_id: str
    sentence_id: str | None
    source_id: str
    essay_claim: str
    source_says: str
    suggested_fix: str = ""
    severity: _p.ClaimSupportSeverity = "advisory"

    def __post_init__(self) -> None:
        _p.require_str(self.section_id, "section_id")
        _p.require_optional_str(self.sentence_id, "sentence_id", allow_empty=False)
        _p.require_source_id(self.source_id, "source_id")
        _p.require_str(self.essay_claim, "essay_claim")
        _p.require_str(self.source_says, "source_says")
        _p.require_str(self.suggested_fix, "suggested_fix", allow_empty=True)
        _p.require_enum(self.severity, _p.VALID_CLAIM_SUPPORT_SEVERITIES, "severity")

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "sentence_id": self.sentence_id,
            "source_id": self.source_id,
            "essay_claim": self.essay_claim,
            "source_says": self.source_says,
            "suggested_fix": self.suggested_fix,
            "severity": self.severity,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ClaimSupportNote:
        m = _p.require_mapping(data, "ClaimSupportNote")
        raw_sid = m.get("sentence_id")
        sentence_id = raw_sid.strip() if isinstance(raw_sid, str) and raw_sid.strip() else None
        return cls(
            section_id=_p.require_key(m, "section_id", "ClaimSupportNote"),
            sentence_id=sentence_id,
            source_id=_p.require_key(m, "source_id", "ClaimSupportNote"),
            essay_claim=_p.require_key(m, "essay_claim", "ClaimSupportNote"),
            source_says=_p.require_key(m, "source_says", "ClaimSupportNote"),
            suggested_fix=m.get("suggested_fix", ""),
            severity=m.get("severity", "advisory"),
        )


@dataclass(frozen=True)
class ReviewVerdict(_p.IRModel):
    ir_sha256: str
    passed: bool
    rubric_rows: tuple[RubricRow, ...]
    craft_findings: tuple[GateFinding, ...]
    revision_tickets: tuple[RevisionTicket, ...]
    reviewer_seat: str = "reviewer"
    created_at: str = ""
    claim_support_notes: tuple[ClaimSupportNote, ...] = ()
    examiner_summary: str = ""

    def __post_init__(self) -> None:
        _p.require_str(self.ir_sha256, "ir_sha256")
        _p.require_bool(self.passed, "passed")
        rows = _p.require_typed_tuple(self.rubric_rows, RubricRow, "rubric_rows")
        findings = _p.require_typed_tuple(self.craft_findings, GateFinding, "craft_findings")
        tickets = _p.require_typed_tuple(self.revision_tickets, RevisionTicket, "revision_tickets")
        notes = _p.require_typed_tuple(
            self.claim_support_notes, ClaimSupportNote, "claim_support_notes"
        )
        seat = _p.require_str(self.reviewer_seat, "reviewer_seat")
        if seat != "reviewer":
            raise ValueError(f"reviewer_seat must be 'reviewer', got {seat!r}")
        _p.require_str(self.created_at, "created_at", allow_empty=True)
        _p.require_str(self.examiner_summary, "examiner_summary", allow_empty=True)
        object.__setattr__(self, "rubric_rows", rows)
        object.__setattr__(self, "craft_findings", findings)
        object.__setattr__(self, "revision_tickets", tickets)
        object.__setattr__(self, "claim_support_notes", notes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ir_sha256": self.ir_sha256,
            "passed": self.passed,
            "rubric_rows": [r.to_dict() for r in self.rubric_rows],
            "craft_findings": [f.to_dict() for f in self.craft_findings],
            "revision_tickets": [t.to_dict() for t in self.revision_tickets],
            "reviewer_seat": self.reviewer_seat,
            "created_at": self.created_at,
            "claim_support_notes": [n.to_dict() for n in self.claim_support_notes],
            "examiner_summary": self.examiner_summary,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ReviewVerdict:
        m = _p.require_mapping(data, "ReviewVerdict")
        raw_rows = _p.require_key(m, "rubric_rows", "ReviewVerdict")
        raw_findings = _p.require_key(m, "craft_findings", "ReviewVerdict")
        raw_tickets = _p.require_key(m, "revision_tickets", "ReviewVerdict")
        raw_notes = m.get("claim_support_notes", ())
        raw_rows = _p.require_sequence(raw_rows, "rubric_rows")
        raw_findings = _p.require_sequence(raw_findings, "craft_findings")
        raw_tickets = _p.require_sequence(raw_tickets, "revision_tickets")
        raw_notes = _p.require_sequence(raw_notes, "claim_support_notes")
        return cls(
            ir_sha256=_p.require_key(m, "ir_sha256", "ReviewVerdict"),
            passed=_p.require_key(m, "passed", "ReviewVerdict"),
            rubric_rows=tuple(RubricRow.from_dict(r) for r in raw_rows),
            craft_findings=tuple(GateFinding.from_dict(f) for f in raw_findings),
            revision_tickets=tuple(RevisionTicket.from_dict(t) for t in raw_tickets),
            reviewer_seat=m.get("reviewer_seat", "reviewer"),
            created_at=m.get("created_at", ""),
            claim_support_notes=tuple(ClaimSupportNote.from_dict(n) for n in raw_notes),
            examiner_summary=m.get("examiner_summary", ""),
        )


@dataclass(frozen=True)
class PendingAction(_p.IRModel):
    """Durable unconfirmed preview with no time-based expiry (multi-day shutdown safe)."""

    tx_id: str
    action: str
    summary: str
    diff_preview: str
    base_ir_sha256: str
    payload: Mapping[str, Any]
    created_at: str

    def __post_init__(self) -> None:
        _p.require_str(self.tx_id, "tx_id")
        _p.require_str(self.action, "action")
        _p.require_str(self.summary, "summary")
        _p.require_str(self.diff_preview, "diff_preview", allow_empty=True)
        _p.require_str(self.base_ir_sha256, "base_ir_sha256", allow_empty=True)
        if not isinstance(self.payload, Mapping):
            raise TypeError(f"payload must be a mapping, got {type(self.payload).__name__}")
        frozen_payload = _p.freeze_json_value(self.payload, "payload")
        _p.require_str(self.created_at, "created_at")
        object.__setattr__(self, "payload", frozen_payload)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_id": self.tx_id,
            "action": self.action,
            "summary": self.summary,
            "diff_preview": self.diff_preview,
            "base_ir_sha256": self.base_ir_sha256,
            "payload": _p.unwrap_json(self.payload),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PendingAction:
        m = _p.require_mapping(data, "PendingAction")
        if "expires_at" in m:
            raise ValueError("PendingAction forbids time-based expiry ('expires_at')")
        return cls(
            tx_id=_p.require_key(m, "tx_id", "PendingAction"),
            action=_p.require_key(m, "action", "PendingAction"),
            summary=_p.require_key(m, "summary", "PendingAction"),
            diff_preview=_p.require_key(m, "diff_preview", "PendingAction"),
            base_ir_sha256=_p.require_key(m, "base_ir_sha256", "PendingAction"),
            payload=_p.require_key(m, "payload", "PendingAction"),
            created_at=_p.require_key(m, "created_at", "PendingAction"),
        )


def lint_claim_graph(graph: ClaimGraph) -> list[GateFinding]:
    """Deterministically audit a ClaimGraph for stacking, symmetry, and missing evidence."""
    findings: list[GateFinding] = []
    nodes = graph.nodes
    if not nodes:
        return findings

    # 1. Unreferenced claims on analytical/argument/critique/synthesis moves.
    for node in nodes:
        if node.rhetorical_move in _p.EVIDENCE_REQUIRED_MOVES and not node.evidence_refs:
            findings.append(
                GateFinding(
                    code="claim-graph-unreferenced-claim",
                    severity="blocker",
                    gate_group="claim_graph",
                    section_id=node.section_id,
                    message=(
                        f"Claim {node.claim_id} ({node.rhetorical_move}) has no evidence_refs."
                    ),
                    excerpt=node.claim_text[:160],
                    remediation="Attach at least one verified EvidenceSpanRef (S# source) to this claim.",
                )
            )

    # 2. Anti-paper-stacking: 3+ consecutive nodes each citing only a single unique source
    # when multiple sources exist across the graph (or across the run).
    all_sources = {ref.source_id for node in nodes for ref in node.evidence_refs}
    if len(all_sources) >= 2:
        run: list[ClaimNode] = []
        run_sources: set[str] = set()

        def _flush_stack_run() -> None:
            if len(run) >= 3 and len(run_sources) >= 2:
                ids = ", ".join(n.claim_id for n in run)
                findings.append(
                    GateFinding(
                        code="claim-graph-paper-stacking",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=run[0].section_id,
                        message=(
                            f"Consecutive claims ({ids}) each cite only a single source "
                            f"({', '.join(sorted(run_sources))}), indicating paper-by-paper stacking."
                        ),
                        excerpt=run[0].claim_text[:160],
                        remediation="Synthesize at least two sources within a shared analytical point.",
                    )
                )

        for node in nodes:
            unique_sids = {ref.source_id for ref in node.evidence_refs}
            if len(unique_sids) == 1:
                run.append(node)
                run_sources.update(unique_sids)
            else:
                _flush_stack_run()
                run = []
                run_sources = set()
        _flush_stack_run()

    # 3. Anti-template-symmetry: 3+ consecutive nodes sharing the exact same rhetorical_move.
    sym_run: list[ClaimNode] = []

    def _flush_sym_run() -> None:
        if len(sym_run) >= 3:
            ids = ", ".join(n.claim_id for n in sym_run)
            move = sym_run[0].rhetorical_move
            findings.append(
                GateFinding(
                    code="claim-graph-template-symmetry",
                    severity="advisory",
                    gate_group="claim_graph",
                    section_id=sym_run[0].section_id,
                    message=(
                        f"{len(sym_run)} consecutive claims ({ids}) repeat the same "
                        f"rhetorical move ({move!r})."
                    ),
                    excerpt=sym_run[0].claim_text[:160],
                    remediation=(
                        "Vary rhetorical moves (e.g., pair argument with counter_evidence, "
                        "method_critique, case_analysis, or synthesis)."
                    ),
                )
            )

    for node in nodes:
        if not sym_run or sym_run[-1].rhetorical_move == node.rhetorical_move:
            sym_run.append(node)
        else:
            _flush_sym_run()
            sym_run = [node]
    _flush_sym_run()

    return findings
