"""Brief checks shown before Word.

Section lengths, contradictions, and simulation events are read from the
brief file. Nothing here invents a budget, a rubric, or a simulation.
"""

from __future__ import annotations

import re
from typing import Any

from essay_writer.brief.assignment_gate import (
    assignment_requirements,
    mark_scheme_text,
    referencing_style_notice,
    study_defaults_allowed,
)
from essay_writer.brief.brief_contract import genre_from_brief_text
from essay_writer.brief.brief_io import module_brief_text
from essay_writer.brief.programme import MODULE_EXAMPLES
from essay_writer.brief.referencing_detect import detect_referencing_styles
from essay_writer.citations.textutil import (
    WORD,
    count_words,
    is_component_word_sentence,
    norm_space,
    sentences,
    word_band_from_brief_text,
)
from essay_writer.citations.writer_markers import has_markers, mask_markers
from essay_writer.workspace.paths import module_code

# Word-count bands and citation counting from synthetic module briefs.
# Document and record rules win when stated; pack `word_rules` fill in only what the documents leave silent.
# Genre and default section shape from module briefs (`docs/academic-writing-helpers.md`).
BRIEF_GENRE: dict[str, dict[str, Any]] = {
    "MOD1004AA": {
        "genre": "report",
        "default_section_headings": [
            "Introduction",
            "Supply chain context",
            "Analysis and findings",
            "Conclusion",
        ],
    },
    "MOD1011AA": {"genre": "essay"},
    "MOD1008AA": {
        "genre": "report",
        "default_section_headings": [
            "Executive summary",
            "Introduction",
            "Market analysis",
            "Application of theory",
            "Strategic decisions",
            "Reflection",
        ],
    },
    "RPT1008AA": {"genre": "report"},
}

_ESSAY_ONLY_HEADINGS = frozenset({"introduction", "conclusion"})

BRIEF_WORD_RULES: dict[str, dict[str, Any]] = {
    "MOD1011AA": {
        "limit": 3000,
        "tolerance": 0.10,
        "exclude_in_text_citations": True,
    },
    "MOD1008AA": {
        "limit": 2000,
        "tolerance": 0.10,
        "exclude_in_text_citations": False,
    },
}


def brief_file_genre(essay_id: str) -> str | None:

    return genre_from_brief_text(module_brief_text(essay_id))


