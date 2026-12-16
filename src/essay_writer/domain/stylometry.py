"""Pure, zero-I/O quantitative stylometry and student-voice audit engine for essay-writer vNext.

Uses sliding-window (~150-250w) cadence and cluster audits, Reinhart et al.
(PNAS 2025) nominalization checks, and student-voice preservation guards —
zero external API calls and zero planted errors.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Sequence
from typing import Final

from essay_writer.domain.ir import (
    GateFinding,
    ManuscriptIR,
    SectionIR,
    SeedKind,
    SentenceUnit,
    StylometricProfile,
    VoiceMode,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    split_sentences,
    strip_citation_markers,
)

_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+(?:[-'\u2019][A-Za-z]+)*")
_INLINE_QUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{1,600}"|“[^”\n]{1,600}”')
_BRACKET_CITE_COUNT_RE: Final[re.Pattern[str]] = re.compile(r"\[@S[1-9]\d*(?:[^\]\n]{0,160})\]")
_NARRATIVE_CITE_COUNT_RE: Final[re.Pattern[str]] = re.compile(r"@S[1-9]\d*")
_PAREN_YEAR_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\([A-Z][A-Za-z'\-]{1,30}(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}[a-z]?\)"
)
_INTEGRAL_YEAR_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Z][A-Za-z'\-]{1,30}(?:\s+et\s+al\.)?\s+\((?:19|20)\d{2}[a-z]?\)"
)
_EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}\b"
)
_BULLET_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[-*•–—]\s+|\d{1,2}[.)]\s+)")
_SHORTHAND_ARROW_RE: Final[re.Pattern[str]] = re.compile(r"(?:->|=>|\s/\s)")
_PASSIVE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:is|are|was|were|be|been|being)\s+(?:[a-z]{2,18}ly\s+)?"
    r"(?:[a-z]{3,20}ed|shown|found|seen|given|taken|made|built|known|drawn|held|led|"
    r"written|driven|chosen|broken|done|kept|left|meant|paid|sent|spent|told|understood)\b",
    re.IGNORECASE,
)

# Concrete ESL / rough-draft markers (simple, linear, non-backtracking).
_ROUGH_GRAMMAR_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"\b(?:the\s+(?:policy|study|report|law|tax|rule|model|paper|system|data|result|author|government|market))\s+"
        r"(?:make|show|cause|have|do|go|need|want|say|give|take|hit|affect|create|lead|help|change)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:people|students|families|drivers|workers|researchers)\s+(?:is|was|has)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:it|he|she|this|that)\s+(?:are|were|have)\b", re.IGNORECASE),
    re.compile(r"\b(?:they|we|these|those)\s+(?:is|was|has)\b", re.IGNORECASE),
    re.compile(
        r"\bmany\s+(?:rural\s+)?(?:family|person|student|people|driver|policy|money|cost)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bmuch\s+(?:people|families|students|drivers|papers|studies)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:dont|cant|wont|doesnt|didnt|isnt|arent|wasnt|werent|havent|hasnt)\b", re.IGNORECASE
    ),
    re.compile(r"\b(the|a|an|is|are|to|of|and|in)\s+\1\b", re.IGNORECASE),
)

_COMMON_VERBS: Final[frozenset[str]] = frozenset(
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
    }
)

_SUBORDINATORS: Final[frozenset[str]] = frozenset(
    {
        "although",
        "because",
        "whereas",
        "while",
        "unless",
        "though",
        "since",
        "whenever",
        "wherever",
        "whether",
        "which",
        "whose",
        "whom",
        "that",
    }
)

_NOMINALIZATION_SUFFIXES: Final[tuple[str, ...]] = (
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

_NOMINALIZATION_ALLOWLIST: Final[frozenset[str]] = frozenset(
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
    }
)

_DISCOURSE_MARKERS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bfurthermore\b", re.IGNORECASE),
    re.compile(r"\bmoreover\b", re.IGNORECASE),
    re.compile(r"\bconsequently\b", re.IGNORECASE),
    re.compile(r"\bnevertheless\b", re.IGNORECASE),
    re.compile(r"\bnonetheless\b", re.IGNORECASE),
    re.compile(r"\badditionally\b", re.IGNORECASE),
    re.compile(r"\baccordingly\b", re.IGNORECASE),
    re.compile(r"\bthereby\b", re.IGNORECASE),
    re.compile(r"\bconversely\b", re.IGNORECASE),
    re.compile(r"\bsubsequently\b", re.IGNORECASE),
    re.compile(r"\bultimately\b", re.IGNORECASE),
    re.compile(r"\bsignificantly\b", re.IGNORECASE),
    re.compile(r"\bnotably\b", re.IGNORECASE),
    re.compile(r"\bin conclusion\b", re.IGNORECASE),
    re.compile(r"\bin summary\b", re.IGNORECASE),
    re.compile(r"\bin addition\b", re.IGNORECASE),
    re.compile(r"\bby contrast\b", re.IGNORECASE),
    re.compile(r"\bon the other hand\b", re.IGNORECASE),
    re.compile(r"\bas a result\b", re.IGNORECASE),
    re.compile(r"\bhowever\b", re.IGNORECASE),
    re.compile(r"\btherefore\b", re.IGNORECASE),
    re.compile(r"\bthus\b", re.IGNORECASE),
    re.compile(r"\bhence\b", re.IGNORECASE),
)

# Weighted AI-template & stock-crutch rules:
# weight=2: unmistakable multi-word AI formulas / stacked hedges;
# weight=1: common academic transitions/idioms that signal AI templates when clustered (>= 2).
_RLHF_CRUTCH_RULES: Final[tuple[tuple[str, re.Pattern[str], int], ...]] = (
    ("Furthermore", re.compile(r"\bfurthermore\b", re.IGNORECASE), 1),
    ("Moreover", re.compile(r"\bmoreover\b", re.IGNORECASE), 1),
    ("In conclusion", re.compile(r"\bin conclusion\b", re.IGNORECASE), 1),
    (
        "It is important to note",
        re.compile(
            r"\bit is important to (?:note|recognize|recognise|understand|acknowledge)\b",
            re.IGNORECASE,
        ),
        1,
    ),
    ("It is worth noting", re.compile(r"\bit is worth noting\b", re.IGNORECASE), 1),
    (
        "It is essential to recognize",
        re.compile(
            r"\bit is (?:essential|crucial|vital|imperative) to "
            r"(?:note|recognize|recognise|understand|acknowledge)\b",
            re.IGNORECASE,
        ),
        1,
    ),
    ("pivotal", re.compile(r"\bpivotal\b", re.IGNORECASE), 1),
    ("delve into", re.compile(r"\bdelv(?:e|es|ed|ing)\s+into\b", re.IGNORECASE), 2),
    ("delve", re.compile(r"\bdelv(?:e|es|ed|ing)\b", re.IGNORECASE), 1),
    (
        "rich tapestry",
        re.compile(
            r"\b(?:rich|intricate|multifaceted|complex|broader)\s+tapestry\b", re.IGNORECASE
        ),
        2,
    ),
    ("tapestry", re.compile(r"\btapestry\b", re.IGNORECASE), 1),
    ("testament", re.compile(r"\btestament\b", re.IGNORECASE), 1),
    ("underscores", re.compile(r"\bunderscor(?:e|es|ed|ing)\b", re.IGNORECASE), 1),
    (
        "serves as",
        re.compile(
            r"\bserv(?:e|es|ed|ing)\s+as\s+(?:a|an)\s+"
            r"(?:broader\s+|powerful\s+|vital\s+|crucial\s+|pivotal\s+)?"
            r"(?:testament|catalyst|cornerstone|beacon|reminder|microcosm|linchpin|safeguard)\b",
            re.IGNORECASE,
        ),
        1,
    ),
    ("multifaceted", re.compile(r"\bmultifaceted\b", re.IGNORECASE), 1),
    (
        "rapidly evolving landscape",
        re.compile(
            r"\b(?:in\s+today['\u2019]?s\s+)?(?:rapidly|ever[- ]?)evolving\s+"
            r"(?:landscape|world|era|environment)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "ever-changing landscape",
        re.compile(
            r"\b(?:in\s+today['\u2019]?s\s+)?(?:ever[- ]changing|fast[- ]paced)\s+"
            r"(?:landscape|world|era|environment)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "in an increasingly interconnected world",
        re.compile(
            r"\bin\s+an\s+increasingly\s+(?:interconnected|complex|globalized|digital)\s+world\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "navigating the complexities",
        re.compile(r"\bnavigat(?:e|es|ed|ing)\s+the\s+complexit(?:y|ies)\b", re.IGNORECASE),
        2,
    ),
    ("intricate interplay", re.compile(r"\bintricate\s+interplay\b", re.IGNORECASE), 2),
    (
        "fostering a nuanced understanding",
        re.compile(
            r"\bfoster(?:s|ed|ing)?\s+a\s+"
            r"(?:nuanced|deeper|broader|holistic|comprehensive)\s+understanding\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "nuanced understanding",
        re.compile(r"\bnuanced\s+(?:understanding|perspective)\b", re.IGNORECASE),
        1,
    ),
    (
        "plays a crucial role",
        re.compile(
            r"\bplay(?:s|ed|ing)?\s+a\s+(?:crucial|vital|pivotal|key|central)\s+role\b",
            re.IGNORECASE,
        ),
        1,
    ),
    ("sheds light on", re.compile(r"\bshed(?:s|ding)?\s+light\s+on\b", re.IGNORECASE), 1),
    (
        "pave the way",
        re.compile(r"\bpav(?:e|es|ed|ing)\s+the\s+way\s+(?:for|to)\b", re.IGNORECASE),
        1,
    ),
    (
        "shaping the future",
        re.compile(
            r"\bshap(?:e|es|ed|ing)\s+(?:sustainable\s+|the\s+|a\s+)?futures?\b", re.IGNORECASE
        ),
        1,
    ),
    (
        "holistic approach",
        re.compile(
            r"\bholistic\s+(?:approach|perspective|understanding|framework)\b", re.IGNORECASE
        ),
        1,
    ),
    ("robust framework", re.compile(r"\brobust\s+framework\b", re.IGNORECASE), 1),
    (
        "in an era of",
        re.compile(r"\bin\s+an\s+era\s+(?:of\s+rapid|marked\s+by)\b", re.IGNORECASE),
        1,
    ),
    ("cannot be overstated", re.compile(r"\bcannot\s+be\s+overstated\b", re.IGNORECASE), 1),
    ("paradigm shift", re.compile(r"\bparadigm\s+shift\b", re.IGNORECASE), 1),
    ("double-edged sword", re.compile(r"\bdouble[- ]edged\s+sword\b", re.IGNORECASE), 1),
    ("myriad/plethora", re.compile(r"\b(?:a\s+)?(?:myriad|plethora)\s+of\b", re.IGNORECASE), 1),
    (
        "cornerstone/beacon",
        re.compile(r"\b(?:a\s+)?(?:cornerstone|beacon)\s+of\b", re.IGNORECASE),
        1,
    ),
    ("stark reminder", re.compile(r"\b(?:stark|poignant)\s+reminder\b", re.IGNORECASE), 1),
    ("at the forefront of", re.compile(r"\bat\s+the\s+forefront\s+of\b", re.IGNORECASE), 1),
    (
        "inextricably linked",
        re.compile(r"\b(?:inextricably\s+linked|deeply\s+intertwined)\b", re.IGNORECASE),
        1,
    ),
    (
        "harness/unlock potential",
        re.compile(
            r"\b(?:harness(?:es|ed|ing)?\s+the\s+(?:power|potential)|"
            r"unlock(?:s|ed|ing)?\s+(?:the\s+|new\s+)?(?:potential|possibilities))\b",
            re.IGNORECASE,
        ),
        1,
    ),
    (
        "bridge the gap",
        re.compile(r"\bbridg(?:e|es|ed|ing)\s+the\s+(?:gap|divide)\b", re.IGNORECASE),
        1,
    ),
    (
        "stacked hedge",
        re.compile(
            r"\b(?:it could perhaps be argued|it might arguably be suggested|"
            r"one might perhaps argue|could potentially perhaps|may arguably suggest|"
            r"might possibly indicate|it may perhaps be noted)\b",
            re.IGNORECASE,
        ),
        2,
    ),
)

_RLHF_CRUTCH_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (label, pat) for label, pat, _ in _RLHF_CRUTCH_RULES
)

_MILD_DISCOURSE_TRANSITIONS: Final[frozenset[str]] = frozenset(
    {"Furthermore", "Moreover", "In conclusion"}
)

_RLHF_CRUTCH_ANY_RE: Final[re.Pattern[str]] = re.compile(
    "|".join(f"(?:{pat.pattern})" for _, pat in _RLHF_CRUTCH_PATTERNS),
    re.IGNORECASE,
)
_NOT_X_BUT_Y_RE: Final[re.Pattern[str]] = re.compile(
    r"\bnot only\b[^.\n]{1,120}\bbut also\b|"
    r"\bnot\s+(?:just|merely|simply)\b[^.\n]{1,80},\s*but\b",
    re.IGNORECASE,
)
_EM_DASH_RE: Final[re.Pattern[str]] = re.compile(r"—|--")

_FORMULAIC_OPENERS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "enumerative",
        re.compile(
            r"^(?:(?:firstly|secondly|thirdly|fourthly|finally|lastly)\b|"
            r"(?:first|second|third|fourth),)",
            re.IGNORECASE,
        ),
    ),
    (
        "additive",
        re.compile(r"^(?:furthermore|moreover|additionally|in addition|besides)\b", re.IGNORECASE),
    ),
    (
        "conclusive",
        re.compile(
            r"^(?:in conclusion|in summary|to conclude|to summarize|to summarise)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "key-point",
        re.compile(
            r"^(?:another|one|a)\s+(?:key|important|major|crucial|critical)\b", re.IGNORECASE
        ),
    ),
    (
        "meta-pointer",
        re.compile(
            r"^(?:it is (?:important|worth|clear|evident)|this (?:section|paper|essay))\b",
            re.IGNORECASE,
        ),
    ),
)

_NON_ANALYTICAL_HEADINGS: Final[tuple[str, ...]] = (
    "introduction",
    "conclusion",
    "abstract",
    "executive summary",
    "summary",
    "reflection",
    "overview",
)

_METHODS_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:methods?|methodolog(?:y|ical)|research\s+design|materials\s+and\s+methods)\b",
    re.IGNORECASE,
)

# Narrow syntactic-padding list (strictly disjoint from _GENERIC_FILLER_PATTERNS).
_WORDY_CONSTRUCTION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"due to the fact that|"
    r"in order to|"
    r"with regard to|"
    r"in terms of|"
    r"a large number of|"
    r"at this point in time|"
    r"for the purpose of|"
    r"it should be noted that|"
    r"on the basis of|"
    r"in light of the fact that|"
    r"in the event that|"
    r"has the ability to"
    r")\b",
    re.IGNORECASE,
)

_META_SIGNPOST_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"this section will discuss|"
    r"this essay aims to|"
    r"as mentioned above|"
    r"as previously stated|"
    r"as noted earlier|"
    r"the purpose of this section is"
    r")\b",
    re.IGNORECASE,
)

_MAX_AI_PARAGRAPH_WORDS: Final[int] = 260
_MAX_AI_SENTENCE_WORDS: Final[int] = 48
_MIN_WORDY_CONSTRUCTIONS_PER_SECTION: Final[int] = 3
_MIN_PASSIVE_CLUSTER_LEN: Final[int] = 4

_GENERIC_FILLER_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"\b(?:various|numerous|significant|important|crucial|essential|complex)\b", re.IGNORECASE
    ),
    re.compile(
        r"\b(?:overall|broadly|generally|modern society|in recent years|today)\b", re.IGNORECASE
    ),
    re.compile(
        r"\b(?:plays a (?:key |vital |crucial )?role|a wide range of|has become)\b", re.IGNORECASE
    ),
    re.compile(
        r"\b(?:it is clear|many people|landscape|context|impact|challenges)\b", re.IGNORECASE
    ),
)

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "after",
        "again",
        "against",
        "also",
        "been",
        "before",
        "being",
        "between",
        "both",
        "could",
        "does",
        "from",
        "have",
        "into",
        "more",
        "most",
        "much",
        "only",
        "other",
        "over",
        "same",
        "should",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "very",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
    }
)

_POLISH_PRIORITY: Final[dict[str, int]] = {
    "voice-seed-dropped": 100,
    "voice-register-inflation": 90,
    "voice-complete-overwritten": 85,
    "stylometry-rlhf-crutches": 80,
    "stylometry-nominalization-cluster": 75,
    "stylometry-uniform-cadence": 70,
    "stylometry-unsourced-filler": 65,
    "stylometry-opener-symmetry": 60,
    "stylometry-meta-signposting": 55,
    "stylometry-wordy-constructions": 52,
    "stylometry-long-wall-paragraph": 50,
    "stylometry-passive-cluster": 48,
}


def recommended_writing_sheet_points(target_words: int) -> int:
    """Return the locked Micro Writing Sheet point count for target_words."""
    if isinstance(target_words, bool) or not isinstance(target_words, int) or target_words <= 0:
        raise ValueError(f"target_words must be a positive int, got {target_words!r}")
    if target_words <= 1500:
        return 2
    if target_words <= 3500:
        return 3
    if target_words <= 5500:
        return 4
    if target_words <= 7500:
        return 5
    return 6


def _strip_quotes(text: str) -> str:
    if '"' not in text and "\u201c" not in text:
        return text
    return _INLINE_QUOTE_RE.sub(" ", text)


def _clean_prose_for_metrics(text: str) -> str:
    return strip_citation_markers(_strip_quotes(text))


def _tokenize_words(text: str) -> list[str]:
    return _WORD_RE.findall(text)


def _is_nominalization(word: str) -> bool:
    if len(word) < 7:
        return False
    lower = word if word.islower() else word.lower()
    if lower in _NOMINALIZATION_ALLOWLIST:
        return False
    return lower.endswith(_NOMINALIZATION_SUFFIXES)


def _has_finite_verb(words: Sequence[str]) -> bool:
    for word in words:
        lower = word.lower()
        if lower in _COMMON_VERBS:
            return True
        if len(lower) >= 5 and lower.endswith(("ed", "ing")) and not lower.endswith("thing"):
            return True
    return False


def classify_student_seed(text: str) -> SeedKind:
    """Classify a student's Writing Sheet input as bullet, rough_sentence, or complete_sentence."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("student seed text must be a non-empty string")
    raw = text.strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]

    # Explicit bullet prefix or multi-line bulleted points.
    if _BULLET_PREFIX_RE.match(raw) or (
        len(lines) >= 2 and sum(1 for ln in lines if _BULLET_PREFIX_RE.match(ln)) >= 2
    ):
        return "bullet"

    prose = strip_citation_markers(raw)
    if _SHORTHAND_ARROW_RE.search(prose):
        return "bullet"

    words = _tokenize_words(prose)
    if not words:
        return "bullet"

    ends_terminal = prose[-1] in ".?!" or prose.endswith(('."', '?"', '!"', ".”", "?”", "!”", ".)"))
    has_verb = _has_finite_verb(words)

    # Terse verbless fragment or short note without sentence structure.
    if not has_verb:
        return "bullet"
    if len(words) < 5 and not ends_terminal:
        return "bullet"

    # Check rough/ESL sentence cues.
    first_alpha = next((ch for ch in prose if ch.isalpha()), "")
    starts_lowercase = bool(first_alpha and first_alpha.islower())
    has_rough_grammar = any(pat.search(prose) for pat in _ROUGH_GRAMMAR_PATTERNS)
    missing_terminal = not ends_terminal
    run_on = len(words) > 28 and "," not in prose and ";" not in prose and ":" not in prose

    if starts_lowercase or has_rough_grammar or missing_terminal or run_on:
        return "rough_sentence"

    return "complete_sentence"


