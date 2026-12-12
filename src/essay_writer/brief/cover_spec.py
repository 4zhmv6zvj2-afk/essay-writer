"""Leaf brief parsing, marking table bounds, and title-page specification helpers."""

from __future__ import annotations

import re
from typing import Any

from essay_writer.brief import brief_io as essay_brief_io
from essay_writer.citations.textutil import unmarked_labels
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import essay_dir, module_code

_DIARY_NAME = re.compile(r"(?i)\b(?:reflective diary|learning diary|reflective journal)\b")
_TITLE_DIARY = re.compile(
    r"(?i)(?:assignment(?:\s+title)?(?:\s+\d+)?|title)\s*:\s*[^\n]{0,180}"
    r"\b(?:individual\s+)?(?:reflective diary|learning diary|reflective journal)\b"
)
_ENTRIES = re.compile(
    r"(?i)\b(?:entries|each entry|one entry|per entry|weekly entries|workshop entries)\b"
)
_OWN = re.compile(r"(?i)\b(?:decisions?|learning events?|own practice|first person)\b")
_ANALYSIS = re.compile(r"(?i)\b(?:analys\w*|theory|evidence)\b")
_SECTION_ONLY = re.compile(
    r"(?i)\b(?:reflective section|reflection section|section (?:on|of) reflection)\b"
)
_GENRE_LINE = re.compile(r"(?im)^\s*genre\s*:\s*(essay|report)\b")
_BRIEF_GENRE_LINE = re.compile(r"(?im)^\s*genre\s*:\s*([a-z][a-z0-9_-]{0,40})\b")
_TITLE_OTHER = re.compile(r"(?im)^(?:assignment(?:\s+title)?(?:\s+\d+)?|title)\s*:\s*([^\n]+)$")

_MODULE_CODE = re.compile(
    r"(?i:\bmodule(?:\s+code\b\s*[:\-]?|\s*[:\-]))\s*([A-Z]{2,6}\d{3,4}(?:[A-Z]{2,8})?)\b"
)
_MODULE_TITLE = re.compile(r"(?im)^\s*module\s+title\s*:\s*(.+)$")
_LIST_MARKER = r"(?:(?:[-*•]|\d{1,2}[.)])[ \t]+)"
_TITLE_LEAD = rf"(?:^[ \t]*{_LIST_MARKER}?|[.!?]\s+)"
_TITLE_PAGE = re.compile(
    rf"(?im)^[ \t]*{_LIST_MARKER}?(?:title|cover)\s+(?:page|sheet)(?:\s*\([^()\n]{{1,40}}\))?\s*:\s*(.+)$"
)
_TITLE_PAGE_SAYS = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:(?:the|a|an|your)\s+)?(?:anonymous\s+)?"
    r"(?:title|cover)\s+(?:page|sheet)\s+"
    r"(?:(?:should|must|needs\s+to|needs)\s+|(?:with|showing|containing|including|listing)\s+)"
    r"([^.\n]+)"
)
_TITLE_PAGE_WITH = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:please\s+)?"
    r"(?:include|provide|attach|add|use|submit)\s+"
    r"(?:(?:a|an|the|your)\s+)?(?:anonymous\s+)?"
    r"(?:title|cover)\s+(?:page|sheet)\s+"
    r"(?:with|showing|containing|including|listing|stating|specifying)\s+"
    r"([^.\n]+)"
)
_TITLE_PAGE_ON = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:"
    r"on\s+(?:the|a|an|your)\s+(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\s*,?\s*"
    r"(?:please\s+)?(?:include|show|list|state|provide|put|give)\s+([^.\n]+)"
    r"|"
    r"(?:please\s+)?(?:include|show|list|state|provide|put|give)\s+([^.\n]+?)\s+"
    r"on\s+(?:the|a|an|your)\s+(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\b"
    r")"
)
_MINT_STOP = frozenset({"the", "a", "an", "of", "and", "for", "module", "assignment", "individual"})