def genre_for(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Genre and optional section plan: requirement list, then pack fields."""
    essay_id = module_code(essay_id)
    info: dict[str, Any] = {}
    record = assignment_requirements(essay_id)
    if record.get("active") is True:
        prescribed = record.get("format")
        if prescribed == "reflective diary":
            info["genre"] = "diary"
        elif isinstance(prescribed, str) and prescribed.strip():
            info["genre"] = prescribed.strip().casefold()
    elif study_defaults_allowed(essay_id) and (
        essay_id in MODULE_EXAMPLES or essay_id in BRIEF_GENRE
    ):
        info.update(BRIEF_GENRE.get(essay_id, {}))
    if isinstance(pack.get("genre"), str) and pack["genre"].strip():
        info["genre"] = pack["genre"].strip().casefold()
    plan = pack.get("section_plan")
    if isinstance(plan, list):
        cleaned = [norm_space(str(item)) for item in plan if norm_space(str(item))]
        if cleaned:
            info["section_plan"] = cleaned
    return info


def check_genre(essay_id: str, pack: dict[str, Any], headings: list[str]) -> dict[str, str] | None:
    """Return a blocker when section headings contradict the brief genre."""
    info = genre_for(essay_id, pack)
    genre = info.get("genre")
    if not genre:
        return None
    clean = [norm_space(h) for h in headings if norm_space(h)]
    plan = info.get("section_plan")
    if plan:
        if clean != plan:
            return {
                "code": "genre",
                "reason": (
                    "Section headings do not match the brief section plan on this pack. "
                    "Use the headings gathered from the brief; the tool does not rename sections."
                ),
            }
        return None
    if genre == "report":
        lowered = {h.casefold() for h in clean}
        if len(clean) == 2 and lowered <= _ESSAY_ONLY_HEADINGS:
            return {
                "code": "genre",
                "reason": (
                    f"{essay_id} is an individual report on the module brief. "
                    "Introduction and Conclusion alone are essay-shaped headings. "
                    "Add headed report sections from the brief (for example supply chain context, "
                    "analysis, and findings), or put the brief section plan on the pack."
                ),
            }
    return None


def word_rules_for(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Word-count rules: document and record rules win over pack and studied defaults.

    When documents state a word band and the requirements record has no boolean
    ``exclude_in_text_citations`` flag, an explicit boolean
    ``exclude_in_text_citations`` on pack ``word_rules`` applies while keeping
    the document band. When neither document states a band, studied defaults
    and pack ``word_rules`` apply while still respecting any boolean flag on
    the requirements record.
    """
    req = assignment_requirements(essay_id)
    req_exclude = req.get("exclude_in_text_citations")
    stated = dict(req.get("word_band") or {})
    override = pack.get("word_rules")
    if stated:
        rules = dict(stated)
        if isinstance(req_exclude, bool):
            rules["exclude_in_text_citations"] = req_exclude
        elif (
            "exclude_in_text_citations" not in rules
            and isinstance(override, dict)
            and isinstance(override.get("exclude_in_text_citations"), bool)
        ):
            rules["exclude_in_text_citations"] = override["exclude_in_text_citations"]
        return rules
    module = module_code(essay_id)
    base: dict[str, Any] = {}
    if study_defaults_allowed(essay_id) and (
        module in MODULE_EXAMPLES or module in BRIEF_WORD_RULES
    ):
        base.update(BRIEF_WORD_RULES.get(module, {}))
    if isinstance(override, dict):
        clean_override = {
            key: value
            for key, value in override.items()
            if key != "exclude_in_text_citations" or isinstance(value, bool)
        }
        base.update(clean_override)
    if isinstance(req_exclude, bool):
        base["exclude_in_text_citations"] = req_exclude
    return base


SAFE_DEFAULT = "The safe default is the task headings and the rubric that was used."

_BUDGET_CUE = re.compile(
    r"(?i)(section budgets?|word budgets?|recommended shape and word budgets?)\s*:\s*"
)
_SKIP_LABELS = frozenset(
    {
        "total",
        "limit",
        "overall",
        "maximum",
        "minimum",
        "word count",
        "words",
        "word",
    }
)
_GENERAL = re.compile(
    r"(?i)\b(?:"
    r"it is (?:widely |generally |often )?(?:known|accepted|argued|important|clear)"
    r"|(?:many|several) (?:scholars|authors|studies|writers|researchers)"
    r"|this (?:topic|issue|subject) (?:is|has been)"
    r"|in the modern world"
    r"|in today'?s world"
    r")\b"
)
_RESEARCH_SHOWS = re.compile(r"(?i)\bresearch (?:shows|suggests|indicates)\b")
_ECHO_GENERAL = re.compile(r"(?i)\bas (?:noted|discussed|mentioned) above\b")
_VAGUE_ECHO_FILLER = re.compile(
    r"(?i)\b(?:"
    r"this (?:is|remains|matters)"
    r"|is (?:important|clear|evident|crucial|essential|vital|significant)"
    r"|matters? (?:greatly|significantly|today|in)"
    r"|in the modern world"
    r"|in today'?s world"
    r")\b"
)
_DIRECT_QUOTE_SPAN = re.compile(r'"[^"\n]{1,600}"|\u201c[^\u201d\n]{1,600}\u201d')
_QUANTITATIVE_DATA = re.compile(
    r"(?i)(?:\b\d+(?:\.\d+)?\s*(?:%|°[cf]?)"
    r"|\b\d+(?:\.\d+)?\s*(?:percent|per\s+cent|degrees?|km|kg|mg|"
    r"hours?|minutes?|days?|months?|years?|million|billion|thousand|fold)\b"
    r"|[£$€¥]\s*\d+|\bn\s*=\s*\d+\b)"
)
_SIMULATION = re.compile(r"(?i)\bsimulation events?\b|\bsimulation\b")
_GROUP = re.compile(r"(?i)\bgroup (?:assessment|coursework|project|report|assignment)\b")
_INDIVIDUAL_WORK = re.compile(
    r"(?i)(?:"
    r"\bindividual\s+(?:assessment|coursework|project|report|essay|assignment|submission|work|piece|diary)\b"
    r"|\b(?:is|are)\s+(?:also\s+)?(?:an?\s+)?individual(?:\s*[.,;!?]|\s*$)"
    r"|\b(?:assessed|marked|submitted|completed|written)\s+individually\b"
    r")"
)
_TOTAL_100 = re.compile(
    r"(?i)(?:"
    r"\|\s*(?:total|overall|sum)\b[^|\n]*\|\s*100\s*%\s*\|?"
    r"|\b(?:total|overall|sum)\s*+(?:\||:|=|-|is|of)?\s*+100\s*%"
    r")"
)
_COUNTED = re.compile(r"(\d{2,5})\s*(?:words?\b)?")
_RANGE_FOLLOWS = re.compile(r"^\s*(?:[-–—]|to\s+\d)")


def section_budgets(text: str) -> list[dict[str, Any]]:
    """Section lengths the brief lists. An absent list is empty. Nothing is invented.

    One count closes one listed name. A name that contains "and" stays one name,
    and a range such as "400-500 words" is left alone rather than read as 400.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    match = _BUDGET_CUE.search(text)
    if match is None:
        return []
    window = text[match.end() : match.end() + 600]
    window = window.split("\n\n", 1)[0]
    window = re.sub(r"(?<=\d),(?=\d{3}\b)", "", window)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for piece in re.split(r"[,;]", window):
        piece = norm_space(piece)
        if not piece:
            continue
        last = 0
        for counted in _COUNTED.finditer(piece):
            if _RANGE_FOLLOWS.match(piece[counted.end() :]):
                last = counted.end()
                continue
            label = norm_space(piece[last : counted.start()])
            label = re.sub(r"(?i)^(?:and|plus)\b\s*", "", label).strip(" .:-")
            last = counted.end()
            if not label or label.casefold() in _SKIP_LABELS:
                continue
            words = int(counted.group(1))
            if words <= 0 or label.casefold() in seen:
                continue
            seen.add(label.casefold())
            low = int(words * 0.9)
            high = int(words * 1.1)
            found.append({"heading": label, "words": words, "low": low, "high": high})
    return found


_SECTION_NUMBER = re.compile(r"^\s*(?:\d{1,2}(?:\.\d+)*[.)]?\s*)+")


_WORD_COUNT = re.compile(r"(?i)(?<![\d,])(\d{1,3}(?:,\d{3}){1,2}|\d{2,5})[ \t]++words?\b")
_TOTAL_HINT = re.compile(
    r"(?i)\b(?:total|overall|whole|words?|word\s*count|essay|report|assignment|piece|submission|coursework|diary)\b"
)
_NOT_TOTAL = re.compile(
    r"(?i)\b(?:each|per|every|entry|entries|section|sections|part|parts|penalt(?:y|ies)|penalis\w*|penaliz\w*|deduct\w*)\b"
)
_MIN_BOUND_CUE = re.compile(r"(?i)\b(?:minimum|at\s+least|no\s+(?:less|fewer)\s+than)\b")
_MAX_BOUND_CUE = re.compile(
    r"(?i)\b(?:maximum|at\s+most|capped\s+at|no\s+more\s+than|not\s+exceed(?:ing)?)\b"
)
_THRESHOLD_PREFIX = re.compile(
    r"(?i)(?:\b(?:under|below|per|every)|(?<!\bno\s)(?<!\bnot\s)\b(?:fewer\s+than|less\s+than))\s*$"
)
_RANGE_TOKEN = re.compile(r"(?<![\d,])\d[\d,]*+\s*+(?:[-–—]|to)\s*+\d[\d,]*+")
_SENTENCE_LINE = re.compile(r"(?<=[.!?])\s+")
# Parts that have their own length. A count next to one is not the whole-piece
# total. Longer reference-list phrasings come first so they win over "references".
_PART_NOUNS = (
    r"abstract|executive summary|introduction|conclusion|part\s+[a-z0-9]+|section\s+[a-z0-9]+|"
    r"lists? of references?|reference lists?|references list|"
    r"reference list|references?|bibliography|appendix|appendices|contents|"
    r"title page|cover page"
)
_PART_LABEL = re.compile(rf"(?i)\b(?:{_PART_NOUNS})\b[\s:()\-–—]{{0,8}}$")
# The same part as the subject of a sentence: "The abstract is limited to 150 words."
_PART_SUBJECT = re.compile(rf"(?i)^\s*(?:(?:the|a|an|your|its|this|that)\s+)?(?:{_PART_NOUNS})\b")
_REF_SUBJECT_ONLY = re.compile(r"(?i)^\s*(?:the\s+)?references?\b")
# Words a sentence may put between that subject and the count. Anything else
# means the count belongs to something other than the part.
_PART_LIMIT_GAP = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "should",
        "must",
        "will",
        "can",
        "needs",
        "to",
        "at",
        "about",
        "around",
        "roughly",
        "approximately",
        "approx",
        "of",
        "up",
        "no",
        "more",
        "than",
        "maximum",
        "minimum",
        "least",
        "most",
        "a",
        "an",
        "the",
        "only",
        "just",
        "limited",
        "capped",
        "and",
        "or",
        "not",
    }
)


def _is_prose_part_limit(sentence: str, start: int) -> bool:
    """True when the sentence starts with a part and the count is that part's own length.

    "The abstract is limited to 150 words" and "References should be about 500
    words" are part lengths. "The essay, including references, is 2,000 words"
    is not, because the part is not the subject of the sentence.
    """
    head = sentence[:start]
    subject = _PART_SUBJECT.match(head)
    if subject is None:
        return False
    gap = head[subject.end() :]
    if len(gap) > 40:
        return False
    words = re.findall(r"[a-z']+", gap.casefold())
    return bool(words) and all(word in _PART_LIMIT_GAP for word in words)


def stated_word_totals(text: str) -> list[int]:
    """Whole-piece word counts the brief states, in the order it states them.

    A per-entry or per-section length, a part's own length (a labeled line or a
    sentence such as "The abstract is limited to 150 words"), a penalty threshold,
    a compatible min/max band endpoint, and a printed range are not this list.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    band = word_band_from_brief_text(text)
    band_edges = {v for k in ("min", "max") if isinstance((v := band.get(k)), int)}
    band_limit = band.get("limit") if isinstance(band.get("limit"), int) else None
    totals: list[int] = []
    for line in text.splitlines():
        for sentence in _SENTENCE_LINE.split(line):
            if _NOT_TOTAL.search(sentence) or not _TOTAL_HINT.search(sentence):
                continue
            has_min = _MIN_BOUND_CUE.search(sentence) is not None
            has_max = _MAX_BOUND_CUE.search(sentence) is not None
            if has_min and has_max:
                continue
            ranges = [match.span() for match in _RANGE_TOKEN.finditer(sentence)]
            for match in _WORD_COUNT.finditer(sentence):
                if any(start <= match.start() < end for start, end in ranges):
                    continue
                before = sentence[max(0, match.start() - 50) : match.start()]
                if _PART_LABEL.search(before) or _THRESHOLD_PREFIX.search(before):
                    continue
                if _is_prose_part_limit(sentence, match.start()):
                    continue
                if not _REF_SUBJECT_ONLY.match(sentence) and is_component_word_sentence(
                    sentence, match.start()
                ):
                    continue
                value = int(match.group(1).replace(",", ""))
                if not (100 <= value <= 20000):
                    continue
                if (has_min or has_max) and totals and band_limit in totals and value in band_edges:
                    continue
                if value not in totals:
                    totals.append(value)
    return totals


