"""Pure, zero-I/O deterministic mechanical consistency audit & trim verification.

Checks prose outside direct quotations and citation markers for:
1. Mixed UK/US academic spelling (``consistency-spelling-mixed``).
2. Inconsistent hyphenation of two-word compounds (``consistency-hyphenation-mixed``).
3. Undefined uppercase acronyms (``consistency-undefined-acronym``).

Also provides ``check_citation_safe_trim`` to verify that word-limit trimming
preserves every ``@S#`` citation anchor and every direct quotation verbatim.

All manuscript checks emit ``severity="advisory"`` findings only (never blockers).
All regexes are linear-time and ReDoS-safe.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Any, Final

from essay_writer.domain.ir import GateFinding, ManuscriptIR
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    normalize_quote_text,
    strip_citation_markers,
)

# Canonical word counter matching citations/textutil.py (kept local so domain/ stays zero-sibling-import).
_COUNT_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_ALPHA_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+")

# Hyphenated two-word compound (strictly bounded lengths, linear scan, no backtracking).
_HYPHEN_COMPOUND_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z][a-z]{1,19})-([a-z]{2,20})(?![A-Za-z0-9-])"
)
# Adjacent prose word token for linear open-compound pairing (only matches when separated by spaces).
_SPACE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z][a-z]{1,19})(?![A-Za-z0-9-])"
)
_HORIZONTAL_SPACES_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]+$")

# Acronym tokens: uppercase 2-6 letters with optional plural/possessive suffix, outside alphanumeric/marker runs.
_HAS_TWO_UPPER_RE: Final[re.Pattern[str]] = re.compile(r"[A-Z]{2}")
_ACRONYM_DEF_GATE_RE: Final[re.Pattern[str]] = re.compile(
    r"[(:—–]| - |\b(?:hereafter|abbreviated|known\s+as|referred\s+to\s+as|shortened\s+to|"
    r"short\s+for|stands\s+for|standing\s+for|termed|denoted|meaning)\b",
    re.IGNORECASE,
)
_ACRONYM_USE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})(?:'s|’s|s)?(?![A-Za-z0-9])"
)
_ACRONYM_PAREN_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*(?:(?:hereafter(?:\s+referred\s+to\s+as)?|or|also(?:\s+known\s+as)?|known\s+as|abbreviated(?:\s+as)?|shortened\s+to|referred\s+to\s+as)\s+)?(?:the\s+)?['‘\"]?([A-Z]{2,6})['’\"]?s?(?:\s*[,;][^)\n]{0,80})?\s*\)"
)
_ACRONYM_EXPLICIT_PAREN_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\(\s*(?:hereafter|abbreviated|shortened\s+to|known\s+as|referred\s+to\s+as|also\s+known\s+as)\b",
    re.IGNORECASE,
)
_ACRONYM_PAREN_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})s?\s*\(\s*(?:(?:short\s+for|standing\s+for|meaning)\s+)?([^()\n]{3,140})\s*\)"
)
# Pattern C: "ACRONYM: Full Name" or "Full Name: ACRONYM" (verified against expansion letters).
_ACRONYM_COLON_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})s?\s*:\s*([A-Za-z][^\n.;!?()]{3,140})"
)
_ACRONYM_COLON_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z][A-Za-z'’\s\-/&]{3,120})\s*:\s*['‘]?([A-Z]{2,6})['’]?s?(?=$|[\s.,;!?])"
)
# Pattern D: Dash/em-dash/en-dash appositives "Full Name — ACRONYM —" / "ACRONYM — Full Name".
_ACRONYM_DASH_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])(?:—|–|(?<=\s)-)\s*['‘]?([A-Z]{2,6})['’]?s?(?![A-Za-z0-9])(?:\s*(?:—|–|-(?=\s|$)|[,.;:]))?"
)
_ACRONYM_DASH_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})s?\s*(?:—|–|-(?=\s))\s*(?:(?i:the|a|an)\s+)?([A-Za-z][^\n.;!?()]{3,140})"
)
# Pattern E: Explicit verbal acronym cues vs. appositives verified by expansion letters.
_ACRONYM_EXPLICIT_VERBAL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)(?i:(?:hereafter(?:\s+referred\s+to\s+as)?|abbreviated(?:\s+as)?|shortened\s+to)\s+(?:the\s+)?)['‘]?([A-Z]{2,6})['’]?s?(?![A-Za-z0-9])"
)
_ACRONYM_APPOSITIVE_VERBAL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)(?i:(?:(?:also\s+)?known\s+as|referred\s+to\s+as|termed|denoted)\s+(?:the\s+)?)['‘]?([A-Z]{2,6})['’]?s?(?![A-Za-z0-9])"
)
_ACRONYM_VERBAL_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})s?,?\s+(?i:(?:short\s+for|(?:which\s+)?stands\s+for|standing\s+for|meaning)\s+(?:the\s+)?)([A-Za-z][^\n.;!?()]{3,140})"
)
_NON_DEF_PARENS_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:see|cf|eg|ie|compare|adapted|cited|quoted|source|for\s+example|for\s+instance|"
    r"such\s+as|including|namely|as|discussed|noted|described|shown|used|founded|"
    r"established|created|introduced|table|figure|fig|section|sec|chapter|part|page|pp)\b",
    re.IGNORECASE,
)
# Valid 2-6 character uppercase Roman numerals (e.g., II, III, IV, VI, VIII, XII, XIV, XX).
_ROMAN_NUMERAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?=[IVXLCDM]{2,6}$)M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$"
)
_NUMBER_BEFORE_RE: Final[re.Pattern[str]] = re.compile(r"(?:\d|[£$€¥₹])\s*$")
_NUMBER_AFTER_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:\d|[£$€¥₹])")
_NUMERIC_AMOUNT_BEFORE_RE: Final[re.Pattern[str]] = re.compile(r"\d(?:[.,]\d+)?[kKmMbBtT]?\s*$")
_YEAR_BEFORE_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s(,;:])(?:1[6-9]\d{2}|20\d{2})\s+$")
_EXPANSION_CONNECTORS: Final[frozenset[str]] = frozenset(
    "a an and as at by de del der des du for from in la le les of on or the to van von with".split()
)
_NUMERIC_UNIT_OR_CURRENCY_CODES: Final[frozenset[str]] = frozenset(
    "AED ALL ARS AUD BDT BGN BHD BPM BRL CAD CHF CLP CM COP CUP CZK DB DKK EGP GB GHZ GW GWH "
    "HKD HUF HZ IDR ILS INR ISK JOD KB KES KG KHZ KM KPH KRW KW KWD KWH LKR MB MG MHZ ML MM "
    "MPH MW MWH MXN MYR NGN NOK NZD OMR PB PEN PHP PKR PLN PPB PPM PSI QAR RON RPM RUB SAR SEK "
    "SGD TB THB TOP TRY TWD UAH VND ZAR".split()
)


def _build_ise_ize_pairs(
    stems_with_isation: tuple[str, ...],
    stems_verb_only: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for stem in stems_with_isation:
        for uk_suf, us_suf in (
            ("ise", "ize"),
            ("ises", "izes"),
            ("ised", "ized"),
            ("ising", "izing"),
            ("iser", "izer"),
            ("isers", "izers"),
            ("isable", "izable"),
            ("isation", "ization"),
            ("isations", "izations"),
        ):
            pairs.append((stem + uk_suf, stem + us_suf))
    for stem in stems_verb_only:
        for uk_suf, us_suf in (
            ("ise", "ize"),
            ("ises", "izes"),
            ("ised", "ized"),
            ("ising", "izing"),
        ):
            pairs.append((stem + uk_suf, stem + us_suf))
    return tuple(pairs)


def _build_double_l_pairs(
    stems: tuple[str, ...],
    agent_or_stems: tuple[str, ...] = (),
) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for stem in stems:
        for uk_suf, us_suf in (
            ("led", "ed"),
            ("ling", "ing"),
            ("ler", "er"),
            ("lers", "ers"),
        ):
            pairs.append((stem + uk_suf, stem + us_suf))
    for stem in agent_or_stems:
        pairs.append((stem + "lor", stem + "or"))
        pairs.append((stem + "lors", stem + "ors"))
    return tuple(pairs)


_ISE_IZE_STEMS_WITH_ISATION: Final[tuple[str, ...]] = (
    "author",
    "bureaucrat",
    "capital",
    "categor",
    "central",
    "character",
    "colon",
    "commercial",
    "conceptual",
    "contextual",
    "decentral",
    "decolon",
    "democrat",
    "destabil",
    "digit",
    "digital",
    "econom",
    "equal",
    "familiar",
    "final",
    "formal",
    "general",
    "global",
    "harmon",
    "hospital",
    "human",
    "ideal",
    "immun",
    "industrial",
    "initial",
    "institutional",
    "internal",
    "item",
    "legal",
    "legitim",
    "local",
    "marginal",
    "material",
    "maxim",
    "mechan",
    "memor",
    "minim",
    "mischaracter",
    "mobil",
    "modern",
    "monet",
    "monopol",
    "national",
    "neutral",
    "normal",
    "operational",
    "optim",
    "organ",
    "penal",
    "personal",
    "polar",
    "politic",
    "popular",
    "priorit",
    "privat",
    "rational",
    "real",
    "reorgan",
    "revital",
    "sanit",
    "social",
    "special",
    "stabil",
    "standard",
    "subsid",
    "summar",
    "symbol",
    "synchron",
    "systemat",
    "theor",
    "underutil",
    "urban",
    "util",
    "verbal",
    "victim",
    "visual",
)

_ISE_IZE_STEMS_VERB_ONLY: Final[tuple[str, ...]] = (
    "apolog",
    "critic",
    "emphas",
    "hypothes",
    "incentiv",
    "overemphas",
    "public",
    "recogn",
    "regular",
    "revolution",
    "scrutin",
    "sympath",
    "synthes",
)

_DOUBLE_L_STEMS: Final[tuple[str, ...]] = (
    "cancel",
    "channel",
    "dial",
    "duel",
    "enamel",
    "equal",
    "fuel",
    "funnel",
    "imperil",
    "initial",
    "jewel",
    "label",
    "level",
    "marshal",
    "marvel",
    "model",
    "panel",
    "parcel",
    "pedal",
    "pencil",
    "pummel",
    "quarrel",
    "revel",
    "rival",
    "shovel",
    "signal",
    "snorkel",
    "spiral",
    "total",
    "towel",
    "travel",
    "tunnel",
    "unravel",
)

# Curated unambiguous academic UK / US spelling pairs (excludes UK noun/verb homophones like
# licence/license and shared plural nouns like analyses).
_UK_US_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    *_build_ise_ize_pairs(_ISE_IZE_STEMS_WITH_ISATION, _ISE_IZE_STEMS_VERB_ONLY),
    *_build_double_l_pairs(_DOUBLE_L_STEMS),
    ("counselled", "counseled"),
    ("counselling", "counseling"),
    ("counsellor", "counselor"),
    ("counsellors", "counselors"),
    # -yse / -yze (note: "-yses" is standard US plural of "-ysis", so excluded from UK-only)
    ("analyse", "analyze"),
    ("analysed", "analyzed"),
    ("analysing", "analyzing"),
    ("analyser", "analyzer"),
    ("analysers", "analyzers"),
    ("paralyse", "paralyze"),
    ("paralysed", "paralyzed"),
    ("paralysing", "paralyzing"),
    ("catalyse", "catalyze"),
    ("catalysed", "catalyzed"),
    ("catalysing", "catalyzing"),
    ("hydrolyse", "hydrolyze"),
    ("hydrolysed", "hydrolyzed"),
    ("hydrolysing", "hydrolyzing"),
    # -our / -or
    ("organisational", "organizational"),
    ("recognisable", "recognizable"),
    ("behaviour", "behavior"),
    ("behaviours", "behaviors"),
    ("behavioural", "behavioral"),
    ("behaviourally", "behaviorally"),
    ("colour", "color"),
    ("colours", "colors"),
    ("coloured", "colored"),
    ("colouring", "coloring"),
    ("favour", "favor"),
    ("favours", "favors"),
    ("favoured", "favored"),
    ("favouring", "favoring"),
    ("favourable", "favorable"),
    ("favourably", "favorably"),
    ("unfavourable", "unfavorable"),
    ("unfavourably", "unfavorably"),
    ("favourite", "favorite"),
    ("favourites", "favorites"),
    ("labour", "labor"),
    ("labours", "labors"),
    ("laboured", "labored"),
    ("labouring", "laboring"),
    ("neighbour", "neighbor"),
    ("neighbours", "neighbors"),
    ("neighbouring", "neighboring"),
    ("neighbourhood", "neighborhood"),
    ("neighbourhoods", "neighborhoods"),
    ("honour", "honor"),
    ("honours", "honors"),
    ("honoured", "honored"),
    ("honouring", "honoring"),
    ("honourable", "honorable"),
    ("rigour", "rigor"),
    ("vigour", "vigor"),
    ("humour", "humor"),
    ("rumour", "rumor"),
    ("rumours", "rumors"),
    ("flavour", "flavor"),
    ("flavours", "flavors"),
    ("harbour", "harbor"),
    ("harbours", "harbors"),
    ("odour", "odor"),
    ("tumour", "tumor"),
    ("tumours", "tumors"),
    ("vapour", "vapor"),
    ("endeavour", "endeavor"),
    ("endeavours", "endeavors"),
    ("endeavoured", "endeavored"),
    ("endeavouring", "endeavoring"),
    ("clamour", "clamor"),
    ("savour", "savor"),
    ("splendour", "splendor"),
    ("valour", "valor"),
    ("candour", "candor"),
    ("demeanour", "demeanor"),
    # -re / -er (excludes bare metre/meter because "meter" is UK for measuring device)
    ("centre", "center"),
    ("centres", "centers"),
    ("centred", "centered"),
    ("centring", "centering"),
    ("theatre", "theater"),
    ("theatres", "theaters"),
    ("fibre", "fiber"),
    ("fibres", "fibers"),
    ("litre", "liter"),
    ("litres", "liters"),
    ("centimetre", "centimeter"),
    ("centimetres", "centimeters"),
    ("kilometre", "kilometer"),
    ("kilometres", "kilometers"),
    ("millimetre", "millimeter"),
    ("millimetres", "millimeters"),
    ("calibre", "caliber"),
    ("spectre", "specter"),
    ("sombre", "somber"),
    ("meagre", "meager"),
    ("lustre", "luster"),
    ("manoeuvre", "maneuver"),
    ("manoeuvres", "maneuvers"),
    ("manoeuvred", "maneuvered"),
    ("manoeuvring", "maneuvering"),
    # -ce / -se nouns
    ("defence", "defense"),
    ("defences", "defenses"),
    ("offence", "offense"),
    ("offences", "offenses"),
    ("pretence", "pretense"),
    # -ogue / -og and programme
    ("programme", "program"),
    ("programmes", "programs"),
    ("catalogue", "catalog"),
    ("catalogues", "catalogs"),
    ("catalogued", "cataloged"),
    ("cataloguing", "cataloging"),
    ("dialogue", "dialog"),
    ("dialogues", "dialogs"),
    ("monologue", "monolog"),
    ("prologue", "prolog"),
    ("epilogue", "epilog"),
    # single-l / double-l base forms
    ("fulfil", "fulfill"),
    ("fulfils", "fulfills"),
    ("fulfilment", "fulfillment"),
    ("enrol", "enroll"),
    ("enrols", "enrolls"),
    ("enrolment", "enrollment"),
    ("instil", "instill"),
    ("instils", "instills"),
    ("distil", "distill"),
    ("distils", "distills"),
    ("instalment", "installment"),
    ("instalments", "installments"),
    ("skilful", "skillful"),
    ("wilful", "willful"),
    ("woollen", "woolen"),
    ("jewellery", "jewelry"),
    ("marvellous", "marvelous"),
    # ae / oe -> e and miscellaneous unambiguous pairs
    ("grey", "gray"),
    ("greys", "grays"),
    ("ageing", "aging"),
    ("cosy", "cozy"),
    ("paediatric", "pediatric"),
    ("paediatrics", "pediatrics"),
    ("paediatrician", "pediatrician"),
    ("anaemia", "anemia"),
    ("anaemic", "anemic"),
    ("anaesthesia", "anesthesia"),
    ("anaesthetic", "anesthetic"),
    ("anaesthetics", "anesthetics"),
    ("haemorrhage", "hemorrhage"),
    ("haemoglobin", "hemoglobin"),
    ("oestrogen", "estrogen"),
    ("archaeology", "archeology"),
    ("archaeological", "archeological"),
    ("encyclopaedia", "encyclopedia"),
    ("orthopaedic", "orthopedic"),
    ("diarrhoea", "diarrhea"),
    ("leukaemia", "leukemia"),
    ("oedema", "edema"),
    ("oesophagus", "esophagus"),
    ("foetus", "fetus"),
    ("sceptic", "skeptic"),
    ("sceptics", "skeptics"),
    ("sceptical", "skeptical"),
    ("sceptically", "skeptically"),
    ("scepticism", "skepticism"),
    ("artefact", "artifact"),
    ("artefacts", "artifacts"),
    ("aluminium", "aluminum"),
    ("plough", "plow"),
    ("ploughed", "plowed"),
    ("ploughing", "plowing"),
    ("mould", "mold"),
    ("moulds", "molds"),
    ("moulded", "molded"),
    ("moulding", "molding"),
    ("smoulder", "smolder"),
    ("smouldered", "smoldered"),
    ("smouldering", "smoldering"),
    ("crystallise", "crystallize"),
    ("crystallised", "crystallized"),
    ("crystallising", "crystallizing"),
)

# Unambiguously UK forms whose counterpart ("practice", "license", "focused") is valid in both UK and US.
_UK_ONLY_WORDS: Final[frozenset[str]] = frozenset(
    {
        "practise",
        "practised",
        "practising",
        "practises",
        "licence",
        "licences",
        "focussed",
        "focussing",
    }
)
_UK_WORDS: Final[frozenset[str]] = frozenset(uk for uk, _ in _UK_US_PAIRS) | _UK_ONLY_WORDS
_US_WORDS: Final[frozenset[str]] = frozenset(us for _, us in _UK_US_PAIRS) | frozenset(
    {"analyzes", "paralyzes", "catalyzes", "hydrolyzes"}
)
_SPELLING_KIND: Final[dict[str, bool]] = {
    **{w: True for w in _UK_WORDS},
    **{w: False for w in _US_WORDS},
}

# Common academic compounds prioritized when summarizing hyphenation inconsistencies.
_CURATED_HYPHEN_COMPOUNDS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("decision", "making"),
        ("long", "term"),
        ("well", "being"),
        ("real", "time"),
        ("open", "source"),
        ("short", "term"),
        ("large", "scale"),
        ("evidence", "based"),
        ("peer", "reviewed"),
        ("self", "reported"),
        ("second", "language"),
        ("high", "quality"),
        ("cost", "effective"),
        ("policy", "making"),
        ("problem", "solving"),
    }
)

UNIVERSAL_ACRONYM_WHITELIST: Final[frozenset[str]] = frozenset(
    "UK US USA EU UN AI IT TV CEO CFO PhD PHD BA MA MSc MSC BSc BSC MBA MD JD PDF URL DOI HTML "
    "CSS API DNA RNA GDP ISBN ISSN COVID HIV AIDS AM PM AD BC BCE CE UTC GMT IQ EQ ID HR PR R&D "
    "Q1 Q2 Q3 Q4 FAQ CV AKA VS CPU GPU RAM SSD HDD USB GPS SQL XML JSON CSV HTTP HTTPS VPN USD "
    "GBP EUR JPY CNY RMB WHO NATO NASA BBC NHS UNESCO UNICEF OECD IMF WTO NGO STEM MP DC".split()
)

_PROPER_NOUN_SPAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Z][a-z]{1,25}(?:(?:\s+(?:of|for|the|and|in|on|to|de|la))?\s+[A-Z][a-z]{1,25})+\b"
)
_INSTITUTIONAL_HEADS: Final[frozenset[str]] = frozenset(
    "organization organisation center centers centre centres department party reserve control "
    "assessment ministry bureau council commission agency institute federation foundation "
    "association authority".split()
)
_COMPUTING_PROGRAM_CONTEXT: Final[frozenset[str]] = frozenset(
    "computer computers software python java javascript typescript rust code coding script "
    "scripts algorithm algorithms binary executable compiler compiled runtime command terminal "
    "application linux windows macos unix database malware computing digital execute compile "
    "debug".split()
)
_NON_ATTRIBUTIVE_FOLLOWERS: Final[frozenset[str]] = frozenset(
    "a an and are as at be because been before being between but by can could did do does during "
    "for from had has have here if in into is it its may might must nor not of often on onto or "
    "our over shall should since so still than that the their them then there these this those "
    "though through to under unless until us was were when where whether which while who whom "
    "whose will with without within beyond around about against toward towards near beside "
    "behind beneath below above along despite except outside inside throughout via per upon "
    "would yet your also although across after among shape shapes reduce reduces improve improves "
    "weaken weakens protect protects remain remains become becomes show shows work works help "
    "helps make makes take takes give gives need needs use uses cause causes lead leads affect "
    "affects depend depends vary varies differ differs create creates allow allows require "
    "requires support supports suggest suggests indicate indicates reveal reveals explain "
    "explains increase increases decrease decreases rise rises fall falls grow grows drop drops "
    "stay stays seem seems appear appears continue continues begin begins end ends occur occurs "
    "exist exists matter matters fail fails receive receives emerge emerges face faces pay pays "
    "spend spends earn earns live lives save saves lose loses gain gains build builds hold holds "
    "keep keeps reach reaches leave leaves bring brings carry carries provide provides rely relies "
    "struggle struggles suffer suffers benefit benefits qualify qualifies apply applies choose "
    "chooses prefer prefers seek seeks expect expects experience experiences report reports find "
    "finds see sees know knows feel feels thrive thrives persist persists prevail prevails decline "
    "declines expand expands shrink shrinks tend tends serve serves produce produces deliver "
    "delivers offer offers lack lacks avoid avoids bear bears absorb absorbs offset offsets "
    "outperform outperforms undermine undermines".split()
)
_PREPOSITIONS: Final[frozenset[str]] = frozenset(
    "with for of on in to from by without under through across at over into between among "
    "during before after".split()
)
_PHRASAL_PARTICLES: Final[frozenset[str]] = frozenset(
    "up out in on off down back over away".split()
)
_DETERMINERS: Final[frozenset[str]] = frozenset(
    "a an the this that these those my our your their its his her".split()
)


def _paired_double_quote_spans(text: str) -> list[tuple[int, int]]:
    """Linear-time scan returning (outer_start, outer_end) spans of paired double quotes."""
    if '"' not in text and "\u201c" not in text:
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    while pos < n:
        q1 = text.find('"', pos)
        while q1 >= 0 and q1 > 0 and text[q1 - 1].isalnum():
            q1 = text.find('"', q1 + 1)
        q2 = text.find("\u201c", pos)
        if q1 < 0:
            if q2 < 0:
                break
            open_pos = q2
            close_ch = "\u201d"
        elif q2 < 0 or q1 < q2:
            open_pos = q1
            close_ch = '"'
        else:
            open_pos = q2
            close_ch = "\u201d"
        close_pos = text.find(close_ch, open_pos + 1)
        if close_pos < 0:
            break
        spans.append((open_pos, close_pos + 1))
        pos = close_pos + 1
    return spans


def _find_closing_quote(text: str, start: int, close_ch: str) -> int:
    pos = start
    n = len(text)
    while pos < n:
        idx = text.find(close_ch, pos)
        if idx < 0:
            return -1
        if close_ch in {"'", "\u2019"} and idx + 1 < n and text[idx + 1].isalpha():
            pos = idx + 1
            continue
        return idx
    return -1


def _strip_quotes_stateful(text: str, open_quote: str | None) -> tuple[str, str | None]:
    """Strip single- and double-quoted spans in O(n), carrying unclosed double-quote state."""
    if open_quote is None and not any(ch in text for ch in ('"', "\u201c", "'", "\u2018")):
        return text, None
    parts: list[str] = []
    pos = 0
    n = len(text)
    if open_quote is not None:
        close_pos = _find_closing_quote(text, 0, open_quote)
        if close_pos < 0:
            return "", open_quote
        parts.append(" ")
        pos = close_pos + 1
        open_quote = None

    quote_pairs = (('"', '"'), ("\u201c", "\u201d"), ("'", "'"), ("\u2018", "\u2019"))
    no_close: set[str] = set()
    next_open: dict[str, int] = {open_ch: -1 for open_ch, _ in quote_pairs}
    for open_ch, _ in quote_pairs:
        idx = text.find(open_ch, pos)
        while idx >= 0 and open_ch in {'"', "'"} and idx > 0 and text[idx - 1].isalnum():
            idx = text.find(open_ch, idx + 1)
        next_open[open_ch] = idx

    while pos < n:
        best_open = -1
        best_close = ""
        for open_ch, close_ch in quote_pairs:
            if close_ch in no_close:
                continue
            idx = next_open[open_ch]
            if 0 <= idx < pos:
                idx = text.find(open_ch, pos)
                while idx >= 0 and open_ch in {'"', "'"} and idx > 0 and text[idx - 1].isalnum():
                    idx = text.find(open_ch, idx + 1)
                next_open[open_ch] = idx
            if idx >= 0 and (best_open < 0 or idx < best_open):
                best_open = idx
                best_close = close_ch
        if best_open < 0:
            parts.append(text[pos:])
            break
        close_pos = _find_closing_quote(text, best_open + 1, best_close)
        if close_pos < 0:
            if best_close in {'"', "\u201d"}:
                parts.append(text[pos:best_open])
                parts.append(" ")
                return "".join(parts), best_close
            no_close.add(best_close)
            parts.append(text[pos : best_open + 1])
            pos = best_open + 1
            continue
        parts.append(text[pos:best_open])
        parts.append(" ")
        pos = close_pos + 1
    return "".join(parts), open_quote


def _extract_paired_quotes(text: str) -> list[str]:
    """Return inner text of each paired straight or curly double-quoted span."""
    quotes: list[str] = []
    for start, end in _paired_double_quote_spans(text):
        inner = text[start + 1 : end - 1].strip()
        if inner:
            quotes.append(inner)
    return quotes


def _strip_direct_quotes(text: str) -> str:
    """Replace paired double- and single-quoted spans with a single space in linear time."""
    stripped, _ = _strip_quotes_stateful(text, None)
    return stripped


def _clean_non_quoted_prose(text: str) -> str:
    """Strip paired direct quotations and @S# citation markers for prose-only checks."""
    return strip_citation_markers(_strip_direct_quotes(text))


