"""Pure, zero-I/O source relevance scoring, deduping, compact candidate summaries, plan auditing, and passage extraction.

Zero file I/O, zero network, zero MCP/engine/research imports — depends solely on
stdlib and ``essay_writer.domain.*``.
"""

from __future__ import annotations

import html
import math
import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
)
from essay_writer.domain.manuscript_codec import (
    MARGIN_LINE_NUM_RE,
    ZERO_WIDTH_TRANS,
    find_quote_spans,
    format_roman_page,
    is_non_page_locator,
    missing_printed_pages,
    normalize_quote_text,
    normalize_quote_text_with_hyphen_wraps,
    parse_roman_page,
    quote_appears_in_normalized,
    quote_appears_in_text,
    strip_citation_markers,
    strip_punctuation_footnote_superscripts,
)
from essay_writer.domain.numeric_grounding import (
    HYPHEN_LINEWRAP_EXT_RE,
    extract_numeric_facts_v2,
    find_running_header_start,
    running_header_page_token,
)

RelevanceBand = Literal["strong", "partial", "weak", "off_topic"]
StudyType = Literal[
    "empirical_study",
    "review_or_meta_analysis",
    "policy_or_theoretical",
    "other_or_unclear_type",
]
MatchMode = Literal["page", "keyword", "leading", "none"]
SupportSignal = Literal[
    "unassessable_no_text",
    "excerpt_unlocated",
    "no_overlap",
    "weak_overlap",
    "number_mismatch",
    "grounded",
]

_BAND_RANK: Final[dict[RelevanceBand, int]] = {
    "strong": 3,
    "partial": 2,
    "weak": 1,
    "off_topic": 0,
}

VALID_STUDY_TYPES: Final[frozenset[str]] = frozenset(
    {
        "empirical_study",
        "review_or_meta_analysis",
        "policy_or_theoretical",
        "other_or_unclear_type",
    }
)

SEMANTIC_FIT_WEIGHT: Final[float] = 0.55
SEMANTIC_SUPPORT_WEIGHT: Final[float] = 0.45
BLEND_LEXICAL_WEIGHT: Final[float] = 0.35
BLEND_SEMANTIC_WEIGHT: Final[float] = 0.65

# Fixed, frozen, non-tunable academic boilerplate downweight (0.35).
# Automatically disabled (1.0) for any normalized term appearing in
# context.question or context.rubric_criteria.
_BOILERPLATE_WEIGHT: Final[float] = 0.35
_ACADEMIC_BOILERPLATE_TERMS: Final[frozenset[str]] = frozenset(
    {
        "study",
        "analysis",
        "review",
        "paper",
        "article",
        "finding",
        "result",
        "evidence",
        "approach",
        "model",
        "method",
        "framework",
        "system",
        "data",
        "research",
        "theory",
        "perspective",
        "context",
        "factor",
        "issue",
        "problem",
        "challenge",
    }
)

_MAX_CITED_BY_TIEBREAK: Final[int] = 500
_TITLE_ONLY_ABSTRACT_THRESHOLD: Final[int] = 20
_MAX_SUMMARY_ITEMS: Final[int] = 25
_MAX_SUMMARY_ABSTRACT_CHARS: Final[int] = 250
_MAX_DOI_CHARS: Final[int] = 256

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "above",
        "across",
        "after",
        "again",
        "against",
        "all",
        "also",
        "although",
        "among",
        "and",
        "another",
        "any",
        "are",
        "back",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "can",
        "come",
        "could",
        "did",
        "different",
        "does",
        "done",
        "during",
        "each",
        "etc",
        "even",
        "few",
        "for",
        "from",
        "get",
        "had",
        "has",
        "have",
        "hence",
        "her",
        "here",
        "his",
        "how",
        "however",
        "into",
        "its",
        "just",
        "know",
        "let",
        "like",
        "look",
        "make",
        "many",
        "may",
        "might",
        "more",
        "most",
        "much",
        "must",
        "new",
        "not",
        "now",
        "old",
        "one",
        "only",
        "onto",
        "other",
        "our",
        "out",
        "over",
        "own",
        "per",
        "put",
        "same",
        "say",
        "see",
        "shall",
        "she",
        "should",
        "since",
        "some",
        "still",
        "such",
        "take",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "therefore",
        "these",
        "they",
        "this",
        "those",
        "though",
        "through",
        "thus",
        "time",
        "too",
        "toward",
        "towards",
        "two",
        "under",
        "until",
        "upon",
        "use",
        "very",
        "via",
        "was",
        "way",
        "well",
        "were",
        "what",
        "when",
        "where",
        "whether",
        "which",
        "while",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "would",
        "year",
        "you",
        "your",
    }
)

_SHORT_ACADEMIC_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "ai",
        "uk",
        "eu",
        "ev",
        "ml",
        "un",
        "5g",
        "6g",
        "vr",
        "ar",
        "hr",
        "ip",
        "qc",
        "fx",
        "qe",
        "ux",
        "ui",
    }
)

_ESSAY_TASK_VERBS: Final[frozenset[str]] = frozenset(
    {
        "critically",
        "discuss",
        "evaluate",
        "analyse",
        "analyze",
        "examine",
        "compare",
        "contrast",
        "assess",
        "outline",
        "explain",
        "describe",
        "extent",
        "role",
    }
)

_UK_US_EXACT_MAP: Final[dict[str, str]] = {
    "acknowledgement": "acknowledgment",
    "ageing": "aging",
    "aluminium": "aluminum",
    "anaemia": "anemia",
    "anaesthesia": "anesthesia",
    "anaesthetic": "anesthetic",
    "analogue": "analog",
    "analyse": "analyze",
    "analysed": "analyzed",
    "analysing": "analyzing",
    "archaeological": "archeological",
    "archaeology": "archeology",
    "artefact": "artifact",
    "behaviour": "behavior",
    "behavioural": "behavioral",
    "buses": "bus",
    "calibre": "caliber",
    "catalogue": "catalog",
    "centre": "center",
    "colour": "color",
    "defence": "defense",
    "dialogue": "dialog",
    "diarrhoea": "diarrhea",
    "encyclopaedia": "encyclopedia",
    "endeavour": "endeavor",
    "enquiry": "inquiry",
    "enrol": "enroll",
    "enrolment": "enrollment",
    "favour": "favor",
    "favourable": "favorable",
    "fibre": "fiber",
    "flavour": "flavor",
    "foetal": "fetal",
    "foetus": "fetus",
    "fulfil": "fulfill",
    "fulfilment": "fulfillment",
    "grey": "gray",
    "gynaecology": "gynecology",
    "haematology": "hematology",
    "haemorrhage": "hemorrhage",
    "harbour": "harbor",
    "honour": "honor",
    "humour": "humor",
    "judgement": "judgment",
    "kerb": "curb",
    "labour": "labor",
    "leukaemia": "leukemia",
    "licence": "license",
    "litre": "liter",
    "manoeuvre": "maneuver",
    "meagre": "meager",
    "mediaeval": "medieval",
    "metre": "meter",
    "mould": "mold",
    "neighbour": "neighbor",
    "neighbourhood": "neighborhood",
    "odour": "odor",
    "oedema": "edema",
    "oesophagus": "esophagus",
    "oestrogen": "estrogen",
    "offence": "offense",
    "organisation": "organization",
    "organisational": "organizational",
    "organise": "organize",
    "organised": "organized",
    "organising": "organizing",
    "orthopaedic": "orthopedic",
    "paediatric": "pediatric",
    "palaeontology": "paleontology",
    "parlour": "parlor",
    "plough": "plow",
    "pretence": "pretense",
    "programme": "program",
    "randomisation": "randomization",
    "randomise": "randomize",
    "randomised": "randomized",
    "randomising": "randomizing",
    "rigour": "rigor",
    "rumour": "rumor",
    "sceptic": "skeptic",
    "sceptical": "skeptical",
    "scepticism": "skepticism",
    "skilful": "skillful",
    "smoulder": "smolder",
    "sombre": "somber",
    "spectre": "specter",
    "sulphur": "sulfur",
    "theatre": "theater",
    "tumour": "tumor",
    "tyre": "tire",
    "valour": "valor",
    "vapour": "vapor",
    "vigour": "vigor",
    "wilful": "willful",
}

_OUR_EXCEPTIONS: Final[frozenset[str]] = frozenset(
    {
        "amour",
        "contour",
        "detour",
        "devour",
        "flour",
        "four",
        "hour",
        "pour",
        "scour",
        "sour",
        "tour",
        "velour",
        "your",
    }
)

_ISE_EXCEPTIONS: Final[frozenset[str]] = frozenset(
    {
        "advise",
        "arise",
        "chastise",
        "comprise",
        "compromise",
        "cruise",
        "demise",
        "despise",
        "devise",
        "disguise",
        "enterprise",
        "excise",
        "exercise",
        "franchise",
        "guise",
        "improvise",
        "incise",
        "merchandise",
        "noise",
        "paradise",
        "poise",
        "praise",
        "precise",
        "premise",
        "promise",
        "raise",
        "revise",
        "rise",
        "supervise",
        "surmise",
        "surprise",
        "televise",
        "treatise",
        "wise",
    }
)

_DOUBLE_L_EXCEPTIONS: Final[frozenset[str]] = frozenset(
    {
        "appalling",
        "billed",
        "billing",
        "called",
        "calling",
        "chilled",
        "chilling",
        "compelling",
        "controlled",
        "controlling",
        "distilled",
        "distilling",
        "drilled",
        "drilling",
        "dwelled",
        "dwelling",
        "enrolled",
        "enrolling",
        "expelling",
        "falling",
        "filled",
        "filling",
        "forestalling",
        "fulfilled",
        "fulfilling",
        "grilled",
        "grilling",
        "installed",
        "installing",
        "killed",
        "killing",
        "patrolled",
        "patrolling",
        "polled",
        "polling",
        "propelling",
        "pulled",
        "pulling",
        "recalled",
        "recalling",
        "repelling",
        "rolled",
        "rolling",
        "scrolled",
        "scrolling",
        "selling",
        "shelled",
        "shelling",
        "smelled",
        "smelling",
        "spelled",
        "spelling",
        "spilled",
        "spilling",
        "stalled",
        "stalling",
        "swelling",
        "telling",
        "thrilled",
        "thrilling",
        "trolled",
        "trolling",
        "unwilling",
        "willing",
        "yelled",
        "yelling",
    }
)

# Strictly linear O(N) regexes (no nested quantifiers, disjoint character classes).
_POSSESSIVE_RE: Final[re.Pattern[str]] = re.compile(r"['\u2019]s\b", re.IGNORECASE)
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9]+(?:\.[0-9]+)?")
_UNICODE_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W_]+(?:\.[0-9]+)?", re.UNICODE)
_JATS_BLOCK_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</?(?:br|div|h[1-6]|li|p|td|th|tr|jats:p|jats:title|jats:sec)(?:\s[^<>]{0,600}+|/)?>",
    re.IGNORECASE,
)
_JATS_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</?[A-Za-z][A-Za-z0-9:_-]{0,63}+(?:\s[^<>]{0,600}+)?/?>"
)
_PLACEHOLDER_ABSTRACT_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:abstract\s*:\s*)?"
    r"(?:"
    r"(?:an?\s+)?abstract\s+(?:is\s+)?(?:not\s+available|unavailable)"
    r"|no\s+abstract\s+(?:is\s+)?(?:available|provided)"
    r"|this\s+(?:article|paper|document|record|item|chapter)\s+has\s+no\s+abstract"
    r")"
    r"(?:\s+for\s+this\s+(?:article|paper|content|document|record|item|chapter|book|work))?"
    r"(?:\s+so\s+a\s+preview\s+has\s+been\s+provided)?"
    r"[.!;:,\s\-–—]*",
    re.IGNORECASE,
)
_STANDALONE_PLACEHOLDER_ABSTRACT_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:abstract\s*:\s*)?"
    r"(?:n\s*/?\s*a|none(?:\s+(?:available|provided))?|null"
    r"|not\s+(?:available|provided|applicable)|unavailable|no\s+abstract|[\-–—.]+)"
    r"\s*[.!;:]*\Z",
    re.IGNORECASE,
)
_BOILERPLATE_NOTICE_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:©|\(c\)|copyright|all\s+rights\s+reserved|rights\s+reserved|no\s+part\s+of\s+this|"
    r"reproduced|transmitted|republication|permission|permissions|publisher|published\s+by|"
    r"elsevier|wiley|springer|taylor\s*&\s*francis|sage\s+publications|"
    r"oxford\s+university\s+press|cambridge\s+university\s+press|informa|"
    r"preview|full\s+text|available\s+online|access\s+options)",
    re.IGNORECASE,
)
_DOI_LABEL_RE: Final[re.Pattern[str]] = re.compile(r"\Adoi:\s*", re.IGNORECASE)
_DOI_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:https?://)?(?:(?:dx|www)\.)?doi\.org(?::(?:80|443))?/(.+)\Z",
    re.IGNORECASE,
)
_DOI_SAFE_PCT_RE: Final[re.Pattern[str]] = re.compile(r"%(?:2f|28|29|3a|3b)", re.IGNORECASE)
_DOI_SAFE_PCT_MAP: Final[dict[str, str]] = {
    "%2f": "/",
    "%28": "(",
    "%29": ")",
    "%3a": ":",
    "%3b": ";",
}
_PREPRINT_DOI_PREFIXES: Final[tuple[str, ...]] = (
    "10.48550/arxiv.",
    "10.1101/",
    "10.2139/ssrn.",
    "10.31234/",
    "10.31219/",
    "10.31235/",
    "10.31222/",
    "10.26434/",
    "10.21203/",
    "10.20944/",
    "10.13140/",
    "10.1002/essoar.",
    "10.22541/",
    "10.33774/",
)
_LATIN_TRANSLIT_TABLE: Final[dict[int, str]] = str.maketrans(
    {
        "Ø": "O",
        "ø": "o",
        "Ł": "L",
        "ł": "l",
        "Đ": "D",
        "đ": "d",
        "Ð": "D",
        "ð": "d",
        "Þ": "Th",
        "þ": "th",
        "ß": "ss",
        "Æ": "AE",
        "æ": "ae",
        "Œ": "OE",
        "œ": "oe",
        "İ": "I",
        "ı": "i",
        "Ħ": "H",
        "ħ": "h",
        "Ŧ": "T",
        "ŧ": "t",
    }
)
_EXPLICIT_PAGE_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:---\s*+)?(?:\[\s*+)?(?:pages?|pp?\.)\s++([0-9]{1,5}|[ivxlc]{1,9})\b"
    r"(?:\s*+[-–—]\s*+(?:[0-9]{1,5}|[ivxlc]{1,9}))?\s*+\]?(?:\s*+---)?\s*+(.*)$",
    re.IGNORECASE,
)
_STANDALONE_ARABIC_PAGE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(\d{1,5})\s*$")
_STANDALONE_ROMAN_PAGE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*([ivxlc]{1,9})\s*$")
_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-–—]")
_PAGE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"([0-9]{1,5}|[ivxlc]{1,9})", re.IGNORECASE)
_SENTENCE_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?])\s+")