_WORD_RANGE = re.compile(
    r"(?i)(?<![\d,])(\d{1,3}(?:,\d{3}){1,2}|\d{3,5})\s*+(?:[-–—]|to)\s*+"
    r"(\d{1,3}(?:,\d{3}){1,2}|\d{3,5})(?:\s++words?\b)?"
)


def _stated_word_ranges(text: str) -> list[tuple[int, int]]:
    """Whole-piece word-count ranges (low, high) stated in the brief."""
    if not isinstance(text, str) or not text.strip():
        return []
    found: list[tuple[int, int]] = []
    for line in text.splitlines():
        for sentence in _SENTENCE_LINE.split(line):
            if _NOT_TOTAL.search(sentence) or not _TOTAL_HINT.search(sentence):
                continue
            for match in _WORD_RANGE.finditer(sentence):
                after = sentence[match.end() :]
                if re.match(r"^\s*%", after):
                    continue
                before = sentence[max(0, match.start() - 50) : match.start()]
                if _PART_LABEL.search(before) or _THRESHOLD_PREFIX.search(before):
                    continue
                if _is_prose_part_limit(sentence, match.start()):
                    continue
                if not _REF_SUBJECT_ONLY.match(sentence) and is_component_word_sentence(
                    sentence, match.start()
                ):
                    continue
                low = int(match.group(1).replace(",", ""))
                high = int(match.group(2).replace(",", ""))
                if low > high:
                    low, high = high, low
                if not (100 <= low < high <= 20000):
                    continue
                directly_words = bool(re.search(r"(?i)words?\s*$", match.group(0)))
                if (
                    1900 <= low <= 2100
                    and 1900 <= high <= 2100
                    and (high - low) <= 20
                    and not directly_words
                ):
                    continue
                if (low, high) not in found:
                    found.append((low, high))
    return found


