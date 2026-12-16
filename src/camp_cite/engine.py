"""Standalone Camp Cite generate(), check(), and convert() engine (zero essay_writer imports)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from camp_cite.coerce import (
    mapping_to_source_card,
    normalize_source_type,
    strip_control_and_bidi,
)
from camp_cite.docx_io import (
    DocxConvertedReference,
    DocxDocumentSnapshot,
    DocxParagraph,
    DocxRefusalError,
    DocxSpanReplacement,
    convert_docx_copy,
    is_appendix_stop_line,
    is_reference_heading_line,
    read_docx,
    reject_symlink_chain,
    write_references_docx,
)
from camp_cite.identifiers import canonical_doi, canonical_url, is_doi_url
from camp_cite.model import (
    BibliographyLayout,
    CheckCoverage,
    CheckIssue,
    CheckReport,
    CitationCluster,
    CitationItem,
    ConvertReport,
    DocumentCitationPlan,
    FieldProvenance,
    Locator,
    MetadataResolver,
    ParseCandidate,
    ReferenceEntry,
    SourceCard,
    SourceType,
    SourceVerifier,
    TextRun,
    Verdict,
)
from camp_cite.names import (
    AUTHOR_PARTICLES,
    fold_sort_text,
    is_organisation_name,
    is_surname_particle,
)
from camp_cite.pages import parse_locator
from camp_cite.registry import get_style
from camp_cite.styles._parse_common import (
    PAGE_SPAN_PATTERN,
    extract_narrative_author_span,
    find_double_quoted_spans,
    is_plausible_author_phrase,
    is_strictly_inside_quotes,
    iter_balanced_paren_spans,
    lead_author_key,
    normalize_year_token,
    org_acronym,
    parse_reference_author_slot,
)
from camp_cite.styles.apa7 import RESERVED_SOURCE_TYPES, is_supported_source_type
from camp_cite.styles.apa7._authors import (
    format_initials as _apa_format_initials,
)
from camp_cite.styles.apa7._authors import (
    strip_leading_article as _apa_strip_leading_article,
)
from camp_cite.styles.base import BaseStylePlugin
from camp_cite.styles.harvard_au._authors import (
    format_initials_stacked as _unsw_format_initials,
)
from camp_cite.styles.harvard_au._authors import (
    is_unsw_title_led_av as _is_unsw_title_led_av,
)
from camp_cite.styles.harvard_au._authors import (
    strip_leading_article as _unsw_strip_leading_article,
)
from camp_cite.styles.harvard_au._extended import (
    _resolve_au_jurisdiction_label as _unsw_resolve_au_jurisdiction,
)
from camp_cite.styles.harvard_au._parse import (
    split_unsw_author_year as _split_unsw_author_year,
)
from camp_cite.styles.harvard_ctr._authors import (
    given_initials as _harvard_given_initials,
)
from camp_cite.styles.harvard_ctr._authors import (
    is_ctr_film_or_tv_title_led as _is_ctr_film_or_tv_title_led,
)

# ---------------------------------------------------------------------------
# Strictly linear-time regexes (bounded windows & possessive quantifiers)
# ---------------------------------------------------------------------------

_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YMD_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ISO_YM_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(\d{2})$"
)
_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(\d{1,4})$", re.IGNORECASE
)
_CIRCA_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^ca\.\s*+(\d{1,4})\b", re.IGNORECASE)
_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\b")
_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(r"\[missing[^\]]{0,60}\]", re.IGNORECASE)

_PAREN_WINDOW_RE: Final[re.Pattern[str]] = re.compile(r"\(([^()]{4,220})\)")
_YEAR_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)((?:(?:ca\.\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?)(?!\d)"
    r"|\b(n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_SECONDARY_IN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(as\s++)?cited\s++in\b",
    re.IGNORECASE,
)
_CITATION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:see\s++also|see|e\.g\.,?|cf\.|compare|for\s++example,?|also|quoted\s++in)\s++",
    re.IGNORECASE,
)
_PAGE_PINPOINT_RE: Final[re.Pattern[str]] = re.compile(
    rf"\b(pp?\.\s*+{PAGE_SPAN_PATTERN})",
    re.IGNORECASE,
)
_DOUBLE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r",,|(?<!\.)\.\.(?!\.)|,\s*+\)|\(\s*+,")
_AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(r"\bAvailable\s++at\s*+:", re.IGNORECASE)
_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:[^()]{1,60}\)",
    re.IGNORECASE,
)
_RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{0,40}\bfrom\s++https?://",
    re.IGNORECASE,
)
_UNSW_AI_RETRIEVED_END_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{1,40},\s*+from\s++https?://[^\s<>\"']{4,300}$",
    re.IGNORECASE,
)
_UNSW_AI_BARE_URL_END_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:Large\s++language\s++model|Generative\s++AI[^\]]{0,40})\][^\n]{0,200},\s*+https?://[^\s<>\"']{4,300}$",
    re.IGNORECASE,
)
_UNSW_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:accessed|viewed)\s++(?:\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_UNSW_ANGLE_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"<(https?://[^\s<>\"']{4,300})>",
    re.IGNORECASE,
)
_UNSW_VOL_NO_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+vol\.\s*+\d{1,5}(?:,\s*+no\.\s*+[A-Za-z0-9/-]{1,20})?",
    re.IGNORECASE,
)
_UNSW_DOI_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+doi:\s*+10\.\d{4,9}/",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_THESIS_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2018][^'\u2018\u2019]{2,260}['\u2019],\s*+(?:unpublished\s++)?(?:phd|dphil|doctoral|master'?s|masters|honours|ma|msc|mphil|undergraduate)\s++(?:thesis|dissertation)\b",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_CONF_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019],\s*+(?:paper\s++presented\s++at\b|conference\s++paper(?=[,.]|$))",
    re.IGNORECASE,
)
_UNSW_PROCEEDINGS_IN_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019],\s*+in\s++",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_SOCIAL_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2018][^'\u2018\u2019]{2,260}['\u2019],\s*+(?:(?i:social\s++media)|[A-Za-z0-9/ .-]{1,40})\s++(?-i:post|tweet|status\s++update|reel|video)(?=[,.\s]|$)",
)
_UNSW_FILM_AFTER_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:motion\s++picture|feature\s++film|film|movie|documentary)(?=[,.]|$)",
    re.IGNORECASE,
)
_LEGAL_CASE_REPORTER_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?!['\u2018])[^\n]{2,160}?\bv\.?\s++[^\n]{2,120}?\s++(?:\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++[A-Z]|\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z][A-Za-z0-9]{1,14}\b)"
)
_AU_LEGAL_CASE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?!['\u2018])[^\n]{2,160}?\bv\.?\s++[^,\n]{2,120}?\s++(?:\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++|\[(?:1[5-9]\d{2}|20\d{2})\]\s++)(?:CLR|HCA|FCA|FCAFC|ALR|FCR|FLR|NSWLR|NSWCA|NSWSC|VR|VSCA|VSC|Qd\s++R|QCA|QSC|SASR|SASC|WAR|WASCA|Tas\s++R|ACTLR|NTLR|FamCA|FedCFamC1F|FedCFamC2F|FedCFamC1A|AATA)\b"
)
_AU_LEGAL_STATUTE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Z][^\n]{2,160}\b(?:Act|Ordinance|Regulations?|Bill)\b[^\n]{0,40}\s++\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\)\.?$",
    re.IGNORECASE,
)
_AU_JURIS_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"^\(\s*+(?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\s*+\)$",
    re.IGNORECASE,
)
_JURIS_TAIL_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"^\(\s*+(?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT|UK|HK|US|EU|CN)\s*+\)",
    re.IGNORECASE,
)
_BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"(?<!/)doi:\s*+10\.", re.IGNORECASE)
_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,180}\.(?:\s*+$|\s*+\(Accessed)",
    re.IGNORECASE,
)
_PUBLISHER_CITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\.\s++)([A-Z][A-Za-z.\s-]{1,28}(?:,\s*+[A-Z]{2})?)\s*+:\s++([A-Z][A-Za-z0-9&'\s-]{1,48})\.",
)
_AUTHOR_AND_RE: Final[re.Pattern[str]] = re.compile(r"\band\b")
_AUTHOR_AMP_RE: Final[re.Pattern[str]] = re.compile(r"&")
_ET_AL_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_NARRATIVE_YEAR_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?P<abbr>[A-Z][A-Z0-9&.\-]{1,15}),\s*+)?"
    r"(?P<year>(?:(?:(?i:ca\.)\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?|(?i:n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?))"
    r"(?![A-Za-z0-9])",
)
_WORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z\u00C0-\u024F'-]{2,40}")

_NON_AUTHOR_FIRST_WORDS: Final[frozenset[str]] = frozenset(
    {
        "in",
        "since",
        "from",
        "around",
        "about",
        "during",
        "between",
        "circa",
        "ca",
        "born",
        "died",
        "founded",
        "est",
        "aged",
        "until",
        "before",
        "after",
        "by",
        "for",
        "of",
        "on",
        "at",
        "to",
        "over",
        "under",
        "near",
        "through",
        "figure",
        "fig",
        "table",
        "section",
        "chapter",
        "appendix",
        "appendices",
        "annex",
        "phase",
        "stage",
        "step",
        "version",
        "page",
        "pp",
        "gdp",
        "budget",
        "survey",
        "report",
        "act",
        "policy",
        "strategy",
        "model",
        "framework",
        "theory",
        "hypothesis",
        "example",
        "data",
        "evidence",
        "study",
        "review",
        "results",
        "result",
        "conclusion",
        "conclusions",
        "introduction",
        "discussion",
        "methods",
        "methodology",
        "abstract",
        "summary",
        "analysis",
        "findings",
        "finding",
        "overview",
        "background",
        "context",
        "plan",
        "draft",
        "chart",
        "graph",
        "box",
        "note",
        "part",
        "unit",
        "term",
        "level",
        "band",
        "group",
        "sample",
        "period",
        "decade",
        "century",
        "year",
        "years",
        "the",
        "this",
        "that",
        "these",
        "those",
        "a",
        "an",
        "and",
        "or",
        "but",
        "as",
        "if",
        "when",
        "while",
        "where",
        "with",
        "without",
        "winter",
        "summer",
        "spring",
        "autumn",
        "fall",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)

_PROSE_CLAUSE_MARKERS: Final[tuple[str, ...]] = (
    " was ",
    " were ",
    " is ",
    " are ",
    " rose ",
    " fell ",
    " had ",
    " have ",
    " has ",
    " changed ",
    " alone",
    " percent",
    "%",
    "=",
    "<",
    ">",
)

_NON_REGISTRY_TITLE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.LEGISLATION,
        SourceType.CASE_LAW,
        SourceType.SOCIAL_MEDIA,
        SourceType.SOFTWARE,
        SourceType.AUDIOVISUAL,
        SourceType.STANDARD,
    }
)

_APA_LEGAL_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bU\.S\.C\.|\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b|\bc\.\s*+\d{1,4}\b|\bCap\.\s*+\d{1,5}\b"
    r"|\b(?:UKSC|UKHL|EWCA|EWHC|UKUT|UKPC|HKCFA|HKCFAR|HKCA|HKCFI|HCA|FCA|CLR|FCAFC|FCR|NSWLR|VR|ALR|FLR|SASR|WAR|QCA|NSWCA|VSCA|FamCA|FedCFamC1F|FedCFamC2F|FedCFamC1A)\b"
    r"|\bECLI:EU:[CT]:|\bCase\s++[CT]-\d{1,5}/\d{2,4}\b|\bOrder\s++No\.\s*+\d{1,5}\b"
    r"|（(?:1[89]\d{2}|20\d{2})）[^.\n]{1,40}号"
    r"|\b(?:Act|Ordinance|Regulations?)\s++(?:1[6-9]\d{2}|20\d{2})\b"
    r"|\bRegulation\s++\(EU\)\s++\d{4}/\d{1,5}\b"
    r"|^[A-Z][A-Za-z0-9\s().'-]{1,60}\s++v\.?\s++[A-Z][A-Za-z0-9\s().'-]{1,60},)",
)
_CTR_SOCIAL_AFTER_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++['\u2018]",
)
_CTR_SOCIAL_PLATFORM_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019]\s++\[[^\]\n]{1,60}\]",
)
_FREE_TEXT_EXTENDED_BRACKET_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:Film|Computer\s++program|Computer\s++software|Mobile\s++app"
    r"|Large\s++language\s++model|Generative\s++AI[^\]]{0,30}|Data\s?set"
    r"|Audio\s++podcast(?:\s++episode)?|Podcast|TV\s++series(?:\s++episode)?"
    r"|Video|Webinar|Post|Status\s++update|Image\s++attached|Video\s++attached"
    r"|Conference\s++presentation|Poster\s++(?:session|presentation))\]",
    re.IGNORECASE,
)
_FREE_TEXT_EXTENDED_AV_ROLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bDirected\s++by\b|\((?:Directors?|Executive\s++Producers?|Producers?|Hosts?|Writers?|Writer\s++&\s++Director)\))",
    re.IGNORECASE,
)
_FREE_TEXT_SOCIAL_OR_LEGAL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^@[A-Za-z0-9_.-]{1,60}\.?\s++\("
    r"|\[@[^\s\]]{1,60}\]|\b(?:u|r)/[A-Za-z0-9_-]{2,40}\b"
    r"|\b\d{1,4}\s++(?:U\.S\.|Stat\.|F\.(?:2d|3d|4th))\s++\d{1,5}\b"
    r"|\bPub\.\s*+L\.\s*+(?:No\.\s*+)?\d+"
    r"|\b(?:UKSC|UKHL|EWCA|EWHC|UKUT|UKPC|HKCFA|HKCFAR|HKCA|HKCFI|HCA|FCA|CLR|FCAFC|FCR|NSWLR|VR|ALR|FLR|SASR|WAR|QCA|NSWCA|VSCA|FamCA|ECLI:EU:|U\.S\.C\.|Cap\.\s*+\d+|Order\s++No\.\s*+\d+)\b"
    r"|\bCase\s++[CT]-\d{1,5}/\d{2,4}\b"
    r"|（(?:1[89]\d{2}|20\d{2})）[^.\n]{1,40}号"
    r"|^(?:Regulation|Directive)\s++\((?:EU|EC|EEC)\)\s++\d{4}/\d{1,5}\b"
    r"|^['\u2018]?[A-Z][^.\n]{1,120}\b(?:Act|Ordinance)\s++(?:1[6-9]\d{2}|20\d{2})(?:,\s*+c\.\s*+\d+|\s++\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\))"
    r"|^['\u2018][^\n]{1,200}\s++v\.?\s++)",
)


def _strip_trailing_bracket_qual(text: str) -> str:
    """Strip a trailing ``[...]`` qualifier (e.g. ``[@NASA]``, ``[Shoplifters]``) in O(1) time."""
    s = text.rstrip()
    if not s.endswith("]"):
        return s
    open_idx = s.rfind("[", max(0, len(s) - 122), len(s) - 1)
    if open_idx <= 0:
        return s
    return s[:open_idx].rstrip()


_STATUTE_TAIL_LOCATOR_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:§{1,2}|ss?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?|paras?\.|pp?\.)\s*+[\w.\-–—()]+$",
    re.IGNORECASE,
)
_LEGAL_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[\[\(（]\s*+(1[5-9]\d{2}|20\d{2})\s*+[\]\)）]|:(1[5-9]\d{2}|20\d{2}):|\b(1[5-9]\d{2}|20\d{2})\b)"
)
_TRAILING_COURT_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\([^()]{2,80}\b(1[5-9]\d{2}|20\d{2})[a-z]?\s*+\)\.?$"
)
_LEADING_INIT_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:[A-Z]\.(?:[-\u2010\u2011][A-Z]\.)?\s++)+(?=[A-Za-z\u00C0-\u024F])"
    r"|(?:[A-Z](?:[-\u2010\u2011][A-Z])?\s++)+(?=[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]))"
)
_INVERTED_INITS_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[A-Z]\.?(?:[-\u2010\u2011][A-Z]\.?)?\s*+){1,5}$"
)


def _is_ctr_social_ref_line(text: str) -> bool:
    m = _CTR_SOCIAL_AFTER_YEAR_RE.search(text)
    if m is None:
        return False
    rest = text[m.end() - 1 :]
    avail_idx = rest.casefold().find("available at:")
    window = rest[:avail_idx] if avail_idx > 0 else rest
    tail_m = _CTR_SOCIAL_PLATFORM_TAIL_RE.search(window)
    if tail_m is None:
        return False
    # Exclude [Preprint] / thesis brackets which are normal academic works
    bracket_low = tail_m.group(0).casefold()
    if any(tok in bracket_low for tok in ("preprint", "thesis", "dissertation")):
        return False
    return True


def _is_ctr_roman_case_line(text: str) -> bool:
    if not text.startswith(("'", "\u2018")):
        return False
    return bool(_APA_LEGAL_REF_RE.search(text)) or bool(re.search(r"\bv\.?\s++[A-Z]", text[:220]))


def _is_unparsed_extended_reference(text: str) -> bool:
    """True when a free-text reference line has extended-type cues that free-text parsers cannot reconstruct cleanly."""
    return bool(
        _FREE_TEXT_SOCIAL_OR_LEGAL_RE.search(text)
        or _FREE_TEXT_EXTENDED_BRACKET_RE.search(text)
        or _FREE_TEXT_EXTENDED_AV_ROLE_RE.search(text)
        or _is_ctr_social_ref_line(text)
    )


_EMBEDDED_YEAR_SIMPLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)(?:1[5-9]\d{2}|20\d{2})(?!\d)"
)


# ---------------------------------------------------------------------------
# Public Engine Result Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GeneratedSourceOutput:
    """Rendered parenthetical, narrative, and bibliography output for one source."""

    source_id: str
    parenthetical: str
    narrative: str
    parenthetical_runs: tuple[TextRun, ...]
    narrative_runs: tuple[TextRun, ...]
    reference: ReferenceEntry
    field_provenance: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    missing_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.field_provenance, MappingProxyType):
            object.__setattr__(
                self, "field_provenance", MappingProxyType(dict(self.field_provenance))
            )


@dataclass(frozen=True)
class GenerateResult:
    """Structured output of ``camp_cite.generate()``."""

    style_id: str
    style_display_name: str
    heading: str
    layout: BibliographyLayout
    entries: tuple[ReferenceEntry, ...] = ()
    citations: tuple[GeneratedSourceOutput, ...] = ()
    before_you_submit: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    output_docx: str = ""
    used_online_lookup: bool = False
    summary: str = ""


@dataclass(frozen=True)
class TextDraftInput:
    """Plain-text draft input for ``camp_cite.check()`` when no ``.docx`` file is used."""

    body: str = ""
    references: str = ""
    title: str = ""


# ---------------------------------------------------------------------------
# Input Normalization & Optional Resolution Helpers
# ---------------------------------------------------------------------------


def _clean_str(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def _is_truthy_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().casefold() == "true"
    return False


def _resolve_source_type(raw_type: str) -> SourceType:
    return normalize_source_type(raw_type)


def _looks_like_doi_string(raw: str) -> bool:
    text = raw.strip()
    low = text.casefold()
    return low.startswith(("10.", "doi:")) or is_doi_url(text)


def _tag_user_provenance(card: SourceCard) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    checks: tuple[tuple[str, bool], ...] = (
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("translators", bool(card.translators)),
        ("other_contributors", bool(card.other_contributors)),
        ("published_date", card.published_date is not None),
        ("accessed_date", card.accessed_date is not None),
        ("original_date", card.original_date is not None),
        ("conference_date", card.conference_date is not None),
        ("title", bool(card.title.strip())),
        ("subtitle", bool(card.subtitle.strip())),
        ("original_title", bool(card.original_title.strip())),
        ("short_title", bool(card.short_title.strip())),
        ("translated_title", bool(card.translated_title.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("container_title_short", bool(card.container_title_short.strip())),
        ("collection_title", bool(card.collection_title.strip())),
        ("volume_title", bool(card.volume_title.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("supplement", bool(card.supplement.strip())),
        ("pages", bool(card.pages.strip())),
        ("article_number", bool(card.article_number.strip())),
        ("edition", bool(card.edition.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("institution", bool(card.institution.strip())),
        ("genre", bool(card.genre.strip())),
        ("report_number", bool(card.report_number.strip())),
        ("version", bool(card.version.strip())),
        ("archive", bool(card.archive.strip())),
        ("archive_id", bool(card.archive_id.strip())),
        ("conference_name", bool(card.conference_name.strip())),
        ("conference_location", bool(card.conference_location.strip())),
        ("handle", bool(card.handle.strip())),
        ("descriptors", bool(card.descriptors)),
        ("part_label", bool(card.part_label.strip())),
        ("jurisdiction", bool(card.jurisdiction.strip())),
        ("legal_citation", bool(card.legal_citation.strip())),
        ("court", bool(card.court.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
        ("isbn", bool(card.isbn.strip())),
        ("issn", bool(card.issn.strip())),
        ("pmid", bool(card.pmid.strip())),
        ("pmcid", bool(card.pmcid.strip())),
        ("arxiv_id", bool(card.arxiv_id.strip())),
    )
    for key, present in checks:
        if present and key not in prov:
            prov[key] = FieldProvenance.USER_SUPPLIED
    return replace(card, field_provenance=prov)


def _card_from_input(
    raw: SourceCard | Mapping[str, Any] | str, index: int
) -> tuple[SourceCard, bool]:
    """Convert one input into ``(SourceCard, was_bare_lookup_string)``."""
    default_id = f"S{index + 1}"
    if isinstance(raw, SourceCard):
        sid = raw.source_id.strip() or default_id
        card = replace(raw, source_id=sid) if sid != raw.source_id else raw
        return _tag_user_provenance(card), False

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError(f"Source entry #{index + 1} cannot be empty.")
        if _looks_like_doi_string(text):
            doi = canonical_doi(text)
            if doi:
                return (
                    SourceCard(
                        source_id=default_id,
                        source_type=SourceType.JOURNAL_ARTICLE,
                        doi=doi,
                        field_provenance={"doi": FieldProvenance.USER_SUPPLIED},
                    ),
                    True,
                )
        if text.casefold().startswith(("http://", "https://")):
            url = canonical_url(text) or text
            return (
                SourceCard(
                    source_id=default_id,
                    source_type=SourceType.WEBPAGE,
                    url=url,
                    field_provenance={"url": FieldProvenance.USER_SUPPLIED},
                ),
                True,
            )
        return (
            SourceCard(
                source_id=default_id,
                source_type=SourceType.OTHER,
                title=text,
                field_provenance={"title": FieldProvenance.USER_SUPPLIED},
            ),
            True,
        )

    if not isinstance(raw, Mapping):
        raise TypeError(f"Unsupported source entry type at index {index}: {type(raw).__name__}")

    sid = _clean_str(raw.get("source_id")) or default_id
    card = mapping_to_source_card(raw, source_id=sid)
    return _tag_user_provenance(card), False


def _merge_resolved_card(
    user_card: SourceCard,
    resolved: SourceCard,
    *,
    allow_source_type_override: bool = False,
) -> SourceCard:
    """Fill only missing fields on ``user_card`` from ``resolved``, tagging provenance."""
    prov: dict[str, FieldProvenance | str] = dict(user_card.field_provenance)
    updates: dict[str, Any] = {}

    def _fill(field_name: str, user_val: Any, res_val: Any) -> None:
        if not user_val and res_val:
            updates[field_name] = res_val
            prov[field_name] = resolved.field_provenance.get(field_name, FieldProvenance.INFERRED)

    if (
        user_card.source_type == SourceType.OTHER or allow_source_type_override
    ) and resolved.source_type != SourceType.OTHER:
        updates["source_type"] = resolved.source_type
        prov["source_type"] = resolved.field_provenance.get("source_type", FieldProvenance.INFERRED)
    _fill("authors", user_card.authors, resolved.authors)
    _fill("editors", user_card.editors, resolved.editors)
    _fill("translators", user_card.translators, resolved.translators)
    _fill("published_date", user_card.published_date, resolved.published_date)
    _fill("title", user_card.title.strip(), resolved.title.strip())
    _fill("subtitle", user_card.subtitle.strip(), resolved.subtitle.strip())
    _fill("container_title", user_card.container_title.strip(), resolved.container_title.strip())
    _fill(
        "container_title_short",
        user_card.container_title_short.strip(),
        resolved.container_title_short.strip(),
    )
    _fill("volume", user_card.volume.strip(), resolved.volume.strip())
    _fill("issue", user_card.issue.strip(), resolved.issue.strip())
    _fill("pages", user_card.pages.strip(), resolved.pages.strip())
    _fill("article_number", user_card.article_number.strip(), resolved.article_number.strip())
    _fill("edition", user_card.edition.strip(), resolved.edition.strip())
    _fill("publisher", user_card.publisher.strip(), resolved.publisher.strip())
    _fill("publisher_place", user_card.publisher_place.strip(), resolved.publisher_place.strip())
    _fill("institution", user_card.institution.strip(), resolved.institution.strip())
    _fill("genre", user_card.genre.strip(), resolved.genre.strip())
    _fill("report_number", user_card.report_number.strip(), resolved.report_number.strip())
    _fill("version", user_card.version.strip(), resolved.version.strip())
    _fill("archive", user_card.archive.strip(), resolved.archive.strip())
    _fill("arxiv_id", user_card.arxiv_id.strip(), resolved.arxiv_id.strip())
    _fill("accessed_date", user_card.accessed_date, resolved.accessed_date)
    _fill("original_date", user_card.original_date, resolved.original_date)
    _fill("doi", user_card.doi.strip(), resolved.doi.strip())
    _fill("url", user_card.url.strip(), resolved.url.strip())
    if resolved.retracted and not user_card.retracted:
        updates["retracted"] = True
        if resolved.retraction_doi:
            updates["retraction_doi"] = resolved.retraction_doi
    updates["field_provenance"] = prov
    return replace(user_card, **updates)


def _needs_resolution(card: SourceCard) -> bool:
    stype = normalize_source_type(card.source_type)
    # Never send non-registry source titles (legal/social/software/AV/standards) to Crossref/OpenAlex.
    if stype in _NON_REGISTRY_TITLE_TYPES:
        return bool(card.doi.strip()) and not (
            card.authors and card.published_date is not None and card.title.strip()
        )
    return not (card.authors and card.published_date is not None and card.title.strip()) or (
        stype == SourceType.JOURNAL_ARTICLE and not card.container_title.strip()
    )


def _missing_fields_for_style(
    card: SourceCard,
    *,
    style_id: str,
    was_bare_offline: bool,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], list[str]]:
    """Return ``(missing_field_names, before_you_submit_items)`` for one card."""
    missing: list[str] = []
    checklist: list[str] = []
    label = card.source_id
    stype = normalize_source_type(card.source_type)

    if card.retracted:
        notice = f" (notice DOI: {card.retraction_doi})" if card.retraction_doi else ""
        checklist.append(
            f"{label}: This work is flagged as retracted{notice} — verify whether it should be cited."
        )

    if was_bare_offline:
        checklist.append(
            f"{label}: Generated offline from an identifier/title only — supply full bibliographic details or enable online lookup."
        )

    is_legal = stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
    is_ctr_film = (
        style_id == "harvard_ctr"
        and stype == SourceType.AUDIOVISUAL
        and _is_ctr_film_or_tv_title_led(
            {
                "source_type": stype.value,
                "raw_source_type": card.raw_source_type,
                "genre": card.genre,
                "container": card.container_title,
                "part_label": card.part_label,
                "other_contributors": [{"role": c.role} for c in card.other_contributors],
            }
        )
    )
    is_unsw_title_led = (
        style_id == "harvard_au" and stype == SourceType.AUDIOVISUAL and _is_unsw_title_led_av(card)
    )
    has_creator = bool(
        card.authors
        or card.editors
        or (stype == SourceType.AUDIOVISUAL and (card.other_contributors or card.handle.strip()))
        or (stype == SourceType.SOCIAL_MEDIA and card.handle.strip())
    )
    if not is_legal and not is_ctr_film and not is_unsw_title_led and not has_creator:
        missing.append("authors")
        if stype in {SourceType.WEBPAGE, SourceType.NEWS_ARTICLE, SourceType.SOCIAL_MEDIA}:
            checklist.append(
                f"{label}: No author or organisation provided — confirm whether an author or organisation should be credited."
            )
        else:
            checklist.append(
                f"{label}: Missing author or organisation name — add the author(s) before submitting."
            )

    has_embedded_legal_year = is_legal and (
        bool(card.legal_citation.strip()) or bool(_EMBEDDED_YEAR_SIMPLE_RE.search(card.title))
    )
    has_conf_date = (
        stype == SourceType.CONFERENCE_PAPER
        and card.conference_date is not None
        and card.conference_date.year is not None
    )
    if (
        not has_embedded_legal_year
        and not has_conf_date
        and (
            card.published_date is None
            or (card.published_date.status == "no_date" and not ignore_explicit_no_date)
        )
    ):
        missing.append("year")
        checklist.append(
            f"{label}: Missing publication year — confirm the date or verify that 'no date' / 'n.d.' is intended."
        )

    if not card.title.strip() and not (is_legal and card.legal_citation.strip()):
        missing.append("title")
        checklist.append(f"{label}: Missing title — add the full title of the work.")

    if stype == SourceType.JOURNAL_ARTICLE:
        if not card.container_title.strip():
            missing.append("journal")
            checklist.append(f"{label}: Missing journal name.")
        is_unpublished_status = card.published_date is not None and card.published_date.status in {
            "in_press",
            "forthcoming",
            "advance_online",
        }
        if not card.volume.strip() and not card.doi.strip() and not is_unpublished_status:
            missing.append("volume")
            checklist.append(
                f"{label}: Missing volume/pages or DOI — check the published article details."
            )
    elif stype == SourceType.BOOK:
        if style_id in {"harvard_ctr", "harvard_au"} and not card.publisher_place.strip():
            missing.append("publisher_place")
            style_lbl = (
                "Harvard (Australian / UNSW)"
                if style_id == "harvard_au"
                else "Harvard (Cite Them Right, UK)"
            )
            checklist.append(
                f"{label}: Missing city/place of publication (required for books in {style_lbl})."
            )
        if not card.publisher.strip():
            missing.append("publisher")
            checklist.append(f"{label}: Missing publisher name.")
    elif stype == SourceType.BOOK_CHAPTER:
        if not card.container_title.strip():
            missing.append("book_title")
            checklist.append(f"{label}: Missing edited book title for this book chapter.")
        if not card.editors:
            missing.append("editors")
            checklist.append(f"{label}: Missing book editor(s) for this chapter.")
        if not card.pages.strip():
            missing.append("pages")
            checklist.append(f"{label}: Missing chapter page range.")
        if style_id in {"harvard_ctr", "harvard_au"} and not card.publisher_place.strip():
            missing.append("publisher_place")
            style_lbl = (
                "Harvard (Australian / UNSW)"
                if style_id == "harvard_au"
                else "Harvard (Cite Them Right, UK)"
            )
            checklist.append(
                f"{label}: Missing city/place of publication (required in {style_lbl})."
            )
        if not card.publisher.strip():
            missing.append("publisher")
            checklist.append(f"{label}: Missing publisher name.")
    elif stype == SourceType.WEBPAGE:
        if (
            style_id == "harvard_ctr"
            and card.url.strip()
            and not card.doi.strip()
            and card.accessed_date is None
        ):
            missing.append("accessed_date")
            checklist.append(
                f"{label}: Missing accessed date for webpage (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
            )
    elif stype == SourceType.SOCIAL_MEDIA:
        if not card.url.strip() and not card.doi.strip():
            missing.append("url")
            checklist.append(
                f"{label}: Missing URL for social media post — unarchived/ephemeral posts without a recoverable URL are generally treated as in-text personal communications rather than reference-list entries."
            )
        elif (
            style_id == "harvard_ctr"
            and card.url.strip()
            and not card.doi.strip()
            and card.accessed_date is None
        ):
            missing.append("accessed_date")
            checklist.append(
                f"{label}: Missing accessed date for online social media post (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
            )
    elif is_legal:
        is_au_statute_complete = (
            style_id == "harvard_au"
            and stype == SourceType.LEGISLATION
            and bool(card.title.strip())
            and _unsw_resolve_au_jurisdiction(card.jurisdiction)[1]
        )
        if not card.legal_citation.strip() and not is_au_statute_complete:
            missing.append("legal_citation")
            checklist.append(
                f"{label}: Missing official statutory, neutral, reporter, or docket citation ('legal_citation') — verify against the primary legal source."
            )
        if (
            style_id == "harvard_ctr"
            and card.url.strip()
            and not card.doi.strip()
            and card.accessed_date is None
        ):
            missing.append("accessed_date")
            checklist.append(
                f"{label}: Missing accessed date for online legal source (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
            )
    elif stype == SourceType.THESIS:
        if not card.institution.strip() and not card.publisher.strip():
            missing.append("institution")
            checklist.append(f"{label}: Missing awarding university/institution.")
    elif stype in {
        SourceType.SOFTWARE,
        SourceType.AUDIOVISUAL,
        SourceType.DATASET,
        SourceType.STANDARD,
        SourceType.CONFERENCE_PAPER,
    }:
        if (
            style_id == "harvard_ctr"
            and card.url.strip()
            and not card.doi.strip()
            and card.accessed_date is None
        ):
            missing.append("accessed_date")
            checklist.append(
                f"{label}: Missing accessed date for online source (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
            )

    if (
        style_id == "harvard_au"
        and card.url.strip()
        and not card.doi.strip()
        and card.accessed_date is None
        and "accessed_date" not in missing
    ):
        missing.append("accessed_date")
        checklist.append(
            f"{label}: Missing accessed date for online source (Harvard (Australian / UNSW) includes ', accessed Day Month Year, <URL>.')."
        )

    if style_id == "apa7" and (
        stype in RESERVED_SOURCE_TYPES or not is_supported_source_type(stype)
    ):
        checklist.append(
            f"{label}: Source type '{stype.value}' used the general APA 7th fallback template — verify formatting against the APA 7th manual."
        )

    return tuple(missing), checklist


# ---------------------------------------------------------------------------
# Standalone generate()
# ---------------------------------------------------------------------------


def generate(
    sources: Sequence[SourceCard | Mapping[str, Any] | str],
    *,
    style_id: str = "harvard_ctr",
    resolver: MetadataResolver | None = None,
    output_docx: Path | str | None = None,
    overwrite: bool = False,
) -> GenerateResult:
    """Generate in-text citations and an ordered, styled References list for ``sources``.

    Offline by default: never makes network requests when ``resolver is None``.
    Zero inline ``[missing ...]`` placeholders are emitted; missing target-style
    fields are reported in ``before_you_submit``.
    """
    plugin = get_style(style_id)
    meta = plugin.metadata
    if not sources:
        raise ValueError("Please provide at least one source to generate references.")

    cards: list[SourceCard] = []
    bare_offline_ids: set[str] = set()
    used_online = False
    warnings: list[str] = []

    seen_ids: set[str] = set()
    for idx, raw in enumerate(sources):
        card, was_bare = _card_from_input(raw, idx)
        if card.source_id in seen_ids:
            suffix = 2
            while f"{card.source_id}_{suffix}" in seen_ids:
                suffix += 1
            card = replace(card, source_id=f"{card.source_id}_{suffix}")
        seen_ids.add(card.source_id)

        if resolver is not None and _needs_resolution(card):
            used_online = True
            resolved_card: SourceCard | None = None
            stype_card = normalize_source_type(card.source_type)
            if card.doi.strip():
                resolved_card = resolver.resolve_doi(card.doi.strip())
            elif card.title.strip() and stype_card not in _NON_REGISTRY_TITLE_TYPES:
                lead_author = card.authors[0].family if card.authors else ""
                yr = card.published_date.year if card.published_date else None
                matches = resolver.resolve_query(
                    title=card.title.strip(),
                    author=lead_author,
                    year=yr,
                )
                if matches:
                    resolved_card = matches[0]
            if resolved_card is not None:
                card = _merge_resolved_card(
                    card,
                    resolved_card,
                    allow_source_type_override=was_bare,
                )
            elif was_bare:
                warnings.append(
                    f"{card.source_id}: Online lookup found no matching bibliographic record."
                )
        elif was_bare and resolver is None:
            bare_offline_ids.add(card.source_id)

        cards.append(card)

    plan = plugin.plan_document(cards)
    raw_entries = plugin.render_bibliography(plan)
    entries_by_id: dict[str, ReferenceEntry] = {}
    cleaned_entries: list[ReferenceEntry] = []

    for entry in raw_entries:
        if _PLACEHOLDER_RE.search(entry.text):
            cleaned_runs = tuple(
                replace(r, text=_PLACEHOLDER_RE.sub("", r.text))
                for r in entry.runs
                if _PLACEHOLDER_RE.sub("", r.text)
            )
            cleaned_text = "".join(r.text for r in cleaned_runs).strip()
            entry = replace(entry, text=cleaned_text, runs=cleaned_runs)
        entries_by_id[entry.source_id] = entry
        cleaned_entries.append(entry)

    citations_out: list[GeneratedSourceOutput] = []
    before_you_submit: list[str] = []

    for pos, sid in enumerate(plan.bibliography_order):
        card = plan.cards[sid]
        paren_cluster = CitationCluster(
            occurrence_id=f"gen-p-{pos}",
            form="parenthetical",
            items=(CitationItem(source_id=sid),),
            position_index=pos * 2,
        )
        narr_cluster = CitationCluster(
            occurrence_id=f"gen-n-{pos}",
            form="narrative",
            items=(CitationItem(source_id=sid),),
            position_index=pos * 2 + 1,
        )
        rendered_p = plugin.render_cluster(paren_cluster, plan)
        rendered_n = plugin.render_cluster(narr_cluster, plan)
        missing, checklist_items = _missing_fields_for_style(
            card,
            style_id=meta.style_id,
            was_bare_offline=sid in bare_offline_ids,
        )
        before_you_submit.extend(checklist_items)
        if card.retracted:
            warnings.append(f"{sid}: Retracted work flagged.")

        prov_strs = {str(k): str(v) for k, v in card.field_provenance.items()}
        citations_out.append(
            GeneratedSourceOutput(
                source_id=sid,
                parenthetical=rendered_p.inline_text,
                narrative=rendered_n.inline_text,
                parenthetical_runs=rendered_p.inline_runs,
                narrative_runs=rendered_n.inline_runs,
                reference=entries_by_id[sid],
                field_provenance=prov_strs,
                missing_fields=missing,
            )
        )

    written_path = ""
    if output_docx is not None:
        saved = write_references_docx(
            cleaned_entries,
            output_docx,
            layout=meta.bibliography_layout,
            style_display_name=meta.display_name,
            heading=meta.default_heading,
            overwrite=overwrite,
        )
        written_path = str(saved)

    checklist_note = (
        f" {len(before_you_submit)} item(s) to check before submitting."
        if before_you_submit
        else " All recommended fields are present."
    )
    summary = (
        f"Generated {len(cleaned_entries)} reference(s) in {meta.display_name}.{checklist_note}"
    )
    return GenerateResult(
        style_id=meta.style_id,
        style_display_name=meta.display_name,
        heading=meta.default_heading,
        layout=meta.bibliography_layout,
        entries=tuple(cleaned_entries),
        citations=tuple(citations_out),
        before_you_submit=tuple(before_you_submit),
        warnings=tuple(warnings),
        output_docx=written_path,
        used_online_lookup=used_online,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Deterministic check() Helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ExtractedCitation:
    raw: str
    form: str  # "parenthetical" | "narrative"
    author_text: str
    lead_key: str
    year_norm: str
    year_raw: str
    locator_raw: str
    location: str
    is_secondary: bool = False
    secondary_connector: str = ""
    is_collapsed_continuation: bool = False
    has_author_year_comma: bool = False


@dataclass(frozen=True)
class _ParsedReference:
    index: int
    raw: str
    author_slot: str
    lead_key: str
    org_acronym: str
    year_raw: str
    year_norm: str
    date_status: str  # "dated" | "no_date" | "in_press"
    date_year_int: int | None
    sort_author_key: tuple[Any, ...]
    title_sort_key: str
    has_italics: bool
    location: str
    is_corporate_author: bool = False
    has_paren_year: bool = False
    has_unparen_year: bool = False
    is_unsw_film: bool = False
    alt_year_norms: tuple[str, ...] = ()


def _normalize_year_token(raw: str) -> tuple[str, str, int | None]:
    """Return ``(normalized_year, status, year_int)``."""
    y_norm, status, y_int, _suf = normalize_year_token(raw)
    if status == "forthcoming":
        return (y_norm, "in_press", None)
    return (y_norm, status, y_int)


def _base_year_key(year_norm: str) -> str:
    """Strip a disambiguation suffix (``2020a`` -> ``2020``, ``nda`` -> ``nd``) for grouping."""
    if not year_norm:
        return ""
    if len(year_norm) == 5 and year_norm[:4].isdigit() and year_norm[4].isalpha():
        return year_norm[:4]
    if year_norm.startswith("nd") and len(year_norm) == 3:
        return "nd"
    if year_norm.startswith("inpress") and len(year_norm) == 8:
        return "inpress"
    if year_norm.startswith("forthcoming") and len(year_norm) == 12:
        return "forthcoming"
    return year_norm


def _strip_particles_for_sort(folded_text: str) -> str:
    parts = folded_text.split()
    idx = 0
    while idx < len(parts) - 1 and parts[idx] in AUTHOR_PARTICLES:
        idx += 1
    return " ".join(parts[idx:]) if parts else folded_text


def _harvard_demote_particles(family: str) -> tuple[str, str]:
    """Demote only lowercase surname particles (e.g. ``van der Berg`` -> ``berg``, ``De Vries`` stays ``de vries``)."""
    words = family.split()
    if len(words) <= 1:
        return (fold_sort_text(family), "")
    idx = 0
    while idx < len(words) - 1 and is_surname_particle(words[idx]):
        idx += 1
    if idx == 0:
        return (fold_sort_text(family), "")
    return (
        fold_sort_text(" ".join(words[idx:])),
        fold_sort_text(" ".join(words[:idx])),
    )


def _lead_author_key(author_text: str) -> str:
    """Extract a folded primary surname or organisation match key from an author phrase."""
    return lead_author_key(author_text)


def _org_acronym(author_slot: str) -> str:
    """Compute an uppercase-initial acronym for an organisation author (e.g. 'World Health Organization' -> 'who')."""
    if "," in author_slot:
        return ""
    words = [w for w in author_slot.split() if w and w[0].isupper()]
    if len(words) < 2:
        return ""
    return "".join(w[0].lower() for w in words if w.casefold() not in {"of", "the", "and", "for"})


def _count_listed_authors_in_text(author_text: str) -> int:
    """Count distinct authors explicitly named in an in-text citation fragment."""
    cleaned = author_text.strip(" ,.;:")
    if not cleaned or _ET_AL_RE.search(cleaned):
        return 1
    # Replace ' and ' or ' & ' with a comma separator after stripping optional Oxford comma
    normalized = re.sub(r",?\s++(?:&|and)\s++", ", ", cleaned)
    parts = [p.strip() for p in normalized.split(",") if p.strip()]
    # Ignore initials-only fragments like "J." in "Smith, J."
    real_authors = [p for p in parts if not re.fullmatch(r"(?:[A-Z]\.?\s*+){1,3}", p)]
    return max(1, len(real_authors))


def _is_plausible_author_phrase(author_text: str) -> bool:
    """Guard against ordinary prose parentheticals triggering citation extraction."""
    return is_plausible_author_phrase(author_text)


def _iter_balanced_paren_spans(
    text: str, *, min_inner: int = 4, max_inner: int = 220
) -> list[tuple[int, int, str]]:
    """Delegate to the single-owner 1-level balanced paren scanner in ``_parse_common``."""
    return iter_balanced_paren_spans(text, min_inner=min_inner, max_inner=max_inner)


def _extract_collapsed_extra_years(after_yr: str) -> list[str]:
    """Extract additional collapsed same-author years (e.g. ``, 2022b`` or ``, n.d.-b``) after first year."""
    rest = after_yr.strip()
    if not rest.startswith(","):
        return []
    extra: list[str] = []
    for part in rest[1:].split(","):
        tok = part.strip()
        if not tok:
            continue
        if _YEAR_TOKEN_RE.fullmatch(tok) is not None:
            extra.append(tok)
        else:
            break
    return extra


def _extract_citations_from_paragraph(
    text: str,
    location: str,
    *,
    known_yearless_keys: frozenset[str] = frozenset(),
) -> list[_ExtractedCitation]:
    found: list[_ExtractedCitation] = []
    quote_spans = find_double_quoted_spans(text)
    for p_start, p_end, raw_inner in _iter_balanced_paren_spans(text):
        if is_strictly_inside_quotes(p_start, p_end, quote_spans):
            continue
        inner = raw_inner.strip()
        if not inner:
            continue

        # Check whether this parenthesis is the (year) tail of a narrative citation
        narr_m = _NARRATIVE_YEAR_START_RE.match(inner)
        if narr_m is not None and _SECONDARY_IN_RE.search(inner) is None:
            abbr = (narr_m.group("abbr") or "").strip()
            narr_span = extract_narrative_author_span(text, p_start, expected_abbr=abbr)
            if narr_span is not None:
                a_start, author_cand, _poss = narr_span
                if abbr and not (
                    is_organisation_name(author_cand)
                    or _org_acronym(author_cand) == abbr.casefold()
                ):
                    narr_span = None
            if narr_span is not None:
                a_start, author_cand, _poss = narr_span
                if is_strictly_inside_quotes(a_start, p_end, quote_spans):
                    continue
                first_year_raw = narr_m.group("year").strip()
                after_narr_yr = inner[narr_m.end() :]
                extra_years = _extract_collapsed_extra_years(after_narr_yr)
                loc_m = _PAGE_PINPOINT_RE.search(inner)
                lead = _lead_author_key(author_cand)
                for y_idx, yr_raw in enumerate([first_year_raw, *extra_years]):
                    year_norm, _st, _yi = _normalize_year_token(yr_raw)
                    found.append(
                        _ExtractedCitation(
                            raw=f"{author_cand} ({inner})",
                            form="narrative",
                            author_text=author_cand,
                            lead_key=lead,
                            year_norm=year_norm,
                            year_raw=yr_raw,
                            locator_raw=loc_m.group(1)
                            if (loc_m and y_idx == len(extra_years))
                            else "",
                            location=location,
                            is_collapsed_continuation=(y_idx > 0),
                        )
                    )
                continue

        # Otherwise inspect as parenthetical citation cluster (semicolon-separated items)
        for seg in inner.split(";"):
            item_raw = seg.strip()
            if not item_raw:
                continue
            item_clean = _CITATION_PREFIX_RE.sub("", item_raw).strip()
            sec_m = _SECONDARY_IN_RE.search(item_clean)
            is_secondary = False
            sec_conn = ""
            working = item_clean
            if sec_m is not None:
                is_secondary = True
                sec_conn = " ".join(sec_m.group(0).split()).casefold()
                working = item_clean[sec_m.end() :].strip(" ,")

            yr_m = _YEAR_TOKEN_RE.search(working)
            if yr_m is None:
                if known_yearless_keys:
                    cand_title = _STATUTE_TAIL_LOCATOR_RE.sub("", working).strip(" ,")
                    cand_key = _lead_author_key(cand_title) if cand_title else ""
                    if cand_key and cand_key in known_yearless_keys:
                        found.append(
                            _ExtractedCitation(
                                raw=f"({item_raw})",
                                form="parenthetical",
                                author_text=cand_title,
                                lead_key=cand_key,
                                year_norm="",
                                year_raw="",
                                locator_raw="",
                                location=location,
                                is_secondary=is_secondary,
                                secondary_connector=sec_conn,
                            )
                        )
                continue
            first_year_raw = yr_m.group(1) or yr_m.group(2) or ""
            before_yr_raw = working[: yr_m.start()].rstrip()
            has_ay_comma = before_yr_raw.endswith(",")
            before_yr = before_yr_raw.strip(" ,")
            if not before_yr or not _is_plausible_author_phrase(before_yr):
                continue
            after_yr = working[yr_m.end() :]
            after_yr_stripped = after_yr.lstrip()
            j_m = _JURIS_TAIL_PAREN_RE.match(after_yr_stripped)
            if j_m is not None:
                after_yr = after_yr_stripped[j_m.end() :]
            extra_years = [] if is_secondary else _extract_collapsed_extra_years(after_yr)
            loc_m = _PAGE_PINPOINT_RE.search(after_yr)
            lead = _lead_author_key(before_yr)
            for y_idx, yr_raw in enumerate([first_year_raw, *extra_years]):
                year_norm, _st, _yi = _normalize_year_token(yr_raw)
                found.append(
                    _ExtractedCitation(
                        raw=f"({item_raw})",
                        form="parenthetical",
                        author_text=before_yr,
                        lead_key=lead,
                        year_norm=year_norm,
                        year_raw=yr_raw,
                        locator_raw=loc_m.group(1) if (loc_m and y_idx == len(extra_years)) else "",
                        location=location,
                        is_secondary=is_secondary,
                        secondary_connector=sec_conn,
                        is_collapsed_continuation=(y_idx > 0),
                        has_author_year_comma=has_ay_comma,
                    )
                )
    return found


def _extract_trailing_narrative_author(segment: str) -> str:
    """Pull the trailing author/org phrase immediately before ``(Year)``."""
    trimmed = segment.strip()
    if not trimmed:
        return ""
    synthetic = f"{trimmed} (2020)"
    found = extract_narrative_author_span(synthetic, len(trimmed) + 1)
    return found[1] if found is not None else ""


def _strip_sort_prefix(text: str) -> str:
    """Strip outer quotes and leading social handle sigils (@, u/, r/) for alphabetical sort."""
    s = _strip_trailing_bracket_qual(text).strip()
    s = s.lstrip("'\"\u2018\u201c").rstrip("'\"\u2019\u201d")
    if s.startswith("@"):
        return s[1:]
    if s.casefold().startswith(("u/", "r/")):
        return s[2:]
    return s


def _apa_fold_sort(text: str) -> str:
    return fold_sort_text(_strip_sort_prefix(text)).replace("'", "").replace("\u2019", "")


def _build_reference_sort_author_key(author_slot: str, *, style_id: str) -> tuple[Any, ...]:
    """Compute a style-consistent author sort key matching the style plugin's bibliography order."""
    cleaned_slot = _strip_trailing_bracket_qual(author_slot).strip()
    is_handle_or_quoted = cleaned_slot.startswith(
        ("@", "'", "\u2018")
    ) or cleaned_slot.casefold().startswith(("u/", "r/"))
    contribs, _is_ed, has_et_al, _warns = (
        ((), False, False, ()) if is_handle_or_quoted else parse_reference_author_slot(cleaned_slot)
    )
    if style_id == "apa7":
        if contribs:
            return tuple(
                (_apa_strip_leading_article(_apa_fold_sort(c.literal or c.family)), "")
                if c.is_organisation
                else (_apa_fold_sort(c.family), fold_sort_text(_apa_format_initials(c.given)))
                for c in contribs
            )
        return ((_apa_strip_leading_article(_apa_fold_sort(cleaned_slot)), ""),)

    if style_id == "harvard_au":
        if contribs:
            return tuple(
                (
                    _unsw_strip_leading_article(
                        fold_sort_text(_strip_sort_prefix(c.literal or c.family))
                    ),
                    "",
                )
                if c.is_organisation
                else (
                    fold_sort_text(_strip_sort_prefix(c.family)),
                    fold_sort_text(_unsw_format_initials(c.given)),
                )
                for c in contribs
            )
        return (
            (_unsw_strip_leading_article(fold_sort_text(_strip_sort_prefix(cleaned_slot))), ""),
        )

    # Harvard CTR: ((lead_main, lead_particle, lead_initials), author_count, rest_tuples)
    if contribs:
        tuples: list[tuple[str, str, str]] = []
        for c in contribs:
            if c.is_organisation:
                tuples.append((fold_sort_text(_strip_sort_prefix(c.literal or c.family)), "", ""))
            else:
                main, particle = _harvard_demote_particles(_strip_sort_prefix(c.family))
                tuples.append((main, particle, fold_sort_text(_harvard_given_initials(c.given))))
        count = 4 if (has_et_al and len(tuples) < 4) else len(tuples)
        return (tuples[0], count, tuple(tuples[1:]))
    return ((fold_sort_text(_strip_sort_prefix(cleaned_slot)), "", ""), 1, ())


