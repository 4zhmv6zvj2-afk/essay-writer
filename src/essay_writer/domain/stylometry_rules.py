"""Static stylometry rule tables, lexicons, and regex constants."""

from __future__ import annotations

import re
from typing import Final, NamedTuple

NARRATIVE_CITE_COUNT_RE: Final[re.Pattern[str]] = re.compile(r"@S[1-9][0-9]*+(?![0-9０-９])")
PAREN_YEAR_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\([A-Z][A-Za-z'\-]{1,30}(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}[a-z]?\)"
)
INTEGRAL_YEAR_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Z][A-Za-z'\-]{1,30}(?:\s+et\s+al\.)?\s+\((?:19|20)\d{2}[a-z]?\)"
)
PASSIVE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:is|are|was|were|be|been|being)\s+(?:[a-z]{2,18}ly\s+)?"
    r"(?:[a-z]{3,20}ed|shown|found|seen|given|taken|made|built|known|drawn|held|led|"
    r"written|driven|chosen|broken|done|kept|left|meant|paid|sent|spent|told|understood)\b",
    re.IGNORECASE,
)

SUBORDINATORS: Final[frozenset[str]] = frozenset(
    "although because whereas while unless though since whenever wherever whether which whose "
    "whom that".split()
)

DISCOURSE_MARKERS: Final[tuple[re.Pattern[str], ...]] = (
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
RLHF_CRUTCH_RULES: Final[tuple[tuple[str, re.Pattern[str], int], ...]] = (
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

RLHF_CRUTCH_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (label, pat) for label, pat, _ in RLHF_CRUTCH_RULES
)

MILD_DISCOURSE_TRANSITIONS: Final[frozenset[str]] = frozenset(
    {"Furthermore", "Moreover", "In conclusion"}
)

RLHF_CRUTCH_ANY_RE: Final[re.Pattern[str]] = re.compile(
    "|".join(f"(?:{pat.pattern})" for _, pat in RLHF_CRUTCH_PATTERNS),
    re.IGNORECASE,
)
NOT_X_BUT_Y_RE: Final[re.Pattern[str]] = re.compile(
    r"\bnot only\b[^.\n]{1,120}\bbut also\b|"
    r"\bnot\s+(?:just|merely|simply)\b[^.\n]{1,80},\s*but\b",
    re.IGNORECASE,
)
EM_DASH_RE: Final[re.Pattern[str]] = re.compile(r"—|--")

FORMULAIC_OPENERS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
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

NON_ANALYTICAL_HEADINGS: Final[tuple[str, ...]] = (
    "introduction",
    "conclusion",
    "concluding",
    "abstract",
    "executive summary",
    "summary",
    "reflection",
    "reflective",
    "overview",
    "closing",
    "final remarks",
    "final thoughts",
    "final assessment",
    "diary",
    "journal",
    "placement log",
)
DIARY_ENTRY_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:week|day|entry|session)\s+\d+\b",
    re.IGNORECASE,
)
CONCLUSION_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:conclusion|conclusions|concluding|summary|closing|"
    r"final\s+(?:remarks|thoughts|summary|assessment|synthesis|judgement|judgment))\b",
    re.IGNORECASE,
)
AI_DRAFTED_ORIGINS: Final[frozenset[str]] = frozenset({"assistant", "student_expanded"})

METHODS_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:methods?|methodolog(?:y|ical)|research\s+design|materials\s+and\s+methods)\b",
    re.IGNORECASE,
)

# Narrow syntactic-padding list (strictly disjoint from GENERIC_FILLER_PATTERNS).
WORDY_CONSTRUCTION_RE: Final[re.Pattern[str]] = re.compile(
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

META_SIGNPOST_RE: Final[re.Pattern[str]] = re.compile(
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

MAX_AI_PARAGRAPH_WORDS: Final[int] = 225
MAX_AI_SENTENCE_WORDS: Final[int] = 40
MIN_WORDY_CONSTRUCTIONS_PER_SECTION: Final[int] = 3
MIN_PASSIVE_CLUSTER_LEN: Final[int] = 4

TRUE_CLAUSE_SUBORDINATORS: Final[frozenset[str]] = frozenset(
    "although because whereas while unless though whenever wherever whether which whose whom "
    "whereby provided notwithstanding".split()
)
MIN_CLAUSE_OVERLOAD_WORDS: Final[int] = 28
MIN_CLAUSE_OVERLOAD_COMMA_WORDS: Final[int] = 34
MIN_DENSE_DRIFT_SENTENCES: Final[int] = 4
MIN_DENSE_DRIFT_WORDS: Final[int] = 90

GENERIC_FILLER_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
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

STOPWORDS: Final[frozenset[str]] = frozenset(
    "about after again against also been before being between both could does from have into "
    "more most much only other over same should some such than that their them then there these "
    "they this those through under very were what when where which while with would".split()
)

POLISH_PRIORITY: Final[dict[str, int]] = {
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
    "stylometry-dense-prose-drift": 46,
    "stylometry-clause-overload": 44,
}


class StylometricBaselineMetrics(NamedTuple):
    sentence_len_mean: float
    sentence_len_std: float
    clause_depth_mean: float
    nominalization_rate: float
    discourse_marker_rate: float
    passive_voice_ratio: float
    integral_citation_ratio: float
    long_word_rate: float


LEGACY_STANDARD_METRICS: Final[StylometricBaselineMetrics] = StylometricBaselineMetrics(
    sentence_len_mean=19.5,
    sentence_len_std=6.8,
    clause_depth_mean=1.8,
    nominalization_rate=5.5,
    discourse_marker_rate=28.0,
    passive_voice_ratio=0.22,
    integral_citation_ratio=0.4,
    long_word_rate=9.0,
)
STANDARD_PROFILE_METRICS: Final[StylometricBaselineMetrics] = StylometricBaselineMetrics(
    sentence_len_mean=17.5,
    sentence_len_std=7.0,
    clause_depth_mean=1.5,
    nominalization_rate=4.2,
    discourse_marker_rate=22.0,
    passive_voice_ratio=0.16,
    integral_citation_ratio=0.4,
    long_word_rate=7.5,
)
