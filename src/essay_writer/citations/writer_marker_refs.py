"""Pure reference-list entry classification and detection helpers."""

from __future__ import annotations

import re
from typing import Literal

REF_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*|[-*+•]\s*)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.)]?\s*)?(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)(?:\*\*|__)?\s*+:?\s*+$",
    re.I,
)
_INLINE_REF_LABEL = re.compile(
    r"^(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*:\s+(.+)$",
    re.I,
)
_YEAR_CORE = r"(?:1[6-9]|20)\d{2}[a-z]?"
YEAR_OR_ND = rf"(?:{_YEAR_CORE}|no\s+date(?:\s+[a-z])?|n\.d\.(?:-?[a-z])?|in\s+press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?)"
MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|spring|summer|autumn|fall|winter)"
NAME_WORD = (
    r"[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u017E][^\W\d_]*(?:[-'\u2010\u2011\u2019][^\W\d_]+)*"
)
_NAME_PARTICLE = (
    r"(?:van\s+der|van\s+den|von\s+der|de\s+la|van|von|de|del|della|da|di|du|la|le|wa|bin|al-|el-)"
)
SURNAME_EXPR = (
    rf"(?:{_NAME_PARTICLE}\s+)?{NAME_WORD}(?:\s+(?:{_NAME_PARTICLE}\s+)?{NAME_WORD}){{0,2}}"
)
# Case-sensitive initial patterns: must never use re.IGNORECASE so two-letter codes (DC, UK) do not match.
DOTTED_INITIALS = r"[A-Z]\.(?:[\s\-]*[A-Z]\.?){0,5}"
# Reference-list-only stacked bare initials (e.g. UNSW ``Smith, JA``, ``Leeder, SR``).
_REF_BARE_INITIALS = r"[A-Z](?:[\s\-]*[A-Z]){0,5}(?![^\W\d_])"
PAREN_SPAN = re.compile(r"\(([^()\n]+)\)")

