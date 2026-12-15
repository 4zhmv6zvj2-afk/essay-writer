"""Pure, zero-I/O deterministic mechanical consistency audit & trim verification.

Checks prose outside direct quotations and citation markers for:
1. Mixed UK/US academic spelling (``consistency-spelling-mixed``).
2. Inconsistent hyphenation of two-word compounds (``consistency-hyphenation-mixed``).
3. Undefined uppercase acronyms (``consistency-undefined-acronym``).

Also provides ``check_citation_safe_trim`` to verify that word-limit trimming
preserves every ``@S#`` citation anchor and every direct quotation verbatim.

All manuscript checks emit ``severity="advisory"`` findings only (never blockers).
All regexes are linear-time and ReDoS-safe.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any, Final

from essay_writer.domain.ir import GateFinding, ManuscriptIR
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    normalize_quote_text,
    strip_citation_markers,
)

# Canonical word counter matching citations/textutil.py (kept local so domain/ stays zero-sibling-import).
_COUNT_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_ALPHA_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+")

# Hyphenated two-word compound (strictly bounded lengths, linear scan, no backtracking).
_HYPHEN_COMPOUND_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z][a-z]{1,19})-([a-z]{2,20})(?![A-Za-z0-9-])"
)
# Adjacent prose word token for linear open-compound pairing (only matches when separated by spaces).
_SPACE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z][a-z]{1,19})(?![A-Za-z0-9-])"
)
_HORIZONTAL_SPACES_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]+$")

# Acronym tokens: uppercase 2-6 letters with optional plural/possessive suffix, outside alphanumeric/marker runs.
_HAS_TWO_UPPER_RE: Final[re.Pattern[str]] = re.compile(r"[A-Z]{2}")
_ACRONYM_DEF_GATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*(?:(?:hereafter|or|also|abbreviated)\s+)?[A-Z]{2}|[A-Z]{2,6}s?\s*\(\s*[A-Za-z]"
)
_ACRONYM_USE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})(?:'s|’s|s)?(?![A-Za-z0-9])"
)
# Pattern A: "Full Name (ACRONYM)" or "Full Name (hereafter ACRONYM)" or "Full Name (ACRONYM, ...)".
# Disjoint character classes and bounded repetition keep matching strictly linear.
_ACRONYM_DEF_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z'’]{1,29}(?:[\s-]+[A-Za-z][A-Za-z'’]{0,29}){1,7}"
    r"\s+\(\s*(?:(?:hereafter|or|also|abbreviated)\s+)?([A-Z]{2,6})s?(?:\s*[,;][^)\n]{0,80})?\s*\)"
)
# Pattern B: "ACRONYM (Full Name)".
_ACRONYM_DEF_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9@])([A-Z]{2,6})s?\s*\(\s*([A-Za-z][A-Za-z'’]{1,29}(?:[\s-]+[A-Za-z][A-Za-z'’]{0,29}){1,7})\s*\)"
)
_NON_DEF_PARENS_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:see|cf|eg|ie|compare|adapted|cited|quoted|source)\b",
    re.IGNORECASE,
)
# Valid 2-6 character uppercase Roman numerals (e.g., II, III, IV, VI, VIII, XII, XIV, XX).
_ROMAN_NUMERAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?=[IVXLCDM]{2,6}$)M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$"
)

# Curated unambiguous academic UK / US spelling pairs (excludes UK noun/verb homophones like
# licence/license and shared plural nouns like analyses).
_UK_US_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    # analyse / analyze (note: "analyses" is standard US plural of "analysis", so not UK-only)
    ("analyse", "analyze"),
    ("analysed", "analyzed"),
    ("analysing", "analyzing"),
    ("analyser", "analyzer"),
    ("analysers", "analyzers"),
    # organisation / organization
    ("organisation", "organization"),
    ("organisations", "organizations"),
    ("organisational", "organizational"),
    ("organise", "organize"),
    ("organises", "organizes"),
    ("organised", "organized"),
    ("organising", "organizing"),
    ("organiser", "organizer"),
    ("organisers", "organizers"),
    # behaviour / behavior
    ("behaviour", "behavior"),
    ("behaviours", "behaviors"),
    ("behavioural", "behavioral"),
    # colour / color
    ("colour", "color"),
    ("colours", "colors"),
    ("coloured", "colored"),
    ("colouring", "coloring"),
    # favour / favor
    ("favour", "favor"),
    ("favours", "favors"),
    ("favoured", "favored"),
    ("favouring", "favoring"),
    ("favourable", "favorable"),
    ("unfavourable", "unfavorable"),
    # labour / labor
    ("labour", "labor"),
    ("labours", "labors"),
    ("laboured", "labored"),
    ("labouring", "laboring"),
    # centre / center
    ("centre", "center"),
    ("centres", "centers"),
    ("centred", "centered"),
    ("centring", "centering"),
    # defence / defense
    ("defence", "defense"),
    ("defences", "defenses"),
    # programme / program
    ("programme", "program"),
    ("programmes", "programs"),
    # modelling / modeling
    ("modelling", "modeling"),
    ("modelled", "modeled"),
    ("modeller", "modeler"),
    ("modellers", "modelers"),
    # labelling / labeling
    ("labelling", "labeling"),
    ("labelled", "labeled"),
    # focussed / focused
    ("focussed", "focused"),
    ("focussing", "focusing"),
    # recognise / recognize
    ("recognise", "recognize"),
    ("recognises", "recognizes"),
    ("recognised", "recognized"),
    ("recognising", "recognizing"),
    ("recognisable", "recognizable"),
    # emphasise / emphasize
    ("emphasise", "emphasize"),
    ("emphasises", "emphasizes"),
    ("emphasised", "emphasized"),
    ("emphasising", "emphasizing"),
    # prioritise / prioritize
    ("prioritise", "prioritize"),
    ("prioritises", "prioritizes"),
    ("prioritised", "prioritized"),
    ("prioritising", "prioritizing"),
    ("prioritisation", "prioritization"),
    # criticise / criticize
    ("criticise", "criticize"),
    ("criticises", "criticizes"),
    ("criticised", "criticized"),
    ("criticising", "criticizing"),
    # optimise / optimize
    ("optimise", "optimize"),
    ("optimises", "optimizes"),
    ("optimised", "optimized"),
    ("optimising", "optimizing"),
    ("optimisation", "optimization"),
    # summarise / summarize
    ("summarise", "summarize"),
    ("summarises", "summarizes"),
    ("summarised", "summarized"),
    ("summarising", "summarizing"),
    # characterise / characterize
    ("characterise", "characterize"),
    ("characterises", "characterizes"),
    ("characterised", "characterized"),
    ("characterising", "characterizing"),
    ("characterisation", "characterization"),
    # utilise / utilize
    ("utilise", "utilize"),
    ("utilises", "utilizes"),
    ("utilised", "utilized"),
    ("utilising", "utilizing"),
    ("utilisation", "utilization"),
    # additional common academic pairs
    ("realise", "realize"),
    ("realises", "realizes"),
    ("realised", "realized"),
    ("realising", "realizing"),
    ("categorise", "categorize"),
    ("categorises", "categorizes"),
    ("categorised", "categorized"),
    ("categorising", "categorizing"),
    ("standardise", "standardize"),
    ("standardises", "standardizes"),
    ("standardised", "standardized"),
    ("standardising", "standardizing"),
    ("standardisation", "standardization"),
    ("minimise", "minimize"),
    ("minimises", "minimizes"),
    ("minimised", "minimized"),
    ("minimising", "minimizing"),
    ("maximise", "maximize"),
    ("maximises", "maximizes"),
    ("maximised", "maximized"),
    ("maximising", "maximizing"),
    ("generalise", "generalize"),
    ("generalises", "generalizes"),
    ("generalised", "generalized"),
    ("generalising", "generalizing"),
    ("generalisation", "generalization"),
    ("conceptualise", "conceptualize"),
    ("conceptualises", "conceptualizes"),
    ("conceptualised", "conceptualized"),
    ("conceptualising", "conceptualizing"),
    ("operationalise", "operationalize"),
    ("operationalised", "operationalized"),
    ("operationalising", "operationalizing"),
    ("specialise", "specialize"),
    ("specialises", "specializes"),
    ("specialised", "specialized"),
    ("specialising", "specializing"),
    ("specialisation", "specialization"),
    ("modernise", "modernize"),
    ("modernised", "modernized"),
    ("modernisation", "modernization"),
    ("neighbour", "neighbor"),
    ("neighbours", "neighbors"),
    ("neighbourhood", "neighborhood"),
    ("neighbourhoods", "neighborhoods"),
    ("honour", "honor"),
    ("honours", "honors"),
    ("honoured", "honored"),
    ("rigour", "rigor"),
    ("vigour", "vigor"),
    ("theatre", "theater"),
    ("theatres", "theaters"),
    ("fibre", "fiber"),
    ("fibres", "fibers"),
    ("catalogue", "catalog"),
    ("catalogues", "catalogs"),
    ("dialogue", "dialog"),
    ("dialogues", "dialogs"),
    ("travelling", "traveling"),
    ("travelled", "traveled"),
    ("traveller", "traveler"),
    ("travellers", "travelers"),
    ("cancelling", "canceling"),
    ("cancelled", "canceled"),
    ("counselling", "counseling"),
    ("counselled", "counseled"),
    ("counsellor", "counselor"),
    ("fulfil", "fulfill"),
    ("fulfils", "fulfills"),
    ("fulfilment", "fulfillment"),
    ("enrol", "enroll"),
    ("enrols", "enrolls"),
    ("enrolment", "enrollment"),
    ("skilful", "skillful"),
    ("offence", "offense"),
    ("offences", "offenses"),
    ("grey", "gray"),
    ("ageing", "aging"),
    ("paediatric", "pediatric"),
    ("paediatrics", "pediatrics"),
    ("anaemia", "anemia"),
    ("anaesthesia", "anesthesia"),
    ("haemorrhage", "hemorrhage"),
    ("oestrogen", "estrogen"),
    ("manoeuvre", "maneuver"),
    ("manoeuvres", "maneuvers"),
    ("sceptic", "skeptic"),
    ("sceptical", "skeptical"),
    ("scepticism", "skepticism"),
    ("artefact", "artifact"),
    ("artefacts", "artifacts"),
)

_UK_WORDS: Final[frozenset[str]] = frozenset(uk for uk, _ in _UK_US_PAIRS)
_US_WORDS: Final[frozenset[str]] = frozenset(us for _, us in _UK_US_PAIRS) | frozenset({"analyzes"})
_SPELLING_KIND: Final[dict[str, bool]] = {
    **{w: True for w in _UK_WORDS},
    **{w: False for w in _US_WORDS},
}

# Common academic compounds prioritized when summarizing hyphenation inconsistencies.
_CURATED_HYPHEN_COMPOUNDS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("decision", "making"),
        ("long", "term"),
        ("well", "being"),
        ("real", "time"),
        ("open", "source"),
        ("short", "term"),
        ("large", "scale"),
        ("evidence", "based"),
        ("peer", "reviewed"),
        ("self", "reported"),
        ("second", "language"),
        ("high", "quality"),
        ("cost", "effective"),
        ("policy", "making"),
        ("problem", "solving"),
    }
)

# Ultra-common universal acronyms/abbreviations that never require first-use expansion.
UNIVERSAL_ACRONYM_WHITELIST: Final[frozenset[str]] = frozenset(
    {
        "UK",
        "US",
        "USA",
        "EU",
        "UN",
        "AI",
        "IT",
        "TV",
        "CEO",
        "PhD",
        "PHD",
        "BA",
        "MA",
        "MSc",
        "MSC",
        "BSc",
        "BSC",
        "PDF",
        "URL",
        "DOI",
        "HTML",
        "CSS",
        "API",
        "DNA",
        "RNA",
        "GDP",
        "ISBN",
        "ISSN",
        "COVID",
        "HIV",
        "AIDS",
        "AM",
        "PM",
        "AD",
        "BC",
        "IQ",
        "EQ",
        "ID",
        "HR",
        "PR",
        "R&D",
        "Q1",
        "Q2",
        "Q3",
        "Q4",
    }
)


def _paired_double_quote_spans(text: str) -> list[tuple[int, int]]:
    """Linear-time scan returning (outer_start, outer_end) spans of paired double quotes."""
    if '"' not in text and "\u201c" not in text:
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    while pos < n:
        q1 = text.find('"', pos)
        q2 = text.find("\u201c", pos)
        if q1 < 0:
            if q2 < 0:
                break
            open_pos = q2
            close_ch = "\u201d"
        elif q2 < 0 or q1 < q2:
            open_pos = q1
            close_ch = '"'
        else:
            open_pos = q2
            close_ch = "\u201d"
        close_pos = text.find(close_ch, open_pos + 1)
        if close_pos < 0:
            break
        spans.append((open_pos, close_pos + 1))
        pos = close_pos + 1
    return spans


def _extract_paired_quotes(text: str) -> list[str]:
    """Return inner text of each paired straight or curly double-quoted span."""
    quotes: list[str] = []
    for start, end in _paired_double_quote_spans(text):
        inner = text[start + 1 : end - 1].strip()
        if inner:
            quotes.append(inner)
    return quotes


def _strip_direct_quotes(text: str) -> str:
    """Replace paired double-quoted spans with a single space in linear time."""
    spans = _paired_double_quote_spans(text)
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        if start > cursor:
            parts.append(text[cursor:start])
        parts.append(" ")
        cursor = end
    if cursor < len(text):
        parts.append(text[cursor:])
    return "".join(parts)


def _clean_non_quoted_prose(text: str) -> str:
    """Strip paired direct quotations and @S# citation markers for prose-only checks."""
    return strip_citation_markers(_strip_direct_quotes(text))


