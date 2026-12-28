"""Single-owner adapter bridging Essay Writer records and markers to ``camp_cite``."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from camp_cite import (
    CitationCluster,
    CitationItem,
    ParseCandidate,
    SecondaryRef,
    SourceCard,
    SourceType,
    StylePlugin,
    TextRun,
    get_style,
    mapping_to_source_card,
    normalize_source_type,
    page_value_kind,
    parse_locator,
    resolve_style_alias,
)
from camp_cite.styles._parse_common import (
    _YEAR_CORE_RE as _CAMP_YEAR_CORE_RE,
)
from camp_cite.styles._parse_common import (
    iter_balanced_paren_spans,
    normalize_year_token,
)
from camp_cite.styles._parse_common import (
    org_acronym as _camp_org_acronym,
)
from camp_cite.styles._parse_common import (
    strip_possessive_suffix as _camp_strip_possessive_suffix,
)
from camp_cite.styles.harvard_ctr import (
    clean_str,
    clean_text,
    format_harvard_author,
    line_covers_cite,
    normalize_author,
    sort_name,
)
from camp_cite.styles.harvard_ctr import style_reference_line as _style_harvard_reference_line
from essay_writer.citations.writer_markers import MarkerSpan, marker_ids
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    EvidenceRecord,
    ReferencingStyle,
    normalize_referencing_style,
)
from essay_writer.domain.manuscript_codec import find_quote_spans
from essay_writer.research.sources import short_form

__all__ = [
    "SUPPORTED_ESSAY_STYLE_NAMES",
    "CitationSurfacePlan",
    "clause_floor_before",
    "evidence_record_to_source_card",
    "format_harvard_author",
    "format_reference_for_style",
    "format_short_citation_for_style",
    "get_essay_style",
    "iter_paren_spans",
    "marker_span_to_cluster",
    "no_date_year_key",
    "normalize_author",
    "normalize_essay_style",
    "normalize_year_key",
    "org_acronyms",
    "page_value_kind",
    "parse_author_date_citations",
    "plan_citation_surfaces",
    "quote_spans",
    "sort_name",
    "source_mapping_to_card",
    "split_trailing_org_acronym",
    "strip_possessive_suffix",
    "style_display_name",
    "style_saved_reference_line",
    "uncovered_citation_markers",
]

SUPPORTED_ESSAY_STYLE_NAMES: Final[dict[ReferencingStyle, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right, UK)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}


def normalize_essay_style(style_id: str | None = None) -> ReferencingStyle:
    """Resolve a style ID or alias to a canonical Essay Writer style (``harvard_ctr``, ``harvard_au``, or ``apa7``)."""
    if style_id is None or not str(style_id).strip():
        return DEFAULT_REFERENCING_STYLE
    raw = str(style_id).strip()
    resolved = resolve_style_alias(raw)
    if resolved in SUPPORTED_ESSAY_STYLE_NAMES:
        return resolved
    return normalize_referencing_style(raw)


def style_display_name(style_id: str | None = None) -> str:
    """Return the exact handbook display name for a supported Essay Writer style."""
    canon = normalize_essay_style(style_id)
    return SUPPORTED_ESSAY_STYLE_NAMES[canon]


def get_essay_style(style_id: str | None = None) -> StylePlugin:
    """Return the registered ``camp_cite.StylePlugin`` for ``style_id``."""
    canon = normalize_essay_style(style_id)
    return get_style(canon)


def format_reference_for_style(
    source: Mapping[str, Any],
    *,
    referencing_style: str | None = None,
) -> tuple[str, tuple[tuple[str, bool], ...]]:
    """Format one source mapping as ``(text, ((segment, italic), ...))`` under ``referencing_style``."""
    canon = normalize_essay_style(referencing_style)
    raw_id = source.get("source_id") or source.get("id") or source.get("short_id") or "S1"
    card = source_mapping_to_card(source, source_id=str(raw_id).strip() or "S1")
    plugin = get_essay_style(canon)
    plan = plugin.plan_document([card])
    entries = plugin.render_bibliography(plan)
    if not entries:
        return "", ()
    entry = entries[0]
    runs = tuple((r.text, bool(r.italic)) for r in entry.runs if r.text)
    return entry.text, runs


def format_short_citation_for_style(
    record: EvidenceRecord,
    *,
    catalog_records: Sequence[EvidenceRecord] | None = None,
    referencing_style: str | None = None,
) -> str:
    """Format one parenthetical short citation for ``record`` under ``referencing_style``."""
    canon = normalize_essay_style(referencing_style)
    plugin = get_essay_style(canon)
    records = list(catalog_records) if catalog_records else [record]
    if all(rec.source_id != record.source_id for rec in records):
        records.append(record)
    cards = [evidence_record_to_source_card(rec) for rec in records]
    plan = plugin.plan_document(cards)
    cluster = CitationCluster(
        occurrence_id="first",
        form="parenthetical",
        items=(CitationItem(source_id=record.source_id),),
        position_index=0,
    )
    try:
        rendered = plugin.render_cluster(cluster, plan).inline_text.strip()
    except ValueError:
        rendered = ""
    if rendered:
        return rendered
    fallback = short_form(record.to_dict())
    if fallback:
        return fallback
    year_label = record.year.strip() or "n.d."
    return f"({record.title}, {year_label})"


def style_saved_reference_line(
    line: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    referencing_style: str | None = None,
    exact_lookup: Mapping[str, tuple[TextRun, ...]] | None = None,
) -> tuple[TextRun, ...]:
    """Return styled ``camp_cite.TextRun`` spans for a saved reference line without re-planning."""
    cleaned = line.strip() if isinstance(line, str) else ""
    if not cleaned:
        return ()
    if exact_lookup is not None and (hit := exact_lookup.get(cleaned)) is not None:
        return hit
    if normalize_essay_style(referencing_style) == "harvard_ctr":
        return _style_harvard_reference_line(
            cleaned, sources, exact_lookup=None if exact_lookup is None else {}
        ).runs
    return (TextRun(cleaned),)


def _canonical_source_id(record: Mapping[str, Any]) -> str:
    for key in ("source_id", "id", "short_id"):
        ident = clean_text(record.get(key))
        if ident:
            return ident
    return ""


def _entry_cite_token(entry: Mapping[str, Any]) -> str:
    for raw in (entry.get("in_text"), short_form(dict(entry))):
        if not isinstance(raw, str) or not raw.strip():
            continue
        inner = raw.strip()
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1].strip()
        if inner and re.fullmatch(r"(.+),\s*(\d{4}[a-z]?)", inner, re.IGNORECASE):
            return inner
    return ""


def uncovered_citation_markers(
    sources: Sequence[Mapping[str, Any]],
    lines: Sequence[str],
    body_paragraphs: Sequence[str],
    *,
    stored_references: Mapping[str, str] | None = None,
    referencing_style: str | None = None,
) -> list[str]:
    """Return ``[@S#]`` markers in ``body_paragraphs`` not covered by ``lines`` or ``stored_references``."""
    cleaned_lines = [line.strip() for line in lines if isinstance(line, str) and line.strip()]
    clean_sources = [src for src in sources if isinstance(src, Mapping)]

    pool: dict[str, tuple[str, Mapping[str, Any]]] = {}
    keyed_sources: list[tuple[str, Mapping[str, Any]]] = []
    seen_canon: set[str] = set()
    for index, source in enumerate(clean_sources):
        canon = _canonical_source_id(source)
        internal_key = canon or f"__anon_{index}"
        if canon:
            if canon in seen_canon:
                continue
            seen_canon.add(canon)
        entry = (internal_key, source)
        keyed_sources.append(entry)
        for key in ("source_id", "id", "short_id"):
            alias = clean_text(source.get(key))
            if alias and alias not in pool:
                pool[alias] = entry

    rendered_by_id: dict[str, str] = {}
    if keyed_sources and cleaned_lines:
        plugin = get_essay_style(referencing_style)
        cards = [source_mapping_to_card(src, source_id=cid) for cid, src in keyed_sources]
        plan = plugin.plan_document(cards)
        for bib_entry in plugin.render_bibliography(plan):
            if bib_entry.text:
                rendered_by_id[bib_entry.source_id] = bib_entry.text

    def _is_covered(short_id: str) -> bool:
        found = pool.get(short_id)
        source = found[1] if found is not None else None
        stored_ref = ""
        if stored_references is not None and short_id in stored_references:
            stored_ref = clean_str(stored_references.get(short_id))
        if not stored_ref and source is not None:
            stored_ref = clean_str(source.get("reference"))
        if source is None and not stored_ref:
            return False
        if not cleaned_lines:
            return stored_references is not None and bool(stored_ref)
        if stored_ref and any(line == stored_ref for line in cleaned_lines):
            return True
        if source is not None:
            candidate = _entry_cite_token(source)
            if candidate and any(line_covers_cite(line, candidate) for line in cleaned_lines):
                return True
            generated, _runs = format_reference_for_style(
                source, referencing_style=referencing_style
            )
            if generated and any(line == generated for line in cleaned_lines):
                return True
            if found is not None:
                planned_text = rendered_by_id.get(found[0], "")
                if planned_text and any(line == planned_text for line in cleaned_lines):
                    return True
        return False

    missing: list[str] = []
    seen: set[str] = set()
    for para in body_paragraphs:
        if not isinstance(para, str) or not para.strip():
            continue
        for short_id in marker_ids(para):
            if short_id in seen:
                continue
            seen.add(short_id)
            if _is_covered(short_id):
                continue
            missing.append(f"[@{short_id}]")
    return missing


def source_mapping_to_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert any Essay Writer source mapping dict into a rich ``camp_cite.SourceCard``.

    Delegates directly to Camp Cite's single canonical coercion layer
    (``camp_cite.coerce.mapping_to_source_card``) so all 17 source types and
    every bibliographic field are preserved without invention.
    """
    return mapping_to_source_card(source, source_id=source_id)


def evidence_record_to_source_card(record: EvidenceRecord) -> SourceCard:
    """Convert an ``EvidenceRecord`` cleanly into a universal ``camp_cite.SourceCard``."""
    mapping: dict[str, Any] = {
        "source_id": record.source_id,
        "title": record.title,
        "authors": list(record.authors),
        "year": record.year,
    }
    if record.editors:
        mapping["editors"] = list(record.editors)
    if record.translators:
        mapping["translators"] = list(record.translators)
    if record.other_contributors:
        mapping["other_contributors"] = [
            {"name": name, "role": role} for name, role in record.other_contributors
        ]
    if record.published_date:
        mapping["published_date"] = record.published_date
    if record.journal:
        mapping["container"] = record.journal
    if record.container_title_short:
        mapping["container_title_short"] = record.container_title_short
    if record.subtitle:
        mapping["subtitle"] = record.subtitle
    if record.short_title:
        mapping["short_title"] = record.short_title
    if record.volume:
        mapping["volume"] = record.volume
    if record.issue:
        mapping["issue"] = record.issue
    if record.pages:
        mapping["pages"] = record.pages
    if record.article_number:
        mapping["article_number"] = record.article_number
    if record.edition:
        mapping["edition"] = record.edition
    if record.publisher:
        mapping["publisher"] = record.publisher
    if record.place:
        mapping["place"] = record.place
    if record.institution:
        mapping["institution"] = record.institution
    if record.genre:
        mapping["genre"] = record.genre
    if record.report_number:
        mapping["report_number"] = record.report_number
    if record.organisation_abbreviation:
        mapping["organisation_abbreviation"] = record.organisation_abbreviation
    if record.is_dynamic_web:
        mapping["is_dynamic_web"] = True
    if record.doi:
        mapping["doi"] = record.doi
    if record.url:
        mapping["url"] = record.url
    if record.accessed:
        mapping["accessed"] = record.accessed
    if record.source_type:
        mapping["source_type"] = record.source_type
    if record.isbn:
        mapping["isbn"] = record.isbn
    if record.issn:
        mapping["issn"] = record.issn
    if record.pmid:
        mapping["pmid"] = record.pmid
    if record.arxiv_id:
        mapping["arxiv_id"] = record.arxiv_id
    if record.version:
        mapping["version"] = record.version
    if record.archive:
        mapping["archive"] = record.archive
    if record.archive_id:
        mapping["archive_id"] = record.archive_id
    if record.conference_name:
        mapping["conference_name"] = record.conference_name
    if record.conference_location:
        mapping["conference_location"] = record.conference_location
    if record.conference_date:
        mapping["conference_date"] = record.conference_date
    if record.original_date:
        mapping["original_date"] = record.original_date
    if record.original_title:
        mapping["original_title"] = record.original_title
    if record.handle:
        mapping["handle"] = record.handle
    if record.descriptors:
        mapping["descriptors"] = list(record.descriptors)
    if record.translated_title:
        mapping["translated_title"] = record.translated_title
    if record.part_label:
        mapping["part_label"] = record.part_label
    if record.jurisdiction:
        mapping["jurisdiction"] = record.jurisdiction
    if record.legal_citation:
        mapping["legal_citation"] = record.legal_citation
    if record.court:
        mapping["court"] = record.court
    if record.locator:
        mapping["locator"] = record.locator
    if record.retracted:
        mapping["retracted"] = True
    return source_mapping_to_card(mapping, source_id=record.source_id)


def marker_span_to_cluster(
    span: MarkerSpan,
    *,
    occurrence_id: str,
    position_index: int,
    id_map: Mapping[str, str] | None = None,
    suppress_author: bool = False,
) -> CitationCluster:
    """Convert an Essay Writer ``MarkerSpan`` into a ``camp_cite.CitationCluster``."""
    items: list[CitationItem] = []
    for item in span.items:
        sid = id_map.get(item.source_id, item.source_id) if id_map is not None else item.source_id
        locator = parse_locator(item.page) if item.page else None
        primary_loc = parse_locator(item.primary_locator) if item.primary_locator else None
        secondary = (
            SecondaryRef(
                author=item.primary_author,
                year=item.primary_year or "",
                locator=primary_loc,
            )
            if item.primary_author
            else None
        )
        items.append(
            CitationItem(
                source_id=sid,
                locator=locator,
                secondary_of=secondary,
            )
        )
    return CitationCluster(
        occurrence_id=occurrence_id,
        form=span.form,
        items=tuple(items),
        position_index=position_index,
        suppress_author=suppress_author,
    )


_TRAILING_ORG_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(r"\(([A-Z][A-Z0-9&.\-]{1,15})\)$")
_BARE_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:Jr\.?|Sr\.?|II|III|IV)$")
_TRAILING_ALPHA_RE: Final[re.Pattern[str]] = re.compile(r"([A-Za-z]+)$")
_SENTENCE_SPLIT_CHARS: Final[frozenset[str]] = frozenset(".?!;:\n\r")
_ORG_CONNECTORS: Final[frozenset[str]] = frozenset(
    {
        "of",
        "the",
        "for",
        "and",
        "&",
        "in",
        "on",
        "to",
        "at",
        "by",
        "with",
        "de",
        "del",
        "la",
        "le",
        "les",
        "des",
        "du",
    }
)
_NON_CLAUSE_BREAK_ABBRS: Final[frozenset[str]] = frozenset(
    {
        "dr",
        "prof",
        "mr",
        "mrs",
        "ms",
        "rev",
        "st",
        "jr",
        "sr",
        "ed",
        "eds",
        "al",
        "eg",
        "ie",
        "cf",
        "v",
        "vs",
        "co",
        "corp",
        "inc",
        "ltd",
        "llc",
        "llp",
        "plc",
        "gmbh",
        "dept",
        "univ",
        "assoc",
        "inst",
    }
)


@dataclass(frozen=True)
class CitationSurfacePlan:
    """Structured author/year/title surfaces planned by ``camp_cite`` for one active record."""

    source_id: str
    rendered_authors: tuple[str, ...]
    rendered_years: tuple[str, ...]
    title_only_surfaces: tuple[str, ...]
    year_suffix: str = ""
    is_legislation: bool = False


def _plugin_parse_citations(plugin: StylePlugin, text: str) -> tuple[ParseCandidate, ...]:
    parser = getattr(plugin, "parse_citations", None)
    if not callable(parser):
        return ()
    result: tuple[ParseCandidate, ...] = parser(text)
    return result


def parse_author_date_citations(
    text: str,
    *,
    referencing_style: str | None = None,
) -> tuple[ParseCandidate, ...]:
    """Parse parenthetical and narrative author-date citations through ``camp_cite.StylePlugin``."""
    plugin = get_essay_style(referencing_style)
    return _plugin_parse_citations(plugin, text)


def iter_paren_spans(
    text: str,
    *,
    min_inner: int = 2,
    max_inner: int = 400,
) -> list[tuple[int, int, str]]:
    """Scan top-level balanced parenthetical spans (1-level nesting) via ``camp_cite``."""
    return iter_balanced_paren_spans(text, min_inner=min_inner, max_inner=max_inner)


def quote_spans(text: str) -> list[tuple[int, int]]:
    """Return outer character ranges enclosed in straight or curly double quotes."""
    return find_quote_spans(text, include_delimiters=True)


def strip_possessive_suffix(phrase: str) -> tuple[str, bool]:
    """Split a trailing English possessive suffix (including ``et al.'s``) via ``camp_cite``."""
    stripped = phrase.strip()
    if not stripped:
        return "", False
    base, suffix = _camp_strip_possessive_suffix(stripped)
    if suffix:
        return base.rstrip(), True
    if len(stripped) >= 3 and stripped.endswith((".'s", ".\u2019s", ".'S", ".\u2019S")):
        return stripped[:-2].rstrip(), True
    return stripped, False


def normalize_year_key(year: str) -> str:
    """Normalize a citation year/status token into a style-agnostic lookup key via ``camp_cite``."""
    return normalize_year_token(year)[0]


def no_date_year_key() -> str:
    """Return the canonical style-agnostic lookup key for undated works."""
    return normalize_year_token("n.d.")[0]


def split_trailing_org_acronym(org_name: str) -> tuple[str, str]:
    """Split a trailing parenthetical acronym ``Name (ACR)`` into ``(base, acronym)`` in O(N)."""
    cleaned = org_name.strip()
    if not cleaned or not cleaned.endswith(")"):
        return cleaned, ""
    tail_start = max(0, len(cleaned) - 24)
    match = _TRAILING_ORG_ACRONYM_RE.search(cleaned, tail_start)
    if match is None:
        return cleaned, ""
    return cleaned[: match.start()].rstrip(), match.group(1)


def org_acronyms(org_name: str) -> set[str]:
    """Derive plausible uppercase/mixed acronyms for an organisation name via ``camp_cite``."""
    out: set[str] = set()
    base, explicit_acr = split_trailing_org_acronym(org_name)
    if explicit_acr:
        out.add(explicit_acr)
    if not base:
        return out
    camp_base = _camp_org_acronym(base)
    if len(camp_base) >= 2:
        out.add(camp_base.upper())
    words = [w.strip(".,()[]'\"") for w in base.split() if w.strip(".,()[]'\"")]
    if not words:
        return out
    content = [w for w in words if w.casefold() not in _ORG_CONNECTORS]
    if len(content) >= 2:
        whole_parts = [
            w if (len(w) >= 2 and w.isupper() and w.isalpha()) else w[0].upper()
            for w in content
            if w[0].isalpha()
        ]
        if len("".join(whole_parts)) >= 2:
            out.add("".join(whole_parts))
        split_parts: list[str] = []
        for w in content:
            subs = [s for s in re.split(r"[-/]", w) if s and s[0].isalpha()]
            if len(subs) > 1 and all(s[0].isupper() for s in subs):
                split_parts.extend(s[0].upper() for s in subs)
            elif w[0].isalpha():
                split_parts.append(
                    w if (len(w) >= 2 and w.isupper() and w.isalpha()) else w[0].upper()
                )
        if len("".join(split_parts)) >= 2:
            out.add("".join(split_parts))
    if (
        len(words) == 3
        and words[1].casefold() in {"of", "for"}
        and all(w[0].isalpha() for w in words)
    ):
        out.add(f"{words[0][0].upper()}{words[1][0].lower()}{words[2][0].upper()}")
    return out


def clause_floor_before(
    text: str,
    p_start: int,
    *,
    max_lookback: int = 512,
) -> int:
    """Find the start of the current clause before ``p_start`` in bounded O(1) backward scan."""
    end = min(len(text), max(0, p_start))
    floor = max(0, end - max(0, max_lookback))
    for idx in range(end - 1, floor - 1, -1):
        ch = text[idx]
        if ch not in _SENTENCE_SPLIT_CHARS:
            continue
        if ch == ".":
            before = text[max(0, idx - 16) : idx]
            low_before = before.casefold()
            if low_before.endswith(("et al", "et. al")):
                continue
            word_match = _TRAILING_ALPHA_RE.search(before)
            if word_match is not None:
                tok = word_match.group(1)
                if tok.casefold() in _NON_CLAUSE_BREAK_ABBRS:
                    continue
                if len(tok) == 1 and tok.isupper():
                    continue
        return idx + 1
    return floor


def _extract_rendered_author_and_year(
    rendered: str,
    plugin: StylePlugin,
    *,
    is_legislation: bool,
) -> tuple[list[str], list[str], list[str]]:
    """Extract ``(authors, years, title_only)`` from one rendered parenthetical citation."""
    authors: list[str] = []
    years: list[str] = []
    title_only: list[str] = []
    cleaned = rendered.strip()
    if not cleaned:
        return authors, years, title_only

    candidates = _plugin_parse_citations(plugin, cleaned)
    for cand in candidates:
        for meta in cand.extra.get("parsed_items", ()):
            auth = str(meta.get("author_text") or "").strip()
            yr = str(meta.get("year_raw") or "").strip()
            if auth and not _BARE_GEN_SUFFIX_RE.fullmatch(auth):
                authors.append(auth)
            if yr:
                years.append(yr)

    inner = cleaned[1:-1].strip() if cleaned.startswith("(") and cleaned.endswith(")") else cleaned
    if is_legislation and inner:
        title_only.append(inner)

    if not authors and inner:
        matches = list(_CAMP_YEAR_CORE_RE.finditer(inner))
        if matches and matches[-1].end() == len(inner):
            last_m = matches[-1]
            head = inner[: last_m.start()].strip(" ,")
            yr_tok = (last_m.group(1) or last_m.group(2) or "").strip()
            if head and not _BARE_GEN_SUFFIX_RE.fullmatch(head):
                authors.append(head)
            if yr_tok:
                years.append(yr_tok)
        elif cleaned.startswith("(") and cleaned.endswith(")"):
            title_only.append(inner)

    return authors, years, title_only


def plan_citation_surfaces(
    records: Sequence[EvidenceRecord],
    *,
    referencing_style: str | None = None,
) -> dict[str, CitationSurfacePlan]:
    """Plan disambiguated author, year, and title-only citation surfaces once via ``camp_cite``."""
    canon_style = normalize_essay_style(referencing_style)
    plugin = get_essay_style(canon_style)
    cards = [evidence_record_to_source_card(rec) for rec in records]
    plan = plugin.plan_document(cards) if cards else None
    fallback_nd = no_date_year_key()

    out: dict[str, CitationSurfacePlan] = {}
    for rec in records:
        is_leg = normalize_source_type(rec.source_type or "") == SourceType.LEGISLATION
        year_suffix = plan.year_suffixes.get(rec.source_id, "") if plan is not None else ""
        base_year_raw = rec.year.strip() or fallback_nd
        base_year_norm = normalize_year_key(base_year_raw) or fallback_nd

        rendered_authors: list[str] = []
        rendered_years: list[str] = [base_year_raw]
        title_only: list[str] = []

        if year_suffix and not base_year_norm.endswith(year_suffix):
            rendered_years.append(f"{base_year_norm}{year_suffix}")

        if plan is not None:
            cluster = CitationCluster(
                occurrence_id="first",
                form="parenthetical",
                items=(CitationItem(source_id=rec.source_id),),
                position_index=0,
            )
            try:
                rendered = plugin.render_cluster(cluster, plan).inline_text.strip()
            except ValueError:
                rendered = ""
            if rendered:
                r_auth, r_yr, r_title = _extract_rendered_author_and_year(
                    rendered, plugin, is_legislation=is_leg
                )
                rendered_authors.extend(r_auth)
                rendered_years.extend(r_yr)
                title_only.extend(r_title)

        if is_leg:
            for legal_surface in (rec.short_title.strip(), rec.title.strip()):
                if legal_surface:
                    title_only.append(legal_surface)

        out[rec.source_id] = CitationSurfacePlan(
            source_id=rec.source_id,
            rendered_authors=tuple(dict.fromkeys(a for a in rendered_authors if a)),
            rendered_years=tuple(dict.fromkeys(y for y in rendered_years if y)),
            title_only_surfaces=tuple(dict.fromkeys(t for t in title_only if t)),
            year_suffix=year_suffix,
            is_legislation=is_leg,
        )
    return out
