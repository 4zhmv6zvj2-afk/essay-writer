"""Citation tokens, word counts, and Harvard Referencing lines.

Lines contain only fields the caller already gathered or read from an opened
file. Missing pages, DOIs, and access dates are left out. The stage 9 line
is Harvard Referencing: heading References, Available at: https://doi.org/,
and an italic journal or report title.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from camp_cite.names import fold_name as fold_name
from essay_writer.citations.writer_markers import mask_markers
from essay_writer.research.sources import family_name

_EMPHASIS = re.compile(r"[*`]+|(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])")
_WORD_TOKEN = re.compile(r"(?i)\bwords?\b")
_RANGE = re.compile(r"(\d[\d,]*)\s*(?:–|-|—|to)\s*(\d[\d,]*)")
_STATED_COUNT = re.compile(
    r"(?i)\b(\d[\d,]*)[ \t]+words?\b(?![ \t]+(?:limit|count|length|band|target|budget)\b)"
)
_SECTION_NEAR = re.compile(
    r"(?i)\b(?:each|per|every)\s+(?:entry|section|part)\b|\bper[- ]entry\b|\beach entry\b"
)
_COMPONENT_LABEL = re.compile(
    r"(?i)(?:^|[\n;,.])\s*(?:[-*•]\s*)?"
    r"(?:part\s+[a-z0-9]+|section\s+[a-z0-9]+|task\s+[a-z0-9]+|question\s+[a-z0-9]+|"
    r"abstract|executive\s+summary|introduction|conclusion|methodology|literature\s+review|"
    r"reference\s+list|references|bibliography|appendix|appendices|title\s+page|cover\s+page)"
    r"\s*(?::|[-–—]|\()"
)
_COMPONENT_SUBJECT = re.compile(
    r"(?i)^\s*(?:[-*•]\s*)?(?:(?:the|a|an|your|its|this|that)\s+)?"
    r"(?:part\s+[a-z0-9]+|section\s+[a-z0-9]+|task\s+[a-z0-9]+|"
    r"abstract|executive\s+summary|introduction|conclusion|reference\s+list|"
    r"references|bibliography|appendix|appendices)\b"
)
_NON_TOTAL_PREFIX = re.compile(
    r"(?i)\b(?:per|every|for\s+each|under|below|fewer\s+than|less\s+than|over\s+by|exceeds?\s+by)\s*$"
)
_PENALTY_CUE = re.compile(
    r"(?i)(?:-\s*\d+(?:\.\d+)?\s*%|\bpenalt(?:y|ies)|penalis|penaliz|deduct(?:ed|ion)?\b)"
)
_RANGE_NON_WORD_BEFORE = re.compile(
    r"(?i)\b(?:year|academic\s+year|period|era|cohort|session|grade|mark|band|score|scale)\b[^.;!?\n]{0,20}$"
)
_EXPLICIT_TOLERANCE = re.compile(
    r"(?i)(?:±|\+\s*+/\s*+-|plus\s++or\s++minus)\s*+(\d{1,2}(?:\.\d+)?)\s*+%"
)
_TOLERANCE_NEGATED = re.compile(
    r"(?i)(?:\b(?:no|without(?:\s++(?:any|a))?)\s++(?:\+\s*+/\s*+-|±|\+)\s*+\d|"
    r"(?:\+\s*+/\s*+-|±|\+)\s*+\d{1,2}(?:\.\d+)?\s*+%\s*+"
    r"(?:(?:leeway|allowance|tolerance|margin|buffer|overrun|rule|policy)\s++)?"
    r"(?:does\s++not|do\s++not|will\s++not|shall\s++not|cannot|doesn['’]t|won['’]t)\s++apply\b)"
)
_CITATIONS_COUNT = re.compile(
    r"(?i)(?:"
    r"\bin-text\s++citations?\s++(?:counts?|(?:(?:are|is)\s++)?(?:included|counted))\b"
    r"|(?<!\bnot\s)\binclud(?:e|es|ed|ing)\s++(?:all\s++)?in-text\s++citations?\b"
    r"|\bcitations?\s++(?:(?:are|is)\s++(?:included|counted)|counts?)\s++(?:in|towards?)\s++(?:the\s++)?word\s++(?:count|limit)\b"
    r")"
)
_CITATIONS_EXCLUDE = re.compile(
    r"(?i)(?:(?<!\bnot\s)\bexclud(?:e|es|ed|ing)\b|\b(?:do\s++)?not\s++count\b|\bnot\s++includ(?:e|es|ed|ing)\b)"
    r"[^.;!?\n]{0,48}\bin-text\s++citations?\b"
    r"|\bin-text\s++citations?\b[^.;!?\n]{0,48}"
    r"(?:(?<!\bnot\s)\bexclud(?:e|es|ed|ing)\b|\b(?:do\s++)?not\s++count\b|\bnot\s++includ(?:e|es|ed|ing)\b)"
)
_STRICT_MAX_GLOBAL = re.compile(
    r"(?i)(?:"
    r"\b(?:strict|hard|absolute)\s++(?:(?:maximum|max|upper)\s++)?word\s++(?:limit|count|length)\b"
    r"|\bword\s++(?:limit|count|length)\s++is\s++(?:an?\s++)?"
    r"(?:strict|hard|absolute)\s++(?:maximum|max|upper\s++limit|limit|cap)\b"
    r"|(?:\+\s*+/\s*+-|±|\+)\s*+10\s*+%\s*+"
    r"(?:(?:leeway|allowance|tolerance|margin|buffer|overrun|rule|policy)\s++)?"
    r"(?:does\s++not|do\s++not|will\s++not|shall\s++not|cannot|doesn['’]t|won['’]t)\s++apply\b"
    r"|\b10\s*+%\s*+(?:leeway|allowance|tolerance|margin|buffer|overrun)\s++"
    r"(?:does\s++not|do\s++not|will\s++not|shall\s++not|cannot|doesn['’]t|won['’]t)\s++apply\b"
    r"|\b(?:no|without(?:\s++(?:any|a))?)\s++(?:\+\s*+/\s*+-|±|\+)\s*+10\s*+%"
    r"|\b(?:no|without(?:\s++(?:any|a))?)\s++10\s*+%\s*+"
    r"(?:leeway|allowance|tolerance|margin|buffer|overrun)\b"
    r"|\b(?:no|without(?:\s++any)?)\s++word[- ](?:count|limit)\s++"
    r"(?:leeway|allowance|tolerance|overrun)\b"
    r")"
)
_STRICT_MAX_BEFORE = re.compile(
    r"(?i)(?:"
    r"\b(?:max(?:imum)?|strict|hard)\s++(?:word\s++)?(?:count|limit|length)\b[^.;!?\n]{0,48}$"
    r"|\b(?:max(?:imum)?(?:\s++(?:of|is))?|strict(?:ly)?(?:\s++max(?:imum)?)?|"
    r"must\s++not\s++exceed|should\s++not\s++exceed|cannot\s++exceed|may\s++not\s++exceed|"
    r"not\s++(?:to\s++)?exceed(?:ing)?|no\s++more\s++than|at\s++most|capped\s++at|"
    r"up\s++to\s++a\s++max(?:imum)?\s++of)\s*+(?::\s*+)?(?:about\s++|approximately\s++)?$"
    r")"
)
_STRICT_MAX_AFTER = re.compile(
    r"(?i)^\s*+(?:[,;:\-(]|\bis\s++a\b)?\s*+"
    r"(?:(?:strict|hard|absolute)\s++)?max(?:imum)?(?:\s*+[,;.)]|\s*+$)"
)
_STRICT_MIN_BEFORE = re.compile(
    r"(?i)(?:"
    r"\bmin(?:imum)?\s++(?:word\s++)?(?:count|limit|length)\b[^.;!?\n]{0,48}$"
    r"|\b(?:min(?:imum)?(?:\s++(?:of|is))?|at\s++least|"
    r"no\s++(?:less|fewer)\s++than|not\s++(?:less|fewer)\s++than)\s*+(?::\s*+)?$"
    r")"
)
_STRICT_MIN_AFTER = re.compile(
    r"(?i)^\s*+(?:[,;:\-(]|\bis\s++a\b)?\s*+min(?:imum)?(?:\s*+[,;.)]|\s*+$)"
)


def citations_excluded_from_text(text: str) -> bool | None:
    """Whether text states that in-text citations are excluded (True) or counted (False)."""
    if not isinstance(text, str) or not text.strip():
        return None
    if _CITATIONS_COUNT.search(text):
        return False
    if _CITATIONS_EXCLUDE.search(text):
        return True
    return None


def _count_token(token: str) -> int:
    return int(token.replace(",", ""))


def decode_stored_text(raw: bytes) -> str:
    """Decode a text file. UTF-8, UTF-16, and UTF-32 are accepted when a BOM marks them.

    Other encodings raise UnicodeDecodeError. The caller says to re-save as UTF-8.
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return raw.decode("utf-32")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8")