def _scrub_excerpt(text: str, *, max_chars: int = 240) -> str:
    normalized = " ".join(text.split())
    cleaned = _EMAIL_RE.sub("[redacted-email]", normalized) if "@" in normalized else normalized
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."


def _measure_citation_ratio(raw_text: str) -> float:
    bracketed_markers = len(_BRACKET_CITE_COUNT_RE.findall(raw_text))
    masked = _BRACKET_CITE_COUNT_RE.sub(" ", raw_text)
    narrative_markers = len(_NARRATIVE_CITE_COUNT_RE.findall(masked))

    paren_ay = len(_PAREN_YEAR_CITE_RE.findall(masked))
    integral_ay = len(_INTEGRAL_YEAR_CITE_RE.findall(masked))

    integral = narrative_markers + integral_ay
    total = integral + bracketed_markers + paren_ay
    if total == 0:
        return 0.0
    return round(integral / total, 4)


def compute_stylometric_profile(
    samples: Sequence[str],
    *,
    mode: VoiceMode = "student_samples",
    sample_hashes: Sequence[str] = (),
) -> StylometricProfile:
    """Compute quantitative stylometric metrics from student writing samples."""
    non_empty = [s.strip() for s in samples if isinstance(s, str) and s.strip()]
    if not non_empty:
        return StylometricProfile(
            mode=mode,
            sample_hashes=tuple(sample_hashes),
            sentence_len_mean=0.0,
            sentence_len_std=0.0,
            clause_depth_mean=0.0,
            nominalization_rate=0.0,
            discourse_marker_rate=0.0,
            passive_voice_ratio=0.0,
            integral_citation_ratio=0.0,
            long_word_rate=0.0,
            scrubbed_excerpts=(),
        )

    joined_raw = "\n\n".join(non_empty)
    integral_ratio = _measure_citation_ratio(joined_raw)

    sentences: list[str] = []
    for sample in non_empty:
        for block in sample.splitlines():
            stripped = block.strip()
            if not stripped:
                continue
            cleaned = _clean_prose_for_metrics(stripped)
            for sent in split_sentences(cleaned):
                if _tokenize_words(sent):
                    sentences.append(sent)

    if not sentences:
        sentences = [_clean_prose_for_metrics(joined_raw)]

    lengths: list[int] = []
    clause_depths: list[float] = []
    all_words: list[str] = []
    marker_hits = 0
    passive_hits = 0

    for sent in sentences:
        words = _tokenize_words(sent)
        if not words:
            continue
        lengths.append(len(words))
        all_words.extend(words)

        lower_words = [w.lower() for w in words]
        sub_count = sum(1 for idx, w in enumerate(lower_words) if w in _SUBORDINATORS and idx > 0)
        semi_count = sent.count(";") + sent.count(":")
        comma_count = sent.count(",")
        clause_depths.append(sub_count + semi_count + 0.5 * comma_count)

        marker_hits += sum(len(pat.findall(sent)) for pat in _DISCOURSE_MARKERS)
        if _PASSIVE_RE.search(sent):
            passive_hits += 1

    total_words = len(all_words)
    total_sents = len(lengths)
    if total_words == 0 or total_sents == 0:
        return StylometricProfile(
            mode=mode,
            sample_hashes=tuple(sample_hashes),
            sentence_len_mean=0.0,
            sentence_len_std=0.0,
            clause_depth_mean=0.0,
            nominalization_rate=0.0,
            discourse_marker_rate=0.0,
            passive_voice_ratio=0.0,
            integral_citation_ratio=integral_ratio,
            long_word_rate=0.0,
            scrubbed_excerpts=tuple(_scrub_excerpt(s) for s in non_empty[:2]),
        )

    nom_count = 0
    long_count = 0
    for w in all_words:
        if len(w) >= 10:
            long_count += 1
        if _is_nominalization(w):
            nom_count += 1

    len_mean = round(statistics.fmean(lengths), 3)
    len_std = round(statistics.pstdev(lengths), 3) if total_sents >= 2 else 0.0
    clause_mean = round(statistics.fmean(clause_depths), 3)
    nom_rate = round(100.0 * nom_count / total_words, 3)
    dm_rate = round(100.0 * marker_hits / total_sents, 3)
    passive_ratio = round(passive_hits / total_sents, 4)
    long_rate = round(100.0 * long_count / total_words, 3)
    excerpts = tuple(_scrub_excerpt(s) for s in non_empty[:2])

    return StylometricProfile(
        mode=mode,
        sample_hashes=tuple(sample_hashes),
        sentence_len_mean=len_mean,
        sentence_len_std=len_std,
        clause_depth_mean=clause_mean,
        nominalization_rate=nom_rate,
        discourse_marker_rate=dm_rate,
        passive_voice_ratio=passive_ratio,
        integral_citation_ratio=integral_ratio,
        long_word_rate=long_rate,
        scrubbed_excerpts=excerpts,
    )


