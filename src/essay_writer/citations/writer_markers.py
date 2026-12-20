"""Live writing-path checks for marker-only citations and model reference lines.

The writing model cites saved sources with source markers only:
`[@S3]`, `[@S3, p. 12]`, `[@S3, pp. 12-14]`, `[@S3; @S7]`, and `@S3` when
the author is the subject. Author-year citation text and model-supplied
reference lines are refused so the model retries; the tool does not fall
back to reading prose. Ordinary dates such as `(1922)` never block.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Literal, overload

from essay_writer.domain.manuscript_codec import (
    NON_PAGE_LOCATOR_PAT,
    is_valid_page_locator,
    parse_cjk_bracket_citation,
)

_PAGE_SPAN_PAT = r"(?:\d+(?:\s*[-–—]\s*\d+)?|[ivxlc]{1,9}(?:\s*[-–—]\s*[ivxlc]{1,9})?)"
_ITEM = re.compile(
    rf"@S([1-9][0-9]*)(?:,\s*(?:(p|pp)[.．]\s*({_PAGE_SPAN_PAT})|(?i:({NON_PAGE_LOCATOR_PAT}))))?\Z"
)
_CJK_BRACKET_CLOSE = {"［": "］", "【": "】", "（": "）"}
_ALL_OPEN_BRACKETS = ("[", "［", "【", "（")
_ALL_BRACKET_CLOSE = {"[": "]", **_CJK_BRACKET_CLOSE}
_CLOSE_TO_OPEN = {close_ch: open_ch for open_ch, close_ch in _ALL_BRACKET_CLOSE.items()}
_CITED_IN_RE = re.compile(r"cited\s+in", re.IGNORECASE)
_PAREN_CITE_LOCATOR_RE = re.compile(r"@S[1-9][0-9]*\s*[,，]\s*(?:pp?[.．]|第|[頁页])")
_NARRATIVE_MARKER = re.compile(r"@S([1-9][0-9]*)")
_CITED_IN_SEP = re.compile(r",\s*(?:as\s+)?cited\s+in\s+", re.IGNORECASE)
_SECONDARY_ET_AL_TAIL = re.compile(r"(?:,\s*|\s+)et\s+al\.?\Z", re.IGNORECASE)
_SECONDARY_NAME_TOKEN = re.compile(
    r"\A(?:(?:al|el)-)?[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u017E][^\W\d_]*"
    r"(?:[-'\u2010\u2011\u2019][^\W\d_]+)*\.?\Z",
    re.UNICODE,
)
_SECONDARY_LEADING_PARTICLES = frozenset("van von de del della da di du la le wa bin".split())
_SECONDARY_INTERIOR_CONNECTORS = frozenset(
    "and & of for the in on to at by with de del della da di du la le les des van von der den wa bin".split()
)
_MODEL_REF_KEYS = (
    "references_markdown",
    "references",
    "bibliography",
    "reference_list",
    "works_cited",
)
_REF_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*|[-*+•]\s*)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.)]?\s*)?"
    r"(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)(?:\*\*|__)?\s*+:?\s*+$",
    re.IGNORECASE,
)
_INLINE_REF_LABEL = re.compile(
    r"^(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*:\s+(.+)$",
    re.IGNORECASE,
)
_YEAR_CORE = r"(?:1[6-9]|20)\d{2}[a-z]?"
_YEAR_OR_ND = (
    rf"(?:{_YEAR_CORE}|no\s+date(?:\s+[a-z])?|n\.d\.(?:-?[a-z])?|in\s+press(?:[-\s][a-z])?|"
    rf"forthcoming(?:[-\s][a-z])?)"
)
_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"spring|summer|autumn|fall|winter)"
)
_SECONDARY_YEAR_RE = re.compile(rf"\A{_YEAR_OR_ND}\Z", re.IGNORECASE)
_PAGE_LOCATOR = (
    rf"(?:,\s*pp?\.\s*{_PAGE_SPAN_PAT}|:\s*\d+(?:\s*[-–—]\s*\d+)?|,\s*{NON_PAGE_LOCATOR_PAT})"
)

_NAME_WORD = (
    r"[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u017E][^\W\d_]*(?:[-'\u2010\u2011\u2019][^\W\d_]+)*"
)
_NAME_PARTICLE = (
    r"(?:van\s+der|van\s+den|von\s+der|de\s+la|van|von|de|del|della|da|di|du|la|le|wa|bin|al-|el-)"
)
_SURNAME_EXPR = (
    rf"(?:{_NAME_PARTICLE}\s+)?{_NAME_WORD}(?:\s+(?:{_NAME_PARTICLE}\s+)?{_NAME_WORD}){{0,2}}"
)
# Case-sensitive initial patterns: must never use re.IGNORECASE so two-letter codes (DC, UK) do not match.
_DOTTED_INITIALS = r"[A-Z]\.(?:[\s\-]*[A-Z]\.?){0,5}"
_BARE_INITIALS = r"[A-Z](?:[\s\-]+[A-Z]){0,5}(?![^\W\d_])"
# Reference-list-only stacked bare initials (e.g. UNSW ``Smith, JA``, ``Leeder, SR``).
_REF_BARE_INITIALS = r"[A-Z](?:[\s\-]*[A-Z]){0,5}(?![^\W\d_])"
_POSSESSIVE = r"(?:['\u2019]s|['\u2019])?"

_REF_LIST_NUM_PREFIX = re.compile(r"^\s*(?:\(\d{1,3}\)|\[\d{1,3}\]|\d{1,3}[.)])\s+")
_REF_LIST_BULLET_PREFIX = re.compile(r"^\s*[-*+•–—]\s+")
_REF_EMPHASIS_PATTERNS = (
    (re.compile(r"\*\*([^*\n]+)\*\*"), r"\1"),
    (re.compile(r"__([^_\n]+)__"), r"\1"),
    (re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)"), r"\1"),
    (re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)"), r"\1"),
)
_REF_YEAR_BRACKETED = re.compile(
    rf"\(\s*{_YEAR_OR_ND}(?:,\s*{_MONTHS}(?:\s+\d{{1,2}})?)?\s*\)[.,]?",
    re.IGNORECASE,
)
_REF_ANON_YEAR_PERIOD = re.compile(
    rf"\.\s++\(\s*{_YEAR_OR_ND}(?:,\s*{_MONTHS}(?:\s+\d{{1,2}})?)?\s*\)\.\s++",
    re.IGNORECASE,
)
_REF_YEAR_UNBRACKETED = re.compile(rf",\s*{_YEAR_OR_ND}\.", re.IGNORECASE)
_REF_YEAR_UNSW_COMMA = re.compile(rf"(?<=\s){_YEAR_OR_ND},(?=\s)", re.IGNORECASE)
_REF_ALLOWED_AUTHOR_PAREN = re.compile(
    r"\(\s*(?:eds?|comp|trans)\.?\s*\)|\(\s*[A-Z][A-Z0-9&.\-]{1,15}\s*\)"
)
_REF_TRAILING_AUTHOR_PAREN = re.compile(
    r"(?:\s*(?:\(\s*(?:eds?|comp|trans)\.?\s*\)|\(\s*[A-Z][A-Z0-9&.\-]{1,15}\s*\)))+\s*$"
)
_REF_INITIALS_AUTHOR = re.compile(
    rf"^{_SURNAME_EXPR},\s*(?:{_DOTTED_INITIALS}|{_REF_BARE_INITIALS})"
    rf"(?:\s*(?:,|&|\band\b|et\s+al\.?).*)?\Z",
    re.UNICODE,
)
_REF_YEAR_PAREN = re.compile(rf"\(\s*{_YEAR_OR_ND}\s*\)", re.IGNORECASE)
_REF_AVAILABLE_AT = re.compile(r"\bAvailable\s+at:\s*(?:doi:|https?://)", re.IGNORECASE)
_REF_RETRIEVED_FROM = re.compile(r"\bRetrieved\s+from\s+https?://", re.IGNORECASE)
_REF_RETRIEVED_DATE_FROM = re.compile(
    r"\bRetrieved\s++[^,\n]{3,40},\s*+from\s++https?://\S+",
    re.IGNORECASE,
)
_REF_ACCESSED = re.compile(r"\(\s*+(?:Accessed|Viewed):?\s*+[^)\s\n][^)\n]{0,120}\)", re.IGNORECASE)
_REF_UNSW_ACCESSED = re.compile(
    r",\s*+(?:accessed|viewed)\s++[^,\n]{4,45}"
    r"(?:,\s*+<?https?://[^\s<>\"']{4,300}>?|\s++from\s++\S+)",
    re.IGNORECASE,
)
_REF_URL_OR_DOI = re.compile(r"\b(?:doi:|https?://)", re.IGNORECASE)


def _has_available_ref_entry(normalized: str) -> bool:
    for year_re in (_REF_YEAR_PAREN, _REF_YEAR_UNSW_COMMA):
        match = year_re.search(normalized)
        if match is None:
            continue
        tail = normalized[match.end() :]
        if (
            _REF_AVAILABLE_AT.search(tail)
            or _REF_RETRIEVED_FROM.search(tail)
            or _REF_RETRIEVED_DATE_FROM.search(tail)
            or _REF_UNSW_ACCESSED.search(tail)
        ):
            return True
        if _REF_ACCESSED.search(tail) and _REF_URL_OR_DOI.search(tail):
            return True
    return False


_REF_PROSE_OPENERS = frozenset(
    (
        "in on at by from since during after before until between for with as although "
        "however while when where because despite whereas following according see note "
        "example figure table section chapter"
    ).split()
)
_ORG_CONNECTOR_WORDS = frozenset(
    (
        "of the for and & in on to at by with de del la le les des du van von der den "
        "da di wa et al ed eds"
    ).split()
)
_PUBLISHER_CONNECTORS = frozenset(
    "and & of for the in on de la van von et al by at to du des".split()
)
_PLACE_CONNECTORS = frozenset("and & of on upon de la del am im the".split())
_PROSE_COLON_LABELS = frozenset(
    (
        "note source sources example examples summary conclusion warning question answer "
        "result results reason method step case section table figure box tip update focus "
        "context scope aim goal issue point factor lesson finding theme claim view evidence "
        "outcome impact limit risk gap rule law act bill plan draft phase stage part "
        "chapter available accessed viewed retrieved doi http https"
    ).split()
)
_INSTITUTION_PUBLISHER_WORDS = frozenset(
    (
        "press publishing publishers publications university books organization organisation "
        "institute association commission agency department ministry council authority "
        "programme program foundation society bank fund limited ltd inc"
    ).split()
)
_REF_TRAILING_LOCATOR_OR_URL = re.compile(
    r"(?:,\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?|"
    r"\.\s*(?:Available\s+at:|Retrieved\s+from|doi:|https?://|\(\s*(?:Accessed|Viewed))[^\n]*)\.?\s*$",
    re.IGNORECASE,
)
_REF_TAIL_STRONG_MARKERS = (
    re.compile(r",\s*+\d++\s*+\(\s*+\d++[^)\n]{0,40}\)"),
    re.compile(r",\s*pp?\.\s*\d+", re.IGNORECASE),
    re.compile(r"\(\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?\s*\)", re.IGNORECASE),
    re.compile(r",\s*\d+\s*,\s*\d+\s*[-–—]\s*\d+\.?\s*$"),
    re.compile(r"\bvol\.\s*\d+", re.IGNORECASE),
    re.compile(r"\bno\.\s*\d+", re.IGNORECASE),
    re.compile(r"\bAvailable\s+at:\s*\S+", re.IGNORECASE),
    re.compile(r"\bRetrieved\s+from\s+\S+", re.IGNORECASE),
    _REF_RETRIEVED_DATE_FROM,
    _REF_UNSW_ACCESSED,
    re.compile(r"\bdoi:\s*\S+", re.IGNORECASE),
    re.compile(r"\bhttps?://\S+", re.IGNORECASE),
    re.compile(r"\(\s*+(?:Accessed|Viewed):?\s*+[^)\s\n][^)\n]{0,120}\)", re.IGNORECASE),
    re.compile(
        r"\[\s*(?:Online|e-?book|PDF|Large\s+language\s+model|Computer\s+software|Mobile\s+app)\s*\]",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:\d+(?:st|nd|rd|th)|rev\.?|revised)\s+edn?\.?\b", re.IGNORECASE),
    re.compile(r"\b(?:Cat\.?\s+no\.|Report\s+No\.?)\s+\S+", re.IGNORECASE),
    re.compile(
        r"\b(?:PhD|DPhil|Master'?s|Doctoral|MA|MSc)\s+(?:thesis|dissertation)\b",
        re.IGNORECASE,
    ),
    re.compile(r",\s*paper\s+presented\s+at\s+\S+", re.IGNORECASE),
    re.compile(
        r"(?:^|,\s*)(?:motion\s+picture|feature\s+film|film|movie|documentary|"
        r"television\s+program(?:me)?|tv\s+(?:program(?:me)?|series)|online\s+video|"
        r"podcast(?:\s+radio\s+program(?:me)?)?|audio\s+podcast|webinar),",
        re.IGNORECASE,
    ),
    re.compile(
        r",\s*+[A-Za-z0-9/.-][A-Za-z0-9/ .-]{0,39}\s++(?-i:post|tweet|status\s++update|reel),"
    ),
    re.compile(r"(?:[.,]\s+)in\s+[^\n]{2,80}\(\s*eds?\.?\s*\)", re.IGNORECASE),
)

_PAREN_SPAN = re.compile(r"\(([^()\n]+)\)")
_DATE_PREFIX_UNIT = (
    rf"(?:\d{{1,2}}\s+{_MONTHS}\s+|{_MONTHS}\s+\d{{1,2}},?\s+|{_MONTHS}\s+|(?:Q[1-4]|H[12]|FY)\s+)"
)
_PURE_DATE_PART = re.compile(
    rf"^(?:(?:in|since|from|before|after|until|by|to|up\s+to|through|during|around|circa|"
    rf"c\.|between|as\s+of|accessed:?)\s+)?{_DATE_PREFIX_UNIT}?"
    rf"(?:1[6-9]|20)\d{{2}}(?:\s*(?:[-–—/]|to|and)\s*{_DATE_PREFIX_UNIT}?"
    rf"(?:\d{{1,4}}))?$",
    re.IGNORECASE,
)
_PAREN_AUTHOR_YEAR = re.compile(
    rf"^(?:(?:see|e\.g\.|cf\.|citing|quoted\s+in|cited\s+in),?\s+)?"
    rf"(?P<author>[^\W\d_][^\n();]*?)(?:,\s*|\s+)(?P<year>{_YEAR_OR_ND})"
    rf"(?:\s*{_PAGE_LOCATOR})?$",
    re.UNICODE | re.IGNORECASE,
)
_NARRATIVE_YEAR_BRACKET = re.compile(
    rf"\(\s*(?P<year>{_YEAR_OR_ND})(?P<page>\s*{_PAGE_LOCATOR})?\s*\)",
    re.IGNORECASE,
)
_CLAUSE_SEP = re.compile(r"([.?!;:])\s+")
_INITIAL_BEFORE_DOT = re.compile(r"(?:^|[\s.,\-(\[/])[A-Z]\Z")
_ABBR_BEFORE_DOT = re.compile(
    r"(?:\bet\s+al|\b(?:Dr|Prof|Mr|Mrs|Ms|St|Jr|Sr|eds?))\Z",
    re.IGNORECASE,
)

_AUTHOR_WITH_INITIALS_AFTER = rf"{_SURNAME_EXPR},\s*(?:{_DOTTED_INITIALS}|{_BARE_INITIALS})"
_AUTHOR_WITH_INITIALS_BEFORE = rf"{_DOTTED_INITIALS}\s+{_SURNAME_EXPR}"
_AUTHOR_UNIT = rf"(?:{_AUTHOR_WITH_INITIALS_AFTER}|{_AUTHOR_WITH_INITIALS_BEFORE}|{_SURNAME_EXPR})"

_EXPLICIT_ET_AL = re.compile(
    rf"(?P<who>{_AUTHOR_UNIT},?\s+et\s+al\.?{_POSSESSIVE}),?\s*$",
    re.UNICODE,
)
_JOINT_TAIL = re.compile(
    rf"(?P<sep>(?<!\s)\s*+(?:,\s*+)?(?:and|&)\s++)(?P<last>{_AUTHOR_UNIT}{_POSSESSIVE})\s*$",
    re.UNICODE,
)
_AUTHOR_UNIT_END = re.compile(
    rf"(?P<unit>{_AUTHOR_UNIT})\s*$",
    re.UNICODE,
)
_EXPLICIT_INITIALS_AFTER = re.compile(
    rf"(?P<who>{_AUTHOR_WITH_INITIALS_AFTER}{_POSSESSIVE})(?:\s*\(\s*eds?\.?\s*\))?,?\s*$",
    re.UNICODE,
)
_EXPLICIT_INITIALS_BEFORE = re.compile(
    rf"(?P<who>{_AUTHOR_WITH_INITIALS_BEFORE}{_POSSESSIVE})\s*$",
    re.UNICODE,
)
_TITLE_PREFIX = re.compile(
    rf"\b(?:Dr|Prof|Mr|Mrs|Ms)\.?\s+(?:{_DOTTED_INITIALS}\s+)?{_SURNAME_EXPR}{_POSSESSIVE}\s*$",
    re.UNICODE,
)
_CAP_TAIL = re.compile(
    rf"(?:{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}}){_POSSESSIVE}\s*$",
    re.UNICODE,
)
_ORG_CONNECTOR_RE = r"(?:of|for|the|and|&|in|on|to|at|by|with|de|del|la|le|les|des|du)"
_ORG_WORD_RE = rf"{_NAME_WORD}(?:/[A-Z]{{2,}})*"
_ORG_TAIL = re.compile(
    rf"(?P<org>{_ORG_WORD_RE}(?:,?\s++(?:{_ORG_CONNECTOR_RE}\s++){{0,3}}{_ORG_WORD_RE}){{1,12}})"
    rf"(?:\s*\([A-Z][A-Z0-9&.\-]{{1,15}}\))?{_POSSESSIVE}\s*$",
    re.UNICODE,
)
_NAME_START_CHAR = re.compile(r"[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u017E]")
_TRAILING_ED_PAREN = re.compile(r"\(\s*eds?\.?\s*\),?")
_TRAILING_ORG_ACRONYM_PAREN = re.compile(rf"\([A-Z][A-Z0-9&.\-]{{1,15}}\){_POSSESSIVE}")


def _match_explicit_joint(clause: str) -> tuple[str, str] | None:
    """Match comma/and-joined explicit authors from the tail in linear time."""
    window = clause[-400:]
    tail = _JOINT_TAIL.search(window)
    if tail is None:
        return None
    cursor = tail.start()
    count = 0
    while cursor > 0 and count < 20:
        unit_slice = window[max(0, cursor - 150) : cursor]
        unit_match = _AUTHOR_UNIT_END.search(unit_slice)
        if unit_match is None:
            break
        unit_start = max(0, cursor - 150) + unit_match.start()
        count += 1
        cursor = unit_start
        stripped = window[:cursor].rstrip()
        if not stripped.endswith(","):
            break
        cursor = len(stripped) - 1
    if count == 0:
        return None
    surface = window[cursor:].strip()
    return surface, surface


_REPORTING_VERB_AFTER = re.compile(
    r"\s*(?:,\s*)?(?:(?:has|have|had)\s+)?(?:"
    r"argu(?:e|es|ed)|assert(?:s|ed)?|caution(?:s|ed)?|claim(?:s|ed)?|"
    r"conclud(?:e|es|ed)|contend(?:s|ed)?|demonstrat(?:e|es|ed)|"
    r"describ(?:e|es|ed)|discuss(?:es|ed)?|document(?:s|ed)?|"
    r"emphasi[sz](?:e|es|ed)|estimat(?:e|es|ed)|examin(?:e|es|ed)|"
    r"explain(?:s|ed)?|find(?:s)?|found|highlight(?:s|ed)?|"
    r"identif(?:y|ies|ied)|indicat(?:e|es|ed)|maintain(?:s|ed)?|"
    r"not(?:e|es|ed)|observ(?:e|es|ed)|point(?:s|ed)?\s+out|"
    r"propos(?:e|es|ed)|recommend(?:s|ed)?|report(?:s|ed)?|"
    r"reveal(?:s|ed)?|review(?:s|ed)?|show(?:s|n|ed)?|"
    r"stat(?:e|es|ed)|suggest(?:s|ed)?|warn(?:s|ed)?|writ(?:e|es)|wrote|"
    r"analys(?:e|es|ed)|analyz(?:e|es|ed)"
    r")\b",
    re.IGNORECASE,
)
_CITING_INTRO_BEFORE = re.compile(
    r"(?:\baccording\s+to|\bcited\s+(?:by|in)|\bciting|"
    r"\bas\s+(?:argued|noted|reported|shown|stated|observed|described|explained|suggested|found|highlighted)\s+by)"
    r"(?:\s+the)?\s*$",
    re.IGNORECASE,
)
_CITATION_END_AFTER = re.compile(r"\s*(?:[.?!;:\]]|\Z)")
_NON_AUTHOR_WORDS = _REF_PROSE_OPENERS | frozenset(
    (
        "a act agreement an april around august autumn bank basin bill brief budget census "
        "chapter charter circa city code compact conference convention council court crisis "
        "december declaration delta directive downturn draft drought earthquake edition fall "
        "february figure flood forum framework friday fund guide handbook hurricane index "
        "initiative into january journal july june law list manual march may model monday note "
        "november october of order outbreak over overall pandemic plan policy press program "
        "programme project protocol recession regulation report review river rule saturday sea "
        "section september spring standard state states strategy study summer summit sunday "
        "survey table that the these this those through thursday times to treaty tuesday under "
        "union update version war wednesday winter"
    ).split()
)
# Narrow exemption for lone-word historical event/disaster dates (e.g. "Brexit (2016) reshaped...").
# Never overrides saved/known authors, reporting verbs, citing intros, page locators, or possessives.
_LONE_EVENT_WORDS = frozenset(
    (
        "apartheid armistice bhopal brexit chernobyl covid covid-19 deepwater dotcom dunkirk "
        "ebola enlightenment eurozone fukushima gallipoli gettysburg glasnost grenfell grexit "
        "hiroshima katrina kyoto maastricht mers nagasaki normandy partition perestroika "
        "pompeii potsdam prohibition reformation renaissance reunification sars schengen "
        "seveso somme sputnik stalingrad tiananmen titanic verdun versailles watergate "
        "waterloo windrush yalta"
    ).split()
)


@dataclass(frozen=True)
class MarkerIssue:
    code: str
    reason: str
    found: tuple[str, ...] = ()


@dataclass(frozen=True)
class MarkerItem:
    source_id: str
    page: str = ""
    primary_author: str | None = None
    primary_year: str | None = None
    primary_locator: str = ""


@dataclass(frozen=True)
class MarkerSpan:
    start: int
    end: int
    form: Literal["parenthetical", "narrative"]
    items: tuple[MarkerItem, ...]
    raw: str


@dataclass(frozen=True)
class MarkerScan:
    text: str
    spans: tuple[MarkerSpan, ...]
    broken: tuple[str, ...]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item.source_id for span in self.spans for item in span.items))

    @property
    def has_markers(self) -> bool:
        return bool(self.spans)

    def masked(self) -> str:
        if not self.spans:
            return self.text
        text_len = len(self.text)
        parts: list[str] = []
        cursor = 0
        for span in self.spans:
            if span.start > cursor:
                parts.append(self.text[cursor : span.start])
            parts.append(" " * (min(span.end, text_len) - span.start))
            cursor = span.end
        if cursor < text_len:
            parts.append(self.text[cursor:])
        return "".join(parts)

    def author_year_hits(
        self,
        sources: Sequence[Mapping[str, Any]] = (),
        *,
        known_authors: AbstractSet[str] | None = None,
    ) -> tuple[str, ...]:
        return tuple(_author_year_hits(self.masked(), sources, known_authors=known_authors))


def _broken_end(text: str, index: int) -> int:
    end = index + 2
    while end < len(text) and not text[end].isspace() and text[end] not in "[]":
        end += 1
    return end


def _is_valid_primary_author(author: str) -> bool:
    cleaned = " ".join(author.strip().split())
    if not cleaned or len(cleaned) > 160:
        return False
    if any(ch in cleaned for ch in "@[]();:?!0123456789"):
        return False
    base = _SECONDARY_ET_AL_TAIL.sub("", cleaned).strip()
    if not base:
        return False
    tokens = base.split()
    has_name_word = False
    last_idx = len(tokens) - 1
    for idx, raw_tok in enumerate(tokens):
        if raw_tok.endswith(",") and idx == last_idx:
            return False
        tok = raw_tok.rstrip(",")
        if not tok:
            return False
        low = tok.casefold()
        if idx == 0:
            if (
                low in _SECONDARY_LEADING_PARTICLES
                and len(tokens) >= 2
                and not raw_tok.endswith(",")
            ):
                continue
            if _SECONDARY_NAME_TOKEN.fullmatch(tok) is None:
                return False
            has_name_word = True
            continue
        if low in _SECONDARY_INTERIOR_CONNECTORS:
            if idx == last_idx or raw_tok.endswith(","):
                return False
            continue
        if _SECONDARY_NAME_TOKEN.fullmatch(tok) is None:
            return False
        has_name_word = True
    return has_name_word


_PRIMARY_LOCATOR_TAIL_RE = re.compile(rf"(?:{_PAGE_LOCATOR})\Z", re.IGNORECASE)
_SECONDARY_END_YEAR_RE = re.compile(rf"(?P<year>{_YEAR_OR_ND})\Z", re.IGNORECASE)


@overload
def parse_secondary_citation_clause(
    clause: str, *, include_locator: Literal[False] = False
) -> tuple[str, str, str] | None: ...


@overload
def parse_secondary_citation_clause(
    clause: str, *, include_locator: Literal[True]
) -> tuple[str, str, str, str] | None: ...


def parse_secondary_citation_clause(
    clause: str, *, include_locator: bool = False
) -> tuple[str, str, str] | tuple[str, str, str, str] | None:
    """Parse ``<Primary Author>[,] <Year>[, p. N], cited in <secondary>`` into ``(author, year, secondary)`` (or with ``primary_locator``)."""
    if not isinstance(clause, str) or "cited" not in clause.casefold():
        return None
    parts = _CITED_IN_SEP.split(clause.strip())
    if len(parts) != 2:
        return None
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        return None
    loc_m = _PRIMARY_LOCATOR_TAIL_RE.search(left)
    if loc_m is not None:
        primary_locator = loc_m.group(0).lstrip(",: ").strip()
        left_no_loc = left[: loc_m.start()].strip()
    else:
        primary_locator = ""
        left_no_loc = left
    if not left_no_loc:
        return None
    ym = _SECONDARY_END_YEAR_RE.search(left_no_loc)
    if ym is None or ym.start() == 0:
        return None
    before = left_no_loc[: ym.start()]
    if not (before[-1].isspace() or before[-1] == ","):
        return None
    primary_author = " ".join(before.rstrip().rstrip(",").strip().split())
    primary_year = " ".join(ym.group("year").strip().split())
    if not _is_valid_primary_author(primary_author):
        return None
    if _SECONDARY_YEAR_RE.fullmatch(primary_year) is None:
        return None
    if include_locator:
        return primary_author, primary_year, primary_locator, right
    return primary_author, primary_year, right


def _parse_single_item_tail(raw_item: str) -> tuple[str, str] | None:
    match = _ITEM.fullmatch(raw_item)
    if match is None:
        return None
    label, page, non_page = match.group(2), match.group(3) or "", match.group(4) or ""
    if label is not None:
        if not is_valid_page_locator(label, page):
            return None
        return f"S{match.group(1)}", page
    if non_page:
        return f"S{match.group(1)}", " ".join(non_page.split())
    return f"S{match.group(1)}", ""


def _parse_bracket_items(inside: str) -> tuple[MarkerItem, ...] | None:
    if ";" not in inside:
        part = inside.strip()
        if not part:
            return None
        if (
            "," not in part
            and len(part) >= 3
            and part.startswith("@S")
            and part[2] != "0"
            and part[2:].isascii()
            and part[2:].isdigit()
        ):
            return (MarkerItem(part[1:], ""),)
        direct = _parse_single_item_tail(part)
        if direct is not None:
            return (MarkerItem(direct[0], direct[1]),)
        parts = [part]
    else:
        parts = [part.strip() for part in inside.split(";")]
        if not parts or any(not part for part in parts):
            return None
    items: list[MarkerItem] = []
    for part in parts:
        direct = _parse_single_item_tail(part)
        if direct is not None:
            items.append(MarkerItem(direct[0], direct[1]))
            continue
        secondary = parse_secondary_citation_clause(part, include_locator=True)
        if secondary is None:
            return None
        primary_author, primary_year, primary_locator, right = secondary
        parsed_right = _parse_single_item_tail(right)
        if parsed_right is None:
            return None
        items.append(
            MarkerItem(
                parsed_right[0],
                parsed_right[1],
                primary_author=primary_author,
                primary_year=primary_year,
                primary_locator=primary_locator,
            )
        )
    return tuple(items)


_KNOWN_AUTHOR_SPLIT_RE = re.compile(r"\s*(?:&|\band\b|,)\s*", re.IGNORECASE)
_KNOWN_AUTHOR_INITIAL_RE = re.compile(r"[A-Z]\.?")
_REF_QUICK_GATE_RE = re.compile(
    r"(?:1[6-9]|20)\d{2}|n\.d\.|no\s+date|in\s+press|forthcoming|references?|reference\s+list|bibliography|works\s+cited",
    re.IGNORECASE,
)


def _cached_find_open(
    text: str,
    opener: str,
    start: int,
    open_cache: dict[str, int],
) -> int:
    cached = open_cache.get(opener)
    if cached == -1 or (cached is not None and cached >= start):
        return cached
    pos = text.find(opener, start)
    open_cache[opener] = pos
    return pos


def _find_next_open_bracket(
    text: str,
    start: int,
    active_opens: tuple[str, ...],
    open_cache: dict[str, int],
) -> int:
    best = -1
    for opener in active_opens:
        pos = _cached_find_open(text, opener, start, open_cache)
        if pos >= 0 and (best < 0 or pos < best):
            best = pos
    return best


class _BracketIndex:
    """Single-pass bracket closer index with monotonic sweep state for O(N) parsing."""

    def __init__(self, text: str, active_opens: tuple[str, ...]) -> None:
        stacks: dict[str, list[int]] = {}
        all_opens: dict[str, list[int]] = {}
        closers: dict[int, int] = {}
        for pos, ch in enumerate(text):
            if ch in _ALL_BRACKET_CLOSE:
                stacks.setdefault(ch, []).append(pos)
                all_opens.setdefault(ch, []).append(pos)
            elif (opener := _CLOSE_TO_OPEN.get(ch)) is not None:
                stack = stacks.get(opener)
                if stack:
                    closers[stack.pop()] = pos
        self.closers = closers
        self.closed_opens: dict[str, list[int]] = {}
        self.unclosed_opens: dict[str, list[int]] = {}
        for opener in active_opens:
            positions = all_opens.get(opener)
            if not positions:
                continue
            closed: list[int] = []
            unclosed: list[int] = []
            for pos in positions:
                if pos in closers:
                    closed.append(pos)
                else:
                    unclosed.append(pos)
            if closed:
                self.closed_opens[opener] = closed
            if unclosed:
                self.unclosed_opens[opener] = unclosed
        self.sweep_idx: dict[str, int] = {opener: 0 for opener in self.closed_opens}
        self.active_closed: dict[str, list[int]] = {opener: [] for opener in self.closed_opens}
        self.unclosed_idx: dict[str, int] = {opener: 0 for opener in self.unclosed_opens}
        self.last_at = -1
        self.cjk_paren_cite_cache: dict[int, bool] = {}
        self._cited_in_spans: tuple[tuple[int, int], ...] | None = None
        self._cited_in_starts: tuple[int, ...] = ()
        self._locator_spans: tuple[tuple[int, int], ...] | None = None
        self._locator_starts: tuple[int, ...] = ()
        self._ws_start = -1
        self._ws_end = -1

    def _starts_with_marker_after_ws(
        self, text: str, start: int, end: int, *, monotonic: bool
    ) -> bool:
        if monotonic and self._ws_start <= start < self._ws_end:
            pos = self._ws_end
        else:
            limit = len(text) if monotonic else end
            pos = start
            while pos < limit and text[pos].isspace():
                pos += 1
            if monotonic:
                self._ws_start = start
                self._ws_end = pos
        return pos < end and text.startswith("@S", pos, end)

    def looks_like_cjk_paren_citation(
        self,
        text: str,
        start: int,
        end: int,
        *,
        monotonic: bool = True,
    ) -> bool:
        if self._starts_with_marker_after_ws(text, start, end, monotonic=monotonic):
            return True
        if self._cited_in_spans is None:
            spans = tuple(m.span() for m in _CITED_IN_RE.finditer(text))
            self._cited_in_spans = spans
            self._cited_in_starts = tuple(s for s, _ in spans)
        cited_idx = bisect_left(self._cited_in_starts, start)
        if cited_idx < len(self._cited_in_spans) and self._cited_in_spans[cited_idx][1] <= end:
            return True
        if self._locator_spans is None:
            spans = tuple(m.span() for m in _PAREN_CITE_LOCATOR_RE.finditer(text))
            self._locator_spans = spans
            self._locator_starts = tuple(s for s, _ in spans)
        loc_idx = bisect_left(self._locator_starts, start)
        return loc_idx < len(self._locator_spans) and self._locator_spans[loc_idx][1] <= end

    def _advance(self, at: int) -> None:
        if at == self.last_at:
            return
        closers = self.closers
        for opener, closed in self.closed_opens.items():
            active = self.active_closed[opener]
            while active and closers[active[-1]] <= at:
                active.pop()
            idx = self.sweep_idx[opener]
            length = len(closed)
            while idx < length and closed[idx] < at:
                pos = closed[idx]
                idx += 1
                if closers[pos] > at:
                    active.append(pos)
            self.sweep_idx[opener] = idx
        self.last_at = at

    def has_enclosing_nested(
        self,
        text: str,
        outer_opener: str,
        inner_start: int,
        outer_end: int,
        at: int,
        active_opens: tuple[str, ...],
    ) -> bool:
        """True when a nested open bracket in ``[inner_start, at)`` encloses ``at``."""
        self._advance(at)
        closers = self.closers
        for opener in active_opens:
            if outer_opener != "（" and opener == "（":
                if outer_end < 0:
                    continue
                active = self.active_closed.get(opener)
                if active:
                    p_inner = active[-1]
                    if p_inner >= inner_start and closers[p_inner] < outer_end:
                        cached = self.cjk_paren_cite_cache.get(p_inner)
                        if cached is None:
                            cached = self.looks_like_cjk_paren_citation(
                                text, p_inner + 1, closers[p_inner], monotonic=False
                            )
                            self.cjk_paren_cite_cache[p_inner] = cached
                        if cached:
                            return True
                continue
            active = self.active_closed.get(opener)
            if active:
                p_inner = active[-1]
                if p_inner >= inner_start and (outer_end < 0 or closers[p_inner] < outer_end):
                    return True
            if outer_end < 0:
                unclosed = self.unclosed_opens.get(opener)
                if unclosed:
                    u_idx = self.unclosed_idx[opener]
                    u_len = len(unclosed)
                    while u_idx < u_len and unclosed[u_idx] < inner_start:
                        u_idx += 1
                    self.unclosed_idx[opener] = u_idx
                    if u_idx < u_len and unclosed[u_idx] < at:
                        return True
        return False


def parse_markers(text: str) -> MarkerScan:
    """Parse strict 1-based `@S([1-9][0-9]*)` citation markers into spans and broken tokens."""
    raw_text: object = text
    if not isinstance(raw_text, str):
        return MarkerScan(text="", spans=(), broken=())
    if "@S" not in text:
        return MarkerScan(text=text, spans=(), broken=())
    spans: list[MarkerSpan] = []
    broken: list[str] = []
    active_opens = tuple(ch for ch in _ALL_OPEN_BRACKETS if ch in text)
    open_cache: dict[str, int] = {}
    bracket_index = (
        _BracketIndex(text, active_opens)
        if any(ch in _CJK_BRACKET_CLOSE for ch in active_opens)
        else None
    )
    index, length = 0, len(text)
    at = text.find("@S", 0)
    while index < length:
        if at >= 0 and at < index:
            at = text.find("@S", index)
        bracket = (
            _find_next_open_bracket(text, index, active_opens, open_cache) if active_opens else -1
        )
        if bracket < 0 and at < 0:
            break
        if at >= 0 and (bracket < 0 or at < bracket):
            if at > 0 and text[at - 1].isalnum():
                index = at + 1
                continue
            match = _NARRATIVE_MARKER.match(text, at)
            if match is not None:
                end = match.end()
                if end < length and (text[end].isalnum() or text[end] == "@"):
                    bad_end = _broken_end(text, at)
                    broken.append(text[at:bad_end])
                    index = bad_end
                else:
                    spans.append(
                        MarkerSpan(
                            at,
                            end,
                            "narrative",
                            (MarkerItem(f"S{match.group(1)}", ""),),
                            text[at:end],
                        )
                    )
                    index = end
                continue
            if text.startswith("@S", at):
                bad_end = _broken_end(text, at)
                broken.append(text[at:bad_end])
                index = bad_end
            else:
                index = at + 1
            continue
        opener = text[bracket]
        if opener == "[":
            end = text.find("]", bracket + 1)
            chunk_end = length if end < 0 else end + 1
            chunk = text[bracket:chunk_end]
            if "@S" not in chunk:
                if end < 0:
                    break
                index = chunk_end
                continue
            if end < 0:
                broken.append(chunk)
                break
            items = _parse_bracket_items(text[bracket + 1 : end])
            if items is None:
                broken.append(chunk)
            else:
                spans.append(MarkerSpan(bracket, chunk_end, "parenthetical", items, chunk))
            index = chunk_end
            continue
        inner_start = bracket + 1
        end = bracket_index.closers.get(bracket, -1) if bracket_index is not None else -1
        inner_end = length if end < 0 else end
        chunk_end = length if end < 0 else end + 1
        # `at` is already the earliest `@S` at or after `index` (and `bracket < at`).
        if at < 0 or at >= inner_end:
            if end < 0:
                index = inner_start
                continue
            index = chunk_end
            continue
        # Only descend into outer wrapper brackets when a nested bracket actually encloses `at`.
        if bracket_index is not None and bracket_index.has_enclosing_nested(
            text, opener, inner_start, end, at, active_opens
        ):
            index = inner_start
            continue
        if end < 0:
            if opener != "（" or (
                bracket_index is not None
                and bracket_index.looks_like_cjk_paren_citation(text, inner_start, inner_end)
            ):
                broken.append(text[bracket:chunk_end])
                break
            index = inner_start
            continue
        inner = text[inner_start:inner_end]
        chunk = text[bracket:chunk_end]
        parsed_anchors = parse_cjk_bracket_citation(inner, raw_marker=chunk)
        if parsed_anchors is not None:
            cjk_items = tuple(
                MarkerItem(
                    anchor.source_id,
                    anchor.page or "",
                    primary_author=anchor.primary_author,
                    primary_year=anchor.primary_year,
                )
                for anchor in parsed_anchors
            )
            spans.append(MarkerSpan(bracket, chunk_end, "parenthetical", cjk_items, chunk))
            index = chunk_end
            continue
        if opener != "（" or (
            bracket_index is not None
            and bracket_index.looks_like_cjk_paren_citation(text, inner_start, inner_end)
        ):
            broken.append(chunk)
            index = chunk_end
            continue
        # Legitimate prose aside inside full-width parentheses (e.g. （如 @S1 所述）).
        index = inner_start
    return MarkerScan(text=text, spans=tuple(spans), broken=tuple(broken))


def has_markers(text: str) -> bool:
    """True when the text contains at least one valid source marker."""
    return isinstance(text, str) and "@S" in text and parse_markers(text).has_markers


def marker_ids(text: str) -> list[str]:
    """Ordered unique short ids (`S1`, ...) from valid source markers in text."""
    return list(parse_markers(text).ids) if isinstance(text, str) and "@S" in text else []


def mask_markers(text: str) -> str:
    """Replace valid source markers in text with spaces for prose checks."""
    if not isinstance(text, str) or "@S" not in text:
        return text if isinstance(text, str) else ""
    return parse_markers(text).masked()


_QUOTE_PREFIX_RE = re.compile(r"^\s*>\s*")


def _normalize_ref_line(line: str) -> str:
    """Strip list markers and markdown emphasis from a candidate reference line."""
    text = line.strip()
    if text.startswith(">"):
        text = _QUOTE_PREFIX_RE.sub("", text)
    for _ in range(2):
        before = text
        text = _REF_LIST_NUM_PREFIX.sub("", text)
        text = _REF_LIST_BULLET_PREFIX.sub("", text)
        if "*" in text or "_" in text:
            for pattern, repl in _REF_EMPHASIS_PATTERNS:
                text = pattern.sub(repl, text)
        text = text.strip()
        if text == before:
            break
    return text


def _classify_ref_author(author_lead: str) -> Literal["initials", "org"] | None:
    lead = author_lead.strip()
    if not lead or len(lead) > 260 or any(ch in lead for ch in "?;:!"):
        return None
    for paren in _PAREN_SPAN.finditer(lead):
        if _REF_ALLOWED_AUTHOR_PAREN.fullmatch(paren.group(0).strip()) is None:
            return None
    stripped = _REF_TRAILING_AUTHOR_PAREN.sub("", lead).strip().rstrip(",").strip()
    if not stripped:
        return None
    if _REF_INITIALS_AUTHOR.fullmatch(stripped) is not None:
        return "initials"
    tokens = stripped.split()
    if not (1 <= len(tokens) <= 14):
        return None
    first_clean = tokens[0].strip(".,&()'’\"")
    if not first_clean or first_clean.casefold() in _REF_PROSE_OPENERS:
        return None
    if not first_clean[0].isupper():
        if first_clean.casefold() not in _ORG_CONNECTOR_WORDS or len(tokens) < 2:
            return None
        second_clean = tokens[1].strip(".,&()'’\"")
        if not second_clean or not second_clean[0].isupper():
            return None
    content_words: list[str] = []
    for token in tokens:
        cleaned = token.strip(".,&()'’\"")
        if not cleaned:
            continue
        folded = cleaned.casefold()
        if folded in _ORG_CONNECTOR_WORDS:
            continue
        if not cleaned[0].isupper():
            return None
        content_words.append(folded)
    if not content_words or all(word in _NON_AUTHOR_WORDS for word in content_words):
        return None
    return "org"


def _is_place_phrase(place: str) -> bool:
    main, sep, region = place.strip().partition(",")
    place_tokens = main.strip().split()
    if not (1 <= len(place_tokens) <= 4):
        return False
    first_clean = place_tokens[0].strip(".,()'")
    if not first_clean or not first_clean[0].isupper():
        return False
    if first_clean.casefold() in _PROSE_COLON_LABELS:
        return False
    for token in place_tokens:
        cleaned = token.strip(".,()'")
        if not cleaned:
            continue
        if not cleaned[0].isupper() and cleaned.casefold() not in _PLACE_CONNECTORS:
            return False
    if sep:
        region_tokens = region.strip().split()
        if not (1 <= len(region_tokens) <= 3):
            return False
        for token in region_tokens:
            cleaned = token.strip(".,()'")
            if not cleaned or not cleaned[0].isupper():
                return False
    return True


def _is_publisher_phrase(publisher: str) -> bool:
    tokens = publisher.strip().rstrip(".,").split()
    if not (1 <= len(tokens) <= 10):
        return False
    first_clean = tokens[0].strip(".,()'")
    if not first_clean:
        return False
    if not (first_clean[0].isupper() or first_clean[0].isdigit()):
        return False
    has_letter = False
    for token in tokens:
        cleaned = token.strip(".,()'’\"")
        if not cleaned:
            continue
        if any(ch.isalpha() for ch in cleaned):
            has_letter = True
        if cleaned[0].isupper() or cleaned[0].isdigit():
            continue
        if cleaned.casefold() not in _PUBLISHER_CONNECTORS:
            return False
    return has_letter


def _tail_window_start(text: str, floor: int, end: int, max_tokens: int) -> int:
    pos = end
    tokens = 0
    while pos > floor and tokens < max_tokens:
        while pos > floor and text[pos - 1].isspace():
            pos -= 1
        if pos <= floor:
            break
        while pos > floor and not text[pos - 1].isspace():
            pos -= 1
        tokens += 1
    return pos


_PLACE_SEP = re.compile(r"(?:[.,?]|\]\.?)\s+")


_MAX_PLACE_PUBLISHER_TAIL_CHARS = 250
_MAX_PLACE_PUBLISHER_COLONS = 20


def _has_place_publisher_tail(rest: str) -> bool:
    trimmed = _REF_TRAILING_LOCATOR_OR_URL.sub("", rest).strip().rstrip(".")
    if not trimmed or ":" not in trimmed:
        return False
    colon_pos = trimmed.rfind(":")
    seen_colons = 0
    while colon_pos >= 0 and seen_colons < _MAX_PLACE_PUBLISHER_COLONS:
        if len(trimmed) - colon_pos > _MAX_PLACE_PUBLISHER_TAIL_CHARS:
            break
        seen_colons += 1
        publisher = trimmed[colon_pos + 1 :]
        pub_tokens = publisher.strip().rstrip(".,").split()
        if len(pub_tokens) > 10:
            break
        prev_colon = trimmed.rfind(":", 0, colon_pos)
        if _is_publisher_phrase(publisher):
            floor = prev_colon + 1
            win_start = _tail_window_start(trimmed, floor, colon_pos, 10)
            for sep_match in _PLACE_SEP.finditer(trimmed, win_start, colon_pos):
                place = trimmed[sep_match.end() : colon_pos]
                if _is_place_phrase(place):
                    return True
        colon_pos = prev_colon
    return False


def _has_publisher_only_tail(rest: str, author_kind: str, author_lead: str) -> bool:
    stripped_rest = rest.strip().rstrip(".")
    dot_pos = stripped_rest.rfind(". ")
    if dot_pos <= 0:
        return False
    title_part = stripped_rest[:dot_pos].strip()
    publisher = stripped_rest[dot_pos + 2 :].strip()
    if len(title_part.split()) < 2 or not _is_publisher_phrase(publisher):
        return False
    if author_kind == "initials":
        return True
    clean_author = _REF_TRAILING_AUTHOR_PAREN.sub("", author_lead).strip().rstrip(",").strip()
    if publisher.casefold() == clean_author.casefold():
        return True
    pub_words = {w.strip(".,()'’\"").casefold() for w in publisher.split()}
    return bool(pub_words & _INSTITUTION_PUBLISHER_WORDS)


_UNSW_MEDIA_DESC_START_RE = re.compile(
    r"^(?:motion\s+picture|feature\s+film|film|movie|documentary|"
    r"television\s+program(?:me)?|tv\s+(?:program(?:me)?|series)|"
    r"online\s+video|podcast(?:\s+radio\s+program(?:me)?)?|audio\s+podcast|webinar)(?:,|$)",
    re.IGNORECASE,
)


def _has_unsw_publisher_place_tail(rest: str, author_kind: str, author_lead: str) -> bool:
    """True for UNSW comma-separated ``Title, Publisher[, Place].`` reference tails."""
    stripped = rest.strip()
    if not stripped.endswith("."):
        return False
    body = stripped[:-1].strip()
    parts = [segment.strip() for segment in body.split(",") if segment.strip()]
    if len(parts) < 2:
        return False
    if len(parts) >= 3:
        place = parts[-1]
        publisher = parts[-2]
        title_part = ", ".join(parts[:-2]).strip()
        if title_part and _is_place_phrase(place) and _is_publisher_phrase(publisher):
            if author_kind == "initials":
                return True
            clean_author = (
                _REF_TRAILING_AUTHOR_PAREN.sub("", author_lead).strip().rstrip(",").strip()
            )
            if publisher.casefold() == clean_author.casefold():
                return True
            pub_words = {w.strip(".,()'’\"").casefold() for w in publisher.split()}
            if bool(pub_words & _INSTITUTION_PUBLISHER_WORDS):
                return True
    if author_kind == "initials" and _is_publisher_phrase(parts[-1]):
        title_only = ", ".join(parts[:-1]).strip()
        if title_only:
            return True
    return False


def _has_reference_tail(
    rest: str,
    author_kind: str,
    author_lead: str,
    *,
    unbracketed_year: bool = False,
    unsw_comma_year: bool = False,
) -> bool:
    tail = rest.strip()
    if not tail:
        return False
    if unsw_comma_year and _UNSW_MEDIA_DESC_START_RE.match(tail) is not None:
        return True
    first = tail[0]
    if not (first.isupper() or first.isdigit() or first in "[`'\"\u2018\u201c"):
        return False
    if first in "'\"\u2018\u201c":
        close_quote = re.match(
            r"^['\"\u2018\u201c][^'\"\u2019\u201d\n]{2,}['\"\u2019\u201d](.*)$", tail
        )
        if close_quote is not None:
            after_quote = close_quote.group(1).strip()
            if author_kind == "initials":
                return True
            if re.match(r"^[.,]\s+\S", after_quote):
                return True
    if _has_place_publisher_tail(tail):
        return True
    if any(pattern.search(tail) for pattern in _REF_TAIL_STRONG_MARKERS):
        return True
    if unsw_comma_year and _has_unsw_publisher_place_tail(tail, author_kind, author_lead):
        return True
    return not unbracketed_year and _has_publisher_only_tail(tail, author_kind, author_lead)


def _is_anonymous_apa_reference_entry(normalized: str) -> bool:
    """True for APA 7th anonymous-title references like ``Title. (2022). Publisher.``."""
    match = _REF_ANON_YEAR_PERIOD.search(normalized)
    if match is None:
        return False
    title_lead = normalized[: match.start()].strip()
    if not title_lead or len(title_lead) > 260 or "@S" in title_lead:
        return False
    if not title_lead[0].isupper() or ". " in title_lead or title_lead[-1] in "?!":
        return False
    if not (1 <= len(title_lead.split()) <= 35):
        return False
    rest = normalized[match.end() :].strip()
    if not rest:
        return False
    if _has_place_publisher_tail(rest):
        return True
    if any(pattern.search(rest) for pattern in _REF_TAIL_STRONG_MARKERS):
        return True
    return _is_publisher_phrase(rest)


def _is_reference_entry(normalized: str) -> bool:
    if _has_available_ref_entry(normalized):
        return True
    if _is_anonymous_apa_reference_entry(normalized):
        return True
    for year_pattern, unbracketed, unsw_comma in (
        (_REF_YEAR_BRACKETED, False, False),
        (_REF_YEAR_UNBRACKETED, True, False),
        (_REF_YEAR_UNSW_COMMA, True, True),
    ):
        for match in year_pattern.finditer(normalized):
            author_lead = normalized[: match.start()].strip()
            if len(author_lead) > 260:
                break
            rest = normalized[match.end() :].strip()
            author_kind = _classify_ref_author(author_lead)
            if author_kind is None:
                continue
            if _has_reference_tail(
                rest,
                author_kind,
                author_lead,
                unbracketed_year=unbracketed,
                unsw_comma_year=unsw_comma,
            ):
                return True
    return False


_IS_REF_LINE_QUICK_RE = re.compile(
    r"(?:1[6-9]|20)\d{2}|n\.d\.|no\s++date|in\s++press|forthcoming",
    re.IGNORECASE,
)


def is_reference_line(line: str) -> bool:
    """Return True when a single line is a compiled bibliography/reference entry (Harvard or APA)."""
    if not isinstance(line, str) or not line.strip():
        return False
    if _IS_REF_LINE_QUICK_RE.search(line) is None:
        return False
    normalized = _normalize_ref_line(line)
    if not normalized:
        return False
    return _is_reference_entry(normalized)


_REF_YEAR_4DIGIT = re.compile(r"(?:1[6-9]|20)\d{2}")


def _reference_hits(text: str) -> list[str]:
    if "*" not in text and "_" not in text and _REF_QUICK_GATE_RE.search(text) is None:
        return []
    hits: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if _REF_HEADING.fullmatch(line):
            hits.append(line)
            continue
        low = line.casefold()
        if (
            _REF_YEAR_4DIGIT.search(line) is None
            and "n.d" not in low
            and "date" not in low
            and "press" not in low
            and "forthcoming" not in low
            and "reference" not in low
            and "bibliography" not in low
            and not ("works" in low and "cited" in low)
        ):
            continue
        normalized = _normalize_ref_line(line)
        if not normalized:
            continue
        if _REF_HEADING.fullmatch(normalized):
            hits.append(line[:120])
            continue
        inline_match = _INLINE_REF_LABEL.match(normalized)
        candidates = [normalized]
        if inline_match is not None:
            candidates.append(_normalize_ref_line(inline_match.group(1)))
        if any(_is_reference_entry(candidate) for candidate in candidates if candidate):
            hits.append(line[:120])
    return hits


def _known_author_keys(sources: Sequence[Mapping[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for entry in sources:
        raw_authors = entry.get("authors")
        if isinstance(raw_authors, list):
            for item in raw_authors:
                if isinstance(item, Mapping):
                    for field in ("family", "organisation"):
                        val = item.get(field)
                        if isinstance(val, str) and val.strip():
                            keys.add(val.strip().casefold())
        author = entry.get("author")
        if isinstance(author, str) and author.strip():
            for chunk in _KNOWN_AUTHOR_SPLIT_RE.split(author.strip()):
                cleaned = chunk.strip().rstrip(".")
                if len(cleaned) >= 2 and _KNOWN_AUTHOR_INITIAL_RE.fullmatch(cleaned) is None:
                    keys.add(cleaned.casefold())
                    keys.add(cleaned.split()[-1].casefold())
    return keys


def _is_paren_author_year(part: str) -> bool:
    cleaned = " ".join(part.split()).strip()
    if not cleaned or _PURE_DATE_PART.fullmatch(cleaned):
        return False
    match = _PAREN_AUTHOR_YEAR.fullmatch(cleaned)
    if match is None:
        return False
    words = [w.strip(".,;:") for w in match.group("author").split() if w.strip(".,;:")]
    if not words or not any(word[0].isupper() for word in words):
        return False
    return not all(word.casefold() in _NON_AUTHOR_WORDS for word in words)


def _advance_clause_start(text: str, clause_start: int, scan_from: int, end: int) -> int:
    start = clause_start
    for sep in _CLAUSE_SEP.finditer(text, scan_from, end):
        if sep.group(1) != ".":
            start = sep.end()
            continue
        dot_pos = sep.start()
        if dot_pos - start <= 2:
            if _INITIAL_BEFORE_DOT.search(text[start:dot_pos]):
                continue
        elif (
            text[dot_pos - 1].isascii()
            and text[dot_pos - 1].isupper()
            and (text[dot_pos - 2].isspace() or text[dot_pos - 2] in ".,-([/")
        ):
            continue
        if _ABBR_BEFORE_DOT.search(text, max(start, dot_pos - 16), dot_pos):
            continue
        start = sep.end()
    return start


def _strip_possessive(text: str) -> str:
    return re.sub(r"(?:['\u2019]s|['\u2019])\Z", "", text.strip())


def _joint_authors_are_non_author(who: str) -> bool:
    if "," in who and re.search(rf",\s*(?:{_DOTTED_INITIALS}|{_BARE_INITIALS})\b", who):
        return False
    if re.search(rf"\b{_DOTTED_INITIALS}\s+{_NAME_WORD}", who):
        return False
    words = [
        _strip_possessive(w).strip(".,&")
        for w in re.split(r"\s*(?:,|&|\band\b)\s*", who)
        if _strip_possessive(w).strip(".,&")
    ]
    return bool(words) and all(
        part.casefold() in _NON_AUTHOR_WORDS for chunk in words for part in chunk.split() if part
    )


def _author_year_hits(
    masked_text: str,
    sources: Sequence[Mapping[str, Any]],
    *,
    known_authors: AbstractSet[str] | None = None,
) -> list[str]:
    if "(" not in masked_text:
        return []
    hits: list[str] = []
    seen: set[str] = set()

    def record(surface: str) -> None:
        cleaned = " ".join(surface.split()).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            hits.append(cleaned)

    for match in _PAREN_SPAN.finditer(masked_text):
        parts = [part.strip() for part in match.group(1).split(";") if part.strip()]
        if parts and any(_is_paren_author_year(part) for part in parts):
            record(match.group(0))

    resolved_known: AbstractSet[str] | None = known_authors

    def _get_known() -> AbstractSet[str]:
        nonlocal resolved_known
        if resolved_known is None:
            resolved_known = _known_author_keys(sources)
        return resolved_known

    clause_start = 0
    prev_scan_end = 0
    first_match = True
    for match in _NARRATIVE_YEAR_BRACKET.finditer(masked_text):
        nl = masked_text.rfind("\n", 0 if first_match else prev_scan_end, match.start())
        if nl >= 0:
            line_start = nl + 1
            clause_start = _advance_clause_start(masked_text, line_start, line_start, match.start())
        elif first_match:
            clause_start = _advance_clause_start(masked_text, 0, 0, match.start())
        else:
            clause_start = _advance_clause_start(
                masked_text, clause_start, prev_scan_end, match.start()
            )
        first_match = False
        prev_scan_end = match.start()
        win_start = max(clause_start, match.start() - 400)
        clause = masked_text[win_start : match.start()]
        s = clause.rstrip()
        if not s:
            continue
        # None of the narrative author-year patterns cross '(' or ')' except
        # trailing '(ed.)'/'(eds.)' on _EXPLICIT_INITIALS_AFTER and trailing
        # '(ACRONYM)' on _ORG_TAIL; narrow past earlier parens so repeated-year
        # lines stay linear.
        only_org_tail = False
        close_paren = s.rfind(")")
        if close_paren >= 0:
            if len(s) - close_paren <= 3:
                open_paren = s.rfind("(", 0, close_paren)
                if open_paren >= 0:
                    if _TRAILING_ED_PAREN.fullmatch(s, open_paren) is not None:
                        barrier = max(s.rfind(")", 0, open_paren), s.rfind("(", 0, open_paren))
                        ed_clause = clause[barrier + 1 :]
                        if "," in ed_clause:
                            found = _EXPLICIT_INITIALS_AFTER.search(ed_clause)
                            if found is not None:
                                record(f"{found.group(0).strip()} {match.group(0)}")
                        continue
                    if _TRAILING_ORG_ACRONYM_PAREN.fullmatch(s, open_paren) is not None:
                        barrier = max(s.rfind(")", 0, open_paren), s.rfind("(", 0, open_paren))
                        before_open = s[barrier + 1 : open_paren].rstrip()
                        if (
                            not before_open
                            or _NAME_START_CHAR.search(before_open.rsplit(None, 1)[-1]) is None
                        ):
                            continue
                        if barrier >= 0:
                            offset = barrier + 1
                            win_start += offset
                            clause = clause[offset:]
                            s = s[offset:]
                        only_org_tail = True
            if not only_org_tail:
                if close_paren + 1 >= len(s):
                    continue
                offset = close_paren + 1
                win_start += offset
                clause = clause[offset:]
                s = s[offset:]
        if not only_org_tail:
            open_paren = s.rfind("(")
            if open_paren >= 0:
                if open_paren + 1 >= len(s):
                    continue
                offset = open_paren + 1
                win_start += offset
                clause = clause[offset:]
                s = s[offset:]

            matched_explicit = False
            if "al" in s[-6:]:
                et_al_match = _EXPLICIT_ET_AL.search(clause)
                if et_al_match is not None:
                    record(f"{et_al_match.group(0).strip()} {match.group(0)}")
                    matched_explicit = True
            if not matched_explicit:
                last_token = s.rsplit(None, 1)[-1]
                if _NAME_START_CHAR.search(last_token) is None:
                    continue
                if "&" in clause or "and" in clause:
                    joint = _match_explicit_joint(clause)
                    if joint is not None:
                        surface, who = joint
                        if not _joint_authors_are_non_author(who):
                            record(f"{surface} {match.group(0)}")
                            matched_explicit = True
            if not matched_explicit and "," in clause:
                found = _EXPLICIT_INITIALS_AFTER.search(clause)
                if found is not None:
                    record(f"{found.group(0).strip()} {match.group(0)}")
                    matched_explicit = True
            if not matched_explicit and "." in clause:
                found = _EXPLICIT_INITIALS_BEFORE.search(clause)
                if found is not None:
                    record(f"{found.group(0).strip()} {match.group(0)}")
                    matched_explicit = True
            if not matched_explicit and (
                "Dr" in clause or "Prof" in clause or "Mr" in clause or "Ms" in clause
            ):
                found = _TITLE_PREFIX.search(clause)
                if found is not None:
                    record(f"{found.group(0).strip()} {match.group(0)}")
                    matched_explicit = True
            if matched_explicit:
                continue

            year_text = match.group("year").strip()
            tail = _CAP_TAIL.search(clause)
            if tail is not None:
                raw_phrase = tail.group(0).strip()
                phrase = _strip_possessive(raw_phrase)
                words = phrase.split()
                folded = [w.casefold() for w in words]
                tail_abs_start = win_start + tail.start()
                is_single_acronym = len(words) == 1 and words[0].isupper()
                has_citation_cue = (
                    _REPORTING_VERB_AFTER.match(masked_text, match.end()) is not None
                    or _CITING_INTRO_BEFORE.search(
                        masked_text[max(clause_start, tail_abs_start - 80) : tail_abs_start]
                    )
                    is not None
                )
                is_lone_word_author = (
                    len(words) == 1
                    and folded[0] not in _NON_AUTHOR_WORDS
                    and not is_single_acronym
                    and (folded[0] not in _LONE_EVENT_WORDS or raw_phrase != phrase)
                )
                is_clause_end_two_word_person = (
                    len(words) == 2
                    and not any(w.isupper() for w in words)
                    and all(w not in _NON_AUTHOR_WORDS for w in folded)
                    and (
                        raw_phrase != phrase
                        or _CITATION_END_AFTER.match(masked_text, match.end()) is not None
                    )
                )
                if (
                    match.group("page")
                    or re.fullmatch(r"\d{4}[a-z]", year_text)
                    or year_text.casefold().startswith(
                        ("no date", "n.d.", "in press", "forthcoming")
                    )
                    or is_lone_word_author
                    or is_clause_end_two_word_person
                    or (
                        folded[-1] not in _NON_AUTHOR_WORDS
                        and not all(w in _NON_AUTHOR_WORDS for w in folded)
                        and has_citation_cue
                    )
                ):
                    record(f"{raw_phrase} {match.group(0)}")
                    continue
                if phrase.casefold() in _get_known() or (
                    len(words) <= 2 and folded[-1] in _get_known()
                ):
                    record(f"{raw_phrase} {match.group(0)}")
                    continue

        org_window = clause[-300:]
        org_match = _ORG_TAIL.search(org_window)
        if org_match is None:
            continue
        raw_org = org_match.group("org").strip()
        org_abs_start = win_start + len(clause) - len(org_window) + org_match.start()
        prefix_before_org = masked_text[max(clause_start, org_abs_start - 80) : org_abs_start]
        if raw_org.startswith("The "):
            raw_org = raw_org[4:]
            prefix_before_org = f"{prefix_before_org}the "
        org_tokens = [
            _strip_possessive(w).strip(".,&")
            for w in raw_org.split()
            if _strip_possessive(w).strip(".,&")
        ]
        content_folded = [
            w.casefold() for w in org_tokens if w.casefold() not in _ORG_CONNECTOR_WORDS
        ]
        if not content_folded or content_folded[-1] in _NON_AUTHOR_WORDS:
            continue
        if all(w in _NON_AUTHOR_WORDS for w in content_folded):
            continue
        if (
            _REPORTING_VERB_AFTER.match(masked_text, match.end()) is not None
            or _CITING_INTRO_BEFORE.search(prefix_before_org) is not None
        ):
            record(f"{org_match.group(0).strip()} {match.group(0)}")
            continue
        if raw_org.casefold() in _get_known():
            record(f"{org_match.group(0).strip()} {match.group(0)}")
    return hits


def _short_id_counts(sources: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in sources:
        ident = entry.get("short_id")
        if isinstance(ident, str) and ident.strip():
            counts[ident.strip()] = counts.get(ident.strip(), 0) + 1
    return counts


def _check_writer_text(
    text: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
    precomputed_scan: MarkerScan | None = None,
    short_id_counts: dict[str, int] | None = None,
    known_authors: AbstractSet[str] | None = None,
) -> MarkerIssue | None:
    if not text.strip():
        return None
    ref_hits = _reference_hits(text)
    if ref_hits:
        return MarkerIssue(
            code="references-from-model",
            reason=(
                "Do not supply a reference list or reference lines. "
                "The tool builds References from sources.json. "
                "Remove the reference lines and retry with source markers only."
            ),
            found=tuple(ref_hits[:5]),
        )
    scan = precomputed_scan if precomputed_scan is not None else parse_markers(text)
    if scan.broken:
        shown = ", ".join(scan.broken[:5])
        return MarkerIssue(
            code="source-marker",
            reason=(
                f"Source marker syntax is not readable ({shown}). "
                "Use [@S3], [@S3, p. 12], [@S3, pp. 12-14], [@S3; @S7], or @S3 and retry."
            ),
            found=tuple(scan.broken[:5]),
        )
    if require_known_ids and scan.spans:
        counts = short_id_counts if short_id_counts is not None else _short_id_counts(sources)
        unknown = [ident for ident in scan.ids if counts.get(ident, 0) != 1]
        if unknown:
            shown = ", ".join(unknown[:5])
            return MarkerIssue(
                code="source-marker",
                reason=(
                    f"Unknown source marker id: {shown}. "
                    "Cite only saved source ids from sources.json and retry."
                ),
                found=tuple(unknown[:5]),
            )
    if forbid_author_year or scan.spans:
        author_year = _author_year_hits(scan.masked(), sources, known_authors=known_authors)
        if author_year:
            shown = ", ".join(author_year[:5])
            return MarkerIssue(
                code="author-year",
                reason=(
                    f"Author-year citation text is not allowed ({shown}). "
                    "Write saved source markers only ([@S3], [@S3, p. 12], [@S3; @S7], or @S3) and retry."
                ),
                found=tuple(author_year[:5]),
            )
    return None


def _has_non_empty_value(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(
            (isinstance(item, str) and bool(item.strip()))
            or (isinstance(item, dict) and bool(item))
            for item in value
        )
    return isinstance(value, dict) and bool(value)


def _check_writer_pack(
    pack: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
) -> MarkerIssue | None:
    for key in _MODEL_REF_KEYS:
        if key in pack and _has_non_empty_value(pack.get(key)):
            return MarkerIssue(
                code="references-from-model",
                reason=(
                    f"Do not supply {key} from the model. "
                    "The tool builds References from sources.json. "
                    "Remove the reference lines and retry with source markers only."
                ),
                found=(key,),
            )
    counts = _short_id_counts(sources) if require_known_ids else None
    known_authors = _known_author_keys(sources)

    def _check_str(value: str) -> MarkerIssue | None:
        return _check_writer_text(
            value,
            sources,
            require_known_ids=require_known_ids,
            forbid_author_year=forbid_author_year,
            short_id_counts=counts,
            known_authors=known_authors,
        )

    title = pack.get("title")
    if isinstance(title, str) and title.strip():
        issue = _check_str(title)
        if issue is not None:
            return issue
    sections = pack.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, Mapping):
                continue
            heading = section.get("heading")
            if isinstance(heading, str):
                if _REF_HEADING.fullmatch(heading.strip()):
                    return MarkerIssue(
                        code="references-from-model",
                        reason=(
                            "Do not include a References section from the model. "
                            "The tool builds References from sources.json. "
                            "Remove that section and retry with source markers only."
                        ),
                        found=(heading.strip(),),
                    )
                if heading.strip():
                    issue = _check_str(heading)
                    if issue is not None:
                        return issue
            body = section.get("body")
            if isinstance(body, str) and body.strip():
                issue = _check_str(body)
                if issue is not None:
                    return issue
            paragraphs = section.get("paragraphs")
            if isinstance(paragraphs, list):
                for item in paragraphs:
                    if isinstance(item, str) and item.strip():
                        issue = _check_str(item)
                        if issue is not None:
                            return issue
    for kind in ("figures", "tables"):
        items = pack.get(kind)
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            continue
        for item in items:
            if not isinstance(item, Mapping):
                continue
            for field in ("title", "label", "caption", "source_note"):
                value = item.get(field)
                if isinstance(value, str) and value.strip():
                    issue = _check_str(value)
                    if issue is not None:
                        return issue
            headers = item.get("headers")
            if isinstance(headers, Sequence) and not isinstance(headers, (str, bytes)):
                for cell in headers:
                    if isinstance(cell, str) and cell.strip():
                        issue = _check_str(cell)
                        if issue is not None:
                            return issue
            rows = item.get("rows")
            if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
                for row in rows:
                    if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
                        continue
                    for cell in row:
                        if isinstance(cell, str) and cell.strip():
                            issue = _check_str(cell)
                            if issue is not None:
                                return issue
    return None


def check_writer(
    target: str | Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
    precomputed_scan: MarkerScan | None = None,
) -> MarkerIssue | None:
    """Check one model-written text or draft pack for reference lines, bad markers, or author-year citations."""
    if isinstance(target, str):
        return _check_writer_text(
            target,
            sources,
            require_known_ids=require_known_ids,
            forbid_author_year=forbid_author_year,
            precomputed_scan=precomputed_scan,
        )
    if isinstance(target, Mapping):
        return _check_writer_pack(
            target,
            sources,
            require_known_ids=require_known_ids,
            forbid_author_year=forbid_author_year,
        )


def check_writer_text(
    text: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
    precomputed_scan: MarkerScan | None = None,
) -> MarkerIssue | None:
    """Thin alias for `check_writer` on text inputs."""
    return check_writer(
        text,
        sources,
        require_known_ids=require_known_ids,
        forbid_author_year=forbid_author_year,
        precomputed_scan=precomputed_scan,
    )


def check_writer_pack(
    pack: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    require_known_ids: bool = True,
    forbid_author_year: bool = True,
) -> MarkerIssue | None:
    """Thin alias for `check_writer` on pack mappings."""
    return check_writer(
        pack,
        sources,
        require_known_ids=require_known_ids,
        forbid_author_year=forbid_author_year,
    )
