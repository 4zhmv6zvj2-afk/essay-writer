"""Prose cleaning, non-prose filtering, and student-seed classification for stylometry."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.domain.ir import SeedKind
from essay_writer.domain.manuscript_codec import strip_citation_markers

WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+(?:[-'\u2019][A-Za-z]+)*")
_CJK_CHAR_CLASS: Final[str] = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af"
_ENUM_NUMERAL_PAT: Final[str] = (
    r"(?:[0-9０-９]{1,2}|[一二三四五六七八九十百零〇壹貳贰參参肆伍陸陆柒捌玖拾]{1,3})"
)
CJK_RE: Final[re.Pattern[str]] = re.compile(rf"[{_CJK_CHAR_CLASS}]")
INLINE_QUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{1,600}"|“[^”\n]{1,600}”')
_EMAIL_BODY: Final[str] = (
    r"[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9])"
)
EMAIL_RE: Final[re.Pattern[str]] = re.compile(rf"(?<![A-Za-z0-9._%+\-]){_EMAIL_BODY}")
_EMAIL_AFTER_STOP_RE: Final[re.Pattern[str]] = re.compile(_EMAIL_BODY)
_FULLWIDTH_EMAIL_TRANS: Final[dict[int, int]] = str.maketrans(
    {
        **{cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F)},
        0xFE6B: ord("@"),
        0xFE52: ord("."),
        0xFE62: ord("+"),
        0xFE63: ord("-"),
        0xFE6A: ord("%"),
        0xFF61: ord("."),
        0x3002: ord("."),
    }
)
_EMAIL_ZERO_WIDTH: Final[frozenset[str]] = frozenset("\u200b\u200c\u200d\u2060\ufeff")
BULLET_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?:"
    rf"[-*–—](?:\s+|(?=[{_CJK_CHAR_CLASS}]))"
    rf"|[•·・▪▫‣◦⁃●■◆](?:\s+|(?=[{_CJK_CHAR_CLASS}]))"
    rf"|{_ENUM_NUMERAL_PAT}(?:[.)．](?:\s+|(?=[{_CJK_CHAR_CLASS}]))|[）、]\s*)"
    rf"|\({_ENUM_NUMERAL_PAT}\)(?:\s+|(?=[{_CJK_CHAR_CLASS}]))"
    rf"|（{_ENUM_NUMERAL_PAT}）\s*"
    rf"|[\u2460-\u2473]\s*"
    rf")"
)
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
    "et al al. and & van von de der den la le da del dos".split()
)
_REF_SECTION_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}\.?\s+)?"
    r"(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*(?::\s*)?$",
    re.IGNORECASE,
)
_INLINE_REF_SECTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=[.?!])\s+(?:References|Reference\s+List|List\s+of\s+References|Bibliography|Works\s+Cited)\s+"
    r"(?=(?:[a-z]{2,4}\s+){0,2}[A-Z][A-Za-z'\-\u00C0-\u024F]{1,28},\s+[A-Z]\.)"
)
_MD_TABLE_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(?:\|[ \t]*)?(?::?-{3,}:?[ \t]*\|[ \t]*)+:?-{3,}:?[ \t]*(?:\|[ \t]*)?$"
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

_VERB_SUFFIXES: Final[tuple[str, ...]] = ("ise", "ises", "ize", "izes", "ify", "ifies")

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


def contains_cjk(text: str) -> bool:
    """Return True when ``text`` contains any CJK Unified Ideograph."""
    return isinstance(text, str) and CJK_RE.search(text) is not None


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
    if contains_cjk(prose):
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


def _fold_for_email_scan(text: str) -> tuple[str, list[int] | None]:
    if not any(ch in text for ch in _EMAIL_ZERO_WIDTH):
        return text.translate(_FULLWIDTH_EMAIL_TRANS), None
    chars: list[str] = []
    indices: list[int] = []
    trans = _FULLWIDTH_EMAIL_TRANS
    zw = _EMAIL_ZERO_WIDTH
    for idx, ch in enumerate(text):
        if ch in zw:
            continue
        mapped = trans.get(ord(ch))
        chars.append(chr(mapped) if mapped is not None else ch)
        indices.append(idx)
    return "".join(chars), indices


_TERMINAL_TLDS: Final[frozenset[str]] = frozenset({"com", "org", "net", "edu", "gov", "mil", "int"})
_NEXT_EMAIL_LOCAL_AT_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@")


def _trim_cjk_stop_tail(
    text: str,
    folded: str,
    start: int,
    end: int,
    indices: list[int] | None,
    pattern: re.Pattern[str],
) -> int:
    at_pos = folded.find("@", start, end)
    if at_pos < 0:
        return end
    for fpos in range(at_pos + 1, end):
        orig_pos = indices[fpos] if indices is not None else fpos
        if text[orig_pos] not in "。｡":
            continue
        prefix_folded = folded[start:fpos]
        if pattern.fullmatch(prefix_folded) is None:
            continue
        tail_folded = folded[fpos + 1 : end]
        if not tail_folded:
            return fpos
        if (end < len(folded) and folded[end] == "@") or _NEXT_EMAIL_LOCAL_AT_RE.match(
            folded, fpos + 1
        ) is not None:
            return fpos
        prev_label = prefix_folded.rsplit(".", 1)[-1]
        next_label = tail_folded.split(".", 1)[0]
        if not next_label:
            return fpos
        if (prev_label.islower() and next_label[0].isupper()) or (
            prev_label in _TERMINAL_TLDS and next_label.islower()
        ):
            return fpos
    return end


def contains_folded_email(text: str, pattern: re.Pattern[str] = EMAIL_RE) -> bool:
    """True when ``text`` contains an ASCII, full-width, small-form, or zero-width-split email."""
    if "@" not in text and "＠" not in text and "﹫" not in text:
        return False
    folded, _indices = _fold_for_email_scan(text)
    return pattern.search(folded) is not None


def sub_folded_emails(
    text: str,
    replacement: str,
    pattern: re.Pattern[str] = EMAIL_RE,
    *,
    after_stop_pattern: re.Pattern[str] | None = None,
) -> str:
    """Replace ASCII, full-width, small-form, and zero-width-split emails preserving prose and paths."""
    if "@" not in text and "＠" not in text and "﹫" not in text:
        return text
    active_after_stop = after_stop_pattern
    if active_after_stop is None and pattern.pattern == EMAIL_RE.pattern:
        active_after_stop = _EMAIL_AFTER_STOP_RE
    folded, indices = _fold_for_email_scan(text)
    spans: list[tuple[int, int]] = []
    pos = 0
    after_stop = False
    while True:
        match = (
            active_after_stop.match(folded, pos)
            if after_stop and active_after_stop is not None
            else None
        )
        if match is None:
            match = pattern.search(folded, pos)
        after_stop = False
        if match is None:
            break
        f_start, f_end = match.span()
        f_end = _trim_cjk_stop_tail(text, folded, f_start, f_end, indices, pattern)
        if indices is not None:
            spans.append((indices[f_start], indices[f_end - 1] + 1))
        else:
            spans.append((f_start, f_end))
        if f_end < len(folded) and folded[f_end] == ".":
            orig_after = indices[f_end] if indices is not None else f_end
            if text[orig_after] in "。｡":
                pos = f_end + 1
                after_stop = True
                continue
        pos = f_end
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def scrub_excerpt(text: str, *, max_chars: int = 240) -> str:
    normalized = " ".join(text.split())
    cleaned = sub_folded_emails(normalized, "[redacted-email]", EMAIL_RE)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."