def _strip_proper_nouns_for_spelling(text: str, *, title_case_surface: bool = False) -> str:
    if not title_case_surface:
        return _PROPER_NOUN_SPAN_RE.sub(" ", text)

    def _keep_or_drop(match: re.Match[str]) -> str:
        words = {w.lower() for w in _ALPHA_WORD_RE.findall(match.group(0))}
        if words & _INSTITUTIONAL_HEADS:
            return " "
        return match.group(0)

    return _PROPER_NOUN_SPAN_RE.sub(_keep_or_drop, text)


def _audit_mixed_spelling(
    units: Sequence[tuple[str, str, str]],
    *,
    heading_units: Sequence[tuple[str, str, str]] = (),
) -> list[GateFinding]:
    spelling_units: list[tuple[str, str, str]] = [
        (sec_id, sent_id, _strip_proper_nouns_for_spelling(cleaned, title_case_surface=True))
        for sec_id, sent_id, cleaned in heading_units
    ]
    spelling_units.extend(
        (sec_id, sent_id, _strip_proper_nouns_for_spelling(cleaned))
        for sec_id, sent_id, cleaned in units
    )
    combined_text = "\n".join(cleaned for _, _, cleaned in spelling_units)
    all_tokens = set(
        _ALPHA_WORD_RE.findall(combined_text.lower())
        if combined_text.isascii()
        else (m.lower() for m in _ALPHA_WORD_RE.findall(combined_text))
    )
    uk_in_doc = all_tokens & _UK_WORDS
    us_in_doc = all_tokens & _US_WORDS
    if not uk_in_doc or not us_in_doc:
        return []

    target_words = uk_in_doc | us_in_doc
    uk_hits: list[str] = []
    uk_seen: set[str] = set()
    us_hits: list[str] = []
    us_seen: set[str] = set()
    first_uk_loc: tuple[int, str, str] | None = None
    first_us_loc: tuple[int, str, str] | None = None
    spelling_kind = _SPELLING_KIND

    for idx, (section_id, sentence_id, cleaned) in enumerate(spelling_units):
        lowered = cleaned.lower()
        if not any(w in lowered for w in target_words):
            continue
        tokens = (
            _ALPHA_WORD_RE.findall(lowered)
            if cleaned.isascii()
            else [m.lower() for m in _ALPHA_WORD_RE.findall(cleaned)]
        )
        n_toks = len(tokens)
        for tok_i, word in enumerate(tokens):
            kind = spelling_kind.get(word)
            if kind is None:
                continue
            if word in {"program", "programs"}:
                window = tokens[max(0, tok_i - 2) : min(n_toks, tok_i + 3)]
                if any(w in _COMPUTING_PROGRAM_CONTEXT for w in window):
                    continue
            if kind:
                if word not in uk_seen:
                    uk_seen.add(word)
                    uk_hits.append(word)
                if first_uk_loc is None:
                    first_uk_loc = (idx, section_id, sentence_id)
            else:
                if word not in us_seen:
                    us_seen.add(word)
                    us_hits.append(word)
                if first_us_loc is None:
                    first_us_loc = (idx, section_id, sentence_id)

    if not uk_hits or not us_hits or first_uk_loc is None or first_us_loc is None:
        return []

    conflict_loc = first_us_loc if first_us_loc[0] >= first_uk_loc[0] else first_uk_loc
    sec_id = conflict_loc[1]
    sent_id = conflict_loc[2]
    uk_list = ", ".join(uk_hits[:6])
    us_list = ", ".join(us_hits[:6])

    return [
        GateFinding(
            code="consistency-spelling-mixed",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=(
                f"Mixed UK and US spelling appears in the draft prose "
                f"(UK: {uk_list}; US: {us_list})."
            ),
            excerpt=f"UK: {uk_list} | US: {us_list}"[:180],
            remediation=(
                "Choose one spelling standard (UK or US) and apply it consistently "
                "outside direct quotations."
            ),
        )
    ]


