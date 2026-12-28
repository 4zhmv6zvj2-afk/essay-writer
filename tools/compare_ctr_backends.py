"""Side-by-side comparison harness for legacy Python vs. Lean ``harvard_ctr`` backends.

Compares Core's curated synthetic ``harvard_ctr`` cases and the synthetic messy
student-essay bibliography fixture across both backends, classifies every
difference into explicit buckets (defaulting unclassified diffs to
``adapter_gap``), emits JSON and plain-English Markdown reports, and optionally
compiles and audits a sample UK Cite Them Right ``.docx`` essay.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import sys
import zipfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from lxml import etree  # noqa: E402

import camp_cite.styles.harvard_ctr as _harvard_ctr_mod  # noqa: E402
from camp_cite import (  # noqa: E402
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    TextRun,
    check,
    mapping_to_source_card,
    source_card_to_mapping,
)
from camp_cite.casing import (  # noqa: E402
    _HYPHEN_SPLIT,
    _KNOWN_ACRONYMS,
    _WORD_CHUNK,
    _is_protected_segment,
    _split_affixes,
)
from camp_cite.names import fold_sort_text  # noqa: E402
from camp_cite.proper_nouns import (  # noqa: E402
    geographic_phrase_word_indices,
    is_geographic_proper_noun,
)
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin  # noqa: E402
from camp_cite.styles.harvard_ctr._lean_locator import (  # noqa: E402
    ENV_ALLOW_UNPINNED,
    ENV_CLI_PATH,
    LeanKernelUnavailableError,
)
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive  # noqa: E402
from essay_writer.word.render import render_word  # noqa: E402

ENV_CTR_BACKEND = "CAMP_CITE_CTR_BACKEND"
DEFAULT_FIXTURE_PATH = _ROOT / "tests" / "fixtures" / "camp_cite" / "messy_essay_bibliography.json"

DiffBucket = Literal[
    "match",
    "old_python_bug",
    "intentional_ctr13_rule",
    "expected_refusal_or_needs_input",
    "adapter_gap",
]

BUCKETS: tuple[DiffBucket, ...] = (
    "match",
    "old_python_bug",
    "intentional_ctr13_rule",
    "expected_refusal_or_needs_input",
    "adapter_gap",
)

_ET_AL_RE = re.compile(r"\bet al\.")
_YEAR_SUFFIX_RE = re.compile(r"\b(\d{4}|no date )[a-z]\b")
_LEGACY_CITY_COLON_RE = re.compile(
    r"(\.\s+)(?!Available at:|Accessed:|https?://)([A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.\- ]{1,40}):\s+"
)
_LEGACY_DOI_TRAILING_DOT_RE = re.compile(r"(https://doi\.org/\S+?)\.(?=\s|$)")
_LEGACY_BARE_DOI_RE = re.compile(r"\bdoi:\s*(10\.\d{4,9}/\S+?)\.?(?=\s|$)", re.IGNORECASE)
_LEGACY_DOI_ACCESSED_RE = re.compile(
    r"(Available at:\s+https://doi\.org/\S+?)\s+\(Accessed:[^)]+\)\.?"
)
_LEGACY_URL_TRAILING_DOT_RE = re.compile(r"(https?://\S+?)\.(?=\s+\(Accessed:|\s*$)")
_LEGACY_SOCIAL_HANDLE_RE = re.compile(r"\s+\[@[^\s\]]{1,60}\](?=\s+\(\d{4})")
_LEGACY_ARTICLE_NUM_RE = re.compile(r",\s+article number\s+([A-Za-z0-9._-]+)")
_LEGACY_HYPHEN_PP_RE = re.compile(
    r"\b(pp\.|paras\.)\s+([0-9ivxlcdm]+)-([0-9ivxlcdm]+)\b", re.IGNORECASE
)
_SECONDARY_BCE_RE = re.compile(r",\s+\d{1,4}\s+(?:BCE|BC)(?=,\s+cited in\s+)", re.IGNORECASE)
_CHAPTER_ED_NO_COMMA_RE = re.compile(r"(\bin\s+[^()]+?\(eds?\.?\))\s+")
_PREPRINT_BRACKET_RE = re.compile(r"\s+\[Preprint\]\.")
_WIKI_YEAR_COMMA_RE = re.compile(r"^('[^'\n]{2,200}'\s+\(\d{4}[a-z]?\)),(\s+)")
_UK_CASE_COURT_BEFORE_NEUTRAL_RE = re.compile(
    r"^('[^'\n]{2,220}')\s+[A-Za-z][A-Za-z ]{2,50},\s+(\[(\d{4})\]\s+[A-Z]{2,10}\s+\d+\.)"
)
_FILM_DIRECTED_TAG_RE = re.compile(r"(\s+Directed by\s+[^\[\n]+?)\s+\[Film\]\.")
_TV_EPISODE_HEAD_RE = re.compile(r"^'([^'\n]{2,200})'(\s+\(\d{4}[a-z]?\)\s+)(.*)$")
_TV_BROADCAST_DAY_MONTH_RE = re.compile(
    r"\s+\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\.$"
)
_CONF_PY_RE = re.compile(
    r"^(?P<head>.+?\(\d{4}[a-z]?\)\s+'[^'\n]+'),\s+in\s+(?P<proc>[^.\n]+)\.\s+"
    r"(?P<venue_date>[^.\n]+)\.\s+[^,\n]+,\s+(?P<pages>pp?\.\s+\S+)\.$"
)
_CONF_LN_RE = re.compile(
    r"^(?P<head>.+?\(\d{4}[a-z]?\)\s+'[^'\n]+')\s+\(from\s+(?P<venue_date>[^\n]+?)\),\s+"
    r"(?P<proc>[^,\n]+),\s+(?P<pages>pp?\.\s+\S+)\.$"
)
_EU_LEG_REF_RE = re.compile(
    r"^(?P<title>(?:Regulation|Directive)\s+\((?:EU|EC|EEC)\)\s+(?P<year>\d{4})/\S+)\.(?P<tail>.*)$"
)
_EU_LEG_INTEXT_RE = re.compile(
    r"(?P<title>(?:Regulation|Directive)\s+\((?:EU|EC|EEC)\)\s+(?P<year>\d{4})/[0-9A-Za-z./-]+)"
)
_LEGAL_TITLE_GUARD_RE = re.compile(r"\b(?:Act\s+\d{4}|v\.?\s+[A-Z]|UKSC|EWCA|EWHC)\b")
_SINGLE_QUOTED_TITLE_INTEXT_RE = re.compile(r"(['])([^'\n;]{3,160})\1(?=,\s+(?:\d{4}|no date))")
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|an|a)\s+", re.IGNORECASE)


@dataclass(frozen=True)
class RenderedOutput:
    """Plain text and styled runs emitted for one citation or reference."""

    text: str
    runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class ComparisonCase:
    """One self-contained set of source cards and citation clusters to compare."""

    case_id: str
    suite: Literal["core", "fixture"]
    description: str
    cards: tuple[SourceCard, ...]
    clusters: tuple[CitationCluster, ...]
    expected_refusal: bool = False


@dataclass(frozen=True)
class BackendRunResult:
    """Output produced by running one backend over a ``ComparisonCase``."""

    backend_name: str
    available: bool = True
    unavailable_reason: str = ""
    bibliography_order: tuple[str, ...] = ()
    year_suffixes: Mapping[str, str] = field(default_factory=dict)
    entries: Mapping[str, RenderedOutput] = field(default_factory=dict)
    citations: Mapping[str, RenderedOutput] = field(default_factory=dict)
    verdict: str = "ready"
    diagnostic_codes: tuple[str, ...] = ()
    error: str | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class DiffClassification:
    """Bucket and plain-English explanation for one item comparison."""

    bucket: DiffBucket
    reason: str


@dataclass(frozen=True)
class ComparedItem:
    """Side-by-side record for one citation, reference, or whole-case error."""

    case_id: str
    suite: str
    item_kind: Literal["citation", "reference", "case", "order"]
    item_id: str
    bucket: DiffBucket
    reason: str
    python_text: str
    lean_text: str
    python_markdown: str
    lean_markdown: str
    python_runs: tuple[dict[str, Any], ...]
    lean_runs: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "suite": self.suite,
            "item_kind": self.item_kind,
            "item_id": self.item_id,
            "bucket": self.bucket,
            "reason": self.reason,
            "python_text": self.python_text,
            "lean_text": self.lean_text,
            "python_markdown": self.python_markdown,
            "lean_markdown": self.lean_markdown,
            "python_runs": list(self.python_runs),
            "lean_runs": list(self.lean_runs),
        }


@dataclass(frozen=True)
class DocxAuditResult:
    """Validation and Camp Cite audit summary for a compiled sample ``.docx``."""

    backend: str
    output_path: str
    archive_valid: bool
    archive_error: str
    ooxml_valid: bool
    ooxml_errors: tuple[str, ...]
    check_verdict: str
    check_issue_codes: tuple[str, ...]
    check_summary: str
    body_paragraphs_scanned: int
    references_scanned: int
    italic_run_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "output_path": self.output_path,
            "archive_valid": self.archive_valid,
            "archive_error": self.archive_error,
            "ooxml_valid": self.ooxml_valid,
            "ooxml_errors": list(self.ooxml_errors),
            "check_verdict": self.check_verdict,
            "check_issue_codes": list(self.check_issue_codes),
            "check_summary": self.check_summary,
            "body_paragraphs_scanned": self.body_paragraphs_scanned,
            "references_scanned": self.references_scanned,
            "italic_run_count": self.italic_run_count,
        }


@dataclass(frozen=True)
class ComparisonReport:
    """Full structured output of comparing legacy Python vs. Lean ``harvard_ctr``."""

    suite: str
    fixture_path: str
    python_available: bool
    lean_available: bool
    lean_unavailable_reason: str
    case_count: int
    summary: dict[str, int]
    items: tuple[ComparedItem, ...]
    docx_audits: tuple[DocxAuditResult, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "suite": self.suite,
            "fixture_path": self.fixture_path,
            "python_available": self.python_available,
            "lean_available": self.lean_available,
            "lean_unavailable_reason": self.lean_unavailable_reason,
            "case_count": self.case_count,
            "summary": dict(self.summary),
            "items": [item.to_dict() for item in self.items],
            "docx_audits": [audit.to_dict() for audit in self.docx_audits],
        }


BackendRunner = Callable[
    [tuple[SourceCard, ...], tuple[CitationCluster, ...]],
    BackendRunResult,
]


def normalize_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Drop empty runs and merge adjacent runs sharing identical formatting."""
    merged: list[TextRun] = []
    for run in runs:
        if not run.text:
            continue
        if merged and (
            merged[-1].italic == run.italic
            and merged[-1].bold == run.bold
            and merged[-1].superscript == run.superscript
            and merged[-1].small_caps == run.small_caps
        ):
            merged[-1] = TextRun(
                merged[-1].text + run.text,
                italic=run.italic,
                bold=run.bold,
                superscript=run.superscript,
                small_caps=run.small_caps,
            )
        else:
            merged.append(run)
    return tuple(merged)


