"""Bibliographic year, author, cover-sheet, and article-number extraction from PDF text."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from essay_writer.citations.camp_cite_adapter import normalize_author
from essay_writer.research.sources import AUTHOR_PARTICLES

_YEAR = r"1[6-9]\d{2}|20\d{2}"
_WORD = r"[A-Z][A-Za-z'’\-]{1,60}"
_NAME = rf"{_WORD}(?:[ \t]++{_WORD}){{0,6}}"
_NAMES = rf"{_NAME}(?:[ \t]++(?:and|&)[ \t]++{_NAME}){{0,4}}"
_INITIALS = r"[A-Z](?:\.[ \t]*+[A-Z]){0,5}\.?"
_PLEASE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*",
    re.IGNORECASE,
)
_TO_CITE_ARTICLE = re.compile(r"\bto\s+cite\s+this\s+article\s*:\s*", re.IGNORECASE)
_COVER_BOILERPLATE_START = re.compile(
    r"(?i)^(?:view\s+the\s+article\s+online|this\s+content\s+was\s+downloaded|"
    r"content\s+from\s+this\s+work|downloaded\b|accessed\b|terms\b|https?://|doi\s*:)"
)
_PUBLISHER_COVER_STRONG_CUE = re.compile(
    r"(?i)(?:"
    r"\bto\s+cite\s+this\s+article\s*:|"
    r"\byour\s+use\s+of\s+the\s+jstor\s+archive\b|"
    r"\bjstor\s+is\s+a\s+not-for-profit\b|"
    r"\bview\s+the\s+article\s+online\s+for\s+updates\s+and\s+enhancements\b|"
    r"\bthis\s+content\s+was\s+downloaded\s+from\b|"
    r"\bjstor\s+download\s+cover\b|"
    r"\bstable\s+url\s*:\s*https?://(?:www\.)?jstor\.org/|"
    r"\biopscience\.iop\.org\b"
    r")"
)
_PUBLISHER_COVER_SOFT_CUE = re.compile(
    r"(?i)(?:\bjstor\.org\b|\biopscience\b|\bcontent\s+from\s+this\s+work\s+may\s+be\s+used\b)"
)
_PLEASE_CITE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*([^\n]+)",
    re.IGNORECASE,
)
_PLEASE_AUTHOR = re.compile(r"^([A-Z][A-Za-z'’\-]+),\s*([A-Z](?:\s*+\.?\s*+[A-Z])*\.?)")
_SURNAME_FIRST = re.compile(
    r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)+),\s+([A-Z](?:\.[A-Z])*\.?|[A-Z][A-Za-z.\-]+(?:\s+[A-Z][A-Za-z.\-]+)*)\.?$"
)
_BYLINE = re.compile(r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,6})$")
_YEAR_BYLINE = re.compile(rf"^{_NAME}$")
CITE_RE = re.compile(
    rf"(?<![A-Za-z'’\-])(?P<who>{_NAMES})"
    rf"(?:,[ \t]*+(?P<initials>{_INITIALS}))?"
    rf"[ \t]*+\((?P<year>{_YEAR})[a-z]?(?P<close>\))?"
    rf"(?P<after>[ \t]*+[A-Za-z][A-Za-z'’\-]*)?"
)
_PAREN_YEAR = re.compile(rf"\(({_YEAR})[a-z]?\)?")
_AND = re.compile(r"\s+and\s+|\s*&\s*", re.IGNORECASE)
DOWNLOAD_RE = re.compile(
    r"(?i)\b(?:downloaded|download|retrieved|last\s+accessed|accessed(?:\s+(?:on|via|at|from|:)|\s+\d))\b"
)
_ACCESS_WORD = re.compile(
    r"(?i)^[-•·* \t]*+(?:downloaded|download|retrieved|last[ \t]+accessed|accessed|viewed)\b"
)
_MONTH_PAT = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_EDITORIAL_NON_PUB = re.compile(r"(?i)\b(?:received|submitted|revised|accepted)\b")
_PUB_DATE_VALUE = re.compile(
    rf"^(?:"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?[ \t]+)?{_MONTH_PAT}\.?[ \t]+(?:\d{{1,2}}(?:st|nd|rd|th)?,?[ \t]+)?(?P<y1>{_YEAR})\b|"
    rf"(?P<y2>{_YEAR})[-/.]\d{{1,2}}[-/.]\d{{1,2}}\b|"
    rf"\d{{1,2}}[-/.]\d{{1,2}}[-/.](?P<y3>{_YEAR})\b|"
    rf"(?P<y4>{_YEAR})[ \t]+{_MONTH_PAT}\.?(?:[ \t]+\d{{1,2}})?\b|"
    rf"(?P<y5>{_YEAR})(?=[ \t]*(?:[.;,)\]]|$))"
    rf")",
    re.IGNORECASE,
)
_PUB_DATE_CUE = re.compile(
    r"^[-•·* \t]*+"
    r"(?:first[ \t]+published(?:[ \t]+online|[ \t]+in[ \t]+print)?|"
    r"published(?:[ \t]+online|[ \t]+in[ \t]+print|[ \t]+ahead[ \t]+of[ \t]+print)?|"
    r"online[ \t]+first|"
    r"available[ \t]+online|"
    r"version[ \t]+of[ \t]+record(?:[ \t]+online)?|"
    r"date[ \t]+of[ \t]+publication|"
    r"publication[ \t]+date|"
    r"published[ \t]+date|"
    r"date[ \t]+published|"
    r"online[ \t]+publication(?:[ \t]+date)?|"
    r"issue[ \t]+publication(?:[ \t]+date)?|"
    r"epub(?:[ \t]+ahead[ \t]+of[ \t]+print)?)"
    r"(?:[ \t]*[:\-–])?[ \t]*(?:(?:on|since)[ \t]+)?",
    re.IGNORECASE,
)
_PUB_IN_MONTH = re.compile(rf"^in[ \t]+(?={_MONTH_PAT}\b)", re.IGNORECASE)
_VOLUME_YEAR = re.compile(rf"(?<!\d)\d{{1,4}}\s*\((?P<year>{_YEAR})[a-z]?\)")
_VOLUME_BAD_PREFIX = re.compile(
    r"(?i)\b(?:table|figure|fig|section|chapter|part|grant|award|act|bill|law|case|eq|equation|page|pp?|study|experiment|phase|stage|trial|cohort|group|model)\.?$"
)
_JOURNAL_BIBLIO_HINT = re.compile(
    r"(?i)(?:\b(?:vol(?:ume)?|issue|no|pp?|article|journal|proceedings|transactions|review|annals|quarterly|bulletin|issn|doi)\b|(?<!\d)\d++[ \t]*+[–-][ \t]*+\d++|:[ \t]*+\d++)"
)
_PAREN_YEAR_VOL = re.compile(
    rf"\((?P<year>{_YEAR})[a-z]?\)\s*+(?:,\s*+)?(?:vol(?:ume)?\.?\s*+)?\d{{1,4}}(?:\s*+\(\d{{1,4}}\))?\s*+(?::|,)\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{3,8}})\b",
    re.IGNORECASE,
)
_VOL_ISSUE_CUE = re.compile(
    rf"(?i)\b(?:vol(?:ume)?\.?\s*+\d{{1,4}}|issue\s*+\d{{1,4}}|\d{{1,4}}\s*+\((?!{_YEAR}\b)\d{{1,3}}\))"
)
_MONTH_YEAR_IN_HEADER = re.compile(
    rf"\b{_MONTH_PAT}\.?\s*+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s*+)?(?P<year>{_YEAR})\b",
    re.IGNORECASE,
)
_YEAR_IN_VOL_HEADER = re.compile(
    rf"(?<![-\u2013\u2014/\d])(?P<year>{_YEAR})(?=\s*(?:[,;:.]|\bpp?\.|\barticle\b|\)|$))(?!\s*[-\u2013\u2014/]\s*\d)",
    re.IGNORECASE,
)
_YEAR_RANGE_PRE = re.compile(r"(?i)(?:[-\u2013\u2014/]|\b(?:from|between|to|through|until))\s*$")
_YEAR_RANGE_POST = re.compile(r"(?i)^\s*(?:[-\u2013\u2014/]|\b(?:to|through|until)\b)\s*\d{4}\b")
_PUB_FINAL_CUE = re.compile(
    r"(?i)^[-•·* \t]*+(?:version[ \t]+of[ \t]+record|issue[ \t]+publication|published[ \t]+in[ \t]+print|date[ \t]+of[ \t]+publication|publication[ \t]+date|published[ \t]+date|date[ \t]+published|published[ \t]*:)"
)
_YEAR_SEMI_VOL = re.compile(
    rf"\b(?P<year>{_YEAR})\s*+;\s*+\d{{1,4}}(?:\s*+\(\d{{1,4}}\))?\s*+:\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{4,8}})\b"
)
_YEAR_COMMA_VOL_ISSUE = re.compile(
    rf"\b(?P<year>{_YEAR})\s*+,\s*+\d{{1,4}}\s*+(?:\(\d{{1,4}}\)\s*+(?:,|:)|:\s*+)\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{4,8}})\b"
)
_PAGES_PAREN_YEAR = re.compile(
    rf"(?:\bpp?\.\s*+\d++(?:[ \t]*+[–-][ \t]*+\d++)?|\b\d{{1,4}}\s*+,\s*+\d++[ \t]*+[–-][ \t]*+\d++)\s*+\((?P<year>{_YEAR})\)",
    re.IGNORECASE,
)
_MONTH_YEAR_PAGES = re.compile(
    rf"(?:^|,\s*|\|\s*){_MONTH_PAT}\.?\s*+(?P<year>{_YEAR})\s*+,\s*+(?:\bpp?\.\s*+\d++|\barticle\b)",
    re.IGNORECASE,
)
_JOURNAL_HEADER_TAIL_EXCLUDE = re.compile(
    r"^\s*+(?:,\s*+)?\d{1,4}(?:\s*+\(\d{1,4}\))?\s*+[:;,]\s*+(?:\d|[A-Za-z]\d)"
)
_BYLINE_NON_PERSON_HINT = re.compile(
    r"(?i)(?:\b(?:journal|review|quarterly|proceedings|annals|transactions|bulletin|magazine|vol\.?|pp?\.|issn|doi)\b|(?<!\d)\d++[ \t]*+:[ \t]*+\d++)"
)
_LOWER_WORD = re.compile(r"\b[a-z][a-z'’\-]{3,}\b")
_LOWER_TOKEN = re.compile(r"\b[a-z][a-z'’\-]*\b")
_BODY_SECTION_HEADING = re.compile(
    r"^(?:\d+\.?\s+)?(?:abstract|summary|introduction|background|keywords|references|acknowledg(?:e)?ments)\s*:?$",
    re.IGNORECASE,
)
_COPYRIGHT_MARKER = re.compile(
    rf"(?:\bcopyright\s*(?:©|\(c\))|©|\bcopyright\s+(?=(?:{_YEAR}\b|by\b|the\s+author)))",
    re.IGNORECASE,
)
_STANDALONE_YEAR = re.compile(rf"(?<![\w/\-\u2013\u2014.])(?P<year>{_YEAR})(?![\w/\-\u2013\u2014])")
_PROSE_PREFIX_STOP = AUTHOR_PARTICLES | frozenset({"and", "et", "al"})
_CITE_LEAD_INS = frozenset(
    {
        "see",
        "cf",
        "compare",
        "following",
        "after",
        "before",
        "like",
        "unlike",
        "per",
        "for",
        "as",
        "in",
        "on",
        "by",
        "with",
        "from",
        "according",
        "although",
        "whereas",
        "while",
        "however",
        "moreover",
        "furthermore",
        "also",
    }
)
_NON_BYLINE_LABELS = frozenset(
    {
        "abstract",
        "summary",
        "introduction",
        "background",
        "keywords",
        "contents",
        "references",
        "acknowledgements",
        "acknowledgments",
        "appendix",
        "article",
        "original paper",
        "research article",
        "review article",
        "short communication",
        "editorial",
        "commentary",
        "open access",
    }
)
_BYLINE_SPLIT = re.compile(r"\s*(?:,|;|·|•|\band\b|&)\s*", re.IGNORECASE)
_AFFIL_TAIL_CHARS = "0123456789*†‡§¶"
_ARTICLE = re.compile(
    r"\b(?:article\s*(?:number|no\.?|id)|art\.?\s*(?:number|no\.?|id)|e-?locator)\s*+[:.#]?\s*+([A-Za-z]?\d{3,8})\b(?![-/]\d)",
    re.IGNORECASE,
)
_ARTICLE_SHORT = re.compile(
    r"\barticle\s*+[:.#]?\s*+([A-Za-z]\d{4,8}|\d{5,8})\b(?![-/]\d)",
    re.IGNORECASE,
)
_ELOCATOR = re.compile(r"(?<![A-Za-z0-9./_-])(e\d{5,8})(?![A-Za-z0-9/_-]|\.\d)")
_ELOCATOR_HEADER = re.compile(
    rf"(?:\b\d{{1,4}}\s*\(\d{{1,4}}\)|(?<!\d)(?:{_YEAR})\s*;\s*\d{{1,4}}(?:\s*\(\d{{1,4}}\))?)\s*[:;,]\s*([eE]\d{{4,8}})\b(?![-/]\d|\.\d)"
)
_HEADER_ARTICLE_NUM = re.compile(
    rf"(?:\b\d{{1,4}}\s*\((?:{_YEAR}|\d{{1,4}})\)|(?<!\d)(?:{_YEAR})\s*;\s*\d{{1,4}}(?:\s*\(\d{{1,4}}\))?)(?:\s*+[,:]\s*+|\s++)(\d{{5,8}})\b(?![-/]\d|\.\d)"
)
_VOL_COLON_ARTICLE_NUM = re.compile(
    r"(?<![:\w.\-/])\b\d{1,4}[ \t]*:[ \t]*(\d{5,8})\b(?![-/:\d]|\.\d)"
)
_REFERENCES_HEADING = re.compile(
    r"^(?:\d+\.?\s+)?(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*:?$",
    re.IGNORECASE,
)
_NON_ARTICLE_TRAP = re.compile(
    r"(?i)\b(?:issn|eissn|isbn|grant|award|project|contract|funding|fellowship|orcid|pmid|pmcid|arxiv|doi|https?://|model|code|room|protocol|postcode|zip|tel|fax|phone)\b"
)
_PAGE_PREFIX_TRAP = re.compile(r"(?i)\b(?:pp?|pages?)\.?\s*$")
_RATIO_PREFIX_TRAP = re.compile(
    r"(?i)\b(?:scale|ratio|odds|dilution|rate|incidence|prevalence|population|cohort|group|study|sample|trial|table|figure|fig|section|part|chapter)\b"
)
_RATIO_SUFFIX_TRAP = re.compile(
    r"(?i)^\s*(?:scale|ratio|odds|dilution|rate|incidence|population|participants|patients|subjects|cases|people|residents|students|samples|km|cm|mm|mg|ml|m)\b"
)


def fold_author_case(value: str) -> str:
    """Casefold an author token cleanly, removing combining dots from Turkish İ (U+0130)."""
    return value.casefold().replace("i\u0307", "i")


def normalize_source_authors(source: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of source with ALL-CAPS personal author surnames normalized."""
    org = source.get("organisation") is True
    updated = dict(source)
    author = updated.get("author")
    if isinstance(author, str) and author.strip():
        updated["author"] = normalize_author(author.strip(), organisation=org)
    records = updated.get("authors")
    if isinstance(records, (list, tuple)) and records:
        normalized_records: list[Any] = []
        for record in records:
            if isinstance(record, str):
                normalized_records.append(normalize_author(record.strip(), organisation=org))
            elif isinstance(record, Mapping):
                copied = dict(record)
                if not copied.get("organisation"):
                    family = copied.get("family")
                    given = copied.get("given")
                    if (
                        isinstance(family, str)
                        and family.strip()
                        and isinstance(given, str)
                        and given.strip()
                    ):
                        copied["family"] = normalize_author(family.strip(), surname_only=True)
                normalized_records.append(copied)
            else:
                normalized_records.append(record)
        updated["authors"] = normalized_records
    return updated


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _keys(who: str) -> set[str]:
    keys: set[str] = set()
    for part in _AND.split(who.strip()):
        tokens = [token.strip(".,") for token in part.split() if token.strip(".,")]
        if tokens:
            keys.add(tokens[-1].casefold())
    return keys


