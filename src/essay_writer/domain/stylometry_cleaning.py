"""Prose cleaning, non-prose filtering, and student-seed classification for stylometry."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.domain.ir import SeedKind
from essay_writer.domain.manuscript_codec import strip_citation_markers

WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+(?:[-'\u2019][A-Za-z]+)*")
INLINE_QUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{1,600}"|“[^”\n]{1,600}”')
EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}\b"
)
BULLET_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[-*•–—]\s+|\d{1,2}[.)]\s+)")
SHORTHAND_ARROW_RE: Final[re.Pattern[str]] = re.compile(r"(?:->|=>|\s/\s)")

_PAREN_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\(([^()\n]{2,180})\)")
_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:1[6-9]\d{2}|20\d{2})[a-z]?\b")
_CITE_LEAD_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:see(?:\s+also)?|cf\.?|e\.g\.?,?|i\.e\.?,?|cited\s+in|adapted\s+from)\s+)",
    re.IGNORECASE,
)
_CITE_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[,;]\s*(?:pp?\.?\s*\d+(?:\s*[-–—]\s*\d+)?|paras?\.?\s*\d+|ch\.?\s*\d+|sec\.?\s*\d+|(?:1[6-9]\d{2}|20\d{2})[a-z]?))*$",
    re.IGNORECASE,
)
_CITE_AUTHOR_CONNECTORS: Final[frozenset[str]] = frozenset(
    {
        "et",
        "al",
        "al.",
        "and",
        "&",
        "van",
        "von",
        "de",
        "der",
        "den",
        "la",
        "le",
        "da",
        "del",
        "dos",
    }
)
_REF_SECTION_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}\.?\s+)?"
    r"(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*:?\s*$",
    re.IGNORECASE,
)
_INLINE_REF_SECTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=[.?!])\s+(?:References|Reference\s+List|List\s+of\s+References|Bibliography|Works\s+Cited)\s+"
    r"(?=(?:[a-z]{2,4}\s+){0,2}[A-Z][A-Za-z'\-\u00C0-\u024F]{1,28},\s+[A-Z]\.)"
)
_MD_TABLE_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$"
)
_MD_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s+")
_TERMINAL_ENDINGS: Final[tuple[str, ...]] = (
    '."',
    '?"',
    '!"',
    ".\u201d",
    "?\u201d",
    "!\u201d",
    ".'",
    "?'",
    "!'",
    ".\u2019",
    "?\u2019",
    "!\u2019",
    ".)",
)

ROUGH_GRAMMAR_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"\b(?:the\s+(?:policy|study|report|law|tax|rule|model|paper|system|result|author|government|market))\s+"
        r"(?:make|show|cause|have|do|go|need|want|say|give|take|hit|affect|create|lead|help|change)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:people|students|families|drivers|workers|researchers)\s+(?:is|was|has)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:it|he|she|this)\s+(?:are|were|have)\b", re.IGNORECASE),
    re.compile(r"\b(?:they|we|these|those)\s+(?:is|was|has)\b", re.IGNORECASE),
    re.compile(
        r"\bmany\s+(?:rural\s+)?(?:family|person|student|driver|policy|money|cost)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bmuch\s+(?:people|families|students|drivers|papers|studies)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:dont|cant|wont|doesnt|didnt|isnt|arent|wasnt|werent|havent|hasnt)\b", re.IGNORECASE
    ),
    re.compile(r"\b(the|a|an|is|are|to|of|and|in)\s+\1\b", re.IGNORECASE),
)

COMMON_VERBS: Final[frozenset[str]] = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "am",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "can",
        "cannot",
        "could",
        "will",
        "would",
        "shall",
        "should",
        "may",
        "might",
        "must",
        "make",
        "makes",
        "made",
        "show",
        "shows",
        "showed",
        "shown",
        "argue",
        "argues",
        "argued",
        "find",
        "finds",
        "found",
        "suggest",
        "suggests",
        "suggested",
        "cause",
        "causes",
        "caused",
        "pay",
        "pays",
        "paid",
        "afford",
        "affords",
        "need",
        "needs",
        "needed",
        "use",
        "uses",
        "used",
        "increase",
        "increases",
        "increased",
        "reduce",
        "reduces",
        "reduced",
        "fail",
        "fails",
        "failed",
        "delay",
        "delays",
        "delayed",
        "fell",
        "fall",
        "falls",
        "rise",
        "rises",
        "rose",
        "help",
        "helps",
        "helped",
        "create",
        "creates",
        "created",
        "affect",
        "affects",
        "affected",
        "lead",
        "leads",
        "led",
        "remain",
        "remains",
        "remained",
        "depend",
        "depends",
        "depended",
        "face",
        "faces",
        "faced",
        "grow",
        "grows",
        "grew",
        "lack",
        "lacks",
        "lacked",
        "hit",
        "hits",
        "improve",
        "improves",
        "improved",
        "explain",
        "explains",
        "explained",
        "compare",
        "compares",
        "compared",
        "raise",
        "raises",
        "raised",
        "cut",
        "cuts",
        "push",
        "pushes",
        "pushed",
        "keep",
        "keeps",
        "kept",
        "take",
        "takes",
        "took",
        "give",
        "gives",
        "gave",
        "see",
        "sees",
        "saw",
        "go",
        "goes",
        "went",
        "come",
        "comes",
        "came",
        "say",
        "says",
        "said",
        "think",
        "thinks",
        "thought",
        "save",
        "saves",
        "provide",
        "provides",
        "rely",
        "relies",
        "control",
        "penalise",
        "penalises",
        "penalize",
        "penalizes",
        "spend",
        "spends",
        "spent",
        "drive",
        "drives",
        "drove",
        "live",
        "lives",
        "know",
        "knows",
        "knew",
        "feel",
        "feels",
        "felt",
        "want",
        "wants",
        "try",
        "tries",
        "allow",
        "allows",
        "enable",
        "enables",
        "prevent",
        "prevents",
        "protect",
        "protects",
        "require",
        "requires",
        "involve",
        "involves",
        "include",
        "includes",
        "contain",
        "contains",
        "exist",
        "exists",
        "occur",
        "occurs",
        "happen",
        "happens",
        "begin",
        "begins",
        "began",
        "continue",
        "continues",
        "reach",
        "reaches",
        "lose",
        "loses",
        "lost",
        "buy",
        "buys",
        "bought",
        "sell",
        "sells",
        "sold",
        "bring",
        "brings",
        "brought",
        "leave",
        "leaves",
        "left",
        "ask",
        "asks",
        "tell",
        "tells",
        "told",
        "write",
        "writes",
        "wrote",
        "read",
        "reads",
        "learn",
        "learns",
        "teach",
        "teaches",
        "taught",
        "observe",
        "observes",
        "highlight",
        "highlights",
        "demonstrate",
        "demonstrates",
        "indicate",
        "indicates",
        "reveal",
        "reveals",
        "confirm",
        "confirms",
        "prove",
        "proves",
        "prefer",
        "prefers",
        "choose",
        "chooses",
        "chose",
        "decide",
        "decides",
        "build",
        "builds",
        "built",
        "develop",
        "develops",
        "implement",
        "implements",
        "adopt",
        "adopts",
        "apply",
        "applies",
        "enforce",
        "enforces",
        "regulate",
        "regulates",
        "restrict",
        "restricts",
        "invest",
        "invests",
        "lower",
        "lowers",
        "boost",
        "boosts",
        "harm",
        "harms",
        "hurt",
        "hurts",
        "encourage",
        "encourages",
        "discourage",
        "discourages",
        "carry",
        "carries",
        "wait",
        "waits",
        "arrive",
        "arrives",
        "travel",
        "travels",
        "commute",
        "commutes",
        "accept",
        "accepts",
        "struggle",
        "struggles",
        "suffer",
        "suffers",
        "matter",
        "matters",
        "weigh",
        "weighs",
        "combine",
        "combines",
        "connect",
        "connects",
        "produce",
        "produces",
        "deliver",
        "delivers",
        "serve",
        "serves",
        "treat",
        "treats",
        "monitor",
        "monitors",
        "manage",
        "manages",
        "follow",
        "follows",
        "become",
        "becomes",
        "became",
        "seem",
        "seems",
        "appear",
        "appears",
        "stay",
        "stays",
        "stand",
        "stands",
        "stood",
        "win",
        "wins",
        "won",
        "beat",
        "beats",
        "miss",
        "misses",
        "meet",
        "meets",
        "met",
        "join",
        "joins",
        "open",
        "opens",
        "close",
        "closes",
        "address",
        "addresses",
        "solve",
        "solves",
        "tackle",
        "tackles",
        "avoid",
        "avoids",
        "warn",
        "warns",
        "expect",
        "expects",
        "hope",
        "hopes",
        "believe",
        "believes",
        "assume",
        "assumes",
        "agree",
        "agrees",
        "disagree",
        "disagrees",
        "differ",
        "differs",
        "vary",
        "varies",
        "reflect",
        "reflects",
        "represent",
        "represents",
        "describe",
        "describes",
        "define",
        "defines",
        "identify",
        "identifies",
        "examine",
        "examines",
        "evaluate",
        "evaluates",
        "assess",
        "assesses",
        "discuss",
        "discusses",
        "explore",
        "explores",
        "consider",
        "considers",
        "promote",
        "promotes",
        "strengthen",
        "strengthens",
        "weaken",
        "weakens",
        "expand",
        "expands",
        "shrink",
        "shrinks",
        "shrank",
        "exceed",
        "exceeds",
        "outperform",
        "outperforms",
        "undermine",
        "undermines",
        "threaten",
        "threatens",
        "restore",
        "restores",
        "preserve",
        "preserves",
        "sustain",
        "sustains",
        "maintain",
        "maintains",
        "replace",
        "replaces",
        "remove",
        "removes",
        "add",
        "adds",
        "collect",
        "collects",
        "gather",
        "gathers",
        "publish",
        "publishes",
    }
)

_VERB_SUFFIXES: Final[tuple[str, ...]] = (
    "ise",
    "ises",
    "ize",
    "izes",
    "ify",
    "ifies",
)

NOMINALIZATION_SUFFIXES: Final[tuple[str, ...]] = (
    "izations",
    "isations",
    "ization",
    "isation",
    "ations",
    "ation",
    "itions",
    "ition",
    "ments",
    "ment",
    "tions",
    "tion",
    "sions",
    "sion",
    "ities",
    "ity",
    "ances",
    "ance",
    "ences",
    "ence",
    "nesses",
    "ness",
)

NOMINALIZATION_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "station",
        "stations",
        "nation",
        "nations",
        "section",
        "sections",
        "question",
        "questions",
        "moment",
        "moments",
        "evidence",
        "science",
        "sciences",
        "mention",
        "mentions",
        "action",
        "actions",
        "business",
        "comment",
        "comments",
        "student",
        "students",
        "parent",
        "parents",
        "payment",
        "payments",
        "document",
        "documents",
        "element",
        "elements",
        "patient",
        "patients",
        "difference",
        "differences",
        "sentence",
        "sentences",
        "reference",
        "references",
        "experience",
        "experiences",
        "community",
        "communities",
        "university",
        "universities",
        "majority",
        "minority",
        "quality",
        "capacity",
        "security",
        "authority",
        "government",
        "governments",
        "department",
        "departments",
        "environment",
        "agreement",
        "treatment",
        "management",
        "development",
        "population",
        "populations",
        "condition",
        "conditions",
        "position",
        "positions",
        "situation",
        "situations",
        "information",
        "education",
        "attention",
        "decision",
        "decisions",
        "distance",
        "distances",
        "instance",
        "instances",
        "presence",
        "absence",
        "audience",
        "audiences",
        "balance",
        "balances",
        "insurance",
        "facility",
        "facilities",
        "activity",
        "activities",
        "priority",
        "priorities",
        "severity",
        "equipment",
        "emission",
        "emissions",
        "inflation",
        "unemployment",
        "employment",
        "investment",
        "investments",
        "regulation",
        "regulations",
        "institution",
        "institutions",
        "governance",
        "competition",
        "production",
        "consumption",
        "recession",
        "recessions",
        "taxation",
        "legislation",
        "election",
        "elections",
        "pollution",
        "congestion",
        "nutrition",
        "tuition",
        "edition",
        "editions",
        "migration",
        "retirement",
        "equality",
        "inequality",
        "society",
        "societies",
        "property",
        "properties",
        "opportunity",
        "opportunities",
        "electricity",
        "responsibility",
        "responsibilities",
        "organisation",
        "organisations",
        "organization",
        "organizations",
        "association",
        "associations",
        "corporation",
        "corporations",
        "foundation",
        "foundations",
        "commission",
        "commissions",
        "instrument",
        "instruments",
        "experiment",
        "experiments",
        "argument",
        "arguments",
        "statement",
        "statements",
        "assessment",
        "assessments",
        "improvement",
        "improvements",
        "requirement",
        "requirements",
        "settlement",
        "settlements",
        "movement",
        "movements",
        "solution",
        "solutions",
        "protection",
        "direction",
        "directions",
        "connection",
        "connections",
        "collection",
        "collections",
        "selection",
        "intention",
        "intentions",
        "emotion",
        "emotions",
        "location",
        "locations",
        "operation",
        "operations",
        "relation",
        "relations",
        "tradition",
        "traditions",
        "religion",
        "religions",
        "opinion",
        "opinions",
        "session",
        "sessions",
        "mission",
        "missions",
        "version",
        "versions",
        "division",
        "divisions",
        "vision",
        "provision",
        "provisions",
        "television",
        "discussion",
        "discussions",
        "expression",
        "expressions",
        "impression",
        "depression",
        "profession",
        "professions",
        "permission",
        "admission",
        "expansion",
        "extension",
        "dimension",
        "dimensions",
        "tension",
        "tensions",
        "confidence",
        "influence",
        "consequence",
        "consequences",
        "preference",
        "preferences",
        "performance",
        "importance",
        "assistance",
        "resistance",
        "substance",
        "circumstance",
        "circumstances",
        "finance",
        "allowance",
        "attendance",
        "appearance",
        "relevance",
        "violence",
        "silence",
        "patience",
        "independence",
        "intelligence",
        "excellence",
        "illness",
        "illnesses",
        "weakness",
        "weaknesses",
        "fitness",
        "awareness",
        "fairness",
        "happiness",
        "darkness",
        "witness",
        "witnesses",
    }
)


def strip_quotes(text: str) -> str:
    if '"' not in text and "\u201c" not in text:
        return text
    return INLINE_QUOTE_RE.sub(" ", text)


def _is_citation_segment(segment: str) -> bool:
    cleaned = _CITE_LEAD_RE.sub("", segment.strip()).strip()
    if not cleaned:
        return False
    year_match = _YEAR_RE.search(cleaned)
    if year_match is None:
        return False
    before = cleaned[: year_match.start()].strip().rstrip(",")
    after = cleaned[year_match.end() :].strip()
    if after and _CITE_TAIL_RE.match(after) is None:
        return False
    if not before:
        return True
    raw_tokens = [tok.strip(".,;:") for tok in re.split(r"[\s,]+", before) if tok.strip(".,;:")]
    if not raw_tokens or len(raw_tokens) > 12:
        return False
    has_cap = False
    for tok in raw_tokens:
        lower = tok.lower()
        if lower in _CITE_AUTHOR_CONNECTORS:
            continue
        if any(ch.isupper() for ch in tok[:2]):
            has_cap = True
            continue
        return False
    return has_cap


def strip_parenthetical_citations(text: str) -> str:
    """Strip inline Harvard/APA parenthetical citations such as ``(Smith et al., 2021)``."""
    if "(" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner or _YEAR_RE.search(inner) is None:
            return match.group(0)
        segments = [seg.strip() for seg in inner.split(";") if seg.strip()]
        if segments and all(_is_citation_segment(seg) for seg in segments):
            return " "
        return match.group(0)

    cleaned = _PAREN_SPAN_RE.sub(_replace, text)
    return " ".join(cleaned.split())


def clean_prose_for_metrics(text: str) -> str:
    return strip_parenthetical_citations(strip_citation_markers(strip_quotes(text)))


def _is_table_line(line: str) -> bool:
    if _MD_TABLE_SEP_RE.match(line):
        return True
    if line.count("|") >= 2:
        return True
    if line.startswith("|") and "|" in line[1:]:
        return True
    return line.count("\t") >= 2


def _has_terminal_punctuation(text: str) -> bool:
    if not text:
        return False
    return text[-1] in ".?!" or text.endswith(_TERMINAL_ENDINGS)


def extract_prose_blocks_for_calibration(sample: str) -> list[str]:
    """Return body prose lines from a sample, excluding trailing references, tables, headings, and bullet fragments."""
    raw_lines = sample.splitlines()
    trimmed_lines: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if stripped and _REF_SECTION_HEADING_RE.match(stripped) and trimmed_lines:
            break
        if stripped:
            inline_ref = _INLINE_REF_SECTION_RE.search(stripped)
            if inline_ref is not None and inline_ref.start() > 0:
                trimmed_lines.append(stripped[: inline_ref.start()].strip())
                break
            trimmed_lines.append(stripped)

    non_table = [ln for ln in trimmed_lines if not _is_table_line(ln)]
    if not non_table:
        return []

    prose_candidates: list[str] = []
    for ln in non_table:
        if _MD_HEADING_RE.match(ln):
            continue
        if BULLET_PREFIX_RE.match(ln) and not _has_terminal_punctuation(ln):
            continue
        if not _has_terminal_punctuation(ln) and len(WORD_RE.findall(ln)) <= 14:
            continue
        prose_candidates.append(ln)

    return prose_candidates if prose_candidates else non_table


def tokenize_words(text: str) -> list[str]:
    return WORD_RE.findall(text)


def is_nominalization(word: str) -> bool:
    if len(word) < 7:
        return False
    lower = word if word.islower() else word.lower()
    if lower in NOMINALIZATION_ALLOWLIST:
        return False
    return lower.endswith(NOMINALIZATION_SUFFIXES)


def has_finite_verb(words: Sequence[str]) -> bool:
    for word in words:
        lower = word.lower()
        if lower in COMMON_VERBS:
            return True
        if len(lower) >= 5 and lower.endswith(("ed", "ing")) and not lower.endswith("thing"):
            return True
        if len(lower) >= 6 and lower.endswith(_VERB_SUFFIXES):
            return True
    return False


def classify_student_seed(text: str) -> SeedKind:
    """Classify a student's Writing Sheet input as bullet, rough_sentence, or complete_sentence."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("student seed text must be a non-empty string")
    raw = text.strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]

    if BULLET_PREFIX_RE.match(raw) or (
        len(lines) >= 2 and sum(1 for ln in lines if BULLET_PREFIX_RE.match(ln)) >= 2
    ):
        return "bullet"

    prose = strip_citation_markers(raw)
    if SHORTHAND_ARROW_RE.search(prose):
        return "bullet"

    words = tokenize_words(prose)
    if not words:
        return "bullet"

    ends_terminal = _has_terminal_punctuation(prose)
    has_verb = has_finite_verb(words)

    if not has_verb:
        return "bullet"
    if len(words) < 5 and not ends_terminal:
        return "bullet"

    first_alpha = next((ch for ch in prose if ch.isalpha()), "")
    starts_lowercase = bool(first_alpha and first_alpha.islower())
    has_rough_grammar = any(pat.search(prose) for pat in ROUGH_GRAMMAR_PATTERNS)
    missing_terminal = not ends_terminal
    run_on = len(words) > 28 and "," not in prose and ";" not in prose and ":" not in prose

    if starts_lowercase or has_rough_grammar or missing_terminal or run_on:
        return "rough_sentence"

    return "complete_sentence"


def scrub_excerpt(text: str, *, max_chars: int = 240) -> str:
    normalized = " ".join(text.split())
    cleaned = EMAIL_RE.sub("[redacted-email]", normalized) if "@" in normalized else normalized
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."