def serialize_runs(runs: Sequence[TextRun]) -> tuple[dict[str, Any], ...]:
    """Serialize normalized runs into compact JSON-safe dictionaries."""
    out: list[dict[str, Any]] = []
    for run in normalize_runs(runs):
        entry: dict[str, Any] = {"text": run.text}
        if run.italic:
            entry["italic"] = True
        if run.bold:
            entry["bold"] = True
        if run.superscript:
            entry["superscript"] = True
        if run.small_caps:
            entry["small_caps"] = True
        out.append(entry)
    return tuple(out)


def render_runs_markdown(runs: Sequence[TextRun]) -> str:
    """Render styled runs as inline Markdown with ``*italic*`` markers."""
    parts: list[str] = []
    for run in normalize_runs(runs):
        piece = run.text
        if run.italic:
            piece = f"*{piece}*"
        if run.bold:
            piece = f"**{piece}**"
        parts.append(piece)
    return "".join(parts)


def _expand_char_styles(
    runs: Sequence[TextRun],
) -> list[tuple[str, bool, bool, bool, bool]]:
    expanded: list[tuple[str, bool, bool, bool, bool]] = []
    for run in normalize_runs(runs):
        for ch in run.text:
            expanded.append((ch, run.italic, run.bold, run.superscript, run.small_caps))
    return expanded


def _only_et_al_italic_differs(
    text: str,
    py_runs: tuple[TextRun, ...],
    ln_runs: tuple[TextRun, ...],
) -> bool:
    py_chars = _expand_char_styles(py_runs)
    ln_chars = _expand_char_styles(ln_runs)
    if len(py_chars) != len(text) or len(ln_chars) != len(text):
        return False
    et_al_positions: set[int] = set()
    for match in _ET_AL_RE.finditer(text):
        et_al_positions.update(range(match.start(), match.end()))
    if not et_al_positions:
        return False
    saw_diff = False
    for idx, (pc, lc) in enumerate(zip(py_chars, ln_chars, strict=True)):
        if pc == lc:
            continue
        saw_diff = True
        if idx not in et_al_positions:
            return False
        if pc[0] != lc[0] or pc[2:] != lc[2:]:
            return False
    return saw_diff


def _strip_year_suffixes_from_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    rewritten: list[TextRun] = []
    for run in normalize_runs(runs):
        rewritten.append(
            TextRun(
                _YEAR_SUFFIX_RE.sub(r"\1", run.text),
                italic=run.italic,
                bold=run.bold,
                superscript=run.superscript,
                small_caps=run.small_caps,
            )
        )
    return normalize_runs(rewritten)


def _is_year_suffix_swap_only(py_out: RenderedOutput, ln_out: RenderedOutput) -> bool:
    py_stripped = _YEAR_SUFFIX_RE.sub(r"\1", py_out.text)
    ln_stripped = _YEAR_SUFFIX_RE.sub(r"\1", ln_out.text)
    if py_stripped == py_out.text and ln_stripped == ln_out.text:
        return False
    if py_stripped != ln_stripped:
        return False
    return _strip_year_suffixes_from_runs(py_out.runs) == _strip_year_suffixes_from_runs(
        ln_out.runs
    )


def _transform_runs(
    runs: Sequence[TextRun],
    transform: Callable[[str], str],
) -> tuple[TextRun, ...]:
    out = [
        TextRun(
            transform(run.text),
            italic=run.italic,
            bold=run.bold,
            superscript=run.superscript,
            small_caps=run.small_caps,
        )
        for run in normalize_runs(runs)
    ]
    return normalize_runs(out)


def _is_protected_title_subpart(core: str) -> bool:
    if not core:
        return False
    if core in _KNOWN_ACRONYMS or is_geographic_proper_noun(core):
        return True
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) >= 2 and all(ch.isupper() for ch in letters):
        return True
    return _is_protected_segment(core, all_caps_input=False)


def _is_safe_sentence_case_lowering(upper_text: str, lower_text: str) -> bool:
    if upper_text == lower_text or upper_text.casefold() != lower_text.casefold():
        return False
    if _LEGAL_TITLE_GUARD_RE.search(upper_text) is not None:
        return False
    saw_lowered = False
    for uc, lc in zip(upper_text, lower_text, strict=True):
        if uc == lc:
            continue
        if uc.isupper() and lc.islower() and uc.lower() == lc:
            saw_lowered = True
            continue
        return False
    if not saw_lowered:
        return False
    up_chunks = _WORD_CHUNK.split(upper_text)
    lo_chunks = _WORD_CHUNK.split(lower_text)
    if len(up_chunks) != len(lo_chunks):
        return False
    geo_phrases = geographic_phrase_word_indices(up_chunks, _split_affixes)
    for idx, (up_chunk, lo_chunk) in enumerate(zip(up_chunks, lo_chunks, strict=True)):
        if up_chunk == lo_chunk:
            continue
        if idx in geo_phrases:
            return False
        up_parts = _HYPHEN_SPLIT.split(up_chunk)
        lo_parts = _HYPHEN_SPLIT.split(lo_chunk)
        if len(up_parts) != len(lo_parts):
            return False
        for up_sub, lo_sub in zip(up_parts, lo_parts, strict=True):
            if up_sub == lo_sub:
                continue
            _sl, up_core, _st = _split_affixes(up_sub)
            if _is_protected_title_subpart(up_core):
                return False
    return True


def _only_anon_book_intext_italic_differs(
    text: str,
    py_runs: tuple[TextRun, ...],
    ln_runs: tuple[TextRun, ...],
    *,
    cards_by_id: Mapping[str, SourceCard] | None = None,
    cluster: CitationCluster | None = None,
) -> bool:
    if not (text.startswith("(") and text.endswith(")") and "," in text):
        return False
    if any(r.italic for r in py_runs):
        return False
    if len(ln_runs) != 3:
        return False
    if ln_runs[0] != TextRun("(") or not ln_runs[1].italic:
        return False
    if not re.fullmatch(r",\s*(?:\d{4}[a-z]?|no date|in press)\)", ln_runs[2].text):
        return False
    if cluster is None or cards_by_id is None or len(cluster.items) != 1:
        return False
    card = cards_by_id.get(cluster.items[0].source_id)
    if card is None or card.authors or card.editors:
        return False
    return ln_runs[1].text.strip().casefold() == card.title.strip().casefold()


def _is_lean_sentence_case_only_diff(py_out: RenderedOutput, ln_out: RenderedOutput) -> bool:
    if not _is_safe_sentence_case_lowering(py_out.text, ln_out.text):
        return False
    py_chars = _expand_char_styles(py_out.runs)
    ln_chars = _expand_char_styles(ln_out.runs)
    if len(py_chars) != len(ln_chars):
        return False
    return all(pc[1:] == lc[1:] for pc, lc in zip(py_chars, ln_chars, strict=True))


def _is_secondary_bce_wire_limitation(py_out: RenderedOutput, ln_out: RenderedOutput) -> bool:
    fixed = _SECONDARY_BCE_RE.sub(", no date", py_out.text)
    if fixed == py_out.text or fixed != ln_out.text:
        return False
    return _transform_runs(
        py_out.runs, lambda s: _SECONDARY_BCE_RE.sub(", no date", s)
    ) == normalize_runs(ln_out.runs)