def esl_plain_profile() -> StylometricProfile:
    """Return the calibrated ESL / plain academic register baseline."""
    return StylometricProfile(
        mode="esl_plain",
        sample_hashes=(),
        sentence_len_mean=15.0,
        sentence_len_std=5.5,
        clause_depth_mean=1.2,
        nominalization_rate=3.0,
        discourse_marker_rate=18.0,
        passive_voice_ratio=0.12,
        integral_citation_ratio=0.35,
        long_word_rate=5.0,
        scrubbed_excerpts=(),
    )


def standard_profile() -> StylometricProfile:
    """Return the calibrated standard natural academic register baseline."""
    return StylometricProfile(
        mode="standard",
        sample_hashes=(),
        sentence_len_mean=19.5,
        sentence_len_std=6.8,
        clause_depth_mean=1.8,
        nominalization_rate=5.5,
        discourse_marker_rate=28.0,
        passive_voice_ratio=0.22,
        integral_citation_ratio=0.4,
        long_word_rate=9.0,
        scrubbed_excerpts=(),
    )


def blend_profiles(
    past_sample_profile: StylometricProfile,
    writing_sheet_profile: StylometricProfile,
    *,
    sheet_weight: float = 0.5,
) -> StylometricProfile:
    """Blend a stored past-sample profile with live Micro Writing Sheet student points."""
    if not (0.0 <= sheet_weight <= 1.0):
        raise ValueError(f"sheet_weight must be between 0.0 and 1.0, got {sheet_weight}")
    past_w = 1.0 - sheet_weight

    def _mix(a: float, b: float, digits: int = 3) -> float:
        return round(past_w * a + sheet_weight * b, digits)

    hashes = tuple(
        dict.fromkeys((*past_sample_profile.sample_hashes, *writing_sheet_profile.sample_hashes))
    )
    blended_excerpts: list[str] = []
    if past_sample_profile.scrubbed_excerpts:
        blended_excerpts.append(past_sample_profile.scrubbed_excerpts[0])
    if writing_sheet_profile.scrubbed_excerpts:
        first_sheet = writing_sheet_profile.scrubbed_excerpts[0]
        if first_sheet not in blended_excerpts:
            blended_excerpts.append(first_sheet)
    for ex in (*writing_sheet_profile.scrubbed_excerpts, *past_sample_profile.scrubbed_excerpts):
        if len(blended_excerpts) >= 2:
            break
        if ex not in blended_excerpts:
            blended_excerpts.append(ex)
    excerpts = tuple(blended_excerpts[:2])

    return StylometricProfile(
        mode="combined",
        sample_hashes=hashes,
        sentence_len_mean=_mix(
            past_sample_profile.sentence_len_mean, writing_sheet_profile.sentence_len_mean
        ),
        sentence_len_std=_mix(
            past_sample_profile.sentence_len_std, writing_sheet_profile.sentence_len_std
        ),
        clause_depth_mean=_mix(
            past_sample_profile.clause_depth_mean, writing_sheet_profile.clause_depth_mean
        ),
        nominalization_rate=_mix(
            past_sample_profile.nominalization_rate, writing_sheet_profile.nominalization_rate
        ),
        discourse_marker_rate=_mix(
            past_sample_profile.discourse_marker_rate, writing_sheet_profile.discourse_marker_rate
        ),
        passive_voice_ratio=_mix(
            past_sample_profile.passive_voice_ratio, writing_sheet_profile.passive_voice_ratio, 4
        ),
        integral_citation_ratio=_mix(
            past_sample_profile.integral_citation_ratio,
            writing_sheet_profile.integral_citation_ratio,
            4,
        ),
        long_word_rate=_mix(
            past_sample_profile.long_word_rate, writing_sheet_profile.long_word_rate
        ),
        scrubbed_excerpts=excerpts,
    )