def _extract_legal_ref_slot_and_year(raw: str) -> tuple[str, str, tuple[str, ...]]:
    """Extract ``(title_or_case_slot, primary_year, alt_years)`` from a legal reference without ``(YYYY)``."""
    # Strip trailing retrieval/URL clauses so accessed-date years never masquerade as publication years
    core = re.split(
        r"(?:\.\s++Available\s++at:|,\s++accessed\s++|https?://|\(\s*+Accessed\s*+:)",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()

    def _pick_years(search_text: str) -> tuple[str, tuple[str, ...]]:
        trail_m = _TRAILING_COURT_YEAR_RE.search(search_text)
        first_m = _LEGAL_EMBEDDED_YEAR_RE.search(search_text)
        first_yr = (
            (first_m.group(1) or first_m.group(2) or first_m.group(3) or "") if first_m else ""
        )
        if trail_m is not None:
            trail_yr = trail_m.group(1)
            alts = (first_yr,) if (first_yr and first_yr != trail_yr) else ()
            return (trail_yr, alts)
        return (first_yr, ())

    # 1. CTR single-quoted case: 'R (Miller) v Prime Minister' Supreme Court, [2019] UKSC 41.
    if core.startswith(("'", "\u2018")):
        limit = min(len(core), 420)
        q_end = -1
        for idx in range(2, limit):
            if core[idx] in ("'", "\u2019"):
                nxt = core[idx + 1] if idx + 1 < len(core) else ""
                if not nxt or nxt in " \t.,;:!?)]":
                    q_end = idx
                    break
        if q_end > 1:
            slot = core[: q_end + 1]
            tail = core[q_end + 1 :]
            yr, alts = _pick_years(tail)
            return (slot, yr, alts)
    # 2. Case or legislation without (YYYY): split before legal citation delimiter
    cut_m = re.search(
        r"(?:,\s++(?:\[\d{4}\]|\(\d{4}\)|（\d{4}）|c\.\s*+\d+|Cap\.\s*+\d+|Case\s++[CT]-|Order\s++No\.|\d+\s++U\.S\.C\.)"
        r"|\s++(?:\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z0-9]|\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++[A-Z])"
        r"|\((?:Cap\.\s*+\d+|Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\))",
        core,
        re.IGNORECASE,
    )
    if cut_m is not None:
        slot = core[: cut_m.start()].strip(" .,")
        yr, alts = _pick_years(core)
        return (slot, yr, alts)
    slot = core.split(".", 1)[0].strip()
    yr, alts = _pick_years(core)
    return (slot, yr, alts)


def _parse_reference_line(
    para: DocxParagraph,
    *,
    index: int,
    style_id: str,
) -> _ParsedReference:
    raw = " ".join(para.text.strip().split())
    location = f"References entry #{index + 1}"
    has_paren_year = False
    has_unparen_year = False
    is_unsw_film = False
    alt_year_norms: list[str] = []

    unsw_split = _split_unsw_author_year(raw) if style_id == "harvard_au" else None
    paren_m = _REF_DATE_PAREN_RE.search(raw)

    if style_id == "harvard_au" and unsw_split is not None:
        author_slot, year_raw, after_date = unsw_split
        year_norm, date_status, year_int = _normalize_year_token(year_raw)
        has_unparen_year = True
        is_unsw_film = _UNSW_FILM_AFTER_DATE_RE.match(after_date) is not None
    elif paren_m is not None:
        author_slot = raw[: paren_m.start()].strip(" .,")
        after_date = raw[paren_m.end() :].lstrip(" .")
        year_raw = paren_m.group(1)
        year_norm, date_status, year_int = _normalize_year_token(year_raw)
        has_paren_year = True
        # For legal cases with both an earlier docket year (2013) and a trailing court/decision year
        # e.g. (Supreme People's Court 2014), prefer the trailing decision year and retain the docket year.
        if re.search(r"\bv\.?\s++[A-Z]", author_slot):
            trail_m = _TRAILING_COURT_YEAR_RE.search(raw)
            if trail_m is not None:
                trail_norm, trail_st, trail_int = _normalize_year_token(trail_m.group(1))
                if trail_norm and trail_norm != year_norm:
                    if year_norm:
                        alt_year_norms.append(year_norm)
                    year_raw = trail_m.group(1)
                    year_norm, date_status, year_int = trail_norm, trail_st, trail_int
    else:
        fallback_unsw = _split_unsw_author_year(raw) if style_id != "harvard_au" else None
        if fallback_unsw is not None:
            author_slot, year_raw, after_date = fallback_unsw
            year_norm, date_status, year_int = _normalize_year_token(year_raw)
            has_unparen_year = True
            is_unsw_film = _UNSW_FILM_AFTER_DATE_RE.match(after_date) is not None
        else:
            author_slot, embedded_yr, alt_yrs = _extract_legal_ref_slot_and_year(raw)
            after_date = raw
            year_raw = embedded_yr
            if embedded_yr:
                year_norm, date_status, year_int = _normalize_year_token(embedded_yr)
            else:
                year_norm = ""
                date_status = "no_date"
                year_int = None
            for ay in alt_yrs:
                ay_norm, _ast, _ayi = _normalize_year_token(ay)
                if ay_norm and ay_norm != year_norm:
                    alt_year_norms.append(ay_norm)

    lead_key = _lead_author_key(author_slot)
    org_abbr = _org_acronym(author_slot)
    sort_author = _build_reference_sort_author_key(author_slot, style_id=style_id)
    title_sort = fold_sort_text(after_date)
    if style_id == "apa7":
        title_sort = _apa_strip_leading_article(title_sort)
    elif style_id == "harvard_au":
        title_sort = _unsw_strip_leading_article(title_sort.lstrip("'\u2018"))
    is_corp = bool(author_slot) and (
        is_organisation_name(author_slot)
        or ("," not in author_slot and len(author_slot.split()) >= 2)
    )
    has_italics = any(r.italic and r.text.strip() for r in para.runs)
    return _ParsedReference(
        index=index,
        raw=raw,
        author_slot=author_slot,
        lead_key=lead_key,
        org_acronym=org_abbr,
        year_raw=year_raw,
        year_norm=year_norm,
        date_status=date_status,
        date_year_int=year_int,
        sort_author_key=sort_author,
        title_sort_key=title_sort,
        has_italics=has_italics,
        location=location,
        is_corporate_author=is_corp,
        has_paren_year=has_paren_year,
        has_unparen_year=has_unparen_year,
        is_unsw_film=is_unsw_film,
        alt_year_norms=tuple(alt_year_norms),
    )


def _reference_sort_tuple(ref: _ParsedReference, *, style_id: str) -> tuple[Any, ...]:
    if style_id == "apa7":
        # APA 7th: n.d. (0) < dated year (1, yr) < in press (2)
        if ref.date_status == "no_date":
            date_key = (0, 0, ref.year_norm)
        elif ref.date_status == "in_press":
            date_key = (2, 0, ref.year_norm)
        else:
            date_key = (1, ref.date_year_int or 0, ref.year_norm)
    elif style_id == "harvard_au":
        # UNSW Harvard: dated year (0, yr) < undated (1, 0) < in press / forthcoming (1, 1)
        if ref.date_status == "dated" and ref.date_year_int is not None:
            date_key = (0, ref.date_year_int, ref.year_norm)
        elif ref.date_status == "in_press":
            date_key = (1, 1, ref.year_norm)
        else:
            date_key = (1, 0, ref.year_norm)
    elif style_id == "harvard_ctr":
        # Harvard CTR: dated year (0, yr) < undated (1)
        if ref.date_status == "dated" and ref.date_year_int is not None:
            date_key = (0, ref.date_year_int, ref.year_norm)
        else:
            date_key = (1, 0, ref.year_norm)
    else:
        if ref.date_status == "dated" and ref.date_year_int is not None:
            date_key = (0, ref.date_year_int, ref.year_norm)
        else:
            date_key = (1, 0, ref.year_norm)
    return (ref.sort_author_key, date_key, ref.title_sort_key)


def _check_in_text_citation(
    cit: _ExtractedCitation,
    *,
    style_id: str,
    issues: list[CheckIssue],
    colliding_lead_years: frozenset[tuple[str, str]] = frozenset(),
    org_ref_keys: frozenset[str] = frozenset(),
    title_led_film_keys: frozenset[str] = frozenset(),
) -> None:
    safe_raw = strip_control_and_bidi(cit.raw)
    if not cit.is_collapsed_continuation and _DOUBLE_PUNCT_RE.search(safe_raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in citation {safe_raw}.",
                location=cit.location,
                suggestion="Remove the duplicated punctuation mark.",
            )
        )

    is_org = is_organisation_name(cit.author_text) or (
        bool(cit.lead_key) and cit.lead_key in org_ref_keys
    )
    listed_count = 1 if is_org else _count_listed_authors_in_text(cit.author_text)
    has_amp = _AUTHOR_AMP_RE.search(cit.author_text) is not None
    has_and = _AUTHOR_AND_RE.search(cit.author_text) is not None

    if style_id == "harvard_ctr":
        if not cit.is_collapsed_continuation:
            if has_amp and not is_org:
                issues.append(
                    CheckIssue(
                        code="intext-ampersand-in-harvard",
                        severity="error",
                        message=f"Citation {safe_raw} uses '&' instead of 'and'.",
                        location=cit.location,
                        suggestion="Use 'and' between authors in Harvard (Cite Them Right, UK).",
                    )
                )
            if listed_count >= 4:
                issues.append(
                    CheckIssue(
                        code="intext-et-al-cutoff-harvard",
                        severity="error",
                        message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                        location=cit.location,
                        suggestion="Harvard (Cite Them Right, UK) shortens 4 or more authors to 'FirstAuthor et al.'.",
                    )
                )
            if cit.is_secondary and cit.secondary_connector == "as cited in":
                issues.append(
                    CheckIssue(
                        code="intext-secondary-connector-harvard",
                        severity="error",
                        message=f"Citation {safe_raw} uses 'as cited in'.",
                        location=cit.location,
                        suggestion="Use 'cited in' (without 'as') in Harvard (Cite Them Right, UK).",
                    )
                )
        if cit.year_raw.strip().casefold().startswith("n.d"):
            issues.append(
                CheckIssue(
                    code="intext-nodate-format-harvard",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'n.d.' instead of 'no date'.",
                    location=cit.location,
                    suggestion="Use 'no date' in Harvard (Cite Them Right, UK).",
                )
            )
    elif style_id == "apa7":
        is_legal_t = _LEGAL_INTEXT_TITLE_RE.search(cit.author_text) is not None
        if not cit.is_collapsed_continuation:
            if cit.form == "parenthetical" and has_and and not is_org and not is_legal_t:
                issues.append(
                    CheckIssue(
                        code="intext-and-in-apa-parenthetical",
                        severity="error",
                        message=f"Parenthetical citation {safe_raw} uses 'and' instead of '&'.",
                        location=cit.location,
                        suggestion="Use '&' inside APA 7th parenthetical citations.",
                    )
                )
            if cit.form == "narrative" and has_amp and not is_org:
                issues.append(
                    CheckIssue(
                        code="intext-ampersand-in-apa-narrative",
                        severity="error",
                        message=f"Narrative citation {safe_raw} uses '&' instead of 'and'.",
                        location=cit.location,
                        suggestion="Spell out 'and' in APA 7th narrative citations.",
                    )
                )
            cit_collision_key = (cit.lead_key, _base_year_key(cit.year_norm))
            if listed_count >= 3 and cit_collision_key not in colliding_lead_years:
                issues.append(
                    CheckIssue(
                        code="intext-et-al-cutoff-apa",
                        severity="error",
                        message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                        location=cit.location,
                        suggestion="APA 7th uses 'FirstAuthor et al.' from 3 or more authors on the first citation.",
                    )
                )
            if cit.is_secondary and cit.secondary_connector == "cited in":
                issues.append(
                    CheckIssue(
                        code="intext-secondary-connector-apa",
                        severity="error",
                        message=f"Citation {safe_raw} uses 'cited in' instead of 'as cited in'.",
                        location=cit.location,
                        suggestion="Use 'as cited in' for secondary sources in APA 7th Edition.",
                    )
                )
        if cit.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="intext-nodate-format-apa",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                    location=cit.location,
                    suggestion="Use 'n.d.' in APA 7th Edition.",
                )
            )
    elif style_id == "harvard_au":
        is_title_led_film = bool(cit.lead_key) and cit.lead_key in title_led_film_keys
        is_legal_t = _LEGAL_INTEXT_TITLE_RE.search(cit.author_text) is not None
        if not cit.is_collapsed_continuation:
            if cit.form == "parenthetical" and cit.has_author_year_comma and not is_title_led_film:
                issues.append(
                    CheckIssue(
                        code="intext-comma-in-harvard-au",
                        severity="error",
                        message=f"Citation {safe_raw} places a comma between author and year.",
                        location=cit.location,
                        suggestion="Omit the comma between author and year in Harvard (Australian / UNSW), e.g. '(Smith 2020)'.",
                    )
                )
            if (
                cit.form == "parenthetical"
                and has_and
                and not is_org
                and not is_title_led_film
                and not is_legal_t
            ):
                issues.append(
                    CheckIssue(
                        code="intext-and-in-harvard-au-parenthetical",
                        severity="error",
                        message=f"Parenthetical citation {safe_raw} uses 'and' instead of '&'.",
                        location=cit.location,
                        suggestion="Use '&' inside Harvard (Australian / UNSW) parenthetical citations.",
                    )
                )
            if cit.form == "narrative" and has_amp and not is_org:
                issues.append(
                    CheckIssue(
                        code="intext-ampersand-in-harvard-au-narrative",
                        severity="error",
                        message=f"Narrative citation {safe_raw} uses '&' instead of 'and'.",
                        location=cit.location,
                        suggestion="Spell out 'and' in Harvard (Australian / UNSW) narrative citations.",
                    )
                )
            if listed_count >= 4:
                issues.append(
                    CheckIssue(
                        code="intext-et-al-cutoff-harvard-au",
                        severity="error",
                        message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                        location=cit.location,
                        suggestion="Harvard (Australian / UNSW) shortens 4 or more authors to roman 'FirstAuthor et al.'.",
                    )
                )
            if cit.is_secondary and cit.secondary_connector == "as cited in":
                issues.append(
                    CheckIssue(
                        code="intext-secondary-connector-harvard-au",
                        severity="error",
                        message=f"Citation {safe_raw} uses 'as cited in'.",
                        location=cit.location,
                        suggestion="Use 'cited in' (without 'as') in Harvard (Australian / UNSW).",
                    )
                )
        if cit.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="intext-nodate-format-harvard-au",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                    location=cit.location,
                    suggestion="Use roman 'n.d.' in Harvard (Australian / UNSW).",
                )
            )