def _detect_legacy_python_bug(
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
) -> str | None:
    checks: tuple[tuple[str, Callable[[str], str]], ...] = (
        (
            "Legacy Python included publisher place/city omitted by CTR 13th",
            lambda s: _LEGACY_CITY_COLON_RE.sub(r"\1", s),
        ),
        (
            "Legacy Python emitted a trailing period or bare doi: prefix on DOI",
            lambda s: _LEGACY_DOI_TRAILING_DOT_RE.sub(
                r"\1",
                _LEGACY_BARE_DOI_RE.sub(r"https://doi.org/\1", s),
            ),
        ),
        (
            "Legacy Python emitted a stray trailing period on URL",
            lambda s: _LEGACY_URL_TRAILING_DOT_RE.sub(r"\1", s),
        ),
        (
            "Legacy Python emitted redundant Accessed date after DOI",
            lambda s: s if "(in press)" in s.casefold() else _LEGACY_DOI_ACCESSED_RE.sub(r"\1", s),
        ),
        (
            "Legacy Python used 'article number N' instead of CTR 13th 'article N'",
            lambda s: _LEGACY_ARTICLE_NUM_RE.sub(r", article \1", s),
        ),
        (
            "Legacy Python used ASCII hyphen instead of en-dash in page/paragraph range",
            lambda s: _LEGACY_HYPHEN_PP_RE.sub("\\1 \\2\u2013\\3", s),
        ),
        (
            "Legacy Python appended APA-style [@handle] after named social media author (omitted in CTR 13th G26.2)",
            lambda s: _LEGACY_SOCIAL_HANDLE_RE.sub("", s),
        ),
    )
    for reason, fn in checks:
        fixed_text = fn(py_out.text)
        if fixed_text == py_out.text:
            continue
        if fixed_text == ln_out.text and _transform_runs(py_out.runs, fn) == normalize_runs(
            ln_out.runs
        ):
            return reason

    eu_ref = _EU_LEG_REF_RE.fullmatch(py_out.text)
    if eu_ref is not None:
        expected_ln = f"'{eu_ref.group('title')}' ({eu_ref.group('year')}).{eu_ref.group('tail')}"
        if ln_out.text == expected_ln and normalize_runs(ln_out.runs) == (TextRun(expected_ln),):
            return "Legacy Python italicized EU Regulation/Directive without year instead of CTR 13th G11.2 single quotes + (year)"

    eu_in = _EU_LEG_INTEXT_RE.search(py_out.text)
    if eu_in is not None and py_out.text.startswith("(") and py_out.text.endswith(")"):
        rewritten_py = _EU_LEG_INTEXT_RE.sub(r"'\g<title>', \g<year>", py_out.text)
        if rewritten_py == ln_out.text:
            rewritten_runs: list[TextRun] = []
            for run in normalize_runs(py_out.runs):
                if run.italic and _EU_LEG_INTEXT_RE.fullmatch(run.text):
                    rewritten_runs.append(
                        TextRun(
                            _EU_LEG_INTEXT_RE.sub(r"'\g<title>', \g<year>", run.text),
                            italic=False,
                            bold=run.bold,
                            superscript=run.superscript,
                            small_caps=run.small_caps,
                        )
                    )
                else:
                    rewritten_runs.append(run)
            if normalize_runs(rewritten_runs) == normalize_runs(ln_out.runs):
                return "Legacy Python italicized EU Regulation/Directive in-text without year instead of CTR 13th G11.2 single quotes + year"
    return None


def _match_first_mention_org_abbr_intext(
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
    *,
    cards_by_id: Mapping[str, SourceCard] | None,
    cluster: CitationCluster | None,
) -> bool:
    if cluster is None or cards_by_id is None:
        return False
    allowed: list[tuple[str, str]] = []
    for item in cluster.items:
        card = cards_by_id.get(item.source_id)
        if (
            card is not None
            and card.authors
            and card.authors[0].is_organisation
            and (abbr := (card.authors[0].organisation_abbreviation or "").strip())
        ):
            name = (card.authors[0].literal or card.authors[0].family).strip()
            if name and abbr:
                allowed.append((name, abbr))
    if not allowed:
        return False
    ordered_allowed = sorted(set(allowed), key=lambda pair: len(pair[0]), reverse=True)

    def _strip_allowed(text: str) -> str:
        out = text
        for name, abbr in ordered_allowed:
            out = out.replace(f"{name} ({abbr})", name)
        return out

    stripped = _strip_allowed(ln_out.text)
    if stripped == ln_out.text or stripped != py_out.text:
        return False
    return _transform_runs(ln_out.runs, _strip_allowed) == normalize_runs(py_out.runs)


def _match_creatorless_single_quoted_intext(
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
    *,
    cards_by_id: Mapping[str, SourceCard] | None,
    cluster: CitationCluster | None,
) -> bool:
    if (
        cluster is None
        or cards_by_id is None
        or not (py_out.text.startswith("(") and py_out.text.endswith(")"))
    ):
        return False
    creatorless_titles = {
        card.title.strip().casefold()
        for item in cluster.items
        if (card := cards_by_id.get(item.source_id)) is not None
        and not card.authors
        and not card.editors
        and card.title.strip()
    }
    if not creatorless_titles:
        return False

    def _unquote_creatorless(text: str) -> str:
        def _repl(match: re.Match[str]) -> str:
            inner = match.group(2)
            if inner.strip().casefold() in creatorless_titles:
                return inner
            return match.group(0)

        return _SINGLE_QUOTED_TITLE_INTEXT_RE.sub(_repl, text)

    unquoted = _unquote_creatorless(ln_out.text)
    if unquoted == ln_out.text or unquoted != py_out.text:
        return False
    return _transform_runs(ln_out.runs, _unquote_creatorless) == normalize_runs(py_out.runs)


def _match_chapter_ctr13_diff(
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
    *,
    card: SourceCard | None,
) -> bool:
    py_comma_runs = _transform_runs(py_out.runs, lambda s: _CHAPTER_ED_NO_COMMA_RE.sub(r"\1, ", s))
    ln_runs = normalize_runs(ln_out.runs)
    if len(py_comma_runs) != len(ln_runs):
        return False
    saw_ed_comma = _CHAPTER_ED_NO_COMMA_RE.search(py_out.text) is not None
    if not saw_ed_comma:
        return False
    saw_italic = False
    for pr, lr in zip(py_comma_runs, ln_runs, strict=True):
        if (pr.italic, pr.bold, pr.superscript, pr.small_caps) != (
            lr.italic,
            lr.bold,
            lr.superscript,
            lr.small_caps,
        ):
            return False
        if pr.text == lr.text:
            continue
        if not pr.italic:
            return False
        saw_italic = True
        if card is not None and card.container_title.strip():
            if lr.text != card.container_title.strip():
                return False
        if not _is_safe_sentence_case_lowering(lr.text, pr.text):
            return False
    return saw_italic or any(r.italic for r in ln_runs)


def _match_film_ctr13_diff(py_out: RenderedOutput, ln_out: RenderedOutput) -> bool:
    if _FILM_DIRECTED_TAG_RE.search(py_out.text) is None:
        return False
    py_rewritten = _transform_runs(
        py_out.runs, lambda s: _FILM_DIRECTED_TAG_RE.sub(r"\1. [Feature film].", s)
    )
    ln_runs = normalize_runs(ln_out.runs)
    if len(py_rewritten) != len(ln_runs):
        return False
    saw_title_italic = False
    for idx, (pr, lr) in enumerate(zip(py_rewritten, ln_runs, strict=True)):
        if (pr.italic, pr.bold, pr.superscript, pr.small_caps) != (
            lr.italic,
            lr.bold,
            lr.superscript,
            lr.small_caps,
        ):
            return False
        if pr.text == lr.text:
            if pr.italic:
                saw_title_italic = True
            continue
        if idx == 0 and pr.italic and _is_safe_sentence_case_lowering(pr.text, lr.text):
            saw_title_italic = True
            continue
        return False
    return saw_title_italic


def _match_tv_ctr13_diff(py_out: RenderedOutput, ln_out: RenderedOutput) -> bool:
    if _TV_BROADCAST_DAY_MONTH_RE.search(ln_out.text) is None:
        return False
    ln_stripped_runs = _transform_runs(ln_out.runs, lambda s: _TV_BROADCAST_DAY_MONTH_RE.sub("", s))
    py_runs = normalize_runs(py_out.runs)
    if len(py_runs) != len(ln_stripped_runs):
        return False
    for idx, (pr, lr) in enumerate(zip(py_runs, ln_stripped_runs, strict=True)):
        if (pr.italic, pr.bold, pr.superscript, pr.small_caps) != (
            lr.italic,
            lr.bold,
            lr.superscript,
            lr.small_caps,
        ):
            return False
        if pr.text == lr.text:
            continue
        if idx == 0 and not pr.italic:
            pm = _TV_EPISODE_HEAD_RE.fullmatch(pr.text)
            lm = _TV_EPISODE_HEAD_RE.fullmatch(lr.text)
            if (
                pm is not None
                and lm is not None
                and pm.group(2) == lm.group(2)
                and pm.group(3) == lm.group(3)
                and _is_safe_sentence_case_lowering(pm.group(1), lm.group(1))
            ):
                continue
        return False
    return True


def _match_conference_ctr13_diff(
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
    *,
    card: SourceCard | None,
) -> bool:
    conf_py = _CONF_PY_RE.fullmatch(py_out.text)
    conf_ln = _CONF_LN_RE.fullmatch(ln_out.text)
    if (
        conf_py is None
        or conf_ln is None
        or conf_py.group("head") != conf_ln.group("head")
        or conf_py.group("venue_date") != conf_ln.group("venue_date")
        or conf_py.group("pages") != conf_ln.group("pages")
    ):
        return False
    py_proc = conf_py.group("proc")
    ln_proc = conf_ln.group("proc")
    if card is not None and card.container_title.strip():
        if ln_proc != card.container_title.strip():
            return False
    if py_proc != ln_proc and not _is_safe_sentence_case_lowering(ln_proc, py_proc):
        return False
    py_it = [r.text for r in normalize_runs(py_out.runs) if r.italic]
    ln_it = [r.text for r in normalize_runs(ln_out.runs) if r.italic]
    return py_it == [py_proc] and ln_it == [ln_proc]


