"""Deterministic title-case and sentence-case helpers with acronym and provenance protection."""

from __future__ import annotations

import re

from camp_cite.model import FieldProvenance, TitleCasing

_WORD_CHUNK = re.compile(r"(\s+)")
_HYPHEN_SPLIT = re.compile(r"([-\u2010\u2011\u2013\u2014/])")
_ROMAN_UPPER = re.compile(
    r"^(?:M{1,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
    r"|(?:CM|CD|DC{0,3}|C{1,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
    r"|(?:XC|XL|LX{0,3}|X{1,3})(?:IX|IV|V?I{0,3})"
    r"|(?:IX|IV|VI{0,3}|I{1,3}))$"
)
_KNOWN_ACRONYMS = frozenset(
    {
        "ACM",
        "ACS",
        "AI",
        "APA",
        "APS",
        "BBC",
        "BMJ",
        "CDC",
        "DNA",
        "EMBO",
        "EU",
        "FASEB",
        "FDA",
        "FEBS",
        "GDP",
        "HIV",
        "ICT",
        "IEEE",
        "IMF",
        "IPCC",
        "IT",
        "JAMA",
        "JMLR",
        "MLA",
        "MRI",
        "NASA",
        "NATO",
        "NEJM",
        "NHS",
        "NICE",
        "NIH",
        "OECD",
        "ONS",
        "PLOS",
        "PNAS",
        "RNA",
        "SIAM",
        "SPIE",
        "SSRN",
        "UK",
        "UN",
        "UNESCO",
        "UNICEF",
        "US",
        "USA",
        "WHO",
        "WTO",
    }
)
_MINOR_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "for",
        "if",
        "in",
        "nor",
        "of",
        "off",
        "on",
        "or",
        "per",
        "so",
        "the",
        "to",
        "up",
        "via",
        "yet",
    }
)
_SENTENCE_ABBREV_CORES = frozenset(
    {
        "al",
        "approx",
        "ca",
        "cf",
        "ch",
        "co",
        "corp",
        "dept",
        "dr",
        "ed",
        "edn",
        "eds",
        "eg",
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
        "no",
        "nos",
        "p",
        "para",
        "paras",
        "pp",
        "prof",
        "pt",
        "rev",
        "sec",
        "sr",
        "st",
        "univ",
        "vol",
        "vols",
        "vs",
    }
)
_ROMAN_PROPER_NAMES = frozenset(
    {
        "charles",
        "edward",
        "elizabeth",
        "george",
        "henry",
        "james",
        "king",
        "louis",
        "paul",
        "pope",
        "queen",
        "richard",
        "william",
    }
)
_ROMAN_LEAD_WORDS = _ROMAN_PROPER_NAMES | frozenset(
    {
        "war",
        "part",
        "type",
        "stage",
        "phase",
        "grade",
        "class",
        "chapter",
        "section",
        "volume",
        "vol",
        "world",
    }
)
_TITLE_CASE_MINOR = _MINOR_WORDS | frozenset(
    {
        "about",
        "across",
        "after",
        "against",
        "around",
        "before",
        "behind",
        "between",
        "beyond",
        "during",
        "from",
        "into",
        "onto",
        "over",
        "than",
        "that",
        "this",
        "through",
        "under",
        "until",
        "where",
        "while",
        "with",
        "within",
        "without",
    }
)
_OPENING_QUOTES = frozenset({'"', "\u201c", "'", "\u2018"})
_RANGE_DASHES = frozenset({"-", "\u2010", "\u2011", "\u2013", "\u2014"})
_LEAD_PUNCT = "([{\"'‘“"
_TRAIL_PUNCT = ")]}\"'’”,.;:!?"


def _is_single_upper_letter(core: str) -> bool:
    return len(core) == 1 and core.isalpha() and core.isupper()


