"""Conditional assignment requirements. Shared by Essay Bot, Writer, and independent review.

No mark scheme and no brief: daily-use essay or report. The gate does not block
and does not invent a mark scheme, a question, a format, or a band.

A brief with no mark scheme: format and question come from the brief. A missing
mark scheme does not block, and no band is invented. When a label leaves a
field empty, one obvious cue may fill that field. A stored answer beside the
brief fills a format or a question that is still empty. The brief file is not
rewritten.

A mark scheme: mark scheme, prescribed format, and assignment ask come first.
The aim is the highest band on that scheme, not merely a pass. On a conflict
with the brief, the mark scheme wins.

This is not mechanical gate 1. A missing brief is not a failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer.brief import brief_io as _brief_io
from essay_writer.brief.brief_contract import (
    CONTRACT_STAGES,
    GENERIC_ENTRY_RE,
    UNMAPPED_REASON,
    contract_for,
    contract_question,
    finalize_contract_title_page,
    genre_from_brief_text,
    writing_type_of,
)
from essay_writer.brief.brief_io import (
    PERCENT_RE,
    marking_table_bounds,
    marking_table_span,
)
from essay_writer.brief.cover_spec import (
    CoverFieldRow,
    ResolvedCoverSpec,
    blocked_identity_keys_from_record,
    cover_field_rows_from_resolved,
    cover_lines_from_record,
    ensure_house_cover_lines_from_resolved,
    layout_spec,
    missing_cover_fields_from_resolved,
    resolve_cover_spec_from_record,
    stated_alignment,
)
from essay_writer.brief.diary import section_word_plan
from essay_writer.citations.camp_cite_adapter import style_display_name
from essay_writer.citations.cite_open import read_gathered_text
from essay_writer.citations.textutil import (
    COMMON_STOPWORDS,
    citations_excluded_from_text,
    content_words,
    unmarked_labels,
    word_band_from_brief_text,
)
from essay_writer.citations.writer_markers import is_reference_line
from essay_writer.model_contract import ContractRefusal, parse_confirmed_question
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import (
    refuse_repo_write,
    replace_bytes,
    replace_text,
    write_json,
)
from essay_writer.workspace.paths import (
    SCHEME_NAMES,
    essay_dir,
    module_code,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.state import load_state, update_state

_SCHEME_NAMES = SCHEME_NAMES
_SCHEME_HEAD = re.compile(r"(?im)^#{0,3}\s*(mark scheme|marking guidelines?|rubric)\s*:?\s*(.*)$")
_WEIGHTS_HEAD = re.compile(r"(?im)^#{0,3}\s*(section\s+weights?)\s*:?\s*(.*)$")
_REPORT_MOD = (
    r"(?:(?:individual[ \t]+)?(?:academic|research|technical|business|analytical|"
    r"critical|consultancy|consulting|policy|management|project|diagnostic|"
    r"advisory|scientific|formal|written|case[ \t]+study)|individual)"
)
_ESSAY_MOD = (
    r"(?:(?:individual[ \t]+)?(?:academic|critical|extended|analytical|"
    r"argumentative|discursive|persuasive|research|reflective|formal|written)|individual)"
)
_REPORT_KIND = rf"(?:{_REPORT_MOD}[ \t]+)?report"
_ESSAY_KIND = rf"(?:{_ESSAY_MOD}[ \t]+)?essay"
_DIARY_KIND = (
    r"(?:individual[ \t]+)?(?:reflective[ \t]+(?:diary|journal)|learning[ \t]+(?:diary|journal))"
)
_FORMAT_KIND = rf"({_DIARY_KIND}|{_REPORT_KIND}|{_ESSAY_KIND})"
_FORMAT_LINE = re.compile(
    rf"(?im)^[ \t]*format[ \t]*:[ \t]*(?:an?[ \t]+)?(?:\d[\d,]*[- ]words?[ \t]+)?(?P<kind>{_FORMAT_KIND})\b[^\n]*"
)
_GENRE_FORMAT_LINE = re.compile(
    rf"(?im)^[ \t]*genre[ \t]*:[ \t]*(?:an?[ \t]+)?(?:\d[\d,]*[- ]words?[ \t]+)?(?P<kind>{_FORMAT_KIND})\b[^\n]*"
)
# Same question, whichever field the brief uses. Question wins over Title.
_QUESTION_FIELDS = (
    re.compile(r"(?im)^[ \t]*assignment\s+question[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*essay\s+question[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*report\s+question[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*question[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*assessment\s+task[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*assignment\s+task[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*task\s+description[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*task[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*prompt[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*assignment\s+ask[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*ask[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*essay\s+title[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*assessment\s+title[ \t]*:[ \t]*(.+)$"),
    re.compile(r"(?im)^[ \t]*title[ \t]*:[ \t]*(.+)$"),
)
_QUESTION_LABELS = (
    "assignment question",
    "essay question",
    "report question",
    "question",
    "assessment task",
    "assignment task",
    "task description",
    "task",
    "prompt",
    "assignment ask",
    "ask",
    "essay title",
    "assessment title",
    "title",
)
_TITLE_QUESTION_LABELS = frozenset({"essay title", "assessment title", "title"})
_FIELD_LINE = re.compile(r"(?i)^[A-Za-z][A-Za-z ]{0,40}:\s*\S")
_STOP = COMMON_STOPWORDS | frozenset(
    {
        "into",
        "your",
        "have",
        "been",
        "will",
        "when",
        "what",
        "which",
        "where",
        "should",
        "include",
        "about",
        "only",
        "than",
        "then",
        "them",
        "they",
        "also",
        "such",
        "each",
        "over",
        "under",
        "after",
        "before",
    }
)
BAND_RANGE = re.compile(r"(\d{1,3})\s*%?\s*[-–]\s*(\d{1,3})\s*%?")
_NUMERIC_BAND = re.compile(
    r"(?<!\d)(?P<label>\d{1,3}\s*%?\s*\+|\d{1,3}\s*%?\s*[-–]\s*\d{1,3}\s*%?)(?!\d)"
)
_NOTCHED_BAND = re.compile(r"(?i)\b(?P<label>(?:upper|middle|lower)\s++(?P<score>100|[1-9]?\d))\b")
_TABLE_UK_BAND = re.compile(
    r"(?i)(?:\||(?<![ \t])(?:[ \t]*+\t| {2,}+))[ \t]*+"
    r"(?P<label>first\s++class|first|1st|2:1|2:2|3rd|pass|fail)\b(?![ \t]*+,[ \t]*+[a-z])"
)
_BAND_LINE = re.compile(
    r"(?im)^(?:"
    r"(?P<label>high distinction|distinction|excellent|outstanding|"
    r"first class|merit|credit)\b"
    r"|(?P<prose_band>first|pass|fail)\b(?=[ \t]*+$|[ \t]*+[:|(–—\-/]| {2,}|\t|[ \t]++\d)"
    r")[^\n]{0,80}"
)
BAND_RANK = {
    "high distinction": 100,
    "outstanding": 95,
    "excellent": 90,
    "distinction": 85,
    "first class": 84,
    "first": 80,
    "merit": 70,
    "credit": 65,
    "pass": 50,
    "fail": 0,
}

# Spoken gap lines. The same sentences reach the chat from every seat, so they
# live here as the one definition. Nothing is written back to the brief.
FORMAT_UNREAD = "Format: I could not read a format from this brief."
QUESTION_UNREAD = "Question: I could not read the assignment question from this brief."
FORMAT_NAMED_ONE = "Format: the brief does not name one."
QUESTION_NAMED_ONE = "Question: the brief does not name one."
PERCENTAGE_WEIGHTS = "The brief lists percentage weights, not grade bands."
NO_MARK_SCHEME = "No mark scheme is on this module."

# A format word a reader can see in prose, and a task verb that sets the job.
_FORMAT_WORD = re.compile(r"(?i)\b(?:report|essay|reflective\s+diary|diary|reflection)\b")
_TASK_VERB = re.compile(
    r"(?i)\b(?:evaluate|analyse|analyze|assess|discuss|compare|contrast|"
    r"criticise|criticize|define|describe|explain|justify|outline|review|"
    r"summarise|summarize)\b"
)
# An obvious format cue. A label still wins; these fill only an empty field.
# A kind counts only as the assignment type, so a topic that happens to be an
# annual report, or a type the brief tells the student not to write, is not it.
_ASSIGNMENT_TYPE = re.compile(
    rf"(?i)(?:"
    rf"\b(?:assessment|assignment)(?:[ \t]+(?:type|format))?"
    rf"(?:\s*:\s*|[ \t]*\t[ \t]*| {{2,}})(?:an?[ \t]+)?(?:\d[\d,]*[- ]word[ \t]+)?{_FORMAT_KIND}\b"
    rf"|"
    rf"\bthis\s+(?:assignment|assessment|task)\s+is\s+an?\s+(?:\d[\d,]*[- ]word[ \t]+)?{_FORMAT_KIND}\b"
    rf"|"
    rf"\b(?:write|produce|submit)\s+an?\s+(?:\d[\d,]*[- ]word[ \t]+)?{_FORMAT_KIND}\b"
    rf")"
)
_EITHER_OR = re.compile(rf"(?i)\b{_FORMAT_KIND}[ \t]+or[ \t]+(?:an?[ \t]+)?{_FORMAT_KIND}\b")
# A heading line that opens with the type is the type, as in "Individual report,
# 2,000 words, due 12 December 2026." A mention later in a sentence is not.
_LINE_START_TYPE = re.compile(
    rf"(?im)^[ \t]*(?:[-*•][ \t]*)?("
    rf"individual[ \t]+report|{_DIARY_KIND}"
    rf"|{_REPORT_MOD}[ \t]+report(?=[ \t]*(?:$|[.,:(–—-]))"
    rf"|{_ESSAY_MOD}[ \t]+essay(?=[ \t]*(?:$|[.,:(–—-]))"
    rf")\b"
)
_NEGATION = re.compile(r"(?i)\b(?:not|never|no|cannot|can['’]t|don['’]t|doesn['’]t|won['’]t)\b")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_TASK_OPEN = re.compile(
    r"(?i)^(?:(?:critically|briefly|thoroughly|carefully|systematically)\s+)?"
    r"(?:evaluate|analyse|analyze|assess|discuss|examine|compare|contrast|"
    r"explore|criticise|criticize|define|describe|explain|justify|outline|review|"
    r"summarise|summarize)\b"
)
_CUE_SKIP_HEAD = re.compile(
    r"(?i)^(?:#{1,6}\s++)?"
    r"(?:(?:assessment|module|submission|coursework|student|general)\s++)?"
    r"(?:faqs?|frequently\s++asked\s++questions?|common\s++questions?|"
    r"marking\s++criteria(?:\s*+/\s*+feedback\s++form)?|"
    r"assessment\s++criteria|grading\s++criteria|grade\s++descriptors|"
    r"marking\s++table|feedback\s++form|marking\s++rubric)\s*+(?::\s*+)?$"
)
_FAQ_QUESTION = re.compile(
    r"(?i)^(?:"
    r"what\s++(?:happens\s++)?if\s++(?:i|my|we)\b"
    r"|(?:how|where|when|who|can|may|do|does|will|should)\s++"
    r"(?:do\s++|should\s++|can\s++|must\s++|will\s++)?(?:i|we|students?)\s++"
    r"(?:submit|upload|hand\s++in|request|apply|contact|email|check|access|find|"
    r"format|reference|cite|use\s++turnitin|get\s++(?:feedback|an?\s++extension))\b"
    r"|(?:what|how|when|where|who|can|do|does|is|are|will|should)\b[^?]{0,160}\b"
    r"(?:turnitin|moodle|blackboard|canvas|mitigating\s++circumstances|"
    r"extenuating\s++circumstances|late\s++submission|late\s++penalty|"
    r"word\s++(?:count|limit)|submission\s++(?:date|deadline|portal|link)|"
    r"anonymous\s++marking|re-?sit|reassessment|more\s++than\s++one\s++piece\s++of\s++assessment|"
    r"my\s++(?:module|grade|marks?|feedback|extension|assessment|submission)|"
    r"academic\s++misconduct|plagiarism)\b"
    r")"
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
_IGNORED_REF_SECTION_HEADING = re.compile(
    r"(?i)^[ \t]*(?:#{1,6}[ \t]++|[-*+•][ \t]++)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.)]?[ \t]++)?"
    r"(?:references|reference\s++list|list\s++of\s++references|bibliography|works\s++cited|"
    r"(?:recommended|further|essential|core|suggested|indicative|key|additional)\s++readings?|"
    r"reading\s++list)(?:\*\*|__)?[ \t]*+:?[ \t]*+$"
)
_RESUME_BRIEF_SECTION_HEADING = re.compile(
    r"(?i)^[ \t]*(?:"
    r"#{1,6}[ \t]++\S"
    r"|\*\*[A-Z][^*\n]{1,80}\*\*[ \t]*+:?[ \t]*+$"
    r"|__[A-Z][^_\n]{1,80}__[ \t]*+:?[ \t]*+$"
    r"|(?:\d+(?:\.\d+)*[.)][ \t]++)?(?:marking\s++(?:criteria|rubric|scheme|guide)|"
    r"assessment\s++(?:criteria|brief|task|details?|requirements?)|"
    r"referencing(?:\s++(?:style|requirements?|guidelines?|guide))?|"
    r"submission(?:\s++(?:details?|requirements?|guidelines?))?|"
    r"word\s++(?:count|limit)|grading\s++(?:criteria|rubric)|rubric|appendix|"
    r"general\s++instructions?|formatting(?:\s++requirements?)?)[ \t]*+:?[ \t]*+$"
    r")"
)
_HARVARD_NON_REF = re.compile(
    r"(?i)\bharvard\s++(?:business|law|medical|kennedy|divinity|graduate|college|"
    r"university(?:\s++press)?|press|case\s++stud(?:y|ies))\b"
)
_HARVARD_PHRASE = re.compile(
    r"(?i)\b(?:"
    r"(?P<explicit_ctr>"
    r"(?:plymouth\s++)?cite\s++them\s++right(?:[\s-]++harvard\b|\s*+\(\s*+harvard\s*+\)|\b)"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+cite\s++them\s++right(?:\s*+,\s*+uk)?\s*+\)"
    r"|harvard[\s-]++cite\s++them\s++right\b"
    r"|(?:ctr|uk|british)[\s-]++harvard\b"
    r"|harvard[\s-]++(?:ctr|uk)\b"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+(?:ctr|uk)\s*+\)"
    r")"
    r"|(?P<explicit_au>"
    r"(?:australian|au|agps|unsw|uts)[\s-]++harvard\b"
    r"|harvard(?:\s++(?:referencing|style|system))?\s*+\(\s*+(?:australian(?:\s*+/\s*+unsw)?|au|agps|unsw)\s*+\)"
    r"|harvard[\s-]++(?:australian|agps|unsw)\b"
    r"|agps[\s-]++(?:6th(?:\s++ed(?:ition)?\b\.?)?|style\s++manual\b)"
    r"|australian\s++government\s++style\s++manual\b"
    r")"
    r"|(?P<bare>harvard\b)"
    r")"
)
_AU_UNI_NAME_CUE = re.compile(
    r"(?i)\b(?:"
    r"university\s++of\s++new\s++south\s++wales"
    r"|unsw(?:\s++sydney)?"
    r"|university\s++of\s++sydney"
    r"|university\s++of\s++queensland"
    r"|rmit\s++university"
    r"|swinburne\s++university(?:\s++of\s++technology)?"
    r"|university\s++of\s++south\s++australia"
    r"|university\s++of\s++adelaide"
    r"|university\s++of\s++western\s++australia"
    r"|flinders\s++university"
    r"|monash\s++university"
    r"|australian\s++national\s++university"
    r")\b(?!\s++(?:press|publishing|epress|books)\b)"
)
_AU_EDU_DOMAIN_CUE = re.compile(r"(?i)(?<![a-z0-9.-])(?:[a-z0-9-]++\.){1,16}edu\.au\b")
_EXCLUDED_AU_EDU_DOMAINS = (
    "deakin.edu.au",
    "unimelb.edu.au",
    "melbourne.edu.au",
    "curtin.edu.au",
    "uts.edu.au",
)
_UK_HK_DOMAIN_CUE = re.compile(r"(?i)(?<![a-z0-9.-])(?:[a-z0-9-]++\.){1,16}(?:ac\.uk|edu\.hk)\b")
_UK_HK_UNI_CUE = re.compile(
    r"(?i)\b(?:"
    r"hku|cuhk|hkust|polyu|cityu|hkbu|eduhk"
    r"|university\s++of\s++hong\s++kong"
    r"|chinese\s++university\s++of\s++hong\s++kong"
    r"|hong\s++kong\s++university\s++of\s++science\s++and\s++technology"
    r"|hong\s++kong\s++polytechnic\s++university"
    r"|city\s++university\s++of\s++hong\s++kong"
    r"|hong\s++kong\s++baptist\s++university"
    r"|lingnan\s++university"
    r"|ucl|lse|kcl|soas"
    r"|imperial\s++college(?:\s++london)?"
    r"|king['’]s\s++college\s++london"
    r"|london\s++school\s++of\s++economics"
    r"|university\s++college\s++london"
    r"|university\s++of\s++(?:manchester|oxford|cambridge|edinburgh|bristol|warwick|"
    r"birmingham|leeds|sheffield|nottingham|liverpool|glasgow|southampton|exeter|"
    r"york|durham|bath|leicester|sussex|surrey|reading|plymouth|cardiff|st\s++andrews|"
    r"aberdeen|strathclyde|east\s++anglia|kent|essex|lancaster|loughborough)"
    r"|(?:manchester|oxford|cambridge|edinburgh|bristol|warwick|birmingham|leeds|"
    r"sheffield|nottingham|liverpool|glasgow|cardiff|plymouth|newcastle|durham|bath|"
    r"exeter|york|coventry|kingston|middlesex|westminster|greenwich|salford|"
    r"de\s++montfort|bournemouth|portsmouth|swansea|ulster)\s++university"
    r"|university\s++of\s++the\s++west\s++of\s++england"
    r"|open\s++university"
    r")\b(?!\s++(?:press|publishing|books)\b)"
)
_PROSE_TOPIC_GUARD = re.compile(
    r"(?i)(?:^[ \t]*(?:question|prompt|topic|case\s++study|scenario|background|task)\s*+:|"
    r"\b(?:published\s++by|study\s++at|studies\s++at|"
    r"research(?:ers)?\s++(?:at|by|from|conducted\s++at)|conducted\s++at|case\s++study|"
    r"critically\s++(?:evaluate|analys(?:e|es|ed|ing)|analyz(?:e|es|ed|ing)|examine|assess|discuss|review)|"
    r"evaluate\s++research|examined|investigated|found\s++that|reported\s++by|according\s++to|"
    r"compare|discuss|analys(?:e|es|ed|ing)|analyz(?:e|es|ed|ing)|evaluate|examine|explain|"
    r"describe|explore|investigate|assess|outline|using\s++data\s++from|data\s++from|"
    r"in\s++your\s++(?:answer|essay|report|response|discussion|analysis)|"
    r"to\s++answer\s++the\s++question|role\s++of)\b)"
)
_AU_REF_RUBRIC_CONTEXT = re.compile(
    r"(?i)\b(?:referenc(?:e|es|ing)|cit(?:e|ed|ing|ation|ations)|bibliograph(?:y|ies)|"
    r"harvard|rubric|marking\s++(?:criteria|guide|rubric|scheme)|style\s++guide|"
    r"library(?:\s++guide)?|libguides?)\b"
)
_INSTITUTION_META_LABEL = re.compile(
    r"(?i)^[ \t]*(?:institution|university|faculty|school|department|college|"
    r"course|unit|module|subject|campus|programme|program|guide|library|website|url)\s*+:"
)
_COVER_HEADER_CUE = re.compile(
    r"(?i)\b(?:faculty|school\s++of|(?:business|law|medical|graduate)\s++school|"
    r"department\s++of|cricos(?:\s++provider)?|assessment\s++(?:brief|rubric|criteria|task)|"
    r"assignment\s++brief|module\s++brief|course\s++(?:guide|assessment|outline|brief)|"
    r"unit\s++(?:guide|outline)|subject\s++(?:guide|outline)|marking\s++criteria|handbook|syllabus)\b"
)
_REF_LINE_LABEL = re.compile(
    r"(?i)^\s*(?:referencing|reference|citation|citations|bibliography|style\s+guide)"
    r"(?:\s+(?:style|system|format|guide))?\s*:"
)
_REF_CONTEXT_CUE = re.compile(
    r"(?i)\b(?:referenc(?:e|es|ing)|cit(?:e|ed|ing|ation|ations)|bibliograph(?:y|ies)|"
    r"in-text|reference\s+list|style\s+guide|footnotes?)\b"
)
_STYLE_NEGATION = re.compile(
    r"(?i)\b(?:not|no|avoid|do\s+not\s+use|don['’]t\s+use|never\s+use|rather\s+than|instead\s+of)\s+(?:the\s+)?$"
)
_STYLE_TRAILING_NEGATION = re.compile(
    r"(?i)(?:\s*+\([^()\n]{1,40}\))?"
    r"(?:\s++(?:[1-9]|1\d)(?:st|nd|rd|th)(?:\s++ed(?:ition)?\.?)?)?"
    r"(?:\s++(?:referencing|style|system|format|citations?)){0,2}"
    r"\s++(?:(?:is|are)\s++(?:not|never)|(?:must|should)\s++not\s++be)\s++"
    r"(?:accepted|acceptable|allowed|permitted|used|required)\b"
)
_STYLE_PREFIX_WINDOW = 96
_APA_EDITION_NUM_RE = re.compile(r"(?i)^apa\s*(\d+)(?:st|nd|rd|th)?$")
_UNAMBIGUOUS_STYLE = re.compile(
    r"(?i)\b(?:"
    r"(?P<apa_ed>APA\s*(?:(?:[1-9]|1\d)(?:st|nd|rd|th)?)(?:\s*ed(?:ition)?\.?)?)"
    r"|(?P<mla_ed>MLA\s*(?:[7-9](?:th)?)(?:\s*ed(?:ition)?\.?)?)"
    r"|(?P<oscola>(?:OSCOLA|MHRA|Turabian)(?:\s*\d+(?:st|nd|rd|th)(?:\s*ed(?:ition)?\.?)?)?)"
    r"|(?P<named>APA|Chicago|MLA|IEEE|Vancouver|OSCOLA|MHRA|Turabian|AMA|Bluebook|ACS|ASA|CSE|AGLC\d*|RSC|NLM)"
    r"(?:\s+\d+(?:st|nd|rd|th)(?:\s*ed(?:ition)?\.?)?)?(?:\s+|-)"
    r"(?:footnote\s+style|endnote\s+style|numeric(?:al)?\s+(?:style|system)|"
    r"referencing(?:\s+(?:style|guidelines?))?|references?|citations?(?:\s+style)?|"
    r"author-date|notes\s+and\s+bibliography)"
    r")\b"
)
_CONTEXT_STYLE = re.compile(
    r"(?i)\b(?P<style>APA(?:\s*(?:[1-9]|1\d)(?:st|nd|rd|th)?)?|Chicago|MLA(?:\s*[7-9](?:th)?)?|IEEE(?!\s*\d{3,4}\b)|"
    r"Vancouver|OSCOLA(?:\s*\d+(?:st|nd|rd|th))?|MHRA(?:\s*\d+(?:st|nd|rd|th))?|"
    r"Turabian(?:\s*\d+(?:st|nd|rd|th))?|AMA|Bluebook|ACS|ASA|CSE|AGLC\d*|RSC|NLM)\b"
)
_CITY_STYLE_VERB = re.compile(
    r"(?i)\b(?:use|using|follow(?:ing)?|adopt(?:ing)?|per|"
    r"(?:referenc(?:e|ed|es|ing)|cit(?:e|ed|ing|ations?)|bibliograph(?:y|ies)|"
    r"format(?:ted|ting)?|styled?|written)\s+(?:in|with))\s+(?:the\s+)?$"
)
_CITY_STYLES = frozenset({"chicago", "vancouver"})
_CONTEXT_VERB_STYLES = _CITY_STYLES | frozenset(
    {"mla", "ama", "acs", "asa", "cse", "aglc", "rsc", "nlm"}
)
_CANONICAL_STYLE = {
    "apa": "APA",
    "chicago": "Chicago",
    "mla": "MLA",
    "ieee": "IEEE",
    "vancouver": "Vancouver",
    "oscola": "OSCOLA",
    "mhra": "MHRA",
    "turabian": "Turabian",
    "ama": "AMA",
    "bluebook": "Bluebook",
    "acs": "ACS",
    "asa": "ASA",
    "cse": "CSE",
    "aglc": "AGLC",
    "rsc": "RSC",
    "nlm": "NLM",
}
# A plain weight row, a column header such as "Section Weight", and a pipe row
# open a weights block. A labelled field or ordinary prose does not, whatever
# percentage it carries, so `Word count: ... 10%` is not read as a weight.
_PLAIN_WEIGHT_ROW = re.compile(
    r"^\s*(?:[-*•]\s*|\d{1,2}[.)]\s*)?[A-Za-z][A-Za-z &/'().,\-]{0,63}"
    r"\s*(?:—|–|-|:)?\s*\d{1,3}\s*%\s*[.]?\s*$"
)
_WEIGHT_HEADER_WORDS = frozenset(
    {
        "section",
        "sections",
        "part",
        "parts",
        "criterion",
        "criteria",
        "component",
        "components",
        "item",
        "items",
        "area",
        "areas",
        "weight",
        "weights",
        "weighting",
        "weightings",
        "mark",
        "marks",
        "percentage",
        "score",
        "%",
    }
)
# A prose sentence that starts with one of these is not a weight row.
_PROSE_OPENERS = frozenset(
    {
        "this",
        "these",
        "the",
        "a",
        "an",
        "there",
        "it",
        "you",
        "your",
        "students",
        "we",
        "each",
        "all",
        "some",
        "for",
        "in",
        "on",
        "at",
        "to",
        "and",
        "or",
        "if",
        "when",
        "where",
        "which",
        "that",
        "as",
        "by",
        "with",
    }
)


_WEIGHT_LABEL_WORDS = frozenset(
    {
        "section",
        "sections",
        "part",
        "parts",
        "criterion",
        "criteria",
        "component",
        "components",
        "item",
        "items",
        "area",
        "areas",
        "assessment",
        "task",
        "element",
        "elements",
        "topic",
        "topics",
    }
)
_WEIGHT_VALUE_WORDS = frozenset(
    {
        "weight",
        "weights",
        "weighting",
        "weightings",
        "mark",
        "marks",
        "percentage",
        "percentages",
        "score",
        "%",
    }
)
_WEIGHT_BAND_WORDS = frozenset(
    {
        "1st",
        "first",
        "2:1",
        "2:2",
        "3rd",
        "distinction",
        "merit",
        "credit",
        "pass",
        "fail",
    }
)
_TOTAL_LABEL = re.compile(r"(?i)^(?:total|overall)(?:\s+(?:weight|weighting|marks?|score|%))?$")
_CELL_PERCENT = re.compile(r"^\(?\s*(\d{1,3})\s*%\s*\)?$")
_TABULAR_SPLIT = re.compile(r"\t| {2,}")


def _split_tabular_cells(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped:
        return []
    if "|" in stripped:
        return [cell.strip() for cell in stripped.strip("|").split("|") if cell.strip()]
    return [cell.strip() for cell in _TABULAR_SPLIT.split(stripped) if cell.strip()]


def _is_weight_table_header(line: str) -> bool:
    """True when a row is a multi-column header naming criteria/sections and weights."""
    if not line or PERCENT_RE.search(line) or BAND_RANGE.search(line):
        return False
    cells = _split_tabular_cells(line)
    if not 2 <= len(cells) <= 6:
        return False
    if any(len(re.findall(r"[A-Za-z0-9%]+", cell)) > 6 for cell in cells):
        return False
    first_words = re.findall(r"[A-Za-z]+", cells[0])
    if not first_words or first_words[0].casefold() in _PROSE_OPENERS:
        return False
    if not any(word.casefold() in _WEIGHT_LABEL_WORDS for word in first_words):
        return False
    for cell in cells:
        for token in re.findall(r"[A-Za-z0-9:]+", cell):
            if token.casefold() in _WEIGHT_BAND_WORDS:
                return False
    rest_tokens = [
        token.casefold() for cell in cells[1:] for token in re.findall(r"[A-Za-z%]+", cell)
    ]
    return any(token in _WEIGHT_VALUE_WORDS for token in rest_tokens)


def _tabular_weight_row(line: str) -> tuple[str, int, bool] | None:
    """Parse one row of a standalone weight table as (label, percentage, is_total)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or BAND_RANGE.search(stripped):
        return None
    if not stripped.startswith("|") and _FIELD_LINE.match(stripped):
        return None
    cells = _split_tabular_cells(stripped)
    if len(cells) >= 2:
        if all(set(cell) <= set("-: ") for cell in cells):
            return None
        label = cells[0]
        if not re.search(r"[A-Za-z]", label) or len(re.findall(r"[A-Za-z]+", label)) > 16:
            return None
        pcts: list[int] = []
        for cell in cells[1:]:
            match = _CELL_PERCENT.fullmatch(cell)
            if match:
                pcts.append(int(match.group(1)))
        if not pcts:
            tail = re.match(r"^(.*?)\s+(\d{1,3})\s*%$", label)
            if tail and re.search(r"[A-Za-z]", tail.group(1)):
                label = tail.group(1).strip()
                pcts = [int(tail.group(2))]
        if len(pcts) != 1 or not (0 < pcts[0] <= 100):
            return None
        return label, pcts[0], bool(_TOTAL_LABEL.fullmatch(label.strip()))
    words = re.findall(r"[A-Za-z]+", stripped)
    if len(words) > 8 or (words and words[0].casefold() in _PROSE_OPENERS):
        return None
    if _PLAIN_WEIGHT_ROW.match(stripped):
        pcts = [int(value) for value in PERCENT_RE.findall(stripped)]
        if len(pcts) == 1 and 0 < pcts[0] <= 100:
            label = PERCENT_RE.sub("", stripped).strip(" -–—:.")
            return label, pcts[0], bool(_TOTAL_LABEL.fullmatch(label))
    return None


