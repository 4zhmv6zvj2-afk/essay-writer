"""Pure, zero-I/O view-model builder for the Sources & Citations companion view."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from essay_ui.activity_model import ActivityViewPayload
from essay_ui.activity_text import strip_control_and_bidi as _strip_control_and_bidi

SOURCES_VIEW_SCHEMA_VERSION: Final[int] = 1

SourceStatus = Literal["cited", "planned", "unused"]
SourceVerificationStatus = Literal[
    "reviewed_supported",
    "review_no_flags",
    "review_flagged",
    "review_outdated",
    "unreviewed",
]

MAX_DRAFT_CITATIONS_PER_SOURCE: Final[int] = 12
MAX_DRAFT_CITATION_CHARS: Final[int] = 400

_SOURCE_ID_NUM_RE: Final[re.Pattern[str]] = re.compile(r"\AS([1-9]\d{0,9})\Z")
_MARKER_RE: Final[re.Pattern[str]] = re.compile(r"@(S[1-9]\d*)(?![0-9A-Za-z_])")
_CORP_AUTHOR_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:organi[sz]ation|association|institute|institution|university|college|department|"
    r"ministry|commission|committee|council|agency|authority|bureau|board|foundation|"
    r"society|federation|cent(?:er|re)|hospital|bank|fund|group|office|services?|administration|"
    r"parliament|government|congress|senate|court|academy|consortium|network|coalition|"
    r"alliance|program(?:me)?|project|trust|union|corporation|corp\.?|inc\.?|ltd\.?|llc|plc|"
    r"gmbh|press|panel|treasury|reserve|nations|statistics|audit|ombudsman|regulator|"
    r"inspectorate|executive|assembly|secretariat|directorate|library|museum|observatory|"
    r"laborator(?:y|ies)|clinic|school|faculty|nhs|who|oecd|unesco|unicef|imf|cdc|fda|"
    r"epa|ipcc|nice|ons|defra|ofcom|ofsted|hmrc)\b",
    re.IGNORECASE,
)
_KNOWN_ORGS: Final[frozenset[str]] = frozenset(
    {
        "amnesty international",
        "chatham house",
        "world bank",
        "the world bank",
        "world bank group",
    }
)
_CORP_CONNECTOR_TOKENS: Final[frozenset[str]] = frozenset(
    {"of", "for", "the", "and", "&", "on", "in", "at", "by", "to"}
)
_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_STYLE_LABELS: Final[dict[str, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}
_AUDIT_STAGE_ORDER: Final[tuple[str, ...]] = (
    "claim_audit_text",
    "claim_audit_visual",
    "plan_audit",
    "discovery_rerank",
)
_HEX_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{8,}\Z")
_MAX_AUDIT_TOKEN_CHARS: Final[int] = 128
_MAX_PDF_PAGE_INDEX_ENTRIES: Final[int] = 1024
_MAX_PDF_PAGE_NUMBER: Final[int] = 10_000
_MAX_PDF_PAGE_LABEL_CHARS: Final[int] = 32
_MAX_DECLARATION_QUESTION_CHARS: Final[int] = 1_000
_MAX_DECLARATION_STATEMENT_CHARS: Final[int] = 2_000
_MAX_DECLARATION_LIST_ITEMS: Final[int] = 16
_VALID_DECLARATION_GENRES: Final[frozenset[str]] = frozenset(
    {"essay", "report", "reflective_diary"}
)
_DECL_LOCAL_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:/(?:private|System/Volumes/Data))?/(?:Users|home|Volumes)/[^\s\"'`,;}\])<>\\]+|"
    r"[A-Za-z]:[\\/][^\s\"'`,;}\])<>]+|"
    r"\\\\[A-Za-z0-9._-]+[\\/][^\s\"'`,;}\])<>]+)",
    re.IGNORECASE,
)
_DECL_HEX_HASH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])"
)
_UI_LANGUAGE_CANONICAL: Final[dict[str, str]] = {
    "en": "en",
    "zh-hk": "zh-HK",
    "yue": "zh-HK",
    "zh-cn": "zh-CN",
}


def _normalize_sources_ui_language(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > 256:
        return "en"
    cleaned = _strip_control_and_bidi(raw).strip().lower()
    return _UI_LANGUAGE_CANONICAL.get(cleaned, "en")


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "essay_id": self.essay_id,
            "module": self.module,
            "title": self.title,
            "phase": self.phase,
            "version_archived": self.version_archived,
            "status_label": self.status_label,
            "read_only": self.read_only,
        }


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
        return {
            "claim_id": self.claim_id,
            "section_id": self.section_id,
            "section_heading": self.section_heading,
            "rhetorical_move": self.rhetorical_move,
            "claim_text": self.claim_text,
            "page": self.page,
            "quote_or_fact": self.quote_or_fact,
        }


@dataclass(frozen=True)
class SourceUsageSection:
    section_id: str
    heading: str
    pages: tuple[str, ...]
    citation_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "heading": self.heading,
            "pages": list(self.pages),
            "citation_count": self.citation_count,
        }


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
        return {
            "section_id": self.section_id,
            "section_heading": self.section_heading,
            "sentence_id": self.sentence_id,
            "text": self.text,
            "page": self.page,
            "kind": self.kind,
            "backing_quote": self.backing_quote,
            "backing_page": self.backing_page,
        }


@dataclass(frozen=True)
class SourceReviewNote:
    section_id: str
    sentence_id: str | None
    severity: str
    essay_claim: str
    source_says: str
    suggested_fix: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "sentence_id": self.sentence_id,
            "severity": self.severity,
            "essay_claim": self.essay_claim,
            "source_says": self.source_says,
            "suggested_fix": self.suggested_fix,
        }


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "status": self.status,
            "retracted": self.retracted,
            "missing_pdf": self.missing_pdf,
            "pdf_file_uri": self.pdf_file_uri,
            "title": self.title,
            "authors": list(self.authors),
            "year": self.year,
            "short_citation": self.short_citation,
            "doi": self.doi,
            "journal": self.journal,
            "locator": self.locator,
            "formatted_reference": self.formatted_reference,
            "key_findings": list(self.key_findings),
            "planned_claims": [c.to_dict() for c in self.planned_claims],
            "draft_sections": [s.to_dict() for s in self.draft_sections],
            "review_notes": [n.to_dict() for n in self.review_notes],
            "quotes": list(self.quotes),
            "printed_pages": list(self.printed_pages),
            "draft_citations": [c.to_dict() for c in self.draft_citations],
            "verification_status": self.verification_status,
            "decision_verdicts": (
                self.decision_verdicts.to_dict() if self.decision_verdicts is not None else None
            ),
            "translated_title": self.translated_title,
            "summary_localized": self.summary_localized,
            "pdf_page_index_map": dict(self.pdf_page_index_map),
            "pdf_total_pages": self.pdf_total_pages,
        }


@dataclass(frozen=True)
class SourcesCounts:
    total: int
    cited: int
    planned: int
    unused: int
    retracted: int
    missing_pdf: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "cited": self.cited,
            "planned": self.planned,
            "unused": self.unused,
            "retracted": self.retracted,
            "missing_pdf": self.missing_pdf,
        }


@dataclass(frozen=True)
class DecisionAuditLane:
    stage: str
    provider: str
    model: str
    prompt_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "provider": self.provider,
            "model": self.model,
            "prompt_version": self.prompt_version,
        }


@dataclass(frozen=True)
class DecisionAuditSummary:
    lanes: tuple[DecisionAuditLane, ...] = ()
    fallback_hop_count: int = 0
    fallback_to_local_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "lanes": [lane.to_dict() for lane in self.lanes],
            "fallback_hop_count": self.fallback_hop_count,
            "fallback_to_local_count": self.fallback_to_local_count,
        }


@dataclass(frozen=True)
class SourcesViewPayload:
    schema_version: int
    active_essay_id: str | None
    essay_title: str
    essay_question: str
    phase: str
    referencing_style: str
    referencing_style_label: str
    read_only: bool
    review_passed: bool | None
    review_is_current: bool
    projects: tuple[EssayProjectOption, ...]
    counts: SourcesCounts
    sources: tuple[SourceCardView, ...]
    empty_reason: str | None
    manuscript_revision: int | None = None
    manuscript_sha_short: str = ""
    review_sha_short: str = ""
    decision_ai_audit: DecisionAuditSummary | None = None
    activity: ActivityViewPayload | None = None
    ui_language: str = "en"
    can_trash_archived: bool = False
    trash_scope: str = ""
    trash_state_sha256: str = ""
    ai_use_declaration: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ui_language": self.ui_language,
            "active_essay_id": self.active_essay_id,
            "essay_title": self.essay_title,
            "essay_question": self.essay_question,
            "phase": self.phase,
            "referencing_style": self.referencing_style,
            "referencing_style_label": self.referencing_style_label,
            "read_only": self.read_only,
            "review_passed": self.review_passed,
            "review_is_current": self.review_is_current,
            "projects": [p.to_dict() for p in self.projects],
            "counts": self.counts.to_dict(),
            "sources": [s.to_dict() for s in self.sources],
            "empty_reason": self.empty_reason,
            "manuscript_revision": self.manuscript_revision,
            "manuscript_sha_short": self.manuscript_sha_short,
            "review_sha_short": self.review_sha_short,
            "decision_ai_audit": (
                self.decision_ai_audit.to_dict() if self.decision_ai_audit is not None else None
            ),
            "activity": self.activity.to_dict() if self.activity is not None else None,
            "can_trash_archived": self.can_trash_archived,
            "trash_scope": self.trash_scope,
            "trash_state_sha256": self.trash_state_sha256,
            "ai_use_declaration": (
                {
                    k: list(v) if isinstance(v, list) else v
                    for k, v in self.ai_use_declaration.items()
                }
                if self.ai_use_declaration is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SourcesViewPayload:
        """Parse a serialized ``SourcesViewPayload`` mapping, defaulting optional fields."""
        raw_projects = _as_seq(raw.get("projects"))
        projects = tuple(opt for item in raw_projects if (opt := _coerce_project(item)) is not None)
        raw_counts = _as_mapping(raw.get("counts")) or {}
        counts = SourcesCounts(
            total=_coerce_nonneg_int(raw_counts.get("total")) or 0,
            cited=_coerce_nonneg_int(raw_counts.get("cited")) or 0,
            planned=_coerce_nonneg_int(raw_counts.get("planned")) or 0,
            unused=_coerce_nonneg_int(raw_counts.get("unused")) or 0,
            retracted=_coerce_nonneg_int(raw_counts.get("retracted")) or 0,
            missing_pdf=_coerce_nonneg_int(raw_counts.get("missing_pdf")) or 0,
        )
        raw_passed = raw.get("review_passed")
        review_passed = raw_passed if isinstance(raw_passed, bool) else None
        raw_scope = _str(raw.get("trash_scope")).strip()
        trash_scope = raw_scope if raw_scope in {"module", "version"} else ""
        raw_trash_sha = _str(raw.get("trash_state_sha256")).strip().lower()
        trash_sha = (
            raw_trash_sha
            if len(raw_trash_sha) == 64 and all(ch in _HEX_DIGITS for ch in raw_trash_sha)
            else ""
        )
        can_trash = bool(raw.get("can_trash_archived", False)) and bool(trash_scope and trash_sha)
        raw_sources = _as_seq(raw.get("sources"))
        sources_out: list[SourceCardView] = []
        for item in raw_sources:
            m = _as_mapping(item)
            if m is None:
                continue
            sid = _str(m.get("source_id")).strip()
            if not sid:
                continue
            raw_status = _str(m.get("status"), "unused")
            status: SourceStatus
            if raw_status == "cited":
                status = "cited"
            elif raw_status == "planned":
                status = "planned"
            else:
                status = "unused"
            is_retracted = bool(m.get("retracted", False))
            is_missing = bool(m.get("missing_pdf", False))
            raw_total = (
                None if (is_retracted or is_missing) else _coerce_pos_int(m.get("pdf_total_pages"))
            )
            raw_page_map = (
                MappingProxyType({})
                if (is_retracted or is_missing)
                else _coerce_pdf_page_index_map(
                    m.get("pdf_page_index_map"),
                    total_pages=raw_total,
                )
            )
            sources_out.append(
                SourceCardView(
                    source_id=sid,
                    status=status,
                    retracted=is_retracted,
                    missing_pdf=is_missing,
                    pdf_file_uri=_validate_pdf_file_uri(m.get("pdf_file_uri")),
                    title=_str(m.get("title")).strip(),
                    authors=_str_tuple(m.get("authors")),
                    year=_str(m.get("year")).strip(),
                    short_citation=_str(m.get("short_citation")).strip(),
                    doi=_opt_str(m.get("doi")),
                    journal=_opt_str(m.get("journal")),
                    locator=_str(m.get("locator")).strip(),
                    formatted_reference=_str(m.get("formatted_reference")).strip(),
                    key_findings=_str_tuple(m.get("key_findings")),
                    planned_claims=(),
                    draft_sections=(),
                    review_notes=(),
                    quotes=_str_tuple(m.get("quotes")),
                    printed_pages=_str_tuple(m.get("printed_pages")),
                    pdf_page_index_map=raw_page_map,
                    pdf_total_pages=raw_total,
                )
            )
        return cls(
            schema_version=_coerce_nonneg_int(raw.get("schema_version"))
            or SOURCES_VIEW_SCHEMA_VERSION,
            active_essay_id=_opt_str(raw.get("active_essay_id")),
            essay_title=_str(raw.get("essay_title")).strip(),
            essay_question=_str(raw.get("essay_question")).strip(),
            phase=_str(raw.get("phase")).strip(),
            referencing_style=_str(raw.get("referencing_style"), "harvard_ctr").strip()
            or "harvard_ctr",
            referencing_style_label=_str(raw.get("referencing_style_label")).strip(),
            read_only=bool(raw.get("read_only", False)),
            review_passed=review_passed,
            review_is_current=bool(raw.get("review_is_current", False)),
            projects=projects,
            counts=counts,
            sources=tuple(sources_out),
            empty_reason=_opt_str(raw.get("empty_reason")),
            manuscript_revision=_coerce_nonneg_int(raw.get("manuscript_revision")),
            manuscript_sha_short=_short_hex_sha(raw.get("manuscript_sha_short")),
            review_sha_short=_short_hex_sha(raw.get("review_sha_short")),
            ui_language=_normalize_sources_ui_language(raw.get("ui_language", "en")),
            can_trash_archived=can_trash,
            trash_scope=trash_scope if can_trash else "",
            trash_state_sha256=trash_sha if can_trash else "",
            ai_use_declaration=_coerce_ai_use_declaration(raw.get("ai_use_declaration")),
        )


def _as_mapping(value: SupportsToDict | Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        mapped = to_dict()
        if isinstance(mapped, Mapping):
            return mapped
    return None


def _as_seq(value: object) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        return ()
    return value


def _str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _opt_str(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _str_tuple(value: object) -> tuple[str, ...]:
    out: list[str] = []
    for item in _as_seq(value):
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.append(text)
    return tuple(out)


def _has_forbidden_control_or_bidi(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _percent_decode_strict(raw_path: str) -> str | None:
    out = bytearray()
    i = 0
    length = len(raw_path)
    while i < length:
        ch = raw_path[i]
        if ch == "%":
            if i + 2 >= length:
                return None
            h1 = raw_path[i + 1]
            h2 = raw_path[i + 2]
            if h1 not in _HEX_DIGITS or h2 not in _HEX_DIGITS:
                return None
            out.append(int(h1 + h2, 16))
            i += 3
        else:
            if 0xD800 <= ord(ch) <= 0xDFFF:
                return None
            try:
                out.extend(ch.encode("utf-8"))
            except UnicodeEncodeError:
                return None
            i += 1
    try:
        return out.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None


def _validate_pdf_file_uri(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    if not raw.startswith("file:///"):
        return None
    if any(tok in raw for tok in ("\\", "?", "#", "%25")):
        return None
    if _has_forbidden_control_or_bidi(raw):
        return None
    decoded = _percent_decode_strict(raw[7:])
    if decoded is None:
        return None
    if "\\" in decoded or _has_forbidden_control_or_bidi(decoded):
        return None
    if not decoded.startswith("/") or decoded.startswith("//"):
        return None
    segments = decoded.split("/")
    if any(seg == ".." or seg.startswith(".") for seg in segments if seg):
        return None
    filename = segments[-1]
    if not filename or filename.lower() == ".pdf" or not filename.lower().endswith(".pdf"):
        return None
    return raw


def _is_obvious_corporate_author(cleaned: str) -> bool:
    tokens = cleaned.split()
    if not tokens:
        return False
    if cleaned.casefold() in _KNOWN_ORGS:
        return True
    letters = [ch for ch in cleaned if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        return True
    if _CORP_AUTHOR_WORD_RE.search(cleaned) is not None:
        return True
    if len(tokens) >= 3 and any(tok.casefold() in _CORP_CONNECTOR_TOKENS for tok in tokens[1:-1]):
        return True
    return False


def _author_surname(author: str) -> str:
    cleaned = " ".join(author.split()).strip().rstrip(",").strip()
    if not cleaned:
        return ""
    if _is_obvious_corporate_author(cleaned):
        return cleaned
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip()
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def _short_citation(source_id: str, authors: tuple[str, ...], year: str) -> str:
    surnames = [s for s in (_author_surname(a) for a in authors) if s]
    year_text = year.strip() or "n.d."
    if not surnames:
        return f"{source_id} ({year_text})"
    if len(surnames) == 1:
        lead = surnames[0]
    elif len(surnames) == 2:
        lead = f"{surnames[0]} & {surnames[1]}"
    else:
        lead = f"{surnames[0]} et al."
    return f"{lead} ({year_text})"


def _source_sort_key(source_id: str) -> tuple[int, int, str]:
    match = _SOURCE_ID_NUM_RE.match(source_id)
    if match:
        return (0, int(match.group(1)), source_id)
    return (1, 0, source_id)


def _coerce_project(
    item: EssayProjectOption | SupportsToDict | Mapping[str, Any],
) -> EssayProjectOption | None:
    if isinstance(item, EssayProjectOption):
        return item
    m = _as_mapping(item)
    if m is None:
        return None
    essay_id = _str(m.get("essay_id")).strip()
    if not essay_id:
        return None
    return EssayProjectOption(
        essay_id=essay_id,
        module=_str(m.get("module")).strip(),
        title=_str(m.get("title")).strip(),
        phase=_str(m.get("phase")).strip(),
        version_archived=bool(m.get("version_archived", False)),
        status_label=_str(m.get("status_label")).strip(),
        read_only=bool(m.get("read_only", False)),
    )


def _bound_citation_text(raw: str) -> str:
    collapsed = " ".join(raw.split())
    if len(collapsed) > MAX_DRAFT_CITATION_CHARS:
        return f"{collapsed[: MAX_DRAFT_CITATION_CHARS - 1]}…"
    return collapsed


def _collect_draft_usage(
    manuscript_map: Mapping[str, Any] | None,
) -> tuple[
    dict[str, tuple[SourceUsageSection, ...]],
    dict[str, str],
    dict[str, tuple[SourceDraftCitation, ...]],
]:
    if manuscript_map is None:
        return {}, {}, {}

    section_headings: dict[str, str] = {}
    # source_id -> section_id -> (heading, pages_list, pages_seen, counter)
    per_source: dict[str, dict[str, tuple[str, list[str], set[str], list[int]]]] = {}
    citations_by_source: dict[str, list[SourceDraftCitation]] = {}

    def _record(source_id: str, sec_id: str, heading: str, page: str | None) -> None:
        sec_map = per_source.setdefault(source_id, {})
        entry = sec_map.get(sec_id)
        if entry is None:
            pages: list[str] = []
            seen: set[str] = set()
            counter = [0]
            entry = (heading, pages, seen, counter)
            sec_map[sec_id] = entry
        _, pages, seen, counter = entry
        counter[0] += 1
        if page is not None and page not in seen:
            seen.add(page)
            pages.append(page)

    def _append_citation(
        source_id: str,
        sec_id: str,
        heading: str,
        sentence_id: str | None,
        text: str,
        pages: list[str],
        kind: Literal["sentence", "visual"],
    ) -> None:
        if not text:
            return
        bucket = citations_by_source.setdefault(source_id, [])
        if len(bucket) >= MAX_DRAFT_CITATIONS_PER_SOURCE:
            return
        joined_pages = ", ".join(pages) if pages else None
        bucket.append(
            SourceDraftCitation(
                section_id=sec_id,
                section_heading=heading,
                sentence_id=sentence_id,
                text=text,
                page=joined_pages,
                kind=kind,
            )
        )

    def _record_page_order(pages_by_sid: dict[str, list[str]], sid: str, page: str | None) -> None:
        sid_pages = pages_by_sid.setdefault(sid, [])
        if page is not None and page not in sid_pages:
            sid_pages.append(page)

    for raw_sec in _as_seq(manuscript_map.get("sections")):
        sec = _as_mapping(raw_sec)
        if sec is None:
            continue
        sec_id = _str(sec.get("section_id")).strip()
        heading = _str(sec.get("heading")).strip()
        if sec_id:
            section_headings[sec_id] = heading

        for raw_para in _as_seq(sec.get("paragraphs")):
            for raw_unit in _as_seq(raw_para):
                unit = _as_mapping(raw_unit)
                if unit is None:
                    continue
                locked_ids: set[str] = set()
                unit_pages_by_sid: dict[str, list[str]] = {}
                for raw_anchor in _as_seq(unit.get("locked_citations")):
                    anchor = _as_mapping(raw_anchor)
                    if anchor is None:
                        continue
                    sid = _str(anchor.get("source_id")).strip()
                    if sid:
                        page = _opt_str(anchor.get("page"))
                        locked_ids.add(sid)
                        _record(sid, sec_id, heading, page)
                        _record_page_order(unit_pages_by_sid, sid, page)
                text = _str(unit.get("text"))
                for match in _MARKER_RE.finditer(text):
                    sid = match.group(1)
                    if sid not in locked_ids:
                        _record(sid, sec_id, heading, None)
                        _record_page_order(unit_pages_by_sid, sid, None)
                cleaned_text = _bound_citation_text(text)
                if cleaned_text:
                    unit_id = _opt_str(unit.get("sentence_id"))
                    for sid, sid_pages in unit_pages_by_sid.items():
                        _append_citation(
                            sid, sec_id, heading, unit_id, cleaned_text, sid_pages, "sentence"
                        )

        for raw_visual in _as_seq(sec.get("visuals")):
            visual = _as_mapping(raw_visual)
            if visual is None:
                continue
            label_ids: set[str] = set()
            visual_pages_by_sid: dict[str, list[str]] = {}
            for raw_anchor in _as_seq(visual.get("label_citations")):
                anchor = _as_mapping(raw_anchor)
                if anchor is None:
                    continue
                sid = _str(anchor.get("source_id")).strip()
                if sid:
                    page = _opt_str(anchor.get("page"))
                    label_ids.add(sid)
                    _record(sid, sec_id, heading, page)
                    _record_page_order(visual_pages_by_sid, sid, page)
            caption = _str(visual.get("caption"))
            label = _str(visual.get("label"))
            source_note = _str(visual.get("source_note"))
            visual_text = " ".join((label, caption, source_note))
            for match in _MARKER_RE.finditer(visual_text):
                sid = match.group(1)
                if sid not in label_ids:
                    _record(sid, sec_id, heading, None)
                    _record_page_order(visual_pages_by_sid, sid, None)
            chosen_raw = next(
                (part for part in (caption, label, source_note) if part.strip()),
                "",
            )
            cleaned_visual = _bound_citation_text(chosen_raw)
            if cleaned_visual:
                visual_id = _opt_str(visual.get("visual_id"))
                for sid, sid_pages in visual_pages_by_sid.items():
                    _append_citation(
                        sid, sec_id, heading, visual_id, cleaned_visual, sid_pages, "visual"
                    )

    result: dict[str, tuple[SourceUsageSection, ...]] = {}
    for sid, sec_map in per_source.items():
        result[sid] = tuple(
            SourceUsageSection(
                section_id=sec_id,
                heading=heading,
                pages=tuple(pages),
                citation_count=counter[0],
            )
            for sec_id, (heading, pages, _seen, counter) in sec_map.items()
        )
    citations_tuple_map = {sid: tuple(items) for sid, items in citations_by_source.items()}
    return result, section_headings, citations_tuple_map


def _compute_verification_status(
    *,
    status: SourceStatus,
    review_notes: tuple[SourceReviewNote, ...],
    review_passed: bool | None,
    review_is_current: bool,
) -> SourceVerificationStatus | None:
    if review_notes:
        return "review_flagged"
    if status != "cited":
        return None
    if review_passed is None:
        return "unreviewed"
    if not review_is_current:
        return "review_outdated"
    if review_passed:
        return "reviewed_supported"
    return "review_no_flags"


def _collect_planned_claims(
    claim_graph_map: Mapping[str, Any] | None,
    section_headings: Mapping[str, str],
    *,
    use_localized: bool = False,
) -> dict[str, tuple[SourceUsageClaim, ...]]:
    if claim_graph_map is None:
        return {}

    per_source: dict[str, list[SourceUsageClaim]] = {}
    for raw_node in _as_seq(claim_graph_map.get("nodes")):
        node = _as_mapping(raw_node)
        if node is None:
            continue
        claim_id = _str(node.get("claim_id")).strip()
        sec_id = _str(node.get("section_id")).strip()
        loc_heading = (
            _strip_control_and_bidi(_str(node.get("heading_localized"))).strip()
            if use_localized
            else ""
        )
        heading = loc_heading or section_headings.get(sec_id, "")
        move = _str(node.get("rhetorical_move")).strip()
        loc_claim = (
            _strip_control_and_bidi(_str(node.get("claim_text_localized"))).strip()
            if use_localized
            else ""
        )
        claim_text = loc_claim or _str(node.get("claim_text")).strip()
        for raw_ref in _as_seq(node.get("evidence_refs")):
            ref = _as_mapping(raw_ref)
            if ref is None:
                continue
            sid = _str(ref.get("source_id")).strip()
            if not sid:
                continue
            per_source.setdefault(sid, []).append(
                SourceUsageClaim(
                    claim_id=claim_id,
                    section_id=sec_id,
                    section_heading=heading,
                    rhetorical_move=move,
                    claim_text=claim_text,
                    page=_opt_str(ref.get("page")),
                    quote_or_fact=_str(ref.get("quote_or_fact")).strip(),
                )
            )
    return {sid: tuple(items) for sid, items in per_source.items()}


def _collect_review_notes(
    verdict_map: Mapping[str, Any] | None,
) -> dict[str, tuple[SourceReviewNote, ...]]:
    if verdict_map is None:
        return {}

    per_source: dict[str, list[SourceReviewNote]] = {}
    for raw_note in _as_seq(verdict_map.get("claim_support_notes")):
        note = _as_mapping(raw_note)
        if note is None:
            continue
        sid = _str(note.get("source_id")).strip()
        if not sid:
            continue
        per_source.setdefault(sid, []).append(
            SourceReviewNote(
                section_id=_str(note.get("section_id")).strip(),
                sentence_id=_opt_str(note.get("sentence_id")),
                severity=_str(note.get("severity"), "advisory").strip() or "advisory",
                essay_claim=_str(note.get("essay_claim")).strip(),
                source_says=_str(note.get("source_says")).strip(),
                suggested_fix=_str(note.get("suggested_fix")).strip(),
            )
        )
    return {sid: tuple(items) for sid, items in per_source.items()}


def _split_pages(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(token for part in raw.split(",") if (token := part.strip()))


def _match_planned_claim_backing(
    cit: SourceDraftCitation,
    planned_claims: tuple[SourceUsageClaim, ...],
) -> tuple[str, str | None]:
    with_backing = [c for c in planned_claims if c.quote_or_fact.strip()]
    if not with_backing:
        return "", None
    in_section = [c for c in with_backing if cit.section_id and c.section_id == cit.section_id]
    cit_pages = _split_pages(cit.page)
    if cit_pages:
        cit_page_set = set(cit_pages)
        for claim in in_section:
            if cit_page_set.intersection(_split_pages(claim.page)):
                return claim.quote_or_fact.strip(), claim.page
        if len(in_section) == 1 and not _split_pages(in_section[0].page):
            return in_section[0].quote_or_fact.strip(), in_section[0].page
        if not in_section:
            by_page = [
                claim
                for claim in with_backing
                if cit_page_set.intersection(_split_pages(claim.page))
            ]
            if len(by_page) == 1:
                return by_page[0].quote_or_fact.strip(), by_page[0].page
        return "", None
    if len(in_section) == 1:
        return in_section[0].quote_or_fact.strip(), in_section[0].page
    return "", None


def _has_any_float(value: Any, *, max_depth: int = 32) -> bool:
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        cur, depth = stack.pop()
        if isinstance(cur, float):
            return True
        if isinstance(cur, SourceDecisionVerdicts):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            stack.extend(
                (
                    (cur.supported, next_depth),
                    (cur.overclaims, next_depth),
                    (cur.contradicted, next_depth),
                    (cur.not_addressed, next_depth),
                    (cur.uncertain, next_depth),
                )
            )
        elif isinstance(cur, DecisionAuditSummary):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            stack.extend(
                (
                    (cur.lanes, next_depth),
                    (cur.fallback_hop_count, next_depth),
                    (cur.fallback_to_local_count, next_depth),
                )
            )
        elif isinstance(cur, DecisionAuditLane):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            stack.extend(
                (
                    (cur.stage, next_depth),
                    (cur.provider, next_depth),
                    (cur.model, next_depth),
                    (cur.prompt_version, next_depth),
                )
            )
        elif isinstance(cur, Mapping):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            for k, v in cur.items():
                stack.append((k, next_depth))
                stack.append((v, next_depth))
        elif isinstance(cur, (list, tuple, set, frozenset)):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            for item in cur:
                stack.append((item, next_depth))
    return False


def _clean_audit_token(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    if _has_forbidden_control_or_bidi(raw):
        return ""
    cleaned = raw.strip()
    if len(cleaned) > _MAX_AUDIT_TOKEN_CHARS:
        return cleaned[:_MAX_AUDIT_TOKEN_CHARS]
    return cleaned


_AUDIT_STAGE_RANK: Final[dict[str, int]] = {
    stage: idx for idx, stage in enumerate(_AUDIT_STAGE_ORDER)
}


def _normalize_audit_lane(
    stage: object,
    provider: object,
    model: object,
    prompt_version: object = "",
) -> DecisionAuditLane | None:
    if not isinstance(stage, str) or stage not in _AUDIT_STAGE_RANK:
        return None
    clean_provider = _clean_audit_token(provider)
    clean_model = _clean_audit_token(model)
    if not clean_provider or not clean_model:
        return None
    clean_prompt = _clean_audit_token(prompt_version)
    return DecisionAuditLane(
        stage=stage,
        provider=clean_provider,
        model=clean_model,
        prompt_version=clean_prompt,
    )


def _finalize_audit_summary(
    raw_lanes: list[DecisionAuditLane],
    hop_count: int,
    local_count: int,
) -> DecisionAuditSummary | None:
    deduped: list[DecisionAuditLane] = []
    seen: set[tuple[str, str, str, str]] = set()
    for lane in raw_lanes:
        key = (lane.stage, lane.provider, lane.model, lane.prompt_version)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(lane)
    deduped.sort(key=lambda lane: _AUDIT_STAGE_RANK[lane.stage])
    safe_hop = max(0, hop_count)
    safe_local = min(max(0, local_count), safe_hop)
    if not deduped and safe_hop == 0:
        return None
    return DecisionAuditSummary(
        lanes=tuple(deduped),
        fallback_hop_count=safe_hop,
        fallback_to_local_count=safe_local,
    )


def _coerce_decision_ai_audit(raw: object) -> DecisionAuditSummary | None:
    if raw is None or _has_any_float(raw):
        return None
    if isinstance(raw, DecisionAuditSummary):
        lanes_from_obj: list[DecisionAuditLane] = []
        raw_lane_seq: Any = raw.lanes
        if not isinstance(raw_lane_seq, (str, bytes)) and isinstance(raw_lane_seq, Sequence):
            for entry in raw_lane_seq:
                if not isinstance(entry, DecisionAuditLane):
                    continue
                normalized = _normalize_audit_lane(
                    entry.stage,
                    entry.provider,
                    entry.model,
                    entry.prompt_version,
                )
                if normalized is not None:
                    lanes_from_obj.append(normalized)
        hop_int = _coerce_nonneg_int(raw.fallback_hop_count)
        local_int = _coerce_nonneg_int(raw.fallback_to_local_count)
        return _finalize_audit_summary(
            lanes_from_obj,
            hop_int if hop_int is not None else 0,
            local_int if local_int is not None else 0,
        )
    if not isinstance(raw, Mapping):
        return None

    lanes_out: list[DecisionAuditLane] = []
    raw_lanes = raw.get("lanes")
    if isinstance(raw_lanes, Mapping):
        for stage in _AUDIT_STAGE_ORDER:
            raw_entries = raw_lanes.get(stage)
            if isinstance(raw_entries, (str, bytes)) or not isinstance(raw_entries, Sequence):
                continue
            for item in raw_entries:
                if not isinstance(item, Mapping):
                    continue
                normalized = _normalize_audit_lane(
                    stage,
                    item.get("provider"),
                    item.get("model"),
                    item.get("prompt_version"),
                )
                if normalized is not None:
                    lanes_out.append(normalized)

    hop_count = 0
    local_count = 0
    raw_hops = raw.get("fallback_hops")
    if not isinstance(raw_hops, (str, bytes)) and isinstance(raw_hops, Sequence):
        for hop in raw_hops:
            if not isinstance(hop, Mapping):
                continue
            hop_count += 1
            if hop.get("fallback_to_local") is True:
                local_count += 1

    return _finalize_audit_summary(lanes_out, hop_count, local_count)


def _short_hex_sha(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if _HEX_PREFIX_RE.match(cleaned):
        return cleaned[:8]
    return ""


def _coerce_nonneg_int(raw: object) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return None
    return raw


def _coerce_pos_int(raw: object, *, max_value: int = _MAX_PDF_PAGE_NUMBER) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > max_value:
        return None
    return raw


def _coerce_pdf_page_index_map(
    raw: object,
    *,
    total_pages: int | None = None,
) -> Mapping[str, int]:
    if not isinstance(raw, Mapping) or _has_any_float(raw):
        return MappingProxyType({})
    out: dict[str, int] = {}
    for raw_key, raw_val in raw.items():
        if not isinstance(raw_key, str):
            continue
        label = _strip_control_and_bidi(raw_key).strip()
        if not label or len(label) > _MAX_PDF_PAGE_LABEL_CHARS:
            continue
        page_num = _coerce_pos_int(raw_val)
        if page_num is None:
            continue
        if total_pages is not None and page_num > total_pages:
            continue
        out[label] = page_num
        if len(out) >= _MAX_PDF_PAGE_INDEX_ENTRIES:
            break
    return MappingProxyType(out)


def _clean_declaration_text(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    bounded = _strip_control_and_bidi(raw[: max(max_chars * 4, 2048)])
    cleaned = _DECL_LOCAL_PATH_RE.sub("", bounded)
    cleaned = _DECL_HEX_HASH_RE.sub("", cleaned)
    collapsed = " ".join(cleaned.split()).strip()
    if len(collapsed) > max_chars:
        return f"{collapsed[: max_chars - 1].rstrip()}…"
    return collapsed


def _clean_declaration_token_list(raw: object) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in _as_seq(raw):
        if not isinstance(item, str):
            continue
        token = _strip_control_and_bidi(item).strip()
        if not token or len(token) > 64 or token in seen:
            continue
        seen.add(token)
        out.append(token)
        if len(out) >= _MAX_DECLARATION_LIST_ITEMS:
            break
    return out


def _coerce_ai_use_declaration(raw: object) -> dict[str, Any] | None:
    if raw is None or not isinstance(raw, Mapping) or _has_any_float(raw):
        return None
    statement = _clean_declaration_text(
        raw.get("statement"), max_chars=_MAX_DECLARATION_STATEMENT_CHARS
    )
    if not statement:
        return None
    raw_genre = _strip_control_and_bidi(_str(raw.get("genre"))).strip().casefold()
    genre = raw_genre if raw_genre in _VALID_DECLARATION_GENRES else "essay"
    return {
        "essay_id": _clean_declaration_text(raw.get("essay_id"), max_chars=128),
        "question": _clean_declaration_text(
            raw.get("question"), max_chars=_MAX_DECLARATION_QUESTION_CHARS
        ),
        "genre": genre,
        "body_words": _coerce_nonneg_int(raw.get("body_words")) or 0,
        "statement": statement,
        "stages_assisted": _clean_declaration_token_list(raw.get("stages_assisted")),
        "opened_pdf_count": _coerce_nonneg_int(raw.get("opened_pdf_count")) or 0,
        "cited_source_count": _coerce_nonneg_int(raw.get("cited_source_count")) or 0,
        "checkpoints_approved": _clean_declaration_token_list(raw.get("checkpoints_approved")),
        "student_voice_notes_used": _coerce_nonneg_int(raw.get("student_voice_notes_used")) or 0,
        "review_passed": bool(raw.get("review_passed", False)),
        "student_approved": bool(raw.get("student_approved", False)),
        "unverified_citations_exported": (
            _coerce_nonneg_int(raw.get("unverified_citations_exported")) or 0
        ),
    }


def _coerce_source_decision_verdicts(raw: object) -> SourceDecisionVerdicts | None:
    if raw is None or _has_any_float(raw):
        return None
    if isinstance(raw, SourceDecisionVerdicts):
        supported = _coerce_nonneg_int(raw.supported) or 0
        overclaims = _coerce_nonneg_int(raw.overclaims) or 0
        contradicted = _coerce_nonneg_int(raw.contradicted) or 0
        not_addressed = _coerce_nonneg_int(raw.not_addressed) or 0
        uncertain = _coerce_nonneg_int(raw.uncertain) or 0
    elif isinstance(raw, Mapping):
        supported = _coerce_nonneg_int(raw.get("supported")) or 0
        overclaims = _coerce_nonneg_int(raw.get("overclaims")) or 0
        contradicted = _coerce_nonneg_int(raw.get("contradicted")) or 0
        not_addressed = _coerce_nonneg_int(raw.get("not_addressed")) or 0
        uncertain = _coerce_nonneg_int(raw.get("uncertain")) or 0
    else:
        return None
    result = SourceDecisionVerdicts(
        supported=supported,
        overclaims=overclaims,
        contradicted=contradicted,
        not_addressed=not_addressed,
        uncertain=uncertain,
    )
    return result if result.total > 0 else None


def build_sources_view(
    *,
    contract: SupportsToDict | Mapping[str, Any] | None = None,
    evidence: SupportsToDict | Mapping[str, Any] | None = None,
    claim_graph: SupportsToDict | Mapping[str, Any] | None = None,
    manuscript: SupportsToDict | Mapping[str, Any] | None = None,
    review_verdict: SupportsToDict | Mapping[str, Any] | None = None,
    projects: Sequence[EssayProjectOption | SupportsToDict | Mapping[str, Any]] = (),
    formatted_references_by_id: Mapping[str, str] | None = None,
    short_citations_by_id: Mapping[str, str] | None = None,
    pdf_file_uris_by_id: Mapping[str, str | None] | None = None,
    missing_pdf_ids: Collection[str] | None = None,
    pdf_page_index_maps_by_id: Mapping[str, Mapping[str, int]] | None = None,
    pdf_total_pages_by_id: Mapping[str, int | None] | None = None,
    active_essay_id: str | None = None,
    phase: str = "",
    referencing_style: str | None = None,
    referencing_style_label: str | None = None,
    read_only: bool = False,
    decision_ai_audit: DecisionAuditSummary | Mapping[str, Any] | None = None,
    decision_verdicts_by_id: Mapping[str, SourceDecisionVerdicts | Mapping[str, Any]] | None = None,
    activity: ActivityViewPayload | None = None,
    ui_language: str = "en",
    can_trash_archived: bool = False,
    trash_scope: str = "",
    trash_state_sha256: str = "",
    ai_use_declaration: Mapping[str, Any] | None = None,
) -> SourcesViewPayload:
    """Build a JSON-safe Sources & Citations view model from IR mappings or models."""
    contract_map = _as_mapping(contract)
    evidence_map = _as_mapping(evidence)
    claim_graph_map = _as_mapping(claim_graph)
    manuscript_map = _as_mapping(manuscript)
    verdict_map = _as_mapping(review_verdict)

    project_options = tuple(opt for item in projects if (opt := _coerce_project(item)) is not None)
    active_id = (
        active_essay_id.strip()
        if isinstance(active_essay_id, str) and active_essay_id.strip()
        else None
    )

    norm_lang = _normalize_sources_ui_language(ui_language)
    use_localized = norm_lang != "en"
    active_project = next((p for p in project_options if p.essay_id == active_id), None)
    loc_title = (
        _strip_control_and_bidi(_str(contract_map.get("title_localized"))).strip()
        if use_localized and contract_map is not None
        else ""
    )
    loc_question = (
        _strip_control_and_bidi(_str(contract_map.get("question_localized"))).strip()
        if use_localized and contract_map is not None
        else ""
    )
    essay_title = (
        loc_title
        or (_str(manuscript_map.get("title")).strip() if manuscript_map is not None else "")
        or (active_project.title if active_project is not None else "")
    )
    essay_question = loc_question or (
        _str(contract_map.get("question")).strip() if contract_map is not None else ""
    )

    resolved_style = (
        referencing_style.strip()
        if isinstance(referencing_style, str) and referencing_style.strip()
        else (
            _str(contract_map.get("referencing_style")).strip() if contract_map is not None else ""
        )
        or "harvard_ctr"
    )
    resolved_style_label = (
        referencing_style_label.strip()
        if isinstance(referencing_style_label, str) and referencing_style_label.strip()
        else _STYLE_LABELS.get(resolved_style, resolved_style)
    )

    verdict_passed_raw = verdict_map.get("passed") if verdict_map is not None else None
    review_passed: bool | None = (
        verdict_passed_raw if isinstance(verdict_passed_raw, bool) else None
    )
    verdict_sha = _str(verdict_map.get("ir_sha256")).strip() if verdict_map is not None else ""
    manuscript_sha = (
        _str(manuscript_map.get("ir_sha256")).strip() if manuscript_map is not None else ""
    )
    review_is_current = bool(verdict_sha and manuscript_sha and verdict_sha == manuscript_sha)

    draft_by_id, section_headings, draft_citations_by_id = _collect_draft_usage(manuscript_map)
    planned_by_id = _collect_planned_claims(
        claim_graph_map, section_headings, use_localized=use_localized
    )
    review_by_id = _collect_review_notes(verdict_map)

    if isinstance(missing_pdf_ids, (str, bytes)):
        raise TypeError("missing_pdf_ids must be a collection of source ID strings, not str/bytes")

    refs_map = formatted_references_by_id or {}
    short_map = short_citations_by_id or {}
    uris_map = pdf_file_uris_by_id or {}
    page_maps = pdf_page_index_maps_by_id or {}
    total_pages_map = pdf_total_pages_by_id or {}
    verdicts_map = decision_verdicts_by_id or {}
    missing_set = frozenset(missing_pdf_ids) if missing_pdf_ids is not None else frozenset()

    raw_records = _as_seq(evidence_map.get("records")) if evidence_map is not None else ()
    cards: list[SourceCardView] = []
    for raw_rec in raw_records:
        rec = _as_mapping(raw_rec)
        if rec is None:
            continue
        sid = _str(rec.get("source_id")).strip()
        if not sid:
            continue
        authors = _str_tuple(rec.get("authors"))
        year = _str(rec.get("year")).strip()
        draft_sections = draft_by_id.get(sid, ())
        planned_claims = planned_by_id.get(sid, ())
        review_notes = review_by_id.get(sid, ())
        raw_draft_citations = draft_citations_by_id.get(sid, ())
        draft_citations = tuple(
            SourceDraftCitation(
                section_id=cit.section_id,
                section_heading=cit.section_heading,
                sentence_id=cit.sentence_id,
                text=cit.text,
                page=cit.page,
                kind=cit.kind,
                backing_quote=backing_quote,
                backing_page=backing_page,
            )
            for cit in raw_draft_citations
            for backing_quote, backing_page in (_match_planned_claim_backing(cit, planned_claims),)
        )
        if draft_sections:
            status: SourceStatus = "cited"
        elif planned_claims:
            status = "planned"
        else:
            status = "unused"
        verification_status = _compute_verification_status(
            status=status,
            review_notes=review_notes,
            review_passed=review_passed,
            review_is_current=review_is_current,
        )
        decision_verdicts = _coerce_source_decision_verdicts(verdicts_map.get(sid))
        is_retracted = bool(rec.get("retracted", False))
        is_missing = sid in missing_set
        pdf_uri = None if is_missing else _validate_pdf_file_uri(uris_map.get(sid))
        pdf_total_pages = (
            None if (is_missing or is_retracted) else _coerce_pos_int(total_pages_map.get(sid))
        )
        pdf_page_index_map = (
            MappingProxyType({})
            if (is_missing or is_retracted)
            else _coerce_pdf_page_index_map(
                page_maps.get(sid),
                total_pages=pdf_total_pages,
            )
        )
        cards.append(
            SourceCardView(
                source_id=sid,
                status=status,
                retracted=is_retracted,
                missing_pdf=is_missing,
                pdf_file_uri=pdf_uri,
                title=_str(rec.get("title")).strip(),
                authors=authors,
                year=year,
                short_citation=(
                    _strip_control_and_bidi(_str(short_map.get(sid))).strip()
                    or _short_citation(sid, authors, year)
                ),
                doi=_opt_str(rec.get("doi")),
                journal=_opt_str(rec.get("journal")),
                locator=_str(rec.get("locator")).strip(),
                formatted_reference=_str(refs_map.get(sid)).strip(),
                key_findings=_str_tuple(rec.get("key_findings")),
                planned_claims=planned_claims,
                draft_sections=draft_sections,
                review_notes=review_notes,
                quotes=_str_tuple(rec.get("quotes")),
                printed_pages=_str_tuple(rec.get("printed_pages")),
                draft_citations=draft_citations,
                verification_status=verification_status,
                decision_verdicts=decision_verdicts,
                translated_title=(
                    _strip_control_and_bidi(_str(rec.get("translated_title"))).strip()
                    if use_localized
                    else ""
                ),
                summary_localized=(
                    _strip_control_and_bidi(_str(rec.get("summary_localized"))).strip()
                    if use_localized
                    else ""
                ),
                pdf_page_index_map=pdf_page_index_map,
                pdf_total_pages=pdf_total_pages,
            )
        )

    cards.sort(key=lambda c: _source_sort_key(c.source_id))
    sources_tuple = tuple(cards)
    counts = SourcesCounts(
        total=len(sources_tuple),
        cited=sum(1 for c in sources_tuple if c.status == "cited"),
        planned=sum(1 for c in sources_tuple if c.status == "planned"),
        unused=sum(1 for c in sources_tuple if c.status == "unused"),
        retracted=sum(1 for c in sources_tuple if c.retracted),
        missing_pdf=sum(1 for c in sources_tuple if c.missing_pdf),
    )

    empty_reason: str | None = None
    if not sources_tuple:
        if active_id is None and not project_options:
            empty_reason = "No essay projects found yet."
        elif active_id is None:
            empty_reason = "Select an essay project to view its sources."
        else:
            empty_reason = "No verified sources have been saved for this essay yet."

    manuscript_revision = (
        _coerce_nonneg_int(manuscript_map.get("revision")) if manuscript_map is not None else None
    )
    manuscript_sha_short = _short_hex_sha(manuscript_sha)
    review_sha_short = _short_hex_sha(verdict_sha)
    audit_summary = _coerce_decision_ai_audit(decision_ai_audit)

    return SourcesViewPayload(
        schema_version=SOURCES_VIEW_SCHEMA_VERSION,
        active_essay_id=active_id,
        essay_title=essay_title,
        essay_question=essay_question,
        phase=phase.strip(),
        referencing_style=resolved_style,
        referencing_style_label=resolved_style_label,
        read_only=bool(read_only),
        review_passed=review_passed,
        review_is_current=review_is_current,
        projects=project_options,
        counts=counts,
        sources=sources_tuple,
        empty_reason=empty_reason,
        manuscript_revision=manuscript_revision,
        manuscript_sha_short=manuscript_sha_short,
        review_sha_short=review_sha_short,
        decision_ai_audit=audit_summary,
        activity=activity,
        ui_language=_normalize_sources_ui_language(ui_language),
        can_trash_archived=bool(can_trash_archived),
        trash_scope=trash_scope if trash_scope in {"module", "version"} else "",
        trash_state_sha256=trash_state_sha256 if len(trash_state_sha256) == 64 else "",
        ai_use_declaration=_coerce_ai_use_declaration(ai_use_declaration),
    )