def _detect_intentional_ctr13_rule(
    item_id: str,
    py_out: RenderedOutput,
    ln_out: RenderedOutput,
    *,
    cards_by_id: Mapping[str, SourceCard] | None = None,
    cluster: CitationCluster | None = None,
) -> str | None:
    card = (
        cards_by_id.get(item_id.removeprefix("ref:"))
        if (cards_by_id is not None and item_id.startswith("ref:"))
        else None
    )
    if _is_lean_sentence_case_only_diff(py_out, ln_out):
        return (
            "CTR 13th sentence-case title casing for non-legal work (legacy Python kept Title Case)"
        )

    if _match_first_mention_org_abbr_intext(
        py_out, ln_out, cards_by_id=cards_by_id, cluster=cluster
    ):
        return "CTR 13th Section E first-mention organisation abbreviation in-text"

    preprint_fixed = _PREPRINT_BRACKET_RE.sub(" (preprint).", py_out.text)
    if preprint_fixed != py_out.text and preprint_fixed == ln_out.text:
        if _transform_runs(
            py_out.runs, lambda s: _PREPRINT_BRACKET_RE.sub(" (preprint).", s)
        ) == normalize_runs(ln_out.runs):
            return "CTR 13th G2.2 uses '(preprint).' instead of '[Preprint].'"

    wiki_fixed = _WIKI_YEAR_COMMA_RE.sub(r"\1\2", py_out.text)
    if wiki_fixed != py_out.text and wiki_fixed == ln_out.text:
        if _transform_runs(
            py_out.runs, lambda s: _WIKI_YEAR_COMMA_RE.sub(r"\1\2", s)
        ) == normalize_runs(ln_out.runs):
            return "CTR 13th G24.7 omits comma after '(year)' before italic wiki title"

    if _match_creatorless_single_quoted_intext(
        py_out, ln_out, cards_by_id=cards_by_id, cluster=cluster
    ):
        return "CTR 13th G24.7 single-quotes creatorless wiki article title in-text"

    if _match_chapter_ctr13_diff(py_out, ln_out, card=card):
        return "CTR 13th G1.6 chapter '(ed.)/(eds),' comma and verbatim host book title casing"

    case_fixed = _UK_CASE_COURT_BEFORE_NEUTRAL_RE.sub(r"\1 (\3) \2", py_out.text)
    if case_fixed != py_out.text and case_fixed == ln_out.text:
        if _transform_runs(
            py_out.runs, lambda s: _UK_CASE_COURT_BEFORE_NEUTRAL_RE.sub(r"\1 (\3) \2", s)
        ) == normalize_runs(ln_out.runs):
            return "CTR 13th G10.13b places '(year)' before UK neutral citation"

    if _match_film_ctr13_diff(py_out, ln_out):
        return (
            "CTR 13th G22.3a film sentence-case title, period after director, and '[Feature film].'"
        )

    if _match_tv_ctr13_diff(py_out, ln_out):
        return "CTR 13th G22.1b TV episode sentence-case title and broadcast day/month"

    if _match_conference_ctr13_diff(py_out, ln_out, card=card):
        return (
            "CTR 13th G3.4 conference proceedings template '(from Venue, Date), *Proceedings*, pp.'"
        )

    return None


def classify_diff(
    item_id: str,
    python_out: RenderedOutput | None,
    lean_out: RenderedOutput | None,
    *,
    expected_refusal: bool = False,
    python_error: str | None = None,
    lean_error: str | None = None,
    cards_by_id: Mapping[str, SourceCard] | None = None,
    cluster: CitationCluster | None = None,
) -> DiffClassification:
    """Classify one Python vs. Lean comparison into an explicit report bucket."""
    if expected_refusal:
        if lean_error:
            return DiffClassification(
                bucket="expected_refusal_or_needs_input",
                reason=f"Lean refused/flagged expected edge case: {lean_error}",
            )
        if python_out is None and lean_out is None and python_error:
            return DiffClassification(
                bucket="expected_refusal_or_needs_input",
                reason=f"Expected edge case refused: {python_error}",
            )
        return DiffClassification(
            bucket="adapter_gap",
            reason="Expected refusal/needs_input edge case rendered without refusal on Lean",
        )

    if python_error or lean_error:
        if python_error and lean_error and python_error == lean_error:
            return DiffClassification(
                bucket="match",
                reason="Both backends raised identical errors",
            )
        return DiffClassification(
            bucket="adapter_gap",
            reason=(
                f"Unexpected backend error (python={python_error or 'none'}, "
                f"lean={lean_error or 'none'})"
            ),
        )

    if python_out is None or lean_out is None:
        return DiffClassification(
            bucket="adapter_gap",
            reason="Item missing from one backend output",
        )

    py_runs = normalize_runs(python_out.runs)
    ln_runs = normalize_runs(lean_out.runs)
    if python_out.text == lean_out.text and py_runs == ln_runs:
        return DiffClassification(
            bucket="match",
            reason="Identical plain text and formatting runs",
        )

    if python_out.text == lean_out.text:
        if _only_et_al_italic_differs(python_out.text, py_runs, ln_runs):
            return DiffClassification(
                bucket="intentional_ctr13_rule",
                reason="CTR 13th et al. italicization rule difference",
            )
        if _only_anon_book_intext_italic_differs(
            python_out.text,
            py_runs,
            ln_runs,
            cards_by_id=cards_by_id,
            cluster=cluster,
        ):
            return DiffClassification(
                bucket="old_python_bug",
                reason="Legacy Python failed to italicize anonymous standalone book title in-text",
            )
        return DiffClassification(
            bucket="adapter_gap",
            reason="Italic or formatting run mismatch despite identical plain text",
        )

    if _is_year_suffix_swap_only(python_out, lean_out):
        return DiffClassification(
            bucket="intentional_ctr13_rule",
            reason="CTR 13th year-suffix ordering difference (alphabetical vs first-cited)",
        )

    if _is_secondary_bce_wire_limitation(python_out, lean_out):
        return DiffClassification(
            bucket="expected_refusal_or_needs_input",
            reason="Known camp-cite-lean v0.1.x Nat-year wire limitation: BCE/BC secondary date falls back to 'no date'",
        )

    legacy_reason = _detect_legacy_python_bug(python_out, lean_out)
    if legacy_reason is not None:
        return DiffClassification(bucket="old_python_bug", reason=legacy_reason)

    ctr13_reason = _detect_intentional_ctr13_rule(
        item_id,
        python_out,
        lean_out,
        cards_by_id=cards_by_id,
        cluster=cluster,
    )
    if ctr13_reason is not None:
        return DiffClassification(bucket="intentional_ctr13_rule", reason=ctr13_reason)

    return DiffClassification(
        bucket="adapter_gap",
        reason="Unclassified difference between Python and Lean outputs",
    )


@contextmanager
def _temp_env(overrides: Mapping[str, str | None]) -> Iterator[None]:
    saved: dict[str, str | None] = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, old_value in saved.items():
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value


def _plugin_accepts_backend_kwarg() -> bool:
    return "backend" in inspect.signature(HarvardCtrPlugin.__init__).parameters


def is_lean_backend_wired() -> bool:
    """Return True when ``HarvardCtrPlugin`` exposes Lean backend dispatch."""
    return (
        _plugin_accepts_backend_kwarg()
        or hasattr(_harvard_ctr_mod, "ENV_CTR_BACKEND")
        or hasattr(_harvard_ctr_mod, "_lean_backend")
    )


def _instantiate_plugin(backend: Literal["python", "lean"]) -> HarvardCtrPlugin:
    if _plugin_accepts_backend_kwarg():
        return HarvardCtrPlugin(backend=backend)  # type: ignore[call-arg]
    return HarvardCtrPlugin()


def _execute_plugin(
    backend_name: Literal["python", "lean"],
    cards: tuple[SourceCard, ...],
    clusters: tuple[CitationCluster, ...],
) -> BackendRunResult:
    try:
        plugin = _instantiate_plugin(backend_name)
        plan = plugin.plan_document(cards, clusters)
        lean_verdict = str(plan.extra.get("lean_verdict", "ready"))
        raw_diags = plan.extra.get("lean_diagnostics", ())
        diag_codes = tuple(str(d.code) for d in raw_diags if hasattr(d, "code") and str(d.code))
        bib_entries = plugin.render_bibliography(plan)
        entries = {
            entry.source_id: RenderedOutput(
                text=entry.text,
                runs=normalize_runs(entry.runs),
            )
            for entry in bib_entries
        }
        if backend_name == "lean" and lean_verdict == "refused":
            detail = ", ".join(diag_codes) if diag_codes else "refused"
            return BackendRunResult(
                backend_name=backend_name,
                available=True,
                bibliography_order=tuple(plan.bibliography_order),
                year_suffixes=dict(plan.year_suffixes),
                entries=entries,
                citations={},
                verdict="refused",
                diagnostic_codes=diag_codes,
                error=f"Lean refused ({detail})",
                error_code=diag_codes[0] if diag_codes else "refused",
            )
        citations: dict[str, RenderedOutput] = {}
        for cluster in clusters:
            rendered = plugin.render_cluster(cluster, plan)
            citations[cluster.occurrence_id] = RenderedOutput(
                text=rendered.inline_text,
                runs=normalize_runs(rendered.inline_runs),
            )
        if backend_name == "lean" and lean_verdict == "needs_input":
            detail = ", ".join(diag_codes) if diag_codes else "needs_input"
            return BackendRunResult(
                backend_name=backend_name,
                available=True,
                bibliography_order=tuple(plan.bibliography_order),
                year_suffixes=dict(plan.year_suffixes),
                entries=entries,
                citations=citations,
                verdict="needs_input",
                diagnostic_codes=diag_codes,
                error=f"Lean flagged needs_input ({detail})",
                error_code=diag_codes[0] if diag_codes else "needs_input",
            )
        return BackendRunResult(
            backend_name=backend_name,
            available=True,
            bibliography_order=tuple(plan.bibliography_order),
            year_suffixes=dict(plan.year_suffixes),
            entries=entries,
            citations=citations,
            verdict=lean_verdict,
            diagnostic_codes=diag_codes,
        )
    except LeanKernelUnavailableError as exc:
        return BackendRunResult(
            backend_name=backend_name,
            available=False,
            unavailable_reason=str(exc),
            error_code=exc.code,
        )
    except Exception as exc:
        return BackendRunResult(
            backend_name=backend_name,
            available=True,
            error=str(exc),
            error_code=str(getattr(exc, "code", type(exc).__name__)),
        )