def _tabular_weights_block(brief: str) -> str:
    """Standalone tabular weight block without a Section weights heading, summing to 100%."""
    if not brief:
        return ""
    lines = brief.splitlines()
    index = 0
    while index < len(lines):
        if not _is_weight_table_header(lines[index]):
            index += 1
            continue
        taken: list[str] = [lines[index].strip()]
        weights: list[int] = []
        saw_blank = False
        pending = ""
        pos = index + 1
        while pos < len(lines):
            stripped = lines[pos].strip()
            if not stripped:
                if pending:
                    break
                if weights:
                    saw_blank = True
                pos += 1
                continue
            if stripped.startswith("#") or (
                not stripped.startswith("|") and _FIELD_LINE.match(stripped)
            ):
                break
            if _is_weight_table_header(stripped):
                break
            cells = _split_tabular_cells(stripped)
            if cells and all(set(cell) <= set("-: ") for cell in cells):
                pos += 1
                continue
            row = _tabular_weight_row(stripped)
            if row is not None:
                _label, pct, is_total = row
                if is_total:
                    pos += 1
                    break
                weights.append(pct)
                taken.append(f"{pending} {stripped}".strip() if pending else stripped)
                pending = ""
                saw_blank = False
                pos += 1
                continue
            if PERCENT_RE.search(stripped) or BAND_RANGE.search(stripped) or saw_blank or pending:
                break
            if len(re.findall(r"[A-Za-z]+", stripped)) > 12:
                break
            pending = stripped
            pos += 1
        if len(weights) >= 2 and sum(weights) == 100:
            return "\n".join(taken).strip()
        index = max(index + 1, pos)
    return ""