def _is_attributive_role(text: str, start: int, end: int, w2: str, *, is_open: bool) -> bool:
    """True when a compound modifies a following noun (attributive) rather than standing alone."""
    tail = text[end:]
    if not tail or tail[0] not in {" ", "\t"}:
        return False
    m = _SPACE_TOKEN_RE.match(tail.lstrip(" \t"))
    if m is None:
        return False
    next_word = m.group(1).lower()
    if next_word in _NON_ATTRIBUTIVE_FOLLOWERS:
        return False
    if len(next_word) >= 5 and next_word.endswith("ed"):
        return False
    if is_open:
        head_tokens = _ALPHA_WORD_RE.findall(text[:start])
        prev_word = head_tokens[-1].lower() if head_tokens else ""
        if w2 in _PHRASAL_PARTICLES and prev_word not in _DETERMINERS:
            return False
        prev_prev = head_tokens[-2].lower() if len(head_tokens) >= 2 else ""
        in_prep_np = prev_word in _PREPOSITIONS or (
            prev_word in _DETERMINERS and prev_prev in _PREPOSITIONS
        )
        if in_prep_np and (
            next_word.endswith(("ise", "ises", "ize", "izes", "ify", "ifies"))
            or next_word.endswith("ate")
        ):
            return False
    return True


