"""Static English verb, nominalization, and rough-grammar lexicons for stylometry cleaning."""

from __future__ import annotations

import re
from typing import Final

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
    "is are was were be been being am have has had do does did can cannot could will would shall "
    "should may might must make makes made show shows showed shown argue argues argued find finds "
    "found suggest suggests suggested cause causes caused pay pays paid afford affords need needs "
    "needed use uses used increase increases increased reduce reduces reduced fail fails failed "
    "delay delays delayed fell fall falls rise rises rose help helps helped create creates created "
    "affect affects affected lead leads led remain remains remained depend depends depended face "
    "faces faced grow grows grew lack lacks lacked hit hits improve improves improved explain "
    "explains explained compare compares compared raise raises raised cut cuts push pushes pushed "
    "keep keeps kept take takes took give gives gave see sees saw go goes went come comes came say "
    "says said think thinks thought save saves provide provides rely relies control penalise "
    "penalises penalize penalizes spend spends spent drive drives drove live lives know knows knew "
    "feel feels felt want wants try tries allow allows enable enables prevent prevents protect "
    "protects require requires involve involves include includes contain contains exist exists "
    "occur occurs happen happens begin begins began continue continues reach reaches lose loses "
    "lost buy buys bought sell sells sold bring brings brought leave leaves left ask asks tell "
    "tells told write writes wrote read reads learn learns teach teaches taught observe observes "
    "highlight highlights demonstrate demonstrates indicate indicates reveal reveals confirm "
    "confirms prove proves prefer prefers choose chooses chose decide decides build builds built "
    "develop develops implement implements adopt adopts apply applies enforce enforces regulate "
    "regulates restrict restricts invest invests lower lowers boost boosts harm harms hurt hurts "
    "encourage encourages discourage discourages carry carries wait waits arrive arrives travel "
    "travels commute commutes accept accepts struggle struggles suffer suffers matter matters "
    "weigh weighs combine combines connect connects produce produces deliver delivers serve serves "
    "treat treats monitor monitors manage manages follow follows become becomes became seem seems "
    "appear appears stay stays stand stands stood win wins won beat beats miss misses meet meets "
    "met join joins open opens close closes address addresses solve solves tackle tackles avoid "
    "avoids warn warns expect expects hope hopes believe believes assume assumes agree agrees "
    "disagree disagrees differ differs vary varies reflect reflects represent represents describe "
    "describes define defines identify identifies examine examines evaluate evaluates assess "
    "assesses discuss discusses explore explores consider considers promote promotes strengthen "
    "strengthens weaken weakens expand expands shrink shrinks shrank exceed exceeds outperform "
    "outperforms undermine undermines threaten threatens restore restores preserve preserves "
    "sustain sustains maintain maintains replace replaces remove removes add adds collect collects "
    "gather gathers publish publishes supply supplies fund cover covers limit measure measures "
    "track handle handles plant plants clean cleans store stores ship ships split splits share "
    "shift check receive receives offer drop form shape fill fills adapt adapts adjust adjusts "
    "spread spreads merge merges divide divides operate operates aid aids assist assists train "
    "trains inform informs advise advises resolve resolves ease eases curb curbs cap shield "
    "shields defend defends alert alerts".split()
)

VERB_SUFFIXES: Final[tuple[str, ...]] = ("ise", "ises", "ize", "izes", "ify", "ifies")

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
    "station stations nation nations section sections question questions moment moments evidence "
    "science sciences mention mentions action actions business comment comments student students "
    "parent parents payment payments document documents element elements patient patients "
    "difference differences sentence sentences reference references experience experiences "
    "community communities university universities majority minority quality capacity security "
    "authority government governments department departments environment agreement treatment "
    "management development population populations condition conditions position positions "
    "situation situations information education attention decision decisions distance distances "
    "instance instances presence absence audience audiences balance balances insurance facility "
    "facilities activity activities priority priorities severity equipment emission emissions "
    "inflation unemployment employment investment investments regulation regulations institution "
    "institutions governance competition production consumption recession recessions taxation "
    "legislation election elections pollution congestion nutrition tuition edition editions "
    "migration retirement equality inequality society societies property properties opportunity "
    "opportunities electricity responsibility responsibilities organisation organisations "
    "organization organizations association associations corporation corporations foundation "
    "foundations commission commissions instrument instruments experiment experiments argument "
    "arguments statement statements assessment assessments improvement improvements requirement "
    "requirements settlement settlements movement movements solution solutions protection "
    "direction directions connection connections collection collections selection intention "
    "intentions emotion emotions location locations operation operations relation relations "
    "tradition traditions religion religions opinion opinions session sessions mission missions "
    "version versions division divisions vision provision provisions television discussion "
    "discussions expression expressions impression depression profession professions permission "
    "admission expansion extension dimension dimensions tension tensions confidence influence "
    "consequence consequences preference preferences performance importance assistance resistance "
    "substance circumstance circumstances finance allowance attendance appearance relevance "
    "violence silence patience independence intelligence excellence illness illnesses weakness "
    "weaknesses fitness awareness fairness happiness darkness witness witnesses".split()
)