_BIDI_AND_CONTROL_TRANS: Final[dict[int, int | None]] = {
    **ZERO_WIDTH_TRANS,
    **{code: None for code in range(0x00, 0x20) if code not in (0x09, 0x0A, 0x0D)},
    0x7F: None,
    **{code: None for code in range(0x80, 0xA0)},
    0x061C: None,
    0x200E: None,
    0x200F: None,
    0x202A: None,
    0x202B: None,
    0x202C: None,
    0x202D: None,
    0x202E: None,
    0x2066: None,
    0x2067: None,
    0x2068: None,
    0x2069: None,
    **{code: None for code in range(0xE0000, 0xE0080)},
}


@dataclass(frozen=True)
class RelevanceContext:
    """Immutable query/rubric/plan context for source relevance filtering and summaries."""

    question: str
    sub_questions: tuple[str, ...] = ()
    rubric_criteria: tuple[str, ...] = ()
    skip_off_topic: bool = True
    max_downloads: int | None = None
    section_claims: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        q = self.question.strip() if isinstance(self.question, str) else ""
        subs = tuple(
            item.strip() for item in self.sub_questions if isinstance(item, str) and item.strip()
        )
        rubric = tuple(
            item.strip() for item in self.rubric_criteria if isinstance(item, str) and item.strip()
        )
        claims = tuple(
            item.strip() for item in self.section_claims if isinstance(item, str) and item.strip()
        )
        cap: int | None = None
        if (
            self.max_downloads is not None
            and isinstance(self.max_downloads, int)
            and not isinstance(self.max_downloads, bool)
        ):
            cap = max(0, self.max_downloads)
        object.__setattr__(self, "question", q)
        object.__setattr__(self, "sub_questions", subs)
        object.__setattr__(self, "rubric_criteria", rubric)
        object.__setattr__(self, "skip_off_topic", bool(self.skip_off_topic))
        object.__setattr__(self, "max_downloads", cap)
        object.__setattr__(self, "section_claims", claims)


@dataclass(frozen=True)
class RelevanceVerdict:
    """Qualitative relevance judgement for one candidate source (zero numeric scores)."""

    band: RelevanceBand
    matched_terms: tuple[str, ...] = ()
    matched_bigrams: tuple[str, ...] = ()
    title_only: bool = False
    reason: str = ""


def _validate_unit_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite float in [0.0, 1.0]")
    num = float(value)
    if not math.isfinite(num) or num < 0.0 or num > 1.0:
        raise ValueError(f"{name} must be a finite float in [0.0, 1.0]")
    return num


COUNTER_EVIDENCE_THRESHOLD: Final[float] = 0.75


@dataclass(frozen=True)
class DecisionVerdict:
    """Validated neural decision scores for one candidate source (internal only)."""

    discipline_fit: float
    supports_argument: float
    study_type: str
    counter_evidence: float | None = None

    def __post_init__(self) -> None:
        fit = _validate_unit_float(self.discipline_fit, "discipline_fit")
        sup = _validate_unit_float(self.supports_argument, "supports_argument")
        counter = (
            _validate_unit_float(self.counter_evidence, "counter_evidence")
            if self.counter_evidence is not None
            else None
        )
        raw_type = self.study_type.strip().casefold() if isinstance(self.study_type, str) else ""
        normalized_type: StudyType = (
            raw_type if raw_type in VALID_STUDY_TYPES else "other_or_unclear_type"  # type: ignore[assignment]
        )
        object.__setattr__(self, "discipline_fit", fit)
        object.__setattr__(self, "supports_argument", sup)
        object.__setattr__(self, "study_type", normalized_type)
        object.__setattr__(self, "counter_evidence", counter)


@dataclass(frozen=True)
class QualitativeDecision:
    """Qualitative-only outcome of applying a DecisionVerdict (zero numeric scores)."""

    verdict: RelevanceVerdict
    study_type: StudyType | None = None
    demoted: bool = False
    check_needed: bool = False
    decision_applied: bool = False
    offers_counter_evidence: bool = False


@dataclass(frozen=True)
class PassageExtract:
    """Bounded passage window extracted from a cited page or full opened source text."""

    text: str
    page: str | None = None
    page_matched: bool = False
    matched_terms: tuple[str, ...] = ()
    truncated: bool = False


@dataclass(frozen=True)
class ClaimGroundingResult:
    """Qualitative claim-to-source grounding assessment for one cited sentence."""

    excerpt: str
    match_mode: MatchMode
    support_signal: SupportSignal
    overlap_terms: tuple[str, ...] = ()
    numeric_mismatches: tuple[str, ...] = ()


def strip_jats_html(text: object) -> str:
    """Strip JATS/HTML markup and decode HTML entities in O(N) while preserving math comparisons."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = text
    if "<" in cleaned:
        cleaned = _JATS_BLOCK_TAG_RE.sub(" ", cleaned)
        cleaned = _JATS_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    if "<" in cleaned:
        cleaned = _JATS_BLOCK_TAG_RE.sub(" ", cleaned)
        cleaned = _JATS_TAG_RE.sub("", cleaned)
    return " ".join(cleaned.split()).strip()


def transliterate_unicode(value: str) -> str:
    """NFC + Latin diacritic/Nordic transliteration while preserving non-Latin scripts (e.g. CJK)."""
    nfc = unicodedata.normalize("NFC", value).translate(_LATIN_TRANSLIT_TABLE)
    nfkd = unicodedata.normalize("NFKD", nfc)
    stripped = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).casefold()


def sanitize_evidence_text(text: object, *, max_chars: int = 400) -> str:
    """Sanitize and clamp untrusted evidence or claim text in linear O(N) time."""
    return _clamp_text(_sanitize_remote_text(text), max_chars)


def sanitize_decision_text(text: object, *, max_chars: int = 1200) -> str:
    """Sanitize untrusted metadata for Decisions API JSON payloads (strips tags, bidi, and control chars).

    Preserves legitimate bracketed academic notation such as ``[P1]``, ``[S1]``, ``[C14]``, and ``[R1]``.
    """
    if max_chars <= 0:
        return ""
    cleaned = _sanitize_remote_text(text)
    if not cleaned:
        return ""
    return _clamp_text(cleaned, max_chars)


def _sanitize_remote_text(text: object) -> str:
    """Strip JATS XML tags, HTML entities, ASCII control chars, and bidi overrides in O(N)."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = strip_jats_html(text)
    cleaned = unicodedata.normalize("NFC", cleaned).translate(_BIDI_AND_CONTROL_TRANS)
    return " ".join(cleaned.split()).strip()


def is_placeholder_abstract(text: object) -> bool:
    """True when an abstract is empty or only a publisher 'no abstract available' placeholder."""
    cleaned = _sanitize_remote_text(text)
    if not cleaned:
        return True
    if _STANDALONE_PLACEHOLDER_ABSTRACT_RE.fullmatch(cleaned) is not None:
        return True
    sentences = [part.strip() for part in _SENTENCE_BREAK_RE.split(cleaned) if part.strip()]
    if not sentences:
        return True
    found_placeholder = False
    for sentence in sentences:
        match = _PLACEHOLDER_ABSTRACT_PREFIX_RE.match(sentence)
        if match is not None:
            found_placeholder = True
            remainder = sentence[match.end() :].strip()
            if not remainder:
                continue
            if _BOILERPLATE_NOTICE_MARKER_RE.search(remainder) is not None:
                continue
            if len(tokenize_academic_terms(remainder)) < 4:
                continue
            return False
        if _BOILERPLATE_NOTICE_MARKER_RE.search(sentence) is not None:
            continue
        if len(tokenize_academic_terms(sentence)) < 4:
            continue
        return False
    return found_placeholder


_is_placeholder_abstract = is_placeholder_abstract


def _candidate_with_effective_abstract(candidate: Mapping[str, Any]) -> Mapping[str, Any]:
    raw_abs = candidate.get("abstract")
    if isinstance(raw_abs, str) and raw_abs.strip() and not is_placeholder_abstract(raw_abs):
        return candidate
    raw_snippet = candidate.get("abstract_snippet")
    if (
        isinstance(raw_snippet, str)
        and raw_snippet.strip()
        and not is_placeholder_abstract(raw_snippet)
    ):
        return {**candidate, "abstract": raw_snippet}
    return candidate


def _strip_doi_trailing_punct(raw: str) -> str:
    end = len(raw)
    open_p = raw.count("(")
    close_p = raw.count(")")
    open_b = raw.count("[")
    close_b = raw.count("]")
    while end > 0:
        ch = raw[end - 1]
        if ch in ".,;/":
            end -= 1
        elif ch == ")" and close_p > open_p:
            end -= 1
            close_p -= 1
        elif ch == "]" and close_b > open_b:
            end -= 1
            close_b -= 1
        else:
            break
    return raw[:end]


_DOI_INVISIBLE_TRANS: Final[dict[int, int | None]] = {
    **ZERO_WIDTH_TRANS,
    **{code: None for code in range(0x80, 0xA0)},
    0x061C: None,
    0x200E: None,
    0x200F: None,
    0x202A: None,
    0x202B: None,
    0x202C: None,
    0x202D: None,
    0x202E: None,
    0x2066: None,
    0x2067: None,
    0x2068: None,
    0x2069: None,
    **{code: None for code in range(0xE0000, 0xE0080)},
}


def canonical_doi(raw: object) -> str:
    """Normalize a DOI string to sanitized lowercase bare ``10....`` form (<= 256 chars)."""
    if not isinstance(raw, str):
        return ""
    cleaned = unicodedata.normalize("NFC", raw).translate(_DOI_INVISIBLE_TRANS).strip()
    if not cleaned:
        return ""
    while cleaned:
        updated = _DOI_LABEL_RE.sub("", cleaned).strip()
        url_match = _DOI_URL_RE.fullmatch(updated)
        if url_match is not None:
            path = url_match.group(1).lstrip("/")
            if "?" in path:
                path = path.split("?", 1)[0]
            if "#" in path:
                path = path.split("#", 1)[0]
            updated = path.strip()
        updated = _DOI_SAFE_PCT_RE.sub(
            lambda m: _DOI_SAFE_PCT_MAP[m.group(0).lower()],
            updated,
        )
        updated = _strip_doi_trailing_punct(updated).strip()
        if updated == cleaned:
            break
        cleaned = updated
    cleaned = cleaned.casefold()
    if not cleaned:
        return ""
    if (
        "://" in cleaned
        or "?" in cleaned
        or "#" in cleaned
        or "\\" in cleaned
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned)
    ):
        return ""
    if any(seg in {".", ".."} for seg in cleaned.split("/")):
        return ""
    return cleaned[:_MAX_DOI_CHARS]


_canonical_doi = canonical_doi