def unmarked_labels(text: str) -> str:
    """Drop markdown emphasis so Genre, Format, and Question labels can be read.

    **Genre:** report and *Format:* essay are the same labels as the plain lines.
    Intra-word underscores (such as BUS_501) are preserved. The stored brief is unchanged.
    """
    if not isinstance(text, str) or not text:
        return ""
    return "\n".join(_EMPHASIS.sub("", line) for line in text.splitlines())


def _sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    """Bounds (start, end) of the sentence or line containing ``pos``."""
    floor = max(0, pos - 400)
    ceil = min(len(text), pos + 400)
    left = text.rfind("\n", floor, pos)
    if left == -1:
        left = floor - 1
    for sep in (".", "!", "?", ";"):
        idx = pos
        while True:
            found = text.rfind(sep, max(floor, left + 1), idx)
            if found == -1:
                break
            if (
                sep == "."
                and found > 0
                and found + 1 < len(text)
                and text[found - 1].isdigit()
                and text[found + 1].isdigit()
            ):
                idx = found
                continue
            left = max(left, found)
            break
    start = left + 1
    right = ceil
    nl = text.find("\n", pos, right)
    if nl != -1:
        right = min(right, nl)
    for sep in (".", "!", "?", ";"):
        idx = pos
        while idx < right:
            found = text.find(sep, idx, right)
            if found == -1:
                break
            if (
                sep == "."
                and found > 0
                and found + 1 < len(text)
                and text[found - 1].isdigit()
                and text[found + 1].isdigit()
            ):
                idx = found + 1
                continue
            right = found
            break
    return start, right


