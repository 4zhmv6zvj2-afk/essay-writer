"""Universal cover-page specification, title sanitising, field resolution, and page layout."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from essay_writer.brief import brief_io as essay_brief_io
from essay_writer.brief.programme import STUDENT_KEYS
from essay_writer.citations.textutil import unmarked_labels
from essay_writer.workspace.paths import module_code, sequence_number

NAME_KEYS = frozenset({"student_name", "student"})
NUMBER_KEYS = frozenset({"student_number", "student_id", "student_no", "registration_number"})

_CODE_CORE = r"[A-Z]{2,6}(?:[ _-]?\d{3,4}[A-Z]{0,8})"
_CODE_BOUNDARY = r"(?!\d|-\d|\.\d)\b"
_MODULE_CODE = re.compile(
    rf"(?m)^[ \t]*+(?:\|[ \t]*+)?(?:#{{1,3}}[ \t]++)?(?:[-*•][ \t]++)?"
    rf"(?i:(?:module|course|unit|subject|paper)"
    rf"(?:[ \t]++code\b[ \t]*+(?:[:\-][ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)?|"
    rf"[ \t]*+(?:[:\-][ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)))"
    rf"({_CODE_CORE}){_CODE_BOUNDARY}"
)
_INLINE_MODULE_CODE = re.compile(
    rf"(?i:\bmodule(?:\s++code\b\s*+[:\-]?|\s*+[:\-]))\s*+({_CODE_CORE}){_CODE_BOUNDARY}"
)
_MODULE_TITLE = re.compile(
    r"(?im)^[ \t]*+(?:\|[ \t]*+)?(?:module|course|unit|subject|paper)[ \t]++(?:title|name)"
    r"[ \t]*+(?::[ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)(\S[^\n]*+)$"
)
_LABELLED_CODE_TITLE = re.compile(
    rf"(?m)^[ \t]*(?:#{{1,3}}[ \t]+)?(?:[-*•][ \t]+)?"
    rf"(?i:(?:module|course|unit|subject|paper)(?:[ \t]+code)?[ \t]*[:\-])[ \t]*"
    rf"(?P<code>{_CODE_CORE}){_CODE_BOUNDARY}"
    rf"(?:[ \t]*(?::|[—–]|-[ \t])[ \t]*|[ \t]+)(?P<title>[A-Za-z][^\n]*)$"
)
_HEADER_CODE_TITLE = re.compile(
    rf"(?m)^[ \t]*(?:#{{1,3}}[ \t]+)?(?P<code>{_CODE_CORE}){_CODE_BOUNDARY}"
    rf"[ \t]*(?::|[—–]|-[ \t])[ \t]*(?P<title>[A-Z][^\n]*)$"
)
_NON_MODULE_PREFIXES = frozenset(
    "ANNEX APA AY CHAP COVID DOI EU FIG FY HTML HTTP IEEE ISBN ISO ISSN JSON MLA "
    "NO PAGE PART PP REF RFC SARS SEC SECT STEP TAB TASK TERM UK UN US VOL WEEK YAML".split()
)
_UNLABELLED_NON_MODULE_PREFIXES = frozenset(
    "APR ASSESS AUG AUTUMN BLDG CASE CLASS CODE COURSE DATE DEC DRAFT ESSAY EXAM "
    "FALL FEB FILE FINAL GRADE GRANT GROUP HALL ITEM JAN JUL JULY JUN JUNE LAB "
    "LEVEL MAR MAY MODULE NOV OCT PAPER QUIZ REPORT ROOM SEM SEP SEPT SPRING "
    "STUDY SUMMER TEAM UNIT WINTER YEAR".split()
)
_LIST_MARKER = r"(?:(?:[-*•]|\d{1,2}[.)])[ \t]+)"
_TITLE_LEAD = rf"(?:^[ \t]*{_LIST_MARKER}?|[.!?]\s+)"
_COVER_CLAUSE_BODY = r"([^\n.]++(?:\.(?!\s+[A-Z]|\s*$)[^\n.]*+)*+)"
_TITLE_PAGE = re.compile(
    rf"(?im)^[ \t]*+{_LIST_MARKER}?(?:title|cover)[ \t]++(?:page|sheet)"
    r"(?:\s*+\([^()\n]{1,40}\))?[ \t]*+:[ \t]*+(?:\|[ \t]*+)?([^|\n]++)$"
)
_TITLE_PAGE_SAYS = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:(?:the|a|an|your)\s+)?(?:anonymous\s+)?"
    r"(?:title|cover)\s+(?:page|sheet)\s+"
    r"(?:(?:should|must|needs\s+to|needs)\s+|(?:with|showing|containing|including|listing)\s+)"
    rf"{_COVER_CLAUSE_BODY}"
)
_TITLE_PAGE_WITH = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:please\s+)?"
    r"(?:include|provide|attach|add|use|submit)\s+"
    r"(?:(?:a|an|the|your)\s+)?(?:anonymous\s+)?"
    r"(?:title|cover)\s+(?:page|sheet)\s+"
    r"(?:with|showing|containing|including|listing|stating|specifying)\s+"
    rf"{_COVER_CLAUSE_BODY}"
)
_TITLE_PAGE_ON = re.compile(
    rf"(?im){_TITLE_LEAD}"
    r"(?:"
    r"on\s+(?:the|a|an|your)\s+(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\s*+,?\s*+"
    r"(?:please\s+)?(?:include|show|list|state|provide|put|give)\s+([^.!?\n]+)"
    r"|"
    r"(?:please\s+)?(?:include|show|list|state|provide|put|give)\s+([^.!?\n]+?)\s+"
    r"on\s+(?:the|a|an|your)\s+(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\b"
    r")"
)
_MINT_STOP = frozenset({"the", "a", "an", "of", "and", "for", "module", "assignment", "individual"})

# "your name" is the usual object of a ban. It is not a request for the name.
_NAME_OFF = re.compile(
    r"(?i)(?:"
    r"\bname (?:does not|must not|should not)\b|"
    r"\b(?:do not|don['\u2019]t|must not|should not|never)\s+"
    r"(?:include|print|show|put|write|add|state|list|provide|give)\s+"
    r"(?:(?:the|a|your)\s+)?(?:student\s+)?name\b|"
    r"\b(?:omit|exclude|remove|avoid)\s+(?:(?:the|a|your)\s+)?(?:student\s+)?name\b|"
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
    r"\banonymously\s+marked\b|"
    r"\bsubmit(?:ted)?\s+anonymously\b"
    r")"
)
_ANONYMOUS_NEG_BEFORE = re.compile(r"(?i)\b(?:no|not|non[- ]?|without)\s*$")
_ANONYMOUS_NEG_AFTER = re.compile(
    r"(?i)^[ \t]*+(?:(?:here|for\s++this\s++(?:module|assignment|assessment|task|coursework))\s++)?"
    r"(?:does\s++not\s++apply|do\s++not\s++apply|doesn['\u2019]t\s++apply|"
    r"will\s++not\s++apply|is\s++not\s++(?:used|applied|required|in\s++(?:place|effect|use))|"
    r"not\s++(?:used|applied|required|applicable)|n/?a)\b"
)
_NON_STUDENT_NAME_ASK = re.compile(
    r"(?i)\b(?:(?:module|course|unit|programme|program|academic|clinical)\s+)?"
    r"(?:module|course|unit|tutor|lecturer|instructor|supervisor|marker|examiner|"
    r"leader|convenor|convener|co-?ordinator|director|assessor|professor|prof\.?|"
    r"teacher|mentor|advis[eo]r|author|firm|employer|partner|hospital|trust|patient|"
    r"university|institution|college|school|faculty|department|company|organisation|organization|"
    r"client)(?:['\u2019]s)?\s+name\b|"
    r"\bname\s+of\s+(?:the\s+)?(?:(?:module|course|unit|programme|program)\s+)?"
    r"(?:module|course|unit|tutor|lecturer|supervisor|leader|convenor|convener|"
    r"co-?ordinator|director|assessor|university|institution|company|organisation|organization)\b"
)
_NAME_ON = re.compile(
    r"(?i)(?:include|show|print|carries|with) (?:the |a |your )?student name|"
    r"title page[^\n]{0,80}\bstudent name\b"
)
# A positive ask. Negations are scoped to the registration clause so banning the
# student name in the same sentence does not cancel a requested student number.
_REG_TERM = (
    r"(?:registration numbers?|registration nos?\.?|"
    r"student numbers?|student nos?\.?|student ids?|"
    r"candidate numbers?|enrolment numbers?|enrollment numbers?|matriculation numbers?)"
)
_REG_ASK = re.compile(rf"(?i)\b{_REG_TERM}\b")
_REG_NON_COVER = re.compile(
    r"(?i)\b(?:"
    r"turnitin|moodle|blackboard|canvas|vle|portal|"
    r"filename|file\s*name|name\s+(?:your|the)\s+(?:uploaded\s+)?file|"
    r"save\s+(?:your|the)\s+file\s+as|upload\s+(?:to|via|on)|"
    r"submit(?:ted|ting)?\s+(?:via|through|on|to)\s+(?:turnitin|moodle|blackboard|canvas|vle|portal)|"
    r"log\s*in|login|sign\s*in|password|subject\s+line|"
    r"extension\s+request|mitigating\s+circumstances|"
    r"student\s+services|helpdesk|it\s+support|support\s+desk|enquir(?:y|ies)|"
    r"email(?:ing)?\s+(?:the\s+)?(?:department|office|admin|support|helpdesk|faculty|school)|"
    r"contact\s+(?:student\s+services|support|helpdesk|the\s+(?:department|office|admin)|us)|"
    r"data\s+privacy|dataset|survey|anonymi[sz]ed|"
    r"companies\s+house|company|corporate|charity|vat|tax|vehicle|patent|clinical\s+trial|ethics"
    r")\b"
)
_REG_COVER_CUE = re.compile(
    r"(?i)\b(?:title\s+(?:page|sheet)|cover\s+(?:page|sheet)|front\s+(?:page|sheet)|header|footer)\b"
)
_REG_NEG = re.compile(
    rf"(?i)(?:"
    rf"\b(?:do not|don['\u2019]t|must not|should not|never|avoid)\s+"
    rf"(?:include|print|show|put|write|add|list|state|provide|give)\s+"
    rf"(?:(?:the|a|an|your|their|any)\s+)?"
    rf"(?:(?:student\s+)?name\s*(?:,\s*|or\s+|and\s+|nor\s+)(?:(?:the|a|an|your|their|any)\s+)?)?"
    rf"{_REG_TERM}\b|"
    rf"\b(?:omit|exclude|remove|leave\s+off)\s+"
    rf"(?:(?:the|a|an|your|their|any)\s+)?"
    rf"(?:(?:student\s+)?name\s*(?:,\s*|or\s+|and\s+|nor\s+)(?:(?:the|a|an|your|their|any)\s+)?)?"
    rf"{_REG_TERM}\b|"
    rf"\b(?:no|without|not|neither)\s+"
    rf"(?:(?:the|a|an|your|their|any)\s+)?"
    rf"(?:(?:student\s+)?name\s+(?:or|and|nor)\s+(?:(?:the|a|an|your|their|any)\s+)?)?"
    rf"{_REG_TERM}\b|"
    rf"\b{_REG_TERM}\s+(?:does not|must not|should not|is not|stays off)\b|"
    rf"\bleave\s+(?:(?:the|a|your|their)\s+)?{_REG_TERM}\s+off\b"
    rf")"
)
_TITLE_HEADING = re.compile(
    r"(?i)^\s*+(?:#{1,3}\s*+)?(?:anonymous\s+)?(?:title|cover)\s+(?:page|sheet)\s*+:?\s*+$"
)
_TITLE_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_TITLE_NEXT = re.compile(
    r"(?i)^\s*+(?:#{1,3}\s*+)?(?:aim|assignment(?:\s+task|\s+question)?|question|task|"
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
_PROGRAMME_NAME_ASK = re.compile(rf"(?i)\b(?:{_PROGRAMME_NAME})\b")
_PROGRAMME_FIELD = re.compile(
    r"(?i)^(?:"
    r"(?:(?:degree|course|study|academic)\s+)?program(?:me)?(?:\s+(?:name|code|title|of\s+study))?"
    r"|degree(?:\s+(?:name|title|programme|program|course))?"
    r"|award(?:\s+title)?"
    r"|name\s+of\s+(?:(?:the|a|an)\s+)?(?:(?:degree|course)\s+)?program(?:me)?"
    r"|(?:(?:degree|course)\s+)?program(?:me)?['\u2019]s\s+name"
    r"|partner\s+institution"
    r")$"
)
_BRIEF_PROGRAMME_LINE = re.compile(
    r"(?im)^[ \t]*+(?:[-*•][ \t]++)?(?:\*\*)?(?:(?:degree|course)[ \t]++)?"
    r"(?:program(?:me)?|degree(?:[ \t]++(?:title|name))?)(?:\*\*)?[ \t]*+"
    r"(?::[ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)([^\n]++)$"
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
_DOC_SECTION_LABEL = re.compile(
    r"(?i)\b(?:abstract|executive\s+summary|table\s+of\s+contents|"
    r"introduction|conclusion|methodology|literature\s+review|discussion|"
    r"recommendations?|bibliography)\b"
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
_NEG_START = re.compile(
    r"(?i)^(?:(?:the|a|an|your)\s+(?:title|cover)\s+(?:page|sheet)\s+)?"
    r"(?:do not|don['\u2019]t|must not|should not|cannot|may not|never|"
    r"not\s+(?:include|contain|show|display|list|have|put|state|print|add|mention|write)\b|"
    r"not your|without|omit|exclude|remove|leave off|no\b)"
)
_INLINE_NAME_EXCLUSION_TAIL = re.compile(
    r"(?i)^((?:not|without)\s+(?:your\s+)?(?:student\s+)?name|no\s+(?:student\s+)?name)"
    r"\s*,\s*(?:(?:and|but|plus)\s+)?(.+)$"
)
_CLAUSE_NEG_SPLIT = re.compile(
    r"(?i)(?:;\s*|,\s*(?:and\s+)?(?=(?:not\s+your|without\b|no\s+(?:student\s+)?|must\s+not|should\s+not|do\s+not|don['\u2019]t|omit\b|exclude\b))|"
    r"\band\s+(?=(?:must\s+not|should\s+not|do\s+not|don['\u2019]t|never\b|omit\b|exclude\b)))"
)
_ABBREV_DOT = re.compile(r"(?i)\b(nos?|e\.g|i\.e|etc|dr|prof)\.")

_COVER_RESIDUE = re.compile(
    r"(?i)^(?:"
    r"registration number\s*:|"
    r"word count\s*:|"
    r"counted words\s*:|"
    r"stated word count\s*:|"
    r"conclusion\s*:|"
    r"module title\s*:|"
    r"module code\s*:|"
    r"assignment title\s*:|"
    r"name\s*:"
    r")"
)
_MARGIN = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*cm\s+margins")
_PAGE_RIGHT = re.compile(
    r"(?i)(?:"
    r"page\s+numbers?.{0,80}?(?:lower|bottom)[\s-]*right"
    r"|(?:lower|bottom)[\s-]*right.{0,80}?page\s+numbers?"
    r")"
)
_SIZE = re.compile(r"(?i)\bsize\s+12\b")
_HEADING_LARGER = re.compile(r"(?i)heading[^\n]{0,40}\b(?:14|16|18|larger)\b")
_JUSTIFY = re.compile(
    r"(?i)(?:"
    r"(?:body\s+text|text|paragraphs?|margins?|layout|formatting|pages?|alignment)\b"
    r"[^\n.!?]{0,40}\b(?:fully\s+|left\s+and\s+right\s+)?justified\b"
    r"|\b(?:fully\s+)?justif(?:ied|y)\s+(?:(?:the|your|all)\s+)?(?:body\s+)?(?:text|paragraphs?|margins?)\b"
    r")"
)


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


def _is_valid_module_code(code: str, *, unlabelled: bool = False) -> bool:
    prefix_match = re.match(r"^([A-Z]{2,6})", code)
    if not prefix_match:
        return False
    prefix = prefix_match.group(1)
    if prefix in _NON_MODULE_PREFIXES:
        return False
    if unlabelled and (
        prefix in _UNLABELLED_NON_MODULE_PREFIXES
        or re.match(r"^[A-Z]{2,6}[ -](?:19|20)\d{2}$", code) is not None
    ):
        return False
    return True


def _header_code_and_title(plain: str) -> tuple[str | None, str]:
    for pattern, unlabelled in ((_LABELLED_CODE_TITLE, False), (_HEADER_CODE_TITLE, True)):
        for match in pattern.finditer(plain):
            code = match.group("code").strip()
            if _is_valid_module_code(code, unlabelled=unlabelled):
                return code, match.group("title").strip()
    return None, ""


def module_title_from_brief(text: str) -> str:
    """The module title line the brief prints, or empty string when absent."""
    if not isinstance(text, str) or not text.strip():
        return ""
    plain = _plain_brief(text)
    match = _MODULE_TITLE.search(plain)
    if match:
        return match.group(1).strip()
    _code, title = _header_code_and_title(plain)
    return title


def module_id_from_brief(text: str) -> str | None:
    """The code the brief prints, or a short id from the module title."""
    if not isinstance(text, str) or not text.strip():
        return None
    plain = _plain_brief(text)
    found = [code for code in _MODULE_CODE.findall(plain) if _is_valid_module_code(code)]
    if not found:
        found = [code for code in _INLINE_MODULE_CODE.findall(plain) if _is_valid_module_code(code)]
    if found:
        return max(found, key=len)
    header_code, _header_title = _header_code_and_title(plain)
    if header_code:
        return header_code
    title = module_title_from_brief(text)
    if title:
        return mint_module_id(title)
    return None


def _plain_brief(text: str) -> str:
    """Brief text with emphasis and non-breaking spaces removed, for label reads."""
    plain = text.replace("\u00a0", " ").replace("\u202f", " ")
    return unmarked_labels(plain)


def _registration_asked(labels: str, *, cover_ask: str = "") -> bool:
    """True when a sentence asks for a registration number on the cover and does not cancel it."""
    restrict_to_cover = bool(cover_ask.strip()) and _REG_ASK.search(cover_ask) is None
    for sentence in re.split(r"[\n.!?]+", labels):
        if _REG_ASK.search(sentence) is None:
            continue
        if _REG_NEG.search(sentence):
            continue
        if _REG_NON_COVER.search(sentence) and _REG_COVER_CUE.search(sentence) is None:
            continue
        if restrict_to_cover and (
            _REG_COVER_CUE.search(sentence) is None and _ANONYMOUS_MARKING.search(sentence) is None
        ):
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


def _anonymous_marking_active(labels: str) -> bool:
    for match in _ANONYMOUS_MARKING.finditer(labels):
        floor = max(0, match.start() - 24)
        nl = labels.rfind("\n", floor, match.start())
        before = labels[(nl + 1 if nl != -1 else floor) : match.start()]
        after = labels[match.end() : match.end() + 64]
        if _ANONYMOUS_NEG_BEFORE.search(before) or _ANONYMOUS_NEG_AFTER.match(after):
            continue
        return True
    return False


def _marking_title_asks(labels: str) -> str:
    """Title-page asks written in the marking table. Other rows are not fields."""
    span = essay_brief_io.marking_table_span(labels)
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
                after = re.split(r"(?i)\b(?:title page|cover page)\b", cell, maxsplit=1)[-1]
                if not re.match(
                    r"(?i)^\s*(?::|with\b|includ(?:e|es|ing)\b|show(?:s|ing)?\b|contain(?:s|ing)?\b|"
                    r"list(?:s|ing)?\b|must\b|should\b|has\b|carries\b|states?\b|specif(?:y|ies)\b)",
                    after,
                ):
                    continue
                tail = after.strip(" :.-")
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


def _split_cover_clauses(ask: str) -> tuple[list[str], list[str]]:
    """Split title-page ask text into (positive_clauses, negative_clauses)."""
    positive: list[str] = []
    negative: list[str] = []
    for raw in ask.splitlines():
        line = _TITLE_BULLET.sub("", raw[:4000]).strip()
        if not line or line.startswith("|"):
            continue
        safe_line = _ABBREV_DOT.sub(r"\1", line)
        for sentence in re.split(r"[.!?]+", safe_line):
            sentence = re.sub(r"\([^()]*\)", " ", sentence)
            sentence = re.sub(r"\s+", " ", sentence).strip(" -*")
            if not sentence:
                continue
            for clause in _CLAUSE_NEG_SPLIT.split(sentence):
                clause = clause.strip(" ,;:-*")
                if not clause:
                    continue
                if _NEG_START.search(clause) or _NAME_OFF.search(clause):
                    inline_tail = _INLINE_NAME_EXCLUSION_TAIL.match(clause)
                    if inline_tail is not None:
                        negative.append(inline_tail.group(1).strip())
                        rest_clause = inline_tail.group(2).strip(" ,;:-*")
                        if rest_clause:
                            if _NEG_START.search(rest_clause) or _NAME_OFF.search(rest_clause):
                                negative.append(rest_clause)
                            else:
                                positive.append(rest_clause)
                    else:
                        negative.append(clause)
                elif _REG_ASK.search(clause) and _REG_NEG.search(clause):
                    negative.append(clause)
                else:
                    positive.append(clause)
    return positive, negative


def _phrase_items(ask: str) -> list[str]:
    """Field phrases in a title-page ask. Negated clauses are excluded without wiping siblings."""
    items: list[str] = []
    positive, _negative = _split_cover_clauses(ask)
    for clause in positive:
        sentence = clause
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
    if _PROGRAMME_FIELD.fullmatch(folded):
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
    if (len(words) <= 3 or re.search(r"(?i)\b(?:is|are|was|were)\b", phrase)) and _BANDISH.search(
        phrase
    ):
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


def stated_cover_values(text: str) -> list[str]:
    """Title, module, and code the brief already prints. They are values, not fields."""
    values: list[str] = []
    for pattern in (_MODULE_TITLE, _ASSIGNMENT_LINE, _BRIEF_TITLE_LINE):
        for match in pattern.finditer(text):
            value = match.group(1).strip()
            if value:
                values.append(value)
    values.extend(code for code in _MODULE_CODE.findall(text) if _is_valid_module_code(code))
    header_code, header_title = _header_code_and_title(_plain_brief(text))
    if header_code and header_code not in values:
        values.append(header_code)
    if header_title and header_title not in values:
        values.append(header_title)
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
    folded = _NON_STUDENT_NAME_ASK.sub(" ", phrase.casefold())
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
    if _CRUMB_LABEL.search(phrase) or _DOC_SECTION_LABEL.search(phrase):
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
    values = stated_cover_values(brief)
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


def real_title(value: object) -> str:
    """Non-empty title string that is not a placeholder such as Draft or Final."""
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


def cover_stored_title(value: object) -> str:
    """Pack or report title usable on the cover. Gate tips and Draft are rejected."""
    text = real_title(value)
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
        found = cover_stored_title(source.get("title"))
        if found:
            return found
    return ""


def _without_programme_name(text: str) -> str:
    """Drop non-student name asks so the leftover word name is not a student name.

    ``programme name``, ``module name``, ``tutor name``, etc. are not student
    name asks. A student-name ask in the same sentence is left in place.
    """
    return _NON_STUDENT_NAME_ASK.sub(" ", _PROGRAMME_NAME_ASK.sub(" ", text))


def _positive_name_ask(ask: str) -> bool:
    """True when a positive title-page clause asks for the student's name."""
    positive, _negative = _split_cover_clauses(ask)
    for clause in positive:
        if _has_label(_without_programme_name(clause.casefold()), "name"):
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
    if _NAME_OFF.search(labels) or _anonymous_marking_active(labels):
        spec["name"] = "forbidden"
    elif _NAME_ON.search(labels):
        spec["name"] = "required"
    explicit_cover = _title_page_blob(labels)
    spec["registration"] = _registration_asked(labels, cover_ask=explicit_cover)
    ask = "\n".join(part for part in (explicit_cover, _marking_title_asks(labels)) if part)
    if ask:
        positive_clauses, negative_clauses = _split_cover_clauses(ask)
        positive_folded = "\n".join(positive_clauses).casefold()
        negative_folded = "\n".join(negative_clauses).casefold()
        forbidden_fields = {
            key
            for label, key in _TITLE_LABELS
            if key != "name" and _has_label(negative_folded, label)
        }
        for label, key in _TITLE_LABELS:
            if key in forbidden_fields:
                continue
            if key == "name" and spec["name"] == "forbidden":
                continue
            if key == "name" and not _positive_name_ask(ask):
                continue
            if key == "registration" and not spec["registration"]:
                continue
            if _has_label(positive_folded, label) and key not in spec["fields"]:
                spec["fields"].append(key)
        phrases = _phrase_items(ask)
        if "assignment_title" not in spec["fields"] and "assignment_title" not in forbidden_fields:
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
        if forbidden_fields:
            spec["fields"] = [key for key in spec["fields"] if key not in forbidden_fields]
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
    values = stated_cover_values(brief) if isinstance(brief, str) and brief.strip() else []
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