def is_preprint_doi(doi: object) -> bool:
    """True when ``doi`` belongs to a known preprint server prefix."""
    cleaned = canonical_doi(doi)
    if not cleaned:
        return False
    return any(cleaned.startswith(prefix) for prefix in _PREPRINT_DOI_PREFIXES)


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _http_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def normalize_term(word: str) -> str:
    """Normalize one academic term with UK<->US orthography and light plural stripping.

    Runs in strictly O(L) linear time with no aggressive ``-tion``/``-ic`` stemming
    so distinct terms such as ``policy`` and ``police`` are never conflated.
    """
    if not isinstance(word, str):
        return ""
    w = unicodedata.normalize("NFC", word).translate(_BIDI_AND_CONTROL_TRANS).strip().casefold()
    if not w:
        return ""
    if w.endswith(("'s", "\u2019s")):
        w = w[:-2]
    w = w.strip(".,;:!?\"'()[]{}/\\-_")
    if not w:
        return ""

    # Irregular plural / exact UK->US lookup before suffix stripping.
    if w in _UK_US_EXACT_MAP:
        return _UK_US_EXACT_MAP[w]

    # Simple plural stripping (-ies -> -y for len > 4, trailing -s excluding -ss/-us/-is for len > 3).
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith(("sses", "ches", "shes", "xes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]

    if w in _UK_US_EXACT_MAP:
        return _UK_US_EXACT_MAP[w]

    # General UK -> US orthographic normalization.
    # 1. -our / -oured / -ouring / -oural / -ourable -> -or...
    if len(w) > 4 and w.endswith("our") and w not in _OUR_EXCEPTIONS:
        w = w[:-3] + "or"
    elif len(w) > 6 and w.endswith("oured"):
        base = w[:-2]
        if base not in _OUR_EXCEPTIONS:
            w = w[:-5] + "ored"
    elif len(w) > 7 and w.endswith("ouring"):
        base = w[:-3]
        if base not in _OUR_EXCEPTIONS:
            w = w[:-6] + "oring"
    elif len(w) > 6 and w.endswith("oural"):
        w = w[:-5] + "oral"
    elif len(w) > 8 and w.endswith("ourable"):
        w = w[:-7] + "orable"

    # 2. -ise / -ised / -ising / -isation / -iser -> -ize...
    if len(w) >= 8 and w.endswith("isation"):
        w = w[:-7] + "ization"
    elif len(w) >= 5 and w.endswith("ise") and w not in _ISE_EXCEPTIONS:
        w = w[:-3] + "ize"
    elif len(w) >= 6 and w.endswith("ised") and (w[:-1] not in _ISE_EXCEPTIONS):
        w = w[:-4] + "ized"
    elif len(w) >= 7 and w.endswith("ising") and (w[:-3] + "e" not in _ISE_EXCEPTIONS):
        w = w[:-5] + "izing"
    elif len(w) >= 6 and w.endswith("iser") and (w[:-1] not in _ISE_EXCEPTIONS):
        w = w[:-4] + "izer"

    # 3. -yse / -ysed / -ysing -> -yze...
    if len(w) >= 5 and w.endswith("yse"):
        w = w[:-3] + "yze"
    elif len(w) >= 6 and w.endswith("ysed"):
        w = w[:-4] + "yzed"
    elif len(w) >= 7 and w.endswith("ysing"):
        w = w[:-5] + "yzing"

    # 4. -lling / -lled -> -ling / -led (UK unstressed double-L)
    if w not in _DOUBLE_L_EXCEPTIONS:
        if len(w) >= 7 and w.endswith("lling") and w[-6] in "aeiou":
            w = w[:-5] + "ling"
        elif len(w) >= 6 and w.endswith("lled") and w[-5] in "aeiou":
            w = w[:-4] + "led"

    return _UK_US_EXACT_MAP.get(w, w)


def tokenize_academic_terms(text: str) -> list[str]:
    """Extract normalized academic content terms from ``text`` in linear O(N) time."""
    if not isinstance(text, str) or not text:
        return []
    cleaned = _POSSESSIVE_RE.sub("", _sanitize_remote_text(text))
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(cleaned):
        term = normalize_term(raw)
        if not term:
            continue
        if term.isdigit():
            continue
        if len(term) < 3 and term not in _SHORT_ACADEMIC_TOKENS:
            continue
        if term in _STOPWORDS:
            continue
        tokens.append(term)
    return tokens


def _adjacent_bigrams(tokens: Sequence[str]) -> set[tuple[str, str]]:
    if len(tokens) < 2:
        return set()
    return {(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)}


def _boilerplate_disabled_terms(context: RelevanceContext) -> frozenset[str]:
    disabled: set[str] = set()
    for tok in tokenize_academic_terms(context.question):
        disabled.add(tok)
    for row in context.rubric_criteria:
        for tok in tokenize_academic_terms(row):
            disabled.add(tok)
    return frozenset(disabled)


def _term_weight(term: str, disabled_boilerplate: frozenset[str]) -> float:
    if term in _ACADEMIC_BOILERPLATE_TERMS and term not in disabled_boilerplate:
        return _BOILERPLATE_WEIGHT
    return 1.0


def normalized_title_key(title: object) -> str:
    """Return a sanitized, UK/US-normalized title lookup key in strictly O(N) time."""
    if not isinstance(title, str) or not title.strip():
        return ""
    cleaned = _POSSESSIVE_RE.sub("", _sanitize_remote_text(title))
    folded = transliterate_unicode(cleaned).replace("&", " and ")
    kept: list[str] = []
    for raw in _UNICODE_WORD_RE.findall(folded):
        term = normalize_term(raw) if raw.isascii() else raw
        if term:
            kept.append(term)
    if len(kept) >= 3 and kept[0] in {"the", "a", "an"}:
        kept = kept[1:]
    return " ".join(kept)


_normalized_title_key = normalized_title_key


def _candidate_primary_topic(candidate: Mapping[str, Any]) -> str:
    raw = candidate.get("primary_topic")
    if isinstance(raw, str):
        return _sanitize_remote_text(raw)[:120].strip()
    if isinstance(raw, Mapping):
        display = raw.get("display_name")
        if isinstance(display, str):
            return _sanitize_remote_text(display)[:120].strip()
    return ""


def _candidate_venue(candidate: Mapping[str, Any]) -> str:
    for key in ("journal", "venue", "source_venue"):
        val = candidate.get(key)
        if isinstance(val, str) and val.strip():
            return _sanitize_remote_text(val)[:160].strip()
    return ""


def _candidate_url_priority(candidate: Mapping[str, Any]) -> int:
    """Rank URL quality for dedup: pdf_url > .pdf URL > oa_url > other URL > none."""
    pdf_url = _http_url(candidate.get("pdf_url"))
    if pdf_url:
        return 4
    url = _http_url(candidate.get("url"))
    oa_url = _http_url(candidate.get("oa_url"))
    active = url or oa_url
    if active:
        path_only = active.split("?", 1)[0].split("#", 1)[0].casefold()
        if path_only.endswith(".pdf"):
            return 3
    if oa_url and (not url or url == oa_url):
        return 2
    if url:
        return 1
    return 0


_ContextProfile = tuple[
    dict[str, float],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    set[tuple[str, str]],
    float,
]


def _prepare_context_profile(context: RelevanceContext) -> _ContextProfile:
    disabled_boilerplate = _boilerplate_disabled_terms(context)
    raw_q_tokens = tokenize_academic_terms(context.question)
    q_tokens = [tok for tok in raw_q_tokens if tok not in _ESSAY_TASK_VERBS] or raw_q_tokens
    q_set = frozenset(q_tokens)

    sub_token_lists: list[list[str]] = []
    sub_set_mut: set[str] = set()
    for sub in context.sub_questions:
        raw_s = tokenize_academic_terms(sub)
        s_tokens = [tok for tok in raw_s if tok not in _ESSAY_TASK_VERBS] or raw_s
        if s_tokens:
            sub_token_lists.append(s_tokens)
            sub_set_mut.update(s_tokens)
    sub_set = frozenset(sub_set_mut)

    claim_token_lists: list[list[str]] = []
    claim_set_mut: set[str] = set()
    for claim in context.section_claims:
        raw_c = tokenize_academic_terms(claim)
        c_tokens = [tok for tok in raw_c if tok not in _ESSAY_TASK_VERBS] or raw_c
        if c_tokens:
            claim_token_lists.append(c_tokens)
            claim_set_mut.update(c_tokens)
    claim_set = frozenset(claim_set_mut)

    rubric_set_mut: set[str] = set()
    for row in context.rubric_criteria:
        for tok in tokenize_academic_terms(row):
            if tok not in _ESSAY_TASK_VERBS:
                rubric_set_mut.add(tok)
    rubric_set = frozenset(rubric_set_mut)

    query_weights: dict[str, float] = {}
    for tok in q_tokens:
        query_weights[tok] = 1.0 * _term_weight(tok, disabled_boilerplate)
    for tok in sub_set:
        if tok not in query_weights:
            query_weights[tok] = 0.75 * _term_weight(tok, disabled_boilerplate)
    for tok in claim_set:
        if tok not in query_weights:
            # Plan-level section claims add secondary relevance weight and content bigrams.
            query_weights[tok] = 0.55 * _term_weight(tok, disabled_boilerplate)
    for tok in rubric_set:
        if tok not in query_weights:
            # Rubric terms add secondary relevance weight when core topic matches.
            query_weights[tok] = 0.35 * _term_weight(tok, disabled_boilerplate)

    query_bigrams = _adjacent_bigrams(q_tokens)
    for s_tokens in sub_token_lists:
        query_bigrams.update(_adjacent_bigrams(s_tokens))
    for c_tokens in claim_token_lists:
        query_bigrams.update(_adjacent_bigrams(c_tokens))

    core_weight = sum(query_weights[tok] for tok in q_set)
    if core_weight <= 0.0:
        core_weight = sum(query_weights.values())
    denom = max(1.0, min(core_weight, 6.0) + 0.25 * max(0.0, core_weight - 6.0))
    return query_weights, q_set, sub_set, claim_set, disabled_boilerplate, query_bigrams, denom


def _evaluate_candidate(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
    profile: _ContextProfile | None = None,
) -> tuple[RelevanceVerdict, float, int]:
    if profile is None:
        profile = _prepare_context_profile(context)
    (
        query_weights,
        q_set,
        sub_set,
        claim_set,
        disabled_boilerplate,
        query_bigrams,
        denom,
    ) = profile

    title_raw = candidate.get("title")
    abstract_raw = candidate.get("abstract")
    abstract_text = abstract_raw if isinstance(abstract_raw, str) else ""
    if abstract_text and _is_placeholder_abstract(abstract_text):
        abstract_text = ""
    abstract_tokens = tokenize_academic_terms(abstract_text)
    title_only = len(abstract_tokens) < _TITLE_ONLY_ABSTRACT_THRESHOLD

    if not query_weights:
        return (
            RelevanceVerdict(
                band="weak",
                matched_terms=(),
                matched_bigrams=(),
                title_only=title_only,
                reason="No query terms provided.",
            ),
            0.0,
            0,
        )

    topic_str = _candidate_primary_topic(candidate)

    title_tokens = tokenize_academic_terms(title_raw if isinstance(title_raw, str) else "")
    topic_tokens = tokenize_academic_terms(topic_str)

    title_set = set(title_tokens)
    abstract_set = set(abstract_tokens)
    topic_set = set(topic_tokens)
    all_cand_terms = title_set | abstract_set | topic_set

    matched_list: list[str] = []
    weighted_sum = 0.0
    core_topic_hits = 0
    non_boilerplate_core_hits = 0

    for term, q_weight in query_weights.items():
        if term not in all_cand_terms:
            continue
        matched_list.append(term)
        if term in q_set or term in sub_set or term in claim_set:
            core_topic_hits += 1
            if term not in _ACADEMIC_BOILERPLATE_TERMS or term in disabled_boilerplate:
                non_boilerplate_core_hits += 1
        in_title = term in title_set
        in_topic = term in topic_set
        in_abstract = term in abstract_set
        field_base = 1.0 if in_title else (0.75 if in_topic else 0.65)
        extra_fields = (1 if in_title else 0) + (1 if in_topic else 0) + (1 if in_abstract else 0)
        field_mult = min(1.2, field_base + 0.15 * max(0, extra_fields - 1))
        weighted_sum += q_weight * field_mult

    title_bigrams = _adjacent_bigrams(title_tokens)
    abstract_bigrams = _adjacent_bigrams(abstract_tokens)
    topic_bigrams = _adjacent_bigrams(topic_tokens)

    matched_bigrams_list: list[str] = []
    bigram_bonus = 0.0
    for bg in sorted(query_bigrams):
        if bg in title_bigrams:
            matched_bigrams_list.append(f"{bg[0]} {bg[1]}")
            bigram_bonus += 0.18
        elif bg in abstract_bigrams or bg in topic_bigrams:
            matched_bigrams_list.append(f"{bg[0]} {bg[1]}")
            bigram_bonus += 0.10
    bigram_bonus = min(0.35, bigram_bonus)

    if title_only:
        title_topic_size = len(title_set | topic_set)
        effective_denom = max(1.0, min(denom, max(2.0, title_topic_size * 1.15)))
    else:
        effective_denom = denom

    score = (weighted_sum / effective_denom) + bigram_bonus

    has_core_query = bool(q_set or sub_set or claim_set)
    qualifies_topic = (
        (non_boilerplate_core_hits >= 1) if has_core_query else (len(matched_list) >= 1)
    )

    band: RelevanceBand
    if not qualifies_topic or score < 0.06:
        band = "off_topic"
        reason = "No substantive topical overlap with the assignment question."
    elif score >= 0.55 and (len(matched_list) >= 2 or len(query_weights) == 1):
        band = "strong"
        reason = (
            "Strong title/topic alignment with the assignment question."
            if title_only
            else "Strong topical and phrase alignment across title and abstract."
        )
    elif score >= 0.25:
        band = "partial"
        reason = (
            "Partial title/topic alignment with the assignment question."
            if title_only
            else "Partial topical alignment with key question terms."
        )
    else:
        band = "weak"
        reason = "Limited topical overlap with the assignment question."

    raw_cites = _non_negative_int(candidate.get("cited_by_count"))
    capped_cites = min(raw_cites, _MAX_CITED_BY_TIEBREAK) if band != "off_topic" else 0

    verdict = RelevanceVerdict(
        band=band,
        matched_terms=tuple(matched_list),
        matched_bigrams=tuple(matched_bigrams_list),
        title_only=title_only,
        reason=reason,
    )
    return verdict, score, capped_cites


def _is_retracted_candidate(candidate: Mapping[str, Any]) -> bool:
    for key in ("retracted", "is_retracted", "isRetracted"):
        raw = candidate.get(key)
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().casefold() == "true":
            return True
    return False


def _candidate_author_surnames(candidate: Mapping[str, Any]) -> set[str]:
    raw_authors = candidate.get("authors")
    names: list[str] = []
    if isinstance(raw_authors, list):
        names.extend(item for item in raw_authors if isinstance(item, str) and item.strip())
    elif isinstance(raw_authors, str) and raw_authors.strip():
        names.append(raw_authors)
    raw_author = candidate.get("author")
    if not names and isinstance(raw_author, str) and raw_author.strip():
        names.append(raw_author)
    surnames: set[str] = set()
    for name in names:
        folded = transliterate_unicode(name)
        if "," in folded:
            head = folded.split(",", 1)[0]
            tokens = _UNICODE_WORD_RE.findall(head)
            if tokens:
                surnames.add(tokens[-1])
        else:
            tokens = _UNICODE_WORD_RE.findall(folded)
            if tokens:
                surnames.add(tokens[-1])
    return surnames


def _candidates_authors_compatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_surnames = _candidate_author_surnames(left)
    right_surnames = _candidate_author_surnames(right)
    if not left_surnames or not right_surnames:
        return True
    return bool(left_surnames & right_surnames)


def _merge_duplicate_candidate_metadata[CandidateT: Mapping[str, Any]](
    winner: CandidateT,
    loser: CandidateT,
) -> CandidateT:
    merged: dict[str, Any] = dict(winner)
    w_cites = _non_negative_int(winner.get("cited_by_count"))
    l_cites = _non_negative_int(loser.get("cited_by_count"))
    if l_cites > w_cites:
        merged["cited_by_count"] = l_cites
    for field in ("abstract", "abstract_snippet"):
        w_val = merged.get(field)
        l_val = loser.get(field)
        if (
            (not isinstance(w_val, str) or is_placeholder_abstract(w_val))
            and isinstance(l_val, str)
            and not is_placeholder_abstract(l_val)
        ):
            merged[field] = l_val.strip()
    for field in ("primary_topic", "journal", "venue", "source_venue", "year", "authors", "author"):
        if not merged.get(field) and loser.get(field):
            merged[field] = loser[field]
    w_doi = _canonical_doi(winner.get("doi"))
    l_doi = _canonical_doi(loser.get("doi"))
    if l_doi and not is_preprint_doi(l_doi) and (not w_doi or is_preprint_doi(w_doi)):
        merged["doi"] = l_doi
    if _is_retracted_candidate(winner) or _is_retracted_candidate(loser):
        merged["retracted"] = True
    return merged  # type: ignore[return-value]


def _persisted_decision_verdict(
    candidate: Mapping[str, Any],
    lex_verdict: RelevanceVerdict,
) -> RelevanceVerdict:
    if _is_retracted_candidate(candidate):
        return RelevanceVerdict(
            band="off_topic",
            matched_terms=lex_verdict.matched_terms,
            matched_bigrams=lex_verdict.matched_bigrams,
            title_only=lex_verdict.title_only,
            reason="Retracted source excluded.",
        )
    if lex_verdict.band == "off_topic":
        return lex_verdict
    raw_dec = candidate.get("decision")
    if not isinstance(raw_dec, Mapping):
        return lex_verdict
    raw_band = raw_dec.get("band")
    if raw_band not in _BAND_RANK:
        return lex_verdict
    band: RelevanceBand = raw_band
    raw_reason = raw_dec.get("reason")
    reason = (
        sanitize_evidence_text(raw_reason, max_chars=240)
        if isinstance(raw_reason, str) and raw_reason.strip()
        else lex_verdict.reason
    )
    return RelevanceVerdict(
        band=band,
        matched_terms=lex_verdict.matched_terms,
        matched_bigrams=lex_verdict.matched_bigrams,
        title_only=lex_verdict.title_only,
        reason=reason,
    )


def _evaluate_candidate_honoring_decision(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
    profile: _ContextProfile | None = None,
) -> tuple[RelevanceVerdict, float, int]:
    lex_verdict, score, capped_cites = _evaluate_candidate(candidate, context, profile)
    verdict = _persisted_decision_verdict(candidate, lex_verdict)
    if verdict.band == "off_topic":
        capped_cites = 0
    return verdict, score, capped_cites


def score_candidate_relevance(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
) -> RelevanceVerdict:
    """Classify a candidate source into ``strong | partial | weak | off_topic``."""
    verdict, _score, _cites = _evaluate_candidate_honoring_decision(candidate, context)
    return verdict


def _candidate_order_position(
    candidate: Mapping[str, Any],
    order_map: Mapping[str, int] | None,
) -> int:
    if not order_map:
        return 0
    doi_key = _canonical_doi(candidate.get("doi"))
    if doi_key:
        pos = order_map.get(f"doi:{doi_key}")
        if pos is not None:
            return pos
    title_key = _normalized_title_key(candidate.get("title"))
    if title_key:
        pos = order_map.get(f"title:{title_key}")
        if pos is not None:
            return pos
    return len(order_map)


def _rank_and_filter_with_verdicts[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    apply_max_downloads: bool = True,
    decision_order: Sequence[str] | None = None,
) -> list[tuple[CandidateT, RelevanceVerdict]]:
    profile = _prepare_context_profile(context)
    order_map: dict[str, int] | None = None
    if decision_order:
        order_map = {}
        for pos, key in enumerate(decision_order):
            if isinstance(key, str) and key:
                order_map.setdefault(key, pos)

    retracted_dois: set[str] = set()
    retracted_titles: dict[str, list[Mapping[str, Any]]] = {}
    for cand in candidates:
        if not isinstance(cand, Mapping) or not _is_retracted_candidate(cand):
            continue
        r_doi = _canonical_doi(cand.get("doi"))
        if r_doi:
            retracted_dois.add(r_doi)
        r_title = _normalized_title_key(cand.get("title"))
        if r_title:
            retracted_titles.setdefault(r_title, []).append(cand)

    def _is_retracted_or_twin(cand: Mapping[str, Any]) -> bool:
        if _is_retracted_candidate(cand):
            return True
        c_doi = _canonical_doi(cand.get("doi"))
        if c_doi and c_doi in retracted_dois:
            return True
        c_title = _normalized_title_key(cand.get("title"))
        if c_title and c_title in retracted_titles:
            for ret_cand in retracted_titles[c_title]:
                if not _candidates_authors_compatible(cand, ret_cand):
                    continue
                r_doi = _canonical_doi(ret_cand.get("doi"))
                if (
                    not c_doi
                    or not r_doi
                    or c_doi == r_doi
                    or is_preprint_doi(c_doi)
                    or is_preprint_doi(r_doi)
                ):
                    return True
        return False

    # Tuple layout: (candidate, verdict, order_pos, score, capped_cites, url_prio, first_idx)
    entries: list[tuple[CandidateT, RelevanceVerdict, int, float, int, int, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping):
            continue
        if _is_retracted_or_twin(cand):
            if context.skip_off_topic:
                continue
            verdict = RelevanceVerdict(band="off_topic", reason="Retracted source excluded.")
            entries.append(
                (cand, verdict, _candidate_order_position(cand, order_map), 0.0, 0, 0, idx)
            )
            continue
        verdict, score, capped_cites = _evaluate_candidate_honoring_decision(cand, context, profile)
        if context.skip_off_topic and verdict.band == "off_topic":
            continue
        order_pos = _candidate_order_position(cand, order_map)
        entries.append(
            (cand, verdict, order_pos, score, capped_cites, _candidate_url_priority(cand), idx)
        )

    if dedupe_by_doi and entries:
        deduped: list[tuple[CandidateT, RelevanceVerdict, int, float, int, int, int]] = []
        doi_to_slot: dict[str, int] = {}
        title_to_slots: dict[str, list[int]] = {}

        for entry in entries:
            cand, verdict, order_pos, score, capped_cites, url_prio, idx = entry
            doi_key = _canonical_doi(cand.get("doi"))
            title_key = _normalized_title_key(cand.get("title"))

            existing_slot: int | None = None
            if doi_key and doi_key in doi_to_slot:
                existing_slot = doi_to_slot[doi_key]
            elif title_key and title_key in title_to_slots:
                for slot_idx in title_to_slots[title_key]:
                    prev_cand = deduped[slot_idx][0]
                    prev_doi = _canonical_doi(prev_cand.get("doi"))
                    if doi_key and prev_doi and doi_key != prev_doi:
                        if is_preprint_doi(doi_key) == is_preprint_doi(prev_doi):
                            continue
                    if not _candidates_authors_compatible(cand, prev_cand):
                        continue
                    existing_slot = slot_idx
                    break

            if existing_slot is None:
                slot = len(deduped)
                deduped.append(entry)
                if doi_key:
                    doi_to_slot[doi_key] = slot
                if title_key:
                    title_to_slots.setdefault(title_key, []).append(slot)
            else:
                (
                    prev_cand,
                    prev_verdict,
                    prev_order,
                    prev_score,
                    prev_cites,
                    prev_prio,
                    prev_idx,
                ) = deduped[existing_slot]
                prev_rank_key = (
                    _BAND_RANK[prev_verdict.band],
                    -prev_order,
                    round(prev_score, 6),
                    prev_cites,
                )
                curr_rank_key = (
                    _BAND_RANK[verdict.band],
                    -order_pos,
                    round(score, 6),
                    capped_cites,
                )
                if (url_prio > prev_prio) or (
                    url_prio == prev_prio and curr_rank_key > prev_rank_key
                ):
                    winner_cand = _merge_duplicate_candidate_metadata(cand, prev_cand)
                    winner_prio = url_prio
                else:
                    winner_cand = _merge_duplicate_candidate_metadata(prev_cand, cand)
                    winner_prio = prev_prio
                if curr_rank_key > prev_rank_key:
                    best_verdict, best_order, best_score, best_cites = (
                        verdict,
                        order_pos,
                        score,
                        capped_cites,
                    )
                else:
                    best_verdict, best_order, best_score, best_cites = (
                        prev_verdict,
                        prev_order,
                        prev_score,
                        prev_cites,
                    )
                deduped[existing_slot] = (
                    winner_cand,
                    best_verdict,
                    best_order,
                    best_score,
                    best_cites,
                    winner_prio,
                    prev_idx,
                )
                if doi_key and doi_key not in doi_to_slot:
                    doi_to_slot[doi_key] = existing_slot
                merged_doi = _canonical_doi(winner_cand.get("doi"))
                if merged_doi and merged_doi not in doi_to_slot:
                    doi_to_slot[merged_doi] = existing_slot
                if title_key and existing_slot not in title_to_slots.get(title_key, ()):
                    title_to_slots.setdefault(title_key, []).append(existing_slot)
        entries = deduped

    entries.sort(
        key=lambda item: (
            -_BAND_RANK[item[1].band],
            item[2],
            -round(item[3], 6),
            -item[4],
            item[6],
        )
    )

    if apply_max_downloads and context.max_downloads is not None:
        entries = entries[: context.max_downloads]

    return [(item[0], item[1]) for item in entries]


def rank_and_filter_candidates[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    decision_order: Sequence[str] | None = None,
) -> list[CandidateT]:
    """Rank candidates ``strong -> partial -> weak``, optionally DOI/title dedupe and cap."""
    ranked = _rank_and_filter_with_verdicts(
        candidates,
        context,
        dedupe_by_doi=dedupe_by_doi,
        apply_max_downloads=True,
        decision_order=decision_order,
    )
    return [cand for cand, _verdict in ranked]


def select_decision_batch_indices(
    candidates: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_items: int = 25,
    prefer_cocitation: bool = False,
) -> list[int]:
    """Select unique, non-retracted, non-off-topic candidate indices up to ``max_items``."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items <= 0:
        return []
    profile = _prepare_context_profile(context)
    eligible: list[tuple[int, Mapping[str, Any], int, float, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping) or _is_retracted_candidate(cand):
            continue
        eval_cand = _candidate_with_effective_abstract(cand)
        verdict, lex_score, _cites = _evaluate_candidate(eval_cand, context, profile)
        if verdict.band == "off_topic":
            continue
        co_cites = _non_negative_int(cand.get("co_citation_count")) if prefer_cocitation else 0
        raw_cites = _non_negative_int(cand.get("cited_by_count"))
        eligible.append((idx, cand, co_cites, lex_score, raw_cites))

    eligible.sort(key=lambda item: (-item[2], -round(item[3], 6), -item[4], item[0]))

    selected: list[int] = []
    seen_dois: set[str] = set()
    seen_titles: set[str] = set()
    for idx, cand, _co_cites, _lex_score, _raw_cites in eligible:
        doi_key = _canonical_doi(cand.get("doi"))
        title_key = _normalized_title_key(cand.get("title"))
        if doi_key and doi_key in seen_dois:
            continue
        if title_key and title_key in seen_titles:
            continue
        if doi_key:
            seen_dois.add(doi_key)
        if title_key:
            seen_titles.add(title_key)
        selected.append(idx)
        if len(selected) >= max_items:
            break
    return selected


def _qualitative_decision_reason(
    band: RelevanceBand,
    study_type: StudyType,
    *,
    title_only: bool,
) -> str:
    type_label = {
        "empirical_study": "empirical study",
        "review_or_meta_analysis": "review or meta-analysis",
        "policy_or_theoretical": "policy or theoretical work",
        "other_or_unclear_type": "other or unclear study type",
    }[study_type]
    scope = "title and topic" if title_only else "title and abstract"
    if band == "strong":
        return f"Strong disciplinary and argument alignment ({type_label}) across {scope}."
    if band == "partial":
        return f"Partial disciplinary and argument alignment ({type_label}) across {scope}."
    return f"Limited disciplinary or argument alignment ({type_label})."


def apply_decision_verdicts[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    verdicts_by_index: Mapping[int, DecisionVerdict],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    apply_max_downloads: bool = False,
    skip_off_topic: bool | None = None,
    prefer_cocitation: bool = False,
) -> list[tuple[CandidateT, QualitativeDecision]]:
    """Blend neural DecisionVerdicts with lexical relevance into qualitative-only ranked outcomes."""
    profile = _prepare_context_profile(context)
    effective_skip = context.skip_off_topic if skip_off_topic is None else skip_off_topic

    doi_verdicts: dict[str, DecisionVerdict] = {}
    title_verdicts: dict[str, DecisionVerdict] = {}
    for v_idx, raw_dv in verdicts_by_index.items():
        if not isinstance(raw_dv, DecisionVerdict):
            continue
        if isinstance(v_idx, bool) or not isinstance(v_idx, int):
            continue
        if v_idx < 0 or v_idx >= len(candidates):
            continue
        v_cand = candidates[v_idx]
        if not isinstance(v_cand, Mapping):
            continue
        v_doi = _canonical_doi(v_cand.get("doi"))
        if v_doi and v_doi not in doi_verdicts:
            doi_verdicts[v_doi] = raw_dv
        v_title = _normalized_title_key(v_cand.get("title"))
        if v_title and v_title not in title_verdicts:
            title_verdicts[v_title] = raw_dv

    # Tuple layout: (cand, outcome, sort_score, co_cites, capped_cites, url_prio, first_idx)
    entries: list[tuple[CandidateT, QualitativeDecision, float, int, int, int, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping):
            continue
        eval_cand = _candidate_with_effective_abstract(cand)
        lex_verdict, lex_score, lex_cites = _evaluate_candidate(eval_cand, context, profile)
        co_cites = _non_negative_int(cand.get("co_citation_count"))
        raw_cites = min(_non_negative_int(cand.get("cited_by_count")), _MAX_CITED_BY_TIEBREAK)

        if _is_retracted_candidate(cand):
            outcome = QualitativeDecision(
                verdict=RelevanceVerdict(
                    band="off_topic",
                    matched_terms=lex_verdict.matched_terms,
                    matched_bigrams=lex_verdict.matched_bigrams,
                    title_only=lex_verdict.title_only,
                    reason="Retracted source excluded.",
                ),
                study_type=None,
                demoted=False,
                check_needed=False,
                decision_applied=False,
            )
            sort_score = 0.0
            capped_cites = 0
        elif lex_verdict.band == "off_topic":
            outcome = QualitativeDecision(
                verdict=lex_verdict,
                study_type=None,
                demoted=False,
                check_needed=False,
                decision_applied=False,
            )
            sort_score = min(1.0, max(0.0, lex_score))
            capped_cites = raw_cites if prefer_cocitation else 0
        else:
            entry_dv = verdicts_by_index.get(idx)
            dv = entry_dv if isinstance(entry_dv, DecisionVerdict) else None
            if dv is None:
                cand_doi = _canonical_doi(cand.get("doi"))
                if cand_doi and cand_doi in doi_verdicts:
                    dv = doi_verdicts[cand_doi]
                else:
                    cand_title = _normalized_title_key(cand.get("title"))
                    if cand_title and cand_title in title_verdicts:
                        dv = title_verdicts[cand_title]
            if dv is None:
                outcome = QualitativeDecision(
                    verdict=lex_verdict,
                    study_type=None,
                    demoted=False,
                    check_needed=False,
                    decision_applied=False,
                )
                sort_score = min(1.0, max(0.0, lex_score))
                capped_cites = raw_cites if prefer_cocitation else lex_cites
            else:
                lex_norm = min(1.0, max(0.0, lex_score))
                f = dv.discipline_fit
                s = dv.supports_argument
                sem = (SEMANTIC_FIT_WEIGHT * f) + (SEMANTIC_SUPPORT_WEIGHT * s)
                blended = (BLEND_LEXICAL_WEIGHT * lex_norm) + (BLEND_SEMANTIC_WEIGHT * sem)
                is_low_fit = (f < 0.30) or (s < 0.20)
                is_borderline = (f < 0.50) or (s < 0.45)
                study_type: StudyType = dv.study_type  # type: ignore[assignment]
                if min(f, s) >= 0.55 and sem >= 0.62 and blended >= 0.60:
                    non_borderline_band: RelevanceBand = "strong"
                elif blended >= 0.38:
                    non_borderline_band = "partial"
                else:
                    non_borderline_band = "weak"

                offers_counter = (
                    dv.counter_evidence is not None
                    and dv.counter_evidence >= COUNTER_EVIDENCE_THRESHOLD
                )
                if lex_verdict.title_only:
                    if not is_low_fit and is_borderline and f >= 0.65 and blended >= 0.60:
                        final_band: RelevanceBand = "partial"
                        demoted = _BAND_RANK[final_band] < _BAND_RANK[lex_verdict.band]
                        check_needed = True
                        reason = (
                            "Title-only record shows strong discipline fit; "
                            "verify full text before citing."
                        )
                    elif is_low_fit or is_borderline:
                        final_band = "weak"
                        demoted = _BAND_RANK[final_band] < _BAND_RANK[lex_verdict.band]
                        check_needed = True
                        reason = (
                            "Title-only record shows limited discipline or argument support; "
                            "verify full text before citing."
                        )
                    else:
                        final_band = non_borderline_band
                        demoted = _BAND_RANK[final_band] < _BAND_RANK[lex_verdict.band]
                        check_needed = False
                        reason = _qualitative_decision_reason(
                            final_band, study_type, title_only=True
                        )
                elif is_low_fit:
                    final_band = "off_topic"
                    demoted = True
                    check_needed = False
                    reason = "Demoted: low discipline or argument fit in abstract."
                elif is_borderline:
                    final_band = "weak"
                    demoted = _BAND_RANK[final_band] < _BAND_RANK[lex_verdict.band]
                    check_needed = False
                    reason = "Limited discipline or argument support."
                else:
                    final_band = non_borderline_band
                    demoted = _BAND_RANK[final_band] < _BAND_RANK[lex_verdict.band]
                    check_needed = False
                    reason = _qualitative_decision_reason(final_band, study_type, title_only=False)
                outcome = QualitativeDecision(
                    verdict=RelevanceVerdict(
                        band=final_band,
                        matched_terms=lex_verdict.matched_terms,
                        matched_bigrams=lex_verdict.matched_bigrams,
                        title_only=lex_verdict.title_only,
                        reason=reason,
                    ),
                    study_type=study_type,
                    demoted=demoted,
                    check_needed=check_needed,
                    decision_applied=True,
                    offers_counter_evidence=offers_counter,
                )
                sort_score = blended
                capped_cites = raw_cites if (final_band != "off_topic" or prefer_cocitation) else 0

        if effective_skip and outcome.verdict.band == "off_topic":
            continue
        entries.append(
            (cand, outcome, sort_score, co_cites, capped_cites, _candidate_url_priority(cand), idx)
        )

    if dedupe_by_doi and entries:
        deduped: list[tuple[CandidateT, QualitativeDecision, float, int, int, int, int]] = []
        doi_to_slot: dict[str, int] = {}
        title_to_slot: dict[str, int] = {}
        for entry in entries:
            cand, outcome, sort_score, co_cites, capped_cites, url_prio, idx = entry
            doi_key = _canonical_doi(cand.get("doi"))
            title_key = _normalized_title_key(cand.get("title"))
            existing_slot: int | None = None
            if doi_key and doi_key in doi_to_slot:
                existing_slot = doi_to_slot[doi_key]
            elif title_key and title_key in title_to_slot:
                existing_slot = title_to_slot[title_key]
            if existing_slot is None:
                slot = len(deduped)
                deduped.append(entry)
                if doi_key:
                    doi_to_slot[doi_key] = slot
                if title_key:
                    title_to_slot[title_key] = slot
            else:
                (
                    prev_cand,
                    prev_outcome,
                    prev_score,
                    prev_co,
                    prev_cites,
                    prev_prio,
                    prev_idx,
                ) = deduped[existing_slot]
                prev_rank_key = (
                    1 if prev_outcome.decision_applied else 0,
                    _BAND_RANK[prev_outcome.verdict.band],
                    round(prev_score, 6),
                    prev_cites,
                )
                curr_rank_key = (
                    1 if outcome.decision_applied else 0,
                    _BAND_RANK[outcome.verdict.band],
                    round(sort_score, 6),
                    capped_cites,
                )
                if (url_prio > prev_prio) or (
                    url_prio == prev_prio and curr_rank_key > prev_rank_key
                ):
                    winner_cand = cand
                    winner_prio = url_prio
                else:
                    winner_cand = prev_cand
                    winner_prio = prev_prio
                best_co = max(prev_co, co_cites)
                if curr_rank_key > prev_rank_key:
                    best_outcome, best_score, best_cites = (
                        outcome,
                        sort_score,
                        capped_cites,
                    )
                else:
                    best_outcome, best_score, best_cites = (
                        prev_outcome,
                        prev_score,
                        prev_cites,
                    )
                deduped[existing_slot] = (
                    winner_cand,
                    best_outcome,
                    best_score,
                    best_co,
                    best_cites,
                    winner_prio,
                    prev_idx,
                )
                if doi_key and doi_key not in doi_to_slot:
                    doi_to_slot[doi_key] = existing_slot
                if title_key and title_key not in title_to_slot:
                    title_to_slot[title_key] = existing_slot
        entries = deduped

    entries.sort(
        key=lambda item: (
            -_BAND_RANK[item[1].verdict.band],
            -(item[3] if prefer_cocitation else 0),
            -round(item[2], 6),
            -item[4],
            0 if item[1].decision_applied else 1,
            item[6],
        )
    )

    if apply_max_downloads and context.max_downloads is not None:
        entries = entries[: context.max_downloads]

    return [(item[0], item[1]) for item in entries]


def rank_snowball_candidates(
    candidates: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
) -> list[tuple[dict[str, Any], RelevanceVerdict]]:
    """Rank snowball candidates by band, co-citation count, internal score, and citations.

    Always uses ``skip_off_topic=False`` so seminal co-cited classics remain visible
    alongside qualitative ``RelevanceVerdict`` metadata (zero numeric scores exposed).
    """
    effective_ctx = (
        context
        if (not context.skip_off_topic and context.max_downloads is None)
        else RelevanceContext(
            question=context.question,
            sub_questions=context.sub_questions,
            rubric_criteria=context.rubric_criteria,
            skip_off_topic=False,
            max_downloads=None,
            section_claims=context.section_claims,
        )
    )
    profile = _prepare_context_profile(effective_ctx)

    # Tuple layout: (candidate_copy, verdict, co_citation_count, score, capped_cites, first_idx)
    entries: list[tuple[dict[str, Any], RelevanceVerdict, int, float, int, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping):
            continue
        eval_cand = _candidate_with_effective_abstract(cand)
        verdict, score, _band_cites = _evaluate_candidate(eval_cand, effective_ctx, profile)
        co_cites = _non_negative_int(cand.get("co_citation_count"))
        capped_cites = min(_non_negative_int(cand.get("cited_by_count")), _MAX_CITED_BY_TIEBREAK)
        entries.append((dict(cand), verdict, co_cites, score, capped_cites, idx))

    entries.sort(
        key=lambda item: (
            -_BAND_RANK[item[1].band],
            -item[2],
            -round(item[3], 6),
            -item[4],
            item[5],
        )
    )
    return [(item[0], item[1]) for item in entries]


def find_uncovered_terms(
    hits: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_terms: int = 12,
) -> list[str]:
    """Return question/sub-question content terms appearing in zero non-``off_topic`` hits."""
    limit = max(0, max_terms)
    if limit == 0:
        return []

    target_terms: list[str] = []
    seen_targets: set[str] = set()
    for text in (context.question, *context.sub_questions):
        for term in tokenize_academic_terms(text):
            if term in _ESSAY_TASK_VERBS or term in seen_targets:
                continue
            seen_targets.add(term)
            target_terms.append(term)
    if not target_terms:
        return []

    profile = _prepare_context_profile(context)
    covered: set[str] = set()
    for hit in hits:
        if not isinstance(hit, Mapping):
            continue
        verdict, _score, _cites = _evaluate_candidate_honoring_decision(hit, context, profile)
        if verdict.band == "off_topic":
            continue
        title = hit.get("title")
        abstract = hit.get("abstract")
        topic = _candidate_primary_topic(hit)
        if isinstance(title, str) and title:
            covered.update(tokenize_academic_terms(title))
        if isinstance(abstract, str) and abstract:
            covered.update(tokenize_academic_terms(abstract))
        if topic:
            covered.update(tokenize_academic_terms(topic))

    return [term for term in target_terms if term not in covered][:limit]


def _clamp_text(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3].rstrip() + "..."


def summarize_candidates_for_host(
    hits: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_items: int = 25,
    max_abstract_chars: int = 250,
    decision_order: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Build a deduped, relevance-ordered compact candidate summary."""
    limit = max(0, min(max_items, _MAX_SUMMARY_ITEMS))
    if limit == 0:
        return []
    abstract_limit = max(0, min(max_abstract_chars, _MAX_SUMMARY_ABSTRACT_CHARS))
    ranked = _rank_and_filter_with_verdicts(
        hits,
        context,
        dedupe_by_doi=True,
        apply_max_downloads=False,
        decision_order=decision_order,
    )
    out: list[dict[str, Any]] = []
    for hit, verdict in ranked[:limit]:
        raw_year = hit.get("year")
        if isinstance(raw_year, int) and not isinstance(raw_year, bool):
            year_str = str(raw_year)
        elif isinstance(raw_year, str) and raw_year.strip():
            year_str = _sanitize_remote_text(raw_year)[:16]
        else:
            year_str = ""

        abstract_clean = _sanitize_remote_text(hit.get("abstract"))
        snippet = _clamp_text(abstract_clean, abstract_limit)
        has_open_pdf = bool(_http_url(hit.get("pdf_url")) or _http_url(hit.get("oa_url")))
        out.append(
            {
                "title": _sanitize_remote_text(hit.get("title"))[:300],
                "year": year_str,
                "venue": _candidate_venue(hit),
                "doi": _canonical_doi(hit.get("doi")),
                "cited_by_count": _non_negative_int(hit.get("cited_by_count")),
                "primary_topic": _candidate_primary_topic(hit),
                "relevance_band": verdict.band,
                "matched_terms": list(verdict.matched_terms[:10]),
                "has_open_pdf": has_open_pdf,
                "abstract_snippet": snippet,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Full-page & full-text passage extraction
# ---------------------------------------------------------------------------


def _parse_page_targets(page_spec: str) -> tuple[str | None, frozenset[str]]:
    """Return ``(first_page_token, allowed_page_tokens)`` for Arabic or Roman specs."""
    cleaned = page_spec.strip()
    if not cleaned:
        return None, frozenset()
    parts = [p.strip() for p in _PAGE_RANGE_SEP_RE.split(cleaned) if p.strip()]
    if len(parts) == 2:
        lo_m = _PAGE_TOKEN_RE.search(parts[0])
        hi_m = _PAGE_TOKEN_RE.search(parts[1])
        if lo_m is not None and hi_m is not None:
            lo_s = lo_m.group(1).casefold()
            hi_s = hi_m.group(1).casefold()
            if lo_s.isascii() and lo_s.isdigit() and hi_s.isascii() and hi_s.isdigit():
                lo_i, hi_i = int(lo_s), int(hi_s)
                if lo_i <= hi_i and (hi_i - lo_i) <= 10:
                    return lo_s, frozenset(str(n) for n in range(lo_i, hi_i + 1))
                return lo_s, frozenset({lo_s, hi_s})
            lo_r = parse_roman_page(lo_s)
            hi_r = parse_roman_page(hi_s)
            if lo_r is not None and hi_r is not None and lo_r <= hi_r and (hi_r - lo_r) <= 10:
                tokens = {
                    tok for n in range(lo_r, hi_r + 1) if (tok := format_roman_page(n)) is not None
                }
                return lo_s, frozenset(tokens)
            return lo_s, frozenset({lo_s, hi_s})

    first_m = _PAGE_TOKEN_RE.search(cleaned)
    if first_m is None:
        return None, frozenset()
    tok = first_m.group(1).casefold()
    return tok, frozenset({tok})


def _standalone_page_token(line: str) -> str | None:
    m_num = _STANDALONE_ARABIC_PAGE_RE.match(line)
    if m_num is not None:
        return m_num.group(1)
    m_rom = _STANDALONE_ROMAN_PAGE_RE.match(line.casefold())
    if m_rom is not None and parse_roman_page(m_rom.group(1)) is not None:
        return m_rom.group(1)
    return None


def _is_nearby_page_token(found: str, target: str) -> bool:
    if found == target:
        return False
    if found.isascii() and found.isdigit() and target.isascii() and target.isdigit():
        return 1 <= abs(int(found) - int(target)) <= 5
    f_r = parse_roman_page(found)
    t_r = parse_roman_page(target)
    if f_r is not None and t_r is not None:
        return 1 <= abs(f_r - t_r) <= 5
    return False


_NON_PAGE_NEXT_PREFIXES: Final[tuple[str, ...]] = (
    "http://",
    "https://",
    "www.",
    "doi:",
    "footnote",
    "note:",
)
_NON_PAGE_LOOKAHEAD_WINDOW: Final[int] = 12


def _is_standalone_arabic_digit(line: str) -> bool:
    stripped = line.strip()
    return 1 <= len(stripped) <= 5 and stripped.isascii() and stripped.isdigit()


def _looks_like_non_page_standalone_digit(lines: Sequence[str], idx: int) -> bool:
    """Identify standalone numeric lines that are footnotes/URLs/table cells in O(1) time."""
    if idx < 0 or idx >= len(lines):
        return False
    if not _is_standalone_arabic_digit(lines[idx]):
        return False

    next_non_empty: list[tuple[int, str]] = []
    limit = min(len(lines), idx + 1 + _NON_PAGE_LOOKAHEAD_WINDOW)
    for j in range(idx + 1, limit):
        stripped = lines[j].strip()
        if stripped:
            next_non_empty.append((j, stripped))
            if len(next_non_empty) == 3:
                break

    if not next_non_empty:
        return False

    first_text = next_non_empty[0][1]
    if first_text.casefold().startswith(_NON_PAGE_NEXT_PREFIXES):
        return True

    # Immediately adjacent standalone numeric line (e.g. vertical table/axis values "43\n1\n20\n41").
    if _is_standalone_arabic_digit(first_text):
        return True

    # Another standalone numeric line within the next 2 non-empty lines (e.g. dense footnote list
    # "2\n...\n3\n..."), unless that second line is a clean footer at the very end of the document.
    if len(next_non_empty) >= 2:
        second_idx, second_text = next_non_empty[1]
        if _is_standalone_arabic_digit(second_text):
            if len(next_non_empty) >= 3:
                return True
            tail_limit = min(len(lines), second_idx + 1 + _NON_PAGE_LOOKAHEAD_WINDOW)
            for k in range(second_idx + 1, tail_limit):
                if lines[k].strip():
                    return True
            if tail_limit < len(lines):
                return True
            return False

    return False


def _extract_full_page_text(
    source_text: str,
    page: str,
    *,
    max_page_chars: int,
) -> tuple[str | None, str | None, bool, bool]:
    """Extract the full cited page block up to ``max_page_chars`` (rejoined hyphen wraps).

    Returns ``(page_text, matched_page_token, clipped, page_boundary_explicit)``.
    """
    target_tok, allowed_tokens = _parse_page_targets(page)
    if target_tok is None:
        return None, None, False, False

    lines = source_text.splitlines()
    if not lines:
        return None, None, False, False

    # 1. Explicit page boundary headers: "[p. 12]", "--- Page 12 ---", "[Page 12]", "Page 12", "[p. iv]".
    explicit_idx: int | None = None
    explicit_rest = ""
    explicit_header_count = 0
    for idx, line in enumerate(lines):
        m = _EXPLICIT_PAGE_HEADER_RE.match(line.strip())
        if m is not None:
            explicit_header_count += 1
            if explicit_idx is None and m.group(1).casefold() in allowed_tokens:
                explicit_idx = idx
                explicit_rest = m.group(2).strip()
    has_multi_explicit_headers = explicit_header_count >= 2
    if explicit_idx is not None:
        collected: list[str] = []
        total_chars = 0
        clipped = False
        if explicit_rest:
            if len(explicit_rest) > max_page_chars:
                collected.append(explicit_rest[:max_page_chars])
                return "\n".join(collected), target_tok, True, True
            collected.append(explicit_rest)
            total_chars = len(explicit_rest)
        for idx in range(explicit_idx + 1, len(lines)):
            stripped = lines[idx].strip()
            if not stripped:
                continue
            m_hdr = _EXPLICIT_PAGE_HEADER_RE.match(stripped)
            if m_hdr is not None:
                if m_hdr.group(1).casefold() in allowed_tokens:
                    rest = m_hdr.group(2).strip()
                    if rest:
                        sep = 1 if collected else 0
                        if total_chars + len(rest) + sep > max_page_chars:
                            remaining = max_page_chars - total_chars - sep
                            if remaining > 0:
                                collected.append(rest[:remaining])
                            clipped = True
                            break
                        collected.append(rest)
                        total_chars += len(rest) + sep
                    continue
                break
            if not has_multi_explicit_headers:
                standalone = _standalone_page_token(stripped)
                if (
                    standalone is not None
                    and standalone not in allowed_tokens
                    and _is_nearby_page_token(standalone, target_tok)
                    and not _looks_like_non_page_standalone_digit(lines, idx)
                ):
                    break
            sep = 1 if collected else 0
            if total_chars + len(stripped) + sep > max_page_chars:
                remaining = max_page_chars - total_chars - sep
                if remaining > 0:
                    collected.append(stripped[:remaining])
                clipped = True
                break
            collected.append(stripped)
            total_chars += len(stripped) + sep
        if collected:
            return "\n".join(collected), target_tok, clipped, True

    # 2. Standalone numeric/Roman page lines, detecting footer vs header orientation.
    standalone_idx: int | None = None
    fallback_standalone_idx: int | None = None
    for idx, line in enumerate(lines):
        tok = _standalone_page_token(line)
        if tok is not None and tok in allowed_tokens:
            if fallback_standalone_idx is None:
                fallback_standalone_idx = idx
            if not _looks_like_non_page_standalone_digit(lines, idx):
                standalone_idx = idx
                break
    if standalone_idx is None:
        standalone_idx = fallback_standalone_idx

    if standalone_idx is not None:
        non_empty = [(idx, line.strip()) for idx, line in enumerate(lines) if line.strip()]
        last_is_standalone = bool(non_empty and _standalone_page_token(non_empty[-1][1]))
        first_is_standalone = bool(non_empty and _standalone_page_token(non_empty[0][1]))
        is_footer = last_is_standalone and (not first_is_standalone or len(non_empty) >= 2)
        has_prose_before = any(
            _standalone_page_token(text) is None for idx, text in non_empty if idx < standalone_idx
        )
        has_prose_after = any(
            _standalone_page_token(text) is None for idx, text in non_empty if idx > standalone_idx
        )
        if is_footer and has_prose_before:
            collected_rev: list[str] = []
            total_chars = 0
            clipped = False
            for idx in range(standalone_idx - 1, -1, -1):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                tok = _standalone_page_token(stripped)
                if (
                    tok is not None
                    and tok not in allowed_tokens
                    and _is_nearby_page_token(tok, target_tok)
                    and not _looks_like_non_page_standalone_digit(lines, idx)
                ):
                    break
                if _EXPLICIT_PAGE_HEADER_RE.match(stripped):
                    break
                if total_chars + len(stripped) + 1 > max_page_chars:
                    clipped = True
                    break
                collected_rev.append(stripped)
                total_chars += len(stripped) + 1
            if collected_rev:
                return "\n".join(reversed(collected_rev)), target_tok, clipped, False
        elif has_prose_after:
            collected = []
            total_chars = 0
            clipped = False
            for idx in range(standalone_idx + 1, len(lines)):
                stripped = lines[idx].strip()
                if not stripped:
                    continue
                tok = _standalone_page_token(stripped)
                if (
                    tok is not None
                    and tok not in allowed_tokens
                    and _is_nearby_page_token(tok, target_tok)
                    and not _looks_like_non_page_standalone_digit(lines, idx)
                ):
                    break
                if _EXPLICIT_PAGE_HEADER_RE.match(stripped):
                    break
                if total_chars + len(stripped) + 1 > max_page_chars:
                    remaining = max_page_chars - total_chars
                    if remaining > 0:
                        collected.append(stripped[:remaining])
                    clipped = True
                    break
                collected.append(stripped)
                total_chars += len(stripped) + 1
            if collected:
                return "\n".join(collected), target_tok, clipped, False

    # 2b. Running headers with embedded folios (e.g. "14   J. Smith").
    hdr_idx = find_running_header_start(lines, allowed_tokens)
    if hdr_idx is not None:
        collected = []
        total_chars = 0
        clipped = False
        for idx in range(hdr_idx + 1, len(lines)):
            stripped = lines[idx].strip()
            if not stripped:
                continue
            next_tok = running_header_page_token(stripped)
            if next_tok is not None and next_tok.casefold() not in allowed_tokens:
                break
            if _EXPLICIT_PAGE_HEADER_RE.match(stripped):
                break
            sep = 1 if collected else 0
            if total_chars + len(stripped) + sep > max_page_chars:
                remaining = max_page_chars - total_chars - sep
                if remaining > 0:
                    collected.append(stripped[:remaining])
                clipped = True
                break
            collected.append(stripped)
            total_chars += len(stripped) + sep
        if collected:
            return "\n".join(collected), target_tok, clipped, False

    # 3. Inline "Page N" / "p. N" fallback when no standalone page markers exist.
    has_any_standalone = any(_standalone_page_token(line) is not None for line in lines)
    if has_any_standalone:
        return None, None, False, False
    fallback_re = re.compile(
        rf"(?:\bpages?\s++{re.escape(target_tok)}\b|\bp\.\s*+{re.escape(target_tok)}\b)",
        re.IGNORECASE,
    )
    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if fallback_re.search(line):
            start_idx = idx
            break
    if start_idx is None:
        return None, None, False, False
    first_line = lines[start_idx].strip()
    if len(first_line) > max_page_chars:
        return first_line[:max_page_chars], target_tok, True, False
    collected = [first_line]
    total_chars = len(first_line)
    clipped = False
    for idx in range(start_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if _EXPLICIT_PAGE_HEADER_RE.match(stripped):
            break
        if total_chars + len(stripped) + 1 > max_page_chars:
            remaining = max_page_chars - total_chars - 1
            if remaining > 0:
                collected.append(stripped[:remaining])
            clipped = True
            break
        collected.append(stripped)
        total_chars += len(stripped) + 1
    return "\n".join(collected), target_tok, clipped, False


def _split_into_segments(text: str, max_chars: int) -> list[str]:
    """Split dehyphenated text into clean line/sentence segments in linear time."""
    segments: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _standalone_page_token(stripped) is not None:
            continue
        m_hdr = _EXPLICIT_PAGE_HEADER_RE.match(stripped)
        if m_hdr is not None:
            rest = m_hdr.group(2).strip()
            if not rest:
                continue
            stripped = rest
        if len(stripped) > max_chars:
            parts = [p.strip() for p in _SENTENCE_BREAK_RE.split(stripped) if p.strip()]
            segments.extend(parts or [stripped])
        else:
            segments.append(stripped)
    return segments


def extract_best_passage(
    source_text: str,
    query_text: str,
    *,
    page: str | None = None,
    max_chars: int = 600,
    max_page_chars: int = 12_000,
) -> PassageExtract:
    """Extract the best matching passage window from a cited page or full source text.

    Matches ``[p. ...]``, ``--- Page N ---``, ``[Page N]``, and standalone page markers
    up to ``max_page_chars``, rejoins hyphenated PDF line-wraps (``-\\n`` before lowercase
    letters), and selects the highest-overlap multi-line/sentence window up to ``max_chars``
    in strictly linear O(N) time.
    """
    if max_chars <= 0:
        return PassageExtract(
            text="", page=None, page_matched=False, matched_terms=(), truncated=True
        )
    if not isinstance(source_text, str) or not source_text.strip():
        return PassageExtract(
            text="", page=None, page_matched=False, matched_terms=(), truncated=False
        )

    page_limit = max(max_chars, max_page_chars)
    matched_page: str | None = None
    page_matched = False
    page_clipped = False
    scope_text = source_text

    if isinstance(page, str) and page.strip():
        extracted_page, matched_tok, clipped, _explicit = _extract_full_page_text(
            source_text,
            page,
            max_page_chars=page_limit,
        )
        if extracted_page is not None:
            scope_text = extracted_page
            matched_page = matched_tok
            page_matched = True
            page_clipped = clipped

    # Rejoin hyphenated PDF line-wraps ("-\n" before lowercase letters) in O(N).
    dehyphenated = HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", scope_text)
    segments = _split_into_segments(dehyphenated, max_chars)
    if not segments:
        fallback = " ".join(dehyphenated.split())
        clamped = _clamp_text(fallback, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(fallback) > max_chars,
        )

    raw_q_tokens = tokenize_academic_terms(query_text)
    q_tokens = [tok for tok in raw_q_tokens if tok not in _ESSAY_TASK_VERBS] or raw_q_tokens
    if not q_tokens:
        joined_leading = " ".join(segments)
        clamped = _clamp_text(joined_leading, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(joined_leading) > max_chars,
        )

    q_weights: dict[str, float] = {}
    for tok in q_tokens:
        if tok not in q_weights:
            q_weights[tok] = _BOILERPLATE_WEIGHT if tok in _ACADEMIC_BOILERPLATE_TERMS else 1.0
    q_bigrams = _adjacent_bigrams(q_tokens)

    # Pre-tokenize each segment once in O(N).
    seg_matched_terms: list[frozenset[str]] = []
    seg_matched_bigrams: list[frozenset[tuple[str, str]]] = []
    for seg in segments:
        s_toks = tokenize_academic_terms(seg)
        seg_matched_terms.append(frozenset(tok for tok in s_toks if tok in q_weights))
        if q_bigrams and len(s_toks) >= 2:
            seg_matched_bigrams.append(frozenset(_adjacent_bigrams(s_toks) & q_bigrams))
        else:
            seg_matched_bigrams.append(frozenset())

    # Two-pointer sliding window of consecutive segments fitting within max_chars: O(M).
    term_counts: dict[str, int] = {}
    bigram_counts: dict[tuple[str, str], int] = {}
    unique_term_weight = 0.0
    unique_bigram_count = 0
    total_term_hits = 0

    best_score = -1.0
    best_span = (0, 0)
    best_terms: tuple[str, ...] = ()

    left = 0
    window_chars = 0

    def _add_seg(idx: int) -> None:
        nonlocal unique_term_weight, unique_bigram_count, total_term_hits
        for tok in seg_matched_terms[idx]:
            prev = term_counts.get(tok, 0)
            if prev == 0:
                unique_term_weight += q_weights[tok]
            term_counts[tok] = prev + 1
            total_term_hits += 1
        for bg in seg_matched_bigrams[idx]:
            prev_b = bigram_counts.get(bg, 0)
            if prev_b == 0:
                unique_bigram_count += 1
            bigram_counts[bg] = prev_b + 1

    def _remove_seg(idx: int) -> None:
        nonlocal unique_term_weight, unique_bigram_count, total_term_hits
        for tok in seg_matched_terms[idx]:
            prev = term_counts.get(tok, 0)
            if prev <= 1:
                term_counts.pop(tok, None)
                unique_term_weight -= q_weights[tok]
            else:
                term_counts[tok] = prev - 1
            total_term_hits -= 1
        for bg in seg_matched_bigrams[idx]:
            prev_b = bigram_counts.get(bg, 0)
            if prev_b <= 1:
                bigram_counts.pop(bg, None)
                unique_bigram_count -= 1
            else:
                bigram_counts[bg] = prev_b - 1

    for right, seg in enumerate(segments):
        seg_len = len(seg)
        window_chars += seg_len if right == left else (seg_len + 1)
        _add_seg(right)

        while left < right and window_chars > max_chars:
            removed_len = len(segments[left])
            window_chars -= removed_len + 1
            _remove_seg(left)
            left += 1

        if unique_term_weight > 0.0:
            window_score = (
                unique_term_weight + (0.6 * unique_bigram_count) + (0.05 * total_term_hits)
            )
            if window_score > best_score:
                best_score = window_score
                best_span = (left, right)
                best_terms = tuple(tok for tok in q_weights if tok in term_counts)

    if best_score <= 0.0:
        joined = " ".join(segments)
        clamped = _clamp_text(joined, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(joined) > max_chars,
        )

    start_i, end_i = best_span
    window_text = " ".join(segments[start_i : end_i + 1]).strip()
    clamped = _clamp_text(window_text, max_chars)
    was_truncated = (
        page_clipped or len(window_text) > max_chars or start_i > 0 or end_i < len(segments) - 1
    )
    return PassageExtract(
        text=clamped,
        page=matched_page,
        page_matched=page_matched,
        matched_terms=best_terms,
        truncated=was_truncated,
    )


def extract_full_page_text(
    source_text: str,
    page: str,
    *,
    max_page_chars: int = 12_000,
) -> str | None:
    """Extract the full cited page text up to ``max_page_chars`` with hyphen wraps rejoined."""
    if not isinstance(source_text, str) or not source_text.strip():
        return None
    if not isinstance(page, str) or not page.strip() or max_page_chars <= 0:
        return None
    extracted, _tok, _clipped, _explicit = _extract_full_page_text(
        source_text,
        page,
        max_page_chars=max_page_chars,
    )
    if extracted is None:
        return None
    return HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", extracted)


def extract_key_numeric_facts(text: str) -> tuple[str, ...]:
    """Extract normalized signed, scaled, half-up-rounded numeric facts in linear O(N) time.

    Ignores citation years (1900-2099), page numbers (``p. 12``, ``pp. 12-14``),
    and legal locators (``s. 12``, ``para. 4``, ``Art. 8``).
    """
    return extract_numeric_facts_v2(
        text,
        clean_text_fn=strip_citation_markers,
        bidi_trans=_BIDI_AND_CONTROL_TRANS,
    )


def assess_claim_grounding(
    sentence_text: str,
    source_text: str | None,
    *,
    page: str | None = None,
    secondary_primary_author: str | None = None,
    peer_source_texts: Sequence[tuple[str, str | None]] = (),
    max_excerpt_chars: int = 600,
    include_excerpt: bool = True,
    source_id: str | None = None,
    source_numeric_cache: dict[str, frozenset[str]] | None = None,
    source_token_cache: dict[str, frozenset[str]] | None = None,
) -> ClaimGroundingResult:
    """Assess qualitative claim-to-source grounding and extract a bounded evidence excerpt."""
    if max_excerpt_chars <= 0:
        raise ValueError("max_excerpt_chars must be positive")
    if not isinstance(source_text, str) or not source_text.strip():
        return ClaimGroundingResult(
            excerpt="",
            match_mode="none",
            support_signal="unassessable_no_text",
        )

    def _cached_full_tokens(sid: str | None, text: str) -> frozenset[str]:
        if source_token_cache is not None and sid:
            cached = source_token_cache.get(sid)
            if cached is not None:
                return cached
        tokens = frozenset(tokenize_academic_terms(HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", text)))
        if source_token_cache is not None and sid:
            source_token_cache[sid] = tokens
        return tokens

    def _cached_full_nums(sid: str | None, text: str) -> frozenset[str]:
        if source_numeric_cache is not None and sid:
            cached = source_numeric_cache.get(sid)
            if cached is not None:
                return cached
        nums = frozenset(extract_key_numeric_facts(text))
        if source_numeric_cache is not None and sid:
            source_numeric_cache[sid] = nums
        return nums

    clean_sentence = strip_citation_markers(sentence_text)
    clean_secondary = (
        secondary_primary_author.strip()
        if isinstance(secondary_primary_author, str) and secondary_primary_author.strip()
        else None
    )
    query_text = (
        f"{clean_secondary} {clean_sentence}".strip() if clean_secondary else clean_sentence
    )

    page_text: str | None = None
    page_boundary_explicit = False
    if isinstance(page, str) and page.strip() and not is_non_page_locator(page):
        extracted_page, _tok, _clipped, page_boundary_explicit = _extract_full_page_text(
            source_text,
            page,
            max_page_chars=12_000,
        )
        if extracted_page is not None:
            page_text = HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", extracted_page)

    match_mode: MatchMode
    excerpt = ""
    if page_text is not None:
        if include_excerpt:
            collapsed_page = " ".join(page_text.split()).strip()
            if len(collapsed_page) <= max_excerpt_chars:
                excerpt = collapsed_page
            else:
                passage = extract_best_passage(
                    page_text,
                    query_text,
                    page=None,
                    max_chars=max_excerpt_chars,
                )
                excerpt = passage.text
        match_mode = "page"
        scope_tokens: frozenset[str] = frozenset(tokenize_academic_terms(page_text))
        use_full_source_for_nums = clean_secondary is not None
    else:
        scope_tokens = _cached_full_tokens(source_id, source_text)
        if include_excerpt:
            passage = extract_best_passage(
                source_text,
                query_text,
                page=None,
                max_chars=max_excerpt_chars,
            )
            excerpt = passage.text
            match_mode = "keyword" if passage.matched_terms else "leading"
        else:
            raw_qt = tokenize_academic_terms(query_text)
            q_terms = [t for t in raw_qt if t not in _ESSAY_TASK_VERBS] or raw_qt
            match_mode = "keyword" if any(t in scope_tokens for t in q_terms) else "leading"
        use_full_source_for_nums = True

    raw_sent_tokens = tokenize_academic_terms(clean_sentence)
    filtered_sent = [t for t in raw_sent_tokens if t not in _ESSAY_TASK_VERBS] or raw_sent_tokens
    unique_q = tuple(dict.fromkeys(filtered_sent))
    overlap_terms = tuple(tok for tok in unique_q if tok in scope_tokens)
    substantive_overlap = tuple(
        tok for tok in overlap_terms if tok not in _ACADEMIC_BOILERPLATE_TERMS
    )

    sent_nums = extract_key_numeric_facts(clean_sentence)
    numeric_mismatches: tuple[str, ...] = ()
    peer_nums: set[str] | None = None
    if sent_nums:
        if use_full_source_for_nums or page_text is None:
            primary_nums = _cached_full_nums(source_id, source_text)
        else:
            primary_nums = frozenset(extract_key_numeric_facts(page_text))
        missing_nums = [num for num in sent_nums if num not in primary_nums]
        if missing_nums and peer_source_texts:
            peer_nums = set()
            for peer_sid, peer_text in peer_source_texts:
                if isinstance(peer_text, str) and peer_text.strip():
                    peer_nums.update(_cached_full_nums(peer_sid or None, peer_text))
            missing_nums = [num for num in missing_nums if num not in peer_nums]
        numeric_mismatches = tuple(missing_nums)

    if (
        page_text is not None
        and not page_boundary_explicit
        and bool(unique_q)
        and not overlap_terms
    ):
        full_tokens = _cached_full_tokens(source_id, source_text)
        full_overlap = tuple(tok for tok in unique_q if tok in full_tokens)
        full_substantive = tuple(
            tok for tok in full_overlap if tok not in _ACADEMIC_BOILERPLATE_TERMS
        )
        full_missing: list[str] = []
        if sent_nums:
            if use_full_source_for_nums:
                full_missing = list(numeric_mismatches)
            else:
                full_primary_nums = _cached_full_nums(source_id, source_text)
                full_missing = [num for num in sent_nums if num not in full_primary_nums]
                if full_missing and peer_source_texts:
                    if peer_nums is None:
                        peer_nums = set()
                        for peer_sid, peer_text in peer_source_texts:
                            if isinstance(peer_text, str) and peer_text.strip():
                                peer_nums.update(_cached_full_nums(peer_sid or None, peer_text))
                    full_missing = [num for num in full_missing if num not in peer_nums]

        num_resolved = bool(numeric_mismatches) and len(full_missing) < len(numeric_mismatches)
        overlap_resolved = bool(unique_q) and not overlap_terms and bool(full_overlap)
        if num_resolved or overlap_resolved:
            scope_tokens = full_tokens
            overlap_terms = full_overlap
            substantive_overlap = full_substantive
            numeric_mismatches = tuple(full_missing)
            if include_excerpt:
                passage = extract_best_passage(
                    source_text,
                    query_text,
                    page=None,
                    max_chars=max_excerpt_chars,
                )
                excerpt = passage.text
                match_mode = "keyword" if passage.matched_terms else "leading"
            elif full_overlap:
                match_mode = "keyword"
            else:
                raw_qt = tokenize_academic_terms(query_text)
                q_terms = [t for t in raw_qt if t not in _ESSAY_TASK_VERBS] or raw_qt
                match_mode = "keyword" if any(t in full_tokens for t in q_terms) else "leading"

    support_signal: SupportSignal
    if numeric_mismatches:
        support_signal = "number_mismatch"
    elif not unique_q:
        support_signal = "grounded" if sent_nums else "excerpt_unlocated"
    elif not scope_tokens:
        support_signal = "excerpt_unlocated"
    elif not overlap_terms:
        support_signal = "no_overlap" if len(unique_q) >= 2 else "excerpt_unlocated"
    elif len(substantive_overlap) >= 2:
        support_signal = "grounded"
    elif len(substantive_overlap) == 1 and (len(unique_q) <= 2 or bool(sent_nums)):
        support_signal = "grounded"
    else:
        support_signal = "weak_overlap"

    return ClaimGroundingResult(
        excerpt=excerpt,
        match_mode=match_mode,
        support_signal=support_signal,
        overlap_terms=overlap_terms,
        numeric_mismatches=numeric_mismatches,
    )


class SourceGroundingIndex:
    """Pure zero-I/O per-pass lazy index over opened source texts for quotes and claim grounding.

    Owns internal lazy caches for normalized source text (plain, margin-line-number-stripped,
    hyphen-wrap-collapsed, edge-stripped, and punctuation-attached footnote-superscript-stripped),
    numeric facts, and academic content tokens.
    """

    def __init__(
        self,
        source_texts_by_id: Mapping[str, str] | None = None,
        *,
        edge_stripped_source_texts_by_id: Mapping[str, str] | None = None,
    ) -> None:
        self._texts: dict[str, str] = {
            sid: text
            for sid, text in (source_texts_by_id or {}).items()
            if isinstance(sid, str) and isinstance(text, str) and text.strip()
        }
        self._edge_texts: dict[str, str] = {
            sid: text
            for sid, text in (edge_stripped_source_texts_by_id or {}).items()
            if isinstance(sid, str) and isinstance(text, str) and text.strip()
        }
        self._primary_quote_cache: dict[str, tuple[str, str | None]] = {}
        self._secondary_quote_cache: dict[str, tuple[str, ...]] = {}
        self._numeric_cache: dict[str, frozenset[str]] = {}
        self._token_cache: dict[str, frozenset[str]] = {}

    def __bool__(self) -> bool:
        return bool(self._texts)

    def has_source(self, source_id: str) -> bool:
        """Return True when non-empty opened text is indexed for ``source_id``."""
        return source_id in self._texts

    def raw_text(self, source_id: str) -> str | None:
        """Return the raw opened source text for ``source_id``, or None if absent."""
        return self._texts.get(source_id)

    def numeric_facts(self, source_id: str) -> frozenset[str]:
        """Return cached normalized key numeric facts for ``source_id``."""
        cached = self._numeric_cache.get(source_id)
        if cached is not None:
            return cached
        text = self._texts.get(source_id)
        if text is None:
            return frozenset()
        nums = frozenset(extract_key_numeric_facts(text))
        self._numeric_cache[source_id] = nums
        return nums

    def content_tokens(self, source_id: str) -> frozenset[str]:
        """Return cached normalized academic content tokens for ``source_id``."""
        cached = self._token_cache.get(source_id)
        if cached is not None:
            return cached
        text = self._texts.get(source_id)
        if text is None:
            return frozenset()
        tokens = frozenset(tokenize_academic_terms(HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", text)))
        self._token_cache[source_id] = tokens
        return tokens

    def _primary_quote_haystacks(self, source_id: str) -> tuple[str, str | None] | None:
        cached = self._primary_quote_cache.get(source_id)
        if cached is not None:
            return cached
        src_text = self._texts.get(source_id)
        if src_text is None:
            return None
        norm_src = normalize_quote_text(src_text)
        stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
        norm_margin = normalize_quote_text(stripped_margin) if stripped_margin != src_text else None
        cached = (norm_src, norm_margin)
        self._primary_quote_cache[source_id] = cached
        return cached

    def _secondary_quote_haystacks(self, source_id: str) -> tuple[str, ...]:
        cached = self._secondary_quote_cache.get(source_id)
        if cached is not None:
            return cached
        primary = self._primary_quote_haystacks(source_id)
        if primary is None:
            return ()
        src_text = self._texts[source_id]
        norm_src, norm_margin = primary
        edge_stripped_text = self._edge_texts.get(source_id, "")
        seen: set[str] = {norm_src}
        if norm_margin is not None:
            seen.add(norm_margin)
        out: list[str] = []

        def _add(candidate: str) -> None:
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)

        def _add_with_footnotes(raw: str) -> None:
            stripped_fn = strip_punctuation_footnote_superscripts(raw)
            if stripped_fn != raw:
                _add(normalize_quote_text(stripped_fn))
                _add(normalize_quote_text_with_hyphen_wraps(stripped_fn))

        _add(normalize_quote_text_with_hyphen_wraps(src_text))
        _add_with_footnotes(src_text)
        if norm_margin is not None:
            stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
            _add(normalize_quote_text_with_hyphen_wraps(stripped_margin))
            _add_with_footnotes(stripped_margin)
        if edge_stripped_text:
            _add(normalize_quote_text(edge_stripped_text))
            _add(normalize_quote_text_with_hyphen_wraps(edge_stripped_text))
            _add_with_footnotes(edge_stripped_text)
            edge_margin = MARGIN_LINE_NUM_RE.sub("", edge_stripped_text)
            if edge_margin != edge_stripped_text:
                _add(normalize_quote_text(edge_margin))
                _add(normalize_quote_text_with_hyphen_wraps(edge_margin))
                _add_with_footnotes(edge_margin)
        secondary = tuple(out)
        self._secondary_quote_cache[source_id] = secondary
        return secondary

    def contains_quote(
        self,
        source_id: str,
        quote: str,
        *,
        normalized: bool = False,
    ) -> bool:
        """Return True when ``quote`` matches the indexed source text for ``source_id``."""
        norm_quote = quote if normalized else normalize_quote_text(quote)
        if not norm_quote:
            return False
        primary = self._primary_quote_haystacks(source_id)
        if primary is None:
            return False
        if quote_appears_in_normalized(norm_quote, primary[0], primary[1]):
            return True
        secondary = self._secondary_quote_haystacks(source_id)
        return bool(
            secondary and quote_appears_in_normalized(norm_quote, "", extra_norm_sources=secondary)
        )

    def contains_quote_on_page(
        self,
        source_id: str,
        page: str,
        quote: str,
        *,
        normalized: bool = False,
    ) -> bool | None:
        """Check ``quote`` within a resolved cited page/range; return None if page is unresolved."""
        src_text = self._texts.get(source_id)
        if src_text is None or not page.strip() or is_non_page_locator(page):
            return None
        page_text, _tok, _clipped, _explicit = _extract_full_page_text(
            src_text, page, max_page_chars=12_000
        )
        if page_text is None:
            return None
        norm_quote = quote if normalized else normalize_quote_text(quote)
        if not norm_quote:
            return False
        if quote_appears_in_text(norm_quote, page_text):
            return True
        edge_text = self._edge_texts.get(source_id)
        if edge_text:
            edge_page, _etok, _eclipped, _eexplicit = _extract_full_page_text(
                edge_text, page, max_page_chars=12_000
            )
            if edge_page is not None and quote_appears_in_text(norm_quote, edge_page):
                return True
        return False

    def ground_sentence_anchors(
        self,
        sentence_text: str,
        anchors: Sequence[CitationAnchor],
        *,
        include_excerpt: bool = True,
        max_excerpt_chars: int = 600,
        skip_source_ids: Collection[str] = (),
        only_present_sources: bool = False,
    ) -> list[tuple[CitationAnchor, ClaimGroundingResult]]:
        """Deduplicate sentence anchors by ``(source_id, page)`` and ground each with peers."""
        if max_excerpt_chars <= 0:
            raise ValueError("max_excerpt_chars must be positive")
        unique_anchors: list[CitationAnchor] = []
        seen_pairs: set[tuple[str, str | None]] = set()
        for anchor in anchors:
            pair = (anchor.source_id, anchor.page)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            unique_anchors.append(anchor)

        skip_set = frozenset(skip_source_ids) if skip_source_ids else frozenset()
        results: list[tuple[CitationAnchor, ClaimGroundingResult]] = []
        for anchor in unique_anchors:
            sid = anchor.source_id
            if sid in skip_set:
                continue
            src_text = self._texts.get(sid)
            if only_present_sources and src_text is None:
                continue
            peer_texts = tuple(
                (other_sid, self._texts.get(other_sid))
                for other_sid in dict.fromkeys(
                    other.source_id for other in unique_anchors if other.source_id != sid
                )
            )
            grounding = assess_claim_grounding(
                sentence_text,
                src_text,
                page=anchor.page,
                secondary_primary_author=anchor.primary_author,
                peer_source_texts=peer_texts,
                max_excerpt_chars=max_excerpt_chars,
                include_excerpt=include_excerpt,
                source_id=sid,
                source_numeric_cache=self._numeric_cache,
                source_token_cache=self._token_cache,
            )
            results.append((anchor, grounding))
        return results


def is_evidence_record_off_topic(
    record: EvidenceRecord,
    contract: AssignmentContract,
    *,
    section_claims: Sequence[str] = (),
) -> bool:
    """Return True when ``record`` scores ``off_topic`` against both ``contract`` and ``section_claims``."""
    cand = _evidence_record_as_candidate(record)
    contract_ctx = RelevanceContext(
        question=contract.question,
        rubric_criteria=_contract_rubric_criteria_texts(contract),
    )
    if score_candidate_relevance(cand, contract_ctx).band != "off_topic":
        return False
    clean_claims = tuple(c.strip() for c in section_claims if isinstance(c, str) and c.strip())
    if not clean_claims:
        return True
    for claim_text in clean_claims:
        if (
            score_candidate_relevance(cand, RelevanceContext(question=claim_text)).band
            != "off_topic"
        ):
            return False
    return True


# ---------------------------------------------------------------------------
# Plan-level ClaimGraph <-> EvidenceCatalog auditing
# ---------------------------------------------------------------------------


def _contract_rubric_criteria_texts(contract: AssignmentContract) -> tuple[str, ...]:
    items: list[str] = []
    for row in contract.rubric_criteria:
        criterion = row.criterion.strip()
        desc = row.top_band_description.strip()
        if criterion and desc:
            items.append(f"{criterion}: {desc}")
        elif criterion:
            items.append(criterion)
        elif desc:
            items.append(desc)
    return tuple(items)


def _evidence_record_as_candidate(rec: EvidenceRecord) -> dict[str, Any]:
    title = rec.title.strip()
    subtitle = rec.subtitle.strip()
    if subtitle:
        title = f"{title}: {subtitle}" if title else subtitle
    notes = " ".join(
        part.strip()
        for part in (*rec.key_findings, *rec.quotes)
        if isinstance(part, str) and part.strip()
    )
    topic = " ".join(d.strip() for d in rec.descriptors if isinstance(d, str) and d.strip())
    return {
        "title": title,
        "abstract": notes,
        "primary_topic": topic,
        "journal": rec.journal or "",
    }


def audit_claim_graph_evidence(
    graph: ClaimGraph,
    evidence: EvidenceCatalog | None,
    contract: AssignmentContract | None = None,
    *,
    source_texts_by_id: Mapping[str, str] | None = None,
) -> list[GateFinding]:
    """Audit a ClaimGraph against its saved EvidenceCatalog and AssignmentContract.

    All findings are advisory ``claim_graph`` notes in plain student English with
    zero numeric relevance scores.
    """
    if evidence is None:
        return [
            GateFinding(
                code="plan-evidence-unverifiable-no-catalog",
                severity="advisory",
                gate_group="claim_graph",
                message=(
                    "Your verified source list is not saved yet, so cited sources and page "
                    "numbers in this argument plan could not be checked."
                ),
                remediation=(
                    "Save your verified sources first, then review this argument plan again."
                ),
            )
        ]

    findings: list[GateFinding] = []
    contract_ctx = (
        RelevanceContext(
            question=contract.question,
            rubric_criteria=_contract_rubric_criteria_texts(contract),
        )
        if contract is not None
        else None
    )
    contract_profile = _prepare_context_profile(contract_ctx) if contract_ctx is not None else None

    candidate_by_id: dict[str, dict[str, Any]] = {}
    safe_title_by_id: dict[str, str] = {}
    printed_pages_by_id: dict[str, frozenset[str]] = {}
    contract_off_by_id: dict[str, bool] = {}
    grounding_index = (
        SourceGroundingIndex(source_texts_by_id) if source_texts_by_id is not None else None
    )

    referenced_source_ids: set[str] = set()
    section_stats: dict[str, list[int]] = {}

    for node in graph.nodes:
        stats = section_stats.setdefault(node.section_id, [0, 0])
        # Score strictly against node.claim_text — never mix ref.quote_or_fact into the query.
        claim_ctx = RelevanceContext(question=node.claim_text)
        claim_profile = _prepare_context_profile(claim_ctx)

        for ref in node.evidence_refs:
            sid = ref.source_id
            referenced_source_ids.add(sid)
            rec = evidence.get(sid)
            if rec is None:
                findings.append(
                    GateFinding(
                        code="plan-evidence-unknown-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=sid,
                        message=(
                            f"Planned claim cites {sid}, which is not in your saved source list."
                        ),
                        remediation=(
                            f"Save {sid} to your verified sources or replace it with an existing "
                            "saved source."
                        ),
                    )
                )
                continue

            safe_title = safe_title_by_id.get(sid)
            if safe_title is None:
                safe_title = _clamp_text(_sanitize_remote_text(rec.title), 120)
                safe_title_by_id[sid] = safe_title

            if rec.retracted:
                findings.append(
                    GateFinding(
                        code="plan-evidence-retracted-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=sid,
                        message=(
                            f"Planned claim cites {sid} ({safe_title}), which is flagged as "
                            "retracted."
                        ),
                        remediation=(
                            f"Remove {sid} from this argument plan and replace it with an "
                            "unretracted source."
                        ),
                    )
                )
                continue

            page_spec = ref.page.strip() if isinstance(ref.page, str) else ""
            if page_spec and not is_non_page_locator(page_spec) and rec.printed_pages:
                printed_set = printed_pages_by_id.get(sid)
                if printed_set is None:
                    printed_set = frozenset(p.strip() for p in rec.printed_pages if p.strip())
                    printed_pages_by_id[sid] = printed_set
                missing = missing_printed_pages(page_spec, printed_set)
                if missing:
                    safe_page = _clamp_text(_sanitize_remote_text(page_spec), 60)
                    missing_str = ", ".join(_sanitize_remote_text(m) for m in missing[:5])
                    findings.append(
                        GateFinding(
                            code="plan-evidence-unprinted-page",
                            severity="advisory",
                            gate_group="claim_graph",
                            section_id=node.section_id,
                            excerpt=f"{sid}, p. {safe_page}",
                            message=(
                                f"Planned page {safe_page} for {sid} ({safe_title}) was not found "
                                f"among its verified printed pages (missing: {missing_str})."
                            ),
                            remediation=(
                                f"Open {sid} and check the exact printed page number before drafting."
                            ),
                        )
                    )

            cand = candidate_by_id.get(sid)
            if cand is None:
                cand = _evidence_record_as_candidate(rec)
                candidate_by_id[sid] = cand

            claim_verdict, _c_score, _c_cites = _evaluate_candidate(cand, claim_ctx, claim_profile)
            claim_off = claim_verdict.band == "off_topic"
            if contract_ctx is not None and contract_profile is not None:
                contract_off = contract_off_by_id.get(sid)
                if contract_off is None:
                    c_verdict, _s, _c = _evaluate_candidate(cand, contract_ctx, contract_profile)
                    contract_off = c_verdict.band == "off_topic"
                    contract_off_by_id[sid] = contract_off
                is_off_topic = contract_off and claim_off
            else:
                is_off_topic = claim_off

            stats[0] += 1
            if not is_off_topic:
                stats[1] += 1
            else:
                findings.append(
                    GateFinding(
                        code="plan-evidence-off-topic-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=_clamp_text(f"{sid}: {safe_title}", 180),
                        message=(
                            f"Source {sid} ({safe_title}) appears off-topic for both the "
                            "assignment question and this planned claim."
                        ),
                        remediation=(
                            f"Check whether {sid} directly supports this claim, or swap in a "
                            "more closely aligned source."
                        ),
                    )
                )

            if (
                grounding_index is not None
                and ref.quote_or_fact
                and ('"' in ref.quote_or_fact or "\u201c" in ref.quote_or_fact)
                and grounding_index.has_source(sid)
            ):
                quoted_spans = [
                    ref.quote_or_fact[start:end]
                    for start, end in find_quote_spans(
                        ref.quote_or_fact,
                        min_non_ws_chars=15,
                        max_spans=20,
                    )
                ]
                for span in quoted_spans:
                    norm_q = normalize_quote_text(span)
                    if norm_q and not grounding_index.contains_quote(sid, norm_q, normalized=True):
                        safe_span = _clamp_text(_sanitize_remote_text(span), 140)
                        findings.append(
                            GateFinding(
                                code="plan-evidence-ungrounded-quote",
                                severity="advisory",
                                gate_group="claim_graph",
                                section_id=node.section_id,
                                excerpt=f'{sid}: "{safe_span}"',
                                message=(
                                    f"A quoted wording planned for {sid} ({safe_title}) "
                                    "could not be matched in the opened source text."
                                ),
                                remediation=(
                                    f"Re-open {sid} to verify the exact wording verbatim "
                                    "or record it as a paraphrase without quotation marks."
                                ),
                            )
                        )

    for sec_id, (known_active, on_topic) in section_stats.items():
        if known_active > 0 and on_topic == 0:
            safe_sec_id = _clamp_text(_sanitize_remote_text(sec_id), 80)
            findings.append(
                GateFinding(
                    code="plan-evidence-section-weak-coverage",
                    severity="advisory",
                    gate_group="claim_graph",
                    section_id=sec_id,
                    message=(
                        f"Section '{safe_sec_id}' currently relies only on sources that appear "
                        "off-topic for both the assignment question and its planned claims."
                    ),
                    remediation=(
                        f"Link at least one closely aligned saved source to section '{safe_sec_id}' "
                        "before drafting."
                    ),
                )
            )

    unused_ids = [
        rec.source_id
        for rec in evidence.active_records()
        if rec.source_id not in referenced_source_ids
    ]
    if unused_ids:
        listed = ", ".join(unused_ids)
        findings.append(
            GateFinding(
                code="plan-evidence-unused-sources",
                severity="advisory",
                gate_group="claim_graph",
                excerpt=_clamp_text(listed, 180),
                message=f"Saved source(s) not yet referenced in this argument plan: {listed}.",
                remediation=(
                    "Link these sources to planned section claims if you expect to cite them, "
                    "or remove unused sources from your saved source list before drafting."
                ),
            )
        )

    return findings