_REF_LIST_NUM_PREFIX = re.compile(r"^\s*(?:\(\d{1,3}\)|\[\d{1,3}\]|\d{1,3}[.)])\s+")
_REF_LIST_BULLET_PREFIX = re.compile(r"^\s*[-*+•–—]\s+")
_QUOTE_PREFIX_RE = re.compile(r"^\s*>\s*")
_REF_EMPHASIS_PATTERNS = (
    (re.compile(r"\*\*([^*\n]+)\*\*"), r"\1"),
    (re.compile(r"__([^_\n]+)__"), r"\1"),
    (re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)"), r"\1"),
    (re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)"), r"\1"),
)
_REF_YEAR_BRACKETED = re.compile(
    rf"\(\s*{YEAR_OR_ND}(?:,\s*{MONTHS}(?:\s+\d{{1,2}})?)?\s*\)[.,]?", re.I
)
_REF_ANON_YEAR_PERIOD = re.compile(
    rf"\.\s++\(\s*{YEAR_OR_ND}(?:,\s*{MONTHS}(?:\s+\d{{1,2}})?)?\s*\)\.\s++", re.I
)
_REF_YEAR_UNBRACKETED = re.compile(rf",\s*{YEAR_OR_ND}\.", re.I)
_REF_YEAR_UNSW_COMMA = re.compile(rf"(?<=\s){YEAR_OR_ND},(?=\s)", re.I)
_REF_ALLOWED_AUTHOR_PAREN = re.compile(
    r"\(\s*(?:eds?|comp|trans)\.?\s*\)|\(\s*[A-Z][A-Z0-9&.\-]{1,15}\s*\)"
)
_REF_TRAILING_AUTHOR_PAREN = re.compile(
    r"(?:\s*(?:\(\s*(?:eds?|comp|trans)\.?\s*\)|\(\s*[A-Z][A-Z0-9&.\-]{1,15}\s*\)))+\s*$"
)
_REF_INITIALS_AUTHOR = re.compile(
    rf"^{SURNAME_EXPR},\s*(?:{DOTTED_INITIALS}|{_REF_BARE_INITIALS})(?:\s*(?:,|&|\band\b|et\s+al\.?).*)?\Z"
)
_REF_YEAR_PAREN = re.compile(rf"\(\s*{YEAR_OR_ND}\s*\)", re.I)
_REF_AVAILABLE_AT = re.compile(r"\bAvailable\s+at:\s*(?:doi:|https?://)", re.I)
_REF_RETRIEVED_FROM = re.compile(r"\bRetrieved\s+from\s+https?://", re.I)
_REF_RETRIEVED_DATE_FROM = re.compile(r"\bRetrieved\s++[^,\n]{3,40},\s*+from\s++https?://\S+", re.I)
_REF_ACCESSED = re.compile(r"\(\s*+(?:Accessed|Viewed):?\s*+[^)\s\n][^)\n]{0,120}\)", re.I)
_REF_UNSW_ACCESSED = re.compile(
    r",\s*+(?:accessed|viewed)\s++[^,\n]{4,45}(?:,\s*+<?https?://[^\s<>\"']{4,300}>?|\s++from\s++\S+)",
    re.I,
)
_REF_URL_OR_DOI = re.compile(r"\b(?:doi:|https?://)", re.I)
_AVAIL_TAIL_PATTERNS = (
    _REF_AVAILABLE_AT,
    _REF_RETRIEVED_FROM,
    _REF_RETRIEVED_DATE_FROM,
    _REF_UNSW_ACCESSED,
)
_REF_PROSE_OPENERS = frozenset(
    "in on at by from since during after before until between for with as although however while when where because despite whereas following according see note example figure table section chapter".split()
)
ORG_CONNECTOR_WORDS = frozenset(
    "of the for and & in on to at by with de del la le les des du van von der den da di wa et al ed eds".split()
)
_PUBLISHER_CONNECTORS = frozenset(
    "and & of for the in on de la van von et al by at to du des".split()
)
_PLACE_CONNECTORS = frozenset("and & of on upon de la del am im the".split())
_PROSE_COLON_LABELS = frozenset(
    "note source sources example examples summary conclusion warning question answer result results reason method step case section table figure box tip update focus context scope aim goal issue point factor lesson finding theme claim view evidence outcome impact limit risk gap rule law act bill plan draft phase stage part chapter available accessed viewed retrieved doi http https".split()
)
_INSTITUTION_PUBLISHER_WORDS = frozenset(
    "press publishing publishers publications university books organization organisation institute association commission agency department ministry council authority programme program foundation society bank fund limited ltd inc".split()
)
NON_AUTHOR_WORDS = _REF_PROSE_OPENERS | frozenset(
    "a act agreement an april around august autumn bank basin bill brief budget census chapter charter circa city code compact conference convention council court crisis december declaration delta directive downturn draft drought earthquake edition fall february figure flood forum framework friday fund guide handbook hurricane index initiative into january journal july june law list manual march may model monday note november october of order outbreak over overall pandemic plan policy press program programme project protocol recession regulation report review river rule saturday sea section september spring standard state states strategy study summer summit sunday survey table that the these this those through thursday times to treaty tuesday under union update version war wednesday winter".split()
)
_REF_TRAILING_LOCATOR_OR_URL = re.compile(
    r"(?:,\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?|\.\s*(?:Available\s+at:|Retrieved\s+from|doi:|https?://|\(\s*(?:Accessed|Viewed))[^\n]*)\.?\s*$",
    re.IGNORECASE,
)
_REF_TAIL_STRONG_MARKERS = (
    re.compile(r",\s*+\d++\s*+\(\s*+\d++[^)\n]{0,40}\)"),
    re.compile(r",\s*pp?\.\s*\d+", re.I),
    re.compile(r"\(\s*pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?\s*\)", re.I),
    re.compile(r",\s*\d+\s*,\s*\d+\s*[-–—]\s*\d+\.?\s*$"),
    re.compile(r"\bvol\.\s*\d+", re.I),
    re.compile(r"\bno\.\s*\d+", re.I),
    re.compile(r"\bAvailable\s+at:\s*\S+", re.I),
    re.compile(r"\bRetrieved\s+from\s+\S+", re.I),
    _REF_RETRIEVED_DATE_FROM,
    _REF_UNSW_ACCESSED,
    re.compile(r"\bdoi:\s*\S+", re.I),
    re.compile(r"\bhttps?://\S+", re.I),
    _REF_ACCESSED,
    re.compile(
        r"\[\s*(?:Online|e-?book|PDF|Large\s+language\s+model|Computer\s+software|Mobile\s+app)\s*\]",
        re.I,
    ),
    re.compile(r"\b(?:\d+(?:st|nd|rd|th)|rev\.?|revised)\s+edn?\.?\b", re.I),
    re.compile(r"\b(?:Cat\.?\s+no\.|Report\s+No\.?)\s+\S+", re.I),
    re.compile(r"\b(?:PhD|DPhil|Master'?s|Doctoral|MA|MSc)\s+(?:thesis|dissertation)\b", re.I),
    re.compile(r",\s*paper\s+presented\s+at\s+\S+", re.I),
    re.compile(
        r"(?:^|,\s*)(?:motion\s+picture|feature\s+film|film|movie|documentary|television\s+program(?:me)?|tv\s+(?:program(?:me)?|series)|online\s+video|podcast(?:\s+radio\s+program(?:me)?)?|audio\s+podcast|webinar),",
        re.I,
    ),
    re.compile(
        r",\s*+[A-Za-z0-9/.-][A-Za-z0-9/ .-]{0,39}\s++(?-i:post|tweet|status\s++update|reel),"
    ),
    re.compile(r"(?:[.,]\s+)in\s+[^\n]{2,80}\(\s*eds?\.?\s*\)", re.I),
)
_REF_QUICK_GATE_RE = re.compile(
    r"(?:1[6-9]|20)\d{2}|n\.d\.|no\s+date|in\s+press|forthcoming|references?|reference\s+list|bibliography|works\s+cited",
    re.I,
)
_PLACE_SEP = re.compile(r"(?:[.,?]|\]\.?)\s+")
_MAX_PLACE_PUBLISHER_TAIL_CHARS = 250
_MAX_PLACE_PUBLISHER_COLONS = 20
_UNSW_MEDIA_DESC_START_RE = re.compile(
    r"^(?:motion\s+picture|feature\s+film|film|movie|documentary|television\s+program(?:me)?|tv\s+(?:program(?:me)?|series)|online\s+video|podcast(?:\s+radio\s+program(?:me)?)?|audio\s+podcast|webinar)(?:,|$)",
    re.I,
)
_IS_REF_LINE_QUICK_RE = re.compile(
    r"(?:1[6-9]|20)\d{2}|n\.d\.|no\s++date|in\s++press|forthcoming", re.I
)
_REF_LINE_HINTS = ("n.d", "date", "press", "forthcoming", "reference", "bibliography")
_REF_YEAR_4DIGIT = re.compile(r"(?:1[6-9]|20)\d{2}")