def _opens_weights(first: str) -> bool:
    """True when this first line looks like a weights table or a weight row.

    A pipe row, a plain ``Drivers 20%`` row, and a column header are accepted.
    Anything else, a labelled field or prose, ends a weights block with nothing
    captured, so a percentage in ``Word count:`` is not read as a weight.
    """
    if first.lstrip().startswith("|") or _is_weight_table_header(first):
        return True
    words = re.findall(r"[A-Za-z]+", first)
    if len(words) > 8 or (words and words[0].casefold() in _PROSE_OPENERS):
        return False
    if _PLAIN_WEIGHT_ROW.match(first):
        return True
    tokens = re.findall(r"[A-Za-z%]+", first)
    return bool(tokens) and all(token.casefold() in _WEIGHT_HEADER_WORDS for token in tokens)


_LABELLED_FIELD = re.compile(
    r"(?i)^\s*(?:genre|format|assignment\s+question|essay\s+question|report\s+question|"
    r"question|assessment\s+task|assignment\s+task|task\s+description|task|prompt|"
    r"assignment\s+ask|ask|essay\s+title|assessment\s+title|title|assignment\s+title)\s*:"
)


def _prose_text(essay_id: str) -> str:
    """Brief text with the mark scheme block left out. The file is not changed."""
    return _brief_without_scheme(_brief_text(essay_id))


def _prose_signal_text(essay_id: str) -> str:
    """Unlabelled prose only. A labelled field is read by its own reader.

    A Genre, Format, Question, Task, assignment ask, or Title line already
    answers one requirement, so its words do not stand in for prose the
    reader failed to read. Every other line is prose.
    """
    kept: list[str] = []
    for line in unmarked_labels(_prose_text(essay_id)).splitlines():
        if _LABELLED_FIELD.match(line):
            continue
        kept.append(line)
    return "\n".join(kept)


def prose_has_format_signal(essay_id: str) -> bool:
    """True when the unlabelled prose shows a format word, a task verb, or a question mark.

    One test serves both spoken gap lines. A brief that shows any of these is
    not silent on the assignment, so the line says the read failed instead.
    """
    text = _prose_signal_text(essay_id)
    if not text:
        return False
    return bool(_FORMAT_WORD.search(text) or _TASK_VERB.search(text) or "?" in text)


def format_gap_line(essay_id: str, format_value: object) -> str:
    """The spoken format line. A named format speaks for itself.

    An unset format with a visible signal in the prose says the read failed.
    A brief that carries no signal at all keeps the older silent sentence.
    """
    if isinstance(format_value, str) and format_value.strip():
        return f"Format: {format_value.strip()}."
    if prose_has_format_signal(essay_id):
        return FORMAT_UNREAD
    return FORMAT_NAMED_ONE


def question_gap_line(essay_id: str, question: object) -> str:
    """The spoken question line. A stored question is said in the student's words."""
    if isinstance(question, str) and question.strip():
        return f"Question: {question.strip()}"
    if prose_has_format_signal(essay_id):
        return QUESTION_UNREAD
    return QUESTION_NAMED_ONE


def _scheme_percentages(essay_id: str) -> list[int]:
    """Percentages printed on the module's mark scheme, in reading order."""
    return [int(value) for value in PERCENT_RE.findall(_scheme_source(essay_id))]


def _scheme_source(essay_id: str) -> str:
    """Scheme text the spoken line reads: the filed scheme, then the brief.

    A filed scheme is already a mark scheme. A brief may print its weights
    under a mark scheme heading or under `Section weights:`, so both blocks
    are read here. A block of percentages has no named band, which the shared
    scheme reader treats as absent; this reader still sees it, which is how the
    percentage sentence replaces the no-scheme sentence.
    """
    filed = _scheme_file(essay_id)
    if filed:
        return filed
    brief = _brief_text(essay_id)
    return (
        _scheme_block(brief)
        or _weights_block(brief)
        or _tabular_weights_block(_brief_without_scheme(brief))
    )


def _band_search_text(scheme: str) -> str:
    """The scheme with table pipes gone and each line stripped.

    A band name often sits in a table row, where a leading pipe and padding
    would stop a band pattern that starts at the line. Reading the same lines
    with the pipes replaced and the edges trimmed finds that name. Nothing is
    added, reordered, or invented.
    """
    lines = [line.replace("|", " ").strip() for line in scheme.splitlines()]
    return "\n".join(lines)


def percentage_weights_only(essay_id: str) -> bool:
    """True when the scheme lists percentages but names no band and no range.

    A scheme with a named band or a numeric range keeps today's reading, so
    this returns False there. Nothing is invented from the percentages.
    """
    scheme = _scheme_source(essay_id)
    if not scheme.strip():
        return False
    weights = _scheme_percentages(essay_id)
    if not weights:
        return False
    if any(value <= 0 or value > 100 for value in weights):
        return False
    searchable = _band_search_text(scheme)
    return _highest_band(searchable) is None and BAND_RANGE.search(searchable) is None