def build_python_runner() -> BackendRunner:
    """Create a runner that invokes legacy Python ``HarvardCtrPlugin``."""

    def _run(
        cards: tuple[SourceCard, ...],
        clusters: tuple[CitationCluster, ...],
    ) -> BackendRunResult:
        with _temp_env({ENV_CTR_BACKEND: "python"}):
            return _execute_plugin("python", cards, clusters)

    return _run


def build_lean_runner(
    *,
    cli_path: str | None = None,
    allow_unpinned: bool = False,
) -> BackendRunner:
    """Create a runner that invokes Lean-backed ``HarvardCtrPlugin`` when wired."""

    def _run(
        cards: tuple[SourceCard, ...],
        clusters: tuple[CitationCluster, ...],
    ) -> BackendRunResult:
        env_overrides: dict[str, str | None] = {ENV_CTR_BACKEND: "lean"}
        if cli_path is not None:
            env_overrides[ENV_CLI_PATH] = cli_path
        if allow_unpinned:
            env_overrides[ENV_ALLOW_UNPINNED] = "1"
        with _temp_env(env_overrides):
            if not is_lean_backend_wired():
                return BackendRunResult(
                    backend_name="lean",
                    available=False,
                    unavailable_reason=(
                        "Lean backend is not wired into HarvardCtrPlugin yet; "
                        "run again after PR 2A merges or inject a custom runner."
                    ),
                )
            return _execute_plugin("lean", cards, clusters)

    return _run


def _parse_locator_dict(raw: Mapping[str, Any] | None) -> Locator | None:
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("kind") or "other")
    value = str(raw.get("value") or "")
    end_raw = raw.get("end_value")
    end_value = str(end_raw) if end_raw is not None else None
    raw_str = str(raw.get("raw") or "")
    return Locator(kind=kind, value=value, end_value=end_value, raw=raw_str)  # type: ignore[arg-type]


def _parse_cluster_dict(raw: Mapping[str, Any]) -> CitationCluster:
    items: list[CitationItem] = []
    for raw_item in raw.get("items") or ():
        sec_raw = raw_item.get("secondary_of")
        secondary = (
            SecondaryRef(
                author=str(sec_raw.get("author") or ""),
                year=str(sec_raw.get("year") or ""),
                locator=_parse_locator_dict(sec_raw.get("locator")),
                title=str(sec_raw.get("title") or ""),
            )
            if isinstance(sec_raw, Mapping)
            else None
        )
        items.append(
            CitationItem(
                source_id=str(raw_item["source_id"]),
                locator=_parse_locator_dict(raw_item.get("locator")),
                prefix=str(raw_item.get("prefix") or ""),
                suffix=str(raw_item.get("suffix") or ""),
                secondary_of=secondary,
            )
        )
    return CitationCluster(
        occurrence_id=str(raw["occurrence_id"]),
        form=str(raw.get("form") or "parenthetical"),  # type: ignore[arg-type]
        items=tuple(items),
        position_index=int(raw.get("position_index") or 0),
        suppress_author=bool(raw.get("suppress_author") is True),
    )


def _card_from_fixture_mapping(raw: Mapping[str, Any]) -> SourceCard:
    card = mapping_to_source_card(raw)
    if raw.get("has_et_al") is True and not card.has_et_al:
        card = replace(card, has_et_al=True)
    return card


def load_fixture_cases(fixture_path: Path = DEFAULT_FIXTURE_PATH) -> tuple[ComparisonCase, ...]:
    """Load the synthetic messy student-essay bibliography fixture into cases."""
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    main_cards = tuple(_card_from_fixture_mapping(src) for src in data["sources"])
    main_clusters = tuple(_parse_cluster_dict(cl) for cl in data["clusters"])
    cases: list[ComparisonCase] = [
        ComparisonCase(
            case_id="messy_essay_main",
            suite="fixture",
            description=str(data.get("description") or "Messy student essay bibliography"),
            cards=main_cards,
            clusters=main_clusters,
            expected_refusal=False,
        )
    ]
    for edge in data.get("edge_cases") or ():
        edge_cards = tuple(_card_from_fixture_mapping(src) for src in edge["sources"])
        edge_clusters = tuple(_parse_cluster_dict(cl) for cl in edge["clusters"])
        cases.append(
            ComparisonCase(
                case_id=str(edge["case_id"]),
                suite="fixture",
                description=str(edge.get("description") or ""),
                cards=edge_cards,
                clusters=edge_clusters,
                expected_refusal=bool(edge.get("expected_refusal") is True),
            )
        )
    return tuple(cases)


