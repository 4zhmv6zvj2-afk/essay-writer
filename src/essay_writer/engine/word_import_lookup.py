"""Author-variant expansion and citation lookup builder for ``essay_writer.engine.word_import``."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.citations.camp_cite_adapter import (
    normalize_essay_style,
    normalize_year_key,
    org_acronyms,
    plan_citation_surfaces,
    split_trailing_org_acronym,
)
from essay_writer.citations.textutil import fold_name
from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
from essay_writer.domain.manuscript_codec import NON_PAGE_LOCATOR_PAT, STRICT_ROMAN_PAT
from essay_writer.research.sources import (
    ET_AL_TAIL,
    is_organisation_name,
    split_natural_person,
    surname,
)
from essay_writer.word.docx_primitives import strip_control_and_bidi

HYPHEN_TRANS: Final[dict[int, str | None]] = str.maketrans(
    {"\u00a0": " ", "\u00ad": None, "\u200b": None, "\u200c": None, "\u200d": None, "\ufeff": None}
    | dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
)
_TRANSLIT_TRANS: Final[dict[int, str]] = str.maketrans(
    {"ß": "ss", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "æ": "ae"}
    | {"Æ": "AE", "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "TH", "ð": "d", "Ð": "D"}
)
YEAR_CORE_PAT: Final[str] = (
    r"(?:1[6-9]|20)\d{2}[a-z]?|n\.d\.(?:-?[a-z])?|no\s+date(?:\s+[a-z])?|"
    r"in\s+press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?"
)
PAGE_SPAN_CORE: Final[str] = (
    rf"(?:\d{{1,6}}(?:\s*+[-–—]\s*+\d{{1,6}})?|{STRICT_ROMAN_PAT}(?:\s*+[-–—]\s*+{STRICT_ROMAN_PAT})?)"
)
PAGE_LIST_CORE: Final[str] = rf"{PAGE_SPAN_CORE}(?:\s*+,\s*+{PAGE_SPAN_CORE}){{0,8}}"
PAGE_TAIL_PAT: Final[str] = (
    rf"(?:(?:,\s*+(?P<page_label>pp?\.?)\s*+(?P<page>{PAGE_LIST_CORE})"
    rf"|:\s*+(?P<colon_page>{PAGE_LIST_CORE})"
    rf"|,\s*+(?P<non_page>{NON_PAGE_LOCATOR_PAT})))"
)
CITE_ITEM_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:[,，،]\s*+|\s++)(?P<year>{YEAR_CORE_PAT}){PAGE_TAIL_PAT}?\s*+$", re.IGNORECASE
)
_ET_AL_NORM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*+|\s++)\b(?:et\.?\s++al\.?|and\s++others)\b\.?", re.IGNORECASE
)
_TRAILING_ED_QUAL_ONE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\(\s*+(?:eds?|comp|trans)\.?\s*+\)|\b(?:eds?|comp|trans)\.?)$", re.IGNORECASE
)
TRAILING_ORG_BRACKET_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(
    r"\[([A-Z][A-Z0-9&.\-]{1,15})\]$"
)
_DOTTED_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:[A-Z]\.){2,}")
_GEN_SUFFIX_END_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,[ \t]*+|[ \t]++)(?:Jr\.?|Sr\.?|II|III|IV)$"
)
_INLINE_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*+|\s++)(?:Jr\.?|Sr\.?|II|III|IV)(?=\s*+(?:&|\band\b)|$)"
)
BARE_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:Jr\.?|Sr\.?|II|III|IV)$")
_AND_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]*+(?:&|\band\b)[ \t]*+", re.IGNORECASE)
_OXFORD_COMMA_AND_RE: Final[re.Pattern[str]] = re.compile(r",\s++and\s++")
_INSTITUTION_CONNECTORS: Final[frozenset[str]] = frozenset(
    {"of", "the", "for", "and", "&", "in", "on", "to", "at", "by", "with"}
)
_ORG_SPELLING_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("organisation", "organization"),
    ("centre", "center"),
    ("programme", "program"),
    ("labour", "labor"),
    ("defence", "defense"),
    ("co-operation", "cooperation"),
)


def fold_diacritics(text: str) -> str:
    """Fold case, dashes, transliterations, and combining diacritics for lookup keys."""
    cleaned = fold_name(strip_control_and_bidi(text))
    decomposed = unicodedata.normalize(
        "NFKD", cleaned.translate(HYPHEN_TRANS).translate(_TRANSLIT_TRANS)
    )
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _strip_trailing_ed_qualifiers(text: str) -> str:
    # Tail-bounded window keeps repeated qualifier stripping O(N).
    working = " ".join(text.split())
    while working and working.endswith((")", ".", "d", "D", "s", "S", "p", "P")):
        match = _TRAILING_ED_QUAL_ONE_RE.search(working, max(0, len(working) - 32))
        if match is None:
            break
        working = working[: match.start()].rstrip(" \t\r\n,")
    return working


def _strip_tail(text: str, suffixes: tuple[str, ...], pattern: re.Pattern[str]) -> str:
    cleaned = text.rstrip()
    if not cleaned.endswith(suffixes):
        return cleaned
    match = pattern.search(cleaned, max(0, len(cleaned) - 24))
    return cleaned[: match.start()].rstrip() if match is not None else cleaned


def normalize_author_key(text: str) -> str:
    """Normalize an author surface string into a casefolded lookup key."""
    folded = " ".join(fold_diacritics(text).split())
    if not folded:
        return ""
    folded = _strip_trailing_ed_qualifiers(folded.replace("\u2018", "'").replace("\u2019", "'"))
    folded, _ = split_trailing_org_acronym(folded)
    folded = _strip_tail(folded, ("]",), TRAILING_ORG_BRACKET_ACRONYM_RE)
    if not is_corporate_author(folded):
        folded = _INLINE_GEN_SUFFIX_RE.sub("", folded)
    folded = _DOTTED_ACRONYM_RE.sub(lambda m: m.group(0).replace(".", ""), folded)
    folded = _ET_AL_NORM_RE.sub(" et al", folded)
    folded = _OXFORD_COMMA_AND_RE.sub(" and ", _AND_SEP_RE.sub(" and ", folded))
    folded = re.sub(r"[ \t]*+,[ \t]*+", ", ", folded)
    return " ".join(folded.split()).strip(" ,.;:'\"").casefold()


def evidence_to_harvard_sources(records: Sequence[EvidenceRecord]) -> list[dict[str, Any]]:
    """Build minimal source dictionaries expected by marker helpers."""
    return [
        {
            "short_id": rec.source_id,
            "id": rec.source_id,
            "source_id": rec.source_id,
            "title": rec.title,
            "author": "; ".join(rec.authors) if rec.authors else "",
            "year": rec.year,
        }
        for rec in records
    ]


def is_corporate_author(raw_author: str) -> bool:
    """Return True when ``raw_author`` represents an organisation or acronym."""
    cleaned = _strip_trailing_ed_qualifiers(ET_AL_TAIL.sub("", raw_author.strip())).strip()
    if not cleaned:
        return False
    if is_organisation_name(cleaned):
        return True
    if "," in cleaned:
        return False
    if split_trailing_org_acronym(cleaned)[1]:
        return True
    words = cleaned.split()
    if len(words) == 1:
        letters = [ch for ch in words[0] if ch.isalpha()]
        return len(letters) >= 2 and all(ch.isupper() for ch in letters)
    if words[0].casefold() == "the":
        return True
    if any(w.casefold() in _INSTITUTION_CONNECTORS for w in words[1:-1]):
        return True
    return split_natural_person(cleaned) is None


def org_spelling_variants(org_name: str) -> set[str]:
    """Expand UK/US spelling variants and optional leading ``The`` for an organisation."""
    variants = {org_name}
    if org_name.casefold().startswith("the "):
        variants.add(org_name[4:].strip())
    for uk, us in _ORG_SPELLING_PAIRS:
        for item in list(variants):
            low = item.casefold()
            if uk in low:
                variants.add(re.sub(re.escape(uk), us, item, flags=re.IGNORECASE))
            if us in low:
                variants.add(re.sub(re.escape(us), uk, item, flags=re.IGNORECASE))
    return variants


def split_person_entry(raw_author: str) -> tuple[str, str]:
    """Split a person author string into ``(family, given)``."""
    gen_tails = (".", "r", "I", "V")
    cleaned = _strip_trailing_ed_qualifiers(ET_AL_TAIL.sub("", raw_author.strip())).strip()
    cleaned = _strip_tail(cleaned, gen_tails, _GEN_SUFFIX_END_RE).strip()
    if not cleaned:
        return "", ""
    if "," in cleaned:
        family, given = cleaned.split(",", 1)
        family = _strip_tail(family.strip(), gen_tails, _GEN_SUFFIX_END_RE).strip()
        given = _strip_tail(given.strip(), gen_tails, _GEN_SUFFIX_END_RE).strip()
        return (family, "") if (";" in given or _AND_SEP_RE.search(given)) else (family, given)
    person = split_natural_person(cleaned)
    return person if person is not None else ((surname(cleaned) or cleaned), "")


def given_initial_forms(given: str) -> tuple[list[str], list[str]]:
    """Return ``(dotted_forms, bare_forms)`` for given names or initials."""
    tokens = [t for t in fold_diacritics(given).split() if t] if given else []
    if not tokens:
        return [], []
    dotted_all: list[str] = []
    bare_all: list[str] = []
    hyph_dotted: list[str] = []
    for tok in tokens:
        if "-" in tok:
            subs = [s for s in tok.split("-") if s and any(c.isalpha() for c in s)]
            if len(subs) > 1:
                sub_bare = [next(c for c in s if c.isalpha()).upper() for s in subs]
                sub_dots = [f"{c}." for c in sub_bare]
                hyph_dotted.append("-".join(sub_dots))
                dotted_all.extend(sub_dots)
                bare_all.extend(sub_bare)
                continue
        if 2 <= len(tok) <= 4 and tok.isalpha() and tok.isupper():
            letters = list(tok)
        else:
            letters = [
                ch.upper()
                for p in tok.split(".")
                if (ch := next((c for c in p if c.isalpha()), ""))
            ]
        for up in letters:
            dotted_all.append(f"{up}.")
            bare_all.append(up)
            hyph_dotted.append(f"{up}.")
    if not dotted_all:
        return [], []
    dot_forms = [" ".join(dotted_all), "".join(dotted_all)]
    if hyph_dotted:
        dot_forms.append(" ".join(hyph_dotted))
    if len(dotted_all) > 1:
        dot_forms.append(dotted_all[0])
    bare_forms = ["".join(bare_all), " ".join(bare_all)]
    if len(bare_all) > 1:
        bare_forms.append(bare_all[0])
    return list(dict.fromkeys(dot_forms)), list(dict.fromkeys(bare_forms))


def single_author_forms(raw_author: str) -> tuple[str, list[str]]:
    """Return ``(primary_surface, all_surface_forms)`` for one author entry."""
    cleaned = _strip_trailing_ed_qualifiers(ET_AL_TAIL.sub("", raw_author.strip())).strip()
    if not cleaned:
        return "", []
    if is_corporate_author(cleaned):
        forms: list[str] = []
        base, _ = split_trailing_org_acronym(cleaned)
        for cand in (cleaned, base):
            if cand:
                for sp in org_spelling_variants(cand):
                    forms.append(sp)
                    forms.extend(org_acronyms(sp))
        return base or cleaned, list(dict.fromkeys(forms))

    family, given = split_person_entry(cleaned)
    if not family:
        return "", []
    forms = [family]
    if given:
        dot_inits, bare_inits = given_initial_forms(given)
        for init in (given, *dot_inits, *bare_inits):
            forms.append(f"{init} {family}")
            forms.append(f"{family}, {init}")
    return family, list(dict.fromkeys(forms))


def _add_group_variants(
    variants: set[str],
    group_forms: Sequence[tuple[str, list[str]]],
    *,
    include_full_list: bool = False,
) -> None:
    if len(group_forms) == 1:
        variants.update(group_forms[0][1])
    elif len(group_forms) == 2:
        for f1 in group_forms[0][1]:
            for f2 in group_forms[1][1]:
                variants.add(f"{f1} and {f2}")
                variants.add(f"{f1} & {f2}")
    elif len(group_forms) >= 3:
        for lead_form in group_forms[0][1]:
            variants.add(f"{lead_form} et al.")
            variants.add(f"{lead_form} et al")
        if include_full_list:
            surnames = [p for p, _ in group_forms]
            variants.add(", ".join(surnames[:-1]) + f" and {surnames[-1]}")
            variants.add(", ".join(surnames[:-1]) + f" & {surnames[-1]}")


def author_variants_for_record(rec: EvidenceRecord, rendered_author: str) -> set[str]:
    """Collect candidate author/handle/title surfaces for one ``EvidenceRecord``."""
    variants: set[str] = {rendered_author.strip()} if rendered_author.strip() else set()
    per_author_forms = [pair for raw in rec.authors if (pair := single_author_forms(raw))[0]]
    _add_group_variants(variants, per_author_forms, include_full_list=True)
    if len(per_author_forms) == 1 and ET_AL_TAIL.search(rec.authors[0]):
        variants.update(f"{form} et al." for form in per_author_forms[0][1])

    if org_abbr := rec.organisation_abbreviation.strip():
        variants.add(org_abbr)
        if len(per_author_forms) == 1 and per_author_forms[0][0]:
            variants.add(f"{per_author_forms[0][0]} [{org_abbr}]")
    if raw_h := rec.handle.strip():
        variants.add(raw_h)
        if not raw_h.startswith(("@", "u/", "r/")):
            variants.add(f"@{raw_h}")
    if short_t := rec.short_title.strip():
        variants.add(short_t)
    if t_clean := rec.title.strip():
        variants.add(t_clean)
        if (title_tail := CITE_ITEM_TAIL_RE.search(t_clean)) is not None and (
            head_t := t_clean[: title_tail.start()].strip()
        ):
            variants.add(head_t)

    if not rec.authors and rec.other_contributors:
        other_forms = [
            pair
            for c_name, c_role in rec.other_contributors
            if c_role.strip().casefold().replace("-", "_").replace(" ", "_") != "executive_producer"
            and (pair := single_author_forms(c_name))[0]
        ]
        _add_group_variants(variants, other_forms)

    return {v for v in variants if v.strip()}


@dataclass(frozen=True)
class CitationLookup:
    """Immutable author-year and title-only lookup index over active evidence records."""

    by_author_year: dict[tuple[str, str], tuple[str, ...]]
    known_norm_authors: tuple[str, ...]
    active_ids: frozenset[str]
    marker_sources: tuple[dict[str, Any], ...]
    referencing_style: str = "harvard_ctr"
    years_by_id: Mapping[str, frozenset[str]] = ()  # type: ignore[assignment]
    by_title_only: Mapping[str, tuple[str, ...]] = ()  # type: ignore[assignment]

    def resolve(self, author_text: str, year_text: str) -> str | None:
        norm_a = normalize_author_key(author_text)
        norm_y = normalize_year_key(year_text)
        if not norm_a or not norm_y:
            return None
        matches = self.by_author_year.get((norm_a, norm_y))
        return matches[0] if matches is not None and len(matches) == 1 else None

    def resolve_title_only(self, title_text: str) -> str | None:
        norm_t = normalize_author_key(title_text)
        if not norm_t or not isinstance(self.by_title_only, Mapping):
            return None
        matches = self.by_title_only.get(norm_t)
        return matches[0] if matches is not None and len(matches) == 1 else None

    def matching_ids(
        self,
        author_text: str,
        year_text: str,
        expected_ids: AbstractSet[str],
    ) -> frozenset[str]:
        norm_a = normalize_author_key(author_text)
        norm_y = normalize_year_key(year_text)
        if not norm_a or not norm_y:
            return frozenset()
        matches = self.by_author_year.get((norm_a, norm_y))
        if not matches:
            return frozenset()
        return frozenset(sid for sid in matches if sid in expected_ids)

    def matching_title_only_ids(
        self,
        title_text: str,
        expected_ids: AbstractSet[str],
    ) -> frozenset[str]:
        norm_t = normalize_author_key(title_text)
        if not norm_t or not isinstance(self.by_title_only, Mapping):
            return frozenset()
        matches = self.by_title_only.get(norm_t)
        if not matches:
            return frozenset()
        return frozenset(sid for sid in matches if sid in expected_ids)


def build_citation_lookup(
    evidence: EvidenceCatalog,
    *,
    referencing_style: str = "harvard_ctr",
) -> CitationLookup:
    """Build an unambiguous author-year lookup index for ``evidence``."""
    canon_style = normalize_essay_style(referencing_style)
    active = evidence.active_records()
    source_rows = evidence_to_harvard_sources(active)
    surfaces_by_id = plan_citation_surfaces(active, referencing_style=canon_style)

    buckets: dict[tuple[str, str], list[str]] = {}
    title_only_buckets: dict[str, list[str]] = {}
    all_authors: set[str] = set()
    years_by_id_mut: dict[str, set[str]] = {}

    def _register_title_only(surface: str, sid: str) -> None:
        if norm_t := normalize_author_key(surface):
            all_authors.add(norm_t)
            if sid not in (bucket := title_only_buckets.setdefault(norm_t, [])):
                bucket.append(sid)

    def _register(author_surface: str, year_val: str, sid: str) -> None:
        if BARE_GEN_SUFFIX_RE.fullmatch(author_surface.strip()):
            return
        norm_a, norm_y = normalize_author_key(author_surface), normalize_year_key(year_val)
        if not norm_a or not norm_y:
            return
        all_authors.add(norm_a)
        years_by_id_mut.setdefault(sid, set()).add(norm_y)
        if sid not in (bucket := buckets.setdefault((norm_a, norm_y), [])):
            bucket.append(sid)

    for rec in active:
        surface = surfaces_by_id.get(rec.source_id)
        rendered_authors = surface.rendered_authors if surface is not None else ()
        variants = author_variants_for_record(rec, rendered_authors[0] if rendered_authors else "")
        variants.update(rendered_authors)
        candidate_years = list(surface.rendered_years) if surface is not None else []
        if rec.title.strip() and (title_tail := CITE_ITEM_TAIL_RE.search(rec.title.strip())):
            candidate_years.append(title_tail.group("year").strip())
        unique_years: dict[str, str] = {}
        for yr in candidate_years:
            if ny := normalize_year_key(yr):
                unique_years.setdefault(ny, yr)
        for variant in variants:
            for yr in unique_years.values():
                _register(variant, yr, rec.source_id)
        if surface is not None:
            for title_surface in surface.title_only_surfaces:
                _register_title_only(title_surface, rec.source_id)

    return CitationLookup(
        by_author_year={k: tuple(v) for k, v in buckets.items()},
        known_norm_authors=tuple(sorted(all_authors, key=len, reverse=True)),
        active_ids=frozenset(rec.source_id for rec in active),
        marker_sources=tuple(source_rows),
        referencing_style=canon_style,
        years_by_id={sid: frozenset(yrs) for sid, yrs in years_by_id_mut.items()},
        by_title_only={k: tuple(v) for k, v in title_only_buckets.items()},
    )