def _read(path, essay_id: str | None = None) -> str:

    try:
        return read_gathered_text(path, essay_id)
    except (OSError, ValueError):
        return ""


def _brief_text(essay_id: str) -> str:

    return _brief_io.module_brief_text(essay_id).strip()


def _scheme_file(essay_id: str) -> str:
    folder = essay_dir(module_code(essay_id))
    if folder.is_symlink() or not folder.is_dir():
        return ""
    try:
        ws_root = workspace_root().resolve()
        folder_resolved = folder.resolve()
    except OSError:
        return ""
    if not folder_resolved.is_relative_to(ws_root):
        return ""
    chunks: list[str] = []
    for name in _SCHEME_NAMES:
        path = folder / name
        if path.is_symlink():
            continue
        try:
            if not path.resolve().is_relative_to(folder_resolved):
                continue
        except OSError:
            continue
        if path.is_file() and path.stat().st_size > 0:
            text = _read(path, essay_id).strip()
            if text:
                chunks.append(text)
    return "\n".join(chunks).strip()


def _block_after(
    brief: str,
    head: re.Pattern[str],
    *,
    skip_blank: bool = False,
    opens: Callable[[str], bool] | None = None,
) -> str:
    """Lines under one heading, up to a blank line or the next heading.

    The heading pattern names its label in group 1 and any text after the
    label in group 2. An empty heading ends the block at once, so a heading
    with no content is not filled from later prose or from a labelled field.
    With ``skip_blank``, a blank line between the heading and its first
    content line is skipped, so a heading followed by a table is captured.
    With ``opens``, the block's first content line must pass that test, so a
    heading set off from a labelled field or ordinary prose captures nothing.
    Once content has started, a blank line or a new heading ends the block.
    The brief file is only read.
    """
    if not brief:
        return ""
    taken: list[str] = []
    capture = False
    for line in brief.splitlines():
        match = head.match(line.strip())
        if match:
            capture = True
            rest = match.group(2).strip()
            if rest:
                taken.append(rest)
            continue
        if not capture:
            continue
        if not line.strip():
            if taken:
                break
            if skip_blank:
                continue
            break
        if line.startswith("#"):
            break
        if not taken and opens is not None and not opens(line.strip()):
            break
        taken.append(line.strip())
    return "\n".join(taken).strip()