def _section_sentences(section: SectionIR) -> list[SentenceUnit]:
    return [unit for para in section.paragraphs for unit in para]


def _sliding_windows(
    sentences: Sequence[SentenceUnit],
    word_counts: Sequence[int],
    window_words: int,
) -> list[tuple[int, int]]:
    """Build contiguous sentence index ranges [start, end) targeting window_words."""
    n = len(sentences)
    if n == 0:
        return []
    total = sum(word_counts)
    if total < max(50, window_words // 2):
        return [(0, n)]

    windows: list[tuple[int, int]] = []
    start = 0
    while start < n:
        acc = 0
        end = start
        while end < n and acc < window_words:
            acc += word_counts[end]
            end += 1
        windows.append((start, end))
        if end >= n:
            break
        stride = max(1, (end - start) // 2)
        start += stride
    return windows


def _audit_nominalization_clusters(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    clean_texts: Sequence[str],
    words_per_sent: Sequence[list[str]],
    profile: StylometricProfile,
    window_words: int,
    *,
    word_counts: Sequence[int] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if word_counts is None:
        word_counts = [len(w) for w in words_per_sent]

    n_sents = len(sentences)
    non_quote_wc = [0] * n_sents
    nom_counts = [0] * n_sents
    total_wc = 0
    total_nom = 0
    for idx, unit in enumerate(sentences):
        if unit.origin != "quote":
            ws = words_per_sent[idx]
            wc = len(ws)
            non_quote_wc[idx] = wc
            total_wc += wc
            cnt = sum(1 for w in ws if _is_nominalization(w))
            nom_counts[idx] = cnt
            total_nom += cnt

    if total_wc < 35 or total_nom < 4:
        return findings

    ceiling = max(profile.nominalization_rate * 1.65, profile.nominalization_rate + 3.5, 8.5)
    windows = _sliding_windows(sentences, word_counts, window_words)
    if not windows:
        return findings

    pref_wc = [0] * (n_sents + 1)
    pref_nom = [0] * (n_sents + 1)
    acc_wc = 0
    acc_nom = 0
    for idx in range(n_sents):
        acc_wc += non_quote_wc[idx]
        acc_nom += nom_counts[idx]
        pref_wc[idx + 1] = acc_wc
        pref_nom[idx + 1] = acc_nom

    last_flagged_end = -1
    for start, end in windows:
        if start < last_flagged_end:
            continue
        win_wc = pref_wc[end] - pref_wc[start]
        if win_wc < 35:
            continue
        nom_cnt = pref_nom[end] - pref_nom[start]
        if nom_cnt < 4:
            continue
        rate = 100.0 * nom_cnt / win_wc
        if rate > ceiling:
            last_flagged_end = end
            excerpt = " ".join(clean_texts[start : min(end, start + 2)])[:180]
            findings.append(
                GateFinding(
                    code="stylometry-nominalization-cluster",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=sentences[start].sentence_id,
                    message=(
                        f"Nominalization density spiked to {rate:.1f}% across a {win_wc}-word "
                        f"window (baseline {profile.nominalization_rate:.1f}%, ceiling {ceiling:.1f}%)."
                    ),
                    excerpt=excerpt,
                    remediation="Replace abstract noun chains (-tion/-ment/-ity) with concrete actors and plain verbs.",
                )
            )
    return findings


def _mean_pstdev(vals: Sequence[int]) -> tuple[float, float]:
    n = len(vals)
    mean = sum(vals) / n
    var = sum((x - mean) * (x - mean) for x in vals) / n
    return mean, math.sqrt(var)


def _match_rlhf_rules(text: str) -> tuple[tuple[str, int, bool], ...]:
    """Return non-overlapping (label, weight, is_mild_transition) matches in text order."""
    if _RLHF_CRUTCH_ANY_RE.search(text) is None:
        return ()
    raw: list[tuple[int, int, str, int]] = []
    for label, pat, weight in _RLHF_CRUTCH_RULES:
        for m in pat.finditer(text):
            raw.append((m.start(), m.end(), label, weight))
    if not raw:
        return ()
    # Keep higher-weight / longer spans first to avoid double-counting nested idioms.
    raw.sort(key=lambda item: (-item[3], -(item[1] - item[0]), item[0]))
    chosen: list[tuple[int, int, str, int]] = []
    for start, end, label, weight in raw:
        if any(not (end <= cs or start >= ce) for cs, ce, _, _ in chosen):
            continue
        chosen.append((start, end, label, weight))
    chosen.sort(key=lambda item: item[0])
    return tuple(
        (label, weight, label in _MILD_DISCOURSE_TRANSITIONS) for _, _, label, weight in chosen
    )


def _audit_uniform_cadence(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    words_per_sent: Sequence[list[str]],
    profile: StylometricProfile,
    *,
    word_counts: Sequence[int] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if word_counts is None:
        word_counts = [len(w) for w in words_per_sent]

    para_index_by_id: dict[int, int] = {}
    for p_idx, para in enumerate(section.paragraphs):
        for unit in para:
            para_index_by_id[id(unit)] = p_idx

    eligible = [
        (idx, para_index_by_id.get(id(unit), 0), word_counts[idx])
        for idx, unit in enumerate(sentences)
        if unit.origin != "quote" and word_counts[idx] >= 8
    ]
    if len(eligible) < 5:
        return findings

    in_para_std_floor = min(max(profile.sentence_len_std * 0.24, 1.2), 1.55)
    cross_para_std_floor = min(max(profile.sentence_len_std * 0.19, 1.0), 1.25)
    i = 0
    while i <= len(eligible) - 5:
        # Ensure the 5 sentences are contiguous in the section.
        if eligible[i + 4][0] - eligible[i][0] != 4:
            i += 1
            continue
        same_para_5 = eligible[i][1] == eligible[i + 4][1]
        if same_para_5:
            min_run = 5
            std_floor = in_para_std_floor
            max_cv = 0.085
            max_range = 4
        else:
            if i + 5 >= len(eligible) or eligible[i + 5][0] - eligible[i][0] != 5:
                i += 1
                continue
            min_run = 6
            std_floor = cross_para_std_floor
            max_cv = 0.075
            max_range = 3

        run_lengths = [eligible[k][2] for k in range(i, i + min_run)]
        run_mean, run_std = _mean_pstdev(run_lengths)
        if (
            run_mean >= 12.0
            and run_std <= std_floor
            and (run_std / run_mean) <= max_cv
            and (max(run_lengths) - min(run_lengths)) <= max_range
        ):
            end_pos = i + min_run
            while end_pos < len(eligible) and eligible[end_pos][0] - eligible[end_pos - 1][0] == 1:
                cand_lengths = [*run_lengths, eligible[end_pos][2]]
                next_mean, next_std = _mean_pstdev(cand_lengths)
                if (
                    next_std > std_floor
                    or (next_std / next_mean) > max_cv
                    or (max(cand_lengths) - min(cand_lengths)) > max_range
                ):
                    break
                run_lengths = cand_lengths
                end_pos += 1
            first_idx = eligible[i][0]
            run_count = end_pos - i
            findings.append(
                GateFinding(
                    code="stylometry-uniform-cadence",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=sentences[first_idx].sentence_id,
                    message=(
                        f"{run_count} consecutive sentences share near-identical length "
                        f"(mean {run_mean:.1f} words, std {run_std:.2f} <= {std_floor:.2f})."
                    ),
                    excerpt=sentences[first_idx].text[:180],
                    remediation="Vary sentence rhythm by mixing shorter direct statements with longer analytical sentences.",
                )
            )
            i = end_pos
        else:
            i += 1
    return findings


def _audit_rlhf_crutches(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    clean_texts: Sequence[str],
    words_per_sent: Sequence[list[str]],
    window_words: int,
    *,
    word_counts: Sequence[int] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    sec_blob = "\x00".join(clean_texts)
    has_crutch = _RLHF_CRUTCH_ANY_RE.search(sec_blob) is not None
    has_not = "not" in sec_blob.lower()
    has_dash = "—" in sec_blob or "--" in sec_blob
    if not (has_crutch or has_not or has_dash):
        return findings

    if word_counts is None:
        word_counts = [len(w) for w in words_per_sent]
    windows = _sliding_windows(sentences, word_counts, window_words)
    if not windows:
        return findings

    # Precompute per-sentence hits once so overlapping windows avoid rescanning regexes.
    sent_hits: list[tuple[tuple[tuple[str, int, bool], ...], int, int] | None] = []
    for unit, non_quoted in zip(sentences, clean_texts, strict=True):
        if unit.origin == "quote" or not non_quoted:
            sent_hits.append(None)
            continue
        deduped_hits = _match_rlhf_rules(non_quoted) if has_crutch else ()
        nx = (
            len(_NOT_X_BUT_Y_RE.findall(non_quoted))
            if has_not and ("not" in non_quoted or "Not" in non_quoted or "NOT" in non_quoted)
            else 0
        )
        dashes = (
            len(_EM_DASH_RE.findall(non_quoted))
            if has_dash and ("—" in non_quoted or "--" in non_quoted)
            else 0
        )
        sent_hits.append((deduped_hits, nx, dashes) if (deduped_hits or nx or dashes) else None)

    last_flagged_end = -1
    for start, end in windows:
        if start < last_flagged_end:
            continue
        matched_labels: list[str] = []
        first_hit_sentence: SentenceUnit | None = None
        lexical_score = 0
        mild_count = 0
        not_x_hits = 0
        em_dash_hits = 0
        paired_em_dash = False

        for idx in range(start, end):
            hit = sent_hits[idx]
            if hit is None:
                continue
            hits, nx, dashes = hit
            unit = sentences[idx]
            if hits:
                for lbl, weight, is_mild in hits:
                    matched_labels.append(lbl)
                    if is_mild:
                        mild_count += weight
                    else:
                        lexical_score += weight
                if first_hit_sentence is None:
                    first_hit_sentence = unit
            if nx:
                not_x_hits += nx
                if first_hit_sentence is None:
                    first_hit_sentence = unit
            if dashes:
                em_dash_hits += dashes
                if dashes >= 2:
                    paired_em_dash = True
                    if first_hit_sentence is None:
                        first_hit_sentence = unit

        total_score = lexical_score + mild_count + not_x_hits
        if not_x_hits >= 2 or (not_x_hits >= 1 and lexical_score >= 1):
            matched_labels.append("not-X-but-Y contrast")
        if em_dash_hits >= 3 or (paired_em_dash and lexical_score >= 1):
            total_score += 1
            matched_labels.append("em-dash clause chain")

        # Require either: >=2 lexical/cluster points, or >=2 mild transitions,
        # or >=1 lexical cliché paired with structural crutches (>=2 total),
        # or >=2 structural crutches (not-X-but-Y / heavy em-dash chains).
        has_enough_evidence = (
            lexical_score >= 2
            or mild_count >= 2
            or (lexical_score >= 1 and total_score >= 2)
            or not_x_hits >= 2
            or em_dash_hits >= 4
            or (not_x_hits >= 1 and em_dash_hits >= 3)
        )
        if has_enough_evidence and matched_labels and first_hit_sentence is not None:
            last_flagged_end = end
            unique_labels = list(dict.fromkeys(matched_labels))
            findings.append(
                GateFinding(
                    code="stylometry-rlhf-crutches",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=first_hit_sentence.sentence_id,
                    message=(
                        f"Overused stock transition phrases detected outside direct quotes: "
                        f"{', '.join(unique_labels)}."
                    ),
                    excerpt=first_hit_sentence.text[:180],
                    remediation="Replace formulaic AI transitions and clichés with plain, claim-specific phrasing.",
                )
            )
    return findings


def _paragraph_opener_key(
    para: Sequence[SentenceUnit],
    cleaned_words_by_id: dict[int, tuple[str, list[str]]] | None = None,
) -> tuple[str | None, str | None, SentenceUnit | None]:
    for unit in para:
        if unit.origin == "quote":
            continue
        cached = cleaned_words_by_id.get(id(unit)) if cleaned_words_by_id is not None else None
        if cached is not None:
            cleaned, words = cached
        else:
            cleaned = _clean_prose_for_metrics(unit.text)
            words = _tokenize_words(cleaned)
        if not words:
            continue
        if len(words) >= 3 and words[1].lower() in {
            "the",
            "a",
            "an",
            "this",
            "these",
            "that",
            "those",
            "such",
            "our",
            "their",
        }:
            two_word = " ".join(w.lower() for w in words[:3])
        elif len(words) >= 2:
            two_word = " ".join(w.lower() for w in words[:2])
        else:
            two_word = words[0].lower()
        formula_class: str | None = None
        for cls_name, pat in _FORMULAIC_OPENERS:
            if pat.search(cleaned):
                formula_class = cls_name
                break
        return two_word, formula_class, unit
    return None, None, None


def _audit_opener_symmetry(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]] | None = None,
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if len(section.paragraphs) < 3:
        return findings

    by_opener: dict[str, list[SentenceUnit]] = {}
    by_class: dict[str, list[SentenceUnit]] = {}

    formula_units: list[SentenceUnit] = []
    para_count = 0

    for para in section.paragraphs:
        two_word, formula_class, unit = _paragraph_opener_key(para, cleaned_words_by_id)
        if unit is None:
            continue
        para_count += 1
        if two_word is not None:
            by_opener.setdefault(two_word, []).append(unit)
        if formula_class is not None:
            by_class.setdefault(formula_class, []).append(unit)
            formula_units.append(unit)

    flagged = False
    for opener, units in by_opener.items():
        if len(units) >= 3:
            flagged = True
            findings.append(
                GateFinding(
                    code="stylometry-opener-symmetry",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=units[0].sentence_id,
                    message=(
                        f"{len(units)} paragraphs in section {section.section_id} open with the "
                        f"same phrase ({opener!r})."
                    ),
                    excerpt=units[0].text[:180],
                    remediation="Vary paragraph openings so each paragraph leads with its distinct analytical claim.",
                )
            )

    if not flagged:
        for cls_name, units in by_class.items():
            if len(units) >= 3:
                flagged = True
                findings.append(
                    GateFinding(
                        code="stylometry-opener-symmetry",
                        severity="advisory",
                        gate_group="stylometry",
                        section_id=section.section_id,
                        sentence_id=units[0].sentence_id,
                        message=(
                            f"{len(units)} paragraphs in section {section.section_id} rely on "
                            f"repetitive {cls_name} transition openers."
                        ),
                        excerpt=units[0].text[:180],
                        remediation="Drop formulaic paragraph transitions and open directly with evidence or tension.",
                    )
                )

    if (
        not flagged
        and len(formula_units) >= 3
        and para_count > 0
        and (len(formula_units) / para_count) >= 0.6
    ):
        findings.append(
            GateFinding(
                code="stylometry-opener-symmetry",
                severity="advisory",
                gate_group="stylometry",
                section_id=section.section_id,
                sentence_id=formula_units[0].sentence_id,
                message=(
                    f"{len(formula_units)} of {para_count} paragraphs in section {section.section_id} "
                    f"rely on formulaic transition openers."
                ),
                excerpt=formula_units[0].text[:180],
                remediation="Drop formulaic paragraph transitions and open directly with evidence or tension.",
            )
        )

    return findings


def _is_non_analytical_section(section: SectionIR) -> bool:
    heading = section.heading.strip().casefold()
    if not heading:
        return False
    return any(tag in heading for tag in _NON_ANALYTICAL_HEADINGS)


def _is_methods_section(section: SectionIR) -> bool:
    heading = section.heading.strip()
    return bool(heading and _METHODS_HEADING_RE.search(heading))


def _audit_wordy_constructions(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    clean_texts: Sequence[str],
) -> list[GateFinding]:
    """Flag sections with >= 3 syntactic-padding phrases in AI-generated sentences only."""
    hits: list[str] = []
    first_unit: SentenceUnit | None = None
    for unit, clean in zip(sentences, clean_texts, strict=True):
        if unit.origin != "assistant" or not clean:
            continue
        found = _WORDY_CONSTRUCTION_RE.findall(clean)
        if found:
            if first_unit is None:
                first_unit = unit
            hits.extend(m.lower() for m in found)
    if len(hits) < _MIN_WORDY_CONSTRUCTIONS_PER_SECTION or first_unit is None:
        return []
    unique_hits = list(dict.fromkeys(hits))
    shown = ", ".join(f"'{p}'" for p in unique_hits[:4])
    return [
        GateFinding(
            code="stylometry-wordy-constructions",
            severity="advisory",
            gate_group="stylometry",
            section_id=section.section_id,
            sentence_id=first_unit.sentence_id,
            message=(
                f"{len(hits)} wordy syntactic constructions detected in assistant-drafted prose "
                f"({shown})."
            ),
            excerpt=first_unit.text[:180],
            remediation="Trim padded phrasing into direct verbs and prepositions (for example, 'because' instead of 'due to the fact that').",
        )
    ]


def _audit_meta_signposting(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    clean_texts: Sequence[str],
) -> list[GateFinding]:
    """Flag scope/purpose restatements in AI-generated body prose outside non-analytical headings."""
    if _is_non_analytical_section(section):
        return []
    hits: list[str] = []
    first_unit: SentenceUnit | None = None
    for unit, clean in zip(sentences, clean_texts, strict=True):
        if unit.origin != "assistant" or not clean:
            continue
        found = _META_SIGNPOST_RE.findall(clean)
        if found:
            if first_unit is None:
                first_unit = unit
            hits.extend(m.lower() for m in found)
    if not hits or first_unit is None:
        return []
    unique_hits = list(dict.fromkeys(hits))
    shown = ", ".join(f"'{p}'" for p in unique_hits[:3])
    return [
        GateFinding(
            code="stylometry-meta-signposting",
            severity="advisory",
            gate_group="stylometry",
            section_id=section.section_id,
            sentence_id=first_unit.sentence_id,
            message=(
                f"Meta-signposting phrase(s) detected in body section {section.section_id} ({shown})."
            ),
            excerpt=first_unit.text[:180],
            remediation="State the scope once in the introduction and open body paragraphs directly with your evidence or claim.",
        )
    ]


def _audit_long_wall_paragraph(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
) -> list[GateFinding]:
    """Flag AI-generated paragraphs > 260 words or single AI-generated sentences > 48 words."""
    for para in section.paragraphs:
        ai_units = [u for u in para if u.origin == "assistant"]
        if not ai_units:
            continue
        para_words = 0
        longest_unit: SentenceUnit | None = None
        longest_len = 0
        for unit in ai_units:
            cached = cleaned_words_by_id.get(id(unit))
            wc = (
                len(cached[1])
                if cached is not None
                else len(_tokenize_words(_clean_prose_for_metrics(unit.text)))
            )
            para_words += wc
            if wc > longest_len:
                longest_len = wc
                longest_unit = unit
        if longest_len > _MAX_AI_SENTENCE_WORDS and longest_unit is not None:
            return [
                GateFinding(
                    code="stylometry-long-wall-paragraph",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=longest_unit.sentence_id,
                    message=(
                        f"Assistant-drafted sentence reaches {longest_len} words "
                        f"(recommended ceiling {_MAX_AI_SENTENCE_WORDS} words)."
                    ),
                    excerpt=longest_unit.text[:180],
                    remediation="Split the long sentence into two direct sentences so each clause carries one clear idea.",
                )
            ]
        if para_words > _MAX_AI_PARAGRAPH_WORDS:
            first_ai = ai_units[0]
            return [
                GateFinding(
                    code="stylometry-long-wall-paragraph",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=first_ai.sentence_id,
                    message=(
                        f"Assistant-drafted paragraph reaches {para_words} words "
                        f"(recommended ceiling {_MAX_AI_PARAGRAPH_WORDS} words)."
                    ),
                    excerpt=first_ai.text[:180],
                    remediation="Split the dense paragraph into two focused paragraphs at a clear analytical transition.",
                )
            ]
    return []


def _audit_passive_cluster(
    section: SectionIR,
    cleaned_words_by_id: dict[int, tuple[str, list[str]]],
) -> list[GateFinding]:
    """Flag >= 4 contiguous AI-generated passive sentences in one paragraph (skipped in Methods)."""
    if _is_methods_section(section):
        return []
    for para in section.paragraphs:
        run: list[SentenceUnit] = []
        for unit in para:
            if unit.origin != "assistant":
                run = []
                continue
            cached = cleaned_words_by_id.get(id(unit))
            clean = cached[0] if cached is not None else _clean_prose_for_metrics(unit.text)
            if clean and _PASSIVE_RE.search(clean) is not None:
                run.append(unit)
                if len(run) >= _MIN_PASSIVE_CLUSTER_LEN:
                    return [
                        GateFinding(
                            code="stylometry-passive-cluster",
                            severity="advisory",
                            gate_group="stylometry",
                            section_id=section.section_id,
                            sentence_id=run[0].sentence_id,
                            message=(
                                f"{len(run)} consecutive assistant-drafted sentences rely on passive voice."
                            ),
                            excerpt=run[0].text[:180],
                            remediation="Recast some passive clauses with concrete actors and active verbs for clearer argument flow.",
                        )
                    ]
            else:
                run = []
    return []


def _audit_unsourced_filler(
    section: SectionIR,
    sentences: Sequence[SentenceUnit],
    clean_texts: Sequence[str],
    words_per_sent: Sequence[list[str]],
) -> list[GateFinding]:
    if _is_non_analytical_section(section):
        return []

    findings: list[GateFinding] = []
    run_indices: list[int] = []

    def _flush_run() -> None:
        if not run_indices:
            return
        total_words = sum(len(words_per_sent[i]) for i in run_indices)
        if total_words <= 160:
            return
        joined = " ".join(clean_texts[i] for i in run_indices)
        filler_hits = sum(len(pat.findall(joined)) for pat in _GENERIC_FILLER_PATTERNS)
        filler_rate = 100.0 * filler_hits / total_words
        if filler_hits >= 5 and filler_rate >= 2.5:
            first_unit = sentences[run_indices[0]]
            findings.append(
                GateFinding(
                    code="stylometry-unsourced-filler",
                    severity="advisory",
                    gate_group="stylometry",
                    section_id=section.section_id,
                    sentence_id=first_unit.sentence_id,
                    message=(
                        f"Contiguous {total_words}-word analytical stretch has zero citations and "
                        f"elevated generic filler ({filler_hits} generic cues, {filler_rate:.1f}%)."
                    ),
                    excerpt=first_unit.text[:180],
                    remediation="Tighten generalities and anchor claims to specific opened sources (@S#).",
                )
            )

    for idx, unit in enumerate(sentences):
        has_citation = bool(unit.locked_citations) or bool(extract_citation_anchors(unit.text))
        if not has_citation and unit.origin != "quote":
            run_indices.append(idx)
        else:
            _flush_run()
            run_indices = []
    _flush_run()
    return findings


def audit_stylometry(
    manuscript: ManuscriptIR,
    profile: StylometricProfile,
    *,
    window_words: int = 180,
) -> list[GateFinding]:
    """Run sliding-window stylometry & anti-RLHF cluster checks across a ManuscriptIR."""
    if isinstance(window_words, bool) or not isinstance(window_words, int) or window_words < 40:
        raise ValueError(f"window_words must be an int >= 40, got {window_words!r}")

    findings: list[GateFinding] = []
    for section in manuscript.sections:
        sentences = _section_sentences(section)
        if not sentences:
            continue
        clean_texts = [
            " ".join(u.text.split())
            if ('"' not in u.text and "\u201c" not in u.text and "@S" not in u.text)
            else _clean_prose_for_metrics(u.text)
            for u in sentences
        ]
        words_per_sent = [_tokenize_words(t) for t in clean_texts]
        word_counts = [len(w) for w in words_per_sent]
        cleaned_words_by_id = {
            id(u): (c, w) for u, c, w in zip(sentences, clean_texts, words_per_sent, strict=True)
        }

        findings.extend(
            _audit_nominalization_clusters(
                section,
                sentences,
                clean_texts,
                words_per_sent,
                profile,
                window_words,
                word_counts=word_counts,
            )
        )
        findings.extend(
            _audit_uniform_cadence(
                section, sentences, words_per_sent, profile, word_counts=word_counts
            )
        )
        findings.extend(
            _audit_rlhf_crutches(
                section,
                sentences,
                clean_texts,
                words_per_sent,
                window_words,
                word_counts=word_counts,
            )
        )
        findings.extend(_audit_opener_symmetry(section, cleaned_words_by_id))
        findings.extend(_audit_unsourced_filler(section, sentences, clean_texts, words_per_sent))
        findings.extend(_audit_wordy_constructions(section, sentences, clean_texts))
        findings.extend(_audit_meta_signposting(section, sentences, clean_texts))
        findings.extend(_audit_long_wall_paragraph(section, cleaned_words_by_id))
        findings.extend(_audit_passive_cluster(section, cleaned_words_by_id))

    return findings


def top_polish_highlights(
    findings: Sequence[GateFinding],
    *,
    limit: int = 5,
) -> list[GateFinding]:
    """Rank and return up to `limit` highest-impact findings for optional 2-minute student polish."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError(f"limit must be a non-negative int, got {limit!r}")
    if limit == 0 or not findings:
        return []

    seen: set[tuple[str | None, str | None, str]] = set()
    unique: list[tuple[int, int, GateFinding]] = []
    for idx, finding in enumerate(findings):
        key = (finding.section_id, finding.sentence_id, finding.code)
        if key in seen:
            continue
        seen.add(key)
        sev_bonus = 1000 if finding.severity == "blocker" else 0
        score = sev_bonus + _POLISH_PRIORITY.get(finding.code, 50)
        unique.append((score, idx, finding))

    unique.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in unique[:limit]]


def _content_stems(text: str) -> set[str]:
    cleaned = _clean_prose_for_metrics(text).lower()
    return {w[:5] for w in _tokenize_words(cleaned) if len(w) >= 4 and w not in _STOPWORDS}


def _normalized_words(text: str) -> set[str]:
    cleaned = _clean_prose_for_metrics(text).lower()
    return set(_tokenize_words(cleaned))


def _count_rlhf_hits(text: str) -> int:
    hits = len(_match_rlhf_rules(text))
    if ("not" in text or "Not" in text or "NOT" in text) and _NOT_X_BUT_Y_RE.search(text):
        hits += 1
    if ("—" in text or "--" in text) and len(_EM_DASH_RE.findall(text)) >= 2:
        hits += 1
    return hits


def audit_student_voice_preservation(
    manuscript: ManuscriptIR,
    profile: StylometricProfile,
) -> list[GateFinding]:
    """Verify student seed notes were preserved without register inflation or silent overwrite."""
    findings: list[GateFinding] = []
    sections_by_id = {sec.section_id: sec for sec in manuscript.sections}
    sec_stems_cache: dict[str, set[str]] = {}
    sec_cids_cache: dict[str, set[str]] = {}
    stopwords = _STOPWORDS

    all_units: list[SentenceUnit] | None = None
    all_cids: set[str] | None = None
    all_stems: set[str] | None = None

    # 1. Seed-note coverage (citations & content terms) and complete-sentence overwrite checks.
    for seed in manuscript.seed_notes:
        is_general = seed.section_id.strip().casefold() in {"general", "unassigned"}
        section = sections_by_id.get(seed.section_id)
        if section is None and not is_general:
            findings.append(
                GateFinding(
                    code="voice-seed-dropped",
                    severity="blocker",
                    gate_group="preservation",
                    section_id=seed.section_id,
                    message=(
                        f"Student seed note {seed.note_id} targets missing section {seed.section_id!r}."
                    ),
                    excerpt=seed.raw_text[:180],
                    remediation="Restore the section and preserve the student's argument point and citations.",
                )
            )
            continue

        if is_general:
            if all_units is None:
                all_units = [u for sec in manuscript.sections for u in _section_sentences(sec)]
                all_cids = set()
                for unit in all_units:
                    for anchor in unit.locked_citations:
                        all_cids.add(anchor.source_id)
                    if "@S" in unit.text:
                        for anchor in extract_citation_anchors(unit.text):
                            all_cids.add(anchor.source_id)
                all_stems = {
                    stem
                    for unit in all_units
                    for stem in _content_stems(unit.text)
                    if stem not in stopwords
                }
            sec_units = all_units
            sec_cids = all_cids or set()
            target_sec_id = seed.section_id
            sec_stems_override = all_stems
        else:
            if section is None:
                continue
            sec_units = _section_sentences(section)
            sec_cids_cached = sec_cids_cache.get(section.section_id)
            if sec_cids_cached is None:
                sec_cids_cached = set()
                for unit in sec_units:
                    for anchor in unit.locked_citations:
                        sec_cids_cached.add(anchor.source_id)
                    if "@S" in unit.text:
                        for anchor in extract_citation_anchors(unit.text):
                            sec_cids_cached.add(anchor.source_id)
                sec_cids_cache[section.section_id] = sec_cids_cached
            sec_cids = sec_cids_cached
            target_sec_id = section.section_id
            sec_stems_override = None

        missing_cids = [cid for cid in seed.citation_ids if cid not in sec_cids]
        if missing_cids:
            findings.append(
                GateFinding(
                    code="voice-seed-dropped",
                    severity="blocker",
                    gate_group="preservation",
                    section_id=target_sec_id,
                    message=(
                        f"Student seed note {seed.note_id} required citation(s) "
                        f"{', '.join(missing_cids)} were dropped from section {target_sec_id}."
                    ),
                    excerpt=seed.raw_text[:180],
                    remediation="Restore every student-selected @S# citation in this section.",
                )
            )

        linked = [u for u in sec_units if u.source_note_id == seed.note_id]

        seed_stems = _content_stems(seed.raw_text)
        if sec_stems_override is not None:
            sec_stems = sec_stems_override
        else:
            cached_stems = sec_stems_cache.get(target_sec_id)
            if cached_stems is None:
                sec_clean_parts = [
                    " ".join(unit.text.split())
                    if (
                        '"' not in unit.text and "\u201c" not in unit.text and "@S" not in unit.text
                    )
                    else _clean_prose_for_metrics(unit.text)
                    for unit in sec_units
                ]
                sec_blob = "\x00".join(sec_clean_parts).lower()
                cached_stems = {
                    w[:5] for w in _WORD_RE.findall(sec_blob) if len(w) >= 4 and w not in stopwords
                }
                sec_stems_cache[target_sec_id] = cached_stems
            sec_stems = cached_stems

        content_dropped = False
        if len(seed_stems) >= 2 and not (seed.kind == "complete_sentence" and linked):
            retention = len(seed_stems & sec_stems) / len(seed_stems)
            if retention < 0.4:
                content_dropped = True
                findings.append(
                    GateFinding(
                        code="voice-seed-dropped",
                        severity="blocker",
                        gate_group="preservation",
                        section_id=target_sec_id,
                        message=(
                            f"Student seed note {seed.note_id} content was largely dropped "
                            f"(only {retention * 100:.0f}% key term retention)."
                        ),
                        excerpt=seed.raw_text[:180],
                        remediation="Include the student's core point and concrete examples in plain wording.",
                    )
                )

        # Complete-sentence overwrite check.
        if seed.kind == "complete_sentence" and not content_dropped and sec_units:
            candidates = linked if linked else sec_units
            seed_words = _normalized_words(seed.raw_text)
            best_sim = 0.0
            best_unit = candidates[0]
            for unit in candidates:
                u_words = _normalized_words(unit.text)
                union = seed_words | u_words
                sim = (len(seed_words & u_words) / len(union)) if union else 0.0
                if sim > best_sim:
                    best_sim = sim
                    best_unit = unit
            if best_sim < 0.6:
                findings.append(
                    GateFinding(
                        code="voice-complete-overwritten",
                        severity="advisory",
                        gate_group="preservation",
                        section_id=target_sec_id,
                        sentence_id=best_unit.sentence_id,
                        message=(
                            f"Already-complete student sentence {seed.note_id} was heavily "
                            f"rewritten (word similarity {best_sim * 100:.0f}% < 60%)."
                        ),
                        excerpt=best_unit.text[:180],
                        remediation="Keep complete student sentences intact unless factual or citation fixes are required.",
                    )
                )

    # 2. Sentence-level register inflation & complete-sentence overwrite checks.
    for section in manuscript.sections:
        for para in section.paragraphs:
            for unit in para:
                if (
                    unit.origin == "quote"
                    or not unit.source_note_text
                    or not unit.source_note_text.strip()
                ):
                    continue

                raw_clean = _clean_prose_for_metrics(unit.source_note_text)
                draft_clean = _clean_prose_for_metrics(unit.text)
                raw_words = _tokenize_words(raw_clean)
                draft_words = _tokenize_words(draft_clean)
                if not raw_words or not draft_words:
                    continue

                raw_nom_count = sum(1 for w in raw_words if _is_nominalization(w))
                draft_nom_count = sum(1 for w in draft_words if _is_nominalization(w))
                raw_nom_rate = 100.0 * raw_nom_count / len(raw_words)
                draft_nom_rate = 100.0 * draft_nom_count / len(draft_words)

                raw_long_count = sum(1 for w in raw_words if len(w) >= 10)
                draft_long_count = sum(1 for w in draft_words if len(w) >= 10)
                raw_long_rate = 100.0 * raw_long_count / len(raw_words)
                draft_long_rate = 100.0 * draft_long_count / len(draft_words)

                raw_rlhf = _count_rlhf_hits(raw_clean)
                draft_rlhf = _count_rlhf_hits(draft_clean)

                nom_spike = draft_nom_count >= 2 and draft_nom_rate >= max(
                    raw_nom_rate + 8.0, profile.nominalization_rate + 6.0, 10.0
                )
                long_spike = draft_long_count >= 3 and draft_long_rate >= max(
                    raw_long_rate + 12.0, profile.long_word_rate + 10.0, 18.0
                )
                combined_spike = (
                    draft_long_count >= 2
                    and draft_nom_count >= 1
                    and draft_nom_rate > raw_nom_rate + 5.0
                    and draft_long_rate > raw_long_rate + 8.0
                    and draft_long_rate > profile.long_word_rate + 5.0
                )
                crutch_injection = draft_rlhf > raw_rlhf and (
                    draft_nom_rate > raw_nom_rate + 3.0 or draft_long_rate > raw_long_rate + 5.0
                )
                repaired_balloon = unit.origin == "student_repaired" and len(draft_words) > max(
                    int(len(raw_words) * 1.8), int(profile.sentence_len_mean * 1.6), 28
                )

                if (
                    nom_spike
                    or long_spike
                    or combined_spike
                    or crutch_injection
                    or repaired_balloon
                ):
                    findings.append(
                        GateFinding(
                            code="voice-register-inflation",
                            severity="advisory",
                            gate_group="preservation",
                            section_id=section.section_id,
                            sentence_id=unit.sentence_id,
                            message=(
                                f"Student note register inflated during {unit.origin} "
                                f"(nominalizations {raw_nom_rate:.1f}% -> {draft_nom_rate:.1f}%, "
                                f"long words {raw_long_rate:.1f}% -> {draft_long_rate:.1f}%)."
                            ),
                            excerpt=unit.text[:180],
                            remediation="Use minimal grammar repair or plain expansion matching the student's vocabulary ceiling.",
                        )
                    )

                if unit.origin == "student_complete" and not any(
                    s.note_id == unit.source_note_id and s.kind == "complete_sentence"
                    for s in manuscript.seed_notes
                ):
                    r_set = set(w.lower() for w in raw_words)
                    d_set = set(w.lower() for w in draft_words)
                    union = r_set | d_set
                    sim = (len(r_set & d_set) / len(union)) if union else 0.0
                    if sim < 0.6:
                        findings.append(
                            GateFinding(
                                code="voice-complete-overwritten",
                                severity="advisory",
                                gate_group="preservation",
                                section_id=section.section_id,
                                sentence_id=unit.sentence_id,
                                message=(
                                    f"Complete student sentence was heavily rewritten "
                                    f"(word similarity {sim * 100:.0f}% < 60%)."
                                ),
                                excerpt=unit.text[:180],
                                remediation="Restore the student's original phrasing with minimal surgical edits only.",
                            )
                        )

    return findings