def _check_reference_formatting(
    ref: _ParsedReference,
    *,
    style_id: str,
    from_docx: bool,
    issues: list[CheckIssue],
) -> None:
    if _DOUBLE_PUNCT_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="double-punctuation",
                severity="warning",
                message=f"Double or misplaced punctuation in {ref.location}.",
                location=ref.location,
                suggestion="Clean up duplicated punctuation.",
            )
        )

    is_italic_exempt = (
        (style_id == "apa7" and bool(_APA_LEGAL_REF_RE.search(ref.raw)))
        or (
            style_id == "harvard_ctr"
            and (_is_ctr_social_ref_line(ref.raw) or _is_ctr_roman_case_line(ref.raw))
        )
        or (
            style_id == "harvard_au"
            and (
                _UNSW_ITALIC_EXEMPT_THESIS_RE.search(ref.raw) is not None
                or (
                    _UNSW_ITALIC_EXEMPT_CONF_RE.search(ref.raw) is not None
                    and _UNSW_PROCEEDINGS_IN_RE.search(ref.raw) is None
                )
                or _UNSW_ITALIC_EXEMPT_SOCIAL_RE.search(ref.raw) is not None
            )
        )
    )
    if from_docx and not ref.has_italics and not is_italic_exempt:
        issues.append(
            CheckIssue(
                code="ref-missing-italics",
                severity="error",
                message=f"{ref.location} has no italicised journal, book, or standalone work title.",
                location=ref.location,
                suggestion="Italicise the journal title (and volume in APA 7th) or standalone book/report title in Word.",
            )
        )

    if style_id == "apa7":
        if _AVAILABLE_AT_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-available-at-in-apa",
                    severity="error",
                    message=f"{ref.location} includes 'Available at:' (Harvard style).",
                    location=ref.location,
                    suggestion="Remove 'Available at:' and provide the direct https://doi.org/... or URL.",
                )
            )
        if _ACCESSED_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-accessed-in-apa",
                    severity="error",
                    message=f"{ref.location} includes '(Accessed: ...)' (forbidden on static pages in APA 7th).",
                    location=ref.location,
                    suggestion="Remove '(Accessed: ...)'; APA 7th only uses 'Retrieved Month Day, Year, from ...' for dynamic pages.",
                )
            )
        if _BARE_DOI_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-bare-doi-in-apa",
                    severity="error",
                    message=f"{ref.location} uses a bare 'doi:' label instead of an https://doi.org/ link.",
                    location=ref.location,
                    suggestion="Format DOIs as full 'https://doi.org/...' URLs in APA 7th.",
                )
            )
        if _URL_TRAILING_PERIOD_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-url-trailing-period-apa",
                    severity="error",
                    message=f"{ref.location} ends a DOI or URL with a trailing period.",
                    location=ref.location,
                    suggestion="Remove the trailing period after a DOI or URL in APA 7th Edition.",
                )
            )
        if ref.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="ref-nodate-format-apa",
                    severity="error",
                    message=f"{ref.location} uses '(no date)' instead of '(n.d.)'.",
                    location=ref.location,
                    suggestion="Use '(n.d.).' in APA 7th Edition.",
                )
            )
        if (
            _AUTHOR_AND_RE.search(ref.author_slot)
            and "," in ref.author_slot
            and not is_organisation_name(ref.author_slot)
        ):
            issues.append(
                CheckIssue(
                    code="ref-and-in-apa",
                    severity="error",
                    message=f"{ref.location} joins authors with 'and' instead of '&'.",
                    location=ref.location,
                    suggestion="Use '&' before the final author in APA 7th references.",
                )
            )
        # Check publisher city in publisher segment (after the title sentence, excluding URLs/Available at)
        date_m = _REF_DATE_PAREN_RE.search(ref.raw)
        if date_m is not None:
            after_date = ref.raw[date_m.end() :].lstrip(". ")
            # Skip title (first sentence up to period) and strip URLs
            if "." in after_date:
                post_title = after_date.split(".", 1)[1]
                post_title_no_url = re.sub(r"https?://\S+", "", post_title)
                post_title_no_url = _AVAILABLE_AT_RE.sub("", post_title_no_url)
                post_title_no_url = _ACCESSED_RE.sub("", post_title_no_url)
                city_m = _PUBLISHER_CITY_RE.search(post_title_no_url)
                if city_m is not None and city_m.group(1).strip().casefold() not in {
                    "available at",
                    "accessed",
                    "doi",
                    "in",
                }:
                    issues.append(
                        CheckIssue(
                            code="ref-publisher-city-in-apa",
                            severity="error",
                            message=f"{ref.location} includes a publisher city ('{strip_control_and_bidi(city_m.group(1)).strip()}:').",
                            location=ref.location,
                            suggestion="Omit publisher location/city in APA 7th Edition.",
                        )
                    )
    elif style_id == "harvard_ctr":
        if ref.year_raw.strip().casefold().startswith("n.d"):
            issues.append(
                CheckIssue(
                    code="ref-nodate-format-harvard",
                    severity="error",
                    message=f"{ref.location} uses '(n.d.)' instead of '(no date)'.",
                    location=ref.location,
                    suggestion="Use '(no date)' in Harvard (Cite Them Right, UK).",
                )
            )
        if (
            _AUTHOR_AMP_RE.search(ref.author_slot)
            and "," in ref.author_slot
            and not is_organisation_name(ref.author_slot)
        ):
            issues.append(
                CheckIssue(
                    code="ref-ampersand-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses '&' between authors.",
                    location=ref.location,
                    suggestion="Use 'and' instead of '&' in Harvard (Cite Them Right, UK).",
                )
            )
        if _RETRIEVED_FROM_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-retrieved-from-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses APA-style 'Retrieved ... from'.",
                    location=ref.location,
                    suggestion="Use 'Available at: URL (Accessed: Day Month Year).' in Harvard (Cite Them Right, UK).",
                )
            )
        if ref.raw and ref.raw[-1] not in ".?!":
            issues.append(
                CheckIssue(
                    code="ref-missing-terminal-period-harvard",
                    severity="warning",
                    message=f"{ref.location} is missing a closing full stop.",
                    location=ref.location,
                    suggestion="End each Harvard (Cite Them Right, UK) reference entry with a full stop.",
                )
            )
    elif style_id == "harvard_au":
        is_legal_reporter = bool(_APA_LEGAL_REF_RE.search(ref.raw)) or bool(
            re.search(r"\bv\.?\s++[A-Z]", ref.author_slot)
        )
        if ref.has_paren_year and not ref.has_unparen_year and not is_legal_reporter:
            issues.append(
                CheckIssue(
                    code="ref-parenthesized-year-harvard-au",
                    severity="error",
                    message=f"{ref.location} encloses the publication year in parentheses.",
                    location=ref.location,
                    suggestion="Use an unparenthesized year followed by a comma in Harvard (Australian / UNSW), e.g. 'Smith, A 2020,'.",
                )
            )
        if ref.year_raw.strip().casefold().startswith("no date"):
            issues.append(
                CheckIssue(
                    code="ref-nodate-format-harvard-au",
                    severity="error",
                    message=f"{ref.location} uses 'no date' instead of 'n.d.'.",
                    location=ref.location,
                    suggestion="Use roman 'n.d.' in Harvard (Australian / UNSW).",
                )
            )
        if (
            _AUTHOR_AND_RE.search(ref.author_slot)
            and "," in ref.author_slot
            and not is_organisation_name(ref.author_slot)
        ):
            issues.append(
                CheckIssue(
                    code="ref-and-in-harvard-au",
                    severity="error",
                    message=f"{ref.location} joins authors with 'and' instead of '&'.",
                    location=ref.location,
                    suggestion="Use '&' before the final author in Harvard (Australian / UNSW) references.",
                )
            )
        if _AVAILABLE_AT_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-available-at-in-harvard-au",
                    severity="error",
                    message=f"{ref.location} includes 'Available at:' (UK CTR style).",
                    location=ref.location,
                    suggestion="Use ', accessed Day Month Year, <URL>.' or ', DOI:10.xxxx.' in Harvard (Australian / UNSW).",
                )
            )
        if _ACCESSED_RE.search(ref.raw):
            issues.append(
                CheckIssue(
                    code="ref-paren-accessed-in-harvard-au",
                    severity="error",
                    message=f"{ref.location} uses parenthesized '(Accessed: ...)' (UK CTR style).",
                    location=ref.location,
                    suggestion="Use unparenthesized ', accessed Day Month Year, <URL>.' in Harvard (Australian / UNSW).",
                )
            )
        if (
            ref.raw
            and ref.raw[-1] not in ".?!"
            and _UNSW_AI_RETRIEVED_END_RE.search(ref.raw) is None
            and _UNSW_AI_BARE_URL_END_RE.search(ref.raw) is None
        ):
            issues.append(
                CheckIssue(
                    code="ref-missing-terminal-period-harvard-au",
                    severity="warning",
                    message=f"{ref.location} is missing a closing full stop.",
                    location=ref.location,
                    suggestion="End each Harvard (Australian / UNSW) reference entry with a full stop.",
                )
            )