def assignment_on_cover(
    pack: dict[str, Any],
    report: dict[str, Any],
    brief: str,
) -> str:
    """The assignment title the cover prints.

    A pack title of Draft is the working file, not the assignment title.
    The brief's own assignment-title line is used when the pack has none.
    Nothing is invented.
    """
    for key in ("assessment", "title"):
        if not isinstance(pack, dict):
            break
        found = cover_stored_title(pack.get(key))
        if found:
            return found
    found = cover_stored_title(report.get("title"))
    if found:
        return found
    if not isinstance(brief, str):
        return ""
    match = _ASSIGNMENT_LINE.search(brief)
    if match is not None:
        return match.group(1).strip()
    match = _BRIEF_TITLE_LINE.search(brief)
    if match is None:
        return ""
    return match.group(1).strip()


def cover_residue_line(line: str, cover_lines: list[str] | None = None) -> bool:
    """An earlier cover line or a Draft wrapper line. Essay prose is kept."""
    text = line.strip()
    if not text:
        return True
    if gate_tip_cover_title(text):
        return True
    folded = text.casefold()
    if folded in {"draft", "references"}:
        return True
    if cover_lines:
        known = {item.strip().casefold() for item in cover_lines if item and item.strip()}
        if folded in known:
            return True
    if _COVER_RESIDUE.match(text):
        return True
    if text.endswith(":") and len(text.split()) <= 8:
        return True
    if len(text.split()) <= 6 and _CRUMB_LABEL.search(text):
        return True
    if len(text.split()) <= 24 and _FIELD_CUE.search(text) and _FIELD_CUE_WORTH.search(text):
        return True
    return False