def _is_component_sentence(sentence: str, local_start: int | None = None) -> bool:
    if re.search(r"(?i)\b(?:not\s+counted|excluded|not\s+included)\b", sentence):
        return False
    head = sentence if local_start is None else sentence[:local_start]
    if _COMPONENT_LABEL.search(head):
        return True
    if _COMPONENT_SUBJECT.match(sentence):
        return True
    return False


def _count_role(text: str, start: int, end: int) -> str:
    """Classify a word-count match as 'section', 'component', 'non_total', or 'total'."""
    sent_start, sent_end = _sentence_bounds(text, start)
    sentence = text[sent_start:sent_end]
    local_start = start - sent_start
    local_end = end - sent_start
    before = sentence[:local_start]
    if _NON_TOTAL_PREFIX.search(before):
        return "non_total"
    if _PENALTY_CUE.search(sentence) and local_end <= len(sentence):
        raw_num = _STATED_COUNT.match(sentence[local_start:local_end])
        if raw_num is not None and _count_token(raw_num.group(1)) <= 500:
            return "non_total"
    window = text[sent_start : min(len(text), end + 40)]
    if _SECTION_NEAR.search(window):
        return "section"
    if _is_component_sentence(sentence, local_start):
        return "component"
    return "total"


def _matches_for(text: str, pattern: re.Pattern[str], role: str) -> list[re.Match[str]]:
    matches = list(pattern.finditer(text))
    classified = [(match, _count_role(text, match.start(), match.end())) for match in matches]
    sectionish = [m for m, kind in classified if kind == "section"]
    totals = [m for m, kind in classified if kind == "total"]
    if role == "section":
        return sectionish
    if totals:
        return totals
    return []


def _sentence_has_explicit_tolerance(sentence: str) -> float | None:
    if _TOLERANCE_NEGATED.search(sentence):
        return None
    match = _EXPLICIT_TOLERANCE.search(sentence)
    if match is None:
        return None
    pct = float(match.group(1))
    if 0.0 < pct <= 50.0:
        return pct / 100.0
    return None