def _please_body(flat: str) -> str | None:
    """The please-cite citation, stopping before the next sentence."""
    match = _PLEASE.search(flat)
    if match is None:
        return None
    rest = flat[match.end() : match.end() + 220]
    cut = re.search(r"(?<![A-Z])\.\s+", rest)
    if cut:
        rest = rest[: cut.start()]
    return rest


def _year_in(body: str) -> str | None:
    """A parenthetical year. A cut-off PDF string may omit the closing paren."""
    for match in _PAREN_YEAR.finditer(body):
        if match.group(0).endswith(")"):
            return match.group(1)
        if not body[match.end() :].strip():
            return match.group(1)
    return None


def _download_cite(flat: str, start: int) -> bool:
    """True when this year sits in a download or retrieval clause."""
    window = flat[max(0, start - 80) : start]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut >= 0:
        window = window[cut + 2 :]
    return DOWNLOAD_RE.search(window) is not None


def has_prose_prefix(prefix: str) -> bool:
    if not prefix.strip():
        return False
    return any(token not in _PROSE_PREFIX_STOP for token in _LOWER_TOKEN.findall(prefix))


def _header_cites(first_page: str) -> list[tuple[set[str], str, bool]]:
    """Author+year header cite lines. Body-text citations are excluded."""
    found: list[tuple[set[str], str, bool]] = []
    prev_line = ""
    for raw_line in first_page.splitlines():
        line = _flat(raw_line)
        if not line:
            prev_line = ""
            continue
        if _BODY_SECTION_HEADING.match(line):
            break
        prev_unfinished = bool(
            prev_line
            and _LOWER_WORD.search(prev_line)
            and not prev_line.endswith((".", "!", "?", ":"))
        )
        for match in CITE_RE.finditer(line):
            after = (match.group("after") or "").strip()
            tail = line[match.end() :]
            if match.group("close") is None and (after or tail.strip()):
                continue
            if after and after[0].islower():
                continue
            if not after and (
                re.match(r"^\s*[,;:]\s*[a-z]", tail)
                or tail.lstrip().startswith((";", ")"))
                or _JOURNAL_HEADER_TAIL_EXCLUDE.match(tail) is not None
            ):
                continue
            if _download_cite(line, match.start()):
                continue
            prefix = line[: match.start()].strip()
            if has_prose_prefix(prefix):
                continue
            if not prefix and prev_unfinished:
                continue
            who = match.group("who").strip()
            who_words = who.split()
            if len(who_words) >= 2 and who_words[0].casefold() in _CITE_LEAD_INS:
                continue
            has_initials = match.group("initials") is not None
            found.append((_keys(who), match.group("year"), has_initials))
        prev_line = line
    return found