def build_core_cases() -> tuple[ComparisonCase, ...]:
    """Curated synthetic cases mirroring Core's ``harvard_ctr`` regression suites."""
    books_cards = (
        SourceCard(
            source_id="core_b1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="McAllister", given="John Michael"),),
            published_date=PartialDate(year=2024),
            title="Applied Environmental Policy: Governance in Practice",
            edition="7th",
            publisher_place="London",
            publisher="Northgate Academic",
        ),
        SourceCard(
            source_id="core_b2",
            source_type=SourceType.BOOK,
            authors=(
                Contributor(family="Adams", given="Ada"),
                Contributor(family="Baker", given="Ben"),
                Contributor(family="Clark", given="Claire"),
            ),
            published_date=PartialDate(year=2023),
            title="Drivers of Sustainable Supply Chains",
            publisher="Oxford Civic Press",
        ),
        SourceCard(
            source_id="core_b3",
            source_type=SourceType.BOOK,
            authors=(
                Contributor(family="Alpha", given="Alice"),
                Contributor(family="Beta", given="Bob"),
                Contributor(family="Gamma", given="Carol"),
                Contributor(family="Delta", given="Dan"),
            ),
            published_date=PartialDate(year=2022),
            title="Collaborative Urban Design",
            publisher="Meridian Press",
        ),
        SourceCard(
            source_id="core_b4",
            source_type=SourceType.BOOK,
            editors=(
                Contributor(family="King", given="Laura"),
                Contributor(family="Scott", given="Mark"),
            ),
            published_date=PartialDate(year=2020),
            title="Climate Governance",
            publisher="Caledonia University Press",
        ),
        SourceCard(
            source_id="core_b5",
            source_type=SourceType.BOOK,
            published_date=PartialDate(year=1998),
            title="Atlas of coastal estuaries",
            publisher="Maritime Archive Ltd",
        ),
    )
    books_clusters = (
        CitationCluster("cb1", "parenthetical", (CitationItem("core_b1"),), 0),
        CitationCluster("cb2", "parenthetical", (CitationItem("core_b2"),), 1),
        CitationCluster("cb3", "parenthetical", (CitationItem("core_b3"),), 2),
        CitationCluster("cb4", "narrative", (CitationItem("core_b4"),), 3),
        CitationCluster("cb5", "parenthetical", (CitationItem("core_b5"),), 4),
    )

    journals_cards = (
        SourceCard(
            source_id="core_ch1",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Black", given="Julia"),),
            editors=(
                Contributor(family="Baldwin", given="Robert"),
                Contributor(family="Cave", given="Martin"),
            ),
            published_date=PartialDate(year=2023),
            title="The Role of Risk in Regulation",
            container_title="Handbook of Regulatory Practice",
            publisher_place="Oxford",
            publisher="Civic Press",
            pages="29-42",
        ),
        SourceCard(
            source_id="core_j1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Lee", given="Min"),),
            published_date=PartialDate(year=2024),
            title="Grid Decarbonisation Pathways",
            container_title="Energy Policy",
            volume="180",
            issue="4",
            pages="565-578",
            doi="https://doi.org/10.5555/example.ep.565",
            accessed_date=PartialDate(year=2025, month=2, day=1),
        ),
        SourceCard(
            source_id="core_j2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Patel", given="Rohan"),),
            published_date=PartialDate(year=2024),
            title="Urban Heat Resilience",
            container_title="Environmental Research Letters",
            volume="19",
            issue="2",
            article_number="1157",
            doi="10.5555/example.erl.1157",
        ),
        SourceCard(
            source_id="core_j3",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Khan", given="Ayesha"),),
            published_date=PartialDate(year=2023),
            title="Transit Equity in Practice",
            container_title="Urban Studies",
            volume="60",
            issue="3",
            pages="400-418",
            url="https://example.org/urban-studies/60-3",
            accessed_date=PartialDate(year=2024, month=5, day=12),
        ),
        SourceCard(
            source_id="core_j4",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Chen", given="Mei"),),
            published_date=PartialDate(status="in_press"),
            title="Forthcoming Clinical Outcomes",
            container_title="Clinical Review",
            doi="10.5555/example.clinical.inpress",
            accessed_date=PartialDate(year=2024, month=5, day=6),
        ),
    )
    journals_clusters = (
        CitationCluster(
            "cj1",
            "parenthetical",
            (CitationItem("core_ch1", Locator("page_range", "30", "35")),),
            0,
        ),
        CitationCluster(
            "cj2",
            "parenthetical",
            (CitationItem("core_j1", Locator("paragraph", "5")),),
            1,
        ),
        CitationCluster("cj3", "parenthetical", (CitationItem("core_j2"),), 2),
        CitationCluster("cj4", "parenthetical", (CitationItem("core_j3"),), 3),
        CitationCluster("cj5", "parenthetical", (CitationItem("core_j4"),), 4),
    )

    disamb_cards = (
        SourceCard(
            source_id="core_d1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Zalewski", given="Tomasz"),),
            published_date=PartialDate(year=2024),
            title="Estuary dynamics",
            container_title="Coastal Science",
        ),
        SourceCard(
            source_id="core_d2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Zalewski", given="Ursula"),),
            published_date=PartialDate(year=2024),
            title="Marine policy",
            container_title="Coastal Science",
        ),
        SourceCard(
            source_id="core_d3",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Plato", is_mononym=True),),
            published_date=PartialDate(status="no_date"),
            title="The Republic",
            publisher="Classic Press",
        ),
        SourceCard(
            source_id="core_d4",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Zhang Wei", literal="Zhang Wei", static_ordering=True),),
            published_date=PartialDate(status="in_press"),
            title="Urban logistics",
            publisher="Academic Press",
        ),
    )
    disamb_clusters = (
        CitationCluster("cd1", "parenthetical", (CitationItem("core_d1"),), 0),
        CitationCluster("cd2", "narrative", (CitationItem("core_d2"),), 1),
        CitationCluster(
            "cd3",
            "parenthetical",
            (
                CitationItem(
                    "core_d3",
                    locator=Locator("page", "42"),
                    secondary_of=SecondaryRef(author="Socrates", year="380 BCE"),
                ),
            ),
            2,
        ),
        CitationCluster(
            "cd4",
            "parenthetical",
            (CitationItem("core_d4"),),
            3,
            suppress_author=True,
        ),
    )

    extended_cards = (
        SourceCard(
            source_id="core_ext_conf",
            source_type=SourceType.CONFERENCE_PAPER,
            authors=(Contributor(family="Garcia", given="Elena"),),
            published_date=PartialDate(year=2024),
            title="Adaptive Smart Grids",
            container_title="Proceedings of the European Energy Conference",
            conference_location="Valencia (Spain)",
            conference_date=PartialDate(year=2024, month=6, day=19, end_day=22),
            publisher="Example IEEE",
            pages="683-690",
        ),
        SourceCard(
            source_id="core_ext_ds",
            source_type=SourceType.DATASET,
            authors=(Contributor(literal="National Health Archive", is_organisation=True),),
            published_date=PartialDate(year=2021),
            title="Regional Epidemiology Data 1990-2021",
            archive="National Health Archive",
            url="https://example.org/epi-data",
            accessed_date=PartialDate(year=2024, month=5, day=14),
        ),
        SourceCard(
            source_id="core_ext_sw",
            source_type=SourceType.SOFTWARE,
            raw_source_type="mobile_app",
            authors=(Contributor(literal="TransitLab", is_organisation=True),),
            published_date=PartialDate(year=2024),
            title="CityRail Planner",
            version="4.2",
            publisher="TransitLab Ltd",
        ),
        SourceCard(
            source_id="core_ext_ai",
            source_type=SourceType.SOFTWARE,
            authors=(Contributor(literal="ExampleAI", is_organisation=True),),
            published_date=PartialDate(year=2024, month=4, day=2),
            title="ExampleAI response to Alex Student",
            genre="Generative AI response",
        ),
        SourceCard(
            source_id="core_ext_sm",
            source_type=SourceType.SOCIAL_MEDIA,
            authors=(Contributor(literal="Metro Authority", is_organisation=True),),
            handle="@MetroAuth",
            published_date=PartialDate(year=2024, month=5, day=14),
            title="Line 2 service update",
            container_title="X",
            url="https://example.org/metro/status/1",
            accessed_date=PartialDate(year=2024, month=5, day=15),
        ),
        SourceCard(
            source_id="core_ext_leg",
            source_type=SourceType.LEGISLATION,
            published_date=PartialDate(year=2008),
            title="Climate Action Act 2008",
            legal_citation="c. 27",
            jurisdiction="UK",
        ),
        SourceCard(
            source_id="core_ext_case",
            source_type=SourceType.CASE_LAW,
            published_date=PartialDate(year=2021),
            title="R v Secretary of State for Transport",
            legal_citation="[2021] UKSC 10",
            court="Supreme Court",
            container_title="BAILII",
            jurisdiction="UK",
        ),
        SourceCard(
            source_id="core_ext_std",
            source_type=SourceType.STANDARD,
            authors=(Contributor(literal="British Standards Institution", is_organisation=True),),
            published_date=PartialDate(year=2020),
            title="Basis of structural design",
            report_number="BS EN 1990:2020",
            publisher="BSI",
        ),
        SourceCard(
            source_id="core_ext_av",
            source_type=SourceType.AUDIOVISUAL,
            other_contributors=(Contributor(family="Khan", given="Zara", role="director"),),
            published_date=PartialDate(year=2022),
            title="Moving Cities",
            genre="Film",
            publisher="Metro Films",
        ),
    )
    extended_clusters = tuple(
        CitationCluster(f"ce{idx}", "parenthetical", (CitationItem(card.source_id),), idx)
        for idx, card in enumerate(extended_cards)
    )

    return (
        ComparisonCase(
            case_id="core_ctr13_books",
            suite="core",
            description="CTR 13th books: 1-4 authors, edited, anonymous, edition, omitted city.",
            cards=books_cards,
            clusters=books_clusters,
        ),
        ComparisonCase(
            case_id="core_ctr13_chapters_journals",
            suite="core",
            description="CTR 13th chapters, DOI/URL journals, article numbers, in-press.",
            cards=journals_cards,
            clusters=journals_clusters,
        ),
        ComparisonCase(
            case_id="core_ctr13_disamb_and_special",
            suite="core",
            description="Same-surname initials, mononym, static ordering, secondary, suppress_author.",
            cards=disamb_cards,
            clusters=disamb_clusters,
        ),
        ComparisonCase(
            case_id="core_ctr13_extended_types",
            suite="core",
            description="CTR 13th extended types: conference, dataset, app, AI, social, legal, standard, film.",
            cards=extended_cards,
            clusters=extended_clusters,
        ),
    )


def _make_compared_item(
    *,
    case: ComparisonCase,
    item_kind: Literal["citation", "reference", "case", "order"],
    item_id: str,
    py_out: RenderedOutput | None,
    ln_out: RenderedOutput | None,
    classification: DiffClassification,
) -> ComparedItem:
    py_text = py_out.text if py_out is not None else ""
    ln_text = ln_out.text if ln_out is not None else ""
    py_md = render_runs_markdown(py_out.runs) if py_out is not None else ""
    ln_md = render_runs_markdown(ln_out.runs) if ln_out is not None else ""
    py_runs = serialize_runs(py_out.runs) if py_out is not None else ()
    ln_runs = serialize_runs(ln_out.runs) if ln_out is not None else ()
    return ComparedItem(
        case_id=case.case_id,
        suite=case.suite,
        item_kind=item_kind,
        item_id=item_id,
        bucket=classification.bucket,
        reason=classification.reason,
        python_text=py_text,
        lean_text=ln_text,
        python_markdown=py_md,
        lean_markdown=ln_md,
        python_runs=py_runs,
        lean_runs=ln_runs,
    )


def _ctr13_literal_lead_key(card: SourceCard) -> str:
    if card.authors:
        lead = card.authors[0]
        if lead.is_organisation:
            raw = (lead.literal or lead.family).strip()
            return fold_sort_text(_LEADING_ARTICLE_RE.sub("", raw))
        ndp = lead.non_dropping_particle.strip()
        fam = (lead.family or lead.literal).strip()
        full = f"{ndp} {fam}".strip() if (ndp and fam and not fam.startswith(ndp + " ")) else fam
        return fold_sort_text(full)
    if card.editors and card.source_type != SourceType.BOOK_CHAPTER:
        ed = card.editors[0]
        if ed.is_organisation:
            raw = (ed.literal or ed.family).strip()
            return fold_sort_text(_LEADING_ARTICLE_RE.sub("", raw))
        ndp = ed.non_dropping_particle.strip()
        fam = (ed.family or ed.literal).strip()
        full = f"{ndp} {fam}".strip() if (ndp and fam and not fam.startswith(ndp + " ")) else fam
        return fold_sort_text(full)
    return fold_sort_text(_LEADING_ARTICLE_RE.sub("", card.title.strip()))