def has_available_ref_entry(normalized: str) -> bool:
    for year_re in (_REF_YEAR_PAREN, _REF_YEAR_UNSW_COMMA):
        match = year_re.search(normalized)
        if match is None:
            continue
        tail = normalized[match.end() :]
        if any(p.search(tail) for p in _AVAIL_TAIL_PATTERNS) or (
            _REF_ACCESSED.search(tail) and _REF_URL_OR_DOI.search(tail)
        ):
            return True
    return False


def normalize_ref_line(line: str) -> str:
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


def classify_ref_author(author_lead: str) -> Literal["initials", "org"] | None:
    lead = author_lead.strip()
    if not lead or len(lead) > 260 or any(ch in lead for ch in "?;:!"):
        return None
    if any(
        _REF_ALLOWED_AUTHOR_PAREN.fullmatch(p.group(0).strip()) is None
        for p in PAREN_SPAN.finditer(lead)
    ):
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
    if not first_clean[0].isupper() and (
        first_clean.casefold() not in ORG_CONNECTOR_WORDS
        or len(tokens) < 2
        or not (s := tokens[1].strip(".,&()'’\""))
        or not s[0].isupper()
    ):
        return None
    content_words: list[str] = []
    for token in tokens:
        cleaned = token.strip(".,&()'’\"")
        if not cleaned:
            continue
        folded = cleaned.casefold()
        if folded in ORG_CONNECTOR_WORDS:
            continue
        if not cleaned[0].isupper():
            return None
        content_words.append(folded)
    if not content_words or all(word in NON_AUTHOR_WORDS for word in content_words):
        return None
    return "org"


