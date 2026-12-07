"""Citation tokens, word counts, and Harvard Referencing lines.

Lines contain only fields the caller already gathered or read from an opened
file. Missing pages, DOIs, and access dates are left out. The stage 9 line
is Harvard Referencing: heading References, Available at: doi:,
and an italic journal or report title.
"""

from __future__ import annotations

import re
from contextvars import ContextVar, Token
from typing import Any

from essay_writer.paths import BRIEF_NAMES, essay_dir, module_code
from essay_writer.programme import MODULE_EXAMPLES
from essay_writer.state import load_state

# Word-count bands and citation counting from synthetic module briefs (`docs/samples-study.md`).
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

_GENRE_LINE = re.compile(r"(?im)^\s*genre\s*:\s*([a-z][a-z0-9_-]{0,40})\b")
_EMPHASIS = re.compile(r"[*_`]+")
_WORD_TOKEN = re.compile(r"(?i)words?")
_RANGE = re.compile(r"(\d[\d,]*)\s*(?:–|-|—|to)\s*(\d[\d,]*)")
_STATED_COUNT = re.compile(r"(?i)\b(\d[\d,]*)\s+words?\b")
_SECTION_NEAR = re.compile(
    r"(?i)\b(?:each|per|every)\s+(?:entry|section|part)\b|\bper[- ]entry\b|\beach entry\b"
)
_CITATIONS_COUNT = re.compile(r"(?i)in-text citations?\s+count")
_CITATIONS_EXCLUDE = re.compile(
    r"(?i)(?:exclud\w+|not count|do not count).{0,48}in-text citations?"
    r"|in-text citations?.{0,48}(?:exclud|not count|do not count)"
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
    """Decode a text file. UTF-8 and UTF-16 are accepted when a BOM marks them.

    Other encodings raise UnicodeDecodeError. The caller says to re-save as UTF-8.
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8")


_BRIEF_ASK: ContextVar[dict[str, str] | None] = ContextVar("essay_writer_brief_ask", default=None)
_OPENING_ASK: ContextVar[dict[str, Any] | None] = ContextVar(
    "essay_writer_opening_ask", default=None
)


def begin_brief_ask() -> tuple[Token[dict[str, str] | None], Token[dict[str, Any] | None]]:
    """Start one draft ask. The brief file and the basics opening load once."""
    return _BRIEF_ASK.set({}), _OPENING_ASK.set({})


def end_brief_ask(
    token: tuple[Token[dict[str, str] | None], Token[dict[str, Any] | None]],
) -> None:
    _BRIEF_ASK.reset(token[0])
    _OPENING_ASK.reset(token[1])


def brief_ask_active() -> bool:
    return _BRIEF_ASK.get() is not None


def take_opening(essay_id: str) -> Any:
    cache = _OPENING_ASK.get()
    if cache is None:
        return None
    return cache.get(essay_id)


def keep_opening(essay_id: str, opening: Any) -> None:
    cache = _OPENING_ASK.get()
    if cache is not None:
        cache[essay_id] = opening


def module_brief_text(essay_id: str) -> str:
    """Text of the module brief file. Empty when the slot is empty.

    One draft ask reads the file once. A later read in that ask returns the
    same text. A call outside an ask still reads the file.
    """
    cache = _BRIEF_ASK.get()
    if cache is not None and essay_id in cache:
        return cache[essay_id]
    text = _read_module_brief(essay_id)
    if cache is not None:
        cache[essay_id] = text
    return text


def _read_module_brief(essay_id: str) -> str:
    from essay_writer.not_in_sources import read_gathered_text

    folder = essay_dir(essay_id)
    if not folder.is_dir():
        return ""
    chunks: list[str] = []
    for name in ("brief.md", "brief.txt", "brief.docx"):
        if name not in BRIEF_NAMES:
            continue
        path = folder / name
        if not path.is_file():
            continue
        try:
            chunks.append(read_gathered_text(path, essay_id))
        except (OSError, ValueError):
            continue
    return "\n".join(chunks)


def unmarked_labels(text: str) -> str:
    """Drop markdown emphasis so Genre, Format, and Question labels can be read.

    **Genre:** report and *Format:* essay are the same labels as the plain lines.
    The stored brief is unchanged.
    """
    if not isinstance(text, str) or not text:
        return ""
    return "\n".join(_EMPHASIS.sub("", line) for line in text.splitlines())


def genre_from_brief_text(text: str) -> str | None:
    """Genre the brief names. Nothing is guessed from the module code.

    A reflective diary of entries is chosen before a missing essay or report
    label is treated as no format. An explicit essay or report line still wins
    when the assignment is that kind of writing.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    from essay_writer.diary import diary_signals

    if diary_signals(text):
        return "diary"
    match = _GENRE_LINE.search(unmarked_labels(text))
    if match is None:
        return None
    return match.group(1).casefold()


def _count_role(text: str, start: int, end: int) -> str:
    """Entry length is marked only in the same sentence as the count."""
    left = max(text.rfind("\n", 0, start), text.rfind(".", 0, start))
    window = text[left + 1 : end + 40]
    if _SECTION_NEAR.search(window):
        return "section"
    return "total"


def _matches_for(text: str, pattern: re.Pattern[str], role: str) -> list[re.Match[str]]:
    matches = list(pattern.finditer(text))
    sectionish = [
        match for match in matches if _count_role(text, match.start(), match.end()) == "section"
    ]
    plain = [
        match for match in matches if _count_role(text, match.start(), match.end()) != "section"
    ]
    if role == "section":
        return sectionish
    if sectionish and plain:
        return plain
    if sectionish:
        return []
    return matches


def _band_from_matches(
    text: str,
    word_matches: list[re.Match[str]],
    stated_matches: list[re.Match[str]],
) -> dict[str, Any]:
    """One band. A bare count uses the ten-percent band. A printed range wins."""
    rules: dict[str, Any] = {}
    low: int | None = None
    high: int | None = None
    for match in word_matches:
        window = text[max(0, match.start() - 80) : match.end() + 80]
        found = _RANGE.search(window)
        if found is None:
            continue
        left = _count_token(found.group(1))
        right = _count_token(found.group(2))
        if left > right:
            left, right = right, left
        if right <= left:
            continue
        low, high = left, right
        break
    stated: int | None = None
    if stated_matches:
        stated = _count_token(stated_matches[0].group(1))
    if low is None and stated is not None and stated > 0:
        low = round(stated * 0.9)
        high = round(stated * 1.1)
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


def brief_file_genre(essay_id: str) -> str | None:
    return genre_from_brief_text(module_brief_text(essay_id))


def genre_for(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Genre and optional section plan: requirement list, then pack fields."""
    from essay_writer.assignment_gate import (
        assignment_requirements,
        study_defaults_allowed,
    )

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
    from essay_writer.assignment_gate import assignment_requirements, study_defaults_allowed
    from essay_writer.specialists.writer import document_word_band

    req_exclude = assignment_requirements(essay_id).get("exclude_in_text_citations")
    stated = document_word_band(essay_id)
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


YEAR = r"\d{4}[a-z]?"
PAREN = re.compile(r"\(([^)]*\d{4}[^)]*)\)")
WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")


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
_QUOTE_OPENERS = {'"': '"', "“": "”"}


def _word_before(text: str, index: int) -> str:
    """The word that ends just before index, dots included so e.g. stays whole."""
    start = index
    while start > 0 and (text[start - 1].isalpha() or text[start - 1] in ".’-"):
        start -= 1
    return text[start:index]


def _abbreviation_before(text: str, index: int) -> bool:
    """True when the full stop at index closes an abbreviation or an initial."""
    token = _word_before(text, index)
    if not token:
        return False
    folded = token.casefold()
    if folded.strip(".’-") in _ABBREVIATIONS:
        return True
    if _DOTTED_ACRONYM.fullmatch(folded):
        return True
    return len(token) == 1 and token.isupper()


def _quotes_balanced(text: str) -> bool:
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
    index = 0
    closing: str | None = None
    length = len(text)
    while index < length:
        char = text[index]
        if track_quotes and closing is None and char in _QUOTE_OPENERS:
            closing = _QUOTE_OPENERS[char]
        elif track_quotes and closing is not None and char == closing:
            closing = None
            if index > 0 and text[index - 1] in ".!?" and _end_after_quote(text, index + 1):
                chunk = text[start : index + 1].strip()
                if chunk:
                    found.append(chunk)
                start = index + 1
        elif (
            closing is None and char in ".!?" and (index + 1 >= length or text[index + 1].isspace())
        ):
            if not (char == "." and _abbreviation_before(text, index)):
                chunk = text[start : index + 1].strip()
                if chunk:
                    found.append(chunk)
                start = index + 1
        index += 1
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


def fold_name(text: str) -> str:
    """Match a name when the only difference is an apostrophe or hyphen U+2010.

    The reference-list check uses this same folding. Printed text is unchanged.
    """
    return text.replace("’", "'").replace("‘", "'").replace("\u2010", "-")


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
_REF_HEADINGS = frozenset({"references", "reference list", "bibliography"})


def is_reference_heading(line: str) -> bool:
    """True when this line is a References, Reference list, or Bibliography heading."""
    name = line.strip().strip("#").strip().strip("*").strip().casefold()
    return name in _REF_HEADINGS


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


def family_name(author: str) -> str:
    """Family name used in the text. Initials after a comma stay off this label."""
    return norm_space(author.split(",", 1)[0])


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


def prepare_word_citations(
    essay_id: str, sources: list[Any], sections: list[Any]
) -> tuple[list[Any], list[Any]]:
    """Full CTR rows and matching in-text cites for the student Word file."""
    from essay_writer.validate import research_index

    allowed, _digests = research_index(load_state(essay_id))
    completed = complete_citation_sources(sources, allowed)
    prepared = without_surname_stub_lists(sections, completed)
    aligned: list[Any] = []
    for section in prepared:
        if not isinstance(section, dict):
            aligned.append(section)
            continue
        body = section.get("body")
        row = dict(section)
        if isinstance(body, str):
            row["body"] = body
        aligned.append(row)
    from essay_writer.citation_limits import withhold_body_cites

    return withhold_body_cites(essay_id, completed, aligned)


def _strip_counted_citations(text: str) -> str:
    """Mask source-marker citation spans when excluding in-text citations from word counts."""
    from essay_writer.writer_markers import mask_markers

    return mask_markers(text)


def count_words(text: str, *, exclude_citations: bool) -> int:
    if exclude_citations:
        text = _strip_counted_citations(text)
    return len(WORD.findall(text))


def reference_parts(source: dict[str, Any]) -> list[tuple[str, bool]]:
    """Harvard Referencing pieces for the first Word file and later saves.

    A missing locator stays blank. A surname stub is completed before this
    runs, from the gathered source, so the list is not a family name alone.
    """
    from essay_writer.cite_open import apply_opened_citation
    from essay_writer.reference_line import reference_parts

    return reference_parts(apply_opened_citation(source))


def reference_line(source: dict[str, Any]) -> str:
    return "".join(text for text, _italic in reference_parts(source)).strip()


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
