"""Pure, zero-I/O text sanitization, blocker humanization, and URI checks for activity view."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, Literal

RoleId = Literal["you", "writer", "fact_check", "reviewer"]
FlowNodeId = Literal["you", "writer", "fact_check", "reviewer", "final"]
Tone = Literal["neutral", "info", "ok", "warn", "danger"]

ROLE_META: Final[dict[RoleId, tuple[str, str, str]]] = {
    "you": ("You", "Your notes & approvals", "Final say · Approves plan & draft"),
    "writer": ("Writer", "Researches & drafts your essay", "Drafts essay · Cannot self-approve"),
    "fact_check": (
        "Fact Check",
        "Checks quotes, page numbers & references against your PDFs (no AI)",
        "Automatic checks · No AI",
    ),
    "reviewer": (
        "Independent Reviewer",
        "Separate checker who reads your draft and sends back feedback, but cannot edit your essay",
        "Separate checker · Cannot edit",
    ),
}
NODE_LABELS: Final[dict[FlowNodeId, str]] = {
    "you": "You",
    "writer": "Writer",
    "fact_check": "Fact Check",
    "reviewer": "Independent Reviewer",
    "final": "Final Word",
}
DELIVERABLE_LABELS: Final[dict[str, str]] = {
    "docx_path": "Final essay (.docx)",
    "findings_path": "Review findings (.docx)",
    "comments_path": "Comments copy (.docx)",
    "track_changes_path": "Tracked changes (.docx)",
}
IGNORED_EVENTS: Final[frozenset[str]] = frozenset(
    {
        "version_archived",
        "profile_saved",
        "profile_cleared",
        "evidence_saved",
        "word_count_acknowledged",
        "writing_sheet_status_updated",
    }
)
EARLY_MILESTONE_EVENTS: Final[
    dict[str, tuple[str, str, RoleId, FlowNodeId, str, str, str, Tone]]
] = {
    "contract_saved": (
        "brief",
        "brief_saved",
        "you",
        "writer",
        "Brief saved",
        "Your assignment brief and requirements were saved.",
        "Brief saved",
        "info",
    ),
    "claim_graph_saved": (
        "plan-draft",
        "plan_drafted",
        "writer",
        "you",
        "Essay plan drafted",
        "A structured essay plan was prepared for your review.",
        "Plan drafted",
        "info",
    ),
}
SIMPLE_YOU_EVENTS: Final[dict[str, tuple[str, str, str, str, Tone]]] = {
    "writing_sheet_imported": (
        "note",
        "You shared your writing notes",
        "Your own notes and points were saved for drafting.",
        "Notes added",
        "info",
    ),
    "writing_sheet_skipped": (
        "note",
        "You chose to skip the writing sheet",
        "Moved straight to drafting with your approved essay plan.",
        "Skipped",
        "neutral",
    ),
    "tutor_comments_imported": (
        "note",
        "You shared tutor feedback",
        "Tutor comments were saved for the next revision.",
        "Feedback added",
        "info",
    ),
    "file_uploaded": (
        "note",
        "You added a file",
        "A new file was added to your essay folder.",
        "File added",
        "info",
    ),
    "rolled_forward": (
        "roll",
        "Started a new version from your previous draft",
        "Created a fresh working version of your essay.",
        "New version",
        "info",
    ),
}
PLAN_CHECK_LABELS: Final[dict[str, tuple[str, Tone]]] = {
    "supports_claim": ("Supported", "ok"),
    "partial_or_weak": ("Partial match", "warn"),
    "weak_or_tangential": ("Partial match", "warn"),
    "not_addressed": ("Not covered", "warn"),
    "contradicts_claim": ("Contradicts paper", "danger"),
}
DRAFT_CHECK_LABELS: Final[dict[str, tuple[str, Tone]]] = {
    "supported": ("Supported", "ok"),
    "overclaims": ("Goes further than paper", "warn"),
    "contradicted": ("Contradicts paper", "danger"),
    "not_addressed": ("Not covered", "warn"),
    "uncertain": ("Needs a closer look", "neutral"),
}
CHECK_STAGE_TITLES: Final[dict[str, str]] = {
    "plan_check": "Plan check",
    "claim_check": "Claim check",
    "pdf_page_check": "PDF page check",
}

BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
_INVISIBLE_FORMAT_AND_SEP_CHARS: Final[frozenset[str]] = (
    frozenset("\u00ad\u180e\u200b\u200c\u200d\u2060\ufeff\u2028\u2029") | BIDI_CONTROL_CHARS
)
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_BLOCKER_CODE_LABELS: Final[dict[str, str]] = {
    "citation-quote-not-in-source": "A quote does not match the exact wording in the source PDF.",
    "citation-unquoted-exact": "Exact wording copied from a PDF needs quotation marks.",
    "citation-page-unverified": "A page number could not be matched to the source PDF.",
    "citation-unprinted-page": "A cited page number does not match the printed pages in the PDF.",
    "citation-broken-marker": "A citation marker is incomplete and needs fixing.",
    "citation-unknown-source": "A citation refers to a source that is not saved for this essay.",
    "citation-rejected-source": "A citation refers to a source that was removed.",
    "citation-retracted-source": "A cited study has been retracted and needs replacing.",
    "citation-number-mismatch": "A number in the draft does not match the source PDF.",
    "citation-no-evidence-overlap": "A cited sentence needs stronger support from its source.",
    "citation-off-topic-source": "A cited source does not clearly match the sentence it backs.",
    "citation-secondary-unverified": "A secondary citation needs checking against its source.",
    "citation-secondary-overuse": "Too many secondary citations were used; cite original papers.",
    "citation-references-heading": "Check where the References heading is placed.",
    "citation-decorative": "A citation looks loosely attached rather than backing the claim.",
    "contract-word-count-low": "The draft is currently below the target word count.",
    "contract-word-count-high": "The draft is currently above the target word count.",
    "contract-missing-heading": "A required section heading is missing.",
    "contract-locked-heading-empty": "A required section heading is currently empty.",
    "contract-insufficient-sources": "More verified sources are needed to meet your brief.",
    "contract-missing-cover-field": "A required cover page detail is missing.",
    "contract-anonymous-marking-violation": "Personal identifying details need removing for anonymous marking.",
    "contract-genre-structure": "The section structure needs adjusting to match your brief.",
    "contract-empty-title": "The essay title is missing.",
    "contract-empty-sections": "No essay sections have been drafted yet.",
    "contract-empty-body": "A drafted section has no body text yet.",
    "contract-invalid-visual-grid": "A table needs consistent columns and rows.",
    "visual-chart-invalid-data": "A chart has data values that need checking.",
    "visual-figure-title-mismatch": "A figure title does not match its label or caption.",
    "visual-not-referenced-in-prose": "A table or figure is not mentioned in the essay text.",
}
_BLOCKER_PREFIX_LABELS: Final[tuple[tuple[str, str], ...]] = (
    ("citation-", "A citation or quote check needs attention."),
    ("contract-", "An assignment brief requirement needs attention."),
    ("visual-", "A table or figure needs formatting or citation fixes."),
    ("preservation-", "Check that your own sentences and notes were preserved."),
    (
        "stylometry-",
        "Writing clarity or style needs a quick look against your voice baseline.",
    ),
    ("claim-graph-", "Check that every argument point links to a verified source."),
    ("claim_graph-", "Check that every argument point links to a verified source."),
)

MAX_TEXT_CHARS: Final[int] = 600
MAX_TITLE_CHARS: Final[int] = 180
MAX_FILENAME_CHARS: Final[int] = 160

_BANNED_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"read-only\s+db", re.IGNORECASE),
    re.compile(r"\?mode=ro", re.IGNORECASE),
    re.compile(r"sequence\.db", re.IGNORECASE),
    re.compile(r"pending_tx[a-z0-9_]*", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9_])[a-z0-9_]*_sha256", re.IGNORECASE),
    re.compile(r"\bRevisionTicket\b", re.IGNORECASE),
    re.compile(r"\bClaimSupportNote\b", re.IGNORECASE),
    re.compile(r"\bManuscriptIR\b", re.IGNORECASE),
    re.compile(r"\bprovenance\b", re.IGNORECASE),
    re.compile(r"\bplan_audit[a-z0-9_]*", re.IGNORECASE),
    re.compile(r"\bclaim_audit[a-z0-9_]*", re.IGNORECASE),
    re.compile(r"\bdiscovery_rerank(?:ed|ing|s)?\b", re.IGNORECASE),
    re.compile(r"\bmultimodal\b", re.IGNORECASE),
    re.compile(r"\brerank(?:ed|ing|s|er)?\b", re.IGNORECASE),
    re.compile(r"\bverdicts?\b", re.IGNORECASE),
    re.compile(r"\bheuristics?\b", re.IGNORECASE),
    re.compile(r"\bfallbacks?\b", re.IGNORECASE),
    re.compile(r"\bcach(?:e|es|ed|ing|eable)\b", re.IGNORECASE),
    re.compile(r"\bsentence_ids?\b", re.IGNORECASE),
    re.compile(r"\bclaim_ids?\b", re.IGNORECASE),
    re.compile(r"\bstdio\b", re.IGNORECASE),
    re.compile(r"\bmcp\b", re.IGNORECASE),
    re.compile(r"\bactor\b", re.IGNORECASE),
    re.compile(r"\bassistant\b", re.IGNORECASE),
)
_HEX_LONG_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])"
)
_HEX_MIXED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9A-Za-z])(?=[0-9a-fA-F]{8,}(?![0-9A-Za-z]))"
    r"(?=[0-9a-fA-F]*[0-9])(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,}(?![0-9A-Za-z])"
)
_EMPTY_PARENS_RE: Final[re.Pattern[str]] = re.compile(r"\([,;:\s]*\)")
_MULTI_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"\s+([,.;:])")
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
_REDUNDANT_COMMA_RE: Final[re.Pattern[str]] = re.compile(r",\s*,+")


def _is_forbidden_format_or_sep(ch: str) -> bool:
    code = ord(ch)
    return (
        code <= 0x1F
        or code == 0x7F
        or (0x80 <= code <= 0x9F)
        or ch in _INVISIBLE_FORMAT_AND_SEP_CHARS
        or unicodedata.category(ch) == "Cf"
    )


def strip_control_and_bidi(text: str) -> str:
    return "".join(
        " " if ord(ch) in (0x09, 0x0A, 0x0D) or ch in ("\u2028", "\u2029") else ch
        for ch in text
        if ord(ch) in (0x09, 0x0A, 0x0D)
        or ch in ("\u2028", "\u2029")
        or not _is_forbidden_format_or_sep(ch)
    )


def has_forbidden_control_or_bidi(text: str) -> bool:
    return any(_is_forbidden_format_or_sep(ch) for ch in text)


def sanitize_student_text(text: object, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Return plain-English text free of control/bidi chars, internal tokens, and hex hashes."""
    if not isinstance(text, str):
        return ""
    # Bound input before running regexes so adversarial strings stay linear-time.
    cleaned = strip_control_and_bidi(text[: max(max_chars * 4, 2048)])
    if not cleaned.strip():
        return ""
    for pat in _BANNED_PATTERNS:
        cleaned = pat.sub("", cleaned)
    cleaned = _HEX_LONG_RE.sub("", cleaned)
    cleaned = _HEX_MIXED_RE.sub("", cleaned)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = _REDUNDANT_COMMA_RE.sub(",", cleaned)
    cleaned = _MULTI_PUNCT_RE.sub(r"\1", _WHITESPACE_RE.sub(" ", cleaned).strip()).strip(" ,;:-—–")
    return f"{cleaned[: max_chars - 1].rstrip()}…" if len(cleaned) > max_chars else cleaned