_TABLE_HEADING = re.compile(
    r"(?i)^#{0,3}\s*(?:marking criteria(?:\s*/\s*feedback form)?|"
    r"assessment criteria|grade descriptors|marking table|feedback form)\b"
)
_KNOWN_SCHEME = re.compile(r"(?i)^#{0,3}\s*(?:mark scheme|marking guidelines?|rubric)\b")
_FORM_FIELD = re.compile(
    r"(?i)^(?:#{0,3}\s*)?(?:participant number|comments|strengths|"
    r"areas for improvement|marker(?:'s|s)? comments)\b"
)
_HAS_BAND = re.compile(
    r"(?i)(?:\d{1,3}\s*\+|\d{1,3}\s*[-–]\s*\d{1,3}|"
    r"\b(?:high distinction|distinction|merit|credit)\b)"
)
_RUBRIC_LEAD = re.compile(
    r"(?i)^(?:\|\s*)?(?:item\s*/\s*criteria|item\s*/\s*criterion|criteria|criterion|"
    r"marking\s+criteria|assessment\s+criteria|component|dimension|aspect)\b"
)
_BAND_RANGE_TOKEN = re.compile(r"(?<!\d)(?:\d{1,3}\s*\+|\d{1,3}\s*[-–]\s*\d{1,3})(?!\d)")
_NAMED_BAND_TOKEN = re.compile(
    r"(?i)\b(?:1st|first(?:\s+class)?|2:1|2:2|3rd|high\s+distinction|distinction|merit|credit|pass|fail)\b"
)
_TABULAR_SEP = re.compile(r"\||\t| {2,}")
_RUBRIC_STOP_LABEL = re.compile(
    r"(?i)^#{0,3}\s*(?:assignment\s+question|essay\s+question|report\s+question|"
    r"question|assignment\s+task|task|assignment\s+ask|ask)\s*:?\s*$"
)

_AIM = "aim"
_TASK = "assignment task"
_BLOCK_END = re.compile(
    r"(?i)^(?:aim|assignment task|assignment question|essay question|report question|"
    r"question|task|assignment ask|ask|title|format|genre|module code|module title|"
    r"title page|word count|submission|pages|referencing|harvard|"
    r"marking criteria|assessment criteria|mark scheme|marking guidelines?|"
    r"rubric|feedback form)\b"
)