def _audit_mixed_spelling(
    units: Sequence[tuple[str, str, str]],
    *,
    all_text: str | None = None,
) -> list[GateFinding]:
    if all_text is None:
        all_text = "\n".join(cleaned for _, _, cleaned in units)
    all_tokens = set(
        _ALPHA_WORD_RE.findall(all_text.lower())
        if all_text.isascii()
        else (m.lower() for m in _ALPHA_WORD_RE.findall(all_text))
    )
    uk_in_doc = all_tokens & _UK_WORDS
    us_in_doc = all_tokens & _US_WORDS
    if not uk_in_doc or not us_in_doc:
        return []

    target_words = uk_in_doc | us_in_doc
    uk_hits: list[str] = []
    uk_seen: set[str] = set()
    us_hits: list[str] = []
    us_seen: set[str] = set()
    first_uk_loc: tuple[int, str, str] | None = None
    first_us_loc: tuple[int, str, str] | None = None
    spelling_kind = _SPELLING_KIND

    for idx, (section_id, sentence_id, cleaned) in enumerate(units):
        lowered = cleaned.lower()
        if not any(w in lowered for w in target_words):
            continue
        tokens = (
            _ALPHA_WORD_RE.findall(lowered)
            if cleaned.isascii()
            else [m.lower() for m in _ALPHA_WORD_RE.findall(cleaned)]
        )
        for word in tokens:
            kind = spelling_kind.get(word)
            if kind is None:
                continue
            if kind:
                if word not in uk_seen:
                    uk_seen.add(word)
                    uk_hits.append(word)
                if first_uk_loc is None:
                    first_uk_loc = (idx, section_id, sentence_id)
            else:
                if word not in us_seen:
                    us_seen.add(word)
                    us_hits.append(word)
                if first_us_loc is None:
                    first_us_loc = (idx, section_id, sentence_id)

    if not uk_hits or not us_hits or first_uk_loc is None or first_us_loc is None:
        return []

    # Anchor location to whichever convention appears second (the point where mixing starts).
    conflict_loc = first_us_loc if first_us_loc[0] >= first_uk_loc[0] else first_uk_loc
    sec_id = conflict_loc[1]
    sent_id = conflict_loc[2]
    uk_list = ", ".join(uk_hits[:6])
    us_list = ", ".join(us_hits[:6])

    return [
        GateFinding(
            code="consistency-spelling-mixed",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=(
                f"Mixed UK and US spelling appears in the draft prose "
                f"(UK: {uk_list}; US: {us_list})."
            ),
            excerpt=f"UK: {uk_list} | US: {us_list}"[:180],
            remediation=(
                "Choose one spelling standard (UK or US) and apply it consistently "
                "outside direct quotations."
            ),
        )
    ]