def _single_letter_range_word_indices(chunks: list[str]) -> set[int]:
    """Identify word chunk indices of single-letter ranges like ``A to Z``."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 2):
        idx1, idx2, idx3 = word_pos[pos_i], word_pos[pos_i + 1], word_pos[pos_i + 2]
        _l1, c1, t1 = _split_affixes(chunks[idx1])
        _l2, c2, t2 = _split_affixes(chunks[idx2])
        _l3, c3, _t3 = _split_affixes(chunks[idx3])
        if (
            not t1
            and not t2
            and _is_single_upper_letter(c1)
            and c2.casefold() == "to"
            and _is_single_upper_letter(c3)
        ):
            protected.add(idx1)
            protected.add(idx3)
    return protected


def _dash_letter_range_sub_indices(subparts: list[str]) -> set[int]:
    """Identify hyphen/dash-split subpart indices of single-letter ranges like ``A-Z`` or ``A–Z``."""
    protected: set[int] = set()
    for si in range(len(subparts) - 2):
        if subparts[si + 1] not in _RANGE_DASHES:
            continue
        _l1, c1, _t1 = _split_affixes(subparts[si])
        _l2, c2, _t2 = _split_affixes(subparts[si + 2])
        if _is_single_upper_letter(c1) and _is_single_upper_letter(c2):
            protected.add(si)
            protected.add(si + 2)
    return protected


def _is_already_sentence_case(
    chunks: list[str],
    *,
    all_caps: bool,
    protected_indices: set[int],
    capitalize_after_colon: bool = True,
) -> bool:
    """True when ``chunks`` is already written in sentence case (has lowercase non-minor content words)."""
    if all_caps:
        return False
    lower_content = 0
    cap_next = True
    prev_core = ""
    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        _lead, word_core, trail = _split_affixes(chunk)
        if not cap_next and idx not in protected_indices:
            subparts = _HYPHEN_SPLIT.split(chunk)
            dash_protected = _dash_letter_range_sub_indices(subparts)
            first_sub = subparts[0] if subparts else chunk
            if 0 not in dash_protected:
                _sl, sub_core, _st = _split_affixes(first_sub)
                if (
                    len(sub_core) >= 2
                    and sub_core.casefold() not in _TITLE_CASE_MINOR
                    and not _is_protected_segment(
                        sub_core, prev_core=prev_core, all_caps_input=False
                    )
                ):
                    if sub_core[0].islower():
                        lower_content += 1
        if word_core:
            prev_core = word_core
        cap_next = _ends_sentence_clause(
            chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
        )
    return lower_content >= 1


def _is_roman_token(token: str) -> bool:
    _lead, core, _trail = _split_affixes(token)
    return bool(core) and _ROMAN_UPPER.fullmatch(core) is not None


def _protected_phrase_word_indices(chunks: list[str]) -> set[int]:
    """Identify word chunk indices belonging to proper Roman phrases (e.g. 'World War II', 'Henry VIII')."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    protected: set[int] = set()
    for pos_i, chunk_idx in enumerate(word_pos):
        if not _is_roman_token(chunks[chunk_idx]):
            continue
        if pos_i >= 1:
            prev_idx = word_pos[pos_i - 1]
            _l, prev_core, _t = _split_affixes(chunks[prev_idx])
            if prev_core and prev_core[0].isupper():
                prev_low = prev_core.casefold()
                if prev_low in _ROMAN_PROPER_NAMES:
                    protected.add(prev_idx)
                    if pos_i >= 2 and prev_low == "paul":
                        prev2_idx = word_pos[pos_i - 2]
                        _l2, prev2_core, _t2 = _split_affixes(chunks[prev2_idx])
                        if prev2_core.casefold() == "john":
                            protected.add(prev2_idx)
                elif prev_low == "war" and pos_i >= 2:
                    prev2_idx = word_pos[pos_i - 2]
                    _l2, prev2_core, _t2 = _split_affixes(chunks[prev2_idx])
                    if prev2_core.casefold() == "world" and prev2_core[0].isupper():
                        protected.add(prev2_idx)
                        protected.add(prev_idx)
    return protected


def _split_affixes(token: str) -> tuple[str, str, str]:
    start = 0
    end = len(token)
    while start < end and token[start] in _LEAD_PUNCT:
        start += 1
    while end > start and token[end - 1] in _TRAIL_PUNCT:
        end -= 1
    return token[:start], token[start:end], token[end:]


def _is_protected_segment(
    core: str,
    *,
    prev_core: str = "",
    all_caps_input: bool = False,
) -> bool:
    if not core:
        return False
    # Mixed-case or alphanumeric tokens: pH, iPhone, McDonald, COVID-19, 3D, CO2, mRNA
    if any(ch.isdigit() for ch in core):
        return True
    if any(ch.isupper() for ch in core[1:]) and any(ch.islower() for ch in core):
        return True
    # Single-letter pronoun "I"
    if core == "I":
        return True
    # Uppercase Roman numerals (II, III, IV, VIII, or single V/X/L/C/D/M after a Roman cue)
    if _ROMAN_UPPER.fullmatch(core) is not None:
        if len(core) >= 2 and core in {
            "II",
            "III",
            "IV",
            "VI",
            "VII",
            "VIII",
            "IX",
            "XI",
            "XII",
            "XIII",
            "XIV",
            "XV",
            "XVI",
            "XVII",
            "XVIII",
            "XIX",
            "XX",
        }:
            return True
        if prev_core.casefold() in _ROMAN_LEAD_WORDS:
            return True
    # Acronyms
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        if not all_caps_input:
            return True
        if core in _KNOWN_ACRONYMS:
            return True
        if len(letters) >= 3 and not any(ch in "AEIOUY" for ch in letters):
            return True
    return False