# "your name" is the usual object of a ban. It is not a request for the name.
_NAME_OFF = re.compile(
    r"(?i)(?:"
    r"\bname (?:does not|must not|should not)\b|"
    r"\b(?:do not|don['\u2019]t|must not|should not)\s+"
    r"(?:include|print|show|put|write|add)\s+"
    r"(?:(?:the|a|your)\s+)?(?:student\s+)?name\b|"
    r"\bno (?:student )?name\b|"
    r"\bnot your name\b|"
    r"\bleave (?:(?:the|your)\s+)?name off\b|"
    r"\bwithout (?:(?:the|a|your)\s+)?(?:student\s+)?name\b|"
    r"\bthe name stays off\b|"
    r"\byour name (?:stays off|is not|must not|should not)\b"
    r")"
)
_ANONYMOUS_MARKING = re.compile(
    r"(?i)(?:"
    r"\banonymous\s+(?:cover\s+(?:page|sheet)|title\s+(?:page|sheet)|marking|submission|assessment)\b|"
    r"\b(?:title|cover)\s+(?:page|sheet)\s*(?:\(\s*anonymous\s*\)|:\s*anonymous\b)|"
    r"\bmarked\s+anonymously\b|"
    r"\bsubmit(?:ted)?\s+anonymously\b"
    r")"
)
_NAME_ON = re.compile(
    r"(?i)(?:include|show|print|carries|with) (?:the |a |your )?student name|"
    r"title page[^\n]{0,80}\bstudent name\b"
)
# A positive ask. "student no" is not read as the word "no" after the phrase is removed.
_REG_ASK = re.compile(
    r"(?i)\b(?:registration numbers?|registration nos?\.?|"
    r"student numbers?|student nos?\.?|student ids?|"
    r"candidate numbers?|enrolment numbers?|enrollment numbers?|matriculation numbers?)\b"
)
_REG_NEG = re.compile(r"(?i)\b(?:do not|don't|must not|should not|without|no)\b")
_TITLE_HEADING = re.compile(
    r"(?i)^\s*#{0,3}\s*(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\s*:?\s*$"
)
_TITLE_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_TITLE_NEXT = re.compile(
    r"(?i)^\s*#{0,3}\s*(?:aim|assignment(?:\s+task|\s+question)?|question|task|"
    r"format|genre|module\s+code|module\s+title|word\s+count|submission|pages|"
    r"referencing|harvard|marking|assessment\s+criteria|"
    r"length|structure|presentation|margins?|layout|formatting|tutorials?|"
    r"guidance|rubric|academic\s+style)\b"
)
_TITLE_LABELS = (
    ("module title", "module_title"),
    ("module code", "module_code"),
    ("assignment title", "assignment_title"),
    ("essay title", "assignment_title"),
    ("report title", "assignment_title"),
    ("registration numbers", "registration"),
    ("registration number", "registration"),
    ("registration nos", "registration"),
    ("registration no", "registration"),
    ("student numbers", "registration"),
    ("student number", "registration"),
    ("student nos", "registration"),
    ("student no", "registration"),
    ("student ids", "registration"),
    ("student id", "registration"),
    ("candidate numbers", "registration"),
    ("candidate number", "registration"),
    ("enrolment number", "registration"),
    ("enrollment number", "registration"),
    ("matriculation number", "registration"),
    ("word count", "word_count"),
    ("name", "name"),
)
# "programme name", "name of the programme", and "programme's name" ask for the
# programme. The leftover word "name" is not the student's name.
_PROGRAMME_NAME = (
    r"(?:(?:degree|course)\s+)?program(?:me)? name"
    r"|name of (?:(?:the|a|an)\s+)?(?:(?:degree|course)\s+)?program(?:me)?"
    r"|(?:(?:degree|course)\s+)?program(?:me)?['\u2019]s name"
)
_PROGRAMME_ASK = re.compile(
    r"(?i)\b(?:"
    r"(?:(?:degree|course)\s+)?programme name"
    r"|name of (?:(?:the|a|an)\s+)?(?:(?:degree|course)\s+)?programme"
    r"|(?:(?:degree|course)\s+)?programme['\u2019]s name"
    r"|programme code"
    r"|partner institution"
    r")\b"
)
_PROGRAMME_NAME_ASK = re.compile(rf"(?i)\b(?:{_PROGRAMME_NAME})\b")
_PROGRAMME_FIELD = re.compile(
    r"(?i)^(?:"
    r"(?:(?:degree|course|study|academic)\s+)?program(?:me)?(?:\s+(?:name|code|title|of\s+study))?"
    r"|name\s+of\s+(?:(?:the|a|an)\s+)?(?:(?:degree|course)\s+)?program(?:me)?"
    r"|(?:(?:degree|course)\s+)?program(?:me)?['\u2019]s\s+name"
    r"|partner\s+institution"
    r")$"
)
_BANDISH = re.compile(
    r"(?i)\b(?:thin|partial|sound|clear|exact|consistent|coherent|competent|"
    r"satisfactory|appropriate|relevant|poor|good|excellent|adequate|"
    r"evidenced|missing|weak|strong|high|low|pass|fail|merit|distinction)\b"
)
# A thousands separator is part of a number. It is not a new field.
_ASK_SPLIT = re.compile(r"\s*(?:(?<!\d),(?!\d)|;|\band\b)\s*")
_ASK_LEAD = re.compile(
    r"(?i)^(?:please\s+)?(?:include|show|print|state|list|give|with|contain|specify|provide)\s+"
)
# "It should specify the module title, ..." is a list of fields, not one field.
_FIELD_CUE = re.compile(
    r"(?i)^(?:please\s+)?"
    r"(?:(?:it|this|the|a|an|your)\s+)?"
    r"(?:anonymous\s+)?"
    r"(?:(?:title|cover)\s+(?:page|sheet)\s+)?"
    r"(?:(?:should|must|needs to|needs)\s+)?"
    r"(?:also\s+)?"
    r"(?:specify|specifies|specified|include|includes|included|including|"
    r"show|shows|showing|list|lists|listing|state|states|stating|"
    r"give|gives|contain|contains|containing|with)\s+"
)
_FIELD_CUE_WORTH = re.compile(
    r"(?i)\b(?:should|must|please)\b|\b(?:title|cover)\s+(?:page|sheet)\b|,|\band\b"
)
_INSTRUCTION_WORD = re.compile(
    r"(?i)\b(?:should|must|specify|specifies|include|includes|including|"
    r"use|using|follow|follows|followed|show|shows|shown|mark|marked|"
    r"state|stated|submit|keep|ensure|write|put|make|require|required|"
    r"repeat|repeats|clearly)\b"
)
_LAYOUT_WORD = re.compile(
    r"(?i)\b(?:margins?|fonts?|arial|harvard|spacing|justified|justify|"
    r"bold|italic|headings?|page numbers?|referenc\w*|appendices|appendix|"
    r"headers?|footers?|template|title case|line spacing|lower right|"
    r"upper right|word-processed|word processed)\b"
)
# Instruction and mark-scheme language. These are not identifiers the cover prints.
_CRUMB_LABEL = re.compile(
    r"(?i)(?:"
    r"\b(?:length|lengths|structure|structures|presentation|formatting|layout|"
    r"margins?|tutorials|guidance|fluent|marking|criteria|criterion|rubric|"
    r"fonts?|spacing)\b|"
    r"\bacademic\s+style\b|"
    r"\b(?:it\s+)?should\s+specify\b"
    r")"
)
_STATUS_LINE = re.compile(r"(?i)^(?:drafts?|final|final draft|first draft|the draft)$")
_NOT_A_FIELD = frozenset(
    {
        "draft",
        "drafts",
        "final",
        "complete",
        "completed",
        "missing",
        "correct",
        "structure",
        "presentation",
        "shown",
        "followed",
        "following",
        "harvard",
        "arial",
        "bold",
        "thin",
        "partial",
        "sound",
        "clear",
        "exact",
        "consistent",
        "coherent",
        "competent",
        "satisfactory",
        "appropriate",
        "relevant",
        "anonymous",
        "anonymously",
    }
)
_ASSIGNMENT_LINE = re.compile(r"(?im)^[ \t>*_-]*assignment(?:\s+title)?(?:\s+\d+)?\s*:\s*(.+?)\s*$")
_BRIEF_TITLE_LINE = re.compile(r"(?im)^[ \t>*_-]*(?!module\s)title\s*:\s*(.+?)\s*$")
_PLACEHOLDER_TITLE = re.compile(r"(?i)^(?:draft|final|final draft|first draft|the draft)$")
_GATE_TIP_TITLE = re.compile(
    r"(?i)^(?:"
    r"how to score(?:\s+high)?\b|"
    r"the mark scheme scores\b|"
    r"no mark scheme is on this module\b|"
    r"the mark scheme is on this module\b"
    r")"
)
_BAND_ONLY_TITLE = re.compile(r"^(?:\d{1,3}\s*\+|\d{1,3}\s*[-–]\s*\d{1,3})$")
_ASK_ARTICLE = re.compile(r"(?i)^(?:the|a|an|your)\s+")
_ASK_TRAIL = re.compile(
    r"(?i)\s+(?:are|is|must be|should be)\s+(?:present|shown|included|stated|given)\s*$"
)
_NEG_START = re.compile(r"(?i)^(?:do not|don['\u2019]t|must not|should not|without|no)\b")