def is_place_phrase(place: str) -> bool:
    main, sep, region = place.strip().partition(",")
    place_tokens = main.strip().split()
    if not (
        1 <= len(place_tokens) <= 4
        and (first := place_tokens[0].strip(".,()'"))
        and first[0].isupper()
        and first.casefold() not in _PROSE_COLON_LABELS
        and all(
            not (c := t.strip(".,()'")) or c[0].isupper() or c.casefold() in _PLACE_CONNECTORS
            for t in place_tokens
        )
    ):
        return False
    if sep:
        region_tokens = region.strip().split()
        return 1 <= len(region_tokens) <= 3 and all(
            (c := t.strip(".,()'")) and c[0].isupper() for t in region_tokens
        )
    return True


def is_publisher_phrase(publisher: str) -> bool:
    tokens = publisher.strip().rstrip(".,").split()
    if not (1 <= len(tokens) <= 10):
        return False
    first_clean = tokens[0].strip(".,()'")
    if not first_clean or not (first_clean[0].isupper() or first_clean[0].isdigit()):
        return False
    cleaned_tokens = [c for t in tokens if (c := t.strip(".,()'’\""))]
    return any(any(ch.isalpha() for ch in c) for c in cleaned_tokens) and all(
        c[0].isupper() or c[0].isdigit() or c.casefold() in _PUBLISHER_CONNECTORS
        for c in cleaned_tokens
    )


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


def has_place_publisher_tail(rest: str) -> bool:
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
        if len(publisher.strip().rstrip(".,").split()) > 10:
            break
        prev_colon = trimmed.rfind(":", 0, colon_pos)
        if is_publisher_phrase(publisher):
            win_start = _tail_window_start(trimmed, prev_colon + 1, colon_pos, 10)
            for sep_match in _PLACE_SEP.finditer(trimmed, win_start, colon_pos):
                if is_place_phrase(trimmed[sep_match.end() : colon_pos]):
                    return True
        colon_pos = prev_colon
    return False


def _is_org_self_or_institution_publisher(publisher: str, author_lead: str) -> bool:
    clean_author = _REF_TRAILING_AUTHOR_PAREN.sub("", author_lead).strip().rstrip(",").strip()
    return publisher.casefold() == clean_author.casefold() or bool(
        {w.strip(".,()'’\"").casefold() for w in publisher.split()} & _INSTITUTION_PUBLISHER_WORDS
    )


def has_publisher_only_tail(rest: str, author_kind: str, author_lead: str) -> bool:
    stripped_rest = rest.strip().rstrip(".")
    dot_pos = stripped_rest.rfind(". ")
    if dot_pos <= 0:
        return False
    title_part = stripped_rest[:dot_pos].strip()
    publisher = stripped_rest[dot_pos + 2 :].strip()
    if len(title_part.split()) < 2 or not is_publisher_phrase(publisher):
        return False
    return author_kind == "initials" or _is_org_self_or_institution_publisher(
        publisher, author_lead
    )