def word_total_clash(text: str) -> str | None:
    """A notice when the brief states conflicting whole-piece word totals or ranges.

    The band keeps following the first one. This names the clash and does not
    choose between them, and it does not block the save.
    """
    totals = stated_word_totals(text)
    if len(totals) >= 2:
        shown = " and ".join(f"{value:,}" for value in totals)
        return (
            f"The brief states more than one total word count ({shown}). "
            "Check which one the brief means before planning the length."
        )
    ranges = _stated_word_ranges(text)
    if ranges and totals:
        total = totals[0]
        for low, high in ranges:
            if not (low <= total <= high):
                return (
                    f"The brief states conflicting word counts ({low:,}–{high:,} and {total:,}). "
                    "Check which one the brief means before planning the length."
                )
    if len(ranges) >= 2:
        first_low, first_high = ranges[0]
        for low, high in ranges[1:]:
            if high < first_low or low > first_high:
                return (
                    f"The brief states conflicting word-count ranges "
                    f"({first_low:,}–{first_high:,} and {low:,}–{high:,}). "
                    "Check which one the brief means before planning the length."
                )
    return None


def _heading_key(value: str) -> str:
    """A heading or a listed section name, without a section number or end mark.

    The brief prints "Introduction 400" and the draft may head it "1. Introduction"
    or "Introduction:". Those are the same section. Nothing else is dropped.
    """
    text = norm_space(value).casefold()
    text = _SECTION_NUMBER.sub("", text).strip()
    return text.rstrip(" .:;-–—").strip()