def diary_signals(text: str) -> bool:
    """True when the whole assignment is a reflective diary of entries.

    The name alone is not enough. An essay or a report that only contains
    a reflective section stays that kind of writing.
    """
    if not isinstance(text, str) or not text.strip():
        return False

    labels = unmarked_labels(text)
    if not _DIARY_NAME.search(labels):
        return False
    if not (_ENTRIES.search(labels) or (_OWN.search(labels) and _ANALYSIS.search(labels))):
        return False
    if _title_is_diary(labels):
        return True
    if _GENRE_LINE.search(labels):
        return False
    if _title_is_other(labels):
        return False
    if _SECTION_ONLY.search(labels):
        return False
    return True


def _title_is_diary(labels: str) -> bool:
    return _TITLE_DIARY.search(labels) is not None


def genre_from_brief_text(text: str) -> str | None:
    """Genre the brief names. Nothing is guessed from the module code.

    A reflective diary of entries is chosen before a missing essay or report
    label is treated as no format. An explicit essay or report line still wins
    when the assignment is that kind of writing.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    if diary_signals(text):
        return "diary"
    match = _BRIEF_GENRE_LINE.search(unmarked_labels(text))
    if match is None:
        return None
    return match.group(1).casefold()


def _title_is_other(labels: str) -> bool:
    match = _TITLE_OTHER.search(labels)
    if match is None:
        return False
    line = match.group(1)
    if _DIARY_NAME.search(line):
        return False
    return re.search(r"(?i)\b(?:essay|report|case study|case analysis)\b", line) is not None


def mint_module_id(title: str) -> str:
    """A short id from the module title. It is not forced to end in HK."""
    words = [
        word for word in re.findall(r"[A-Za-z]+", title or "") if word.casefold() not in _MINT_STOP
    ]
    if not words:
        words = ["Module"]
    raw = "".join(word[:4] for word in words[:3]).upper()
    raw = re.sub(r"[^A-Z]", "", raw)
    if len(raw) < 4:
        raw = (raw + "MODU")[:4]
    raw = raw[:16]
    if raw.endswith("HK"):
        raw = raw[:-2] + "MD"
    return raw


def module_id_from_brief(text: str) -> str | None:
    """The code the brief prints, or a short id from the module title."""
    if not isinstance(text, str) or not text.strip():
        return None
    plain = unmarked_labels(text)
    found = _MODULE_CODE.findall(plain)
    if found:
        return max(found, key=len)
    title = _MODULE_TITLE.search(plain)
    if title and title.group(1).strip():
        return mint_module_id(title.group(1).strip())
    return None


def _rubric_band_count(text: str) -> int:
    """Count grade-band columns on a candidate rubric header line."""
    ranges = _BAND_RANGE_TOKEN.findall(text)
    if len(ranges) >= 2:
        return len(ranges)
    if _TABULAR_SEP.search(text):
        return max(len(ranges), len(_NAMED_BAND_TOKEN.findall(text)))
    return 0


def _is_rubric_header(lines: list[str], index: int) -> bool:
    """True when a rubric table opens with a criterion lead and multiple grade-band columns."""
    raw = unmarked_labels(lines[index]).strip()
    if not raw or not _RUBRIC_LEAD.match(raw):
        return False
    if _rubric_band_count(raw) >= 2:
        return True
    if index + 1 < len(lines):
        nxt = unmarked_labels(lines[index + 1]).strip()
        if nxt and len(_BAND_RANGE_TOKEN.findall(f"{raw} {nxt}")) >= 2:
            return True
    return False


def _heading_reaches_band(lines: list[str], start: int) -> bool:
    """True when a table heading reaches a grade band in its first block."""
    if _HAS_BAND.search(lines[start]):
        return True
    seen_content = False
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            if seen_content:
                return False
            continue
        if _FORM_FIELD.match(stripped) or _RUBRIC_STOP_LABEL.match(stripped):
            return False
        if stripped.startswith("#") and not _TABLE_HEADING.match(stripped):
            return False
        seen_content = True
        if _HAS_BAND.search(stripped):
            return True
    return False


def marking_table_bounds(brief: str) -> tuple[int, int] | None:
    """Line-index bounds (start, end) of the brief's marking table, or None."""
    if not isinstance(brief, str) or not brief.strip():
        return None
    lines = brief.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if _KNOWN_SCHEME.match(stripped):
            continue
        if _TABLE_HEADING.match(stripped) and _heading_reaches_band(lines, index):
            start = index
            break
        if _is_rubric_header(lines, index):
            start = index
            break
    if start is None:
        return None
    end = start
    for index in range(start, len(lines)):
        stripped = lines[index].strip()
        if index > start and _FORM_FIELD.match(stripped):
            break
        if index > start and stripped.startswith("#") and not _TABLE_HEADING.match(stripped):
            break
        if index > start and _RUBRIC_STOP_LABEL.match(stripped):
            break
        end = index + 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    text = "\n".join(lines[start:end]).strip()
    if not text or not _HAS_BAND.search(text):
        return None
    return start, end