def _copyright_year(first_page: str) -> str | None:
    """Publication year printed on a standard publisher or author copyright line."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    years: list[str] = []
    for index, raw_line in enumerate(lines):
        for match in _COPYRIGHT_MARKER.finditer(raw_line):
            if _download_cite(raw_line, match.start()):
                continue
            tail = raw_line[match.end() :]
            cut = DOWNLOAD_RE.search(tail)
            if cut:
                tail = tail[: cut.start()]
            clause = re.split(r"\.\s+(?=[A-Z])", tail, maxsplit=1)[0][:160]
            found = [m.group("year") for m in _STANDALONE_YEAR.finditer(clause)]
            if not found:
                found = [m.group("year") for m in _STANDALONE_YEAR.finditer(tail[:160])]
            if not found and index + 1 < len(lines):
                nxt = lines[index + 1]
                if len(nxt) <= 120 and DOWNLOAD_RE.search(nxt) is None:
                    found = [m.group("year") for m in _STANDALONE_YEAR.finditer(nxt)]
            years.extend(found)
    unique = list(dict.fromkeys(years))
    if len(unique) == 1:
        return unique[0]
    return None


def _strip_access_clauses(raw_line: str) -> list[str]:
    """Split a line into clauses and discard download/access/retrieval clauses."""
    kept: list[str] = []
    for part in re.split(r"[;|•·]|\s+/\s+|(?<=\S)\.\s+(?=[A-Z])", raw_line):
        clause = part.strip()
        if not clause or _ACCESS_WORD.match(clause):
            continue
        cut = DOWNLOAD_RE.search(clause)
        if cut:
            clause = clause[: cut.start()].strip()
        if clause:
            kept.append(clause)
    return kept


def _is_year_range(seg: str, start: int, end: int) -> bool:
    pre = seg[max(0, start - 20) : start]
    post = seg[end : end + 20]
    return bool(_YEAR_RANGE_PRE.search(pre) or _YEAR_RANGE_POST.match(post))


def _published_date_year(first_page: str) -> str | None:
    """Publication year printed on an explicit publisher publication-date line."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    final_years: list[str] = []
    online_years: list[str] = []
    in_body = False
    for index, raw_line in enumerate(lines):
        if _BODY_SECTION_HEADING.match(raw_line):
            in_body = True
            continue
        clauses = _strip_access_clauses(raw_line)
        for clause_idx, clause in enumerate(clauses):
            cue = _PUB_DATE_CUE.match(clause)
            if cue is None:
                continue
            rest = clause[cue.end() :].strip()
            if not rest and clause_idx == len(clauses) - 1 and index + 1 < len(lines):
                nxt_clauses = _strip_access_clauses(lines[index + 1])
                if nxt_clauses:
                    rest = nxt_clauses[0]
            if not rest:
                continue
            in_month = _PUB_IN_MONTH.match(rest)
            if in_month is not None:
                if in_body:
                    continue
                rest = rest[in_month.end() :].strip()
            val = _PUB_DATE_VALUE.match(rest)
            if val is None:
                continue
            if in_body and rest[val.end() :].strip(" .;,)[]"):
                continue
            year = (
                val.group("y1")
                or val.group("y2")
                or val.group("y3")
                or val.group("y4")
                or val.group("y5")
            )
            if year:
                if _PUB_FINAL_CUE.match(clause):
                    final_years.append(year)
                else:
                    online_years.append(year)
    unique_final = list(dict.fromkeys(final_years))
    if len(unique_final) == 1:
        return unique_final[0]
    unique_online = list(dict.fromkeys(online_years))
    if len(unique_online) == 1:
        return unique_online[0]
    return None