def _ndp_entries_in_valid_literal_order(
    ln_order: Sequence[str],
    ndp_ids: set[str],
    cards_by_id: Mapping[str, SourceCard],
) -> bool:
    for idx, sid in enumerate(ln_order):
        if sid not in ndp_ids:
            continue
        ndp_card = cards_by_id.get(sid)
        if ndp_card is None:
            return False
        ndp_key = _ctr13_literal_lead_key(ndp_card)
        if idx > 0:
            prev_card = cards_by_id.get(ln_order[idx - 1])
            if prev_card is None or _ctr13_literal_lead_key(prev_card) > ndp_key:
                return False
        if idx + 1 < len(ln_order):
            next_card = cards_by_id.get(ln_order[idx + 1])
            if next_card is None or ndp_key > _ctr13_literal_lead_key(next_card):
                return False
    return True


def _classify_bibliography_order_diff(
    case: ComparisonCase,
    py_res: BackendRunResult,
    ln_res: BackendRunResult,
) -> DiffClassification:
    if set(py_res.bibliography_order) != set(ln_res.bibliography_order):
        return DiffClassification(
            bucket="adapter_gap",
            reason="Bibliography source ID sets differed between Python and Lean",
        )
    cards_by_id = {c.source_id: c for c in case.cards}
    ndp_ids = {
        sid
        for sid, card in cards_by_id.items()
        if card.authors and card.authors[0].non_dropping_particle.strip()
    }
    suffixed_ids = set(py_res.year_suffixes) | set(ln_res.year_suffixes)

    def _canonical_seq(order: Sequence[str]) -> list[str]:
        out: list[str] = []
        for sid in order:
            if sid in ndp_ids:
                continue
            if sid in suffixed_ids:
                card = cards_by_id.get(sid)
                lead = (
                    card.authors[0].family.casefold()
                    if (card is not None and card.authors)
                    else sid
                )
                yr = (
                    str(card.published_date.year)
                    if (card is not None and card.published_date and card.published_date.year)
                    else ""
                )
                out.append(f"__suffix_grp:{lead}:{yr}")
            else:
                out.append(sid)
        return out

    if _canonical_seq(py_res.bibliography_order) == _canonical_seq(
        ln_res.bibliography_order
    ) and _ndp_entries_in_valid_literal_order(ln_res.bibliography_order, ndp_ids, cards_by_id):
        reasons: list[str] = []
        if suffixed_ids:
            reasons.append("first-cited year-suffix disambiguation order (CTR 13th Section E/F)")
        if ndp_ids:
            reasons.append(
                "non-dropping surname particle sorted under printed leading word (CTR 13th G1.8 vs legacy CSL sort-only demotion)"
            )
        if reasons:
            return DiffClassification(
                bucket="intentional_ctr13_rule",
                reason="Bibliography sort order differed only on " + " and ".join(reasons),
            )
    return DiffClassification(
        bucket="adapter_gap",
        reason="Bibliography sort order differed between Python and Lean",
    )


def _compare_single_case(
    case: ComparisonCase,
    py_res: BackendRunResult,
    ln_res: BackendRunResult,
) -> list[ComparedItem]:
    items: list[ComparedItem] = []

    if case.expected_refusal or py_res.error is not None or ln_res.error is not None:
        py_preview = next(iter(py_res.entries.values()), None)
        ln_preview = next(iter(ln_res.entries.values()), None)
        cls = classify_diff(
            case.case_id,
            py_preview,
            ln_preview,
            expected_refusal=case.expected_refusal,
            python_error=py_res.error,
            lean_error=ln_res.error,
        )
        items.append(
            _make_compared_item(
                case=case,
                item_kind="case",
                item_id=case.case_id,
                py_out=py_preview,
                ln_out=ln_preview,
                classification=cls,
            )
        )
        return items

    cards_by_id = {c.source_id: c for c in case.cards}
    clusters_by_id = {cl.occurrence_id: cl for cl in case.clusters}

    all_cite_ids = list(dict.fromkeys([*py_res.citations.keys(), *ln_res.citations.keys()]))
    for cid in all_cite_ids:
        py_out = py_res.citations.get(cid)
        ln_out = ln_res.citations.get(cid)
        cls = classify_diff(
            f"cite:{cid}",
            py_out,
            ln_out,
            cards_by_id=cards_by_id,
            cluster=clusters_by_id.get(cid),
        )
        items.append(
            _make_compared_item(
                case=case,
                item_kind="citation",
                item_id=cid,
                py_out=py_out,
                ln_out=ln_out,
                classification=cls,
            )
        )

    all_ref_ids = list(dict.fromkeys([*py_res.entries.keys(), *ln_res.entries.keys()]))
    for sid in all_ref_ids:
        py_out = py_res.entries.get(sid)
        ln_out = ln_res.entries.get(sid)
        cls = classify_diff(f"ref:{sid}", py_out, ln_out, cards_by_id=cards_by_id)
        items.append(
            _make_compared_item(
                case=case,
                item_kind="reference",
                item_id=sid,
                py_out=py_out,
                ln_out=ln_out,
                classification=cls,
            )
        )

    if py_res.bibliography_order != ln_res.bibliography_order:
        py_order_text = ", ".join(py_res.bibliography_order)
        ln_order_text = ", ".join(ln_res.bibliography_order)
        py_order_out = RenderedOutput(text=py_order_text, runs=(TextRun(py_order_text),))
        ln_order_out = RenderedOutput(text=ln_order_text, runs=(TextRun(ln_order_text),))
        order_cls = _classify_bibliography_order_diff(case, py_res, ln_res)
        items.append(
            _make_compared_item(
                case=case,
                item_kind="order",
                item_id="bibliography_order",
                py_out=py_order_out,
                ln_out=ln_order_out,
                classification=order_cls,
            )
        )

    return items


def _marker_for_item(item: CitationItem, short_ids: Mapping[str, str]) -> str:
    short_id = short_ids[item.source_id]
    loc_str = ""
    if item.locator is not None:
        kind = item.locator.kind
        if kind == "page":
            loc_str = f", p. {item.locator.value}"
        elif kind == "page_range" and item.locator.end_value:
            loc_str = f", pp. {item.locator.value}-{item.locator.end_value}"
        elif kind == "paragraph":
            loc_str = f", para. {item.locator.value}"
        elif kind == "chapter":
            loc_str = f", ch. {item.locator.value}"
        elif kind == "statute_section":
            loc_str = f", s. {item.locator.value}"
    if item.secondary_of is not None:
        yr = f", {item.secondary_of.year}" if item.secondary_of.year else ""
        return f"{item.secondary_of.author}{yr}, cited in @{short_id}{loc_str}"
    return f"@{short_id}{loc_str}"