def _opens_scheme(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith(("|", "-", "*", "•")):
        return True
    if (
        BAND_RANGE.search(stripped)
        or _NUMERIC_BAND.search(stripped)
        or _NOTCHED_BAND.search(stripped)
        or _BAND_LINE.match(stripped)
    ):
        return True
    return _opens_weights(stripped)


def _scheme_block(brief: str) -> str:
    """Text under a mark scheme heading in the brief, whether or not it names bands.

    A mark scheme heading with nothing under it captures nothing. Later prose
    or a labelled field is not that block, so it is not read as one.
    """
    return _block_after(brief, _SCHEME_HEAD, skip_blank=True, opens=_opens_scheme)


def _weights_block(brief: str) -> str:
    """Text under a section weights heading in the brief.

    A brief may print its weights under `Section weights:` rather than under a
    mark scheme heading. That block is a percentage list too, so it is read by
    the same tests that read a mark scheme block. A blank line before the table
    is skipped, because a weights heading is often set off from its table.

    The first content line must look like a table or a weight row. A labelled
    field or ordinary prose ends the block with nothing captured, so a
    percentage inside `Word count:` is not read as a weight.
    """
    return _block_after(brief, _WEIGHTS_HEAD, skip_blank=True, opens=_opens_weights)


def _scheme_in_brief(brief: str) -> str:
    captured = _scheme_block(brief)
    if not captured:
        return ""
    if _highest_band(captured) is None and BAND_RANGE.search(captured) is None:
        return ""
    return captured


def _line_is_ambiguous_format(line: str) -> bool:
    """True when a Format/Genre line offers two distinct formats via 'or'."""
    for match in _EITHER_OR.finditer(line):
        if _negated(line, match.start()):
            continue
        kinds = {_kind_name(raw) for raw in match.groups() if raw}
        if len(kinds) > 1:
            return True
    return False


def _read_regular_utf8_nofollow(path: Path) -> str:
    """Read a regular non-symlink UTF-8 file using O_NOFOLLOW; return '' on symlink or error."""
    if path.is_symlink() or path.parent.is_symlink():
        return ""
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return ""
    chunks: list[bytes] = []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return ""
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
    except OSError:
        return ""
    finally:
        os.close(fd)
    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        return ""


def extract_marking_table(essay_id: str) -> str:
    """Copy a brief-only mark table to marking-table.md. Return that copy.

    Refuses symlinks so a symlinked ``marking-table.md`` (or parent folder) is
    never read or overwritten.
    """

    span = marking_table_span(_brief_io.module_brief_text(essay_id))
    if not span:
        return ""
    folder = essay_dir(module_code(essay_id))
    path = folder / "marking-table.md"
    if folder.is_symlink() or path.is_symlink():
        return ""
    refuse_repo_write(path)
    if not path.is_file():
        replace_text(path, span, mkdir=True)
    return _read_regular_utf8_nofollow(path)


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


def _format_of(text: str) -> str | None:
    if not text:
        return None
    plain = unmarked_labels(text)
    genre = genre_from_brief_text(text)
    if genre == "diary":
        return "reflective diary"
    if genre:
        genre_match = _GENRE_FORMAT_LINE.search(plain)
        if genre_match:
            if _line_is_ambiguous_format(genre_match.group(0)):
                return None
            return _kind_name(genre_match.group("kind"))
        return genre
    for match in _FORMAT_LINE.finditer(plain):
        if _line_is_ambiguous_format(match.group(0)):
            continue
        return _kind_name(match.group("kind"))
    return None


def _labelled_choice(scheme_format: str | None, brief_format: str | None) -> str | None:
    """A Format or Genre label. The mark scheme wins when the two labels differ."""
    if scheme_format and brief_format and scheme_format != brief_format:
        return scheme_format
    return scheme_format or brief_format


def labelled_format(essay_id: str) -> str | None:
    """Format named by a Genre or Format label. An obvious cue is not a label.

    The mark scheme's label wins when it differs from the brief's label.
    This returns that label only. It does not read a cue or a stored answer.
    """
    brief = _brief_text(essay_id)
    scheme = mark_scheme_text(essay_id)
    return _labelled_choice(_format_of(scheme), _format_of(_brief_without_scheme(brief)))


def _kind_name(raw: str) -> str:
    name = re.sub(r"\s+", " ", raw).strip().casefold()
    if name.endswith(("diary", "journal")):
        return "reflective diary"
    if name.endswith("report"):
        return "report"
    if name.endswith("essay"):
        return "essay"
    return name


_SENTENCE_SCAN_WINDOW = 500


def _sentence_start(text: str, at: int) -> int:
    """Start of the sentence that contains this position (bounded backward scan)."""
    end = min(at, len(text))
    floor = max(0, end - _SENTENCE_SCAN_WINDOW)
    best = max(
        text.rfind(".", floor, end),
        text.rfind("!", floor, end),
        text.rfind("?", floor, end),
        text.rfind("\n", floor, end),
    )
    return best + 1 if best >= floor else floor


def _negated(text: str, at: int) -> bool:
    """True when a refusal such as "not", "no", "cannot", or "don't" comes first in the sentence."""
    return bool(_NEGATION.search(text[_sentence_start(text, at) : at]))


def _format_cue(text: str) -> str | None:
    """One obvious format, or nothing when two assignment types both match.

    A kind counts where the brief sets the assignment type: an Assessment or
    Assignment line, "this assignment is ...", "write an ...", or a heading
    line that opens with the type. So an annual report a student must write
    about is a topic, not a second format, and a mention later in a sentence
    is not the type either. A type the brief tells the student not to write
    is not that type. Words inside the mark scheme are not this cue. Nothing
    is written back.
    """
    if not text or not text.strip():
        return None
    body = _brief_without_scheme(unmarked_labels(text))
    if not body.strip():
        return None
    kinds: set[str] = set()
    for match in _EITHER_OR.finditer(body):
        if _negated(body, match.start()):
            continue
        for raw in match.groups():
            if raw:
                kinds.add(_kind_name(raw))
    for match in _ASSIGNMENT_TYPE.finditer(body):
        if _negated(body, match.start()):
            continue
        for raw in match.groups():
            if raw:
                kinds.add(_kind_name(raw))
    for match in _LINE_START_TYPE.finditer(body):
        if _negated(body, match.start()):
            continue
        kinds.add(_kind_name(match.group(1)))
    if "reflective diary" in kinds and ("essay" in kinds or "report" in kinds):
        return None
    if len(kinds) == 1:
        return next(iter(kinds))
    return None


def _question_cue(text: str) -> str | None:
    """One task sentence, or one question that ends in a question mark.

    The mark scheme block, unbanded marking-criteria blocks, and FAQ blocks
    are left out, so rubric bullets and administrative FAQs are not read as
    the question. A labelled line is left to the label reader. Nothing is written.
    """
    if not text or not text.strip():
        return None
    body = _brief_without_scheme(unmarked_labels(text))
    skip_mode: str | None = None
    skip_seen_body = False
    for line in body.splitlines():
        raw = line.strip()
        if not raw:
            if skip_mode == "plain" and skip_seen_body:
                skip_mode = None
                skip_seen_body = False
            continue
        if _CUE_SKIP_HEAD.match(raw):
            skip_mode = "md" if raw.startswith("#") else "plain"
            skip_seen_body = False
            continue
        if raw.startswith("#"):
            skip_mode = None
            skip_seen_body = False
        if skip_mode is not None:
            skip_seen_body = True
            continue
        stripped = _BULLET.sub("", raw, count=1).strip()
        if not stripped or _FIELD_LINE.match(stripped) or _LABELLED_FIELD.match(stripped):
            continue
        for sentence in _SENTENCE_BREAK.split(stripped):
            sentence = sentence.strip()
            if not sentence:
                continue
            words = re.findall(r"[A-Za-z0-9']+", sentence)
            if len(words) < 3:
                continue
            if sentence.endswith("?") and _FAQ_QUESTION.search(sentence):
                continue
            if _TASK_OPEN.match(sentence) or sentence.endswith("?"):
                return sentence
    return None


def _brief_without_scheme(brief: str) -> str:
    bounds = marking_table_bounds(brief)
    lines: list[str] = []
    raw_lines = brief.splitlines()
    skip = False
    saw_scheme_body = False
    for index, line in enumerate(raw_lines):
        if bounds is not None and bounds[0] <= index < bounds[1]:
            continue
        if _SCHEME_HEAD.match(line.strip()):
            skip = True
            saw_scheme_body = False
            continue
        if skip:
            if not line.strip():
                if saw_scheme_body:
                    skip = False
                    continue
                next_nonempty = next(
                    (ln.strip() for ln in raw_lines[index + 1 :] if ln.strip()), ""
                )
                if _opens_scheme(next_nonempty):
                    continue
                skip = False
                continue
            saw_scheme_body = True
            continue
        lines.append(line)
    return "\n".join(lines)


_QUESTION_PAIRS = tuple(zip(_QUESTION_LABELS, _QUESTION_FIELDS, strict=True))
_STANDALONE_QUESTION_LABELS = tuple(
    (
        label,
        re.compile(rf"(?i)^#{{0,3}}\s*{re.escape(label).replace(r'\ ', r'\s+')}\s*:?$"),
    )
    for label in _QUESTION_LABELS
)
_TASK_UNORDERED_BULLET = re.compile(r"^\s*[-*•–—▪◦●○]\s+(.*)$")
_TASK_NUMBERED_BULLET = re.compile(r"^\s*(\d{1,2}[.)]\s+.*)$")
_TASK_STOP_HEADING = re.compile(
    r"(?i)^(?:#{1,6}\s+\S|"
    r"(?:marking\s+criteria(?:\s*/\s*feedback\s+form)?|assessment\s+criteria|"
    r"grade\s+descriptors|marking\s+table|feedback\s+form|mark\s+scheme|"
    r"marking\s+guidelines?|rubric|section\s+weights?|"
    r"submission(?:\s+(?:details|guidelines?|instructions|requirements|deadline|date))?|"
    r"learning\s+outcomes?|word\s+count|referencing|guidance|deliverables|"
    r"format|genre|formatting|presentation|assessment\s+type|assignment\s+type|"
    r"module\s+code|module\s+title)\s*:?\s*$|"
    r"(?:word\s+count|assessment\s+type|assignment\s+type|module\s+(?:code|title)|"
    r"submission\s+(?:date|deadline)|due\s+date|weighting)\s*(?:\t| {2,})\S)"
)


def _question_stop_line(line: str, *, mid_wrap: bool) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith("#") or stripped.startswith("|"):
        return True
    if any(pattern.fullmatch(stripped) for _label, pattern in _STANDALONE_QUESTION_LABELS):
        return True
    if _TASK_STOP_HEADING.match(stripped) or _SCHEME_HEAD.match(stripped):
        return True
    if _WEIGHTS_HEAD.match(stripped) or _is_weight_table_header(stripped):
        return True
    if _FIELD_LINE.match(stripped):
        return not (mid_wrap and stripped[0].islower())
    return False


def _parse_task_bullet(line: str) -> str | None:
    unordered = _TASK_UNORDERED_BULLET.match(line)
    if unordered:
        text = unordered.group(1).strip()
        return text or None
    numbered = _TASK_NUMBERED_BULLET.match(line)
    if numbered:
        text = numbered.group(1).strip()
        return text or None
    return None


def _join_task_items(items: list[str]) -> str:
    cleaned = [re.sub(r"\s+", " ", item).strip() for item in items if item and item.strip()]
    if not cleaned:
        return ""
    out = cleaned[0]
    for item in cleaned[1:]:
        sep = " " if out.endswith((".", "!", "?", ":", ";")) else "; "
        out = f"{out}{sep}{item}"
    return out


def _standalone_question_block(lines: list[str], start: int) -> str | None:
    items: list[str] = []
    current: list[str] = []
    in_bullets = False
    saw_blank = False
    for raw in lines[start:]:
        stripped = raw.strip()
        bullet = _parse_task_bullet(raw)
        if bullet is not None:
            if current:
                items.append(" ".join(current))
                current = []
            in_bullets = True
            saw_blank = False
            current.append(bullet)
            continue
        if not stripped:
            if current:
                items.append(" ".join(current))
                current = []
                saw_blank = True
            elif items:
                saw_blank = True
            continue
        if saw_blank:
            if in_bullets or not items or not items[-1].rstrip().endswith(":"):
                break
            if _question_stop_line(raw, mid_wrap=False):
                break
            saw_blank = False
            current.append(stripped)
            continue
        mid_wrap = bool(current) and not current[-1].rstrip().endswith((".", "!", "?", ":", ";"))
        if _question_stop_line(raw, mid_wrap=mid_wrap):
            break
        current.append(stripped)
    if current:
        items.append(" ".join(current))
    joined = _join_task_items(items)
    return joined or None


def _question_of(text: str, *, cues: bool = True) -> str | None:
    """Question from a label, or one obvious cue when the brief left it empty.

    Question, Task, assignment ask, and Title win. A cue is one task sentence
    or one question that ends in a question mark, and it is not taken from a
    mark-scheme bullet. The brief file is not rewritten.
    """
    if not text:
        return None

    labeled = unmarked_labels(text)
    lines = labeled.splitlines()
    for group in (
        tuple(
            pair
            for pair in zip(_QUESTION_PAIRS, _STANDALONE_QUESTION_LABELS, strict=True)
            if pair[0][0] not in _TITLE_QUESTION_LABELS
        ),
        tuple(
            pair
            for pair in zip(_QUESTION_PAIRS, _STANDALONE_QUESTION_LABELS, strict=True)
            if pair[0][0] in _TITLE_QUESTION_LABELS
        ),
    ):
        for (_label, field_pattern), _standalone in group:
            match = field_pattern.search(labeled)
            if match and match.group(1).strip():
                return match.group(1).strip()
        for _field, (_std_label, standalone_pattern) in group:
            for index, line in enumerate(lines):
                if not standalone_pattern.fullmatch(line.strip()):
                    continue
                block = _standalone_question_block(lines, index + 1)
                if block:
                    return block
    if not cues:
        return None
    return _question_cue(text)


def gate_content_words(text: str) -> list[str]:
    """The shared extractor with this gate's vocabulary, in first-seen order.

    Kept as a named binding because independent review imports this helper. The
    implementation is textutil.content_words; this module does not tokenize.
    """
    return content_words(text, stopwords=_STOP, ordered=True)


def numeric_band(label: str) -> tuple[float, str] | None:
    compact = re.sub(r"[\s%]+", "", label)
    plus = re.fullmatch(r"(\d{1,3})\+", compact)
    if plus:
        low = int(plus.group(1))
        if low > 100:
            return None
        return (low + 0.5, compact)
    numbers = re.fullmatch(r"(\d{1,3})[-–](\d{1,3})", compact)
    if numbers is None:
        return None
    left = int(numbers.group(1))
    right = int(numbers.group(2))
    if left > right:
        left, right = right, left
    if right > 100 or right <= left:
        return None
    return (float(right), compact)


def _highest_band(text: str) -> str | None:
    """Top descriptor written on the mark scheme. Nothing is invented."""
    if not text.strip():
        return None
    best_label: str | None = None
    best_score = -1.0
    for match in _BAND_LINE.finditer(text):
        raw_label = match.group("label") or match.group("prose_band") or ""
        label = re.sub(r"\s+", " ", raw_label).strip()
        window = text[match.start() : match.end() + 40]
        numbers = BAND_RANGE.search(window)
        if numbers:
            score = float(max(int(numbers.group(1)), int(numbers.group(2))))
        else:
            score = float(BAND_RANK.get(label.casefold(), -1))
        if score > best_score:
            best_score = score
            best_label = label
    for match in _NUMERIC_BAND.finditer(text):
        parsed = numeric_band(match.group("label"))
        if parsed is None:
            continue
        score, printed = parsed
        if score > best_score:
            best_score = score
            best_label = printed
    for match in _NOTCHED_BAND.finditer(text):
        score = float(int(match.group("score")))
        if score > best_score:
            best_score = score
            best_label = re.sub(r"\s+", " ", match.group("label")).strip()
    if best_label is None:
        uk_ranks = {
            "first class": 84.0,
            "first": 80.0,
            "1st": 80.0,
            "2:1": 65.0,
            "2:2": 55.0,
            "3rd": 45.0,
            "pass": 50.0,
            "fail": 0.0,
        }
        for match in _TABLE_UK_BAND.finditer(text):
            label = re.sub(r"\s+", " ", match.group("label")).strip()
            score = uk_ranks.get(label.casefold(), -1.0)
            if score > best_score:
                best_score = score
                best_label = label
    return best_label


def covers_words(text: str, words: list[str]) -> bool:
    if not words:
        return True
    folded = text.casefold()
    need = 1 if len(words) == 1 else 2
    hits = sum(1 for word in words if word in folded)
    return hits >= need


def mark_scheme_text(essay_id: str) -> str:
    """Mark scheme file, a scheme section, or a table extracted in memory from the brief."""
    filed = _scheme_file(essay_id)
    if filed:
        return filed
    brief = _brief_text(essay_id)
    inline = _scheme_in_brief(brief)
    if inline:
        return inline
    return marking_table_span(brief)


def assignment_requirements(essay_id: str) -> dict[str, Any]:
    """One requirement list from the brief and mark scheme. Product and plan read this."""
    return read_assignment(essay_id)


def study_defaults_allowed(essay_id: str) -> bool:
    """Studied module tables apply in daily use only, not when a brief or scheme is active."""
    return read_assignment(essay_id).get("active") is not True


def assignment_silence_gaps(essay_id: str) -> list[str]:
    """Gap sentences when a brief or scheme is on the module but silent on a requirement."""
    record = read_assignment(essay_id)
    if record.get("active") is not True:
        return []
    gaps: list[str] = []
    if not record.get("format"):
        gaps.append(format_gap_line(essay_id, record.get("format")))
    if not record.get("question"):
        gaps.append(question_gap_line(essay_id, record.get("question")))
    band = record.get("word_band")
    if not (isinstance(band, dict) and band):
        gaps.append("Word band: the brief does not name one.")
    return gaps


_BRIEF_META = "brief-meta.json"
_FORMAT_ANSWERS = {
    "essay": "essay",
    "report": "report",
    "reflective diary": "reflective diary",
}
_NO_BRIEF_REASON = "There is no brief to store an answer beside."
_STORE_REASON = "I could not store that answer beside the brief."


def _brief_digest(text: str) -> str:
    """SHA-256 of the brief text ``read_assignment`` already reads."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _brief_meta_path(essay_id: str):
    return essay_dir(essay_id) / _BRIEF_META


def _no_assignment_document(essay_id: str) -> bool:
    """True when ``read_assignment`` would take the no-document return.

    This does not open ``brief-meta.json``.
    """
    if _brief_text(essay_id):
        return False
    return not bool(_scheme_file(essay_id))


_ALLOWED_FORMAT_RE = re.compile(rf"(?i)^(?:an?\s+)?{_FORMAT_KIND}$")


def _allowed_format(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip().casefold()
    if not cleaned:
        return None
    direct = _FORMAT_ANSWERS.get(cleaned)
    if direct is not None:
        return direct
    if _ALLOWED_FORMAT_RE.fullmatch(cleaned):
        return _kind_name(cleaned)
    return None


def _linked_answer_path(path) -> bool:
    """The side file, or the folder that holds it, is a symlink."""
    return path.is_symlink() or path.parent.is_symlink()


def _regular_file(path) -> bool:
    """A real side file in a real folder. A symlink is not followed."""
    return path.is_file() and not _linked_answer_path(path)


_MAX_BRIEF_META_BYTES = 2 * 1024 * 1024


def _read_brief_meta(essay_id: str) -> dict[str, Any] | None:
    """The side file when it is a readable object. A bad file is ignored.

    The file is not deleted. A symlink is not followed, including a linked
    folder that would hold the file. ``highest_band``,
    ``named_entries``, and ``mark_scheme`` in the file are not read.
    """
    path = _brief_meta_path(essay_id)
    if not _regular_file(path):
        return None
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_BRIEF_META_BYTES:
            return None
        chunks: list[bytes] = []
        total = 0
        limit = _MAX_BRIEF_META_BYTES + 1
        while total < limit:
            chunk = os.read(fd, min(65_536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
        if total > _MAX_BRIEF_META_BYTES:
            return None
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    finally:
        os.close(fd)
    if not isinstance(data, dict):
        return None
    digest = data.get("brief_sha256")
    if not isinstance(digest, str) or not digest.strip():
        return None
    stored_format = data.get("format")
    if "format" in data and stored_format is not None and not isinstance(stored_format, str):
        return None
    if (
        "question" in data
        and data.get("question") is not None
        and not isinstance(data.get("question"), str)
    ):
        return None
    return data


def _accepted_brief_meta(essay_id: str, brief: str) -> dict[str, Any] | None:
    """A side file whose hash matches this brief text. A mismatch is ignored."""
    data = _read_brief_meta(essay_id)
    if data is None:
        return None
    if data.get("brief_sha256") != _brief_digest(brief):
        return None
    return data


def _no_brief_refusal() -> dict[str, Any]:

    return refuse(
        "no-brief",
        _NO_BRIEF_REASON,
        next="Add the assignment brief, then answer the format or the question.",
    )


def _store_refusal() -> dict[str, Any]:

    return refuse(
        "answer",
        _STORE_REASON,
        next="The brief is unchanged. This stage was not saved.",
    )


def _rollback_brief_meta(path, before: bytes | None) -> None:
    """Put the previous side file back. Drop a new file that is not the old bytes."""

    if _linked_answer_path(path):
        return
    try:
        if before is None:
            if path.is_file() or path.is_symlink():
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_bytes(path, before)
    except OSError:
        if _regular_file(path):
            try:
                current = path.read_bytes()
            except OSError:
                current = b""
            if current != before:
                path.unlink(missing_ok=True)
        return


def _publish_brief_meta(path, record: dict[str, Any]) -> None:
    """Write the side file, or leave the previous bytes when the write fails.

    A symlink is refused before any read, so the link's target is not opened.
    A folder that is itself a link is refused the same way.
    """

    if _linked_answer_path(path):
        raise OSError("the answer file is a link")
    before = path.read_bytes() if _regular_file(path) else None
    try:
        write_json(path, record, mkdir=True)
        if not _regular_file(path):
            raise OSError("the answer file was not complete")
        written = path.read_bytes()
        parsed = json.loads(written.decode("utf-8"))
        if not isinstance(parsed, dict) or parsed.get("brief_sha256") != record["brief_sha256"]:
            raise OSError("the answer file was not complete")
        if parsed.get("format") != record.get("format") or parsed.get("question") != record.get(
            "question"
        ):
            raise OSError("the answer file was not complete")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _rollback_brief_meta(path, before)
        raise OSError("the answer file was not complete") from exc


def _field_outcome(sent: str | None, kept: str | None, *, allowed: bool) -> str | None:
    """What this call did to one sent field. ``None`` when the field was not sent."""
    if not isinstance(sent, str):
        return None
    if sent == "":
        return "cleared" if kept is not None else "ignored"
    if allowed:
        return "stored"
    return "ignored"


def store_brief_answer(
    essay_id: str,
    format_answer: str | None,
    question_answer: str | None,
) -> dict[str, Any] | tuple[str | None, str | None]:
    """Write or clear the answer beside the brief. A refusal writes nothing.

    Called only for a draft that sent ``formatAnswer`` or ``questionAnswer``.
    Returns ``(format, question)``. Each side is ``stored`` when an allowed
    value is written, ``cleared`` when an empty string removes a stored field,
    ``ignored`` when that field was sent and nothing changes, or ``None`` when
    the field was not sent. An empty string clears that field. Any other
    format value is ignored. When both fields are empty the side file is
    removed. A symlink is not followed, including a linked folder that would
    hold the file. The brief file is not opened for writing.
    """
    if _linked_answer_path(_brief_meta_path(essay_id)):
        return _store_refusal()
    if _no_assignment_document(essay_id):
        return _no_brief_refusal()
    if question_answer is not None:
        parsed_question = parse_confirmed_question(question_answer, required=False)
        if isinstance(parsed_question, ContractRefusal):
            return {"ok": False, "stored": False, "reason": parsed_question.reason}
    brief = _brief_text(essay_id)
    saved = _accepted_brief_meta(essay_id, brief)
    kept_format = _allowed_format(saved.get("format")) if saved is not None else None
    kept_question = None
    if saved is not None:
        raw_question = saved.get("question")
        if isinstance(raw_question, str) and raw_question.strip():
            kept_question = raw_question.strip()
    format_outcome = _field_outcome(
        format_answer,
        kept_format,
        allowed=_allowed_format(format_answer) is not None,
    )
    question_outcome = _field_outcome(
        question_answer,
        kept_question,
        allowed=isinstance(question_answer, str) and bool(question_answer.strip()),
    )
    if format_outcome == "cleared":
        kept_format = None
    elif format_outcome == "stored" and isinstance(format_answer, str):
        kept_format = _allowed_format(format_answer)
    if question_outcome == "cleared":
        kept_question = None
    elif question_outcome == "stored" and isinstance(question_answer, str):
        kept_question = question_answer.strip()
    path = _brief_meta_path(essay_id)
    if _linked_answer_path(path):
        return _store_refusal()
    outcome = (format_outcome, question_outcome)
    if kept_format is None and kept_question is None:
        if not _regular_file(path):
            return outcome
        before = path.read_bytes()
        try:
            path.unlink()
        except OSError:
            _rollback_brief_meta(path, before)
            return _store_refusal()
        return outcome
    raw_format = saved.get("format") if isinstance(saved, dict) else None
    raw_question = saved.get("question") if isinstance(saved, dict) else None
    acted = format_outcome in {"stored", "cleared"} or question_outcome in {"stored", "cleared"}
    if not acted and raw_format == kept_format and raw_question == kept_question:
        return outcome
    record: dict[str, Any] = {"brief_sha256": _brief_digest(brief)}
    if kept_format is not None:
        record["format"] = kept_format
    if kept_question is not None:
        record["question"] = kept_question
    try:
        _publish_brief_meta(path, record)
    except OSError:
        return _store_refusal()
    if acted:
        return outcome
    return ("cleared", "cleared")


def _ordinal_edition(num_str: str) -> str:
    num = int(num_str)
    if 10 <= (num % 100) <= 20:
        return f"{num}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(num % 10, "th")
    return f"{num}{suffix}"


def _canonical_style_label(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw).strip()
    base = re.split(r"[\s-]+", cleaned, maxsplit=1)[0].casefold()
    base_alpha = re.sub(r"\d+$", "", base)
    canon = _CANONICAL_STYLE.get(base_alpha, cleaned)
    ed = re.search(r"\b((?:[1-9]|1\d)(?:st|nd|rd|th)?)\b", cleaned, re.IGNORECASE)
    if ed and base_alpha in {"apa", "mla", "mhra", "turabian", "oscola"}:
        ed_tok = ed.group(1).lower()
        if ed_tok.isdigit():
            ed_tok = _ordinal_edition(ed_tok)
        return f"{canon} {ed_tok}"
    return canon


def filter_non_reference_brief_lines(text: str) -> list[str]:
    """Strip reference/reading-list sections and individual reference lines before style scan."""
    kept: list[str] = []
    in_ignored_section = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _IGNORED_REF_SECTION_HEADING.match(stripped) is not None:
            in_ignored_section = True
            continue
        if in_ignored_section:
            if (
                _REF_LINE_LABEL.match(stripped) is not None
                or _RESUME_BRIEF_SECTION_HEADING.match(stripped) is not None
            ) and not is_reference_line(stripped):
                in_ignored_section = False
                kept.append(raw_line)
            continue
        if is_reference_line(stripped):
            continue
        kept.append(raw_line)
    return kept


def _has_au_edu_domain(text: str) -> bool:
    if "edu.au" not in text.casefold():
        return False
    for match in _AU_EDU_DOMAIN_CUE.finditer(text):
        host = match.group(0).casefold()
        if not any(host == excl or host.endswith("." + excl) for excl in _EXCLUDED_AU_EDU_DOMAINS):
            return True
    return False


def _has_uk_hk_domain(text: str) -> bool:
    low = text.casefold()
    if "ac.uk" not in low and "edu.hk" not in low:
        return False
    return _UK_HK_DOMAIN_CUE.search(text) is not None


def _sentence_has_au_uni_cue(
    sentence: str,
    *,
    is_ref_label: bool,
    is_inst_meta_label: bool,
    is_cover_header_line: bool,
    has_ref_rubric_ctx: bool = False,
) -> bool:
    has_domain = _has_au_edu_domain(sentence)
    has_name = _AU_UNI_NAME_CUE.search(sentence) is not None
    if not has_domain and not has_name:
        return False
    if is_ref_label or is_inst_meta_label or has_ref_rubric_ctx:
        return True
    return is_cover_header_line


def _sentence_has_uk_hk_uni_cue(
    sentence: str,
    *,
    is_ref_label: bool,
    is_inst_meta_label: bool,
    is_cover_header_line: bool,
    has_ref_rubric_ctx: bool = False,
) -> bool:
    has_domain = _has_uk_hk_domain(sentence)
    has_name = _UK_HK_UNI_CUE.search(sentence) is not None
    if not has_domain and not has_name:
        return False
    if is_ref_label or is_inst_meta_label or has_ref_rubric_ctx:
        return True
    return is_cover_header_line


def detect_referencing_styles(text: str) -> dict[str, Any]:
    """Return structured referencing-style detection for a brief or mark scheme.

    Preserves HBR/school/university, reading-list, unified negation, city-name,
    dual-region UK/HK+AU, and IEEE-standard guards while detecting all three
    supported styles (``harvard_ctr``, ``harvard_au``, and ``apa7``), mixed-style
    choices, APA edition mismatches (e.g. ``APA 6th``), and unsupported styles.
    """
    default_result: dict[str, Any] = {
        "detected_styles": [],
        "supported_styles": [],
        "supported_style_options": [],
        "choice_required": False,
        "unsupported_styles": [],
        "edition_mismatch": None,
        "recommended_style": "harvard_ctr",
        "recommended_display_name": style_display_name("harvard_ctr"),
    }
    if not isinstance(text, str) or not text.strip():
        return default_result

    detected: list[str] = []
    supported: list[str] = []
    unsupported: list[str] = []
    seen_detected: set[str] = set()
    seen_unsupported_bases: set[str] = set()
    edition_mismatch: str | None = None

    def _add_detected(label: str) -> None:
        if label not in seen_detected:
            seen_detected.add(label)
            detected.append(label)

    def _add_supported(style_id: str) -> None:
        if style_id not in supported:
            supported.append(style_id)
        _add_detected(style_id)

    def _record_non_harvard(raw_label: str) -> None:
        nonlocal edition_mismatch
        label = _canonical_style_label(raw_label)
        base = label.split(" ", 1)[0].casefold()
        if base == "apa":
            ed_match = _APA_EDITION_NUM_RE.fullmatch(label)
            if ed_match is not None and ed_match.group(1) != "7":
                if edition_mismatch is None:
                    edition_mismatch = label
                _add_detected(label)
                if "apa7" not in supported:
                    supported.append("apa7")
                return
            _add_supported("apa7")
            return
        if base not in seen_unsupported_bases:
            seen_unsupported_bases.add(base)
            unsupported.append(label)
            _add_detected(label)

    ordered_events: list[tuple[str, str]] = []
    has_explicit_ctr = False
    has_explicit_au = False
    has_bare_harvard = False
    has_au_uni_cue = False
    has_uk_hk_uni_cue = False

    for line_idx, line in enumerate(filter_non_reference_brief_lines(text)):
        stripped_line = line.strip()
        is_ref_label = _REF_LINE_LABEL.match(stripped_line) is not None
        line_has_prose_guard = _PROSE_TOPIC_GUARD.search(stripped_line) is not None
        is_inst_meta_label = (
            not line_has_prose_guard and _INSTITUTION_META_LABEL.match(stripped_line) is not None
        )
        line_words = stripped_line.split()
        is_cover_header_line = (
            not line_has_prose_guard
            and len(stripped_line) <= 95
            and (
                _COVER_HEADER_CUE.search(stripped_line) is not None
                or (
                    line_idx < 10
                    and len(line_words) <= 7
                    and not stripped_line.endswith((".", "?", "!"))
                )
            )
        )
        for sentence in _SENTENCE_BREAK.split(line):
            if not sentence.strip():
                continue
            cleaned_harvard = _HARVARD_NON_REF.sub(" ", sentence)
            has_ref_rubric_ctx = (
                is_ref_label or _AU_REF_RUBRIC_CONTEXT.search(cleaned_harvard) is not None
            )
            if not line_has_prose_guard or has_ref_rubric_ctx:
                if not has_au_uni_cue and _sentence_has_au_uni_cue(
                    sentence,
                    is_ref_label=is_ref_label,
                    is_inst_meta_label=is_inst_meta_label,
                    is_cover_header_line=is_cover_header_line,
                    has_ref_rubric_ctx=has_ref_rubric_ctx,
                ):
                    has_au_uni_cue = True
                if not has_uk_hk_uni_cue and _sentence_has_uk_hk_uni_cue(
                    sentence,
                    is_ref_label=is_ref_label,
                    is_inst_meta_label=is_inst_meta_label,
                    is_cover_header_line=is_cover_header_line,
                    has_ref_rubric_ctx=has_ref_rubric_ctx,
                ):
                    has_uk_hk_uni_cue = True

            events: list[tuple[int, str, str]] = []
            for h_match in _HARVARD_PHRASE.finditer(cleaned_harvard):
                start, end = h_match.start(), h_match.end()
                prefix = cleaned_harvard[max(0, start - _STYLE_PREFIX_WINDOW) : start]
                if _STYLE_NEGATION.search(prefix) or _STYLE_TRAILING_NEGATION.match(
                    cleaned_harvard, end
                ):
                    continue
                if h_match.group("explicit_ctr") is not None:
                    has_explicit_ctr = True
                    events.append((start, "harvard", "explicit_ctr"))
                elif h_match.group("explicit_au") is not None:
                    has_explicit_au = True
                    events.append((start, "harvard", "explicit_au"))
                else:
                    has_bare_harvard = True
                    events.append((start, "harvard", "bare"))

            for match in _UNAMBIGUOUS_STYLE.finditer(sentence):
                start, end = match.start(), match.end()
                prefix = sentence[max(0, start - _STYLE_PREFIX_WINDOW) : start]
                if _STYLE_NEGATION.search(prefix) or _STYLE_TRAILING_NEGATION.match(sentence, end):
                    continue
                raw = (
                    match.group("apa_ed")
                    or match.group("mla_ed")
                    or match.group("oscola")
                    or match.group("named")
                )
                if raw:
                    events.append((start, "other", raw))

            if is_ref_label or _REF_CONTEXT_CUE.search(sentence):
                for match in _CONTEXT_STYLE.finditer(sentence):
                    start, end = match.start(), match.end()
                    prefix = sentence[max(0, start - _STYLE_PREFIX_WINDOW) : start]
                    if _STYLE_NEGATION.search(prefix) or _STYLE_TRAILING_NEGATION.match(
                        sentence, end
                    ):
                        continue
                    style_raw = match.group("style")
                    base = re.sub(r"\d+$", "", style_raw.split(" ", 1)[0].casefold())
                    if base in _CONTEXT_VERB_STYLES:
                        if sentence.startswith(("'s", "’s"), end):
                            continue
                        if not is_ref_label and not _CITY_STYLE_VERB.search(prefix):
                            continue
                    events.append((start, "other", style_raw))

            events.sort(key=lambda item: item[0])
            for _pos, kind, payload in events:
                ordered_events.append((kind, payload))

    if has_explicit_ctr:
        resolved_harvard: str | None = "harvard_ctr"
    elif has_explicit_au:
        resolved_harvard = "harvard_au"
    elif has_bare_harvard:
        resolved_harvard = (
            "harvard_au" if (has_au_uni_cue and not has_uk_hk_uni_cue) else "harvard_ctr"
        )
    else:
        resolved_harvard = None

    for kind, payload in ordered_events:
        if kind == "harvard":
            if resolved_harvard is not None:
                _add_supported(resolved_harvard)
        else:
            _record_non_harvard(payload)

    choice_required = len(supported) >= 2
    recommended = supported[0] if supported else "harvard_ctr"
    return {
        "detected_styles": detected,
        "supported_styles": supported,
        "supported_style_options": [
            {"style_id": sid, "display_name": style_display_name(sid)} for sid in supported
        ],
        "choice_required": choice_required,
        "unsupported_styles": unsupported,
        "edition_mismatch": edition_mismatch,
        "recommended_style": recommended,
        "recommended_display_name": style_display_name(recommended),
    }


def _referencing_style_notice_from_detection(detection: dict[str, Any]) -> str | None:
    edition_mismatch = detection.get("edition_mismatch")
    unsupported = detection.get("unsupported_styles") or []
    supported = detection.get("supported_styles") or []
    harvard_ctr_name = style_display_name("harvard_ctr")
    harvard_au_name = style_display_name("harvard_au")
    apa7_name = style_display_name("apa7")

    if edition_mismatch and not unsupported:
        return (
            f"This brief asks for {edition_mismatch} referencing. "
            f"Essay Writer formats APA references in {apa7_name}; "
            "check whether APA 7th Edition is acceptable for your module."
        )
    if unsupported and not supported:
        styles_label = " / ".join(unsupported)
        return (
            f"This brief asks for {styles_label} referencing. "
            f"Essay Writer formats in-text citations and the reference list in "
            f"{harvard_ctr_name}, {harvard_au_name}, or {apa7_name}; "
            "check whether one of them is acceptable or plan to convert the references after export."
        )
    if edition_mismatch and unsupported:
        styles_label = " / ".join([edition_mismatch, *unsupported])
        return (
            f"This brief asks for {styles_label} referencing. "
            f"Essay Writer formats in-text citations and the reference list in "
            f"{harvard_ctr_name}, {harvard_au_name}, or {apa7_name}; "
            "check whether one of them is acceptable or plan to convert the references after export."
        )
    return None


def _brief_text_in_work_folder(essay_id: str) -> str:
    """Read brief/rubric text files uploaded directly into a vNext essay folder."""
    folder = work_dir(essay_id)
    if folder.is_symlink() or not folder.is_dir():
        return ""
    try:
        ws_root = workspace_root().resolve()
        folder_resolved = folder.resolve()
    except OSError:
        return ""
    if not folder_resolved.is_relative_to(ws_root):
        return ""
    chunks: list[str] = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        if path.is_symlink() or not path.is_file():
            continue
        name_low = path.name.casefold()
        if name_low.startswith(".") or path.suffix.casefold() not in {
            ".md",
            ".txt",
            ".docx",
            ".pdf",
        }:
            continue
        if not any(
            token in name_low for token in ("brief", "rubric", "scheme", "assessment", "assignment")
        ):
            continue
        try:
            if not path.resolve().is_relative_to(folder_resolved):
                continue
        except OSError:
            continue
        text = _read(path, essay_id).strip()
        if text:
            chunks.append(text)
    return "\n".join(chunks)


def detect_brief_referencing_styles(essay_id: str, *, extra_text: str = "") -> dict[str, Any]:
    """Detect referencing styles across all brief and mark-scheme files for ``essay_id``."""
    parts = [
        extra_text.strip(),
        _brief_text_in_work_folder(essay_id),
        _brief_text(essay_id),
        mark_scheme_text(essay_id),
    ]
    combined = "\n".join(part for part in parts if part)
    detection = detect_referencing_styles(combined)
    notice = _referencing_style_notice_from_detection(detection)
    if notice:
        detection["notice"] = notice
    return detection


def referencing_style_notice(text: str) -> str | None:
    """Non-blocking advisory for unsupported referencing styles or APA edition mismatches.

    Returns None when the brief asks for Harvard (Cite Them Right, UK), Harvard
    (Australian / UNSW), or APA 7th Edition (or allows choosing between them), is
    silent on referencing style, or only mentions city or technical terms outside a
    referencing instruction.
    """
    return _referencing_style_notice_from_detection(detect_referencing_styles(text))


def read_assignment(essay_id: str) -> dict[str, Any]:
    """What the documents actually say. Missing documents stay off."""
    brief = _brief_text(essay_id)
    scheme = mark_scheme_text(essay_id)
    has_brief = bool(brief)
    has_scheme = bool(scheme)
    if not has_brief and not has_scheme:
        return {
            "ok": True,
            "active": False,
            "mapped": True,
            "mode": "daily",
            "brief": False,
            "mark_scheme": False,
            "format": None,
            "question": None,
            "highest_band": None,
            "named_entries": [],
            "named_by_brief": False,
            "named_parts_source": None,
            "part_count": None,
            "unnamed_note": None,
            "lock": None,
            "title_page": {
                "fields": [],
                "registration": False,
                "name": "silent",
                "programme": False,
            },
            "page_layout": {},
            "findings_opening": "none",
            "exclude_in_text_citations": None,
            "word_band": {},
        }
    brief_body = _brief_without_scheme(brief)
    scheme_format = _format_of(scheme)
    brief_format = _format_of(brief_body)
    prescribed = _labelled_choice(scheme_format, brief_format)
    if prescribed is None:
        prescribed = _format_cue(brief_body)
    # Labels, scheme lines, and obvious cues win. The side file fills only a
    # field that is still empty, and only when its hash matches this brief.
    saved_answer = _accepted_brief_meta(essay_id, brief) if prescribed is None else None
    if prescribed is None and saved_answer is not None:
        prescribed = _allowed_format(saved_answer.get("format"))

    if (
        brief_format == "reflective diary"
        or scheme_format == "reflective diary"
        or prescribed == "reflective diary"
    ):
        question = (
            contract_question("diary", brief_body)
            or _question_of(brief_body)
            or _question_of(scheme, cues=False)
        )
    else:
        question = _question_of(brief_body) or _question_of(scheme, cues=False)
    if not question:
        if saved_answer is None:
            saved_answer = _accepted_brief_meta(essay_id, brief)
        if saved_answer is not None:
            raw_question = saved_answer.get("question")
            if isinstance(raw_question, str) and raw_question.strip():
                question = raw_question.strip()
    band = _highest_band(scheme) if has_scheme else None
    if has_scheme:
        mode = "both" if has_brief else "mark_scheme"
    else:
        mode = "brief"

    contract = contract_for(
        writing_type_of(prescribed),
        brief_body or brief,
        has_scheme=has_scheme,
        scheme=scheme,
    )
    mapped = contract.get("mapped") is not False
    exclude_cites = citations_excluded_from_text(scheme)
    if exclude_cites is None:
        exclude_cites = citations_excluded_from_text(brief_body or brief)
    scheme_band = word_band_from_brief_text(scheme)
    word_band = dict(scheme_band) if scheme_band else word_band_from_brief_text(brief_body or brief)
    if word_band:
        if isinstance(exclude_cites, bool):
            word_band["exclude_in_text_citations"] = exclude_cites
        else:
            word_band.pop("exclude_in_text_citations", None)
    record: dict[str, Any] = {
        "ok": mapped,
        "active": True,
        "mapped": mapped,
        "mode": mode,
        "brief": has_brief,
        "mark_scheme": has_scheme,
        "format": prescribed,
        "question": question,
        "highest_band": band,
        "named_entries": list(contract.get("named_entries") or []),
        "named_by_brief": contract.get("named_by_brief") is True,
        "named_parts_source": contract.get("named_parts_source"),
        "part_count": contract.get("part_count"),
        "unnamed_note": contract.get("unnamed_note"),
        "lock": contract.get("lock"),
        "title_page": contract.get("title_page"),
        "page_layout": contract.get("page_layout")
        if isinstance(contract.get("page_layout"), dict)
        else {},
        "findings_opening": contract.get("findings_opening"),
        "writing_type": contract.get("writing_type"),
        "exclude_in_text_citations": exclude_cites,
        "word_band": word_band,
    }
    if not mapped:
        record["reason"] = str(contract.get("reason") or "")
    if isinstance(record.get("title_page"), dict):
        finalize_contract_title_page(
            record,
            essay_id=essay_id,
            writing_type=writing_type_of(prescribed),
            brief_body=brief_body,
            brief=brief,
            table_span=marking_table_span(brief) if brief_body else "",
        )
    combined_ref_text = "\n".join(part for part in (brief, scheme) if part)
    style_detection = detect_referencing_styles(combined_ref_text)
    record["referencing_style_detection"] = style_detection
    style_notice = _referencing_style_notice_from_detection(style_detection)
    if style_notice:
        record["referencing_style_notice"] = style_notice
    return record


def question_is_answered(text: str, question: str | None) -> bool:
    """True when the text uses the assignment question's own words."""
    if not question:
        return False
    return covers_words(text or "", content_words(question, stopwords=_STOP, ordered=True))


def ask_content_words(question: str | None) -> list[str]:
    """Words of the assignment ask. Short words and stop words are left out."""
    if not isinstance(question, str) or not question.strip():
        return []
    return content_words(question, stopwords=_STOP, ordered=True)


def ask_word_in_text(text: str, question: str | None) -> bool:
    """True when the opened text uses one word of the assignment ask."""
    words = ask_content_words(question)
    if not words:
        return False
    folded = text.casefold() if isinstance(text, str) else ""
    return any(word in folded for word in words)


def north_star_gate(essay_id: str, text: str) -> dict[str, Any]:
    """Mark scheme, prescribed format, and whether the draft does the assignment.

    Daily use, with no brief and no mark scheme, passes. A miss does not
    invent a scheme, a format, or a question. The same check is assignment_gate.
    """
    record = read_assignment(essay_id)
    report = assignment_gate(essay_id, text, seat="writer")
    missing = [item for item in report.get("missing") or [] if isinstance(item, str)]
    passed = report.get("ok") is True
    active = record.get("active") is True
    return {
        "passed": passed,
        "active": active,
        "mark_scheme": bool(record.get("mark_scheme")),
        "mark_scheme_met": (not record.get("mark_scheme")) or ("highest_band" not in missing),
        "format": record.get("format"),
        "format_met": "format" not in missing and "record" not in missing,
        "question": record.get("question"),
        "does_assignment": "question" not in missing and "record" not in missing,
        "missing": missing,
        "reason": "" if passed else str(report.get("reason") or ""),
    }


_BAND_DASH = re.compile(r"\s*[\u2010\u2011\u2012\u2013\u2014\u2212-]\s*")
_DIARY_REFLECTIVE_SIGNAL = re.compile(
    r"(?:\bI\b|\b(?:[Mm]y|[Mm]yself|[Rr]eflect(?:ed|ing|ion|ive)?)\b)"
)


def _normalize_band_text(value: str) -> str:
    """Fold case and normalize Unicode dashes and surrounding spaces for grade-band matching."""
    return _BAND_DASH.sub("-", value.casefold())


def _format_met(record: dict[str, Any], submitted: str) -> bool:
    """True when submitted text names the brief format or carries every named diary entry reflectively."""
    fmt = record.get("format")
    if not fmt:
        return True
    folded = submitted.casefold()
    if fmt in folded:
        return True
    if fmt == "reflective diary":
        names = [
            name.strip()
            for name in (record.get("named_entries") or [])
            if isinstance(name, str) and name.strip()
        ]
        if (
            names
            and all(name.casefold() in folded for name in names)
            and _DIARY_REFLECTIVE_SIGNAL.search(submitted) is not None
        ):
            return True
    return False


def assignment_gate(essay_id: str, text: str, *, seat: str) -> dict[str, Any]:
    """Whether this save may go ahead. Daily use returns active false."""
    record = read_assignment(essay_id)
    if record["active"] is False:
        return record
    if record.get("mapped") is False:
        record["ok"] = False
        record["missing"] = ["mapping"]
        return record
    submitted = text.strip() if isinstance(text, str) else ""
    missing: list[str] = []
    if not submitted:
        missing.append("record")
    if record["format"] and not _format_met(record, submitted):
        missing.append("format")
    question_words = content_words(record["question"] or "", stopwords=_STOP, ordered=True)
    if record["question"] and not covers_words(submitted, question_words):
        missing.append("question")
    band = record["highest_band"]
    # Independent review judges opened student Word against engagement asks. The top band is
    # already on the assignment record from the brief or mark scheme; it is not
    # pasted into the student's cover or body.
    if (
        seat != "eqr"
        and record["mark_scheme"]
        and band
        and _normalize_band_text(band) not in _normalize_band_text(submitted)
    ):
        missing.append("highest_band")
    if not missing:
        record["ok"] = True
        return record
    record["ok"] = False
    record["missing"] = missing
    record["reason"] = _reason(record, seat)
    return record


def _reason(record: dict[str, Any], seat: str) -> str:

    eqr_band = prompt_text("reviewer/review.md", "highest_band")
    writer_band = prompt_text("craft/draft.md", "writer_highest_band")

    parts: list[str] = []
    if "record" in record["missing"]:
        parts.append("Write what this assignment asks before saving.")
    if ("format" in record["missing"] and record["format"]) or "question" in record["missing"]:
        parts.append("Add the format and the assignment question in this chat, then save.")
    if "highest_band" in record["missing"] and record["highest_band"]:
        owned = eqr_band if seat == "eqr" else writer_band
        parts.append(f"{owned} The top band here is {record['highest_band']}.")
    if not parts:
        parts.append("The assignment check is not met yet.")
    return " ".join(parts)


def confirmed_question(essay_id: str) -> str:
    """The labelled question, or the stored answer. A loose cue is not used."""
    brief = _brief_text(essay_id)
    scheme = mark_scheme_text(essay_id)
    if not brief and not scheme:
        return ""
    brief_body = _brief_without_scheme(brief)
    question = _question_of(brief_body, cues=False) or _question_of(scheme, cues=False)
    if not question:
        record = read_assignment(essay_id)
        if record.get("format") == "reflective diary":
            question = contract_question("diary", brief_body)
    if not question:
        saved = _accepted_brief_meta(essay_id, brief)
        if isinstance(saved, dict):
            raw = saved.get("question")
            if isinstance(raw, str) and raw.strip():
                question = raw.strip()
    if isinstance(question, str) and question.strip():
        return " ".join(question.split())
    return ""


def document_word_band(essay_id: str) -> dict[str, Any]:
    """Word band the documents state. The mark scheme wins. Nothing is invented."""
    band = assignment_requirements(essay_id).get("word_band")
    return dict(band) if isinstance(band, dict) else {}


def accept_draft(essay_id: str, text: str) -> dict[str, Any] | None:
    """Refuse a draft that misses the assignment requirements. Daily use returns None."""
    report = assignment_gate(essay_id, text, seat="writer")
    if report.get("ok") is True:
        return None
    return refuse(
        "assignment-gate",
        str(report.get("reason") or ""),
        next=str(report.get("next") or "Fix the assignment issues noted above, then try again."),
        assignment=report,
    )


def opening_card_lines(essay_id: str, stage: str) -> list[str]:
    """Part names and the top band a next-stage Confirm note has to carry."""
    record = read_assignment(essay_id)
    lines: list[str] = []
    if stage in CONTRACT_STAGES:
        for name in record.get("named_entries") or []:
            if isinstance(name, str) and name.strip():
                lines.append(name.strip())
    band = record.get("highest_band")
    if isinstance(band, str) and band.strip():
        lines.append(band.strip())
    return lines


def stage_contract_refusal(essay_id: str, stage: str, text: str) -> dict[str, Any] | None:
    """Refuse an unmapped type, and Entry N when the brief named the parts."""
    record = read_assignment(essay_id)
    if record.get("active") is not True:
        return None
    if record.get("mapped") is False:
        return refuse(
            "brief-mapping",
            str(record.get("reason") or UNMAPPED_REASON),
            next="Check the assignment brief format or ask to map this task type, then try again.",
        )
    if stage not in CONTRACT_STAGES:
        return None
    if stage == "2" and record.get("named_parts_source") == "report":
        return None
    names = [
        name
        for name in (record.get("named_entries") or [])
        if isinstance(name, str) and name.strip()
    ]
    if not names:
        return None
    body = text or ""
    missing = [name for name in names if name.casefold() not in body.casefold()]
    generic = GENERIC_ENTRY_RE.search(body) is not None
    if not missing and not generic:
        return None
    shown = "; ".join(names)
    if record.get("named_parts_source") == "report":
        reason = f"The brief names these parts: {shown}. Use those report section names instead."
    else:
        reason = f"The brief names these parts: {shown}. Entry numbers are not those names."
    return refuse(
        "named-parts",
        reason,
        next="Use the exact part names from the assignment brief, then try this step again.",
        named_entries=names,
    )


def sequence_registration(essay_id: str) -> str | None:
    """The registration number stored once on this sequence. Nothing is invented."""
    number = load_state(essay_id).get("registration_number")
    if isinstance(number, str) and number.strip():
        return number.strip()
    return None


def remember_registration(essay_id: str, number: object) -> str | None:
    """Store the first non-empty number. A later call reuses that value."""

    stored = sequence_registration(essay_id)
    if stored:
        return stored
    if not isinstance(number, str) or not number.strip():
        return None
    cleaned = number.strip()
    kept: list[str] = [cleaned]

    def _store(state: dict[str, Any]) -> bool:
        existing = state.get("registration_number")
        if isinstance(existing, str) and existing.strip():
            kept[0] = existing.strip()
            return False
        state["registration_number"] = cleaned
        return True

    update_state(essay_id, _store)
    return kept[0]


def pack_with_registration(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Copy the stored number onto a pack when the assignment record requires it."""
    record = read_assignment(essay_id)
    spec = record.get("title_page")
    if not isinstance(spec, dict) or not spec.get("registration"):
        return pack
    filled = dict(pack)
    stored = sequence_registration(essay_id)
    supplied = filled.get("registration_number")
    if supplied in (None, "", False):
        supplied = filled.get("student_number")
    if stored:
        filled["registration_number"] = stored
        return filled
    kept = remember_registration(essay_id, supplied)
    if kept:
        filled["registration_number"] = kept
    return filled


def student_fields_label(essay_id: str, pack: dict[str, Any]) -> str:
    """Present title-page fields the brief required. Omitted when none are present."""
    record = read_assignment(essay_id)
    spec = record.get("title_page")
    if not isinstance(spec, dict):
        return "omitted"
    present: list[str] = []
    number = pack.get("registration_number")
    if number in (None, "", False):
        number = pack.get("student_number")
    if spec.get("registration") and number not in (None, "", False):
        present.append("registration")
    student = pack.get("student_name")
    if spec.get("name") == "required" and isinstance(student, str) and student.strip():
        present.append("name")
    if not present:
        return "omitted"
    return ",".join(present)


def section_plan_for(essay_id: str) -> dict[str, Any]:
    """Section lengths from the assignment record, not a second parse."""
    record = assignment_requirements(essay_id)
    if record.get("mapped") is False:
        return {
            "ok": False,
            "mapped": False,
            "reason": record.get("reason"),
            "sections": [],
            "total": None,
            "plan_not_brief_rule": False,
            "clash": None,
            "named_by_brief": False,
            "unnamed_note": None,
        }
    stored = record.get("named_entries")
    names = stored if isinstance(stored, list) else []
    if record.get("lock") in {"thesis", "purpose_and_scope"}:
        names = []
        count = 0
    elif isinstance(record.get("part_count"), int):
        count = record["part_count"]
    else:
        count = len(names)
    plan = section_word_plan(_brief_io.module_brief_text(essay_id), names=names, part_count=count)
    plan["unnamed_note"] = record.get("unnamed_note")
    plan["named_by_brief"] = record.get("named_by_brief") is True
    plan["mapped"] = True
    return plan


def resolve_cover_spec(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    fallback_to_brief_spec: bool = True,
) -> ResolvedCoverSpec:
    """Resolve brief, assignment record, cover spec, and stored field values once."""
    return resolve_cover_spec_from_record(
        essay_id,
        read_assignment(essay_id),
        _brief_io.module_brief_text(essay_id),
        pack,
        report,
        fallback_to_brief_spec=fallback_to_brief_spec,
    )


def cover_field_rows(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    essay: bool,
) -> list[CoverFieldRow]:
    """Brief plus marking table -> ordered cover rows."""
    return cover_field_rows_from_resolved(
        resolve_cover_spec(essay_id, pack, report),
        pack,
        report,
        essay=essay,
    )


def cover_lines_from_field_rows(
    essay_id: str,
    pack: dict[str, Any],
    rows: list[CoverFieldRow],
) -> list[str]:
    """Print cover rows. Registration is ordered before counted words when stored."""
    return cover_lines_from_record(
        read_assignment(essay_id),
        _brief_io.module_brief_text(essay_id),
        pack,
        rows,
    )


def ensure_house_cover_lines(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    lines: list[str],
) -> list[str]:
    """Module or sequence id, assignment title, and report word count when the brief stayed silent."""
    return ensure_house_cover_lines_from_resolved(
        resolve_cover_spec(essay_id, pack, report),
        lines,
    )


def layout_for(essay_id: str) -> dict[str, Any]:
    """Page layout on the assignment record. The brief is read once into that record."""
    stored = read_assignment(essay_id).get("page_layout")
    if isinstance(stored, dict):
        return dict(stored)
    return layout_spec(_brief_io.module_brief_text(essay_id))


def body_is_justified(essay_id: str) -> bool:
    """Left is the house default. A stated alignment on the mark scheme wins, then the brief."""
    scheme = stated_alignment(mark_scheme_text(essay_id))
    if scheme == "justify":
        return True
    if scheme == "left":
        return False
    if layout_for(essay_id).get("justify") is True:
        return True
    return stated_alignment(_brief_io.module_brief_text(essay_id)) == "justify"


def title_page_cover_lines(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[str]:
    """Title-page lines the brief asks for. A missing value stays a blank label."""
    rows = cover_field_rows(essay_id, pack, report, essay=False)
    return cover_lines_from_field_rows(essay_id, pack, rows)


def missing_cover_fields(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[str]:
    """Required cover fields with no stored value. Custom labels use title_page_fields."""
    return missing_cover_fields_from_resolved(
        resolve_cover_spec(essay_id, pack, report, fallback_to_brief_spec=False)
    )


def blocked_identity_keys(essay_id: str, pack: dict[str, Any]) -> list[str]:
    """Student fields the file must not carry."""
    return blocked_identity_keys_from_record(read_assignment(essay_id), pack)