def _reference_matches_citation(ref: _ParsedReference, cit: _ExtractedCitation) -> bool:
    if not cit.lead_key:
        return False
    author_match = ref.lead_key == cit.lead_key or (
        bool(ref.org_acronym) and ref.org_acronym == cit.lead_key
    )
    if not author_match and len(cit.year_norm) >= 4 and cit.year_norm[:4].isdigit():
        # Match statutes/regulations where the citation embedded year was split out (e.g. Equality Act 2010)
        embedded_prefix = f"{cit.lead_key} {cit.year_norm[:4]}"
        if ref.lead_key == embedded_prefix or ref.lead_key.startswith(f"{embedded_prefix}/"):
            author_match = True
    if not author_match:
        return False
    if not ref.year_norm or not cit.year_norm:
        return True
    if ref.year_norm == cit.year_norm or cit.year_norm in ref.alt_year_norms:
        return True
    return False


def _split_plain_text_draft(text: str) -> tuple[list[DocxParagraph], list[DocxParagraph], str, int]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body: list[DocxParagraph] = []
    refs: list[DocxParagraph] = []
    ref_heading = ""
    appendix_skipped = 0
    state = "body"
    for idx, line in enumerate(lines):
        para = DocxParagraph(index=idx, text=line, runs=(TextRun(line),))
        if state == "body":
            if is_reference_heading_line(line):
                ref_heading = line
                state = "references"
            else:
                body.append(para)
        elif state == "references":
            if is_appendix_stop_line(line):
                state = "post_references"
                appendix_skipped += 1
            else:
                refs.append(para)
        else:
            appendix_skipped += 1
    return body, refs, ref_heading, appendix_skipped