def section_budget_issues(
    essay_id: str,
    sections: list[dict[str, str]],
    *,
    acknowledged: bool,
    exclude_citations: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, object]]]:
    """Block or warn when a listed section length is missed. No list means no check.

    A section budget printed in the mark scheme file counts the same as one in
    the brief. The brief is read first, and the scheme fills in only when the
    brief prints no list at all.
    """

    budgets = section_budgets(module_brief_text(essay_id))
    if not budgets:
        budgets = section_budgets(mark_scheme_text(essay_id))
    rows: list[dict[str, Any]] = []
    issues: list[dict[str, object]] = []
    if not budgets:
        return rows, issues
    by_heading = {_heading_key(section.get("heading", "")): section for section in sections}
    for budget in budgets:
        key = _heading_key(str(budget["heading"]))
        section = by_heading.get(key)
        counted = 0
        if section is not None:
            counted = count_words(section.get("body", ""), exclude_citations=exclude_citations)
        inside = section is not None and budget["low"] <= counted <= budget["high"]
        row = {
            "heading": budget["heading"],
            "words": budget["words"],
            "low": budget["low"],
            "high": budget["high"],
            "counted": counted,
            "inside": inside,
            "missing": section is None,
        }
        rows.append(row)
        if inside:
            continue
        if section is None:
            reason = (
                f"The brief lists a word budget for {budget['heading']} "
                f"({budget['low']}–{budget['high']}). That section is missing."
            )
        else:
            reason = (
                f"The brief lists a word budget for {budget['heading']} "
                f"({budget['low']}–{budget['high']}). This section has {counted} words. "
                "Fix the draft, or set section_words_acknowledged true only after a person accepts it."
            )
        issues.append({"code": "section-budget", "reason": reason, "warn": acknowledged})
    return rows, issues