def marking_table_span(brief: str) -> str:
    """The mark table printed in the brief, without the marker's form fields."""
    bounds = marking_table_bounds(brief)
    if bounds is None:
        return ""
    start, end = bounds
    lines = brief.splitlines()[start:end]
    return "\n".join(lines).strip() + "\n"


def extract_marking_table(essay_id: str) -> str:
    """Copy a brief-only mark table to marking-table.md. Return that copy."""
    span = marking_table_span(essay_brief_io.module_brief_text(essay_id))
    if not span:
        return ""
    folder = essay_dir(module_code(essay_id))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "marking-table.md"
    if not path.is_file():
        replace_text(path, span)
    return path.read_text(encoding="utf-8")


def top_column_quote(scheme: str, label: str) -> str:
    """The printed top-column label, plus the cells under it when a table has them."""
    if not label:
        return ""
    rows = [line for line in scheme.splitlines() if line.strip().startswith("|")]
    if len(rows) < 2:
        return label
    header = [cell.strip() for cell in rows[0].strip().strip("|").split("|")]
    index = None
    for place, cell in enumerate(header):
        if (
            label.casefold() in re.sub(r"\s+", "", cell).casefold()
            or label.casefold() in cell.casefold()
        ):
            index = place
            break
    if index is None:
        return label
    cells: list[str] = []
    for row in rows[1:]:
        cols = [cell.strip() for cell in row.strip().strip("|").split("|")]
        if index >= len(cols):
            continue
        cell = cols[index]
        if not cell or set(cell) <= set("-: "):
            continue
        cells.append(cell)
    printed = header[index]
    if not cells:
        return printed
    return f"{printed}. " + "; ".join(cells)


def _block_after(labels: str, heading: str) -> str | None:
    lines = labels.splitlines()
    heading_pat = re.escape(heading).replace(r"\ ", r"\s+")
    same_pat = re.compile(rf"(?i)^#{{0,3}}\s*{heading_pat}\s*:\s*(.*)$")
    bare_pat = re.compile(rf"(?i)^#{{0,3}}\s*{heading_pat}\s*:?$")
    for index, line in enumerate(lines):
        stripped = line.strip()
        same = same_pat.match(stripped)
        if same:
            rest = same.group(1).strip()
            extra = _paragraph(lines, index + 1)
            joined = " ".join(part for part in (rest, extra) if part).strip()
            return joined or None
        if bare_pat.fullmatch(stripped):
            return _paragraph(lines, index + 1)
    return None


def _paragraph(lines: list[str], start: int) -> str:
    taken: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            if taken:
                break
            continue
        if stripped.startswith("#"):
            break
        if _BLOCK_END.match(stripped) and not taken:
            break
        if _BLOCK_END.match(stripped) and ":" in stripped[:40]:
            break
        taken.append(stripped)
    return " ".join(taken).strip()


def diary_ask(text: str) -> str | None:
    """Aim and assignment task, when the brief uses those headings."""
    if not isinstance(text, str) or not text.strip():
        return None

    labels = unmarked_labels(text)
    aim = _block_after(labels, _AIM)
    task = _block_after(labels, _TASK)
    parts = [part for part in (aim, task) if part]
    if not parts:
        return None
    return " ".join(parts)