# ---------------------------------------------------------------------------
# Standalone check()
# ---------------------------------------------------------------------------


def check(
    target: Path | str | TextDraftInput,
    *,
    style_id: str = "harvard_ctr",
    sources: Sequence[SourceCard | Mapping[str, Any]] = (),
    source_verifier: SourceVerifier | None = None,
) -> CheckReport:
    """Audit a ``.docx`` file (``Path``) or plain-text draft (``str`` / ``TextDraftInput``).

    Only ``pathlib.Path`` targets are read from disk; plain ``str`` targets are
    always treated as inline text and never opened as filesystem paths.
    """
    plugin = get_style(style_id)
    meta = plugin.metadata
    canon_style = meta.style_id

    from_docx = False
    snapshot: DocxDocumentSnapshot | None = None
    body_paras: list[DocxParagraph] = []
    table_paras: list[DocxParagraph] = []
    ref_paras: list[DocxParagraph] = []
    coverage_notes: list[str] = []

    if isinstance(target, Path):
        from_docx = True
        try:
            snapshot = read_docx(target)
        except DocxRefusalError as exc:
            return CheckReport(
                style_id=canon_style,
                verdict="refused",
                issues=(
                    CheckIssue(
                        code=exc.code,
                        severity="error",
                        message=exc.reason,
                        suggestion=exc.next_step,
                    ),
                ),
                coverage=CheckCoverage(
                    pdf_page_checks_run=False,
                    notes=(exc.reason,),
                ),
                summary=f"Refused: {exc.reason} {exc.next_step}",
            )
        body_paras = list(snapshot.body_paragraphs)
        table_paras = list(snapshot.table_paragraphs)
        ref_paras = list(snapshot.reference_paragraphs)
        coverage_notes = [n for n in snapshot.coverage.notes if "PDF page/quote" not in n]
    elif isinstance(target, TextDraftInput):
        if target.references.strip():
            body_paras = [
                DocxParagraph(
                    index=i,
                    text=strip_control_and_bidi(line).strip(),
                    runs=(TextRun(strip_control_and_bidi(line).strip()),),
                )
                for i, line in enumerate(target.body.splitlines())
                if strip_control_and_bidi(line).strip()
            ]
            ref_lines = [
                strip_control_and_bidi(line).strip()
                for line in target.references.splitlines()
                if strip_control_and_bidi(line).strip()
            ]
            for i, line in enumerate(ref_lines):
                if is_reference_heading_line(line) and i == 0:
                    continue
                if is_appendix_stop_line(line):
                    coverage_notes.append(f"Stopped References scan at '{line}'.")
                    break
                ref_paras.append(DocxParagraph(index=i, text=line, runs=(TextRun(line),)))
        else:
            body_paras, ref_paras, _heading, app_skipped = _split_plain_text_draft(
                strip_control_and_bidi(target.body)
            )
            if app_skipped:
                coverage_notes.append(
                    f"Stopped References scan at appendix boundary ({app_skipped} paragraph(s) skipped)."
                )
    elif isinstance(target, str):
        body_paras, ref_paras, _heading, app_skipped = _split_plain_text_draft(
            strip_control_and_bidi(target)
        )
        if app_skipped:
            coverage_notes.append(
                f"Stopped References scan at appendix boundary ({app_skipped} paragraph(s) skipped)."
            )
    else:
        raise TypeError(f"Unsupported check() target type: {type(target).__name__}")

    issues: list[CheckIssue] = []

    # 1. Package-level Word container & field diagnostics
    has_unread_containers = False
    if snapshot is not None:
        if snapshot.has_tracked_changes:
            issues.append(
                CheckIssue(
                    code="tracked-changes-present",
                    severity="warning",
                    message="Document contains unresolved Track Changes (checked accepted text only).",
                    suggestion="Accept or reject all Track Changes in Word before submitting.",
                )
            )
        if snapshot.has_comments:
            issues.append(
                CheckIssue(
                    code="comments-present",
                    severity="warning",
                    message=f"Document contains {snapshot.comment_count} unresolved Word comment(s).",
                    suggestion="Resolve and delete margin comments before submitting.",
                )
            )
        if snapshot.third_party_citation_fields:
            managers = ", ".join(snapshot.third_party_citation_fields)
            issues.append(
                CheckIssue(
                    code="third-party-citation-fields",
                    severity="info",
                    message=f"Citation manager fields detected ({managers}); checked visible text only.",
                    suggestion=f"Update or verify citations inside {managers} if you change styles.",
                )
            )
        for mismatch in snapshot.field_visible_mismatches:
            issues.append(
                CheckIssue(
                    code="citation-field-mismatch",
                    severity="error",
                    message=(
                        f"Broken or mismatched citation field at {mismatch.location}: "
                        f"visible text '{mismatch.visible_text or '(empty)'}'."
                    ),
                    location=mismatch.location,
                    suggestion="Refresh or re-insert this citation field in Word.",
                )
            )
        has_unread_containers = (
            snapshot.has_footnotes or snapshot.has_endnotes or snapshot.has_text_boxes
        )
        if has_unread_containers:
            parts: list[str] = []
            if snapshot.has_footnotes:
                parts.append(f"{snapshot.footnote_count} footnote(s)")
            if snapshot.has_endnotes:
                parts.append(f"{snapshot.endnote_count} endnote(s)")
            if snapshot.has_text_boxes:
                parts.append(f"{snapshot.text_box_count} text box(es)")
            issues.append(
                CheckIssue(
                    code="unread-containers",
                    severity="info",
                    message=f"Unread containers detected ({', '.join(parts)}) — not scanned for in-text citations.",
                    suggestion="Check citations inside footnotes, endnotes, or text boxes manually.",
                )
            )

    # 2. Parse References upfront for collision / corporate-author awareness
    parsed_refs = [
        _parse_reference_line(p, index=idx, style_id=canon_style) for idx, p in enumerate(ref_paras)
    ]
    lead_year_counts: dict[tuple[str, str], int] = {}
    org_ref_keys_set: set[str] = set()
    for ref in parsed_refs:
        if ref.lead_key and ref.year_norm:
            ly_key = (ref.lead_key, _base_year_key(ref.year_norm))
            lead_year_counts[ly_key] = lead_year_counts.get(ly_key, 0) + 1
        if ref.is_corporate_author:
            if ref.lead_key:
                org_ref_keys_set.add(ref.lead_key)
            if ref.org_acronym:
                org_ref_keys_set.add(ref.org_acronym)
    colliding_lead_years = frozenset(k for k, cnt in lead_year_counts.items() if cnt >= 2)
    org_ref_keys = frozenset(org_ref_keys_set)
    title_led_film_keys = frozenset(
        ref.lead_key for ref in parsed_refs if ref.lead_key and ref.is_unsw_film
    )

    # 3. Extract and check in-text citations across body + tables
    known_yearless_keys = frozenset(
        ref.lead_key for ref in parsed_refs if ref.lead_key and not ref.year_norm
    )
    citations: list[_ExtractedCitation] = []
    for p in body_paras:
        if p.is_heading:
            continue
        loc = f"Body paragraph {p.index + 1}"
        citations.extend(
            _extract_citations_from_paragraph(p.text, loc, known_yearless_keys=known_yearless_keys)
        )
    for p in table_paras:
        loc = f"Table cell {p.index + 1}"
        citations.extend(
            _extract_citations_from_paragraph(p.text, loc, known_yearless_keys=known_yearless_keys)
        )

    for cit in citations:
        _check_in_text_citation(
            cit,
            style_id=canon_style,
            issues=issues,
            colliding_lead_years=colliding_lead_years,
            org_ref_keys=org_ref_keys,
            title_led_film_keys=title_led_film_keys,
        )

    for ref in parsed_refs:
        _check_reference_formatting(
            ref,
            style_id=canon_style,
            from_docx=from_docx,
            issues=issues,
        )

    # Alphabetical order check
    prev_ref: _ParsedReference | None = None
    prev_key: tuple[Any, ...] | None = None
    for ref in parsed_refs:
        cur_key = _reference_sort_tuple(ref, style_id=canon_style)
        if prev_key is not None and prev_ref is not None and cur_key < prev_key:
            issues.append(
                CheckIssue(
                    code="ref-alphabetical-order",
                    severity="error",
                    message=(
                        f"{ref.location} ('{ref.author_slot[:40]}') is out of alphabetical order "
                        f"after '{prev_ref.author_slot[:40]}'."
                    ),
                    location=ref.location,
                    suggestion=f"Sort the References list alphabetically per {meta.display_name} rules.",
                )
            )
        prev_ref = ref
        prev_key = cur_key

    # Duplicate and ambiguous-year reference checks
    seen_exact: dict[str, int] = {}
    seen_author_year: dict[tuple[str, str], int] = {}
    for ref in parsed_refs:
        norm_full = fold_sort_text(ref.raw)
        if norm_full in seen_exact:
            issues.append(
                CheckIssue(
                    code="ref-duplicate",
                    severity="error",
                    message=f"{ref.location} duplicates References entry #{seen_exact[norm_full]}.",
                    location=ref.location,
                    suggestion="Remove the duplicate entry from the References list.",
                )
            )
        else:
            seen_exact[norm_full] = ref.index + 1
            if ref.author_slot and ref.year_norm:
                ay_key = (fold_sort_text(ref.author_slot), ref.year_norm)
                if ay_key in seen_author_year:
                    issues.append(
                        CheckIssue(
                            code="ref-ambiguous-year",
                            severity="error",
                            message=(
                                f"{ref.location} shares the same author and year ('{ref.year_raw}') "
                                f"with References entry #{seen_author_year[ay_key]} without 'a'/'b' disambiguation."
                            ),
                            location=ref.location,
                            suggestion="Add year disambiguation letters (e.g., 2020a, 2020b) in both text and References.",
                        )
                    )
                else:
                    seen_author_year[ay_key] = ref.index + 1

    # 4. Completeness cross-checks (body/tables <-> References)
    matched_ref_indices: set[int] = set()
    reported_orphans: set[tuple[str, str]] = set()
    for cit in citations:
        matched_any = False
        for ref in parsed_refs:
            if _reference_matches_citation(ref, cit):
                matched_ref_indices.add(ref.index)
                matched_any = True
        if not matched_any and cit.lead_key:
            key = (cit.lead_key, cit.year_norm)
            if key not in reported_orphans:
                reported_orphans.add(key)
                safe_orphan = strip_control_and_bidi(cit.raw)
                issues.append(
                    CheckIssue(
                        code="orphan-citation",
                        severity="error",
                        message=f"In-text citation {safe_orphan} has no matching entry in References.",
                        location=cit.location,
                        suggestion="Add the missing source to the References list or correct the author/year spelling.",
                    )
                )

    for ref in parsed_refs:
        if ref.index not in matched_ref_indices and ref.lead_key:
            if has_unread_containers:
                issues.append(
                    CheckIssue(
                        code="uncited-reference",
                        severity="info",
                        message=(
                            f"{ref.location} ('{ref.author_slot[:40]}') was not found in scanned body text; "
                            "document also contains unread footnotes, endnotes, or text boxes where it may be cited."
                        ),
                        location=ref.location,
                        suggestion="Confirm whether this work is cited inside footnotes, endnotes, or text boxes.",
                    )
                )
            else:
                issues.append(
                    CheckIssue(
                        code="uncited-reference",
                        severity="error",
                        message=f"{ref.location} ('{ref.author_slot[:40]}') is listed in References but never cited in the text.",
                        location=ref.location,
                        suggestion="Either cite this work in the body or remove it from the References list.",
                    )
                )

    # 5. Source-metadata warnings (e.g. ephemeral social posts with no URL) + optional SourceVerifier
    normalized_cards = (
        [_card_from_input(src, i)[0] for i, src in enumerate(sources)] if sources else []
    )
    for card in normalized_cards:
        stype_src = normalize_source_type(card.source_type)
        if stype_src == SourceType.SOCIAL_MEDIA and not card.url.strip() and not card.doi.strip():
            issues.append(
                CheckIssue(
                    code="social-media-ephemeral-no-url",
                    severity="warning",
                    message=(
                        f"{card.source_id}: Social media post has no URL — unarchived/ephemeral "
                        "posts (stories/livestreams) are generally treated as in-text personal "
                        "communications rather than reference-list entries."
                    ),
                    source_id=card.source_id,
                    suggestion="Add a recoverable post URL or cite as an in-text personal communication.",
                )
            )

    pdf_checks_run = False
    if source_verifier is not None:
        pdf_checks_run = True
        for card in normalized_cards:
            card_lead = (
                _lead_author_key(card.authors[0].family or card.authors[0].literal)
                if card.authors
                else ""
            )
            card_year = (
                str(card.published_date.year)
                if card.published_date and card.published_date.year is not None
                else ""
            )
            matched_cits = [
                c
                for c in citations
                if card_lead
                and c.lead_key == card_lead
                and (not card_year or c.year_norm.startswith(card_year))
            ]
            if matched_cits:
                for mc in matched_cits:
                    loc_obj: Locator | None = (
                        parse_locator(mc.locator_raw) if mc.locator_raw else None
                    )
                    issues.extend(source_verifier.verify_citation(card, locator=loc_obj, quote=""))
            else:
                issues.extend(source_verifier.verify_citation(card, locator=None, quote=""))
        coverage_notes.append("PDF page/quote checks run via supplied verifier.")
    else:
        coverage_notes.append("PDF page/quote checks not verified (no PDFs attached).")

    coverage = CheckCoverage(
        body_paragraphs_scanned=len(body_paras),
        tables_scanned=snapshot.coverage.tables_scanned if snapshot is not None else 0,
        references_scanned=len(ref_paras),
        footnotes_scanned=0,
        text_boxes_skipped=snapshot.text_box_count if snapshot is not None else 0,
        citation_manager_fields_detected=(
            snapshot.coverage.citation_manager_fields_detected if snapshot is not None else 0
        ),
        pdf_page_checks_run=pdf_checks_run,
        notes=tuple(coverage_notes),
    )

    actionable = [i for i in issues if i.severity in {"error", "warning"}]
    verdict: Verdict
    if not actionable:
        verdict = "ready"
        pdf_tail = (
            "PDF page checks verified."
            if pdf_checks_run
            else "PDF page checks not verified (no PDFs attached)."
        )
        summary = (
            f"Ready to submit ({meta.display_name} — {len(citations)} citation(s) and "
            f"{len(parsed_refs)} reference(s) checked; {pdf_tail})"
        )
    else:
        verdict = "needs_input"
        summary = f"Needs your input on {len(actionable)} item(s) ({meta.display_name})."

    return CheckReport(
        style_id=canon_style,
        verdict=verdict,
        issues=tuple(issues),
        coverage=coverage,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Scoped, Zero-Hallucination 3-Way convert() (harvard_ctr <-> apa7 <-> harvard_au)
# ---------------------------------------------------------------------------

_SUPPORTED_CONVERT_STYLES: Final[frozenset[str]] = frozenset({"harvard_ctr", "apa7", "harvard_au"})
_LEGAL_INTEXT_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:Act|Ordinance|Regulations?|Directive|Statute|Constitution)\b|\bv\.?\s++[A-Z])",
    re.IGNORECASE,
)
_NUMERIC_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])\[(?:\d{1,3}(?:\s*+[-\u2013,]\s*+\d{1,3}){0,6})\](?!\()",
)
_HARVARD_REF_DATE_NO_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:1[5-9]\d{2}|20\d{2}|no\s++date|in\s++press)[a-z]?\s*+\)\s++(?!\.)",
    re.IGNORECASE,
)
_APA_REF_DATE_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:1[5-9]\d{2}|20\d{2}|n\.d\.|in\s++press)[a-z]?(?:,\s*+[^()]{1,35})?\s*+\)\.\s++",
    re.IGNORECASE,
)
_SINGLE_QUOTED_REF_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"\)\s++['\u2018][^'\u2018\u2019]{2,200}['\u2019]",
)
_PLAIN_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9\u00C0-\u024F']+")


def _refuse_convert(
    *,
    source_style_id: str,
    target_style_id: str,
    code: str,
    reason: str,
    next_step: str,
    coverage: CheckCoverage | None = None,
) -> ConvertReport:
    cov = coverage or CheckCoverage(pdf_page_checks_run=False, notes=(reason,))
    return ConvertReport(
        source_style_id=source_style_id,
        target_style_id=target_style_id,
        verdict="refused",
        prose_words_changed=0,
        issues=(
            CheckIssue(
                code=code,
                severity="error",
                message=reason,
                suggestion=next_step,
            ),
        ),
        coverage=cov,
        summary=f"Refused: {reason} {next_step}".strip(),
    )