def _audit_mixed_hyphenation(
    units: Sequence[tuple[str, str, str]],
    *,
    all_stripped: str | None = None,
) -> list[GateFinding]:
    if all_stripped is not None and "-" not in all_stripped:
        return []

    hyphen_locs: dict[tuple[str, str], tuple[str, str]] = {}

    # 1. Collect hyphenated two-word compounds (lowercase, or sentence-initial titlecase).
    for section_id, sentence_id, cleaned in units:
        if "-" not in cleaned:
            continue
        stripped = cleaned.lstrip() if all_stripped is None else cleaned
        if not stripped:
            continue
        for match in _HYPHEN_COMPOUND_RE.finditer(stripped):
            raw_w1, raw_w2 = match.group(1), match.group(2)
            if not raw_w1.islower() and match.start() != 0:
                continue
            pair = (raw_w1.lower(), raw_w2)
            if pair not in hyphen_locs:
                hyphen_locs[pair] = (section_id, sentence_id)

    if not hyphen_locs:
        return []

    # 2. Find first matching adjacent open two-word compound for any hyphenated pair.
    open_locs: dict[tuple[str, str], tuple[str, str]] = {}
    remaining_pairs = set(hyphen_locs)
    remaining_w2 = {w2 for _, w2 in remaining_pairs}
    pair_gate_re: re.Pattern[str] | None = None
    if len(hyphen_locs) <= 250:
        if all_stripped is None:
            all_stripped = "\n".join(cleaned.lstrip() for _, _, cleaned in units)
        active_pairs = [
            (w1, w2)
            for w1, w2 in hyphen_locs
            if (f" {w2}" in all_stripped or f"\t{w2}" in all_stripped)
            and (w1 in all_stripped or w1.capitalize() in all_stripped)
        ]
        if not active_pairs:
            return []
        alts = "|".join(
            f"(?:{re.escape(w1)}|{re.escape(w1.capitalize())})[ \\t]+{re.escape(w2)}"
            for w1, w2 in active_pairs
        )
        pair_gate_re = re.compile(rf"\b(?:{alts})\b")
        if pair_gate_re.search(all_stripped) is None:
            return []
        remaining_pairs = set(active_pairs)
        remaining_w2 = {w2 for _, w2 in remaining_pairs}

    for section_id, sentence_id, cleaned in units:
        stripped = cleaned.lstrip() if all_stripped is None else cleaned
        if not stripped:
            continue
        if pair_gate_re is not None:
            if pair_gate_re.search(stripped) is None:
                continue
        elif not any(w2 in stripped for w2 in remaining_w2):
            continue
        tokens = list(_SPACE_TOKEN_RE.finditer(stripped))
        for idx in range(len(tokens) - 1):
            t2 = tokens[idx + 1]
            raw_w2 = t2.group(1)
            if raw_w2 not in remaining_w2:
                continue
            t1 = tokens[idx]
            raw_w1 = t1.group(1)
            if not raw_w1.islower() and t1.start() != 0:
                continue
            pair = (raw_w1.lower(), raw_w2)
            if pair not in remaining_pairs:
                continue
            gap = stripped[t1.end() : t2.start()]
            if gap != " " and not _HORIZONTAL_SPACES_RE.match(gap):
                continue
            open_locs[pair] = (section_id, sentence_id)
            remaining_pairs.remove(pair)
            if not remaining_pairs:
                break
            remaining_w2 = {w2 for _, w2 in remaining_pairs}
        if not remaining_pairs:
            break

    mixed_pairs = [pair for pair in hyphen_locs if pair in open_locs]
    if not mixed_pairs:
        return []

    # Present curated academic compounds first, keeping original appearance order within each tier.
    mixed_pairs.sort(key=lambda pair: 0 if pair in _CURATED_HYPHEN_COMPOUNDS else 1)
    first_pair = mixed_pairs[0]
    sec_id, sent_id = open_locs[first_pair]
    rendered_pairs = "; ".join(f"{w1}-{w2} vs {w1} {w2}" for w1, w2 in mixed_pairs[:6])

    return [
        GateFinding(
            code="consistency-hyphenation-mixed",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=f"Inconsistent hyphenation across the draft prose: {rendered_pairs}.",
            excerpt=rendered_pairs[:180],
            remediation=(
                "Use either the hyphenated or open form consistently for each compound "
                "term outside direct quotations."
            ),
        )
    ]