def _plain_brief(text: str) -> str:
    """Brief text with emphasis and non-breaking spaces removed, for label reads."""
    plain = text.replace("\u00a0", " ").replace("\u202f", " ")
    return unmarked_labels(plain)


def _registration_asked(labels: str) -> bool:
    """True when a sentence asks for a registration number and does not cancel that ask."""
    for sentence in re.split(r"[\n.!?]+", labels):
        if _REG_ASK.search(sentence) is None:
            continue
        remainder = _REG_ASK.sub(" ", sentence)
        if _REG_NEG.search(remainder):
            continue
        return True
    return False


def _title_page_blob(labels: str) -> str:
    """The title-page line, plus a bare Title page heading and the lines under it."""
    parts: list[str] = []
    for pattern in (_TITLE_PAGE, _TITLE_PAGE_SAYS, _TITLE_PAGE_WITH):
        for match in pattern.finditer(labels):
            snippet = match.group(1).strip()
            if snippet and snippet not in parts:
                parts.append(snippet)
    for match in _TITLE_PAGE_ON.finditer(labels):
        snippet = (match.group(1) or match.group(2) or "").strip()
        if snippet and snippet not in parts:
            parts.append(snippet)
    lines = labels.splitlines()
    index = 0
    while index < len(lines):
        if _TITLE_HEADING.match(lines[index]):
            index += 1
            chunk: list[str] = []
            while index < len(lines):
                row = lines[index]
                if not row.strip():
                    break
                if not _TITLE_BULLET.match(row) and _TITLE_NEXT.match(row):
                    break
                chunk.append(row)
                index += 1
            if chunk:
                parts.append("\n".join(chunk))
            continue
        index += 1
    return "\n".join(parts)


def _has_label(blob: str, label: str) -> bool:
    """True when label is its own words. A shorter label does not match inside a longer one."""
    return re.search(r"(?i)(?<![a-z])" + re.escape(label) + r"(?![a-z])", blob) is not None


def _marking_title_asks(labels: str) -> str:
    """Title-page asks written in the marking table. Other rows are not fields."""
    span = marking_table_span(labels)
    if not span:
        return ""
    found: list[str] = []
    for raw in span.splitlines():
        stripped = raw.strip()
        folded = stripped.casefold()
        if "title page" not in folded and "cover page" not in folded:
            continue
        if not stripped.startswith("|"):
            found.append(stripped)
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        for index, cell in enumerate(cells):
            if not cell or set(cell) <= set("-: "):
                continue
            cell_folded = cell.casefold()
            if cell_folded in {"title page", "cover page"}:
                continue
            if "title page" in cell_folded or "cover page" in cell_folded:
                tail = re.split(r"(?i)\b(?:title page|cover page)\b", cell, maxsplit=1)[-1]
                tail = tail.strip(" :.-")
                if tail:
                    found.append(tail)
                continue
            # The first cell is the criterion name. It is not a cover field.
            if index == 0:
                continue
            if len(cell.split()) <= 3 and _BANDISH.search(cell):
                continue
            found.append(cell)
    return "\n".join(found)


def _phrase_items(ask: str) -> list[str]:
    """Field phrases in a title-page ask. A do-not-include sentence is not a phrase."""
    items: list[str] = []
    for raw in ask.splitlines():
        line = _TITLE_BULLET.sub("", raw[:4000]).strip()
        if not line or line.startswith("|"):
            continue
        for sentence in re.split(r"[.!?]+", line):
            sentence = sentence.strip(" -*")
            sentence = re.sub(r"\([^()]*\)", " ", sentence)
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if not sentence or _NAME_OFF.search(sentence) or _NEG_START.search(sentence):
                continue
            if _REG_ASK.search(sentence) and _REG_NEG.search(_REG_ASK.sub(" ", sentence)):
                continue
            if _FIELD_CUE.search(sentence) and _FIELD_CUE_WORTH.search(sentence):
                sentence = _FIELD_CUE.sub("", sentence, count=1).strip()
                if not sentence:
                    continue
            for part in _ASK_SPLIT.split(sentence):
                part = part.strip(" .:-*")
                part = _ASK_LEAD.sub("", part).strip()
                part = _ASK_ARTICLE.sub("", part).strip()
                part = _ASK_TRAIL.sub("", part).strip(" .:-")
                if part:
                    items.append(part)
    return items


