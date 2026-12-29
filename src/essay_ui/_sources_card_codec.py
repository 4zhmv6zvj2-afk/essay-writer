"""Pure coercion helpers for ``SourceCardView`` fields and legacy saved payloads."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_enum,
    clean_text,
    dataclass_to_dict,
)
from essay_ui._model_helpers import (
    clean_opt_str as _opt_str,
)
from essay_ui._model_helpers import (
    clean_str as _str,
)
from essay_ui._model_helpers import (
    clean_str_tuple as _str_tuple,
)
from essay_ui._model_helpers import (
    has_float_value as _has_any_float,
)
from essay_ui.activity_text import strip_control_and_bidi as _strip_control_and_bidi

VALID_TITLE_CASINGS: Final[frozenset[str]] = frozenset({"raw", "sentence", "title"})
VALID_CITATION_VERDICTS: Final[frozenset[str]] = frozenset(
    {"", "ready", "needs_input", "refused", "manual_unverified"}
)
VALID_SOURCE_ORIGINS: Final[frozenset[str]] = frozenset(
    {"", "crossref", "openalex", "pdf", "user_entered", "unverified"}
)
VALID_DIAG_SEVERITIES: Final[frozenset[str]] = frozenset({"error", "warning", "info"})
MAX_CITATION_DIAGNOSTICS: Final[int] = 20
MAX_MISSING_FIELDS: Final[int] = 20
MAX_MANUAL_IN_TEXT_CHARS: Final[int] = 200
MAX_MANUAL_REFERENCE_CHARS: Final[int] = 2_000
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


@dataclass(frozen=True)
class SourceManualCitation:
    in_text: str
    reference_text: str

    def to_dict(self) -> dict[str, str]:
        return {"in_text": self.in_text, "reference_text": self.reference_text}


@dataclass(frozen=True)
class SourceCitationDiagnostic:
    code: str
    severity: str
    message: str
    location: str = ""
    source_id: str = ""
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


def coerce_title_casing(raw: object) -> str:
    """Normalize a serialized ``title_casing`` value, defaulting unknown entries to ``'raw'``."""
    return clean_enum(raw, VALID_TITLE_CASINGS, "raw")


def coerce_citation_verdict(raw: object) -> str:
    """Normalize a serialized ``citation_verdict`` value to a canonical token or ``''``."""
    return clean_enum(raw, VALID_CITATION_VERDICTS, "")


def coerce_source_origin(raw: object) -> str:
    """Normalize a serialized ``source_origin`` value to a canonical token or ``''``."""
    if isinstance(raw, str):
        return clean_enum(raw.strip().casefold(), VALID_SOURCE_ORIGINS, "")
    return ""


def coerce_manual_citation(raw: object) -> SourceManualCitation | None:
    """Coerce an optional active manual citation mapping into a frozen model."""
    m = as_mapping(raw)
    if m is None:
        return None
    in_text = " ".join(_strip_control_and_bidi(_str(m.get("in_text"))).split()).strip()
    ref_text = (
        _strip_control_and_bidi(_str(m.get("reference_text")))
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )
    if not in_text or not ref_text:
        return None
    return SourceManualCitation(
        in_text=in_text[:MAX_MANUAL_IN_TEXT_CHARS],
        reference_text=ref_text[:MAX_MANUAL_REFERENCE_CHARS],
    )


def coerce_citation_diagnostics(raw: object) -> tuple[SourceCitationDiagnostic, ...]:
    """Coerce and bound serialized citation diagnostics into frozen models."""
    out: list[SourceCitationDiagnostic] = []
    for item in as_seq(raw):
        if len(out) >= MAX_CITATION_DIAGNOSTICS:
            break
        m = as_mapping(item)
        if m is None:
            continue
        code = _str(m.get("code")).strip()[:64]
        message = _str(m.get("message")).strip()[:400]
        if not code and not message:
            continue
        sev = clean_enum(
            _str(m.get("severity"), "warning").strip().casefold(),
            VALID_DIAG_SEVERITIES,
            "warning",
        )
        out.append(
            SourceCitationDiagnostic(
                code=code,
                severity=sev,
                message=message or code,
                location=_str(m.get("location")).strip()[:120],
                source_id=_str(m.get("source_id")).strip()[:64],
                suggestion=_str(m.get("suggestion")).strip()[:400],
            )
        )
    return tuple(out)


def citation_meta_for(
    citation_meta_by_id: Mapping[str, Mapping[str, Any]] | None,
    source_id: str,
    *,
    fallback_origin: object = "",
) -> dict[str, Any]:
    """Extract normalized citation guardrail fields for ``source_id``."""
    raw = as_mapping(citation_meta_by_id.get(source_id)) if citation_meta_by_id else None
    if raw is None:
        return {
            "citation_style_id": "",
            "citation_section_rule_id": "",
            "citation_verdict": "",
            "source_origin": coerce_source_origin(fallback_origin),
            "missing_fields": (),
            "citation_diagnostics": (),
            "manual_citation": None,
        }
    origin = coerce_source_origin(raw.get("source_origin")) or coerce_source_origin(fallback_origin)
    return {
        "citation_style_id": _str(raw.get("citation_style_id")).strip()[:64],
        "citation_section_rule_id": _str(raw.get("citation_section_rule_id")).strip()[:64],
        "citation_verdict": coerce_citation_verdict(raw.get("citation_verdict")),
        "source_origin": origin,
        "missing_fields": _str_tuple(raw.get("missing_fields"))[:MAX_MISSING_FIELDS],
        "citation_diagnostics": coerce_citation_diagnostics(raw.get("citation_diagnostics")),
        "manual_citation": coerce_manual_citation(raw.get("manual_citation")),
    }


def title_casing_advisories_for(
    advisories_by_id: Mapping[str, Sequence[str]] | None,
    source_id: str,
) -> tuple[str, ...]:
    """Return scrubbed advisory strings for ``source_id`` from an optional lookup map."""
    if not advisories_by_id:
        return ()
    return _str_tuple(advisories_by_id.get(source_id))


def coerce_decision_verdict_counts(
    raw: object, *, coerce_nonneg_int: Any
) -> tuple[int, int, int, int, int] | None:
    """Parse non-negative integer decision verdict counts or return ``None`` when empty/invalid."""
    m = as_mapping(raw)
    if m is None:
        return None
    counts = (
        coerce_nonneg_int(m.get("supported")) or 0,
        coerce_nonneg_int(m.get("overclaims")) or 0,
        coerce_nonneg_int(m.get("contradicted")) or 0,
        coerce_nonneg_int(m.get("not_addressed")) or 0,
        coerce_nonneg_int(m.get("uncertain")) or 0,
    )
    return counts if sum(counts) > 0 else None


def _clean_declaration_text(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    bounded = _strip_control_and_bidi(raw[: max(max_chars * 4, 2048)])
    cleaned = _DECL_LOCAL_PATH_RE.sub("", bounded)
    cleaned = _DECL_HEX_HASH_RE.sub("", cleaned)
    return clean_text(cleaned, max_chars=max_chars)


def _clean_declaration_token_list(raw: object) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in as_seq(raw):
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


def coerce_ai_use_declaration(raw: object, *, coerce_nonneg_int: Any) -> dict[str, Any] | None:
    """Coerce and scrub an optional AI use declaration mapping."""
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
        "body_words": coerce_nonneg_int(raw.get("body_words")) or 0,
        "statement": statement,
        "stages_assisted": _clean_declaration_token_list(raw.get("stages_assisted")),
        "opened_pdf_count": coerce_nonneg_int(raw.get("opened_pdf_count")) or 0,
        "cited_source_count": coerce_nonneg_int(raw.get("cited_source_count")) or 0,
        "checkpoints_approved": _clean_declaration_token_list(raw.get("checkpoints_approved")),
        "student_voice_notes_used": coerce_nonneg_int(raw.get("student_voice_notes_used")) or 0,
        "review_passed": bool(raw.get("review_passed", False)),
        "student_approved": bool(raw.get("student_approved", False)),
        "unverified_citations_exported": (
            coerce_nonneg_int(raw.get("unverified_citations_exported")) or 0
        ),
    }


def parse_source_card_fields(
    item: object,
    *,
    coerce_pos_int: Any,
    coerce_page_map: Any,
    validate_pdf_uri: Any,
    empty_page_map: Mapping[str, int],
) -> dict[str, Any] | None:
    """Parse one serialized ``SourceCardView`` mapping with backward-compatible defaults."""
    m = as_mapping(item)
    if m is None:
        return None
    sid = _str(m.get("source_id")).strip()
    if not sid:
        return None
    raw_status = _str(m.get("status"), "unused")
    if raw_status == "cited":
        status = "cited"
    elif raw_status == "planned":
        status = "planned"
    else:
        status = "unused"
    is_retracted = bool(m.get("retracted", False))
    is_missing = bool(m.get("missing_pdf", False))
    raw_total = None if (is_retracted or is_missing) else coerce_pos_int(m.get("pdf_total_pages"))
    raw_page_map = (
        empty_page_map
        if (is_retracted or is_missing)
        else coerce_page_map(m.get("pdf_page_index_map"), total_pages=raw_total)
    )
    return {
        "source_id": sid,
        "status": status,
        "retracted": is_retracted,
        "missing_pdf": is_missing,
        "pdf_file_uri": validate_pdf_uri(m.get("pdf_file_uri")),
        "title": _str(m.get("title")).strip(),
        "authors": _str_tuple(m.get("authors")),
        "year": _str(m.get("year")).strip(),
        "short_citation": _str(m.get("short_citation")).strip(),
        "doi": _opt_str(m.get("doi")),
        "journal": _opt_str(m.get("journal")),
        "locator": _str(m.get("locator")).strip(),
        "formatted_reference": _str(m.get("formatted_reference")).strip(),
        "key_findings": _str_tuple(m.get("key_findings")),
        "planned_claims": (),
        "draft_sections": (),
        "review_notes": (),
        "quotes": _str_tuple(m.get("quotes")),
        "printed_pages": _str_tuple(m.get("printed_pages")),
        "pdf_page_index_map": raw_page_map,
        "pdf_total_pages": raw_total,
        "title_casing": coerce_title_casing(m.get("title_casing")),
        "title_casing_advisories": _str_tuple(m.get("title_casing_advisories")),
        "citation_style_id": _str(m.get("citation_style_id")).strip()[:64],
        "citation_section_rule_id": _str(m.get("citation_section_rule_id")).strip()[:64],
        "citation_verdict": coerce_citation_verdict(m.get("citation_verdict")),
        "source_origin": coerce_source_origin(m.get("source_origin")),
        "missing_fields": _str_tuple(m.get("missing_fields"))[:MAX_MISSING_FIELDS],
        "citation_diagnostics": coerce_citation_diagnostics(m.get("citation_diagnostics")),
        "manual_citation": coerce_manual_citation(m.get("manual_citation")),
    }


STYLE_LABELS: Final[dict[str, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}

AUDIT_STAGE_ORDER: Final[tuple[str, ...]] = (
    "claim_audit_text",
    "claim_audit_visual",
    "plan_audit",
    "discovery_rerank",
)