def _extract_acronym_definitions(text: str) -> list[tuple[int, int, str]]:
    """Return ordered (start, end, acronym) spans where an acronym is defined in ``text``."""
    if "(" not in text or _ACRONYM_DEF_GATE_RE.search(text) is None:
        return []
    defs: list[tuple[int, int, str]] = []
    for match in _ACRONYM_DEF_AFTER_RE.finditer(text):
        defs.append((match.start(), match.end(), match.group(1)))
    for match in _ACRONYM_DEF_BEFORE_RE.finditer(text):
        expansion = match.group(2).strip()
        if _NON_DEF_PARENS_PREFIX_RE.match(expansion):
            continue
        defs.append((match.start(), match.end(), match.group(1)))
    defs.sort(key=lambda item: (item[0], item[1]))
    return defs


def _audit_undefined_acronyms(
    manuscript: ManuscriptIR,
    cleaned_by_section: Sequence[Sequence[tuple[str, str]]] | None = None,
) -> list[GateFinding]:
    defined: set[str] = set()

    # Definitions in title or section headings count as defined before body prose.
    if manuscript.title.strip():
        title_clean = _clean_non_quoted_prose(manuscript.title)
        for _, _, acro in _extract_acronym_definitions(title_clean):
            defined.add(acro)

    undefined_order: list[str] = []
    undefined_locs: dict[str, tuple[str, str]] = {}

    for sec_idx, section in enumerate(manuscript.sections):
        if section.heading.strip():
            heading_clean = _clean_non_quoted_prose(section.heading)
            for _, _, acro in _extract_acronym_definitions(heading_clean):
                defined.add(acro)

        sec_units = (
            cleaned_by_section[sec_idx]
            if cleaned_by_section is not None
            else [
                (unit.sentence_id, cleaned)
                for para in section.paragraphs
                for unit in para
                if unit.origin != "quote"
                and unit.text.strip()
                and (cleaned := _clean_non_quoted_prose(unit.text))
            ]
        )

        sec_blob = "\n".join(c for _, c in sec_units)
        if _HAS_TWO_UPPER_RE.search(sec_blob) is None:
            continue

        for sentence_id, cleaned in sec_units:
            if _HAS_TWO_UPPER_RE.search(cleaned) is None:
                continue
            defs = _extract_acronym_definitions(cleaned) if "(" in cleaned else []
            uses = [
                (match.start(), match.end(), match.group(1))
                for match in _ACRONYM_USE_RE.finditer(cleaned)
            ]
            if not defs and not uses:
                continue

            # Merge definitions and uses left-to-right so definitions at/covering a use
            # register before the use is checked.
            events: list[tuple[int, int, int, str]] = []
            for start, end, acro in defs:
                events.append((start, 0, end, acro))
            for start, end, acro in uses:
                events.append((start, 1, end, acro))
            events.sort(key=lambda item: (item[0], item[1]))

            for start, kind, end, acro in events:
                if kind == 0:
                    defined.add(acro)
                    continue
                # Skip uses that sit inside a definition span (e.g. "(CBT)" or "CBT (...)").
                if defs and any(d_start <= start and end <= d_end for d_start, d_end, _ in defs):
                    continue
                if (
                    acro in UNIVERSAL_ACRONYM_WHITELIST
                    or acro in defined
                    or _ROMAN_NUMERAL_RE.match(acro)
                ):
                    continue
                if acro not in undefined_locs:
                    undefined_locs[acro] = (section.section_id, sentence_id)
                    undefined_order.append(acro)

    if not undefined_order:
        return []

    first_acro = undefined_order[0]
    sec_id, sent_id = undefined_locs[first_acro]
    listed = ", ".join(undefined_order[:8])

    return [
        GateFinding(
            code="consistency-undefined-acronym",
            severity="advisory",
            gate_group="stylometry",
            section_id=sec_id,
            sentence_id=sent_id,
            message=(f"Acronym(s) used without an earlier definition in the essay: {listed}."),
            excerpt=listed[:180],
            remediation=(
                "Write out each specialist acronym in full on first use, e.g. "
                "'Full Name (ACRONYM)', before using the short form."
            ),
        )
    ]