def _known_phrase(phrase: str) -> bool:
    """True when the phrase is a known title-page field and nothing else."""
    folded = phrase.casefold().strip()
    folded = _ASK_ARTICLE.sub("", folded).strip()
    for label, _key in _TITLE_LABELS:
        if folded == label:
            return True
        if not _has_label(folded, label):
            continue
        remainder = re.sub(
            r"(?i)(?<![a-z])" + re.escape(label) + r"(?![a-z])",
            " ",
            folded,
        )
        remainder = re.sub(
            r"(?i)\b(?:the|a|an|your|and|of|on|for|is|are)\b",
            " ",
            remainder,
        )
        remainder = re.sub(r"\s+", " ", remainder).strip(" .:-")
        if not remainder:
            return True
    if folded in {"title", "essay title", "report title"}:
        return True
    if _PROGRAMME_FIELD.fullmatch(folded) or (
        _PROGRAMME_ASK.search(folded) and not _PROGRAMME_ASK.sub(" ", folded).strip()
    ):
        return True
    return False


def _plausible_field(phrase: str) -> bool:
    if not phrase or len(phrase) > 60:
        return False
    if set(phrase) <= set("-:| "):
        return False
    words = phrase.split()
    if not 1 <= len(words) <= 6:
        return False
    if not re.search(r"[A-Za-z]", phrase):
        return False
    if len(words) <= 3 and _BANDISH.search(phrase):
        return False
    folded = phrase.casefold()
    if folded in {"title page", "cover page", "front page", "criterion", "feedback"}:
        return False
    if _NAME_OFF.search(phrase) or _NEG_START.search(phrase):
        return False
    return True


def _display_label(phrase: str) -> str:
    shown = re.sub(r"\s+", " ", phrase).strip(" .:-")
    if shown and shown.casefold() == shown:
        shown = shown[0].upper() + shown[1:]
    return shown


def _norm_phrase(text: str) -> str:
    folded = text.casefold().replace("–", "-").replace("—", "-")
    folded = re.sub(r"[^a-z0-9]+", " ", folded)
    return re.sub(r"\s+", " ", folded).strip()


def _stated_cover_values(text: str) -> list[str]:
    """Title, module, and code the brief already prints. They are values, not fields."""
    values: list[str] = []
    for pattern in (_MODULE_TITLE, _ASSIGNMENT_LINE, _BRIEF_TITLE_LINE):
        for match in pattern.finditer(text):
            value = match.group(1).strip()
            if value:
                values.append(value)
    values.extend(_MODULE_CODE.findall(text))
    return values


def _is_stated_value(phrase: str, values: list[str]) -> bool:
    folded = _norm_phrase(phrase)
    if len(folded) < 3:
        return False
    for value in values:
        norm = _norm_phrase(value)
        if norm and (folded == norm or folded in norm):
            return True
    return False


def _mentions_known_field(phrase: str) -> bool:
    """True when the phrase is about a field the known keys already record."""
    folded = phrase.casefold()
    return any(_has_label(folded, label) for label, _key in _TITLE_LABELS)


def _not_a_cover_field(phrase: str, values: list[str]) -> bool:
    """Instruction prose, a sample line, or a layout note is not a cover field."""
    folded = phrase.casefold().strip()
    if not folded or _STATUS_LINE.fullmatch(folded):
        return True
    if _mentions_known_field(phrase):
        return True
    if _is_stated_value(phrase, values):
        return True
    if re.search(r"\d", phrase):
        return True
    if _INSTRUCTION_WORD.search(phrase) or _LAYOUT_WORD.search(phrase):
        return True
    if _CRUMB_LABEL.search(phrase):
        return True
    words = [word.strip(" .:-") for word in folded.split()]
    words = [word for word in words if word]
    if len(words) == 1 and words[0] in _NOT_A_FIELD:
        return True
    fillers = _NOT_A_FIELD | {"and", "or", "the", "a", "of"}
    if words and all(word in fillers for word in words):
        return True
    return False


def _unknown_cover_labels(ask: str, brief: str = "") -> list[str]:
    """Labels the brief asks for that are not the known title-page keys.

    A sentence that tells the student what to do, a sample of the finished
    page, and a marking comment are not fields. A real asked field stays,
    even when its value is empty.
    """
    values = _stated_cover_values(brief)
    labels: list[str] = []
    seen: set[str] = set()
    for phrase in _phrase_items(ask):
        if _known_phrase(phrase) or not _plausible_field(phrase):
            continue
        if _not_a_cover_field(phrase, values):
            continue
        shown = _display_label(phrase)
        key = shown.casefold()
        if not shown or key in seen:
            continue
        seen.add(key)
        labels.append(shown)
    return labels


def _real_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or _PLACEHOLDER_TITLE.fullmatch(text):
        return ""
    return text


def gate_tip_cover_title(text: str) -> bool:
    """True when text is a gate or genre tip line, not a brief assessment title."""
    cleaned = text.strip()
    if not cleaned:
        return False
    folded = cleaned.casefold()
    if _GATE_TIP_TITLE.search(cleaned):
        return True
    if _BAND_ONLY_TITLE.match(cleaned):
        return True
    if "how to score" in folded and re.search(r"\d{1,3}\s*\+", cleaned):
        return True
    return False


