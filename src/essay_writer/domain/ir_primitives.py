"""Pure, zero-I/O primitive validators, canonical JSON/hashing, and core value types for domain IR."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, Literal, cast, get_args

SCHEMA_VERSION: Final[int] = 2

Genre = Literal["essay", "report", "reflective_diary"]
ReferencingStyle = Literal["harvard_ctr", "apa7", "harvard_au"]
TitleCasing = Literal["raw", "sentence", "title"]
SourceOrigin = Literal["", "crossref", "openalex", "pdf", "user_entered", "unverified"]
VoiceMode = Literal["student_samples", "writing_sheet", "combined", "esl_plain", "standard"]
RhetoricalMove = Literal[
    "argument",
    "counter_evidence",
    "method_critique",
    "case_analysis",
    "synthesis",
]
SeedKind = Literal["bullet", "rough_sentence", "complete_sentence"]
SentenceOrigin = Literal[
    "student_complete",
    "student_repaired",
    "student_expanded",
    "quote",
    "assistant",
]
VisualKind = Literal["table", "figure"]
ChartType = Literal["", "bar", "column", "line"]
RevisionActor = Literal["student", "assistant", "system"]
GateSeverity = Literal["blocker", "advisory"]
ClaimSupportSeverity = Literal["supported", "advisory", "blocker"]
GateGroup = Literal["citation", "contract", "preservation", "stylometry", "claim_graph"]
TicketStatus = Literal["open", "resolved", "accepted_as_is", "dismissed"]

VALID_GENRES: Final[frozenset[str]] = frozenset(get_args(Genre))
VALID_REFERENCING_STYLES: Final[frozenset[str]] = frozenset(get_args(ReferencingStyle))
DEFAULT_REFERENCING_STYLE: Final[ReferencingStyle] = "harvard_ctr"
VALID_TITLE_CASINGS: Final[frozenset[str]] = frozenset(get_args(TitleCasing))
DEFAULT_TITLE_CASING: Final[TitleCasing] = "raw"
VALID_SOURCE_ORIGINS: Final[frozenset[str]] = frozenset(
    {"crossref", "openalex", "pdf", "user_entered", "unverified"}
)
DEFAULT_SOURCE_ORIGIN: Final[SourceOrigin] = ""
EVIDENCE_OPTIONAL_STR_FIELDS: Final[tuple[str, ...]] = (
    "published_date",
    "article_number",
    "subtitle",
    "container_title_short",
    "institution",
    "genre",
    "report_number",
    "organisation_abbreviation",
    "isbn",
    "issn",
    "pmid",
    "arxiv_id",
    "version",
    "archive",
    "original_date",
    "original_title",
    "short_title",
    "handle",
    "translated_title",
    "summary_localized",
    "part_label",
    "jurisdiction",
    "legal_citation",
    "court",
    "archive_id",
    "conference_name",
    "conference_location",
    "conference_date",
    "source_origin",
)
_STYLE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[\s_\-(),./]+")
_REFERENCING_STYLE_ALIASES: Final[dict[str, ReferencingStyle]] = {
    "harvard": "harvard_ctr",
    "harvard_ctr": "harvard_ctr",
    "cite_them_right": "harvard_ctr",
    "cite_them_right_harvard": "harvard_ctr",
    "harvard_cite_them_right": "harvard_ctr",
    "harvard_cite_them_right_uk": "harvard_ctr",
    "uk_harvard": "harvard_ctr",
    "harvard_au": "harvard_au",
    "australian_harvard": "harvard_au",
    "au_harvard": "harvard_au",
    "harvard_australian": "harvard_au",
    "harvard_australian_unsw": "harvard_au",
    "unsw_harvard": "harvard_au",
    "harvard_unsw": "harvard_au",
    "agps_harvard": "harvard_au",
    "harvard_agps": "harvard_au",
    "apa": "apa7",
    "apa7": "apa7",
    "apa_7": "apa7",
    "apa_7th": "apa7",
    "apa7th": "apa7",
    "apa_7th_ed": "apa7",
    "apa_7th_edition": "apa7",
    "apa7_edition": "apa7",
}
VALID_VOICE_MODES: Final[frozenset[str]] = frozenset(get_args(VoiceMode))
VALID_RHETORICAL_MOVES: Final[frozenset[str]] = frozenset(get_args(RhetoricalMove))
EVIDENCE_REQUIRED_MOVES: Final[frozenset[str]] = frozenset(
    {"argument", "counter_evidence", "method_critique", "synthesis"}
)
VALID_SEED_KINDS: Final[frozenset[str]] = frozenset(get_args(SeedKind))
VALID_SENTENCE_ORIGINS: Final[frozenset[str]] = frozenset(get_args(SentenceOrigin))
VALID_VISUAL_KINDS: Final[frozenset[str]] = frozenset(get_args(VisualKind))
VALID_CHART_TYPES: Final[frozenset[str]] = frozenset(get_args(ChartType))
VALID_ACTORS: Final[frozenset[str]] = frozenset(get_args(RevisionActor))
VALID_SEVERITIES: Final[frozenset[str]] = frozenset(get_args(GateSeverity))
VALID_CLAIM_SUPPORT_SEVERITIES: Final[frozenset[str]] = frozenset(get_args(ClaimSupportSeverity))
VALID_GATE_GROUPS: Final[frozenset[str]] = frozenset(get_args(GateGroup))
VALID_TICKET_STATUSES: Final[frozenset[str]] = frozenset(get_args(TicketStatus))

SOURCE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\AS[1-9][0-9]*\Z")
SHA256_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{64}\Z")
_CHART_NUMBER_BODY_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\Z|\A\.\d+\Z"
)
_CHART_CURRENCY_CHARS: Final[frozenset[str]] = frozenset({"$", "£", "€"})
MAX_CHARTS_PER_DOC: Final[int] = 50
MAX_CHART_SERIES: Final[int] = 12
MAX_CHART_ROWS: Final[int] = 100
MAX_CHART_TEXT_CHARS: Final[int] = 256


def parse_chart_numeric_cell(value: str) -> float | None:
    """Parse a chart numeric cell (plain decimals, commas, currency, or trailing %) to a finite float."""
    raw_value: object = value
    if not isinstance(raw_value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 64:
        return None
    normalized = raw.replace("\u2212", "-")
    sign = ""
    if normalized[0] in "+-":
        sign, normalized = normalized[0], normalized[1:].strip()
    has_currency = bool(normalized) and normalized[0] in _CHART_CURRENCY_CHARS
    if has_currency:
        normalized = normalized[1:].strip()
        if not sign and normalized[:1] in {"+", "-"}:
            sign, normalized = normalized[0], normalized[1:].strip()
    if normalized.endswith("%"):
        if has_currency:
            return None
        normalized = normalized[:-1].strip()
    if not normalized or not _CHART_NUMBER_BODY_RE.fullmatch(normalized):
        return None
    try:
        parsed = float(f"{sign}{normalized.replace(',', '')}")
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def canonical_json(data: Any) -> str:
    """Serialize a JSON-compatible value deterministically with sorted keys."""
    return json.dumps(unwrap_json(data), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_sha256(data: Any) -> str:
    """Compute a deterministic SHA-256 hex digest of canonical JSON."""
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()


def is_valid_source_id(value: str) -> bool:
    """Return True if value matches strict 1-based source ID syntax (S1, S2, ...)."""
    return isinstance(value, str) and bool(SOURCE_ID_RE.match(value))


def normalize_referencing_style(value: object) -> ReferencingStyle:
    """Validate and normalize a referencing style ID or alias to ``harvard_ctr``, ``harvard_au``, or ``apa7``."""
    text = require_str(value, "referencing_style")
    key = _STYLE_SEP_RE.sub("_", text.strip().casefold()).strip("_")
    resolved = _REFERENCING_STYLE_ALIASES.get(key)
    if resolved is None:
        raise ValueError(
            f"referencing_style must be one of {sorted(VALID_REFERENCING_STYLES)}, got {text!r}"
        )
    return resolved


def normalize_title_casing(value: object, name: str = "title_casing") -> TitleCasing:
    """Validate and normalize ``title_casing`` to ``raw``, ``sentence``, or ``title``."""
    if value is None:
        return DEFAULT_TITLE_CASING
    text = require_str(value, name, allow_empty=True).strip()
    if not text:
        return DEFAULT_TITLE_CASING
    if text not in VALID_TITLE_CASINGS:
        raise ValueError(f"{name} must be one of {sorted(VALID_TITLE_CASINGS)}, got {text!r}")
    return cast(TitleCasing, text)


def normalize_source_origin(value: object, name: str = "source_origin") -> SourceOrigin:
    """Validate and normalize optional record-level ``source_origin``."""
    if value is None:
        return DEFAULT_SOURCE_ORIGIN
    text = require_str(value, name, allow_empty=True).strip().casefold()
    if not text:
        return DEFAULT_SOURCE_ORIGIN
    if text not in VALID_SOURCE_ORIGINS:
        raise ValueError(f"{name} must be one of {sorted(VALID_SOURCE_ORIGINS)}, got {value!r}")
    return cast(SourceOrigin, text)


def populate_optional_str_fields(
    obj: object, payload: dict[str, Any], fields: Sequence[str]
) -> None:
    """Copy non-empty string attributes listed in ``fields`` into ``payload``."""
    for field_name in fields:
        val = getattr(obj, field_name)
        if val:
            payload[field_name] = val


def unwrap_json(value: Any) -> Any:
    t = type(value)
    if t is str or t is int or t is float or t is bool or value is None:
        return value
    if t is dict:
        return {k if type(k) is str else str(k): unwrap_json(v) for k, v in value.items()}
    if t is list or t is tuple:
        return [unwrap_json(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): unwrap_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [unwrap_json(item) for item in value]
    return value


def freeze_json_value(value: Any, name: str) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"{name} mapping keys must be str")
            frozen[k] = freeze_json_value(v, f"{name}.{k}")
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json_value(item, f"{name}[]") for item in value)
    raise TypeError(f"{name} contains non-JSON-serializable value of type {type(value).__name__}")


def require_str(value: object, name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def require_optional_str(value: object, name: str, *, allow_empty: bool = True) -> str | None:
    if value is None:
        return None
    return require_str(value, name, allow_empty=allow_empty)


def require_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be bool, got {type(value).__name__}")
    return value


def require_int(value: object, name: str, *, min_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be int, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    return value


def require_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be float, got {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    if min_value is not None and num < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {num}")
    if max_value is not None and num > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {num}")
    return num


def require_enum(value: object, allowed: frozenset[str], name: str) -> str:
    text = require_str(value, name)
    if text not in allowed:
        raise ValueError(f"{name} must be one of {sorted(allowed)}, got {text!r}")
    return text


def require_source_id(value: object, name: str = "source_id") -> str:
    text = require_str(value, name)
    if not SOURCE_ID_RE.match(text):
        raise ValueError(f"{name} must match ^S[1-9][0-9]*$, got {text!r}")
    return text


def require_sequence(value: object, name: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise TypeError(f"{name} must be a sequence")
    return value


def require_str_tuple(
    value: object, name: str, *, allow_empty_items: bool = False
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{name} must be a sequence of str, got {type(value).__name__}")
    return tuple(require_str(item, f"{name}[]", allow_empty=allow_empty_items) for item in value)


def require_typed_tuple[T](value: object, item_type: type[T], name: str) -> tuple[T, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(
            f"{name} must be a sequence of {item_type.__name__}, got {type(value).__name__}"
        )
    out: list[T] = []
    for idx, item in enumerate(value):
        if not isinstance(item, item_type):
            raise TypeError(
                f"{name}[{idx}] must be {item_type.__name__}, got {type(item).__name__}"
            )
        out.append(item)
    return tuple(out)


def require_evidence_mapping(data: object, name: str) -> Mapping[str, Any]:
    m = require_mapping(data, name)
    for forbidden in ("manual_citation", "manual_citations", "manual_unverified"):
        if forbidden in m:
            raise ValueError(
                f"{name} cannot include {forbidden!r}; manual citations are saved only via the Companion UI."
            )
    return m


def require_mapping(data: object, name: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise TypeError(f"{name} must be a mapping, got {type(data).__name__}")
    return data


def require_key(data: Mapping[str, Any], key: str, model: str) -> Any:
    if key not in data:
        raise ValueError(f"{model} missing required field {key!r}")
    return data[key]


class IRModel:
    """Shared deterministic serialization helpers for frozen IR models."""

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    def canonical_json(self) -> str:
        return canonical_json(self.to_dict())

    def content_sha256(self) -> str:
        return content_sha256(self.to_dict())


@dataclass(frozen=True)
class WordBand(IRModel):
    min_words: int
    max_words: int
    target_words: int
    tolerance: float = 0.1
    exclude_in_text_citations: bool = False

    def __post_init__(self) -> None:
        min_w = require_int(self.min_words, "min_words", min_value=0)
        max_w = require_int(self.max_words, "max_words", min_value=1)
        target_w = require_int(self.target_words, "target_words", min_value=1)
        tol = require_float(self.tolerance, "tolerance", min_value=0.0, max_value=1.0)
        require_bool(self.exclude_in_text_citations, "exclude_in_text_citations")
        if min_w > target_w or target_w > max_w:
            raise ValueError(
                f"word band must satisfy min_words <= target_words <= max_words "
                f"(got {min_w}, {target_w}, {max_w})"
            )
        object.__setattr__(self, "tolerance", tol)

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_words": self.min_words,
            "max_words": self.max_words,
            "target_words": self.target_words,
            "tolerance": self.tolerance,
            "exclude_in_text_citations": self.exclude_in_text_citations,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WordBand:
        m = require_mapping(data, "WordBand")
        return cls(
            min_words=require_key(m, "min_words", "WordBand"),
            max_words=require_key(m, "max_words", "WordBand"),
            target_words=require_key(m, "target_words", "WordBand"),
            tolerance=m.get("tolerance", 0.1),
            exclude_in_text_citations=m.get("exclude_in_text_citations", False),
        )


def normalize_field_values(
    value: object, name: str = "field_values"
) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    pairs: dict[str, str] = {}
    if isinstance(value, Mapping):
        for raw_k, raw_v in value.items():
            k = require_str(raw_k, f"{name} key")
            pairs[k] = require_str(raw_v, f"{name}[{k!r}]", allow_empty=True)
        return tuple(sorted(pairs.items(), key=lambda item: item[0]))
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(
            f"{name} must be a mapping or sequence of (str, str) pairs, got {type(value).__name__}"
        )
    for idx, item in enumerate(value):
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            raise TypeError(f"{name}[{idx}] must be a (key, value) pair of strings")
        k = require_str(item[0], f"{name}[{idx}][0]")
        pairs[k] = require_str(item[1], f"{name}[{idx}][1]", allow_empty=True)
    return tuple(sorted(pairs.items(), key=lambda item: item[0]))