def _has_global_strict_max(text: str) -> bool:
    for raw_line in text.splitlines():
        for sentence in re.split(r"(?<!\d)[.!?]+(?!\d)", raw_line):
            if not sentence.strip():
                continue
            if _SECTION_NEAR.search(sentence) or _is_component_sentence(sentence):
                continue
            if _STRICT_MAX_GLOBAL.search(sentence):
                return True
    return False


def _is_strict_max(text: str, stated_match: re.Match[str], *, allow_global: bool) -> bool:
    """True when the brief explicitly states a strict maximum / no +10% leeway."""
    sent_start, sent_end = _sentence_bounds(text, stated_match.start())
    sentence = text[sent_start:sent_end]
    start = stated_match.start()
    end = stated_match.end()
    line_start = text.rfind("\n", 0, start)
    sent_left = max(
        text.rfind(".", max(0, start - 80), start),
        text.rfind("!", max(0, start - 80), start),
        text.rfind("?", max(0, start - 80), start),
    )
    before_start = max(0, start - 80, sent_left + 1)
    if line_start >= before_start:
        prev_line_start = text.rfind("\n", 0, line_start) + 1
        prev_line = text[prev_line_start:line_start].strip()
        if not prev_line or _STATED_COUNT.search(prev_line):
            before_start = line_start + 1
        else:
            before_start = max(before_start, prev_line_start)
    before = text[before_start:start]
    if _STRICT_MAX_BEFORE.search(before.replace("\n", " ")):
        return True
    after_limit = min(len(text), end + 80)
    after_end = after_limit
    for sep in ("\n", ".", "!", "?"):
        idx = text.find(sep, end, after_end)
        if idx != -1:
            after_end = idx
    after = text[end:after_end]
    if _STRICT_MAX_AFTER.search(after) is not None:
        return True
    if allow_global and _sentence_has_explicit_tolerance(sentence) is None:
        return _has_global_strict_max(text)
    return False


def _is_strict_min(text: str, stated_match: re.Match[str]) -> bool:
    """True when the stated count is an explicit minimum bound (e.g. 'minimum 2,000 words')."""
    sent_start, sent_end = _sentence_bounds(text, stated_match.start())
    before = text[sent_start : stated_match.start()]
    if _STRICT_MIN_BEFORE.search(before):
        return True
    after = text[stated_match.end() : sent_end]
    return _STRICT_MIN_AFTER.search(after) is not None


def _is_plausible_word_range(sentence: str, found: re.Match[str], left: int, right: int) -> bool:
    if right <= left:
        return False
    after = sentence[found.end() :]
    before = sentence[: found.start()]
    if re.match(r"^\s*%", after):
        return False
    if _NON_TOTAL_PREFIX.search(before):
        return False
    directly_words = re.match(r"(?i)^\s*words?\b", after) is not None
    if right <= 100 and not directly_words:
        return False
    if (
        1900 <= left <= 2100
        and 1900 <= right <= 2100
        and (right - left) <= 20
        and not directly_words
    ):
        return False
    if not directly_words and _RANGE_NON_WORD_BEFORE.search(before):
        return False
    return True


def _band_from_matches(
    text: str,
    word_matches: list[re.Match[str]],
    stated_matches: list[re.Match[str]],
    *,
    allow_global_strict: bool = False,
) -> dict[str, Any]:
    """One band. A bare count uses the ten-percent band (or stated ±X%). A printed range wins."""
    rules: dict[str, Any] = {}
    low: int | None = None
    high: int | None = None
    for match in word_matches:
        sent_start, sent_end = _sentence_bounds(text, match.start())
        sentence = text[sent_start:sent_end]
        for found in _RANGE.finditer(sentence):
            left = _count_token(found.group(1))
            right = _count_token(found.group(2))
            if left > right:
                left, right = right, left
            if not _is_plausible_word_range(sentence, found, left, right):
                continue
            low, high = left, right
            break
        if low is not None:
            break
    stated: int | None = None
    if stated_matches:
        stated = _count_token(stated_matches[0].group(1))
    if low is None and stated is not None and stated > 0:
        sent_start, sent_end = _sentence_bounds(text, stated_matches[0].start())
        sentence = text[sent_start:sent_end]
        explicit_tol = _sentence_has_explicit_tolerance(sentence)
        tol = explicit_tol if explicit_tol is not None else 0.1
        if _is_strict_max(text, stated_matches[0], allow_global=allow_global_strict):
            low = round(stated * (1.0 - tol))
            high = stated
        elif _is_strict_min(text, stated_matches[0]):
            low = stated
            high = round(stated * (1.0 + tol))
        else:
            low = round(stated * (1.0 - tol))
            high = round(stated * (1.0 + tol))
    if low is None or high is None:
        return rules
    rules["min"] = low
    rules["max"] = high
    if stated is not None and low <= stated <= high:
        rules["limit"] = stated
        rules["tolerance"] = round((high - stated) / stated, 4) if stated else 0.10
    else:
        rules["limit"] = (low + high) // 2
    return rules