def _header_journal_year(first_page: str) -> str | None:
    """Publication year printed in a journal header/citation line, ignoring downloads and traps."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    front: list[str] = []
    for line in lines:
        if _BODY_SECTION_HEADING.match(line):
            break
        front.append(line)
    tail_candidates = lines[-2:] if len(front) < len(lines) else []
    years: list[str] = []
    for line, is_tail in [*((ln, False) for ln in front), *((ln, True) for ln in tail_candidates)]:
        clean_clauses = [
            seg for seg in _strip_access_clauses(line) if not _EDITORIAL_NON_PUB.search(seg)
        ]
        if not clean_clauses:
            continue
        joined = "; ".join(clean_clauses)
        if _COPYRIGHT_MARKER.search(joined):
            continue
        for seg in (*clean_clauses, joined) if len(clean_clauses) > 1 else (joined,):
            seg_years: list[str] = []
            for m in _PAREN_YEAR_VOL.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _YEAR_SEMI_VOL.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _YEAR_COMMA_VOL_ISSUE.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _PAGES_PAREN_YEAR.finditer(seg):
                seg_years.append(m.group("year"))
            if not is_tail:
                for m in _MONTH_YEAR_PAGES.finditer(seg):
                    seg_years.append(m.group("year"))
                for m in _VOLUME_YEAR.finditer(seg):
                    before_tokens = seg[: m.start()].split()
                    prev = before_tokens[-1] if before_tokens else ""
                    if _VOLUME_BAD_PREFIX.match(prev):
                        continue
                    if not _LOWER_WORD.search(seg) or _JOURNAL_BIBLIO_HINT.search(seg):
                        seg_years.append(m.group("year"))
                if _VOL_ISSUE_CUE.search(seg):
                    month_hits = [m.group("year") for m in _MONTH_YEAR_IN_HEADER.finditer(seg)]
                    if month_hits:
                        seg_years.extend(month_hits)
                    else:
                        for m in _YEAR_IN_VOL_HEADER.finditer(seg):
                            local_pre = seg[max(0, m.start() - 24) : m.start()]
                            if _NON_ARTICLE_TRAP.search(local_pre) or _is_year_range(
                                seg, m.start("year"), m.end("year")
                            ):
                                continue
                            seg_years.append(m.group("year"))
            years.extend(seg_years)
    unique = list(dict.fromkeys(years))
    if len(unique) == 1:
        return unique[0]
    return None


def _one_year(cites: list[tuple[set[str], str, bool]], surnames: set[str]) -> str | None:
    if not surnames:
        return None
    years = list(dict.fromkeys(year for keys, year, _explicit in cites if keys & surnames))
    if len(years) == 1:
        return years[0]
    return None


def byline_keys(text: str) -> set[str]:
    keys: set[str] = set()
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE.search(line):
            continue
        if _BODY_SECTION_HEADING.match(line):
            break
        if line.casefold() in _NON_BYLINE_LABELS or _BYLINE_NON_PERSON_HINT.search(line):
            continue
        surname_first = _SURNAME_FIRST.match(line)
        if surname_first is not None:
            keys.add(surname_first.group(1).split()[-1].casefold())
            continue
        single = line.rstrip(_AFFIL_TAIL_CHARS).strip()
        if (
            single
            and single.casefold() not in _NON_BYLINE_LABELS
            and _YEAR_BYLINE.match(single) is not None
        ):
            keys.add(single.split()[-1].casefold())
            continue
        parts = [part.strip() for part in _BYLINE_SPLIT.split(line) if part.strip()]
        if len(parts) >= 2:
            cleaned = [part.rstrip(_AFFIL_TAIL_CHARS).strip() for part in parts]
            if all(part and _YEAR_BYLINE.match(part) is not None for part in cleaned):
                for part in cleaned:
                    if part.casefold() not in _NON_BYLINE_LABELS:
                        keys.add(part.split()[-1].casefold())
    return keys


def _please_surnames(body: str) -> set[str]:
    match = _PLEASE_AUTHOR.match(body.strip())
    if match is None:
        return set()
    return {match.group(1).casefold()}


def is_publisher_cover_sheet(page_text: str) -> bool:
    """True when a page is a publisher/repository download cover sheet (e.g. JSTOR, IOP)."""
    if not isinstance(page_text, str) or not page_text.strip():
        return False
    has_body_section = any(
        _BODY_SECTION_HEADING.match(ln.strip()) for ln in page_text.splitlines() if ln.strip()
    )
    if has_body_section:
        return False
    return (
        _PUBLISHER_COVER_STRONG_CUE.search(page_text) is not None
        or _PUBLISHER_COVER_SOFT_CUE.search(page_text) is not None
    )


def _to_cite_year(first_page: str) -> str | None:
    """Publication year printed on a publisher 'To cite this article:' line."""
    lines = [ln.strip() for ln in first_page.splitlines() if ln.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    for index, line in enumerate(lines):
        match = _TO_CITE_ARTICLE.search(line)
        if match is None:
            continue
        rest = line[match.end() :].strip()
        if (
            index + 1 < len(lines)
            and not _COVER_BOILERPLATE_START.match(lines[index + 1])
            and not _BODY_SECTION_HEADING.match(lines[index + 1])
        ):
            rest = f"{rest} {lines[index + 1]}".strip()
        rest = rest[:240]
        cut = DOWNLOAD_RE.search(rest)
        if cut:
            rest = rest[: cut.start()]
        paren = _year_in(rest)
        if paren:
            return paren
        years = [
            ym.group("year")
            for ym in _STANDALONE_YEAR.finditer(rest)
            if not _is_year_range(rest, ym.start("year"), ym.end("year"))
            and not _NON_ARTICLE_TRAP.search(rest[max(0, ym.start("year") - 24) : ym.start("year")])
        ]
        unique = list(dict.fromkeys(years))
        if len(unique) == 1:
            return unique[0]
    return None


def publication_year(first_page: str) -> str | None:
    """Year on this file's own cite or copyright line.

    A please-cite line supplies the year when it prints one. Otherwise a
    standard publisher or author copyright line, the article author's own
    author+year header cite on the first page, or the year printed beside
    the volume in the page title or header supplies it. A download date, a
    file timestamp, and a year that belongs only to a cited work are left
    off. No year is invented when the page prints none.
    """
    if not isinstance(first_page, str) or not first_page.strip():
        return None
    flat = _flat(first_page)
    body = _please_body(flat)
    if body is not None:
        year = _year_in(body)
        if year:
            return year
        return _one_year(_header_cites(first_page), _please_surnames(body))
    to_cite_year = _to_cite_year(first_page)
    if to_cite_year:
        return to_cite_year
    copyright_year = _copyright_year(first_page)
    if copyright_year:
        return copyright_year
    published_year = _published_date_year(first_page)
    if published_year:
        return published_year
    cites = _header_cites(first_page)
    bylines = byline_keys(first_page)
    if bylines:
        matched = [item for item in cites if item[0] & bylines]
        if matched:
            cites = matched
        else:
            cites = [item for item in cites if item[2]]
    years = list(dict.fromkeys(year for _names, year, _explicit in cites))
    if len(years) == 1:
        return years[0]
    if len(years) > 1:
        return _one_year(cites, bylines)
    return _header_journal_year(first_page)


def _initials(tokens: list[str]) -> str:
    rendered: list[str] = []
    for token in tokens:
        chunks = [piece for piece in token.split("-") if piece]
        if len(chunks) > 1:
            rendered.append(".-".join(chunk[0] for chunk in chunks) + ".")
        elif token:
            rendered.append(token[0] + ".")
    return "".join(rendered)


def _please_author(text: str) -> tuple[str, list[str]] | None:
    match = _PLEASE_CITE.search(text)
    if not match:
        return None
    head = _PLEASE_AUTHOR.match(match.group(1).strip())
    if not head:
        return None
    return head.group(1), re.findall(r"[A-Z]", head.group(2))


def _article_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE_CITE.search(line):
            continue
        lines.append(line)
    return lines


def _surname_and_given(text: str) -> tuple[str | None, list[str]]:
    """Surname as the article author line prints it, not the please-cite token."""
    lines = _article_lines(text)
    for line in lines:
        match = _SURNAME_FIRST.match(line)
        if not match:
            continue
        surname = match.group(1).strip()
        if len(surname.split()) < 2:
            continue
        given = [piece for piece in match.group(2).replace(".", " ").split() if piece]
        words = [piece for piece in given if len(piece) > 1]
        return surname, words or given
    bylines = [line for line in lines if _BYLINE.match(line)]
    for line in bylines:
        tokens = line.split()
        if len(tokens) < 3:
            continue
        for size in range(len(tokens) - 1, 1, -1):
            surname = " ".join(tokens[-size:])
            if surname in lines and surname != line:
                return surname, tokens[:-size]
    return None, []


def compound_author(text: str) -> str | None:
    """Harvard author when a please-cite token inverts the author-line surname.

    Fosso Wamba on the author line stays Fosso Wamba. It does not become
    Wamba, S.F. A Western two-initial name is left as printed when the
    author line does not state a longer surname.
    """
    please = _please_author(text)
    if please is None:
        return None
    inverted_surname, inverted_initials = please
    surname, given = _surname_and_given(text)
    if not surname or not given:
        return None
    words = surname.split()
    if len(words) < 2 or words[-1].casefold() != inverted_surname.casefold():
        return None
    given_initials = [token[0].upper() for token in given]
    if inverted_initials[: len(given_initials)] != given_initials:
        return None
    extra = inverted_initials[len(given_initials) :]
    head = words[:-1]
    if [word[0].upper() for word in head] != extra:
        return None
    return f"{normalize_author(surname, surname_only=True)}, {_initials(given)}"


def _before_references(text: str) -> str:
    lines = text.splitlines()
    for idx, raw in enumerate(lines):
        if _REFERENCES_HEADING.match(raw.strip()):
            return "\n".join(lines[:idx])
    return text


def _local_article_prefix(text: str, pos: int) -> str:
    last_sep = max(
        text.rfind("\n", 0, pos),
        text.rfind(";", 0, pos),
        text.rfind("|", 0, pos),
        text.rfind(",", 0, pos),
    )
    start = max(last_sep + 1, pos - 64)
    return text[start:pos]


def _front_matter_text(text: str) -> str:
    lines = text.splitlines()
    for idx, raw in enumerate(lines):
        if _BODY_SECTION_HEADING.match(raw.strip()):
            return "\n".join(lines[:idx])
    return "\n".join(lines[:16]) if len(lines) > 16 else text


def article_number_in(text: str) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    body = _before_references(text)
    front = _front_matter_text(body)
    for pattern, scope, reject_pages, reject_ratios in (
        (_ARTICLE, body, False, False),
        (_ARTICLE_SHORT, body, False, False),
        (_ELOCATOR_HEADER, body, False, False),
        (_ELOCATOR, body, False, False),
        (_HEADER_ARTICLE_NUM, front, True, True),
        (_VOL_COLON_ARTICLE_NUM, front, True, True),
    ):
        for match in pattern.finditer(scope):
            prefix = _local_article_prefix(scope, match.start(1))
            if _NON_ARTICLE_TRAP.search(prefix):
                continue
            if reject_pages and _PAGE_PREFIX_TRAP.search(prefix):
                continue
            if reject_ratios:
                line_start = scope.rfind("\n", 0, match.start(1)) + 1
                line_prefix = scope[line_start : match.start(1)]
                line_end = scope.find("\n", match.end(1))
                line_suffix = scope[match.end(1) : (len(scope) if line_end < 0 else line_end)]
                if _RATIO_PREFIX_TRAP.search(line_prefix) or _RATIO_SUFFIX_TRAP.match(line_suffix):
                    continue
                if pattern is _VOL_COLON_ARTICLE_NUM:
                    before_colon = scope[line_start : match.start(1)].rstrip(" :\t")
                    vol_tok = before_colon.split()[-1] if before_colon.split() else ""
                    pre_vol = before_colon[: max(0, len(before_colon) - len(vol_tok))].strip()
                    if not re.search(r"\b[A-Z][A-Za-z.\-]{1,}\b", pre_vol):
                        continue
            return match.group(1)
    return None