def _build_essay_draft_for_case(
    case: ComparisonCase,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    short_ids: dict[str, str] = {}
    word_sources: list[dict[str, Any]] = []
    for idx, card in enumerate(case.cards, start=1):
        sid = f"S{idx}"
        short_ids[card.source_id] = sid
        row = source_card_to_mapping(card)
        row["short_id"] = sid
        row["source_id"] = card.source_id
        word_sources.append(row)

    section_titles = (
        "Introduction",
        "Governance and Infrastructure Policy",
        "Evidence Across Public Sources",
        "Conclusion",
    )
    grouped: list[list[str]] = [[] for _ in section_titles]
    for idx, cluster in enumerate(case.clusters):
        bucket_idx = min(idx // 4, len(section_titles) - 1)
        pieces = [_marker_for_item(item, short_ids) for item in cluster.items]
        if (
            cluster.form == "narrative"
            and len(cluster.items) == 1
            and cluster.items[0].secondary_of is None
            and not cluster.suppress_author
        ):
            short_id = short_ids[cluster.items[0].source_id]
            sentence = (
                f"Evidence reported by @{short_id} highlights regional capacity constraints "
                f"across UK public networks."
            )
        else:
            joined = "; ".join(pieces)
            sentence = (
                f"Comparative studies document shifting public transport demand and "
                f"regulatory obligations [{joined}]."
            )
        grouped[bucket_idx].append(sentence)

    sections = [
        {"heading": heading, "paragraphs": paras}
        for heading, paras in zip(section_titles, grouped, strict=True)
        if paras
    ]
    draft = {
        "title": "Public Transport Policy and Infrastructure Resilience in the UK",
        "sections": sections,
        "referencing_style": "harvard_ctr",
    }
    requirements = {
        "module": "MOD2040UK",
        "question": "Evaluate UK public transport infrastructure resilience across policy sources.",
        "referencing_style": "harvard_ctr",
        "title_page": {
            "required": True,
            "fields": ["Module", "Title", "Word count"],
        },
    }
    return draft, word_sources, requirements


def _validate_ooxml_file(docx_path: Path) -> tuple[bool, tuple[str, ...]]:
    try:
        from openxml_audit import OpenXmlValidator
    except ImportError:
        return False, ("openxml-audit is not installed",)
    result = OpenXmlValidator().validate(str(docx_path))
    return bool(result.is_valid), tuple(str(err) for err in result.errors)


def compile_and_audit_docx(
    case: ComparisonCase,
    docx_path: Path,
    *,
    backend: Literal["python", "lean"] = "python",
    cli_path: str | None = None,
    allow_unpinned: bool = False,
) -> DocxAuditResult:
    """Compile a sample UK Cite Them Right ``.docx`` essay and audit its OOXML and citations."""
    draft, word_sources, requirements = _build_essay_draft_for_case(case)
    env_overrides: dict[str, str | None] = {ENV_CTR_BACKEND: backend}
    if backend == "lean":
        if cli_path is not None:
            env_overrides[ENV_CLI_PATH] = cli_path
        if allow_unpinned:
            env_overrides[ENV_ALLOW_UNPINNED] = "1"
    with _temp_env(env_overrides):
        docx_bytes = render_word(draft, word_sources, requirements)

    docx_path.parent.mkdir(parents=True, exist_ok=True)
    docx_path.write_bytes(docx_bytes)

    archive_valid = True
    archive_error = ""
    try:
        validate_docx_archive(docx_bytes)
    except Exception as exc:
        archive_valid = False
        archive_error = str(exc)

    ooxml_valid, ooxml_errors = _validate_ooxml_file(docx_path)

    italic_count = 0
    with zipfile.ZipFile(docx_path, "r") as zf:
        doc_xml = zf.read("word/document.xml")
        root = etree.fromstring(doc_xml)
        italic_count = len(root.findall(f".//{{{W_NS}}}i"))

    check_report = check(docx_path, style_id="harvard_ctr")
    return DocxAuditResult(
        backend=backend,
        output_path=str(docx_path),
        archive_valid=archive_valid,
        archive_error=archive_error,
        ooxml_valid=ooxml_valid,
        ooxml_errors=ooxml_errors,
        check_verdict=check_report.verdict,
        check_issue_codes=tuple(issue.code for issue in check_report.issues),
        check_summary=check_report.summary,
        body_paragraphs_scanned=check_report.coverage.body_paragraphs_scanned,
        references_scanned=check_report.coverage.references_scanned,
        italic_run_count=italic_count,
    )


def run_comparison(
    *,
    suite: Literal["all", "core", "fixture"] = "all",
    fixture_path: Path = DEFAULT_FIXTURE_PATH,
    python_runner: BackendRunner | None = None,
    lean_runner: BackendRunner | None = None,
    cli_path: str | None = None,
    allow_unpinned: bool = False,
    docx_out: Path | None = None,
) -> ComparisonReport:
    """Run legacy Python and Lean ``harvard_ctr`` backends side by side and classify all diffs."""
    active_py = python_runner or build_python_runner()
    active_lean = lean_runner or build_lean_runner(
        cli_path=cli_path,
        allow_unpinned=allow_unpinned,
    )

    cases: list[ComparisonCase] = []
    if suite in {"all", "core"}:
        cases.extend(build_core_cases())
    fixture_cases: tuple[ComparisonCase, ...] = ()
    if suite in {"all", "fixture"} or docx_out is not None:
        fixture_cases = load_fixture_cases(fixture_path)
    if suite in {"all", "fixture"}:
        cases.extend(fixture_cases)

    summary: dict[str, int] = {bucket: 0 for bucket in BUCKETS}
    compared_items: list[ComparedItem] = []
    python_available = True
    lean_available = True
    lean_unavailable_reason = ""

    for case in cases:
        py_res = active_py(case.cards, case.clusters)
        ln_res = active_lean(case.cards, case.clusters)
        if not py_res.available:
            python_available = False
        if not ln_res.available:
            lean_available = False
            if not lean_unavailable_reason:
                lean_unavailable_reason = ln_res.unavailable_reason or "Lean backend unavailable."
            continue
        case_items = _compare_single_case(case, py_res, ln_res)
        for item in case_items:
            summary[item.bucket] += 1
            compared_items.append(item)

    docx_audits: list[DocxAuditResult] = []
    if docx_out is not None and fixture_cases:
        main_case = next(
            (case for case in fixture_cases if case.case_id == "messy_essay_main"),
            fixture_cases[0],
        )
        if lean_runner is None and lean_available and is_lean_backend_wired():
            docx_audits.append(
                compile_and_audit_docx(
                    main_case,
                    docx_out,
                    backend="lean",
                    cli_path=cli_path,
                    allow_unpinned=allow_unpinned,
                )
            )
            py_docx_path = docx_out.with_name(f"{docx_out.stem}.python{docx_out.suffix}")
            docx_audits.append(
                compile_and_audit_docx(
                    main_case,
                    py_docx_path,
                    backend="python",
                )
            )
        else:
            docx_audits.append(
                compile_and_audit_docx(
                    main_case,
                    docx_out,
                    backend="python",
                )
            )

    return ComparisonReport(
        suite=suite,
        fixture_path=str(fixture_path),
        python_available=python_available,
        lean_available=lean_available,
        lean_unavailable_reason=lean_unavailable_reason,
        case_count=len(cases),
        summary=summary,
        items=tuple(compared_items),
        docx_audits=tuple(docx_audits),
    )


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def format_markdown_report(report: ComparisonReport) -> str:
    """Format a plain-English Markdown side-by-side comparison report."""
    lines: list[str] = [
        "# Cite Them Right (`harvard_ctr`) Backend Comparison Report",
        "",
    ]
    if not report.lean_available:
        lines.extend(
            [
                f"**Status:** Lean backend unavailable — {report.lean_unavailable_reason}",
                "",
            ]
        )
    elif report.summary["adapter_gap"] == 0:
        lines.extend(
            [
                "**Status:** Clean — zero unexplained adapter gaps found across "
                f"{report.case_count} case(s).",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"**Status:** Action required — {report.summary['adapter_gap']} unexplained "
                f"`adapter_gap` item(s) require investigation before flipping the default.",
                "",
            ]
        )

    lines.extend(
        [
            "## Summary",
            "",
            "| Bucket | Count | Meaning |",
            "| --- | ---: | --- |",
            f"| `match` | {report.summary['match']} | Identical plain text and formatting runs |",
            f"| `old_python_bug` | {report.summary['old_python_bug']} | Known legacy Python CTR 13th defect fixed by Lean |",
            f"| `intentional_ctr13_rule` | {report.summary['intentional_ctr13_rule']} | Intentional CTR 13th rule difference |",
            f"| `expected_refusal_or_needs_input` | {report.summary['expected_refusal_or_needs_input']} | Expected refusal or needs-input edge case |",
            f"| `adapter_gap` | {report.summary['adapter_gap']} | Unexpected mismatch requiring investigation |",
            "",
        ]
    )

    non_matches = [item for item in report.items if item.bucket != "match"]
    lines.append("## Side-by-Side Differences")
    lines.append("")
    if not report.lean_available:
        lines.append("Comparison skipped because the Lean backend was unavailable.")
        lines.append("")
    elif not non_matches:
        lines.append("No differences between legacy Python and Lean outputs.")
        lines.append("")
    else:
        lines.extend(
            [
                "| Case | Item | Bucket | Reason | Legacy Python | Lean |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in non_matches:
            py_cell = _md_escape(item.python_markdown or item.python_text or "(none)")
            ln_cell = _md_escape(item.lean_markdown or item.lean_text or "(none)")
            lines.append(
                f"| `{item.case_id}` | `{item.item_kind}:{item.item_id}` | `{item.bucket}` | "
                f"{_md_escape(item.reason)} | {py_cell} | {ln_cell} |"
            )
        lines.append("")

    if report.docx_audits:
        lines.append("## DOCX Audit")
        lines.append("")
        for audit in report.docx_audits:
            ooxml_state = "valid" if (audit.archive_valid and audit.ooxml_valid) else "invalid"
            lines.extend(
                [
                    f"- **Backend:** `{audit.backend}`",
                    f"- **Output:** `{audit.output_path}`",
                    f"- **OOXML archive & schema:** {ooxml_state} "
                    f"({len(audit.ooxml_errors)} schema error(s))",
                    f"- **Camp Cite check verdict:** `{audit.check_verdict}` — {audit.check_summary}",
                    f"- **Scanned:** {audit.body_paragraphs_scanned} body paragraph(s), "
                    f"{audit.references_scanned} reference(s), {audit.italic_run_count} italic run(s)",
                ]
            )
            if audit.check_issue_codes:
                lines.append(f"- **Check issue codes:** {', '.join(audit.check_issue_codes)}")
            lines.append("")

    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare legacy Python vs. Lean harvard_ctr citation backends."
    )
    parser.add_argument(
        "--suite",
        choices=("all", "core", "fixture"),
        default="all",
        help="Case suite to compare (default: all).",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE_PATH,
        help="Path to synthetic messy bibliography JSON fixture.",
    )
    parser.add_argument(
        "--cli",
        default=None,
        help="Path to camp-cite-cli binary (sets CAMP_CITE_CLI_PATH).",
    )
    parser.add_argument(
        "--allow-unpinned",
        action="store_true",
        help="Allow unpinned local camp-cite-cli builds (sets CAMP_CITE_ALLOW_UNPINNED_CLI=1).",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=None,
        help="Write plain-English Markdown comparison report to this path.",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Write structured JSON comparison report to this path.",
    )
    parser.add_argument(
        "--docx-out",
        type=Path,
        default=None,
        help="Compile and audit a sample UK Cite Them Right .docx essay at this path.",
    )
    parser.add_argument(
        "--fail-on-adapter-gap",
        action="store_true",
        help="Exit 1 if any adapter_gap items remain.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    python_runner: BackendRunner | None = None,
    lean_runner: BackendRunner | None = None,
) -> int:
    """CLI entrypoint supporting optional injected backend runners for testing."""
    args = _build_arg_parser().parse_args(list(argv) if argv is not None else None)
    report = run_comparison(
        suite=args.suite,
        fixture_path=args.fixture,
        python_runner=python_runner,
        lean_runner=lean_runner,
        cli_path=args.cli,
        allow_unpinned=args.allow_unpinned,
        docx_out=args.docx_out,
    )
    md_text = format_markdown_report(report)
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_text, encoding="utf-8")
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    if args.out_md is None and args.out_json is None:
        sys.stdout.write(md_text)

    if args.fail_on_adapter_gap:
        if not report.lean_available:
            sys.stderr.write(f"Lean backend unavailable: {report.lean_unavailable_reason}\n")
            return 2
        if report.summary["adapter_gap"] > 0:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