def _has_harvard_apa_clash(text: str) -> bool:
    """True when the brief has conflicting Harvard and APA directives (not a valid choice)."""
    detection = detect_referencing_styles(text)
    supported = set(detection.get("supported_styles") or ())
    has_harvard = bool(supported & {"harvard_ctr", "harvard_au"})
    has_apa = "apa7" in supported
    return has_harvard and has_apa and bool(detection.get("style_conflict"))


def brief_contradictions(text: str) -> list[str]:
    """Contradictions the brief states. The safe default is not chosen from the clash."""
    if not isinstance(text, str) or not text.strip():
        return []
    found: list[str] = []
    if _GROUP.search(text) and _INDIVIDUAL_WORK.search(text):
        found.append("The brief says the work is both a group assessment and individual.")
    without_band_ranges = re.sub(r"\b\d{1,3}\s*[-–—]\s*100\s*%", " ", text)
    without_totals = _TOTAL_100.sub(" ", without_band_ranges)
    if re.search(r"(?<!\d)50\s*%", without_totals) and re.search(r"(?<!\d)100\s*%", without_totals):
        found.append("The brief states both 50% and 100%.")
    if _has_harvard_apa_clash(text):
        found.append('The brief names both Harvard and APA ("Harvard/APA" when written that way).')
    outcomes = re.search(
        r"(?is)learning outcomes?\s*:?\s*(.+?)(?:\n\s*\n|rubric\b|section budgets?\b|$)",
        text,
    )
    rubric = re.search(r"(?is)\brubric\s*:?\s*(.+?)(?:\n\s*\n|section budgets?\b|$)", text)
    if outcomes and rubric:
        left = _topic_words(outcomes.group(1))
        right = _topic_words(rubric.group(1))
        if left and right and not (left & right):
            found.append(
                "Learning outcomes and the rubric do not describe the same task. "
                "The rubric that was used is the one to satisfy."
            )
    return found


def _topic_words(chunk: str) -> set[str]:
    stop = {
        "learning",
        "outcome",
        "outcomes",
        "rubric",
        "criteria",
        "criterion",
        "marks",
        "weight",
        "section",
        "should",
        "which",
        "their",
        "about",
        "using",
        "include",
        "these",
        "those",
        "there",
        "where",
        "would",
        "could",
    }
    return {
        word.casefold()
        for word in re.findall(r"[A-Za-z]{5,}", chunk)
        if word.casefold() not in stop
    }


def simulation_in_brief(text: str) -> bool:
    return bool(isinstance(text, str) and re.search(r"(?i)simulation events?", text))


def _corpus(parts: list[str]) -> str:
    return " ".join(_flat(part) for part in parts if isinstance(part, str))


