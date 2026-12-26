"""Pure, zero-I/O relevance data models, lexical normalization, tokenization, and context profiling."""

from __future__ import annotations

import functools
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_writer.domain.numeric_grounding import unwrap_line_hyphens
from essay_writer.domain.relevance_lexicon import (
    ACADEMIC_BOILERPLATE_TERMS,
    DOUBLE_L_EXCEPTIONS,
    ESSAY_TASK_VERBS,
    ISE_EXCEPTIONS,
    OUR_EXCEPTIONS,
    SHORT_ACADEMIC_TOKENS,
    STOPWORDS,
    UK_US_EXACT_MAP,
)
from essay_writer.domain.source_identity import (
    ACADEMIC_TERM_RE,
    BIDI_AND_CONTROL_TRANS,
    sanitize_remote_text,
    transliterate_unicode,
)
from essay_writer.domain.source_identity import (
    is_placeholder_abstract as _identity_is_placeholder_abstract,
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

BAND_RANK: Final[dict[RelevanceBand, int]] = {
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
COUNTER_EVIDENCE_THRESHOLD: Final[float] = 0.75

BOILERPLATE_WEIGHT: Final[float] = 0.35
MAX_CITED_BY_TIEBREAK: Final[int] = 500
TITLE_ONLY_ABSTRACT_THRESHOLD: Final[int] = 20
MAX_SUMMARY_ITEMS: Final[int] = 25
MAX_SUMMARY_ABSTRACT_CHARS: Final[int] = 250

# Strictly linear O(N) regexes (no nested quantifiers, disjoint character classes).
_POSSESSIVE_RE: Final[re.Pattern[str]] = re.compile(r"['\u2019]s\b", re.IGNORECASE)
_UNICODE_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W_]+(?:\.[0-9]+)?", re.UNICODE)
SENTENCE_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?])\s+")

ContextProfile = tuple[
    dict[str, float],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    set[tuple[str, str]],
    float,
]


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


def clamp_text(text: str, max_chars: int) -> str:
    """Truncate ``text`` to at most ``max_chars`` with an ellipsis when space allows."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3].rstrip() + "..."


def sanitize_evidence_text(text: object, *, max_chars: int = 400) -> str:
    """Sanitize and clamp untrusted evidence or claim text in linear O(N) time."""
    return clamp_text(sanitize_remote_text(text), max_chars)


def is_placeholder_abstract(text: object) -> bool:
    """True when an abstract is empty or only a publisher 'no abstract available' placeholder."""
    return _identity_is_placeholder_abstract(
        text, term_counter=lambda s: len(tokenize_academic_terms(s))
    )


def candidate_with_effective_abstract(candidate: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return ``candidate`` with ``abstract_snippet`` promoted when ``abstract`` is empty."""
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


def non_negative_int(value: object) -> int:
    """Coerce ``value`` to a non-negative integer, returning 0 for invalid or negative inputs."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def http_url(value: object) -> str:
    """Return a trimmed HTTP(S) URL string or empty string."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return text if text.startswith(("https://", "http://")) else ""