def audit_mechanical_consistency(manuscript: ManuscriptIR) -> list[GateFinding]:
    """Run deterministic zero-LLM mechanical consistency checks as advisories only.

    Ignores direct quotations and citation markers. Safe on empty manuscripts.
    """
    if not manuscript.sections:
        return []

    cleaned_units: list[tuple[str, str, str]] = []
    cleaned_by_section: list[list[tuple[str, str]]] = []
    for section in manuscript.sections:
        sec_cleaned: list[tuple[str, str]] = []
        for para in section.paragraphs:
            for unit in para:
                if unit.origin == "quote":
                    continue
                raw = unit.text
                if not raw.strip():
                    continue
                if '"' not in raw and "\u201c" not in raw and "@S" not in raw:
                    cleaned = " ".join(raw.split())
                else:
                    cleaned = _clean_non_quoted_prose(raw)
                if cleaned:
                    cleaned_units.append((section.section_id, unit.sentence_id, cleaned))
                    sec_cleaned.append((unit.sentence_id, cleaned))
        cleaned_by_section.append(sec_cleaned)

    if not cleaned_units:
        return []

    all_text = "\n".join(cleaned for _, _, cleaned in cleaned_units)
    findings: list[GateFinding] = []
    findings.extend(_audit_mixed_spelling(cleaned_units, all_text=all_text))
    findings.extend(_audit_mixed_hyphenation(cleaned_units, all_stripped=all_text))
    findings.extend(_audit_undefined_acronyms(manuscript, cleaned_by_section))
    return findings