def _audit_mixed_hyphenation(
    units: Sequence[tuple[str, str, str]],
    *,
    all_stripped: str | None = None,
) -> list[GateFinding]:
    if all_stripped is not None and "-" not in all_stripped:
        return []

    hyphen_roles: dict[tuple[str, str], set[bool]] = {}
    hyphen_locs: dict[tuple[str, str], tuple[str, str]] = {}

    for section_id, sentence_id, cleaned in units:
        if "-" not in cleaned:
            continue
        stripped = cleaned.lstrip() if all_stripped is None else cleaned
        if not stripped:
            continue
        for match in _HYPHEN_COMPOUND_RE.finditer(stripped):
            raw_w1, raw_w2 = match.group(1), match.group(2)
            if not raw_w1.islower() and match.start() != 0:
                continue
            pair = (raw_w1.lower(), raw_w2)
            role = _is_attributive_role(stripped, match.start(), match.end(), raw_w2, is_open=False)
            hyphen_roles.setdefault(pair, set()).add(role)
            if pair not in hyphen_locs:
                hyphen_locs[pair] = (section_id, sentence_id)

    if not hyphen_locs:
        return []

    open_locs: dict[tuple[str, str], tuple[str, str]] = {}
    remaining_pairs = set(hyphen_locs)
    remaining_w2 = {w2 for _, w2 in remaining_pairs}
    pair_gate_re: re.Pattern[str] | None = None
    if len(hyphen_locs) <= 250:
        if all_stripped is None:
            all_stripped = "\n".join(cleaned.lstrip() for _, _, cleaned in units)
        active_pairs = [
            (w1, w2)
            for w1, w2 in hyphen_locs
            if (f" {w2}" in all_stripped or f"\t{w2}" in all_stripped)
            and (w1 in all_stripped or w1.capitalize() in all_stripped)
        ]
        if not active_pairs:
            return []
        alts = "|".join(
            f"(?:{re.escape(w1)}|{re.escape(w1.capitalize())})[ \\t]+{re.escape(w2)}"
            for w1, w2 in active_pairs
        )
        pair_gate_re = re.compile(rf"\b(?:{alts})\b")
        if pair_gate_re.search(all_stripped) is None:
            return []
        remaining_pairs = set(active_pairs)
        remaining_w2 = {w2 for _, w2 in remaining_pairs}

    for section_id, sentence_id, cleaned in units:
        stripped = cleaned.lstrip() if all_stripped is None else cleaned
        if not stripped:
            continue
        if pair_gate_re is not None:
            if pair_gate_re.search(stripped) is None:
                continue
        elif not any(w2 in stripped for w2 in remaining_w2):
            continue
        tokens = list(_SPACE_TOKEN_RE.finditer(stripped))
        for idx in range(len(tokens) - 1):
            t2 = tokens[idx + 1]
            raw_w2 = t2.group(1)
            if raw_w2 not in remaining_w2:
                continue
            t1 = tokens[idx]
            raw_w1 = t1.group(1)
            if not raw_w1.islower() and t1.start() != 0:
                continue
            pair = (raw_w1.lower(), raw_w2)
            if pair not in remaining_pairs:
                continue
            gap = stripped[t1.end() : t2.start()]
            if gap != " " and not _HORIZONTAL_SPACES_RE.match(gap):
                continue
            role = _is_attributive_role(stripped, t1.start(), t2.end(), raw_w2, is_open=True)
            if role not in hyphen_roles[pair]:
                continue
            open_locs[pair] = (section_id, sentence_id)
            remaining_pairs.remove(pair)
            if not remaining_pairs:
                break
            remaining_w2 = {w2 for _, w2 in remaining_pairs}
        if not remaining_pairs:
            break

    mixed_pairs = [pair for pair in hyphen_locs if pair in open_locs]
    if not mixed_pairs:
        return []

    mixed_pairs.sort(key=lambda pair: 0 if pair in _CURATED_HYPHEN_COMPOUNDS else 1)
    first_pair = mixed_pairs[0]
    sec_id, sent_id = open_locs[first_pair]
    rendered_pairs = "; ".join(f"{w1}-{w2} vs {w1} {w2}" for w1, w2 in mixed_pairs[:6])

    return [
        GateFinding(
            code="consistency-hyphenation-mixed",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=f"Inconsistent hyphenation across the draft prose: {rendered_pairs}.",
            excerpt=rendered_pairs[:180],
            remediation=(
                "Use either the hyphenated or open form consistently for each compound "
                "term outside direct quotations."
            ),
        )
    ]


