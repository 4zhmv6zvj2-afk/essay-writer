"""Pure, zero-I/O study-design and sample-size classifier for academic sources.

Inspects a bounded slice of title and excerpt text (linear-time regexes only,
ReDoS-safe) to surface a plain-English study-quality note alongside opened
sources, verified evidence catalogs, and OpenAlex citation-snowball candidates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final, Literal

StudyType = Literal[
    "systematic_review",
    "rct",
    "longitudinal_or_cohort",
    "survey_or_empirical",
    "qualitative_or_case",
    "commentary_or_review",
    "unspecified",
]
EvidenceTier = Literal["high", "moderate", "exploratory", "commentary"]

MAX_TITLE_CHARS: Final[int] = 500
MAX_INSPECT_CHARS: Final[int] = 15_000
MAX_SAMPLE_SIZE: Final[int] = 100_000_000

_STUDY_META: Final[dict[StudyType, tuple[str, EvidenceTier, str]]] = {
    "systematic_review": (
        "Systematic review / meta-analysis",
        "high",
        "high-strength synthesis across multiple studies",
    ),
    "rct": (
        "Randomised controlled trial",
        "high",
        "strong causal empirical evidence",
    ),
    "longitudinal_or_cohort": (
        "Cohort / longitudinal / quasi-experimental study",
        "moderate",
        "moderate-to-strong empirical evidence over time",
    ),
    "survey_or_empirical": (
        "Empirical survey / observational study",
        "moderate",
        "empirical evidence — note observational limits",
    ),
    "qualitative_or_case": (
        "Qualitative / case study",
        "exploratory",
        "exploratory depth — useful for context, pair with broader data",
    ),
    "commentary_or_review": (
        "Position paper / conceptual / narrative review",
        "commentary",
        "useful framing, pair with empirical studies",
    ),
    "unspecified": (
        "Study design not stated in excerpt",
        "exploratory",
        "check the full paper's methods section before leaning on it heavily",
    ),
}

_SYSTEMATIC_REVIEW_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:systematic\s+review|meta-?analysis|meta-?analytic|prisma|cochrane\s+(?:review|database|systematic)|"
    r"umbrella\s+review|scoping\s+meta-?analysis)\b"
)

_RCT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:randomi[sz]ed\s+(?:controlled|clinical|field)\s+trials?|"
    r"cluster-?\s*randomi[sz]ed\s+(?:controlled\s+)?trials?|"
    r"double-?\s*blind(?:ed)?\s+randomi[sz]ed|"
    r"random\s+assignment\s+to\s+(?:a\s+|the\s+)?(?:treatment|control|intervention)|"
    r"randomly\s+assigned\s+to\s+(?:a\s+|the\s+)?(?:treatment|control|intervention)|"
    r"rcts?)\b"
)

_LONGITUDINAL_OR_COHORT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:longitudinal\s+(?:study|data|survey|panel|analysis|cohort|design|follow-?up)|"
    r"(?:prospective|retrospective|birth)\s+cohort|"
    r"cohort\s+(?:study|analysis|data|design)|"
    r"difference-?in-?differences|staggered\s+(?:rollout|adoption|implementation)|"
    r"quasi-?experimental|natural\s+experiment|regression\s+discontinuity|"
    r"instrumental\s+variable|panel\s+(?:data|regression|study)|"
    r"fixed-?effects\s+(?:panel|regression|model)|propensity\s+score\s+matching)\b"
)

_SURVEY_OR_EMPIRICAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:cross-?sectional\s+(?:study|survey|analysis|data)|"
    r"questionnaire\s+(?:survey|study|data)|(?:online|household|national|student|public)\s+survey|"
    r"survey\s+of\s+\d|"
    r"(?:logistic|linear|multivariate|ols|probit|tobit)\s+regression|"
    r"regression\s+(?:analysis|model|models)|"
    r"observational\s+(?:study|data|analysis)|"
    r"empirical\s+(?:study|analysis|investigation|evidence\s+from)|"
    r"structural\s+equation\s+model(?:ling|ing)?|econometric\s+analysis|"
    r"statistical\s+analysis\s+of)\b"
)

_QUALITATIVE_OR_CASE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:case\s+stud(?:y|ies)|semi-?structured\s+interviews?|in-?depth\s+interviews?|"
    r"qualitative\s+(?:study|analysis|research|interviews?|inquiry|data)|"
    r"thematic\s+analysis|grounded\s+theory|ethnograph(?:y|ic)|focus\s+groups?|"
    r"participant\s+observation|discourse\s+analysis|narrative\s+inquiry|"
    r"phenomenological\s+study)\b"
)

_COMMENTARY_OR_REVIEW_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:position\s+paper|commentary|narrative\s+review|literature\s+review|"
    r"survey\s+of\s+(?:the\s+)?literature|conceptual\s+(?:paper|framework|review|analysis)|"
    r"theoretical\s+(?:paper|framework|review)|policy\s+(?:brief|paper|commentary)|"
    r"opinion\s+piece|viewpoint|research\s+agenda|roadmap|"
    r"critical\s+review\s+of\s+the\s+literature|book\s+review|"
    r"editorial(?!\s+(?:board|office|team|staff|committee|policy|note)))\b"
)

_TITLE_COMMENTARY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:position\s+paper|commentary|narrative\s+review|survey\s+of\s+(?:the\s+)?literature|"
    r"conceptual\s+(?:paper|framework|review)|theoretical\s+(?:paper|framework|review)|"
    r"policy\s+(?:brief|paper|commentary)|opinion\s+piece|viewpoint|research\s+agenda|"
    r"roadmap|book\s+review|editorial(?!\s+(?:board|office|team|staff|committee|policy|note)))\b"
)

_DESIGN_PATTERNS: Final[tuple[tuple[StudyType, re.Pattern[str]], ...]] = (
    ("systematic_review", _SYSTEMATIC_REVIEW_RE),
    ("rct", _RCT_RE),
    ("longitudinal_or_cohort", _LONGITUDINAL_OR_COHORT_RE),
    ("survey_or_empirical", _SURVEY_OR_EMPIRICAL_RE),
    ("qualitative_or_case", _QUALITATIVE_OR_CASE_RE),
    ("commentary_or_review", _COMMENTARY_OR_REVIEW_RE),
)

_TITLE_DESIGN_PATTERNS: Final[tuple[tuple[StudyType, re.Pattern[str]], ...]] = (
    ("systematic_review", _SYSTEMATIC_REVIEW_RE),
    ("commentary_or_review", _TITLE_COMMENTARY_RE),
    ("rct", _RCT_RE),
    ("longitudinal_or_cohort", _LONGITUDINAL_OR_COHORT_RE),
    ("survey_or_empirical", _SURVEY_OR_EMPIRICAL_RE),
    ("qualitative_or_case", _QUALITATIVE_OR_CASE_RE),
)

_SAMPLE_N_RE: Final[re.Pattern[str]] = re.compile(
    r"\bn\s*=\s*(\d{1,3}(?:,\d{3}){0,3}|\d{1,9})"
    r"(?:\s+(participants?|respondents?|students?|patients?|subjects?|individuals?|"
    r"households?|commuters?|workers?|employees?|drivers?|teachers?|children|adults?|"
    r"firms?|companies|schools?|hospitals?|cities|countries|studies|trials|articles|"
    r"papers|records|cases|interviews?|observations?))?\b"
)

_SAMPLE_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:sample\s+size(?:\s+of|\s+was|\s*[:=])|"
    r"total\s+sample(?:\s+of|\s+was|\s*[:=])|"
    r"final\s+sample(?:\s+of|\s+was|\s*[:=])|"
    r"sample\s+of)\s+"
    r"(\d{1,3}(?:,\d{3}){0,3}|\d{1,8})\b"
)

_SAMPLE_UNIT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\d./\-–—])\b(\d{1,3}(?:,\d{3}){0,3}|\d{1,8})\s+(?=[a-z])"
    r"((?:[a-z][a-z-]{1,20}\s+){0,2})"
    r"(participants?|respondents?|students?|patients?|subjects?|individuals?|"
    r"households?|commuters?|workers?|employees?|drivers?|teachers?|learners?|"
    r"children|adults?|adolescents?|firms?|companies|organisations?|organizations?|"
    r"schools?|hospitals?|clinics?|communities|cities|countries|studies|trials|"
    r"articles|papers|cases|interviews?|focus\s+groups?|observations?)\b"
)

_NON_SAMPLE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:p|pp|page|pages|fig|figure|table|tab|section|sec|chapter|ch|"
    r"vol|volume|issue|no|doi|isbn|issn|eq|equation|appendix)\.?\s*$"
)

_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:in|since|during|before|after|by|until|circa|from|to|year|years|copyright)|©)\s*$"
)

_SAMPLE_VERB_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:of|with|included|including|recruited|sampled|surveyed|enrolled|"
    r"analysed|analyzed|comprising|across|among|total|involving|covering|evaluating)\s+$"
)

_AFFILIATION_OF_RE: Final[re.Pattern[str]] = re.compile(r"^\s+of\b")

_NON_MODIFIER_WORDS: Final[frozenset[str]] = frozenset(
    {
        "a",
        "after",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "between",
        "but",
        "by",
        "cent",
        "days",
        "during",
        "fewer",
        "for",
        "from",
        "had",
        "has",
        "have",
        "hours",
        "in",
        "is",
        "km",
        "less",
        "miles",
        "minutes",
        "months",
        "more",
        "of",
        "on",
        "or",
        "over",
        "per",
        "percent",
        "since",
        "than",
        "that",
        "the",
        "to",
        "under",
        "until",
        "was",
        "weeks",
        "were",
        "which",
        "who",
        "with",
        "years",
    }
)

_AGGREGATE_UNITS: Final[frozenset[str]] = frozenset(
    {
        "article",
        "articles",
        "case",
        "cases",
        "cities",
        "city",
        "clinic",
        "clinics",
        "communities",
        "community",
        "companies",
        "company",
        "countries",
        "country",
        "firm",
        "firms",
        "focus group",
        "focus groups",
        "hospital",
        "hospitals",
        "interview",
        "interviews",
        "organisation",
        "organisations",
        "organization",
        "organizations",
        "paper",
        "papers",
        "school",
        "schools",
        "studies",
        "study",
        "trial",
        "trials",
    }
)


@dataclass(frozen=True)
class StudyQualityAssessment:
    """Structured plain-English study-design and sample-size assessment."""

    study_type: StudyType
    study_type_label: str
    evidence_tier: EvidenceTier
    sample_size: int | None
    sample_size_label: str | None
    year: int | None
    cited_by_count: int | None
    plain_english: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "study_type": self.study_type,
            "study_type_label": self.study_type_label,
            "evidence_tier": self.evidence_tier,
            "sample_size": self.sample_size,
            "sample_size_label": self.sample_size_label,
            "year": self.year,
            "cited_by_count": self.cited_by_count,
            "plain_english": self.plain_english,
        }


def _parse_year(value: str | int | None) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 1000 <= value <= 2100 else None
    if isinstance(value, str):
        cleaned = value.strip()
        if len(cleaned) == 4 and cleaned.isdigit():
            parsed = int(cleaned)
            return parsed if 1000 <= parsed <= 2100 else None
    return None


def _parse_cited_by(value: int | None) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def _parse_int_token(raw: str) -> int | None:
    digits = raw.replace(",", "")
    if not digits.isdigit():
        return None
    val = int(digits)
    if val < 1 or val > MAX_SAMPLE_SIZE:
        return None
    return val


def _classify_study_type(title_slice: str, body_slice: str) -> StudyType:
    if title_slice:
        for study_type, pattern in _TITLE_DESIGN_PATTERNS:
            if pattern.search(title_slice):
                return study_type
    if body_slice:
        for study_type, pattern in _DESIGN_PATTERNS:
            if pattern.search(body_slice):
                return study_type
    return "unspecified"


def _is_plural_sample_unit(unit: str) -> bool:
    return unit == "children" or unit.endswith("s")


def _extract_sample_size(combined: str) -> tuple[int | None, str | None]:
    if not combined:
        return None, None

    for match in _SAMPLE_N_RE.finditer(combined):
        val = _parse_int_token(match.group(1))
        if val is None:
            continue
        unit = (match.group(2) or "").strip().lower()
        if unit:
            if val < 2 or not _is_plural_sample_unit(unit):
                continue
            return val, f"n = {val:,} {unit}"
        if val < 5:
            continue
        return val, f"n = {val:,}"

    for match in _SAMPLE_PHRASE_RE.finditer(combined):
        val = _parse_int_token(match.group(1))
        if val is None or val < 5:
            continue
        return val, f"n = {val:,}"

    for match in _SAMPLE_UNIT_RE.finditer(combined):
        raw_num = match.group(1)
        val = _parse_int_token(raw_num)
        if val is None:
            continue
        modifiers = match.group(2).strip().split()
        if any(word.casefold() in _NON_MODIFIER_WORDS for word in modifiers):
            continue
        unit = re.sub(r"\s+", " ", match.group(3).strip().lower())
        if not _is_plural_sample_unit(unit):
            continue
        if unit == "schools" and _AFFILIATION_OF_RE.match(combined[match.end() :]):
            continue
        min_val = 3 if unit in _AGGREGATE_UNITS else 5
        if val < min_val:
            continue
        prefix = combined[max(0, match.start() - 28) : match.start()]
        if _NON_SAMPLE_PREFIX_RE.search(prefix):
            continue
        if 1900 <= val <= 2099 and "," not in raw_num:
            if _YEAR_PREFIX_RE.search(prefix) or not _SAMPLE_VERB_PREFIX_RE.search(prefix):
                continue
        return val, f"{val:,} {unit}"

    return None, None


def assess_study_quality(
    *,
    title: str,
    text: str = "",
    year: str | int | None = None,
    cited_by_count: int | None = None,
) -> dict[str, Any]:
    """Classify plain-English study design and stated sample size from title and text.

    Inspects at most ``MAX_TITLE_CHARS`` of ``title`` and ``MAX_INSPECT_CHARS``
    of ``text`` using linear-time regexes so large PDFs classify in <2 ms.
    """
    title_slice = title[:MAX_TITLE_CHARS].lower() if isinstance(title, str) else ""
    body_slice = text[:MAX_INSPECT_CHARS].lower() if isinstance(text, str) else ""
    combined = (
        f"{title_slice}\n{body_slice}"
        if title_slice and body_slice
        else (title_slice or body_slice)
    )

    study_type = _classify_study_type(title_slice, body_slice)
    label, tier, guidance = _STUDY_META[study_type]
    sample_size, sample_size_label = _extract_sample_size(combined)
    parsed_year = _parse_year(year)
    parsed_cited = _parse_cited_by(cited_by_count)

    if sample_size_label:
        plain_english = f"{label} ({sample_size_label}) — {guidance}"
    else:
        plain_english = f"{label} — {guidance}"

    return StudyQualityAssessment(
        study_type=study_type,
        study_type_label=label,
        evidence_tier=tier,
        sample_size=sample_size,
        sample_size_label=sample_size_label,
        year=parsed_year,
        cited_by_count=parsed_cited,
        plain_english=plain_english,
    ).to_dict()