def title_page_extra_values(pack: dict[str, Any]) -> dict[str, str]:
    """Values the pack supplies for asked title-page labels outside the known keys."""
    raw = pack.get("title_page_fields")
    if not isinstance(raw, dict):
        return {}
    kept: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        text = value.strip()
        if text:
            kept[key.casefold()] = text
    return kept


def custom_cover_value(label: str, pack: dict[str, Any]) -> str | None:
    """Stored value for a brief-named cover label. Nothing is invented."""
    key = label.casefold()
    found = title_page_extra_values(pack).get(key)
    if found:
        return found
    alias = key.replace(" ", "_")
    if alias in {"title", "essay_title", "programme"}:
        raw = pack.get("title" if alias == "essay_title" else alias)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def blank_field_labels(spec: dict[str, Any], brief: str = "") -> list[str]:
    """Cover labels for asked fields that are not known keys. The value stays blank.

    Labels already stored on the assignment record are filtered again, so a
    mark-scheme crumb cached from an earlier read is not printed.
    """
    values = stated_cover_values(brief) if isinstance(brief, str) and brief.strip() else []
    lines: list[str] = []
    for label in spec.get("labels") or []:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if text and cover_label_kept(text, values):
            lines.append(f"{text}:")
    return lines


def _cover_line_present(lines: list[str], text: str) -> bool:
    """True when an exact cover line or the same assignment title is already printed."""
    wanted = text.strip()
    if not wanted:
        return False
    folded = wanted.casefold()
    for line in lines:
        if line.strip() == wanted:
            return True
        if line.strip().casefold() == folded:
            return True
    return False