def _capitalize_segment(core: str) -> str:
    if not core:
        return core
    return core[0].upper() + core[1:].lower()


def _is_all_caps_title(title: str) -> bool:
    words = [w for w in re.findall(r"[A-Za-z]+", title) if len(w) >= 2]
    return len(words) >= 3 and all(w.isupper() for w in words)


def _should_skip_recasing(
    provenance: FieldProvenance | str | None,
    title_casing: TitleCasing | None,
    target: TitleCasing,
) -> bool:
    if provenance == FieldProvenance.PARSED_REFERENCE or provenance == "parsed_reference":
        return True
    if title_casing is not None and title_casing == target:
        return True
    return False


def _transform_segment_sentence(
    seg: str,
    *,
    capitalize: bool,
    prev_core: str,
    all_caps_input: bool,
    preserve_internal_caps: bool = False,
) -> str:
    lead, core, trail = _split_affixes(seg)
    if not core:
        return seg
    if _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps_input):
        return f"{lead}{core}{trail}"
    if capitalize:
        if preserve_internal_caps:
            updated = core if core[0].isupper() else (core[0].upper() + core[1:])
            return f"{lead}{updated}{trail}"
        return f"{lead}{_capitalize_segment(core)}{trail}"
    if preserve_internal_caps:
        return f"{lead}{core}{trail}"
    return f"{lead}{core.lower()}{trail}"


def _transform_segment_title(
    seg: str,
    *,
    force_cap: bool,
    prev_core: str,
    all_caps_input: bool,
    minor_words: frozenset[str],
) -> str:
    lead, core, trail = _split_affixes(seg)
    if not core:
        return seg
    if _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps_input):
        return f"{lead}{core}{trail}"
    lowered = core.lower()
    if force_cap or lowered not in minor_words:
        return f"{lead}{_capitalize_segment(core)}{trail}"
    return f"{lead}{lowered}{trail}"


def _ends_sentence_clause(
    chunk: str,
    word_core: str,
    trail: str,
    *,
    capitalize_after_colon: bool = True,
) -> bool:
    if chunk.endswith("\u2014"):
        return True
    if not trail:
        return False
    clause_marks = ":?!" if capitalize_after_colon else "?!"
    if any(ch in clause_marks for ch in trail):
        return True
    if "." in trail and ".." not in trail:
        if word_core.isdigit():
            return True
        if (
            len(word_core) >= 2
            and "." not in word_core
            and word_core.casefold() not in _SENTENCE_ABBREV_CORES
        ):
            return True
    return False


def to_sentence_case(
    title: str,
    *,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing | None = None,
    capitalize_after_colon: bool = True,
) -> str:
    """Convert a title to sentence case while protecting acronyms, mixed-case tokens, and Roman numerals.

    Preserves ``title`` unchanged when ``provenance`` is ``parsed_reference`` or
    ``title_casing`` is already ``"sentence"``.
    """
    if not title or _should_skip_recasing(provenance, title_casing, "sentence"):
        return title
    all_caps = _is_all_caps_title(title)
    chunks = _WORD_CHUNK.split(title)
    range_protected = _single_letter_range_word_indices(chunks)
    phrase_protected = (
        range_protected if all_caps else (_protected_phrase_word_indices(chunks) | range_protected)
    )
    already_sentence = _is_already_sentence_case(
        chunks,
        all_caps=all_caps,
        protected_indices=phrase_protected,
        capitalize_after_colon=capitalize_after_colon,
    )
    out: list[str] = []
    cap_next = True
    after_colon = False
    prev_core = ""

    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        if idx in phrase_protected:
            out.append(chunk)
            _l, word_core, trail = _split_affixes(chunk)
            if word_core:
                prev_core = word_core
            cap_next = _ends_sentence_clause(
                chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
            )
            after_colon = bool(trail) and ":" in trail
            continue
        subparts = _HYPHEN_SPLIT.split(chunk)
        dash_protected = _dash_letter_range_sub_indices(subparts)
        rebuilt: list[str] = []
        seg_cap = cap_next
        local_prev = prev_core
        for si, sub in enumerate(subparts):
            if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
                rebuilt.append(sub)
                if sub == "\u2014":
                    seg_cap = True
                continue
            lead_s, core_now, _t = _split_affixes(sub)
            if si in dash_protected:
                rebuilt.append(sub)
                if core_now:
                    local_prev = core_now
                    seg_cap = False
                continue
            if (
                si == 0
                and not already_sentence
                and not (after_colon and not capitalize_after_colon)
                and any(ch in _OPENING_QUOTES for ch in lead_s)
            ):
                seg_cap = True
            transformed = _transform_segment_sentence(
                sub,
                capitalize=seg_cap,
                prev_core=local_prev,
                all_caps_input=all_caps,
                preserve_internal_caps=already_sentence,
            )
            rebuilt.append(transformed)
            if core_now:
                local_prev = core_now
                seg_cap = False
        rendered = "".join(rebuilt)
        out.append(rendered)
        _l, word_core, trail = _split_affixes(chunk)
        if word_core:
            prev_core = word_core
        cap_next = _ends_sentence_clause(
            chunk, word_core, trail, capitalize_after_colon=capitalize_after_colon
        )
        after_colon = bool(trail) and ":" in trail
    return "".join(out)