def has_unsw_publisher_place_tail(rest: str, author_kind: str, author_lead: str) -> bool:
    """True for UNSW comma-separated ``Title, Publisher[, Place].`` reference tails."""
    stripped = rest.strip()
    if not stripped.endswith("."):
        return False
    parts = [segment.strip() for segment in stripped[:-1].strip().split(",") if segment.strip()]
    if len(parts) < 2:
        return False
    if len(parts) >= 3:
        place, publisher, title_part = parts[-1], parts[-2], ", ".join(parts[:-2]).strip()
        if title_part and is_place_phrase(place) and is_publisher_phrase(publisher):
            if author_kind == "initials" or _is_org_self_or_institution_publisher(
                publisher, author_lead
            ):
                return True
    return bool(
        author_kind == "initials"
        and is_publisher_phrase(parts[-1])
        and ", ".join(parts[:-1]).strip()
    )


def _has_quote_title_tail(tail: str, author_kind: str) -> bool:
    close_quote = re.match(
        r"^['\"\u2018\u201c][^'\"\u2019\u201d\n]{2,}['\"\u2019\u201d](.*)$", tail
    )
    return close_quote is not None and (
        author_kind == "initials" or bool(re.match(r"^[.,]\s+\S", close_quote.group(1).strip()))
    )


def has_reference_tail(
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
    if first in "'\"\u2018\u201c" and _has_quote_title_tail(tail, author_kind):
        return True
    if has_place_publisher_tail(tail) or any(p.search(tail) for p in _REF_TAIL_STRONG_MARKERS):
        return True
    if unsw_comma_year and has_unsw_publisher_place_tail(tail, author_kind, author_lead):
        return True
    return not unbracketed_year and has_publisher_only_tail(tail, author_kind, author_lead)


def is_anonymous_apa_reference_entry(normalized: str) -> bool:
    """True for APA 7th anonymous-title references like ``Title. (2022). Publisher.``."""
    match = _REF_ANON_YEAR_PERIOD.search(normalized)
    if match is None:
        return False
    title_lead = normalized[: match.start()].strip()
    if not title_lead or len(title_lead) > 260 or "@S" in title_lead:
        return False
    if (
        not title_lead[0].isupper()
        or ". " in title_lead
        or title_lead[-1] in "?!"
        or not (1 <= len(title_lead.split()) <= 35)
    ):
        return False
    rest = normalized[match.end() :].strip()
    if not rest:
        return False
    return (
        has_place_publisher_tail(rest)
        or any(pattern.search(rest) for pattern in _REF_TAIL_STRONG_MARKERS)
        or is_publisher_phrase(rest)
    )


def is_reference_entry(normalized: str) -> bool:
    if has_available_ref_entry(normalized) or is_anonymous_apa_reference_entry(normalized):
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
            author_kind = classify_ref_author(author_lead)
            if author_kind is not None and has_reference_tail(
                rest,
                author_kind,
                author_lead,
                unbracketed_year=unbracketed,
                unsw_comma_year=unsw_comma,
            ):
                return True
    return False


def is_reference_line(line: str) -> bool:
    """Return True when a single line is a compiled bibliography/reference entry (Harvard or APA)."""
    if not isinstance(line, str) or not line.strip() or _IS_REF_LINE_QUICK_RE.search(line) is None:
        return False
    normalized = normalize_ref_line(line)
    return bool(normalized) and is_reference_entry(normalized)


def reference_hits(text: str) -> list[str]:
    if "*" not in text and "_" not in text and _REF_QUICK_GATE_RE.search(text) is None:
        return []
    hits: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if REF_HEADING.fullmatch(line):
            hits.append(line)
            continue
        low = line.casefold()
        if (
            _REF_YEAR_4DIGIT.search(line) is None
            and not any(hint in low for hint in _REF_LINE_HINTS)
            and not ("works" in low and "cited" in low)
        ):
            continue
        normalized = normalize_ref_line(line)
        if not normalized:
            continue
        if REF_HEADING.fullmatch(normalized):
            hits.append(line[:120])
            continue
        inline_match = _INLINE_REF_LABEL.match(normalized)
        candidates = [normalized]
        if inline_match is not None:
            candidates.append(normalize_ref_line(inline_match.group(1)))
        if any(is_reference_entry(candidate) for candidate in candidates if candidate):
            hits.append(line[:120])
    return hits