def _present_text(value: object) -> str:
    """Stored cover text. Whitespace is empty and is not a registration number."""
    if value in (None, "", False):
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


@dataclass(frozen=True)
class CoverFieldRow:
    """One cover row from the brief and marking table. Values are never invented."""

    label: str
    value: str
    kind: Literal["asked", "house"]
    key: str = ""


@dataclass(frozen=True)
class ResolvedCoverSpec:
    """Resolved cover specification and field values for one assignment and pack."""

    record: dict[str, Any]
    brief: str
    spec: dict[str, Any]
    fields: tuple[str, ...]
    stated_values: tuple[str, ...]
    module_title: str
    module_code: str
    sequence_label: str
    assignment_title: str
    registration_number: str
    student_name: str
    counted_words: int | None
    stated_words: int | None
    custom_fields: tuple[tuple[str, str], ...]
    programme: str = ""


def resolve_cover_spec_from_record(
    essay_id: str,
    record: dict[str, Any],
    brief: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    fallback_to_brief_spec: bool = True,
) -> ResolvedCoverSpec:
    """Resolve cover spec and stored field values from an already-loaded assignment record."""
    stored = record.get("title_page")
    if fallback_to_brief_spec:
        spec = (
            stored if isinstance(stored, dict) and stored.get("fields") else title_page_spec(brief)
        )
    else:
        spec = stored if isinstance(stored, dict) else {}

    raw_module_title = pack.get("module_title")
    if isinstance(raw_module_title, str) and raw_module_title.strip():
        module_title = raw_module_title.strip()
    else:
        module_title = module_title_from_brief(brief)

    raw_assignment = assignment_on_cover(pack, report, brief)
    assignment_title = (
        raw_assignment.strip() if isinstance(raw_assignment, str) and raw_assignment.strip() else ""
    )
    resolved_code = module_id_from_brief(brief) or module_code(essay_id)
    code_str = str(resolved_code) if resolved_code else ""
    sequence_label = essay_id if sequence_number(essay_id) is not None else code_str
    registration_number = _present_text(pack.get("registration_number")) or _present_text(
        pack.get("student_number")
    )
    raw_student = pack.get("student_name")
    student_name = (
        raw_student.strip() if isinstance(raw_student, str) and raw_student.strip() else ""
    )

    word_count = report.get("word_count") if isinstance(report, dict) else None
    raw_counted = word_count.get("counted") if isinstance(word_count, dict) else None
    counted_words = raw_counted if isinstance(raw_counted, int) else None
    raw_stated = word_count.get("stated") if isinstance(word_count, dict) else None
    stated_words = raw_stated if isinstance(raw_stated, int) else None

    stated_list = stated_cover_values(brief)
    custom: list[tuple[str, str]] = []
    for label in spec.get("labels") or []:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if not text:
            continue
        stored_value = custom_cover_value(text, pack)
        if stored_value:
            custom.append((text, stored_value))
        elif cover_label_kept(text, stated_list):
            custom.append((text, ""))

    programme = _present_text(pack.get("programme")) or _present_text(record.get("programme"))
    if not programme and brief:
        prog_match = _BRIEF_PROGRAMME_LINE.search(brief)
        if prog_match:
            programme = prog_match.group(1).strip().strip("*").strip()

    return ResolvedCoverSpec(
        record=record,
        brief=brief,
        spec=spec,
        fields=tuple(spec.get("fields") or ()),
        stated_values=tuple(stated_list),
        module_title=module_title,
        module_code=code_str,
        sequence_label=sequence_label,
        assignment_title=assignment_title,
        registration_number=registration_number,
        student_name=student_name,
        counted_words=counted_words,
        stated_words=stated_words,
        custom_fields=tuple(custom),
        programme=programme,
    )