def _flat(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def invented_simulation(
    sections: list[dict[str, str]],
    brief: str,
    gathered: list[str],
) -> list[dict[str, object]]:
    """Return [] when the brief does not name simulation events; otherwise flag ungrounded simulation sentences.

    Simulation sentences are flagged only when the brief names simulation events
    and the sentence is not grounded in the brief or gathered files.
    """
    if not simulation_in_brief(brief):
        return []
    corpus = _corpus([brief, *gathered])
    issues: list[dict[str, object]] = []
    for section in sections:
        for sentence in sentences(section.get("body", "")):
            if not _SIMULATION.search(sentence):
                continue
            flat = _flat(sentence)
            if len(flat) >= 12 and flat in corpus:
                continue
            if len(flat) < 12 and flat and flat in corpus:
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        "Do not invent simulation content. The brief names simulation events, "
                        "and this sentence is not in the brief or a gathered file."
                    ),
                }
            )
    return issues


def decorative_citations(text: str, *, in_conclusion: bool = False) -> list[str]:
    """Marker-style parked citations: a citation on a general sentence, or a citation alone."""
    if not isinstance(text, str) or not text.strip():
        return []

    parked: list[str] = []
    for sentence in sentences(text):
        if not has_markers(sentence):
            continue
        stripped = mask_markers(sentence)
        words = WORD.findall(stripped)
        if len(words) < 3:
            parked.append(sentence)
            continue
        non_quoted = _DIRECT_QUOTE_SPAN.sub(" ", stripped)
        if len(words) >= 6 and _QUANTITATIVE_DATA.search(non_quoted) is not None:
            continue
        has_core_general = _GENERAL.search(non_quoted) is not None
        is_grounded_conclusion = (
            in_conclusion
            and len(words) >= 6
            and not has_core_general
            and _VAGUE_ECHO_FILLER.search(non_quoted) is None
        )
        has_echo_or_research = (
            _ECHO_GENERAL.search(non_quoted) is not None
            or _RESEARCH_SHOWS.search(non_quoted) is not None
        )
        if has_core_general or (has_echo_or_research and not is_grounded_conclusion):
            parked.append(sentence)
    return parked


def before_word(
    essay_id: str,
    sections: list[dict[str, str]],
    *,
    acknowledged_sections: bool,
    acknowledged_contradiction: bool,
    acknowledged_simulation: bool,
    exclude_citations: bool,
    gathered: list[str] | None = None,
) -> dict[str, Any]:
    """Checks a person must see before Word confirm."""
    brief = module_brief_text(essay_id)
    scheme = mark_scheme_text(essay_id)
    rows, budget_issues = section_budget_issues(
        essay_id,
        sections,
        acknowledged=acknowledged_sections,
        exclude_citations=exclude_citations,
    )
    clashes = brief_contradictions(brief)
    word_clash = word_total_clash(brief)
    style_notice = referencing_style_notice("\n".join(part for part in (brief, scheme) if part))
    noticed = simulation_in_brief(brief)
    blockers: list[dict[str, object]] = []
    notes: list[dict[str, object]] = []
    for item in budget_issues:
        target = notes if item.get("warn") else blockers
        target.append({"code": str(item["code"]), "reason": str(item["reason"])})
    safe = SAFE_DEFAULT if clashes else None
    if clashes:
        reason = "The brief contradicts itself. " + " ".join(clashes) + " " + SAFE_DEFAULT
        item = {"code": "brief-contradiction", "reason": reason}
        if acknowledged_contradiction:
            notes.append(item)
        else:
            blockers.append(item)
    simulation: dict[str, Any] = {"noticed": noticed}
    if noticed:
        reason = (
            "The brief names simulation events. Notice only. "
            "Do not invent a simulation the materials do not contain."
        )
        simulation["reason"] = reason
        item = {"code": "simulation-events", "reason": reason}
        if acknowledged_simulation:
            notes.append(item)
        else:
            blockers.append(item)
    if word_clash:
        notes.append({"code": "brief-word-clash", "reason": word_clash})
    if style_notice:
        notes.append({"code": "referencing-style-notice", "reason": style_notice})
    blockers.extend(invented_simulation(sections, brief, gathered or []))
    return {
        "section_budgets": rows,
        "brief_contradictions": clashes,
        "safe_default": safe,
        "simulation_events": simulation,
        "blockers": blockers,
        "notes": notes,
    }