def to_title_case(
    title: str,
    *,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing | None = None,
    minor_words: frozenset[str] = _MINOR_WORDS,
) -> str:
    """Convert a title to title case while protecting acronyms, mixed-case tokens, and Roman numerals.

    Preserves ``title`` unchanged when ``provenance`` is ``parsed_reference`` or
    ``title_casing`` is already ``"title"``.
    """
    if not title or _should_skip_recasing(provenance, title_casing, "title"):
        return title
    all_caps = _is_all_caps_title(title)
    chunks = _WORD_CHUNK.split(title)
    range_protected = _single_letter_range_word_indices(chunks)
    word_indices = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    if not word_indices:
        return title
    first_idx = word_indices[0]
    last_idx = word_indices[-1]

    out: list[str] = []
    cap_next = True
    prev_core = ""

    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            out.append(chunk)
            continue
        if idx in range_protected:
            out.append(chunk)
            _l, word_core, trail = _split_affixes(chunk)
            if word_core:
                prev_core = word_core
            cap_next = (bool(trail) and any(ch in ":?!" for ch in trail)) or chunk.endswith(
                "\u2014"
            )
            continue
        subparts = _HYPHEN_SPLIT.split(chunk)
        dash_protected = _dash_letter_range_sub_indices(subparts)
        sub_word_indices = [
            si for si, s in enumerate(subparts) if s and _HYPHEN_SPLIT.fullmatch(s) is None
        ]
        first_sub_idx = sub_word_indices[0] if sub_word_indices else -1
        last_sub_idx = sub_word_indices[-1] if sub_word_indices else -1
        rebuilt: list[str] = []
        local_prev = prev_core
        for si, sub in enumerate(subparts):
            if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
                rebuilt.append(sub)
                continue
            if si in dash_protected:
                rebuilt.append(sub)
                _l, core_now, _t = _split_affixes(sub)
                if core_now:
                    local_prev = core_now
                continue
            force_cap = (
                (idx == first_idx and si == first_sub_idx)
                or (idx == last_idx and si == last_sub_idx)
                or (cap_next and si == first_sub_idx)
            )
            transformed = _transform_segment_title(
                sub,
                force_cap=force_cap,
                prev_core=local_prev,
                all_caps_input=all_caps,
                minor_words=minor_words,
            )
            rebuilt.append(transformed)
            _l, core_now, _t = _split_affixes(sub)
            if core_now:
                local_prev = core_now
        rendered = "".join(rebuilt)
        out.append(rendered)
        _l, word_core, trail = _split_affixes(chunk)
        if word_core:
            prev_core = word_core
        cap_next = (bool(trail) and any(ch in ":?!" for ch in trail)) or chunk.endswith("\u2014")
    return "".join(out)


def format_title(
    title: str,
    *,
    target_casing: TitleCasing = "raw",
    current_casing: TitleCasing = "raw",
    provenance: FieldProvenance | str | None = None,
    capitalize_after_colon: bool = True,
) -> str:
    """Apply requested title casing only when safe (never re-cases ``parsed_reference``)."""
    if not title or target_casing == "raw":
        return title
    if provenance == FieldProvenance.PARSED_REFERENCE or provenance == "parsed_reference":
        return title
    if current_casing == target_casing:
        return title
    if target_casing == "sentence":
        return to_sentence_case(
            title,
            provenance=provenance,
            title_casing=current_casing,
            capitalize_after_colon=capitalize_after_colon,
        )
    return to_title_case(title, provenance=provenance, title_casing=current_casing)