def word_band_from_brief_text(text: str) -> dict[str, Any]:
    """Word band for the whole piece. An entry length stays on the entry.

    800 words is 720 to 880. An explicit range next to the word count wins.
    """
    if not isinstance(text, str) or not text.strip():
        return {}
    rules = _band_from_matches(
        text,
        _matches_for(text, _WORD_TOKEN, "total"),
        _matches_for(text, _STATED_COUNT, "total"),
        allow_global_strict=True,
    )
    if not rules:
        return rules
    exclude = citations_excluded_from_text(text)
    if exclude is not None:
        rules["exclude_in_text_citations"] = exclude
    return rules


def section_word_band(text: str) -> dict[str, Any]:
    """Length the brief gives each entry or section. Empty when it gives none."""
    if not isinstance(text, str) or not text.strip():
        return {}
    return _band_from_matches(
        text,
        _matches_for(text, _WORD_TOKEN, "section"),
        _matches_for(text, _STATED_COUNT, "section"),
    )


YEAR = r"\d{4}[a-z]?"
PAREN = re.compile(r"\(([^)]*\d{4}[^)]*)\)")
WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
COMMON_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "for",
        "from",
        "in",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "with",
    }
)


def norm_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


# Words whose full stop is not a sentence break. `p`/`pp` are page, `vol` is
# volume, `al` closes "et al.", and the dotted forms (e.g., i.e., U.S.) are
# matched separately below.
_ABBREVIATIONS = frozenset(
    {
        "approx",
        "ca",
        "cf",
        "co",
        "corp",
        "dept",
        "dr",
        "ed",
        "eds",
        "eg",
        "est",
        "etc",
        "fig",
        "figs",
        "ie",
        "inc",
        "jr",
        "ltd",
        "mr",
        "mrs",
        "ms",
        "p",
        "pp",
        "prof",
        "repr",
        "sr",
        "st",
        "trans",
        "univ",
        "vol",
        "vols",
        "vs",
        "al",
    }
)
_DOTTED_ACRONYM = re.compile(r"(?:[a-z]\.)+[a-z]\.?")
_SENT_END_NO_QUOTES_RE = re.compile(r"[.!?](?=\s|\Z)")
_SENT_EVENT_WITH_QUOTES_RE = re.compile(r'[.!?](?=\s|\Z)|["\u201c\u201d]')
_QUOTE_OPENERS = {'"': '"', "“": "”"}


def _word_before(text: str, index: int) -> str:
    """The word that ends just before index, dots included so e.g. stays whole."""
    start = index
    while start > 0 and (text[start - 1].isalpha() or text[start - 1] in ".’-"):
        start -= 1
    return text[start:index]


def abbreviation_before(text: str, index: int) -> bool:
    """True when the full stop at index closes an abbreviation or an initial."""
    if index <= 0:
        return False
    prev = text[index - 1]
    if not (prev.isalpha() or prev in ".’-"):
        return False
    token = _word_before(text, index)
    if not token:
        return False
    if len(token) == 1 and token.isupper():
        return True
    folded = token.casefold()
    if folded.strip(".’-") in _ABBREVIATIONS:
        return True
    return _DOTTED_ACRONYM.fullmatch(folded) is not None