def _split_plain_text_preserving_appendix(
    text: str,
) -> tuple[list[DocxParagraph], list[DocxParagraph], str, list[str]]:
    """Split inline draft text into body, references, heading, and verbatim post-ref lines."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body: list[DocxParagraph] = []
    refs: list[DocxParagraph] = []
    post_ref: list[str] = []
    ref_heading = ""
    state = "body"
    for idx, line in enumerate(lines):
        para = DocxParagraph(index=idx, text=line, runs=(TextRun(line),))
        if state == "body":
            if is_reference_heading_line(line):
                ref_heading = line
                state = "references"
            else:
                body.append(para)
        elif state == "references":
            if is_appendix_stop_line(line):
                state = "post_references"
                post_ref.append(line)
            else:
                refs.append(para)
        else:
            post_ref.append(line)
    return body, refs, ref_heading, post_ref


def _has_unquoted_numeric_citations(paragraphs: Sequence[DocxParagraph]) -> bool:
    for p in paragraphs:
        if p.is_heading:
            continue
        q_spans = find_double_quoted_spans(p.text)
        for m in _NUMERIC_CITE_RE.finditer(p.text):
            if not is_strictly_inside_quotes(m.start(), m.end(), q_spans):
                return True
    return False


def _detect_source_style_and_check_mixing(
    body_paras: Sequence[DocxParagraph],
    table_paras: Sequence[DocxParagraph],
    ref_paras: Sequence[DocxParagraph],
    *,
    requested_source: str,
    target_style_id: str,
) -> tuple[str | None, tuple[str, str, str] | None]:
    """Detect source style across ``harvard_ctr``, ``apa7``, and ``harvard_au`` and refuse mixed inputs.

    Uses orthogonal 3-way compatibility sets rather than binary assumptions, so clean
    ``harvard_au`` (``&`` + ``n.d.`` + ``cited in`` + no author-year comma) is never
    falsely flagged as ``mixed-source-style`` and ambiguous inputs never guess "the other style".
    """
    all_prose = [*body_paras, *table_paras]
    has_numeric = _has_unquoted_numeric_citations(all_prose)

    harvard_plugin = get_style("harvard_ctr")
    if not isinstance(harvard_plugin, BaseStylePlugin):
        return (
            None,
            (
                "unsupported-style",
                "Author-date citation parser is unavailable.",
                "Ensure Camp Cite style plugins are properly registered.",
            ),
        )

    # Pre-scan corporate authors and UNSW title-led films in References
    ref_org_keys: set[str] = set()
    ref_film_keys: set[str] = set()
    for rp in ref_paras:
        raw_rp = " ".join(rp.text.strip().split())
        if not raw_rp:
            continue
        dm = _REF_DATE_PAREN_RE.search(raw_rp)
        unsw_sp = _split_unsw_author_year(raw_rp)
        if dm is not None and (unsw_sp is None or dm.start() < len(unsw_sp[0])):
            a_slot = raw_rp[: dm.start()].strip(" .")
            after_d = ""
        elif unsw_sp is not None:
            a_slot = unsw_sp[0].strip(" .")
            after_d = unsw_sp[2]
        else:
            a_slot = ""
            after_d = ""
        if a_slot:
            lk = _lead_author_key(a_slot)
            if after_d and _UNSW_FILM_AFTER_DATE_RE.match(after_d) is not None and lk:
                ref_film_keys.add(lk)
            if is_organisation_name(a_slot) or ("," not in a_slot and len(a_slot.split()) >= 2):
                if lk:
                    ref_org_keys.add(lk)
                oa = _org_acronym(a_slot)
                if oa:
                    ref_org_keys.add(oa)

    # Orthogonal in-text signal counters
    cit_amp = 0
    cit_and = 0
    narrative_amp = 0
    cit_as_cited_in = 0
    cit_cited_in = 0
    cit_no_date = 0
    cit_nd = 0
    cit_no_comma = 0
    cit_with_comma = 0
    cit_au_legal = 0
    total_author_year_cits = 0

    for p in all_prose:
        if p.is_heading:
            continue
        for cand in harvard_plugin.parse_citations(p.text):
            total_author_year_cits += 1
            if cand.cluster is None:
                continue
            parsed_items = cand.extra.get("parsed_items", ())
            for meta in parsed_items:
                author_t = str(meta.get("author_text", ""))
                lead_k = str(meta.get("lead_key", ""))
                juris_tail = str(meta.get("jurisdiction_tail", ""))
                is_org = is_organisation_name(author_t) or (bool(lead_k) and lead_k in ref_org_keys)
                is_film = bool(lead_k) and lead_k in ref_film_keys
                is_legal_t = _LEGAL_INTEXT_TITLE_RE.search(author_t) is not None
                is_case_t = re.search(r"\bv\.?\s++[A-Z]", author_t) is not None
                sec = str(meta.get("secondary_connector", ""))
                is_paren_ctx = cand.cluster.form == "parenthetical" or bool(sec)
                if is_paren_ctx:
                    if meta.get("has_amp") and not is_org:
                        cit_amp += 1
                    if (
                        meta.get("has_and")
                        and not is_org
                        and not is_legal_t
                        and not is_case_t
                        and not is_film
                    ):
                        cit_and += 1
                    if _AU_JURIS_PAREN_RE.fullmatch(juris_tail) is not None:
                        cit_au_legal += 1
                    if meta.get("has_author_year_comma") is True:
                        if not is_film:
                            cit_with_comma += 1
                    elif meta.get("has_author_year_comma") is False:
                        if is_case_t:
                            cit_au_legal += 1
                        elif not is_legal_t:
                            cit_no_comma += 1
                elif cand.cluster.form == "narrative":
                    if meta.get("has_amp") and not is_org:
                        narrative_amp += 1
                if sec == "as cited in":
                    cit_as_cited_in += 1
                elif sec == "cited in":
                    cit_cited_in += 1
                yr_raw = str(meta.get("year_raw", "")).casefold()
                if yr_raw.startswith("n.d"):
                    cit_nd += 1
                elif yr_raw.startswith("no date"):
                    cit_no_date += 1

    # Numeric citations mixed with author-year (or numeric-only)
    if has_numeric:
        if total_author_year_cits > 0 or ref_paras:
            return (
                None,
                (
                    "mixed-source-style",
                    "Detected numeric citations (such as '[1]') mixed with author-year referencing.",
                    "Standardise the document into a single supported source style ('harvard_ctr', 'apa7', or 'harvard_au') before converting.",
                ),
            )
        return (
            None,
            (
                "unsupported-style",
                "Numeric citation styles are not supported for conversion yet.",
                "Camp Cite converts between Harvard (Cite Them Right, UK), APA 7th Edition, and Harvard (Australian / UNSW).",
            ),
        )

    # Compute orthogonal body compatibility set and vote scores
    body_compat: set[str] = set(_SUPPORTED_CONVERT_STYLES)
    body_scores: dict[str, int] = {"harvard_ctr": 0, "apa7": 0, "harvard_au": 0}
    has_body_signal = False

    if cit_amp > 0:
        body_compat &= {"apa7", "harvard_au"}
        body_scores["apa7"] += cit_amp * 2
        body_scores["harvard_au"] += cit_amp * 2
        has_body_signal = True
    if cit_and > 0:
        body_compat &= {"harvard_ctr"}
        body_scores["harvard_ctr"] += cit_and * 3
        has_body_signal = True
    if cit_as_cited_in > 0:
        body_compat &= {"apa7"}
        body_scores["apa7"] += cit_as_cited_in * 3
        has_body_signal = True
    if cit_cited_in > 0:
        body_compat &= {"harvard_ctr", "harvard_au"}
        body_scores["harvard_ctr"] += cit_cited_in * 2
        body_scores["harvard_au"] += cit_cited_in * 2
        has_body_signal = True
    if cit_no_date > 0:
        body_compat &= {"harvard_ctr"}
        body_scores["harvard_ctr"] += cit_no_date * 3
        has_body_signal = True
    if cit_nd > 0:
        body_compat &= {"apa7", "harvard_au"}
        body_scores["apa7"] += cit_nd * 2
        body_scores["harvard_au"] += cit_nd * 2
        has_body_signal = True
    if cit_no_comma > 0:
        body_compat &= {"harvard_au"}
        body_scores["harvard_au"] += cit_no_comma * 3
        has_body_signal = True
    if cit_au_legal > 0:
        body_compat &= {"harvard_au"}
        body_scores["harvard_au"] += cit_au_legal * 3
        has_body_signal = True
    if cit_with_comma > 0:
        body_compat &= {"harvard_ctr", "apa7"}
        body_scores["harvard_ctr"] += cit_with_comma
        body_scores["apa7"] += cit_with_comma
        has_body_signal = True

    # Scan References for orthogonal CTR / APA / UNSW structural markers
    ref_strong: dict[str, int] = {"harvard_ctr": 0, "apa7": 0, "harvard_au": 0}
    ref_soft: dict[str, int] = {"harvard_ctr": 0, "apa7": 0, "harvard_au": 0}

    for rp in ref_paras:
        raw = " ".join(rp.text.strip().split())
        if not raw:
            continue
        is_au_case_ref = _AU_LEGAL_CASE_REF_RE.search(raw) is not None
        is_au_statute_ref = _AU_LEGAL_STATUTE_REF_RE.search(raw) is not None
        is_legal_reporter_ref = (
            is_au_case_ref
            or _LEGAL_CASE_REPORTER_REF_RE.search(raw) is not None
            or _is_ctr_roman_case_line(raw)
        )
        date_m = None if is_legal_reporter_ref else _REF_DATE_PAREN_RE.search(raw)
        unsw_sp = None if is_legal_reporter_ref else _split_unsw_author_year(raw)
        has_unparen_date = unsw_sp is not None and (
            date_m is None or len(unsw_sp[0]) < date_m.start()
        )
        has_paren_date = date_m is not None and not has_unparen_date

        author_slot = (
            raw[: date_m.start()].strip()
            if (has_paren_date and date_m is not None)
            else (unsw_sp[0].strip() if (has_unparen_date and unsw_sp is not None) else "")
        )
        author_slot_is_org = is_organisation_name(author_slot)

        has_ctr = False
        has_apa = False
        has_au = False

        # Exclusive CTR reference markers
        if (
            _AVAILABLE_AT_RE.search(raw) is not None
            or _ACCESSED_RE.search(raw) is not None
            or (has_paren_date and _SINGLE_QUOTED_REF_TITLE_RE.search(raw) is not None)
            or (
                has_paren_date
                and date_m is not None
                and date_m.group(1).casefold().startswith("no date")
            )
            or (
                has_paren_date
                and "," in author_slot
                and _AUTHOR_AND_RE.search(author_slot) is not None
                and not author_slot_is_org
            )
        ):
            has_ctr = True

        # Exclusive APA reference markers (parenthesized year + APA structural cues)
        if has_paren_date and (
            _RETRIEVED_FROM_RE.search(raw) is not None
            or (date_m is not None and date_m.group(1).casefold().startswith("n.d"))
            or (
                "," in author_slot
                and _AUTHOR_AMP_RE.search(author_slot) is not None
                and not author_slot_is_org
            )
            or (
                _AVAILABLE_AT_RE.search(raw) is None
                and any(is_doi_url(tok) for tok in re.findall(r"https?://[^\s<>()\"']{4,260}", raw))
            )
        ):
            has_apa = True

        # Exclusive UNSW (harvard_au) reference markers
        if has_unparen_date or (
            not has_paren_date
            and (
                _UNSW_ACCESSED_RE.search(raw) is not None
                or _UNSW_ANGLE_URL_RE.search(raw) is not None
                or _UNSW_VOL_NO_RE.search(raw) is not None
                or (_AVAILABLE_AT_RE.search(raw) is None and _UNSW_DOI_RE.search(raw) is not None)
            )
        ):
            has_au = True

        if has_ctr:
            ref_strong["harvard_ctr"] += 1
        if has_apa:
            ref_strong["apa7"] += 1
        if has_au:
            ref_strong["harvard_au"] += 1

        if has_paren_date and not is_legal_reporter_ref and _HARVARD_REF_DATE_NO_DOT_RE.search(raw):
            ref_soft["harvard_ctr"] += 1
        if has_paren_date and not is_legal_reporter_ref and _APA_REF_DATE_DOT_RE.search(raw):
            ref_soft["apa7"] += 1
        if has_unparen_date or is_au_case_ref or is_au_statute_ref:
            ref_soft["harvard_au"] += 1

    # Mixed style checks (within body, within references, or body vs references)
    if not body_compat or (narrative_amp > 0 and (has_body_signal or any(ref_strong.values()))):
        return (
            None,
            (
                "mixed-source-style",
                "Detected mixed citation styles in the body text.",
                "Make the draft consistent in one source style ('harvard_ctr', 'apa7', or 'harvard_au') first, then run convert again.",
            ),
        )

    active_ref_styles = {st for st, cnt in ref_strong.items() if cnt > 0}
    if len(active_ref_styles) > 1:
        return (
            None,
            (
                "mixed-source-style",
                "Detected mixed reference styles in the References list.",
                "Clean up mixed-style entries so the source list uses one consistent style before converting.",
            ),
        )

    ref_compat: set[str] = (
        active_ref_styles if active_ref_styles else set(_SUPPORTED_CONVERT_STYLES)
    )
    overall_compat = body_compat & ref_compat
    if not overall_compat:
        return (
            None,
            (
                "mixed-source-style",
                "Detected conflicting styles between in-text citations and the References list.",
                "Align in-text citations and References to one consistent source style before converting.",
            ),
        )

    if requested_source != "auto":
        return (requested_source, None)

    if total_author_year_cits == 0 and not ref_paras:
        return (
            None,
            (
                "empty-input",
                "No citations or references were found to convert.",
                "Provide a draft containing citations and a References list.",
            ),
        )

    if len(overall_compat) == 1:
        detected = next(iter(overall_compat))
    else:
        # Rank ONLY among styles in overall_compat using strong + soft evidence; never guess when tied!
        scored = {
            st: ref_strong[st] * 4 + body_scores[st] * 2 + ref_soft[st] for st in overall_compat
        }
        best_score = max(scored.values())
        winners = [st for st, sc in scored.items() if sc == best_score]
        if best_score == 0 or len(winners) > 1:
            return (
                None,
                (
                    "ambiguous-source-style",
                    "Could not uniquely determine the document's source citation style from style-neutral citations.",
                    "Pass source_style explicitly ('harvard_ctr', 'apa7', or 'harvard_au') and run convert again.",
                ),
            )
        detected = winners[0]

    if detected == target_style_id:
        tgt_name = get_style(target_style_id).metadata.display_name
        return (
            None,
            (
                "same-source-and-target-style",
                f"This document already appears to be formatted in {tgt_name}.",
                "Choose a different target style or pass source_style explicitly if this is a draft conversion.",
            ),
        )
    return (detected, None)


def _card_all_surnames_folded(card: SourceCard) -> tuple[str, ...]:
    creators = card.authors if card.authors else card.editors
    out: list[str] = []
    for c in creators:
        name = c.literal.strip() if c.is_organisation else c.family.strip()
        key = lead_author_key(name)
        if key:
            out.append(key)
    return tuple(out)


def _citation_named_surnames_folded(author_text: str) -> tuple[str, ...]:
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned:
        return ()
    if is_organisation_name(cleaned):
        return (lead_author_key(cleaned),)
    parts = [p.strip() for p in re.split(r",?\s++(?:&|and)\s++|,\s++", cleaned) if p.strip()]
    out: list[str] = []
    for p in parts:
        if re.fullmatch(r"(?:[A-Z]\.?\s*+){1,3}", p):
            continue
        k = lead_author_key(p)
        if k:
            out.append(k)
    return tuple(out)


def _extract_citation_lead_initials_folded(author_text: str) -> str:
    """Extract folded lead-author initials from UNSW inverted (``Smith, A K``) or leading (``A. K. Smith`` / ``A K Smith``)."""
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned or is_organisation_name(cleaned):
        return ""
    first = re.split(r",?\s++(?:&|and)\s++", cleaned, maxsplit=1)[0].strip(" ,.;:")
    if "," in first:
        after_comma = first.split(",", 1)[1].strip()
        if _INVERTED_INITS_ONLY_RE.fullmatch(after_comma) is not None:
            return "".join(ch.lower() for ch in after_comma if ch.isalpha())
    lead_m = _LEADING_INIT_PREFIX_RE.match(first)
    if lead_m is not None:
        return "".join(ch.lower() for ch in lead_m.group(0) if ch.isalpha())
    return ""


def _card_lead_initials_folded(card: SourceCard) -> str:
    creators = card.authors if card.authors else card.editors
    if not creators:
        return ""
    lead = creators[0]
    if lead.is_organisation or lead.is_mononym or lead.static_ordering:
        return ""
    return "".join(ch.lower() for ch in _unsw_format_initials(lead.given) if ch.isalpha())


def _match_item_to_references(
    meta: Mapping[str, Any],
    ref_records: Sequence[tuple[SourceCard, str, str]],
    *,
    source_style_id: str,
    target_style_id: str,
) -> tuple[str, str]:
    """Match one parsed citation item to parsed references.

    Returns ``(status, detail)`` where ``status`` is one of:
    - ``"linked"`` (``detail`` = matched ``source_id``)
    - ``"ambiguous"`` (2+ distinct references match without disambiguation)
    - ``"ambiguous-et-al"`` (APA ``et al.`` -> Harvard CTR with unknown 3-vs-4 author count)
    - ``"orphan"`` (no matching reference found)
    """
    lead_key = str(meta.get("lead_key", ""))
    year_norm = str(meta.get("year_norm", ""))
    year_suffix = str(meta.get("year_suffix", ""))
    author_text = str(meta.get("author_text", ""))
    has_et_al = bool(meta.get("has_et_al", False))
    named_surnames = _citation_named_surnames_folded(author_text)

    if not lead_key:
        return ("orphan", "")

    candidates: list[SourceCard] = []
    for card, ref_year_norm, _ref_suf in ref_records:
        creators = card.authors if card.authors else card.editors
        if not creators:
            # Check anonymous title match (and statutes whose embedded year was split out)
            title_key = lead_author_key(card.title)
            author_ok = bool(title_key and title_key == lead_key)
            if not author_ok and title_key and len(year_norm) >= 4 and year_norm[:4].isdigit():
                embedded_prefix = f"{lead_key} {year_norm[:4]}"
                author_ok = title_key == embedded_prefix or title_key.startswith(
                    f"{embedded_prefix}/"
                )
        else:
            first = creators[0]
            first_raw = (first.literal or first.family) if first.is_organisation else first.family
            ref_lead = lead_author_key(first_raw)
            ref_abbr = (
                (first.organisation_abbreviation or "").casefold() if first.is_organisation else ""
            )
            ref_acr = org_acronym(first_raw) if first.is_organisation else ""
            author_ok = (
                ref_lead == lead_key
                or (bool(ref_abbr) and ref_abbr == lead_key)
                or (bool(ref_acr) and ref_acr == lead_key)
            )
        if not author_ok:
            continue

        if year_norm and ref_year_norm:
            if year_suffix:
                if ref_year_norm != year_norm:
                    continue
            else:
                # Citation has no a/b suffix: match exact base year (so 2020 matches 2020, 2020a, 2020b -> ambiguity!)
                if ref_year_norm[:4].isdigit():
                    ref_base = re.sub(r"[a-z]$", "", ref_year_norm)
                elif ref_year_norm.startswith("nd") and len(ref_year_norm) == 3:
                    ref_base = "nd"
                elif ref_year_norm.startswith("inpress") and len(ref_year_norm) == 8:
                    ref_base = "inpress"
                else:
                    ref_base = ref_year_norm
                if ref_year_norm != year_norm and ref_base != year_norm:
                    continue
        candidates.append(card)

    if not candidates:
        if (
            source_style_id == "apa7"
            and target_style_id in {"harvard_ctr", "harvard_au"}
            and has_et_al
        ):
            return ("ambiguous-et-al", "")
        return ("orphan", "")

    # Narrow same-surname collisions using lead-author initials (e.g. "Smith, A K" or "A. K. Smith")
    if len(candidates) > 1:
        cit_inits = _extract_citation_lead_initials_folded(author_text)
        if cit_inits:
            exact_inits = [c for c in candidates if _card_lead_initials_folded(c) == cit_inits]
            if exact_inits and len(exact_inits) < len(candidates):
                candidates = exact_inits
            elif not exact_inits:
                prefix_inits = [
                    c for c in candidates if _card_lead_initials_folded(c).startswith(cit_inits)
                ]
                if prefix_inits and len(prefix_inits) < len(candidates):
                    candidates = prefix_inits

    # Narrow multi-author vs single-author collisions when citation names specific authors
    if len(candidates) > 1 and not has_et_al and named_surnames:
        exact_author_matches = [
            c for c in candidates if _card_all_surnames_folded(c) == named_surnames
        ]
        if len(exact_author_matches) == 1:
            candidates = exact_author_matches
    elif len(candidates) > 1 and has_et_al:
        multi_author_matches = [
            c for c in candidates if len(c.authors or c.editors) >= 3 or c.has_et_al
        ]
        if len(multi_author_matches) == 1:
            candidates = multi_author_matches

    if len(candidates) > 1:
        return ("ambiguous", "")

    matched = candidates[0]
    if source_style_id == "apa7" and target_style_id in {"harvard_ctr", "harvard_au"} and has_et_al:
        total_listed = len(matched.authors or matched.editors)
        if matched.has_et_al and total_listed < 4:
            return ("ambiguous-et-al", matched.source_id)

    return ("linked", matched.source_id)


def _resolver_matches_card(original: SourceCard, resolved: SourceCard) -> bool:
    """Verify a resolver candidate genuinely matches ``original`` before merging missing fields."""
    if original.doi.strip() and resolved.doi.strip():
        return canonical_doi(original.doi) == canonical_doi(resolved.doi)
    orig_title = fold_sort_text(original.title)
    res_title = fold_sort_text(resolved.title)
    if not orig_title or not res_title:
        return False
    orig_words = set(orig_title.split())
    res_words = set(res_title.split())
    if not orig_words:
        return False
    overlap = len(orig_words & res_words) / len(orig_words)
    if overlap < 0.7:
        return False
    if (
        original.published_date
        and original.published_date.year is not None
        and resolved.published_date
        and resolved.published_date.year is not None
        and original.published_date.year != resolved.published_date.year
    ):
        return False
    return True


def _enrich_missing_target_fields(
    card: SourceCard,
    *,
    target_style_id: str,
    resolver: MetadataResolver,
) -> tuple[SourceCard, int]:
    """Enrich missing target-style fields via ``resolver`` using metadata-only queries."""
    missing, _chk = _missing_fields_for_style(
        card,
        style_id=target_style_id,
        was_bare_offline=False,
        ignore_explicit_no_date=True,
    )
    if not missing:
        return (card, 0)

    resolved: SourceCard | None = None
    stype_card = normalize_source_type(card.source_type)
    if card.doi.strip():
        resolved = resolver.resolve_doi(card.doi.strip())
    elif card.title.strip() and stype_card not in _NON_REGISTRY_TITLE_TYPES:
        lead = card.authors[0].family if card.authors else ""
        yr = card.published_date.year if card.published_date else None
        matches = resolver.resolve_query(title=card.title.strip(), author=lead, year=yr)
        if matches:
            resolved = matches[0]

    if resolved is None or not _resolver_matches_card(card, resolved):
        return (card, 0)

    merged = _merge_resolved_card(card, resolved)
    filled = 0
    for fld in (
        "authors",
        "editors",
        "published_date",
        "title",
        "container_title",
        "volume",
        "issue",
        "pages",
        "publisher",
        "publisher_place",
        "institution",
        "doi",
        "url",
    ):
        if not getattr(card, fld) and getattr(merged, fld):
            filled += 1
    return (merged, filled)


def _apply_text_replacements(
    text: str,
    replacements: Sequence[DocxSpanReplacement],
) -> tuple[str, int]:
    """Apply non-overlapping span replacements to ``text`` and return ``(new_text, prose_words_changed)``."""
    if not replacements:
        return (text, 0)
    ordered = sorted(replacements, key=lambda r: r.start)
    before_prose_chunks: list[str] = []
    after_chunks: list[str] = []
    after_prose_chunks: list[str] = []
    cursor = 0
    for rep in ordered:
        if rep.start < cursor or rep.end > len(text):
            continue
        if text[rep.start : rep.end] != rep.expected_text:
            continue
        prose_slice = text[cursor : rep.start]
        before_prose_chunks.append(prose_slice)
        after_prose_chunks.append(prose_slice)
        after_chunks.append(prose_slice)
        after_chunks.append("".join(r.text for r in rep.replacement_runs))
        cursor = rep.end
    tail = text[cursor:]
    before_prose_chunks.append(tail)
    after_prose_chunks.append(tail)
    after_chunks.append(tail)

    before_words = _PLAIN_WORD_RE.findall(" ".join(before_prose_chunks))
    after_words = _PLAIN_WORD_RE.findall(" ".join(after_prose_chunks))
    diff_count = 0 if before_words == after_words else abs(len(before_words) - len(after_words)) + 1
    return ("".join(after_chunks), diff_count)


def _attach_narrative_possessive(
    runs: tuple[TextRun, ...],
    possessive_suffix: str,
) -> tuple[TextRun, ...]:
    """Re-attach a narrative possessive suffix (e.g. ``'s`` / ``’s`` / ``'``) before `` (Year)``."""
    if not possessive_suffix or not runs:
        return runs
    out: list[TextRun] = []
    inserted = False
    for run in runs:
        if not inserted and " (" in run.text:
            pos = run.text.index(" (")
            if not run.italic:
                out.append(replace(run, text=run.text[:pos] + possessive_suffix + run.text[pos:]))
            else:
                if pos > 0:
                    out.append(replace(run, text=run.text[:pos]))
                out.append(TextRun(possessive_suffix))
                out.append(replace(run, text=run.text[pos:]))
            inserted = True
        else:
            out.append(run)
    return tuple(out)


def _strip_placeholder_entry(entry: ReferenceEntry) -> ReferenceEntry:
    if not _PLACEHOLDER_RE.search(entry.text):
        return entry
    cleaned_runs = tuple(
        replace(r, text=_PLACEHOLDER_RE.sub("", r.text))
        for r in entry.runs
        if _PLACEHOLDER_RE.sub("", r.text)
    )
    cleaned_text = "".join(r.text for r in cleaned_runs).strip()
    return replace(entry, text=cleaned_text, runs=cleaned_runs)


def convert(
    target: Path | TextDraftInput | str,
    *,
    target_style: str,
    source_style: str = "auto",
    output_docx: Path | None = None,
    resolver: MetadataResolver | None = None,
    overwrite: bool = False,
    allow_flatten_fields: bool = False,
) -> ConvertReport:
    """Convert citations and references across ``harvard_ctr``, ``apa7``, and ``harvard_au`` with zero hallucination.

    Only ``pathlib.Path`` targets open a ``.docx`` file from disk; ``str`` and
    ``TextDraftInput`` are always parsed as inline text.
    """
    # 1. Validate target and explicit source styles
    try:
        target_plugin = get_style(target_style)
    except KeyError:
        return _refuse_convert(
            source_style_id=source_style,
            target_style_id=target_style,
            code="unsupported-style",
            reason=f"Target style '{target_style}' is not supported.",
            next_step="Choose 'harvard_ctr', 'apa7', or 'harvard_au'.",
        )
    target_meta = target_plugin.metadata
    target_style_id = target_meta.style_id
    if target_style_id not in _SUPPORTED_CONVERT_STYLES:
        return _refuse_convert(
            source_style_id=source_style,
            target_style_id=target_style_id,
            code="unsupported-style",
            reason=f"Target style '{target_meta.display_name}' is not supported for conversion.",
            next_step="Choose 'harvard_ctr', 'apa7', or 'harvard_au'.",
        )

    requested_source = source_style.strip().casefold() or "auto"
    if requested_source != "auto":
        try:
            explicit_src_plugin = get_style(source_style)
        except KeyError:
            return _refuse_convert(
                source_style_id=source_style,
                target_style_id=target_style_id,
                code="unsupported-style",
                reason=f"Source style '{source_style}' is not supported.",
                next_step="Use 'auto', 'harvard_ctr', 'apa7', or 'harvard_au'.",
            )
        if (
            explicit_src_plugin.metadata.style_id not in _SUPPORTED_CONVERT_STYLES
            or not explicit_src_plugin.metadata.capabilities.supports_parse
        ):
            return _refuse_convert(
                source_style_id=explicit_src_plugin.metadata.style_id,
                target_style_id=target_style_id,
                code="unsupported-style",
                reason=f"Source style '{explicit_src_plugin.metadata.display_name}' does not support conversion parsing.",
                next_step="Choose 'harvard_ctr', 'apa7', or 'harvard_au' as the source style.",
            )
        requested_source = explicit_src_plugin.metadata.style_id
        if requested_source == target_style_id:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="same-source-and-target-style",
                reason=f"Source style and target style are both {target_meta.display_name}.",
                next_step="Choose a different target style to convert into.",
            )

    # 2. Output overwrite & symlink safety BEFORE reading or writing
    out_path: Path | None = Path(output_docx) if output_docx is not None else None
    if out_path is not None:
        try:
            reject_symlink_chain(out_path)
        except DocxRefusalError as exc:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code=exc.code,
                reason=exc.reason,
                next_step=exc.next_step,
            )
        if isinstance(target, Path) and out_path.resolve() == target.resolve():
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="same-file-overwrite",
                reason="Refused to overwrite the original Word file in place.",
                next_step="Choose a different output filename so the original document stays untouched.",
            )
        if out_path.exists() and not overwrite:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="file-exists",
                reason=f"Refused to overwrite existing file '{out_path.name}'.",
                next_step="Choose a new output filename or pass overwrite=True to replace it.",
            )

    # 3. Strict Path-only file reading vs inline text parsing
    snapshot: DocxDocumentSnapshot | None = None
    body_paras: list[DocxParagraph] = []
    table_paras: list[DocxParagraph] = []
    ref_paras: list[DocxParagraph] = []
    ref_heading = ""
    post_ref_lines: list[str] = []
    coverage_notes: list[str] = []

    if isinstance(target, Path):
        try:
            snapshot = read_docx(target)
        except DocxRefusalError as exc:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code=exc.code,
                reason=exc.reason,
                next_step=exc.next_step,
            )

        # Strict refusal matrix for destructive Word structures
        if snapshot.has_tracked_changes:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="tracked-changes-refused",
                reason="This Word document contains active Track Changes, which cannot be preserved safely during style conversion.",
                next_step="Accept or reject all Track Changes in Word, save a clean copy, and run convert again.",
                coverage=snapshot.coverage,
            )
        if snapshot.has_comments:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="comments-refused",
                reason=f"This Word document contains {snapshot.comment_count} unresolved Word comment(s), which cannot be preserved safely during conversion.",
                next_step="Resolve or remove margin comments in Word and run convert again.",
                coverage=snapshot.coverage,
            )
        if snapshot.has_footnotes or snapshot.has_endnotes:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="footnotes-endnotes-refused",
                reason="This Word document contains footnotes or endnotes, which are outside scoped author-date conversion.",
                next_step="Convert footnote/endnote citations manually or remove footnotes/endnotes before converting.",
                coverage=snapshot.coverage,
            )
        if snapshot.has_text_boxes:
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="text-boxes-refused",
                reason=f"This Word document contains {snapshot.text_box_count} text box(es), which cannot be safely converted automatically.",
                next_step="Move text out of text boxes into regular paragraphs before converting.",
                coverage=snapshot.coverage,
            )
        if snapshot.third_party_citation_fields and not allow_flatten_fields:
            managers = ", ".join(snapshot.third_party_citation_fields)
            return _refuse_convert(
                source_style_id=requested_source,
                target_style_id=target_style_id,
                code="citation-manager-fields-refused",
                reason=f"This Word document contains live citation-manager fields ({managers}).",
                next_step=(
                    f"Switch the referencing style directly inside {managers}, or pass "
                    "allow_flatten_fields=True to convert a flattened copy."
                ),
                coverage=snapshot.coverage,
            )

        body_paras = list(snapshot.body_paragraphs)
        table_paras = [p for p in snapshot.table_paragraphs if not p.in_post_references]
        ref_paras = list(snapshot.reference_paragraphs)
        ref_heading = snapshot.references_heading
        coverage_notes = [n for n in snapshot.coverage.notes if "PDF page/quote" not in n]
        if snapshot.third_party_citation_fields and allow_flatten_fields:
            managers = ", ".join(snapshot.third_party_citation_fields)
            coverage_notes.append(
                f"Flattened third-party citation fields ({managers}) on the converted copy only."
            )
    elif isinstance(target, TextDraftInput):
        if target.references.strip():
            body_paras = [
                DocxParagraph(index=i, text=line.strip(), runs=(TextRun(line.strip()),))
                for i, line in enumerate(target.body.splitlines())
                if line.strip()
            ]
            ref_lines_raw = [
                line.strip() for line in target.references.splitlines() if line.strip()
            ]
            in_post = False
            for i, line in enumerate(ref_lines_raw):
                if in_post:
                    post_ref_lines.append(line)
                    continue
                if is_reference_heading_line(line) and i == 0:
                    ref_heading = line
                    continue
                if is_appendix_stop_line(line):
                    in_post = True
                    post_ref_lines.append(line)
                    coverage_notes.append(
                        f"Preserved post-references section starting at '{line}'."
                    )
                    continue
                ref_paras.append(DocxParagraph(index=i, text=line, runs=(TextRun(line),)))
        else:
            body_paras, ref_paras, ref_heading, post_ref_lines = (
                _split_plain_text_preserving_appendix(target.body)
            )
            if post_ref_lines:
                coverage_notes.append(
                    f"Preserved {len(post_ref_lines)} post-references paragraph(s) verbatim."
                )
    elif isinstance(target, str):
        body_paras, ref_paras, ref_heading, post_ref_lines = _split_plain_text_preserving_appendix(
            target
        )
        if post_ref_lines:
            coverage_notes.append(
                f"Preserved {len(post_ref_lines)} post-references paragraph(s) verbatim."
            )
    else:
        raise TypeError(f"Unsupported convert() target type: {type(target).__name__}")

    # 4. Detect source style & refuse mixed styles
    detected_source, refusal = _detect_source_style_and_check_mixing(
        body_paras,
        table_paras,
        ref_paras,
        requested_source=requested_source,
        target_style_id=target_style_id,
    )
    if refusal is not None or detected_source is None:
        code, reason, next_step = refusal or (
            "unsupported-style",
            "Could not determine a supported source style.",
            "Specify source_style='harvard_ctr', 'apa7', or 'harvard_au'.",
        )
        return _refuse_convert(
            source_style_id=requested_source,
            target_style_id=target_style_id,
            code=code,
            reason=reason,
            next_step=next_step,
            coverage=snapshot.coverage if snapshot is not None else None,
        )

    source_style_id = detected_source
    source_plugin = get_style(source_style_id)
    if not isinstance(source_plugin, BaseStylePlugin):
        return _refuse_convert(
            source_style_id=source_style_id,
            target_style_id=target_style_id,
            code="unsupported-style",
            reason=f"Source style '{source_style_id}' does not support parsing.",
            next_step="Choose 'harvard_ctr', 'apa7', or 'harvard_au' as the source style.",
            coverage=snapshot.coverage if snapshot is not None else None,
        )
    source_meta = source_plugin.metadata

    # 5. Parse References list
    ref_candidates: list[tuple[DocxParagraph, ParseCandidate]] = []
    if ref_paras:
        parsed_ref_cands = source_plugin.parse_references([p.text for p in ref_paras])
        ref_candidates = list(zip(ref_paras, parsed_ref_cands, strict=True))

    parsed_cards: list[SourceCard] = []
    parsed_ref_records: list[tuple[SourceCard, str, str]] = []
    unparsed_refs: list[tuple[int, DocxParagraph, ParseCandidate]] = []
    elided_ref_ids: set[str] = set()
    fields_enriched_online = 0
    used_online_lookup = False

    for idx, (orig_para, cand) in enumerate(ref_candidates):
        if cand.card is None or cand.confidence == "low":
            unparsed_refs.append((idx, orig_para, cand))
            continue
        if normalize_source_type(cand.card.source_type) not in {
            SourceType.LEGISLATION,
            SourceType.CASE_LAW,
            SourceType.SOCIAL_MEDIA,
            SourceType.AUDIOVISUAL,
            SourceType.SOFTWARE,
            SourceType.DATASET,
            SourceType.CONFERENCE_PAPER,
            SourceType.STANDARD,
        } and _is_unparsed_extended_reference(orig_para.text):
            unparsed_refs.append((idx, orig_para, cand))
            continue
        card = cand.card
        if "elided-author-list" in cand.warnings:
            elided_ref_ids.add(card.source_id)
        if resolver is not None:
            missing_before, _ = _missing_fields_for_style(
                card,
                style_id=target_style_id,
                was_bare_offline=False,
                ignore_explicit_no_date=True,
            )
            if missing_before:
                used_online_lookup = True
                card, filled_now = _enrich_missing_target_fields(
                    card, target_style_id=target_style_id, resolver=resolver
                )
                fields_enriched_online += filled_now
        parsed_cards.append(card)
        parsed_ref_records.append(
            (
                card,
                str(cand.extra.get("year_norm", "")),
                str(cand.extra.get("year_suffix", "")),
            )
        )

    # 6. Parse in-text citations in body + tables
    body_parsed_cits: list[tuple[DocxParagraph, tuple[ParseCandidate, ...]]] = []
    table_parsed_cits: list[tuple[DocxParagraph, tuple[ParseCandidate, ...]]] = []
    total_detected_citations = 0

    for p in body_paras:
        if p.is_heading:
            continue
        cands = source_plugin.parse_citations(p.text)
        if cands:
            total_detected_citations += len(cands)
            body_parsed_cits.append((p, cands))

    for p in table_paras:
        cands = source_plugin.parse_citations(p.text)
        if cands:
            total_detected_citations += len(cands)
            table_parsed_cits.append((p, cands))

    # Refuse if body contains citations that depend on a missing or completely unparseable References list
    if total_detected_citations > 0 and (not ref_paras or not parsed_cards):
        return _refuse_convert(
            source_style_id=source_style_id,
            target_style_id=target_style_id,
            code="missing-or-unparseable-references",
            reason=(
                "Body text contains in-text citations, but the References list is missing "
                "or could not be parsed reliably."
            ),
            next_step="Include a clean References section in the document and run convert again.",
            coverage=snapshot.coverage if snapshot is not None else None,
        )

    if total_detected_citations == 0 and not ref_paras:
        return _refuse_convert(
            source_style_id=source_style_id,
            target_style_id=target_style_id,
            code="empty-input",
            reason="No citations or references were found to convert.",
            next_step="Provide a draft containing citations and/or a References list.",
            coverage=snapshot.coverage if snapshot is not None else None,
        )

    # 7. Link citations to parsed references with strict flag-and-leave-untouched rules
    issues: list[CheckIssue] = []
    before_you_submit: list[str] = []
    citations_unchanged = 0
    matched_mismatches: set[int] = set()
    field_mismatches = snapshot.field_visible_mismatches if snapshot is not None else ()

    def _find_matching_field_mismatch(
        location_num: int, is_table: bool, raw_cit: str
    ) -> int | None:
        for mm_idx, mm in enumerate(field_mismatches):
            loc_low = mm.location.casefold()
            if is_table and "table" not in loc_low:
                continue
            if not is_table and f"paragraph {location_num}" not in loc_low:
                continue
            if mm.visible_text and (mm.visible_text in raw_cit or raw_cit in mm.visible_text):
                return mm_idx
        return None

    # Track linked clusters waiting for Pass 2 rendering
    linked_targets: list[tuple[bool, int, ParseCandidate, CitationCluster]] = []
    occ_counter = 0

    def _process_paragraph_cits(
        para: DocxParagraph,
        cands: Sequence[ParseCandidate],
        *,
        is_table: bool,
    ) -> None:
        nonlocal citations_unchanged, occ_counter
        loc_label = (
            f"Table cell {para.index + 1}" if is_table else f"Body paragraph {para.index + 1}"
        )
        for cand in cands:
            mm_idx = _find_matching_field_mismatch(para.index + 1, is_table, cand.raw_text)
            if mm_idx is not None:
                matched_mismatches.add(mm_idx)
                citations_unchanged += 1
                msg = (
                    f"Left citation {cand.raw_text} untouched at {loc_label} because its "
                    "visible text conflicts with the underlying Word citation field."
                )
                issues.append(
                    CheckIssue(
                        code="citation-field-mismatch",
                        severity="error",
                        message=msg,
                        location=loc_label,
                        suggestion="Refresh or re-insert this citation field in Word.",
                    )
                )
                before_you_submit.append(f"{loc_label}: {msg}")
                continue

            if cand.extra.get("partial_cluster") or cand.cluster is None:
                citations_unchanged += 1
                msg = (
                    f"Left multi-citation parenthesis {cand.raw_text} untouched at {loc_label} "
                    "because part of the cluster could not be parsed cleanly."
                )
                issues.append(
                    CheckIssue(
                        code="partial-cluster-unresolved",
                        severity="warning",
                        message=msg,
                        location=loc_label,
                        suggestion=f"Update {cand.raw_text} manually to {target_meta.display_name}.",
                    )
                )
                before_you_submit.append(
                    f"{loc_label}: Review and convert {cand.raw_text} manually."
                )
                continue

            parsed_metas = cand.extra.get("parsed_items", ())
            resolved_items: list[CitationItem] = []
            failures: list[str] = []
            linked_count = 0

            for item, meta in zip(cand.cluster.items, parsed_metas, strict=True):
                status, detail = _match_item_to_references(
                    meta,
                    parsed_ref_records,
                    source_style_id=source_style_id,
                    target_style_id=target_style_id,
                )
                if status == "linked":
                    linked_count += 1
                    resolved_items.append(replace(item, source_id=detail))
                else:
                    failures.append(status)

            if failures:
                citations_unchanged += 1
                if len(cand.cluster.items) > 1 and linked_count > 0:
                    code = "partial-cluster-unresolved"
                    msg = (
                        f"Left entire parenthesis {cand.raw_text} untouched at {loc_label} "
                        "because one or more cited works could not be resolved unambiguously."
                    )
                elif "ambiguous-et-al" in failures:
                    code = "ambiguous-et-al-expansion"
                    msg = (
                        f"Left {cand.raw_text} untouched at {loc_label}: APA 'et al.' cannot be "
                        f"safely expanded to {target_meta.display_name} without knowing whether "
                        "the source has 3 authors (list all 3) or 4+ authors ('et al.')."
                    )
                elif "ambiguous" in failures:
                    code = "ambiguous-reference-link"
                    msg = (
                        f"Left {cand.raw_text} untouched at {loc_label}: matches multiple "
                        "references with the same author and year without 'a'/'b' disambiguation."
                    )
                else:
                    code = "unresolved-citation"
                    msg = (
                        f"Left {cand.raw_text} untouched at {loc_label}: no matching entry "
                        "was found in the parsed References list."
                    )
                issues.append(
                    CheckIssue(
                        code=code,
                        severity="warning",
                        message=msg,
                        location=loc_label,
                        suggestion=f"Verify and convert {cand.raw_text} manually.",
                    )
                )
                before_you_submit.append(f"{loc_label}: {msg}")
                continue

            new_cluster = CitationCluster(
                occurrence_id=f"conv-{occ_counter}",
                form=cand.cluster.form,
                items=tuple(resolved_items),
                position_index=occ_counter,
                suppress_author=cand.cluster.suppress_author,
            )
            occ_counter += 1
            linked_targets.append((is_table, para.index, cand, new_cluster))

    for para, cands in body_parsed_cits:
        _process_paragraph_cits(para, cands, is_table=False)
    for para, cands in table_parsed_cits:
        _process_paragraph_cits(para, cands, is_table=True)

    # Report any remaining field mismatches not matched to a parsed citation span
    for mm_idx, mm in enumerate(field_mismatches):
        if mm_idx in matched_mismatches:
            continue
        msg = (
            f"Broken or mismatched citation field at {mm.location}: "
            f"visible text '{mm.visible_text or '(empty)'}'."
        )
        issues.append(
            CheckIssue(
                code="citation-field-mismatch",
                severity="error",
                message=msg,
                location=mm.location,
                suggestion="Refresh or re-insert this citation field in Word.",
            )
        )
        before_you_submit.append(f"{mm.location}: {msg}")

    # 8. Two-pass rendering in target_style
    # For APA 21+ elided author lists converting to Harvard (CTR or AU) offline, render lead author + et al.
    # rather than emitting malformed "... & LastAuthor et al.", and flag for manual review below.
    bib_cards = [
        replace(c, authors=c.authors[:1], has_et_al=True)
        if (
            target_style_id in {"harvard_ctr", "harvard_au"}
            and c.source_id in elided_ref_ids
            and c.authors
        )
        else c
        for c in parsed_cards
    ]
    bib_plan: DocumentCitationPlan = target_plugin.plan_document(bib_cards)
    # Build citation render plan keeping all bibliography cards & suffixes + first-mention tracking
    all_clusters = tuple(item[3] for item in linked_targets)
    if all_clusters and target_meta.capabilities.supports_group_abbreviations:
        cite_plan = target_plugin.plan_document(bib_cards, all_clusters)
        render_plan = replace(
            bib_plan,
            group_first_mention=cite_plan.group_first_mention,
        )
    else:
        render_plan = bib_plan

    body_replacements: dict[int, list[DocxSpanReplacement]] = {}
    table_replacements: dict[int, list[DocxSpanReplacement]] = {}
    preview_examples: list[tuple[str, str]] = []
    citations_converted = 0

    for is_table, p_idx, cand, cluster in linked_targets:
        rendered = target_plugin.render_cluster(cluster, render_plan)
        inline_runs = rendered.inline_runs
        poss_suffix = str(cand.extra.get("possessive_suffix", ""))
        if cluster.form == "narrative" and poss_suffix:
            inline_runs = _attach_narrative_possessive(inline_runs, poss_suffix)
        rendered_text = "".join(r.text for r in inline_runs)
        rep = DocxSpanReplacement(
            start=cand.start,
            end=cand.end,
            expected_text=cand.raw_text,
            replacement_runs=inline_runs,
        )
        target_map = table_replacements if is_table else body_replacements
        target_map.setdefault(p_idx, []).append(rep)
        citations_converted += 1
        if len(preview_examples) < 3 and rendered_text != cand.raw_text:
            preview_examples.append((cand.raw_text, rendered_text))

    # Render converted References list (zero [missing ...] brackets!)
    raw_bib_entries = target_plugin.render_bibliography(bib_plan)
    converted_ref_outputs: list[DocxConvertedReference] = []
    references_converted = 0

    # Map parsed_cards by id to original raw text for preview examples
    raw_ref_by_id: dict[str, str] = {}
    for orig_para, cand in ref_candidates:
        if cand.card is not None and cand.confidence != "low":
            raw_ref_by_id[cand.card.source_id] = orig_para.text

    for entry in raw_bib_entries:
        cleaned_entry = _strip_placeholder_entry(entry)
        converted_ref_outputs.append(
            DocxConvertedReference(text=cleaned_entry.text, runs=cleaned_entry.runs)
        )
        references_converted += 1
        orig_raw = raw_ref_by_id.get(cleaned_entry.source_id, "")
        if len(preview_examples) < 3 and orig_raw and orig_raw != cleaned_entry.text:
            preview_examples.append((orig_raw, cleaned_entry.text))

        if cleaned_entry.source_id in elided_ref_ids and target_style_id in {
            "harvard_ctr",
            "harvard_au",
        }:
            elided_msg = (
                f"{cleaned_entry.source_id}: Source APA 7th reference elides middle authors "
                f"('...' / '. . .') which cannot be reconstructed offline for {target_meta.display_name}."
            )
            before_you_submit.append(elided_msg)
            issues.append(
                CheckIssue(
                    code="elided-author-list",
                    severity="warning",
                    message=elided_msg,
                    location=f"Reference {cleaned_entry.source_id}",
                    source_id=cleaned_entry.source_id,
                    suggestion="Verify whether all authors should be restored from the original publication or kept as 'et al.'.",
                )
            )

        card = bib_plan.cards[cleaned_entry.source_id]
        if (
            target_style_id in {"harvard_ctr", "harvard_au"}
            and card.original_date is not None
            and (card.original_date.year is not None or card.original_date.raw.strip())
        ):
            orig = card.original_date
            if orig.year is not None:
                prefix = "ca. " if orig.circa else ""
                orig_label = (
                    f"{prefix}{orig.year}\u2013{orig.end_year}"
                    if orig.end_year is not None and orig.end_year != orig.year
                    else f"{prefix}{orig.year}"
                )
            else:
                orig_label = orig.raw.strip()
            orig_msg = (
                f"{cleaned_entry.source_id}: Original publication date ({orig_label}) is not "
                f"rendered in {target_meta.display_name} — verify whether the original work "
                "date should be noted manually."
            )
            before_you_submit.append(orig_msg)
            issues.append(
                CheckIssue(
                    code="original-date-omitted",
                    severity="warning",
                    message=orig_msg,
                    location=f"Reference {cleaned_entry.source_id}",
                    source_id=cleaned_entry.source_id,
                    suggestion="Note the original publication date manually if required by your brief.",
                )
            )
        missing_fields, missing_notes = _missing_fields_for_style(
            card,
            style_id=target_style_id,
            was_bare_offline=False,
            ignore_explicit_no_date=True,
        )
        if missing_fields:
            for note in missing_notes:
                before_you_submit.append(note)
                issues.append(
                    CheckIssue(
                        code="missing-target-field",
                        severity="warning",
                        message=note,
                        location=f"Reference {cleaned_entry.source_id}",
                        source_id=cleaned_entry.source_id,
                        suggestion=f"Add the missing {', '.join(missing_fields)} detail(s) before submitting.",
                    )
                )

    # Preserve unparsed reference lines verbatim and flag them
    references_unchanged = 0
    for idx, orig_para, _cand in unparsed_refs:
        references_unchanged += 1
        converted_ref_outputs.append(
            DocxConvertedReference(text=orig_para.text, runs=orig_para.runs)
        )
        loc = f"References entry #{idx + 1}"
        msg = (
            f"Preserved {loc} verbatim because it could not be parsed cleanly as "
            f"{source_meta.display_name}."
        )
        issues.append(
            CheckIssue(
                code="unparsed-reference",
                severity="warning",
                message=msg,
                location=loc,
                suggestion=f"Convert {loc} manually to {target_meta.display_name}.",
            )
        )
        before_you_submit.append(f"{loc}: {msg}")

    if snapshot is not None and snapshot.third_party_citation_fields and allow_flatten_fields:
        managers = ", ".join(snapshot.third_party_citation_fields)
        before_you_submit.append(
            f"Citation fields from {managers} were flattened to plain text on this copy; "
            "your original file remains untouched."
        )

    # 9. Build converted_text (for inline text) OR write surgical copy (for .docx)
    prose_words_changed = 0
    converted_text = ""
    written_docx = ""

    if isinstance(target, Path):
        # Verify prose safety across every body/table paragraph with replacements
        for p in body_paras:
            reps = body_replacements.get(p.index)
            if reps:
                _new_txt, diff = _apply_text_replacements(p.text, reps)
                prose_words_changed += diff
        for p in table_paras:
            reps = table_replacements.get(p.index)
            if reps:
                _new_txt, diff = _apply_text_replacements(p.text, reps)
                prose_words_changed += diff

        if out_path is not None:
            docx_skipped_spans: list[tuple[str, DocxSpanReplacement]] = []
            try:
                saved = convert_docx_copy(
                    target,
                    out_path,
                    body_replacements=body_replacements,
                    table_replacements=table_replacements,
                    converted_references=converted_ref_outputs,
                    target_layout=target_meta.bibliography_layout,
                    target_heading=ref_heading or target_meta.default_heading,
                    flatten_fields=allow_flatten_fields,
                    overwrite=overwrite,
                    skipped_out=docx_skipped_spans,
                )
                written_docx = str(saved)
            except DocxRefusalError as exc:
                return _refuse_convert(
                    source_style_id=source_style_id,
                    target_style_id=target_style_id,
                    code=exc.code,
                    reason=exc.reason,
                    next_step=exc.next_step,
                    coverage=snapshot.coverage if snapshot is not None else None,
                )
            for loc_label, skipped_rep in docx_skipped_spans:
                citations_converted = max(0, citations_converted - 1)
                citations_unchanged += 1
                skip_msg = (
                    f"Left citation {skipped_rep.expected_text} untouched at {loc_label} "
                    "because its Word run contains complex formatting or unsupported XML elements."
                )
                issues.append(
                    CheckIssue(
                        code="docx-span-skipped",
                        severity="warning",
                        message=skip_msg,
                        location=loc_label,
                        suggestion=f"Update {skipped_rep.expected_text} manually in Word to {target_meta.display_name}.",
                    )
                )
                before_you_submit.append(f"{loc_label}: {skip_msg}")
    else:
        out_body_lines: list[str] = []
        for p in body_paras:
            reps = body_replacements.get(p.index)
            if reps:
                new_line, diff = _apply_text_replacements(p.text, reps)
                prose_words_changed += diff
                out_body_lines.append(new_line)
            else:
                out_body_lines.append(p.text)

        parts_out: list[str] = []
        if out_body_lines:
            parts_out.append("\n\n".join(out_body_lines))
        if converted_ref_outputs:
            heading_label = ref_heading or target_meta.default_heading
            refs_block = "\n".join(r.text for r in converted_ref_outputs)
            parts_out.append(f"{heading_label}\n{refs_block}")
        if post_ref_lines:
            parts_out.append("\n".join(post_ref_lines))
        converted_text = "\n\n".join(parts_out)

    # 10. Honest 3-tier verdict & summary
    coverage = CheckCoverage(
        body_paragraphs_scanned=len(body_paras),
        tables_scanned=snapshot.coverage.tables_scanned if snapshot is not None else 0,
        references_scanned=len(ref_paras),
        footnotes_scanned=0,
        text_boxes_skipped=snapshot.text_box_count if snapshot is not None else 0,
        citation_manager_fields_detected=(
            snapshot.coverage.citation_manager_fields_detected if snapshot is not None else 0
        ),
        pdf_page_checks_run=False,
        notes=tuple(coverage_notes),
    )

    items_left_unchanged = citations_unchanged + references_unchanged
    actionable = [i for i in issues if i.severity in {"error", "warning"}]
    needs_review_count = max(len(before_you_submit), len(actionable), items_left_unchanged)

    verdict: Verdict
    if needs_review_count == 0:
        verdict = "ready"
        summary = (
            f"Ready to submit: converted {citations_converted} citation(s) and "
            f"{references_converted} reference(s) from {source_meta.display_name} to "
            f"{target_meta.display_name} ({prose_words_changed} prose words changed)."
        )
    else:
        verdict = "needs_input"
        summary = (
            f"Needs your input on {needs_review_count} item(s): converted {citations_converted} "
            f"citation(s) and {references_converted} reference(s) from {source_meta.display_name} "
            f"to {target_meta.display_name} ({items_left_unchanged} left unchanged for review; "
            f"{prose_words_changed} prose words changed)."
        )

    return ConvertReport(
        source_style_id=source_style_id,
        target_style_id=target_style_id,
        verdict=verdict,
        prose_words_changed=prose_words_changed,
        citations_converted=citations_converted,
        citations_unchanged_for_review=citations_unchanged,
        references_converted=references_converted,
        references_unchanged_for_review=references_unchanged,
        fields_enriched_online=fields_enriched_online,
        citations_updated=citations_converted,
        items_left_unchanged=items_left_unchanged,
        issues=tuple(issues),
        coverage=coverage,
        before_you_submit=tuple(before_you_submit),
        checklist=tuple(before_you_submit),
        preview_examples=tuple(preview_examples),
        converted_text=converted_text,
        output_docx=written_docx,
        output_path=written_docx,
        used_online_lookup=used_online_lookup,
        summary=summary,
    )