def check_citation_safe_trim(
    original_markdown: str,
    candidate_markdown: str,
) -> dict[str, Any]:
    """Verify that trimming a section preserves all ``@S#`` citations and direct quotes.

    Returns a JSON-serializable report with ``safe``, word counts, any dropped
    citation anchors or dropped/altered direct quotations, and a plain-English
    summary. Pure zero-I/O function.
    """
    orig_text = str(original_markdown or "")
    cand_text = str(candidate_markdown or "")

    original_words = len(_COUNT_WORD_RE.findall(orig_text))
    candidate_words = len(_COUNT_WORD_RE.findall(cand_text))
    words_saved = original_words - candidate_words

    orig_anchor_keys = [
        (anchor.source_id, (anchor.page or "").strip())
        for anchor in extract_citation_anchors(orig_text)
    ]
    cand_anchor_keys = [
        (anchor.source_id, (anchor.page or "").strip())
        for anchor in extract_citation_anchors(cand_text)
    ]
    orig_counts = Counter(orig_anchor_keys)
    cand_counts = Counter(cand_anchor_keys)
    dropped_citations: list[str] = []
    seen_missing_keys: set[tuple[str, str]] = set()
    for key in orig_anchor_keys:
        if key in seen_missing_keys:
            continue
        seen_missing_keys.add(key)
        missing = orig_counts[key] - cand_counts[key]
        if missing > 0:
            sid, page = key
            label = f"@{sid}, p. {page}" if page else f"@{sid}"
            dropped_citations.extend([label] * missing)

    orig_quotes = _extract_paired_quotes(orig_text)
    cand_quote_norms = {
        norm for raw in _extract_paired_quotes(cand_text) if (norm := normalize_quote_text(raw))
    }
    dropped_or_altered_quotes: list[str] = []
    seen_dropped_norms: set[str] = set()
    for raw_quote in orig_quotes:
        norm = normalize_quote_text(raw_quote)
        if not norm or norm in cand_quote_norms or norm in seen_dropped_norms:
            continue
        seen_dropped_norms.add(norm)
        dropped_or_altered_quotes.append(raw_quote)

    issues: list[str] = []
    if dropped_citations:
        issues.append(f"Dropped citation anchor(s): {', '.join(dropped_citations)}.")
    if dropped_or_altered_quotes:
        preview = "; ".join(f'"{q[:80]}"' for q in dropped_or_altered_quotes[:3])
        issues.append(f"Dropped or altered direct quotation(s): {preview}.")
    if candidate_words > original_words:
        added = candidate_words - original_words
        issues.append(
            f"Candidate draft is {added} word(s) longer than the saved section "
            f"({original_words} -> {candidate_words} words) instead of trimming."
        )

    safe = (
        not dropped_citations
        and not dropped_or_altered_quotes
        and candidate_words <= original_words
    )

    if safe:
        if words_saved > 0:
            summary = (
                f"Trim check passed: saved {words_saved} word(s) "
                f"({original_words} -> {candidate_words} words) with all citations "
                "and direct quotations preserved."
            )
        else:
            summary = (
                f"Trim check passed: word count unchanged ({candidate_words} words) "
                "with all citations and direct quotations preserved."
            )
    else:
        summary = (
            f"Trim check found {len(issues)} issue(s) "
            f"({original_words} -> {candidate_words} words): {' '.join(issues)}"
        )

    return {
        "safe": safe,
        "original_words": original_words,
        "candidate_words": candidate_words,
        "words_saved": words_saved,
        "dropped_citations": dropped_citations,
        "dropped_or_altered_quotes": dropped_or_altered_quotes,
        "issues": issues,
        "summary": summary,
    }