def _quotes_balanced(text: str) -> bool:
    if '"' not in text and "\u201c" not in text:
        return False
    return text.count('"') % 2 == 0 and text.count("“") == text.count("”")


def _end_after_quote(text: str, index: int) -> bool:
    """A full stop inside a closed quotation ends the sentence only before a new one.

    A continuation such as 'he said' keeps the quotation in the same sentence.
    """
    while index < len(text) and text[index].isspace():
        index += 1
    if index >= len(text):
        return True
    return text[index] in _QUOTE_OPENERS or text[index].isupper()


def _split_sentences(text: str, *, track_quotes: bool) -> list[str]:
    found: list[str] = []
    start = 0
    if not track_quotes or ('"' not in text and "\u201c" not in text):
        for match in _SENT_END_NO_QUOTES_RE.finditer(text):
            index = match.start()
            if text[index] == "." and abbreviation_before(text, index):
                continue
            chunk = text[start : index + 1].strip()
            if chunk:
                found.append(chunk)
            start = index + 1
        tail = text[start:].strip()
        if tail:
            found.append(tail)
        return found

    closing: str | None = None
    for match in _SENT_EVENT_WITH_QUOTES_RE.finditer(text):
        index = match.start()
        char = match.group(0)
        if closing is None and char in _QUOTE_OPENERS:
            closing = _QUOTE_OPENERS[char]
        elif closing is not None and char == closing:
            closing = None
            if index > 0 and text[index - 1] in ".!?" and _end_after_quote(text, index + 1):
                chunk = text[start : index + 1].strip()
                if chunk:
                    found.append(chunk)
                start = index + 1
        elif closing is None and char in ".!?":
            if not (char == "." and abbreviation_before(text, index)):
                chunk = text[start : index + 1].strip()
                if chunk:
                    found.append(chunk)
                start = index + 1
    tail = text[start:].strip()
    if tail:
        found.append(tail)
    return found