@functools.lru_cache(maxsize=4096)
def normalize_term_str(word: str) -> str:
    """Cached UK<->US and light-plural normalization for a single string token."""
    w = unicodedata.normalize("NFC", word).translate(BIDI_AND_CONTROL_TRANS).strip().casefold()
    if not w:
        return ""
    if w.endswith(("'s", "\u2019s")):
        w = w[:-2]
    w = w.strip(".,;:!?\"'()[]{}/\\-_")
    if not w:
        return ""

    if w in UK_US_EXACT_MAP:
        return UK_US_EXACT_MAP[w]

    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith(("sses", "ches", "shes", "xes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]

    if w in UK_US_EXACT_MAP:
        return UK_US_EXACT_MAP[w]

    if len(w) > 4 and w.endswith("our") and w not in OUR_EXCEPTIONS:
        w = w[:-3] + "or"
    elif len(w) > 6 and w.endswith("oured") and w[:-2] not in OUR_EXCEPTIONS:
        w = w[:-5] + "ored"
    elif len(w) > 7 and w.endswith("ouring") and w[:-3] not in OUR_EXCEPTIONS:
        w = w[:-6] + "oring"
    elif len(w) > 6 and w.endswith("oural"):
        w = w[:-5] + "oral"
    elif len(w) > 8 and w.endswith("ourable"):
        w = w[:-7] + "orable"

    if len(w) >= 8 and w.endswith("isation"):
        w = w[:-7] + "ization"
    elif len(w) >= 5 and w.endswith("ise") and w not in ISE_EXCEPTIONS:
        w = w[:-3] + "ize"
    elif len(w) >= 6 and w.endswith("ised") and (w[:-1] not in ISE_EXCEPTIONS):
        w = w[:-4] + "ized"
    elif len(w) >= 7 and w.endswith("ising") and (w[:-3] + "e" not in ISE_EXCEPTIONS):
        w = w[:-5] + "izing"
    elif len(w) >= 6 and w.endswith("iser") and (w[:-1] not in ISE_EXCEPTIONS):
        w = w[:-4] + "izer"

    if len(w) >= 5 and w.endswith("yse"):
        w = w[:-3] + "yze"
    elif len(w) >= 6 and w.endswith("ysed"):
        w = w[:-4] + "yzed"
    elif len(w) >= 7 and w.endswith("ysing"):
        w = w[:-5] + "yzing"

    if w not in DOUBLE_L_EXCEPTIONS:
        if len(w) >= 7 and w.endswith("lling") and w[-6] in "aeiou":
            w = w[:-5] + "ling"
        elif len(w) >= 6 and w.endswith("lled") and w[-5] in "aeiou":
            w = w[:-4] + "led"

    return UK_US_EXACT_MAP.get(w, w)


def normalize_term(word: str) -> str:
    """Normalize one academic term with UK<->US orthography and light plural stripping.

    Runs in strictly O(L) linear time with no aggressive ``-tion``/``-ic`` stemming
    so distinct terms such as ``policy`` and ``police`` are never conflated.
    """
    raw_word: object = word
    if not isinstance(raw_word, str):
        return ""
    return normalize_term_str(raw_word)


def tokenize_academic_terms(text: str) -> list[str]:
    """Extract normalized academic content terms from ``text`` in linear O(N) time."""
    if not isinstance(text, str) or not text:
        return []
    unwrapped = unwrap_line_hyphens(text, strip_soft_hyphen=True)
    cleaned = transliterate_unicode(_POSSESSIVE_RE.sub("", sanitize_remote_text(unwrapped)))
    tokens: list[str] = []
    for raw in ACADEMIC_TERM_RE.findall(cleaned):
        if not raw.isascii():
            tokens.extend(raw[i : i + 2] for i in range(len(raw) - 1))
            continue
        term = normalize_term(raw)
        if not term or term.isdigit() or term in STOPWORDS:
            continue
        if len(term) >= 3 or term in SHORT_ACADEMIC_TOKENS:
            tokens.append(term)
    return tokens


def adjacent_bigrams(tokens: Sequence[str]) -> set[tuple[str, str]]:
    """Return adjacent token pairs from ``tokens``."""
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
    if term in ACADEMIC_BOILERPLATE_TERMS and term not in disabled_boilerplate:
        return BOILERPLATE_WEIGHT
    return 1.0


def normalized_title_key(title: object) -> str:
    """Return a sanitized, UK/US-normalized title lookup key in strictly O(N) time."""
    if not isinstance(title, str) or not title.strip():
        return ""
    cleaned = _POSSESSIVE_RE.sub("", sanitize_remote_text(title))
    folded = transliterate_unicode(cleaned).replace("&", " and ")
    kept: list[str] = []
    for raw in _UNICODE_WORD_RE.findall(folded):
        term = normalize_term(raw) if raw.isascii() else raw
        if term:
            kept.append(term)
    if len(kept) >= 3 and kept[0] in {"the", "a", "an"}:
        kept = kept[1:]
    return " ".join(kept)


def candidate_primary_topic(candidate: Mapping[str, Any]) -> str:
    """Extract a sanitized primary topic label from a candidate mapping."""
    raw = candidate.get("primary_topic")
    if isinstance(raw, str):
        return sanitize_remote_text(raw)[:120].strip()
    if isinstance(raw, Mapping):
        display = raw.get("display_name")
        if isinstance(display, str):
            return sanitize_remote_text(display)[:120].strip()
    return ""


def candidate_venue(candidate: Mapping[str, Any]) -> str:
    """Extract a sanitized venue/journal label from a candidate mapping."""
    for key in ("journal", "venue", "source_venue"):
        val = candidate.get(key)
        if isinstance(val, str) and val.strip():
            return sanitize_remote_text(val)[:160].strip()
    return ""


def candidate_url_priority(candidate: Mapping[str, Any]) -> int:
    """Rank URL quality for dedup: pdf_url > .pdf URL > oa_url > other URL > none."""
    pdf_url = http_url(candidate.get("pdf_url"))
    if pdf_url:
        return 4
    url = http_url(candidate.get("url"))
    oa_url = http_url(candidate.get("oa_url"))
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


def prepare_context_profile(context: RelevanceContext) -> ContextProfile:
    """Precompute weighted query terms, bigrams, and denominator for ``context``."""
    disabled_boilerplate = _boilerplate_disabled_terms(context)
    raw_q_tokens = tokenize_academic_terms(context.question)
    q_tokens = [tok for tok in raw_q_tokens if tok not in ESSAY_TASK_VERBS] or raw_q_tokens
    q_set = frozenset(q_tokens)

    sub_token_lists: list[list[str]] = []
    sub_set_mut: set[str] = set()
    for sub in context.sub_questions:
        raw_s = tokenize_academic_terms(sub)
        s_tokens = [tok for tok in raw_s if tok not in ESSAY_TASK_VERBS] or raw_s
        if s_tokens:
            sub_token_lists.append(s_tokens)
            sub_set_mut.update(s_tokens)
    sub_set = frozenset(sub_set_mut)

    claim_token_lists: list[list[str]] = []
    claim_set_mut: set[str] = set()
    for claim in context.section_claims:
        raw_c = tokenize_academic_terms(claim)
        c_tokens = [tok for tok in raw_c if tok not in ESSAY_TASK_VERBS] or raw_c
        if c_tokens:
            claim_token_lists.append(c_tokens)
            claim_set_mut.update(c_tokens)
    claim_set = frozenset(claim_set_mut)

    rubric_set_mut: set[str] = set()
    for row in context.rubric_criteria:
        for tok in tokenize_academic_terms(row):
            if tok not in ESSAY_TASK_VERBS:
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
            query_weights[tok] = 0.55 * _term_weight(tok, disabled_boilerplate)
    for tok in rubric_set:
        if tok not in query_weights:
            query_weights[tok] = 0.35 * _term_weight(tok, disabled_boilerplate)

    query_bigrams = adjacent_bigrams(q_tokens)
    for s_tokens in sub_token_lists:
        query_bigrams.update(adjacent_bigrams(s_tokens))
    for c_tokens in claim_token_lists:
        query_bigrams.update(adjacent_bigrams(c_tokens))

    core_weight = sum(query_weights[tok] for tok in q_set)
    if core_weight <= 0.0:
        core_weight = sum(query_weights.values())
    denom = max(1.0, min(core_weight, 6.0) + 0.25 * max(0.0, core_weight - 6.0))
    return query_weights, q_set, sub_set, claim_set, disabled_boilerplate, query_bigrams, denom