def sanitize_filename(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = strip_control_and_bidi(raw).replace("\\", "/").strip()
    parts = cleaned.split("/")
    if not cleaned or any(p == ".." or p.startswith(".") for p in parts if p):
        return ""
    base = parts[-1].strip()
    if not base or base.lower() == ".docx" or not base.lower().endswith(".docx"):
        return ""
    safe = sanitize_student_text(base, max_chars=MAX_FILENAME_CHARS)
    return safe if safe and not safe.startswith(".") and safe.lower().endswith(".docx") else ""


def _percent_decode_strict(raw_path: str) -> str | None:
    out = bytearray()
    i, length = 0, len(raw_path)
    while i < length:
        ch = raw_path[i]
        if ch == "%":
            if (
                i + 2 >= length
                or raw_path[i + 1] not in _HEX_DIGITS
                or raw_path[i + 2] not in _HEX_DIGITS
            ):
                return None
            out.append(int(raw_path[i + 1 : i + 3], 16))
            i += 3
        else:
            if 0xD800 <= ord(ch) <= 0xDFFF:
                return None
            try:
                out.extend(ch.encode("utf-8"))
            except UnicodeEncodeError:
                return None
            i += 1
    try:
        return out.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None


def validate_local_file_uri(raw: object, *, suffix: str) -> str | None:
    if not isinstance(raw, str) or not raw.startswith("file:///"):
        return None
    if any(tok in raw for tok in ("\\", "?", "#", "%25")) or has_forbidden_control_or_bidi(raw):
        return None
    decoded = _percent_decode_strict(raw[7:])
    if decoded is None or "\\" in decoded or has_forbidden_control_or_bidi(decoded):
        return None
    if not decoded.startswith("/") or decoded.startswith("//"):
        return None
    segments = decoded.split("/")
    if any(seg == ".." or seg.startswith(".") for seg in segments if seg):
        return None
    filename = segments[-1]
    lowered_suffix = suffix.lower()
    if (
        not filename
        or filename.lower() == lowered_suffix
        or not filename.lower().endswith(lowered_suffix)
    ):
        return None
    return raw


def validate_docx_file_uri(raw: object) -> str | None:
    return validate_local_file_uri(raw, suffix=".docx")


def prettify_section_id(section_id: str) -> str:
    words = [
        w
        for w in sanitize_student_text(section_id, max_chars=80)
        .replace("_", " ")
        .replace("-", " ")
        .split()
        if w
    ]
    if not words:
        return "Draft"
    if len(words) == 2 and words[0].lower() in ("sec", "section") and words[1].isdigit():
        return f"Section {words[1]}"
    return " ".join(f"Section {w}" if w.isdigit() else w[0].upper() + w[1:] for w in words)


def resolve_you_and_writer_statuses(
    *,
    plan_approved: bool,
    draft_approved: bool,
    latest_draft_number: int | None,
    has_brief_saved: bool,
    has_plan_drafted: bool,
    has_student_note: bool,
) -> tuple[tuple[str, Tone], tuple[str, Tone], tuple[str, Tone]]:
    if plan_approved:
        yw: tuple[str, Tone] = ("Plan approved", "ok")
    elif has_student_note:
        yw = ("Notes shared", "info")
    elif has_brief_saved:
        yw = ("Brief saved", "info")
    else:
        yw = ("Waiting for plan", "neutral")

    if draft_approved:
        you_status: tuple[str, Tone] = ("Draft approved", "ok")
    elif plan_approved:
        you_status = ("Plan approved", "ok")
    elif has_student_note:
        you_status = ("Notes added", "info")
    elif has_brief_saved:
        you_status = ("Brief saved", "info")
    else:
        you_status = ("Ready to approve", "neutral")

    if latest_draft_number is not None:
        writer_status: tuple[str, Tone] = (f"Draft {latest_draft_number} saved", "info")
    elif has_plan_drafted:
        writer_status = ("Plan drafted", "info")
    else:
        writer_status = ("Waiting for plan", "neutral")

    return yw, you_status, writer_status


def humanize_blocker_code(code: str) -> str:
    cleaned = code.strip().lower()
    if cleaned in _BLOCKER_CODE_LABELS:
        return _BLOCKER_CODE_LABELS[cleaned]
    for prefix, msg in _BLOCKER_PREFIX_LABELS:
        if cleaned.startswith(prefix):
            return msg
    return "An automatic check flagged an item to fix."


def resolve_claim_check_status(
    raw_severity: str,
    *,
    has_fix: bool,
) -> tuple[Literal["blocker", "advisory"], Literal["Supported", "Advisory", "Needs revision"]]:
    cleaned = raw_severity.strip()
    if cleaned == "blocker":
        return "blocker", "Needs revision"
    if cleaned == "supported" or not has_fix:
        return "advisory", "Supported"
    return "advisory", "Advisory"
