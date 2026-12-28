"""Single-source-of-truth personal name, particle, suffix, organisation, and sort helpers."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

__all__ = [
    "AUTHOR_PARTICLES",
    "ET_AL_TAIL",
    "GENERATIONAL_SUFFIXES",
    "KNOWN_ORGANISATIONS",
    "ROMAN_SUFFIXES",
    "author_year_present",
    "family_name",
    "fold_name",
    "fold_sort_text",
    "is_all_caps_surname_word",
    "is_capitalized_surname_particle",
    "is_generational_suffix",
    "is_initial_token",
    "is_initials_only",
    "is_organisation_name",
    "is_personal_given_token",
    "is_surname_particle",
    "normalize_surname_case",
    "split_given_suffix",
    "split_natural_person",
    "split_natural_person_parts",
    "split_trailing_editor_paren",
    "strip_accents",
    "strip_trailing_editor_paren",
    "surname",
    "surname_start_index",
    "title_caps_surname_word",
]

_QUALIFIER_INNER = re.compile(r"^\s*+(?:[Ee][Dd][Ss]?\.?|(?-i:[A-Z][A-Z0-9&.\-]{1,15}))\s*+$")
_TRAILING_ED_PAREN = re.compile(r"\(\s*+eds?\.?\s*+\)$", re.IGNORECASE)
_INITIAL_SPLIT = re.compile(r"[.\-\u2010\u2011\u2012\u2013]+")
_SURNAME_PART_SPLIT = re.compile(r"([-\u2010\u2011\u2012\u2013'’])")
_SURNAME_WORD = re.compile(r"^[^\W\d_]+(?:[-\u2010\u2011\u2012\u2013'’][^\W\d_]+)*$")

ROMAN_SUFFIXES = frozenset({"II", "III", "IV", "VI", "VII", "VIII"})
GENERATIONAL_SUFFIXES = ROMAN_SUFFIXES | frozenset({"Jr", "Jr.", "Sr", "Sr."})
ET_AL_TAIL = re.compile(
    r"(?:,\s*+|(?<!\s)\s++)(?:et\.?\s++al\.?|and\s++others)\s*+$",
    re.IGNORECASE,
)
AUTHOR_PARTICLES = frozenset(
    {
        "af",
        "av",
        "bin",
        "da",
        "das",
        "de",
        "del",
        "della",
        "den",
        "der",
        "des",
        "di",
        "dos",
        "du",
        "ibn",
        "la",
        "las",
        "le",
        "los",
        "op",
        "te",
        "ten",
        "ter",
        "van",
        "vom",
        "von",
        "zu",
        "zum",
        "zur",
    }
)

_CHAR_TRANSLIT = str.maketrans(
    {
        "ø": "o",
        "Ø": "O",
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "ı": "i",
        "İ": "I",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "TH",
        "ß": "ss",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "\u2019": "'",
        "\u2018": "'",
        "\u2010": "-",
    }
)

_AUTHOR_HEADER_CONNECTORS = AUTHOR_PARTICLES | frozenset(
    {"and", "et", "al", "others", "of", "the", "for", "in", "on", "to", "by"}
)

KNOWN_ORGANISATIONS = frozenset(
    {
        "amnesty international",
        "chatham house",
        "world bank",
        "the world bank",
        "world bank group",
        "united nations",
        "european union",
        "european commission",
        "european parliament",
        "king's fund",
        "the king's fund",
        "nuffield trust",
        "save the children",
        "world health organization",
        "world health organisation",
        "international monetary fund",
        "intergovernmental panel on climate change",
        "world meteorological organization",
        "world meteorological organisation",
        "world trade organization",
        "world trade organisation",
        "food and agriculture organization",
        "international energy agency",
        "international labour organization",
        "international labour organisation",
        "organisation for economic co-operation and development",
        "organization for economic cooperation and development",
        "procter & gamble",
    }
)
_ORG_WORDS = frozenset(
    {
        "academy",
        "academies",
        "administration",
        "agency",
        "alliance",
        "assembly",
        "association",
        "authority",
        "bureau",
        "cabinet",
        "center",
        "centers",
        "centre",
        "centres",
        "chancellor",
        "chancery",
        "coalition",
        "collaborative",
        "collective",
        "commission",
        "committee",
        "confederation",
        "congress",
        "conservancy",
        "consortium",
        "constabulary",
        "consulate",
        "co-operative",
        "cooperative",
        "corporation",
        "council",
        "customs",
        "department",
        "directorate",
        "embassy",
        "exchequer",
        "executive",
        "federation",
        "forum",
        "foundation",
        "government",
        "health",
        "hospital",
        "inspectorate",
        "institute",
        "institution",
        "judiciary",
        "laboratories",
        "laboratory",
        "legislature",
        "library",
        "ministry",
        "municipal",
        "municipality",
        "museum",
        "network",
        "observatory",
        "office",
        "ombudsman",
        "organisation",
        "organization",
        "panel",
        "parliament",
        "partnership",
        "police",
        "presidency",
        "program",
        "programme",
        "registrar",
        "registry",
        "regulator",
        "revenue",
        "secretariat",
        "senate",
        "society",
        "syndicate",
        "taskforce",
        "treasury",
        "tribunal",
        "university",
    }
)
_SINGLE_ORG_WORDS = frozenset({"eurostat", "europol", "government", "interpol", "parliament"})
_ORG_ACRONYMS = frozenset(
    {
        "BBC",
        "BMA",
        "BSI",
        "CDC",
        "CMA",
        "CQC",
        "DEFRA",
        "DHSC",
        "DWP",
        "EPA",
        "EU",
        "FAO",
        "FCA",
        "FCDO",
        "FDA",
        "GLA",
        "GMC",
        "HMRC",
        "HSE",
        "ICO",
        "IEC",
        "IEEE",
        "IETF",
        "ILO",
        "IMF",
        "IPCC",
        "ISO",
        "MHRA",
        "NAO",
        "NASA",
        "NATO",
        "NHS",
        "NICE",
        "NIH",
        "NIHR",
        "NMC",
        "OBR",
        "OECD",
        "ONS",
        "PHE",
        "SRA",
        "TFL",
        "UKHSA",
        "UKRI",
        "UN",
        "UNDP",
        "UNEP",
        "UNESCO",
        "UNHCR",
        "UNICEF",
        "WHO",
        "WMO",
        "WTO",
    }
)
_ORG_PREFIX_ACRONYMS = _ORG_ACRONYMS | frozenset({"HM", "H.M.", "UK", "U.K.", "U.N.", "US", "U.S."})
_UK_REGULATOR_RE = re.compile(r"^Of(?:[cgqstw][a-z]{1,6}|rail|S)$")
_ACRO_HYPHEN_RE = re.compile(r"^[A-Z]{2,5}-[A-Z][a-z][A-Za-z-]*$")
_PREFIX_ACRO_RE = re.compile(r"^(?:(?:UK|HM)[A-Z]{2,}|UN[BCDFGHJKLMNPQRSTVWXZ][A-Z]+)$")
_BANK_QUALIFIERS = frozenset(
    {
        "african",
        "asian",
        "central",
        "commercial",
        "development",
        "european",
        "federal",
        "inter-american",
        "international",
        "investment",
        "national",
        "reserve",
        "royal",
        "savings",
        "world",
    }
)
_COURT_QUALIFIERS = frozenset(
    {
        "administrative",
        "appeals",
        "appellate",
        "bankruptcy",
        "circuit",
        "constitutional",
        "county",
        "criminal",
        "crown",
        "district",
        "employment",
        "european",
        "family",
        "federal",
        "high",
        "international",
        "magistrates",
        "probate",
        "supreme",
        "tax",
        "uk",
    }
)
_SERVICE_QUALIFIERS = frozenset(
    {
        "ambulance",
        "border",
        "civil",
        "coastguard",
        "correctional",
        "crown",
        "diplomatic",
        "emergency",
        "employment",
        "fire",
        "foreign",
        "forest",
        "health",
        "immigration",
        "information",
        "internal",
        "meteorological",
        "national",
        "park",
        "postal",
        "prison",
        "probation",
        "prosecution",
        "public",
        "research",
        "revenue",
        "security",
        "social",
        "statistical",
        "weather",
        "wildlife",
    }
)
_BOARD_QUALIFIERS = frozenset(
    {
        "advisory",
        "audit",
        "aviation",
        "economic",
        "editorial",
        "education",
        "energy",
        "environment",
        "ethics",
        "executive",
        "federal",
        "financial",
        "governing",
        "health",
        "housing",
        "labor",
        "labour",
        "medical",
        "national",
        "nursing",
        "parole",
        "planning",
        "policy",
        "regulators",
        "regulatory",
        "review",
        "safety",
        "school",
        "standards",
        "transport",
        "water",
    }
)
_FUND_QUALIFIERS = frozenset(
    {
        "charitable",
        "climate",
        "development",
        "emergency",
        "european",
        "global",
        "international",
        "monetary",
        "national",
        "pension",
        "public",
        "research",
        "sovereign",
        "trust",
        "united",
    }
)
_SURVEY_QUALIFIERS = frozenset(
    {"british", "geological", "national", "ordnance", "public", "social", "statistical", "us"}
)
_TRUST_QUALIFIERS = frozenset(
    {
        "charitable",
        "civic",
        "conservation",
        "education",
        "foundation",
        "health",
        "hospital",
        "housing",
        "national",
        "nhs",
        "nuffield",
        "wellcome",
        "wildlife",
        "woodland",
    }
)
_UNION_QUALIFIERS = frozenset(
    {
        "african",
        "civil",
        "credit",
        "european",
        "international",
        "national",
        "postal",
        "student",
        "students",
        "trade",
        "workers",
    }
)
_OF_HEADWORDS = frozenset(
    {
        "bank",
        "board",
        "chamber",
        "chambers",
        "church",
        "city",
        "college",
        "company",
        "conference",
        "convention",
        "county",
        "court",
        "faculty",
        "fellows",
        "fellowship",
        "friends",
        "guild",
        "house",
        "houses",
        "kingdom",
        "league",
        "order",
        "principality",
        "province",
        "republic",
        "school",
        "secretary",
        "state",
        "states",
        "synod",
        "trust",
        "union",
    }
)
_CORP_SUFFIXES = frozenset({"corp", "gmbh", "inc", "llc", "llp", "ltd", "plc", "pty"})
_FIRM_CONJUNCTION_SUFFIXES = frozenset({"associates", "co", "company", "partners", "sons"})


def fold_name(text: str) -> str:
    """Match a name when the only difference is an apostrophe or hyphen U+2010."""
    return text.replace("\u2019", "'").replace("\u2018", "'").replace("\u2010", "-")


def strip_accents(value: str) -> str:
    """Transliterate non-decomposing Latin letters and strip combining diacritics."""
    decomposed = unicodedata.normalize("NFKD", value.translate(_CHAR_TRANSLIT))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def fold_sort_text(value: str) -> str:
    """Fold diacritics, transliterate non-decomposing Latin letters, and casefold for A-Z sorting."""
    return strip_accents(value).casefold()


def split_trailing_editor_paren(value: str) -> tuple[str, str]:
    """Split trailing ``(ed.)`` / ``(eds)`` / ``(eds.)`` qualifiers off an author string.

    Returns ``(head, suffix)`` where ``suffix`` preserves the matched qualifier(s)
    prefixed by a single space (empty when none are present).
    """
    stripped = value.strip()
    if not stripped.endswith(")"):
        return (stripped, "")
    tail_parts: list[str] = []
    cur = stripped
    while cur.endswith(")"):
        match = _TRAILING_ED_PAREN.search(cur)
        if match is None:
            break
        tail_parts.append(match.group(0))
        cur = cur[: match.start()].rstrip()
    if not tail_parts:
        return (stripped, "")
    tail_parts.reverse()
    return (cur, " " + " ".join(tail_parts))


def strip_trailing_editor_paren(value: str) -> str:
    """Strip trailing ``(ed.)`` / ``(eds)`` / ``(eds.)`` qualifiers from an author string."""
    head, _suffix = split_trailing_editor_paren(value)
    return head


def is_initial_token(token: str) -> bool:
    """True when ``token`` is a single uppercase initial or dotted initials (e.g. ``J.``, ``J.A.``)."""
    if not token:
        return False
    if "." not in token:
        return len(token) == 1 and token.isalpha() and token.isupper()
    if not token.endswith("."):
        return False
    pieces = [piece for piece in _INITIAL_SPLIT.split(token) if piece]
    return bool(pieces) and all(
        len(piece) == 1 and piece.isalpha() and piece.isupper() for piece in pieces
    )


def is_initials_only(value: str) -> bool:
    """True when every whitespace-delimited token in ``value`` is an initial token."""
    words = value.split()
    return bool(words) and all(is_initial_token(word) for word in words)


def is_surname_particle(word: str) -> bool:
    """True when ``word`` is a lowercase surname particle (e.g. ``van``, ``de``)."""
    bare = word.rstrip(".")
    return bare == bare.casefold() and bare.casefold() in AUTHOR_PARTICLES


def is_capitalized_surname_particle(word: str) -> bool:
    """True when ``word`` is a Title-Case surname particle (e.g. ``Van``, ``De``, ``Von``)."""
    bare = word.rstrip(".")
    return (
        len(bare) >= 2
        and bare[0].isupper()
        and bare[1:].islower()
        and bare.casefold() in AUTHOR_PARTICLES
    )


def surname_start_index(words: Sequence[str], *, has_leading_given: bool = False) -> int:
    """Start index of the family name (including lowercase or interior capitalized particles)."""
    if not words:
        return 0
    start = len(words) - 1
    while start > 0:
        prev = words[start - 1]
        if is_surname_particle(prev):
            start -= 1
            continue
        if is_capitalized_surname_particle(prev) and (
            start > 1
            or has_leading_given
            or is_surname_particle(words[start])
            or is_capitalized_surname_particle(words[start])
        ):
            start -= 1
            continue
        if prev == "St." and (start > 1 or has_leading_given):
            start -= 1
            continue
        break
    return start


def is_generational_suffix(token: str) -> bool:
    """True when ``token`` is a personal generational suffix (e.g. ``Jr.``, ``Sr.``, ``III``)."""
    return token.strip() in GENERATIONAL_SUFFIXES


def split_given_suffix(value: str) -> tuple[str, str]:
    """Split a trailing generational suffix off a given-name/initials segment."""
    words = value.strip().split()
    if len(words) >= 2 and is_generational_suffix(words[-1]):
        return " ".join(words[:-1]).rstrip(",").strip(), words[-1]
    return value.strip(), ""


def is_personal_given_token(token: str) -> bool:
    """True when ``token`` looks like a personal given name or initial."""
    if not token or any(ch.isdigit() or ch in "()[]" for ch in token):
        return False
    if is_initial_token(token):
        return True
    return any(ch.islower() for ch in token)


def _lower_surname_tail(value: str) -> str:
    return value.replace("\u0130", "i").lower().replace("i\u0307", "i")


def is_all_caps_surname_word(word: str) -> bool:
    """True when ``word`` is an ALL-CAPS personal surname token (excluding Roman suffixes)."""
    if not word or word in ROMAN_SUFFIXES or _SURNAME_WORD.fullmatch(word) is None:
        return False
    letters = [ch for ch in word if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


def title_caps_surname_word(word: str) -> str:
    """Convert an ALL-CAPS surname token into title case across hyphens and apostrophes."""
    parts = _SURNAME_PART_SPLIT.split(word)
    rendered = [
        part
        if not part or _SURNAME_PART_SPLIT.fullmatch(part) is not None
        else part[0] + _lower_surname_tail(part[1:])
        for part in parts
    ]
    return "".join(rendered)


def normalize_surname_case(value: str) -> str:
    """Normalize ALL-CAPS personal surname tokens into standard title case."""
    words = value.split()
    if not words:
        return value
    changed = False
    out: list[str] = []
    for word in words:
        if is_all_caps_surname_word(word):
            out.append(title_caps_surname_word(word))
            changed = True
        else:
            out.append(word)
    return " ".join(out) if changed else value


def family_name(author: str) -> str:
    """The text before a comma, with the spacing collapsed."""
    return re.sub(r"\s+", " ", author.split(",", 1)[0]).strip()


def surname(author: str) -> str:
    """The last word of the family name. A blank author is blank."""
    if not author:
        return ""
    cleaned = ET_AL_TAIL.sub("", author.strip()).strip()
    if not cleaned:
        return ""
    family = family_name(cleaned)
    if not family:
        return ""
    words = family.split()
    while len(words) > 1 and is_generational_suffix(words[-1]):
        words.pop()
    return words[-1]


def _is_author_header_span(span: str) -> bool:
    """True when ``span`` holds only author/org header tokens between family and a qualifier."""
    if any(ch in span for ch in "!?;:"):
        return False
    if span.lstrip().startswith("."):
        return False
    for raw in span.split():
        cleaned = raw.strip(".,'\"-&/")
        if not cleaned:
            continue
        if cleaned.casefold() in _AUTHOR_HEADER_CONNECTORS:
            continue
        if cleaned[0].isupper():
            continue
        return False
    return True


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _ends_with_family_paren(text: str, low: int, high: int, folded_family_cf: str) -> bool:
    pos = high
    while pos > low and text[pos - 1] in " \t\r\n,.;:":
        pos -= 1
    needed = len(folded_family_cf)
    if pos - low < needed:
        return False
    start = pos - needed
    if text[start:pos].casefold() != folded_family_cf:
        return False
    return start == 0 or not _is_word_char(text[start - 1])


def _rightmost_header_barrier(segment: str) -> int:
    """Return index past the rightmost token/char that cannot appear in an author header span."""
    barrier = -1
    for idx, ch in enumerate(segment):
        if ch in "!?;:":
            barrier = idx + 1
    for tok_match in re.finditer(r"\S+", segment):
        cleaned = tok_match.group(0).strip(".,'\"-&/")
        if not cleaned:
            continue
        if cleaned.casefold() in _AUTHOR_HEADER_CONNECTORS or cleaned[0].isupper():
            continue
        barrier = max(barrier, tok_match.end())
    return barrier


def _strip_one_trailing_qualifier(text: str, low: int, high: int) -> int | None:
    """Strip one trailing ``(ed.)`` / ``(eds)`` / ``(ACRONYM)`` before ``high`` in O(1)."""
    pos = high
    while pos > low and text[pos - 1] in " \t\r\n,.;:":
        pos -= 1
    if pos <= low or text[pos - 1] != ")":
        return None
    open_pos = text.rfind("(", low, pos - 1)
    if open_pos < low:
        return None
    if _QUALIFIER_INNER.fullmatch(text[open_pos + 1 : pos - 1]) is None:
        return None
    return open_pos


def author_year_present(body: str, family: str, year: str) -> bool:
    """True when the year is the first bracket after that family name."""
    if not family or not year:
        return False
    folded_body = fold_name(body)
    folded_family = fold_name(family).strip()
    if not folded_family:
        return False

    year_re = re.compile(rf"\(\s*+{re.escape(year)}\s*+[a-z]?\s*+\)", re.IGNORECASE)
    if folded_family.endswith(")"):
        folded_family_cf = folded_family.casefold()
        prev_end = 0
        for match in year_re.finditer(folded_body):
            cur_end = match.start()
            if _ends_with_family_paren(folded_body, prev_end, cur_end, folded_family_cf):
                return True
            while cur_end > prev_end:
                nxt = _strip_one_trailing_qualifier(folded_body, prev_end, cur_end)
                if nxt is None:
                    break
                cur_end = nxt
                if _ends_with_family_paren(folded_body, prev_end, cur_end, folded_family_cf):
                    return True
            prev_end = match.end()
        return False

    family_re = re.compile(rf"\b{re.escape(folded_family)}\b", re.IGNORECASE)
    prev_end = 0
    for match in year_re.finditer(folded_body):
        year_start = match.start()
        line_start = folded_body.rfind("\n", prev_end, year_start) + 1
        if line_start < prev_end:
            line_start = prev_end
        line_prefix = folded_body[line_start:year_start]
        paren_barrier = max(line_prefix.rfind("("), line_prefix.rfind(")"))
        tail = line_prefix[paren_barrier + 1 :]
        if family_re.search(tail) is not None:
            return True

        # Strip one or more trailing author qualifiers backwards in strictly linear time.
        cur_end = year_start
        stripped_any = False
        while cur_end > prev_end:
            nxt = _strip_one_trailing_qualifier(folded_body, prev_end, cur_end)
            if nxt is None:
                break
            cur_end = nxt
            stripped_any = True
        if stripped_any:
            q_line_start = folded_body.rfind("\n", prev_end, cur_end) + 1
            if q_line_start < prev_end:
                q_line_start = prev_end
            q_prefix = folded_body[q_line_start:cur_end]
            q_barrier = max(q_prefix.rfind("("), q_prefix.rfind(")"))
            segment = q_prefix[q_barrier + 1 :]
            if segment:
                min_valid_end = _rightmost_header_barrier(segment)
                for fam_match in family_re.finditer(segment):
                    if fam_match.end() >= min_valid_end and _is_author_header_span(
                        segment[fam_match.end() :]
                    ):
                        return True
        prev_end = match.end()
    return False


def _is_org_acronym_token(token: str) -> bool:
    bare = token.strip(".,;:()[]{}\"'")
    if not bare or not bare.isascii() or "'" in bare or bare in ROMAN_SUFFIXES:
        return False
    if bare in _ORG_ACRONYMS:
        return True
    if _ACRO_HYPHEN_RE.fullmatch(bare) is not None:
        return True
    if _PREFIX_ACRO_RE.fullmatch(bare) is not None:
        return True
    letters = [ch for ch in bare if ch.isalpha()]
    if len(letters) >= 3 and bare.isupper() and not any(ch in "AEIOUY" for ch in letters):
        return True
    return bare.isupper() and len(letters) >= 1 and any(ch.isdigit() or ch == "&" for ch in bare)


def _has_multiword_org_cue(raw_tokens: list[str], words: list[str]) -> bool:
    if len(words) < 2:
        return False
    if words[0] == "the":
        return True
    head_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
    if head_raw in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(head_raw):
        return True
    alpha_tokens = [
        tok.strip(".,;:()[]{}\"'") for tok in raw_tokens if any(c.isalpha() for c in tok)
    ]
    if (
        len(alpha_tokens) >= 2
        and all(tok.isascii() and tok.isupper() for tok in alpha_tokens)
        and not any(is_initial_token(tok) for tok in raw_tokens)
        and any(tok in _ORG_PREFIX_ACRONYMS or _is_org_acronym_token(tok) for tok in alpha_tokens)
    ):
        return True
    if any(word in _ORG_WORDS for word in words):
        return True
    if any(word in _CORP_SUFFIXES for word in words[1:]):
        return True
    if len(words) >= 3 and words[-1] in _FIRM_CONJUNCTION_SUFFIXES and words[-2] == "and":
        return True
    if len(raw_tokens) >= 3 and raw_tokens[-2] == "&" and words[-1] in _FIRM_CONJUNCTION_SUFFIXES:
        return True
    if len(words) >= 3 and "for" in words[1:-1]:
        return True
    for idx, word in enumerate(words[:-1]):
        if word in _OF_HEADWORDS and words[idx + 1] == "of":
            return True
    qualifier_pairs = (
        ("bank", _BANK_QUALIFIERS),
        ("court", _COURT_QUALIFIERS),
        ("service", _SERVICE_QUALIFIERS),
        ("board", _BOARD_QUALIFIERS),
        ("fund", _FUND_QUALIFIERS),
        ("survey", _SURVEY_QUALIFIERS),
        ("trust", _TRUST_QUALIFIERS),
        ("union", _UNION_QUALIFIERS),
    )
    for headword, qualifiers in qualifier_pairs:
        for idx, word in enumerate(words):
            if word == headword and idx > 0 and any(q in qualifiers for q in words[:idx]):
                return True
    return False


def is_organisation_name(value: str) -> bool:
    """True when an author string names a corporate or institutional body."""
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned or ";" in cleaned:
        return False
    folded = fold_name(cleaned).casefold()
    if folded in KNOWN_ORGANISATIONS:
        return True
    if "," in cleaned:
        parts = [part.strip() for part in cleaned.split(",") if part.strip()]
        if len(parts) == 3 and is_generational_suffix(parts[2]):
            parts = parts[:2]
        if len(parts) == 2:
            given_core, _suffix = split_given_suffix(parts[1])
            after_tokens = given_core.split()
            after_words = [
                re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", tok).casefold() for tok in after_tokens
            ]
            is_firm_tail = (
                len(after_words) >= 3
                and after_words[-1] in _FIRM_CONJUNCTION_SUFFIXES
                and (after_words[-2] == "and" or after_tokens[-2] == "&")
            )
            if not is_firm_tail and (
                is_initials_only(given_core)
                or (
                    after_tokens
                    and all(is_personal_given_token(tok) for tok in after_tokens)
                    and not is_organisation_name(parts[0])
                )
            ):
                return False
    raw_tokens = cleaned.split()
    words = [re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", token).casefold() for token in raw_tokens]
    words = [w for w in words if w]
    if not words:
        return False
    if len(words) == 1:
        bare_raw = raw_tokens[0].strip(".,;:()[]{}\"'")
        return (
            words[0] in _SINGLE_ORG_WORDS
            or _UK_REGULATOR_RE.fullmatch(bare_raw) is not None
            or _is_org_acronym_token(bare_raw)
        )
    return _has_multiword_org_cue(raw_tokens, words)


def split_natural_person_parts(value: str) -> tuple[str, str, str] | None:
    """Split a given-name-first personal name into ``(family, given, suffix)``, or ``None``.

    Returns ``None`` for single-word names, initials-only labels, organisations,
    and all-caps acronyms (such as ``UK DEFRA`` or ``IPCC WGI``).
    """
    cleaned = value.strip()
    if not cleaned or "," in cleaned or ";" in cleaned or is_organisation_name(cleaned):
        return None
    words = cleaned.split()
    if len(words) < 2 or all(is_initial_token(word) for word in words):
        return None
    suffix = ""
    core_words = words
    if len(words) >= 3 and is_generational_suffix(words[-1]):
        suffix = words[-1]
        core_words = words[:-1]
    if len(core_words) < 2 or all(is_initial_token(word) for word in core_words):
        return None
    if any(word.casefold() in {"and", "&"} for word in core_words):
        return None
    start = surname_start_index(core_words)
    if start <= 0:
        return None
    given_words = core_words[:start]
    family_words = core_words[start:]
    if not all(is_personal_given_token(word) for word in given_words):
        return None
    if any(ch.isdigit() or ch in "()[]" for word in family_words for ch in word):
        return None
    if family_words[-1].endswith("."):
        return None
    if all(is_initial_token(word) for word in family_words) or is_generational_suffix(
        family_words[-1]
    ):
        return None
    return " ".join(family_words), " ".join(given_words), suffix


def split_natural_person(value: str) -> tuple[str, str] | None:
    """Split a given-name-first personal name into ``(family, given)``, or ``None``."""
    parts = split_natural_person_parts(value)
    if parts is None:
        return None
    family, given, _suffix = parts
    return family, given