def _fold_ascii_word(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(ch for ch in decomposed if ch.isascii() and ch.isalpha()).lower()


def _expansion_tokens(phrase: str) -> list[tuple[str, int, int]]:
    """Return ``(alpha_lower, start, end)`` word tokens from an expansion phrase (ASCII-folded)."""
    tokens: list[tuple[str, int, int]] = []
    for match in re.finditer(r"[^\W\d_][^\W\d_'’]*", phrase):
        cleaned = _fold_ascii_word(match.group(0))
        if cleaned:
            tokens.append((cleaned, match.start(), match.end()))
    return tokens


def _single_word_expands_acronym(word: str, target: str) -> bool:
    if len(word) < 5 or len(target) not in {2, 3} or word[0] != target[0]:
        return False
    pos = 1
    for ch in target[1:]:
        found = word.find(ch, pos)
        if found < 0:
            return False
        pos = found + 1
    return True


def _expansion_matches_acronym(words: Sequence[str], acronym: str) -> bool:
    """Return True if ``words`` plausibly expands ``acronym`` in order."""
    n_words = len(words)
    target = acronym.lower()
    n_target = len(target)
    if n_target < 2 or n_words < 1 or n_words > 14:
        return False
    if n_words == 1:
        return _single_word_expands_acronym(words[0], target)

    memo: dict[tuple[int, int, int, int], bool] = {}

    def _dp(ai: int, wi: int, matched_words: int, skipped_content: int) -> bool:
        if ai == n_target:
            return matched_words >= 2 and wi == n_words
        if wi == n_words:
            return False
        key = (ai, wi, matched_words, skipped_content)
        cached = memo.get(key)
        if cached is not None:
            return cached

        word = words[wi]
        ok = False
        if word[0] == target[ai]:
            if _dp(ai + 1, wi + 1, matched_words + 1, skipped_content):
                ok = True
            elif ai + 1 < n_target:
                pos1 = word.find(target[ai + 1], 1)
                if pos1 > 0:
                    if _dp(ai + 2, wi + 1, matched_words + 1, skipped_content):
                        ok = True
                    elif ai + 2 < n_target:
                        pos2 = word.find(target[ai + 2], pos1 + 1)
                        if pos2 > 0 and _dp(ai + 3, wi + 1, matched_words + 1, skipped_content):
                            ok = True

        if not ok:
            if word in _EXPANSION_CONNECTORS:
                ok = _dp(ai, wi + 1, matched_words, skipped_content)
            elif matched_words > 0 and skipped_content < 1:
                ok = _dp(ai, wi + 1, matched_words, skipped_content + 1)

        memo[key] = ok
        return ok

    return _dp(0, 0, 0, 0)


def _match_prefix_expansion(tail: str, acronym: str) -> int | None:
    """Return character end offset of the shortest prefix of ``tail`` expanding ``acronym``."""
    tokens = _expansion_tokens(tail[:140])
    if not tokens:
        return None
    words = [tok[0] for tok in tokens]
    limit = min(len(words), len(acronym) + 6, 14)
    for end_idx in range(1, limit + 1):
        if _expansion_matches_acronym(words[:end_idx], acronym):
            return tokens[end_idx - 1][2]
    return None


def _match_suffix_expansion(head: str, acronym: str) -> int | None:
    """Return character start offset in ``head`` of a suffix expanding ``acronym``."""
    clause_start = 0
    for sep in (".", ";", "!", "?", "(", ")", "\n", ":"):
        pos = head.rfind(sep)
        if pos >= clause_start:
            clause_start = pos + 1
    segment = head[clause_start:]
    tokens = _expansion_tokens(segment)
    if not tokens:
        return None
    start_floor = max(0, len(tokens) - 14)
    words = [tok[0] for tok in tokens]
    for start_idx in range(len(tokens) - 1, start_floor - 1, -1):
        if _expansion_matches_acronym(words[start_idx:], acronym):
            return clause_start + tokens[start_idx][1]
    return None


def _has_preceding_noun_phrase(head: str) -> bool:
    """Return True if the clause immediately preceding a verbal definition cue has >=2 words."""
    clause_start = 0
    for sep in (".", ";", "!", "?", "(", ")", "\n"):
        pos = head.rfind(sep)
        if pos >= clause_start:
            clause_start = pos + 1
    tokens = _expansion_tokens(head[clause_start:])
    return len(tokens) >= 2


def _is_numeric_unit_or_currency(text: str, start: int, end: int, acro: str) -> bool:
    """Return True if ``acro`` is a currency/SI/data code adjacent to a numeric quantity."""
    if acro not in _NUMERIC_UNIT_OR_CURRENCY_CODES:
        return False
    before = text[max(0, start - 20) : start]
    after = text[end : min(len(text), end + 16)]
    if _NUMBER_AFTER_RE.search(after):
        return True
    if _YEAR_BEFORE_RE.search(before):
        return False
    return bool(_NUMERIC_AMOUNT_BEFORE_RE.search(before) or _NUMBER_BEFORE_RE.search(before))


def _extract_acronym_definitions(text: str) -> list[tuple[int, int, str]]:
    """Return ordered (start, end, acronym) spans where an acronym is defined in ``text``."""
    if _ACRONYM_DEF_GATE_RE.search(text) is None:
        return []
    defs: list[tuple[int, int, str]] = []

    if "(" in text:
        for match in _ACRONYM_PAREN_AFTER_RE.finditer(text):
            acro = match.group(1)
            head = text[: match.start()]
            if _ACRONYM_EXPLICIT_PAREN_CUE_RE.match(match.group(0)) and _has_preceding_noun_phrase(
                head
            ):
                defs.append((match.start(), match.end(), acro))
            else:
                abs_start = _match_suffix_expansion(head, acro)
                if abs_start is not None:
                    defs.append((abs_start, match.end(), acro))
        for match in _ACRONYM_PAREN_BEFORE_RE.finditer(text):
            acro = match.group(1)
            expansion = match.group(2).strip().lstrip("\"'“‘").strip()
            if _NON_DEF_PARENS_PREFIX_RE.match(expansion):
                continue
            if _match_prefix_expansion(expansion, acro) is not None:
                defs.append((match.start(), match.end(), acro))

    if ":" in text:
        for match in _ACRONYM_COLON_BEFORE_RE.finditer(text):
            acro = match.group(1)
            rel_end = _match_prefix_expansion(match.group(2), acro)
            if rel_end is not None:
                defs.append((match.start(), match.start(2) + rel_end, acro))
        for match in _ACRONYM_COLON_AFTER_RE.finditer(text):
            acro = match.group(2)
            abs_start = _match_suffix_expansion(text[: match.end(1)], acro)
            if abs_start is not None:
                defs.append((abs_start, match.end(), acro))

    if "—" in text or "–" in text or " - " in text:
        for match in _ACRONYM_DASH_AFTER_RE.finditer(text):
            acro = match.group(1)
            abs_start = _match_suffix_expansion(text[: match.start()], acro)
            if abs_start is not None:
                defs.append((abs_start, match.end(), acro))
        for match in _ACRONYM_DASH_BEFORE_RE.finditer(text):
            acro = match.group(1)
            rel_end = _match_prefix_expansion(match.group(2), acro)
            if rel_end is not None:
                defs.append((match.start(), match.start(2) + rel_end, acro))

    for match in _ACRONYM_EXPLICIT_VERBAL_RE.finditer(text):
        if _has_preceding_noun_phrase(text[: match.start()]):
            defs.append((match.start(), match.end(), match.group(1)))

    for match in _ACRONYM_APPOSITIVE_VERBAL_RE.finditer(text):
        acro = match.group(1)
        abs_start = _match_suffix_expansion(text[: match.start()], acro)
        if abs_start is not None:
            defs.append((abs_start, match.end(), acro))

    for match in _ACRONYM_VERBAL_BEFORE_RE.finditer(text):
        acro = match.group(1)
        rel_end = _match_prefix_expansion(match.group(2), acro)
        if rel_end is not None:
            defs.append((match.start(), match.start(2) + rel_end, acro))

    defs.sort(key=lambda item: (item[0], item[1]))
    return defs


def _audit_undefined_acronyms(
    manuscript: ManuscriptIR,
    cleaned_by_section: Sequence[Sequence[tuple[str, str, str]]] | None = None,
) -> list[GateFinding]:
    defined: set[str] = set()

    if manuscript.title.strip():
        title_clean = strip_citation_markers(manuscript.title)
        for _, _, acro in _extract_acronym_definitions(title_clean):
            defined.add(acro)

    undefined_order: list[str] = []
    undefined_locs: dict[str, tuple[str, str]] = {}

    for sec_idx, section in enumerate(manuscript.sections):
        if section.heading.strip():
            heading_clean = strip_citation_markers(section.heading)
            for _, _, acro in _extract_acronym_definitions(heading_clean):
                defined.add(acro)

        sec_units = (
            cleaned_by_section[sec_idx]
            if cleaned_by_section is not None
            else [
                (unit.sentence_id, cleaned, strip_citation_markers(unit.text))
                for para in section.paragraphs
                for unit in para
                if unit.origin != "quote"
                and unit.text.strip()
                and (cleaned := _clean_non_quoted_prose(unit.text))
            ]
        )

        sec_blob = "\n".join(c for _, c, _ in sec_units)
        if _HAS_TWO_UPPER_RE.search(sec_blob) is None:
            continue

        for sentence_id, cleaned, raw_no_cites in sec_units:
            if _HAS_TWO_UPPER_RE.search(cleaned) is None:
                continue
            defs = _extract_acronym_definitions(cleaned)
            if raw_no_cites != cleaned and "(" in cleaned:
                for _, _, acro in _extract_acronym_definitions(raw_no_cites):
                    if f"({acro})" in cleaned or f"({acro}s)" in cleaned:
                        defined.add(acro)
            uses = [
                (match.start(), match.end(), match.group(1))
                for match in _ACRONYM_USE_RE.finditer(cleaned)
            ]
            if not defs and not uses:
                continue

            events: list[tuple[int, int, int, str]] = []
            for start, end, acro in defs:
                events.append((start, 0, end, acro))
            for start, end, acro in uses:
                events.append((start, 1, end, acro))
            events.sort(key=lambda item: (item[0], item[1]))

            for start, kind, end, acro in events:
                if kind == 0:
                    defined.add(acro)
                    continue
                if defs and any(
                    d_start <= start and end <= d_end and d_acro == acro
                    for d_start, d_end, d_acro in defs
                ):
                    continue
                if (
                    acro in UNIVERSAL_ACRONYM_WHITELIST
                    or acro in defined
                    or _ROMAN_NUMERAL_RE.match(acro)
                    or _is_numeric_unit_or_currency(cleaned, start, end, acro)
                ):
                    continue
                if acro not in undefined_locs:
                    undefined_locs[acro] = (section.section_id, sentence_id)
                    undefined_order.append(acro)

    if not undefined_order:
        return []

    first_acro = undefined_order[0]
    sec_id, sent_id = undefined_locs[first_acro]
    listed = ", ".join(undefined_order[:8])

    return [
        GateFinding(
            code="consistency-undefined-acronym",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=(f"Acronym(s) used without an earlier definition in the essay: {listed}."),
            excerpt=listed[:180],
            remediation=(
                "Write out each specialist acronym in full on first use, e.g. "
                "'Full Name (ACRONYM)', before using the short form."
            ),
        )
    ]


def audit_mechanical_consistency(manuscript: ManuscriptIR) -> list[GateFinding]:
    """Run deterministic zero-LLM mechanical consistency checks as advisories only.

    Ignores direct quotations and citation markers. Safe on empty manuscripts.
    """
    if not manuscript.sections:
        return []

    cleaned_units: list[tuple[str, str, str]] = []
    cleaned_by_section: list[list[tuple[str, str, str]]] = []
    heading_units: list[tuple[str, str, str]] = []
    if manuscript.title.strip():
        heading_units.append(
            (manuscript.sections[0].section_id, "title", _clean_non_quoted_prose(manuscript.title))
        )
    for section in manuscript.sections:
        if section.heading.strip():
            heading_units.append(
                (
                    section.section_id,
                    f"{section.section_id}.heading",
                    _clean_non_quoted_prose(section.heading),
                )
            )
        sec_cleaned: list[tuple[str, str, str]] = []
        for para in section.paragraphs:
            open_quote: str | None = None
            for unit in para:
                if unit.origin == "quote":
                    open_quote = None
                    continue
                raw = unit.text
                if not raw.strip():
                    continue
                no_quotes, open_quote = _strip_quotes_stateful(raw, open_quote)
                cleaned = strip_citation_markers(no_quotes)
                raw_no_cites = strip_citation_markers(raw) if ("@S" in raw or "(" in raw) else raw
                if cleaned:
                    cleaned_units.append((section.section_id, unit.sentence_id, cleaned))
                    sec_cleaned.append((unit.sentence_id, cleaned, raw_no_cites))
        cleaned_by_section.append(sec_cleaned)

    if not cleaned_units:
        return []

    all_text = "\n".join(cleaned for _, _, cleaned in cleaned_units)
    findings: list[GateFinding] = []
    findings.extend(_audit_mixed_spelling(cleaned_units, heading_units=heading_units))
    findings.extend(_audit_mixed_hyphenation(cleaned_units, all_stripped=all_text))
    findings.extend(_audit_undefined_acronyms(manuscript, cleaned_by_section))
    return findings


def check_citation_safe_trim(
    original_markdown: str,
    candidate_markdown: str,
) -> dict[str, Any]:
    """Verify that trimming a section preserves all ``@S#`` citations and direct quotes.

    Returns a JSON-serializable report with ``safe``, word counts, any dropped
    citation anchors or dropped/altered direct quotations, and a plain-English
    summary. Pure zero-I/O function.
    """
    orig_text = str(original_markdown or "")
    cand_text = str(candidate_markdown or "")

    original_words = len(_COUNT_WORD_RE.findall(orig_text))
    candidate_words = len(_COUNT_WORD_RE.findall(cand_text))
    words_saved = original_words - candidate_words

    orig_anchor_keys = [
        (
            anchor.source_id,
            (anchor.page or "").strip(),
            (anchor.primary_author or "").strip(),
            (anchor.primary_year or "").strip(),
        )
        for anchor in extract_citation_anchors(orig_text)
    ]
    cand_anchor_keys = [
        (
            anchor.source_id,
            (anchor.page or "").strip(),
            (anchor.primary_author or "").strip(),
            (anchor.primary_year or "").strip(),
        )
        for anchor in extract_citation_anchors(cand_text)
    ]
    orig_counts = Counter(orig_anchor_keys)
    cand_counts = Counter(cand_anchor_keys)
    dropped_citations: list[str] = []
    seen_missing_keys: set[tuple[str, str, str, str]] = set()
    for key in orig_anchor_keys:
        if key in seen_missing_keys:
            continue
        seen_missing_keys.add(key)
        missing = orig_counts[key] - cand_counts[key]
        if missing > 0:
            sid, page, p_author, p_year = key
            base = f"@{sid}, p. {page}" if page else f"@{sid}"
            label = f"{p_author}, {p_year}, cited in {base}" if p_author and p_year else base
            dropped_citations.extend([label] * missing)

    orig_quotes = _extract_paired_quotes(orig_text)
    cand_quote_norms = {
        norm for raw in _extract_paired_quotes(cand_text) if (norm := normalize_quote_text(raw))
    }
    dropped_or_altered_quotes: list[str] = []
    seen_dropped_norms: set[str] = set()
    for raw_quote in orig_quotes:
        norm = normalize_quote_text(raw_quote)
        if not norm or norm in cand_quote_norms or norm in seen_dropped_norms:
            continue
        seen_dropped_norms.add(norm)
        dropped_or_altered_quotes.append(raw_quote)

    issues: list[str] = []
    if dropped_citations:
        issues.append(f"Dropped citation anchor(s): {', '.join(dropped_citations)}.")
    if dropped_or_altered_quotes:
        preview = "; ".join(f'"{q[:80]}"' for q in dropped_or_altered_quotes[:3])
        issues.append(f"Dropped or altered direct quotation(s): {preview}.")
    if candidate_words > original_words:
        added = candidate_words - original_words
        issues.append(
            f"Candidate draft is {added} word(s) longer than the saved section "
            f"({original_words} -> {candidate_words} words) instead of trimming."
        )

    safe = (
        not dropped_citations
        and not dropped_or_altered_quotes
        and candidate_words <= original_words
    )

    if safe:
        if words_saved > 0:
            summary = (
                f"Trim check passed: saved {words_saved} word(s) "
                f"({original_words} -> {candidate_words} words) with all citations "
                "and direct quotations preserved."
            )
        else:
            summary = (
                f"Trim check passed: word count unchanged ({candidate_words} words) "
                "with all citations and direct quotations preserved."
            )
    else:
        summary = (
            f"Trim check found {len(issues)} issue(s) "
            f"({original_words} -> {candidate_words} words): {' '.join(issues)}"
        )

    return {
        "safe": safe,
        "original_words": original_words,
        "candidate_words": candidate_words,
        "words_saved": words_saved,
        "dropped_citations": dropped_citations,
        "dropped_or_altered_quotes": dropped_or_altered_quotes,
        "issues": issues,
        "summary": summary,
    }