def _cover_stored_title(value: object) -> str:
    """Pack or report title usable on the cover. Gate tips and Draft are rejected."""
    text = _real_title(value)
    if text and gate_tip_cover_title(text):
        return ""
    return text


def stored_cover_title(pack: dict[str, Any], report: dict[str, Any]) -> str:
    """A real title already on the pack or the report.

    A placeholder such as Draft, a gate tip, the brief, and the question are
    not a stored title. Nothing is invented.
    """
    for source in (pack, report):
        if not isinstance(source, dict):
            continue
        found = _cover_stored_title(source.get("title"))
        if found:
            return found
    return ""


def _without_programme_name(text: str) -> str:
    """Drop a programme-name ask so the leftover word name is not a student name.

    ``programme name``, ``name of the programme``, and ``programme's name`` are
    the same ask. A student-name ask in the same sentence is left in place.
    """
    return _PROGRAMME_NAME_ASK.sub(" ", text)


def _positive_name_ask(ask: str) -> bool:
    """True when a title-page sentence asks for the name and does not ban it."""
    for sentence in re.split(r"[\n.!?]+", ask):
        if not _has_label(_without_programme_name(sentence.casefold()), "name"):
            continue
        if _NAME_OFF.search(sentence) or _NEG_START.search(sentence):
            continue
        return True
    return False


def title_page_spec(text: str) -> dict[str, Any]:
    """Fields the brief or its marking table lists. Nothing else is assumed."""
    spec: dict[str, Any] = {
        "fields": [],
        "registration": False,
        "name": "silent",
        "programme": False,
        "labels": [],
    }
    if not isinstance(text, str) or not text.strip():
        return spec
    labels = _plain_brief(text)
    if _NAME_OFF.search(labels) or _ANONYMOUS_MARKING.search(labels):
        spec["name"] = "forbidden"
    elif _NAME_ON.search(labels):
        spec["name"] = "required"
    spec["registration"] = _registration_asked(labels)
    spec["programme"] = _PROGRAMME_ASK.search(labels) is not None
    ask = "\n".join(
        part for part in (_title_page_blob(labels), _marking_title_asks(labels)) if part
    )
    folded = ask.casefold()
    if folded:
        for label, key in _TITLE_LABELS:
            if key == "name" and spec["name"] == "forbidden":
                continue
            if key == "name" and not _positive_name_ask(ask):
                continue
            if key == "registration" and not spec["registration"]:
                continue
            if _has_label(folded, label) and key not in spec["fields"]:
                spec["fields"].append(key)
        phrases = _phrase_items(ask)
        if "assignment_title" not in spec["fields"]:
            for phrase in phrases:
                cleaned = _ASK_ARTICLE.sub("", phrase.casefold().strip()).strip()
                if cleaned == "title":
                    spec["fields"].append("assignment_title")
                    break
        if not spec["programme"]:
            for phrase in phrases:
                cleaned = _ASK_ARTICLE.sub("", phrase.casefold().strip()).strip()
                if _PROGRAMME_FIELD.fullmatch(cleaned):
                    spec["programme"] = True
                    break
        if "name" in spec["fields"] and spec["name"] == "silent":
            spec["name"] = "required"
    if spec["name"] == "forbidden":
        spec["fields"] = [key for key in spec["fields"] if key != "name"]
    if not spec["registration"]:
        spec["fields"] = [key for key in spec["fields"] if key != "registration"]
    elif "registration" not in spec["fields"]:
        spec["fields"].append("registration")
    spec["labels"] = _unknown_cover_labels(ask, labels)
    return scrub_title_page_labels(spec, labels)


def scrub_title_page_labels(spec: dict[str, Any], brief: str = "") -> dict[str, Any]:
    """Drop mark-scheme crumbs from stored title-page labels. Real fields stay."""
    if not isinstance(spec, dict):
        return spec
    raw = spec.get("labels")
    if not isinstance(raw, list) or not raw:
        return spec
    values = _stated_cover_values(brief) if isinstance(brief, str) and brief.strip() else []
    cleaned: list[str] = []
    seen: set[str] = set()
    for label in raw:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if not text or not cover_label_kept(text, values):
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(_display_label(text))
    out = dict(spec)
    out["labels"] = cleaned
    return out


def cover_label_kept(phrase: str, values: list[str] | None = None) -> bool:
    """True when phrase is an asked cover field, not an instruction or mark-scheme crumb.

    A label already stored on the assignment record is judged again here.
    """
    text = phrase.strip().rstrip(":").strip()
    if not text or not _plausible_field(text) or _known_phrase(text):
        return False
    if _not_a_cover_field(text, values or []):
        return False
    return True