def print_cover_row(row: CoverFieldRow) -> str:
    """Format one cover row. A filled custom field is a bare value; empty is Label:."""
    value = row.value
    label = row.label
    key = row.key
    if key == "registration":
        return f"Registration number: {value}" if value else "Registration number:"
    if key == "programme" and row.kind == "asked":
        if not value:
            return "Programme:"
        return value if value.casefold().startswith("programme:") else f"Programme: {value}"
    if key == "word_count":
        return f"Word count: {value}" if value else "Word count:"
    if key == "stated_word_count":
        return f"Stated word count: {value}"
    if key == "module_title" and not value:
        return "Module title:"
    if key == "module_code" and not value:
        return "Module code:"
    if key == "assignment_title" and not value:
        return "Assignment title:"
    if key == "name" and not value:
        return "Name:"
    if key == "custom" and not value:
        return f"{label}:"
    if value:
        return value
    if label:
        return f"{label}:"
    return ""


def _row_present(rows: list[CoverFieldRow], text: str) -> bool:
    wanted = text.strip()
    if not wanted:
        return False
    folded = wanted.casefold()
    for row in rows:
        line = print_cover_row(row)
        if line.strip() == wanted or line.strip().casefold() == folded:
            return True
    return False


def _put_stored_title_first(
    rows: list[CoverFieldRow],
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[CoverFieldRow]:
    """A real stored title is the first visible line. A placeholder stays off."""
    title = stored_cover_title(pack, report)
    if not title:
        return rows
    kept = [row for row in rows if print_cover_row(row).strip() != title]
    return [CoverFieldRow("", title, "house", "assignment_title"), *kept]


def _looks_like_name_line(line: str, pack: dict[str, Any]) -> bool:
    student = pack.get("student_name")
    if isinstance(student, str) and student.strip() and student.strip() in line:
        return True
    return False


def cover_field_rows_from_resolved(
    resolved: ResolvedCoverSpec,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    essay: bool,
) -> list[CoverFieldRow]:
    """Brief plus marking table → ordered cover rows from a resolved cover spec."""
    spec = resolved.spec
    record = resolved.record
    rows: list[CoverFieldRow] = []

    if spec.get("programme"):
        rows.append(CoverFieldRow("Programme", resolved.programme, "asked", "programme"))

    counted_str = str(resolved.counted_words) if resolved.counted_words is not None else ""

    for key in resolved.fields:
        if key == "module_title":
            rows.append(
                CoverFieldRow("Module title", resolved.module_title, "asked", "module_title")
            )
        elif key == "module_code":
            rows.append(CoverFieldRow("Module code", resolved.module_code, "asked", "module_code"))
        elif key == "assignment_title":
            rows.append(
                CoverFieldRow(
                    "Assignment title",
                    resolved.assignment_title,
                    "asked",
                    "assignment_title",
                )
            )
        elif key == "registration" and spec.get("registration"):
            rows.append(
                CoverFieldRow(
                    "Registration number",
                    resolved.registration_number,
                    "asked",
                    "registration",
                )
            )
        elif key == "word_count":
            rows.append(CoverFieldRow("Word count", counted_str, "asked", "word_count"))
        elif key == "name" and spec.get("name") == "required":
            rows.append(CoverFieldRow("Name", resolved.student_name, "asked", "name"))

    for label, value in resolved.custom_fields:
        rows.append(CoverFieldRow(label, value, "asked", "custom"))

    if spec.get("name") != "required":
        rows = [
            row
            for row in rows
            if row.key != "name" and not _looks_like_name_line(print_cover_row(row), pack)
        ]

    if not essay:
        if record.get("lock") == "entries" or record.get("format") == "reflective diary":
            if resolved.sequence_label and not _row_present(rows, resolved.sequence_label):
                rows.append(CoverFieldRow("", resolved.sequence_label, "house", "sequence_id"))
        return _put_stored_title_first(rows, pack, report)

    if record.get("active") is True and record.get("mapped") is False:
        return _put_stored_title_first(rows, pack, report)
    lock = record.get("lock")

    if lock in {None, "thesis", "purpose_and_scope"}:
        if resolved.sequence_label and not _row_present(rows, resolved.sequence_label):
            rows.append(CoverFieldRow("", resolved.sequence_label, "house", "sequence_id"))
        if resolved.assignment_title and not _row_present(rows, resolved.assignment_title):
            rows.append(CoverFieldRow("", resolved.assignment_title, "house", "assignment_title"))
        if lock in {None, "purpose_and_scope"} and not any(row.key == "word_count" for row in rows):
            rows.append(CoverFieldRow("Word count", counted_str, "house", "word_count"))

    if resolved.stated_words is not None and not any(
        row.key == "stated_word_count" for row in rows
    ):
        rows.append(
            CoverFieldRow(
                "Stated word count",
                str(resolved.stated_words),
                "house",
                "stated_word_count",
            )
        )

    return _put_stored_title_first(rows, pack, report)


def cover_lines_from_record(
    record: dict[str, Any],
    brief: str,
    pack: dict[str, Any],
    rows: list[CoverFieldRow],
) -> list[str]:
    """Print cover rows. Registration is ordered before counted words when stored."""
    stored = record.get("title_page")
    spec = stored if isinstance(stored, dict) and stored.get("fields") else title_page_spec(brief)
    lines = [print_cover_row(row) for row in rows]
    lines = [line for line in lines if line]
    if spec.get("name") != "required":
        lines = [line for line in lines if not _looks_like_name_line(line, pack)]
    return with_registration_line(lines, spec, pack)


def ensure_house_cover_lines_from_resolved(
    resolved: ResolvedCoverSpec,
    lines: list[str],
) -> list[str]:
    """Module or sequence id, assignment title, and report word count when the brief stayed silent."""
    record = resolved.record
    if record.get("active") is True and record.get("mapped") is False:
        return lines
    lock = record.get("lock")
    if lock not in {None, "thesis", "purpose_and_scope"}:
        return lines
    out = list(lines)
    if resolved.sequence_label and not _cover_line_present(out, resolved.sequence_label):
        out.append(resolved.sequence_label)
    if resolved.assignment_title and not _cover_line_present(out, resolved.assignment_title):
        out.append(resolved.assignment_title)
    if lock in {None, "purpose_and_scope"} and not any(
        item.startswith(("Word count:", "Counted words:")) for item in out
    ):
        if resolved.counted_words is not None:
            out.append(f"Word count: {resolved.counted_words}")
        else:
            out.append("Word count:")
    return out


def registration_cover_line(spec: dict[str, Any], pack: dict[str, Any]) -> str | None:
    """The registration line when the brief asks and a number is already stored."""
    if not spec.get("registration"):
        return None
    number = pack.get("registration_number") or pack.get("student_number")
    if number in (None, "", False):
        return None
    return f"Registration number: {number}"


def with_registration_line(
    lines: list[str],
    spec: dict[str, Any],
    pack: dict[str, Any],
) -> list[str]:
    """Put the stored registration on the one cover, before the counted words."""
    line = registration_cover_line(spec, pack)
    if line is None:
        return lines
    if any(item.startswith("Registration number:") for item in lines):
        return lines
    for index, item in enumerate(lines):
        if item.startswith(("Word count:", "Counted words:")):
            return lines[:index] + [line] + lines[index:]
    return lines + [line]


def layout_spec(text: str) -> dict[str, Any]:
    """Page layout the brief states, for every writing type. Silence leaves the app measurement."""
    spec: dict[str, Any] = {}
    if not isinstance(text, str) or not text.strip():
        return spec
    margin = _MARGIN.search(text)
    if margin:
        spec["margin_cm"] = float(margin.group(1))
    if _PAGE_RIGHT.search(text):
        spec["page_number"] = "right"
    if _SIZE.search(text) and not _HEADING_LARGER.search(text):
        spec["body_pt"] = 12
        spec["heading_pt"] = 12
    if _JUSTIFY.search(text):
        spec["justify"] = True
    return spec


_JUSTIFIED = re.compile(r"(?im)^[ \t]*(?:alignment|body alignment|body)\s*:\s*justif")
_LEFT = re.compile(r"(?im)^[ \t]*(?:alignment|body alignment|body)\s*:\s*left\b")


def stated_alignment(text: str) -> str | None:
    if not text:
        return None
    if _JUSTIFIED.search(text):
        return "justify"
    if _LEFT.search(text):
        return "left"
    return None


def missing_cover_fields_from_resolved(resolved: ResolvedCoverSpec) -> list[str]:
    """Required cover fields with no stored value. Custom labels use title_page_fields."""
    if resolved.record.get("mapped") is False or not isinstance(
        resolved.record.get("title_page"), dict
    ):
        return []
    spec = resolved.spec
    missing: list[str] = []
    if spec.get("registration") and not resolved.registration_number:
        missing.append("registration number")
    if "module_title" in resolved.fields and not resolved.module_title:
        missing.append("module title")
    if "module_code" in resolved.fields and not resolved.module_code:
        missing.append("module code")
    if "assignment_title" in resolved.fields and not resolved.assignment_title:
        missing.append("assignment title")
    if "word_count" in resolved.fields and resolved.counted_words is None:
        missing.append("word count")
    for label, value in resolved.custom_fields:
        if not value:
            missing.append(label.lower())
    return missing


def blocked_identity_keys_from_record(
    record: dict[str, Any],
    pack: dict[str, Any],
) -> list[str]:
    """Student fields the file must not carry, computed from the assignment record."""
    stored = record.get("title_page")
    spec = stored if record.get("mapped") is not False and isinstance(stored, dict) else None
    blocked: list[str] = []
    keys = set(STUDENT_KEYS) | {"registration_number"}
    for key in keys:
        if key not in pack or pack.get(key) in (None, "", False):
            continue
        if spec is None:
            blocked.append(key)
            continue
        if key in NAME_KEYS:
            if spec.get("name") != "required":
                blocked.append(key)
            continue
        if key in NUMBER_KEYS:
            if not spec.get("registration"):
                blocked.append(key)
            continue
        blocked.append(key)
    return blocked