def sentences(text: str) -> list[str]:
    """One sentence splitter for every gate and check.

    A full stop inside quotation marks stays with that quotation and does not
    cut the sentence there; the sentence ends after the closing quote when the
    quotation itself ended a sentence. A full stop after a known abbreviation
    (et al., e.g., Dr., U.S.) does not split. Short sentences are kept: the
    splitter segments, and the caller decides what to filter.

    Quotation tracking needs balanced double quotes. Unbalanced text is split
    without that protection so one stray quote cannot swallow the paragraph.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    return _split_sentences(text, track_quotes=_quotes_balanced(text))


_CONTENT_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]+")


def content_words(
    text: str,
    *,
    stopwords: frozenset[str] = frozenset(),
    min_length: int = 4,
    ordered: bool = False,
) -> list[str]:
    """Content words of running prose. One extractor, explicit options.

    Words are casefolded, at least min_length letters, and not in the caller's
    stop-word vocabulary. `ordered` keeps first-seen order and drops repeats;
    otherwise repeats stay. A hyphenated compound is one word and a numeral is
    not a content word.

    The assignment gate reads its ask with ordered=True. The body-cite gate
    reads claim words with ordered=False, where repeats do not matter.
    """
    if not isinstance(text, str):
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _CONTENT_WORD.finditer(text):
        word = match.group(0).casefold().strip("'’-")
        if len(word) < min_length or word in stopwords:
            continue
        if ordered:
            if word in seen:
                continue
            seen.add(word)
        found.append(word)
    return found


_GATHERED_PUNCT_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u00a0": " ",
        "\u00ad": None,
        "\x00": None,
    }
)
_LINEBREAK_HYPHEN = re.compile(r"(?<=[^\W\d_])-[ \t]*\r?\n[ \t]*(?=[^\W\d_])")
_SPACE_RUN = re.compile(r"\s+")


def _norm_gathered_base(text: str, *, casefold: bool) -> str:
    base = unicodedata.normalize("NFC", text).translate(_GATHERED_PUNCT_TABLE)
    return base.casefold() if casefold else base


def _matches_marked_linebreak_hyphens(needle: str, marked: str) -> bool:
    """Match ``needle`` against ``marked`` where ``\\x00`` marks an optional line-break hyphen."""
    if "\x00" not in marked or "-" not in needle:
        return False
    flat_needle = needle.replace("-", "")
    if not flat_needle:
        return False
    flat_chars: list[str] = []
    idx_map: list[int] = []
    for pos, ch in enumerate(marked):
        if ch not in ("-", "\x00"):
            flat_chars.append(ch)
            idx_map.append(pos)
    flat_haystack = "".join(flat_chars)
    search_pos = 0
    n_len = len(needle)
    m_len = len(marked)
    while True:
        hit = flat_haystack.find(flat_needle, search_pos)
        if hit < 0:
            return False
        start = idx_map[hit]
        if needle[0] == "-" and start > 0 and marked[start - 1] in ("-", "\x00"):
            start -= 1
        ni = 0
        mi = start
        while ni < n_len and mi < m_len:
            nc = needle[ni]
            mc = marked[mi]
            if nc == mc or (nc == "-" and mc == "\x00"):
                ni += 1
                mi += 1
            elif mc == "\x00":
                mi += 1
            else:
                break
        if ni == n_len:
            return True
        search_pos = hit + 1


def span_in_gathered_text(span: str, gathered: str, *, casefold: bool = False) -> bool:
    """True when ``span`` matches ``gathered`` after harmless Unicode/PDF wrap normalization.

    Applies NFC normalization, curly-quote/apostrophe folding, soft/non-breaking hyphen
    handling, line-break hyphen joining (``after-\\nnoon`` -> ``afternoon`` or ``long-term``),
    and collapsed whitespace. Preserves case by default for exact quotation checks.
    """
    if not isinstance(span, str) or not isinstance(gathered, str) or not span.strip():
        return False
    if not casefold and span in gathered:
        return True
    span_base = _norm_gathered_base(span, casefold=casefold)
    span_joined = _SPACE_RUN.sub(" ", _LINEBREAK_HYPHEN.sub("", span_base)).strip()
    span_kept = _SPACE_RUN.sub(" ", _LINEBREAK_HYPHEN.sub("-", span_base)).strip()
    if not span_joined and not span_kept:
        return False
    text_base = _norm_gathered_base(gathered, casefold=casefold)
    marked = _SPACE_RUN.sub(" ", _LINEBREAK_HYPHEN.sub("\x00", text_base)).strip()
    text_joined = marked.replace("\x00", "")
    if span_joined and span_joined in text_joined:
        return True
    if "\x00" not in marked:
        return bool(span_kept) and span_kept in text_joined
    text_kept = marked.replace("\x00", "-")
    if span_kept and span_kept in text_kept:
        return True
    return _matches_marked_linebreak_hyphens(span_kept, marked)


_BIBLIO_FILL = (
    "year",
    "title",
    "container",
    "volume",
    "issue",
    "pages",
    "doi",
    "url",
    "accessed",
    "publisher",
    "place",
    "edition",
    "article_number",
)
_REF_HEADINGS = REFERENCE_HEADINGS = frozenset(
    {"references", "reference list", "list of references", "bibliography"}
)


def is_reference_heading(line: str) -> bool:
    """True when this line is a References, Reference list, or Bibliography heading."""
    name = line.strip().strip("#").strip().strip("*").strip().casefold()
    return name in REFERENCE_HEADINGS


_NAME_ONLY = re.compile(
    r"[A-Z][A-Za-z'’\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+|\s+[A-Z][A-Za-z'’\-]+)*"
)


def _field_text(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return ""


def bare_surname(author: str) -> bool:
    """True when the author slot is only a family name, with no initial and no year."""
    text = _field_text(author)
    if not text or "," in text or any(character.isdigit() for character in text):
        return False
    if re.search(r"\b[A-Z]\.", text):
        return False
    return _NAME_ONLY.fullmatch(text) is not None


def same_author(left: str, right: str) -> bool:
    """True when both labels name the same gathered author, including a surname stub."""
    left_text = _field_text(left)
    right_text = _field_text(right)
    if not left_text or not right_text:
        return False
    if left_text.casefold() == right_text.casefold():
        return True
    left_family = family_name(left_text).casefold()
    right_family = family_name(right_text).casefold()
    if left_family == right_family:
        return True
    if bare_surname(left_text) and left_text.casefold() == right_family.split()[-1].casefold():
        return True
    if bare_surname(right_text) and right_text.casefold() == left_family.split()[-1].casefold():
        return True
    return False


def _given_initials(author: str) -> tuple[str, ...]:
    """Initials after the comma in an author label. Empty when there is no comma."""
    _, comma, given = author.partition(",")
    if not comma:
        return ()
    return tuple(piece[0].upper() for piece in re.findall(r"[A-Za-z]+", given))


def same_author_initials(left: str, right: str) -> bool:
    """True when both labels name the same author, not only the same family name.

    A bare surname stub can still fill from one of that family's sources.
    Smith, J. does not fill from Smith, A.: those are two authors.
    """
    if not same_author(left, right):
        return False
    if bare_surname(left) or bare_surname(right):
        return True
    left_initials = _given_initials(_field_text(left))
    right_initials = _given_initials(_field_text(right))
    if not left_initials or not right_initials:
        return True
    short, long = sorted((left_initials, right_initials), key=len)
    return long[: len(short)] == short


def _research_for(
    source: dict[str, Any], research_by_locator: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    locator = _field_text(source.get("locator"))
    if locator and isinstance(research_by_locator.get(locator), dict):
        return research_by_locator[locator]
    ident = _field_text(source.get("id"))
    if ident:
        for row in research_by_locator.values():
            if isinstance(row, dict) and _field_text(row.get("id")) == ident:
                return row
    author = _field_text(source.get("author"))
    if not author:
        return None
    matches = [
        row
        for row in research_by_locator.values()
        if isinstance(row, dict) and same_author_initials(author, _field_text(row.get("author")))
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def complete_citation_source(
    source: dict[str, Any], research: dict[str, Any] | None
) -> dict[str, Any]:
    """Fill a surname stub from the confirmed gathered source. Nothing is invented."""
    if not isinstance(research, dict):
        return source
    merged = dict(source)
    for key in _BIBLIO_FILL:
        if _field_text(merged.get(key)):
            continue
        filled = _field_text(research.get(key))
        if filled:
            merged[key] = filled
    stub = _field_text(merged.get("author"))
    full = _field_text(research.get("author"))
    if full and (not stub or (bare_surname(stub) and same_author(stub, full))):
        merged["author"] = full
    return merged


def complete_citation_sources(
    sources: list[Any], research_by_locator: dict[str, dict[str, Any]]
) -> list[Any]:
    """Reference-list rows for Word. A gathered record supplies fields the pack left off."""
    completed: list[Any] = []
    for source in sources:
        if not isinstance(source, dict):
            completed.append(source)
            continue
        completed.append(
            complete_citation_source(source, _research_for(source, research_by_locator))
        )
    return completed


def _surname_stub_line(line: str, families: set[str]) -> bool:
    token = line.strip().rstrip(".").strip()
    if not token:
        return True
    return token.casefold() in families


def without_surname_stub_lists(sections: list[Any], sources: list[Any]) -> list[Any]:
    """Drop a body section that is only surnames. Word prints the full list itself."""
    families: set[str] = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        author = _field_text(source.get("author"))
        if not author:
            continue
        families.add(author.casefold())
        families.add(family_name(author).casefold())
        families.add(family_name(author).split()[-1].casefold())
    kept: list[Any] = []
    for section in sections:
        if not isinstance(section, dict):
            kept.append(section)
            continue
        heading = _field_text(section.get("heading")).casefold()
        raw_body = section.get("body")
        body = raw_body if isinstance(raw_body, str) else ""
        if heading in _REF_HEADINGS:
            lines = [line.strip() for line in body.splitlines() if line.strip()]
            if not lines or all(_surname_stub_line(line, families) for line in lines):
                continue
        kept.append(section)
    return kept


def count_words(text: str, *, exclude_citations: bool) -> int:
    if exclude_citations:
        text = mask_markers(text)
    return len(WORD.findall(text))


def figure_source_line(source: dict[str, Any]) -> str | None:
    """Author-year source line. A URL is never the figure source."""
    author = source.get("author")
    if not author:
        return None
    year = source.get("year")
    label = author.split(",", 1)[0].strip() if "," in author else str(author)
    if year:
        return f"Source: {label} ({year})"
    return f"Source: {label}"
